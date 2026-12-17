"""Aircraft data, geometry, request pacing and separation from motor targets."""
from datetime import datetime, timedelta
import io
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aircraft import (Aircraft, AircraftFeed, AircraftHistory, AircraftResult, FeedError, MAX_RESPONSE_BYTES,
                      download_aircraft, ground_distance, horizontal, parse_aircraft)
from aircraft_browser import AircraftBrowser
from astronomy import UTC
from sky_view import SkyPlot
from sky_motion import SkyMotion
from ui_fixture import make_app
from ui_theme import DARK

NOW = datetime(2026, 11, 9, 12, tzinfo=UTC)


def report(**changes):
    row = dict(hex='abcdef', flight=' TEST123 ', r='D-TEST', t='A320', lat=53.073635,
               lon=8.806422, alt_geom=32808.4, alt_baro=32000, seen_pos=2, gs=400)
    return row | changes


def payload(*rows, milliseconds=True):
    return dict(now=NOW.timestamp()*(1000 if milliseconds else 1), ac=list(rows))


def plane(**changes):
    fields = dict(icao='abcdef', callsign='TEST123', registration='D-TEST', kind='A320',
                  latitude=53.073635, longitude=8.806422, altitude_km=10,
                  altitude_source='GNSS', observed=NOW-timedelta(seconds=2))
    return Aircraft(**(fields | changes))


class AircraftDataTests(unittest.TestCase):
    def test_milliseconds_seconds_units_and_newest_duplicate(self):
        for milliseconds in (True, False):
            rows, at = parse_aircraft(payload(report(seen_pos=10), report(), milliseconds=milliseconds))
            self.assertEqual(at, NOW)
            self.assertEqual(len(rows), 1)
            aircraft = rows[0]
            self.assertEqual(aircraft.name, 'TEST123')
            self.assertEqual(aircraft.observed, NOW-timedelta(seconds=2))
            self.assertAlmostEqual(aircraft.altitude_km, 10, places=5)
            self.assertEqual(aircraft.altitude_source, 'GNSS')

    def test_baro_fallback_is_explicitly_approximate(self):
        rows, _ = parse_aircraft(payload(report(alt_geom=None, gs=None, flight='', r='')))
        self.assertIn('approx.', rows[0].altitude_source)
        self.assertEqual(rows[0].name, 'ABCDEF')
        self.assertIsNone(rows[0].speed_knots)

    def test_missing_stale_ground_and_invalid_positions_are_excluded(self):
        invalid = [report(alt_baro='ground'), report(on_ground=True), report(lat=None),
                   report(lon=181), report(lat=float('nan')), report(alt_geom=float('inf')),
                   report(alt_geom=None, alt_baro=None), report(seen_pos=31),
                   report(seen_pos=-1), report(hex='invalid')]
        missing = report(seen=0);missing.pop('seen_pos')
        rows, _ = parse_aircraft(payload(*invalid, missing, None, report(hex='123abc')))
        self.assertEqual([r.icao for r in rows], ['123abc'])

    def test_malformed_response_rejected(self):
        for data in (None, {}, {'now':None,'ac':[]}, {'now':float('nan'),'ac':[]},
                     {'now':NOW.timestamp(),'ac':{}}, {'now':NOW.timestamp(),'ac':[{}]*5001}):
            with self.subTest(data=type(data)):
                with self.assertRaises(ValueError):parse_aircraft(data)

    def test_geometry_overhead_cardinals_and_earth_curvature(self):
        overhead = plane()
        az,el,distance = horizontal(overhead, overhead.latitude, overhead.longitude)
        self.assertAlmostEqual(el, 90)
        self.assertAlmostEqual(distance, 10)
        self.assertAlmostEqual(ground_distance(overhead, overhead.latitude, overhead.longitude), 0)
        self.assertAlmostEqual(horizontal(plane(latitude=0,longitude=1), 0, 0)[0], 90)
        self.assertAlmostEqual(horizontal(plane(latitude=1,longitude=0), 0, 0)[0], 0)
        self.assertLess(horizontal(plane(latitude=0,longitude=2,altitude_km=1), 0, 0)[1], 0)

    def test_download_bounds_radius_and_size(self):
        with patch('aircraft.urlopen', return_value=io.BytesIO(json.dumps(payload(report())).encode())) as get:
            rows,_ = download_aircraft(53.073635,8.806422,100)
        self.assertEqual(len(rows),1)
        request = get.call_args.args[0]
        self.assertEqual(request.full_url,'https://api.adsb.lol/v2/point/53.073635/8.806422/54')
        self.assertEqual(get.call_args.kwargs['timeout'],10)
        with patch('aircraft.urlopen') as get:
            for args in ((91,0,100),(0,181,100),(0,0,9),(0,0,float('inf'))):
                with self.assertRaises(ValueError):download_aircraft(*args)
            get.assert_not_called()
        with patch('aircraft.urlopen',return_value=io.BytesIO(b'x'*(MAX_RESPONSE_BYTES+1))):
            with self.assertRaises(FeedError) as raised:download_aircraft(0,0,100)
            self.assertTrue(raised.exception.stop_auto)

    def test_rate_limits_backoff_and_client_errors_pause_automatic_requests(self):
        for code, headers, paused, delay in ((429,{'Retry-After':'120'},False,120),
                                             (403,None,True,60),(503,{},False,60)):
            with patch('aircraft.urlopen',side_effect=HTTPError('url',code,'Error',headers,None)):
                with self.assertRaises(FeedError) as raised:download_aircraft(0,0,100)
            self.assertEqual(raised.exception.stop_auto,paused)
            self.assertEqual(raised.exception.retry_after,delay)
        with patch('aircraft.urlopen',side_effect=URLError('offline')):
            with self.assertRaises(FeedError) as raised:download_aircraft(0,0,100)
            self.assertFalse(raised.exception.stop_auto)


class FeedSchedulingTests(unittest.TestCase):
    def test_only_one_worker_and_ten_seconds_between_requests(self):
        clock = Mock(return_value=100)
        feed = AircraftFeed(download=Mock(return_value=((plane(),),NOW)),clock=clock)
        with patch('aircraft.Thread') as thread:
            self.assertTrue(feed.request('first',53,8,100))
            self.assertFalse(feed.request('second',53,8,100))
            worker = thread.call_args.kwargs
            worker['target'](*worker['args'])
            self.assertTrue(feed.pending)
            self.assertEqual(feed.poll().key,'first')
            self.assertFalse(feed.pending)
            clock.return_value = 109
            self.assertFalse(feed.request('second',53,8,100))
            clock.return_value = 110
            self.assertTrue(feed.request('second',53,8,100))

    def test_error_backoff_and_blocked_feed(self):
        clock = Mock(return_value=100)
        feed = AircraftFeed(download=Mock(side_effect=FeedError('denied',120,True)),clock=clock)
        feed.pending = True
        feed._load('request',53,8,100)
        self.assertEqual(feed.poll().error,'denied')
        self.assertEqual(feed.next_request,220)
        clock.return_value = 221
        self.assertFalse(feed.request('request',53,8,100))


class AircraftBrowserTests(unittest.TestCase):
    def setUp(self):
        self.browser = b = AircraftBrowser.__new__(AircraftBrowser)
        b._closed = False
        b.clock = Mock(return_value=100)
        b._changed_at = 99
        b._generation = 1
        b._context = (53.073635,8.806422,100.)
        b._key = (1,b._context)
        b._render_key = None
        b._error = ''
        b._observations = (plane(),)
        b.positions = ()
        b._history = AircraftHistory()
        b.plot = Mock()
        b.plot.show_aircraft.get.return_value = True
        b.observer = Mock(return_value=(*b._context[:2],NOW))
        b.live = Mock(return_value=True)
        b.radius = Mock();b.radius.get.return_value = '100'
        b.status = Mock()
        b.feed = Mock(pending=False,blocked=False,next_request=0)
        b.feed.poll.return_value = None
        b.feed.request.return_value = False
        b.retry_button = Mock()
        b._redraw = Mock()
        b.after = Mock()
        self.datetime = patch('aircraft_browser.datetime').start()
        self.addCleanup(patch.stopall)
        self.datetime.now.return_value = NOW

    def test_live_data_expires_without_another_successful_download(self):
        self.browser._tick()
        self.assertEqual(len(self.browser.positions),1)
        self.datetime.now.return_value = NOW+timedelta(seconds=30)
        self.browser._tick()
        self.assertEqual(self.browser.positions,())

    def test_manual_time_off_layer_and_invalid_radius_never_request(self):
        b = self.browser
        for control,value in ((b.live,False),(b.plot.show_aircraft.get,False),(b.radius.get,'bad')):
            with self.subTest(control=control):
                control.return_value = value
                b._tick()
                self.assertEqual(b.positions,())
                b.feed.request.assert_not_called()
                b.live.return_value = b.plot.show_aircraft.get.return_value = True
                b.radius.get.return_value = '100'

    def test_changed_location_discards_inflight_response(self):
        b = self.browser
        b.feed.poll.return_value = AircraftResult(b._key,(plane(),),NOW)
        b.observer.return_value = (0,0,NOW)
        b._tick()
        self.assertEqual(b.positions,())
        self.assertEqual(b._observations,())
        self.assertIsNone(b._key)
        b.feed.request.assert_not_called()  # Wait for location edits to settle.

    def test_reenable_discards_old_request_even_for_same_location(self):
        b = self.browser
        stale_key = b._key
        b._history.update(((plane(),90,45,10),),NOW)
        b.invalidate()
        self.assertEqual(b._history.tracks,{})
        b.feed.poll.return_value = AircraftResult(stale_key,(plane(),),NOW)
        b._tick()
        self.assertEqual(b.positions,())

    def test_avoidance_keeps_requesting_data_when_aircraft_markers_are_hidden(self):
        b = self.browser
        b.plot.show_aircraft.get.return_value = False
        b.plot.avoid_aircraft.get.return_value = True
        b._tick()
        b.feed.request.assert_called_once()
        self.assertEqual(len(b.positions), 1)
        old_key = b._key
        b._layer_changed()
        self.assertEqual(b._key, old_key)
        self.assertEqual(len(b._observations), 1)


class AircraftInteractionTests(unittest.TestCase):
    def setUp(self):
        self.plot = p = SkyPlot.__new__(SkyPlot)
        p.foreground_busy = None
        p.canvas = Mock()
        p.canvas.winfo_width.return_value = p.canvas.winfo_height.return_value = 400
        p._geometry = (200,200,160)
        p.theme = DARK
        p.show_aircraft = Mock();p.show_aircraft.get.return_value = True
        p.show_aircraft_labels = Mock();p.show_aircraft_labels.get.return_value = False
        p.show_tracked_distance = Mock(get=Mock(return_value=False))
        p.show_aircraft_paths = Mock(get=Mock(return_value=False))
        p.aircraft_paths = {}
        p.aircraft = ((plane(),90,45,10),(plane(icao='123abc'),270,-5,100))
        p.selected_aircraft = None
        p.on_aircraft = Mock()
        p.on_pick = p.on_star = p.on_satellite = Mock()
        p._draw_aircraft()

    def test_aircraft_marker_and_label_clicks_never_become_motor_targets(self):
        p = self.plot
        x,y,*_ = p._aircraft_pixels[0]
        p._pick(SimpleNamespace(x=x,y=y))
        p.on_aircraft.assert_called_once_with('abcdef')
        p.on_pick.assert_not_called()
        p._aircraft_label_hits = [((290,195,350,205),*p.aircraft[0])]
        p._pick(SimpleNamespace(x=340,y=200))
        self.assertEqual(p.on_aircraft.call_count,2)
        p.on_pick.assert_not_called()

    def test_only_above_horizon_markers_and_optional_labels(self):
        p = self.plot
        self.assertEqual(len(p._aircraft_pixels),1)
        p.canvas.create_polygon.assert_called_once()
        p.canvas.create_text.assert_not_called()
        p.show_aircraft_labels.get.return_value = True
        p._draw_aircraft()
        p.canvas.create_text.assert_called_once()
        p.show_aircraft.get.return_value = False
        p._draw_aircraft()
        self.assertEqual(p._aircraft_pixels,[])
        self.assertEqual(p._aircraft_label_hits,[])

    def test_below_horizon_dots_use_an_outer_bearing_ring_and_remain_display_only(self):
        p = self.plot
        p.show_below_aircraft = Mock(get=Mock(return_value=True))
        p.canvas.reset_mock()
        p._draw_aircraft()
        self.assertEqual(len(p._aircraft_pixels), 2)
        x, y, contact, az, el, distance = p._aircraft_pixels[1]
        self.assertAlmostEqual(math.hypot(x-200, y-200), 170)
        self.assertLess(el, 0)
        self.assertEqual(p.canvas.create_oval.call_args.kwargs['fill'], DARK['aircraft_below'])
        p._pick(SimpleNamespace(x=x, y=y))
        p.on_aircraft.assert_called_once_with('123abc')
        p.on_pick.assert_not_called()
        p.show_below_aircraft.get.return_value = False
        p._draw_aircraft()
        self.assertEqual(len(p._aircraft_pixels), 1)
        self.assertIsNone(p._aircraft_at(x, y))

    def test_aircraft_vectors_are_pickable_without_staging_a_motor_target(self):
        p = self.plot
        value = plane(speed_knots=400, track_degrees=0)
        p.aircraft = ((value, *horizontal(value, value.latitude, value.longitude)),)
        p.aircraft_observer = value.latitude, value.longitude
        p.show_aircraft_vectors = Mock(get=Mock(return_value=True))
        p._aircraft_vector_horizon = 60
        with patch('sky_view.datetime') as clock:
            clock.now.return_value = NOW
            p._draw_aircraft()
        self.assertEqual(len(p._aircraft_vector_hits), 1)
        _, coords, *_ = p._aircraft_vector_hits[0]
        x, y = coords[-2:]
        self.assertIsNotNone(p._aircraft_at(x, y))
        p._pick(SimpleNamespace(x=x, y=y))
        p.on_aircraft.assert_called_once_with(value.icao)
        p.on_pick.assert_not_called()
        p.show_aircraft_vectors.get.return_value = False
        p._draw_aircraft()
        self.assertEqual(p._aircraft_vector_hits, [])
        p.canvas.delete.assert_any_call('aircraft-vector')

    def test_an_aircraft_crossing_the_horizon_snaps_between_sky_and_context_ring(self):
        p = self.plot
        now = [0.]
        p._motion = {'aircraft': SkyMotion(clock=lambda:now[0], blend=.6, max_gap=30)}
        p._live_motion = True
        value = plane()
        p._update_motion('aircraft', ((value, 90, 1, 10),))
        now[0] = 10
        p._update_motion('aircraft', ((value, 90, -1, 10),))
        self.assertAlmostEqual(p._display_direction('aircraft', value.icao, (90, -1, 10))[1], -1)

    def test_distance_is_independent_of_names_and_uses_slant_range(self):
        p = self.plot
        p.show_tracked_distance.get.return_value = True
        p._distance_changed = SkyPlot._distance_changed.__get__(p)
        p._draw_satellites = Mock()
        p._distance_changed()
        self.assertEqual(p.canvas.create_text.call_args.kwargs['text'],'10.0 km')
        p.show_aircraft_labels.get.return_value = True
        p._draw_aircraft()
        self.assertEqual(p.canvas.create_text.call_args.kwargs['text'],'TEST123 · 10.0 km')
        p.show_tracked_distance.get.return_value = False
        p._draw_aircraft()
        self.assertEqual(p.canvas.create_text.call_args.kwargs['text'],'TEST123')
        p._draw_satellites.assert_called_once()

    def test_paths_break_at_missing_reports_and_below_horizon_and_toggle_off(self):
        p = self.plot
        p.show_aircraft_paths.get.return_value = True
        p.aircraft_paths = {'abcdef':tuple((NOW+timedelta(seconds=sec),90,el)
            for sec,el in ((0,45),(10,50),(50,55),(60,60),(70,-5),(80,65),(90,70)))}
        p._draw_aircraft()
        self.assertEqual(p.canvas.create_line.call_count,3)
        for call in p.canvas.create_line.call_args_list:
            self.assertEqual(len(call.args[0]),4)
        p.canvas.create_line.reset_mock()
        p.show_aircraft_paths.get.return_value = False
        p._draw_aircraft()
        p.canvas.create_line.assert_not_called()
        p.canvas.delete.assert_any_call('aircraft-path')
        p.show_aircraft_paths.get.return_value = True
        p.show_aircraft.get.return_value = False
        p._draw_aircraft()
        p.canvas.create_line.assert_not_called()

    def test_inspection_preserves_original_target_and_aim_is_disabled(self):
        app = make_app(self)
        app.aircraft_page = 'aircraft'
        app.aircraft_browser = Mock()
        app.tracker = Mock(active=True)
        app.object_notebook.select.return_value = 'aircraft'
        before = (app._target_mode,app._target_angles())
        app._inspect_aircraft('abcdef')
        app.aircraft_browser.select.assert_called_once_with('abcdef')
        self.assertEqual((app._target_mode,app._target_angles()),before)
        app._update_views()
        app.aim_button.configure.assert_called_with(state='disabled')
        self.assertFalse(app.aim())
        app.controller.move.assert_not_called()
        app.tracker.stop.assert_not_called()


class AircraftHistoryTests(unittest.TestCase):
    def test_duplicate_and_older_reports_do_not_extend_a_path(self):
        history = AircraftHistory()
        def sample(seconds):
            return ((plane(observed=NOW+timedelta(seconds=seconds)),90,45,10),)
        for seconds in (0,0,-1,10):history.update(sample(seconds),NOW+timedelta(seconds=10))
        self.assertEqual([point[0] for point in history.paths(sample(10))['abcdef']],
                         [NOW,NOW+timedelta(seconds=10)])

    def test_history_expires_and_missing_current_contact_has_no_trail(self):
        history = AircraftHistory()
        rows = ((plane(observed=NOW),90,45,10),)
        history.update(rows,NOW)
        self.assertEqual(history.paths(()),{})
        history.update((),NOW+timedelta(seconds=301))
        self.assertEqual(history.tracks,{})

    def test_history_is_bounded_and_clears_on_context_changes(self):
        history = AircraftHistory()
        for seconds in range(100):
            history.update(((plane(observed=NOW+timedelta(seconds=seconds)),90,45,10),),NOW+timedelta(seconds=100))
        self.assertEqual(len(history.tracks['abcdef']),64)
        history.clear()
        self.assertEqual(history.tracks,{})


if __name__ == '__main__':
    unittest.main()
