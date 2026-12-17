"""Real SGP4 geometry, horizon visibility and isolated local HTTP routes."""
from datetime import timedelta
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
import tempfile
from threading import Event, Lock, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from orbit_visualizer import OrbitStore, VisualizerServer, elevation, fixed_position, ground_position
from satellites import parse_catalog
from stellar_sky import stellar_sky
from astronomy import load_stars, star_direction, PATTERNS

START = parse_utc('2019-12-09 20:42:00')
RECORDS = json.loads(Path(__file__).with_name('data').joinpath('satellite_omm.json').read_text())


class VisualizerGeometryTests(unittest.TestCase):
    def test_stellar_snapshot_matches_desktop_horizontal_directions(self):
        import math
        moment = parse_utc('2026-11-08T22:00:00Z')
        snapshot = stellar_sky(moment)
        self.assertEqual(len(snapshot['stars']), 919); self.assertEqual(len(snapshot['patterns']), len(PATTERNS))
        models = {s.hip:s for s in load_stars()}
        for lat, lon in ((53.073635, 8.806422), (0, 0), (-90, 180)):
            p, l = math.radians(lat), math.radians(lon)
            east = (-math.sin(l), math.cos(l), 0)
            north = (-math.sin(p)*math.cos(l), -math.sin(p)*math.sin(l), math.cos(p))
            up = (math.cos(p)*math.cos(l), math.cos(p)*math.sin(l), math.sin(p))
            for star in snapshot['stars']:
                direction = star['direction']; self.assertAlmostEqual(math.hypot(*direction), 1, places=12)
                dot = lambda axis:sum(a*b for a, b in zip(axis, direction))
                az = math.degrees(math.atan2(dot(east), dot(north))) % 360
                el = math.degrees(math.atan2(dot(up), math.hypot(dot(east), dot(north))))
                expected = star_direction(models[star['hip']], lat, lon, moment)
                self.assertAlmostEqual(az, expected[0], places=8); self.assertAlmostEqual(el, expected[1], places=8)
    def test_earth_fixed_geometry_matches_desktop_horizontal_positions(self):
        for satellite in parse_catalog(RECORDS).values():
            for lat, lon in ((53.073635, 8.806422), (0, 0), (-33.8, 151.2), (89.5, -179)):
                p = fixed_position(satellite, START)
                az, el, distance = satellite.position(lat, lon, START)
                self.assertAlmostEqual(elevation(p, lat, lon), el, places=8)
                import math
                self.assertAlmostEqual(math.dist(p, ground_position(lat, lon)), distance, places=8)

    def test_old_elements_can_be_propagated_in_the_viewer(self):
        satellite = next(iter(parse_catalog(RECORDS).values()))
        self.assertEqual(len(fixed_position(satellite, satellite.epoch+timedelta(days=8))), 3)

    def test_real_high_orbit_ranges_match_the_desktop_and_are_not_compressed(self):
        import math
        sample = json.loads(Path(__file__).resolve().parents[1].joinpath('visualizer/data/sample-orbits.json').read_text())
        record = next(r for r in sample['records'] if .99 < float(r['MEAN_MOTION']) < 1.02 and float(r['ECCENTRICITY']) < .01)
        satellite = next(iter(parse_catalog([record]).values()))
        position = fixed_position(satellite, satellite.epoch)
        self.assertGreater(math.hypot(*position), 41000)
        self.assertLess(math.hypot(*position), 43000)
        _, _, distance = satellite.position(53.073635, 8.806422, satellite.epoch)
        self.assertAlmostEqual(math.dist(position, ground_position(53.073635, 8.806422)), distance, places=8)
        self.assertGreater(distance, 35000)


class VisibleSkyTests(unittest.TestCase):
    def setUp(self):
        self.store = OrbitStore.__new__(OrbitStore)
        self.store.lock = Lock()
        self.store.models = {i:SimpleNamespace(norad=i, name=f'SAT {i}', epoch=START) for i in range(1, 20)}
        self.request = dict(time=START.isoformat(), stations=[dict(lat=0, lon=0)], window=120)

    def test_includes_low_and_high_visible_orbits_and_excludes_far_side(self):
        def position(sat, at):
            return (-42164, 0, 0) if sat.norad == 18 else (42164, 0, 0) if sat.norad == 19 else (6878.137, 0, 0)
        with patch('orbit_visualizer.fixed_position', side_effect=position):
            result = self.store.frames(self.request)
        self.assertEqual({s['id'] for s in result['satellites']}, set(range(1, 20))-{18})
        self.assertEqual(result['satellites'][-1]['positions'][0][0], 42164)

    def test_rising_objects_are_preloaded_and_setting_objects_kept_for_current_time(self):
        def position(sat, at):
            rising = at >= START+timedelta(seconds=20)
            above = rising if sat.norad == 19 else not rising
            return (7000 if above else -7000, 0, 0)
        with patch('orbit_visualizer.fixed_position', side_effect=position):
            result = self.store.frames(self.request)
        self.assertEqual(len(result['satellites']), 19)
        self.assertEqual(len(result['satellites'][0]['positions']), 13)
        self.assertLess(result['satellites'][-1]['positions'][0][0], 0)
        self.assertGreater(result['satellites'][-1]['positions'][2][0], 0)

    def test_a_clear_empty_sky_is_not_a_data_failure(self):
        with patch('orbit_visualizer.fixed_position', return_value=(-7000, 0, 0)):
            self.assertEqual(self.store.frames(self.request)['satellites'], [])

    def test_all_satellites_option_includes_every_usable_orbit_below_the_horizon_too(self):
        self.store.models[20] = SimpleNamespace(norad=20, name='Older orbit', epoch=START-timedelta(days=9))
        def position(sat, at):
            return (-42164, 0, 0) if sat.norad % 2 else (42164, 0, 0)
        with patch('orbit_visualizer.fixed_position', side_effect=position):
            above = self.store.frames(self.request)
            all_orbits = self.store.frames(self.request | dict(all_satellites=True))
        self.assertFalse(above['all_satellites']); self.assertTrue(all_orbits['all_satellites'])
        self.assertEqual({s['id'] for s in above['satellites']}, set(range(2, 21, 2)))
        self.assertEqual({s['id'] for s in all_orbits['satellites']}, set(range(1, 21)))
        self.assertEqual(all_orbits['older_orbits'], 1)
        self.assertEqual(all_orbits['satellites'][0]['positions'][0][0], -42164)

    def test_bad_requests_do_not_create_unbounded_calculations(self):
        for edit in (dict(window=1), dict(window=1e6), dict(stations=[]), dict(time=None), dict(all_satellites='all'), dict(all_satellites=1),
                     dict(stations=[dict(lat=float('nan'), lon=0)])):
            with self.subTest(edit=edit), self.assertRaises((ValueError, TypeError)):
                self.store.frames(self.request | edit)

    def test_all_visible_objects_are_included_without_the_old_400_object_cap(self):
        self.store.models = {i:SimpleNamespace(norad=i, name=f'SAT {i}', epoch=START) for i in range(1, 1001)}
        with patch('orbit_visualizer.fixed_position', return_value=(42164, 0, 0)):
            result = self.store.frames(self.request)
        self.assertEqual(len(result['satellites']), 1000)
        self.assertEqual([s['id'] for s in result['satellites']], list(range(1, 1001)))

    def test_all_mode_has_no_cap_or_sample_for_invisible_objects(self):
        self.store.models = {i:SimpleNamespace(norad=i, name=f'SAT {i}', epoch=START) for i in range(1, 1001)}
        with patch('orbit_visualizer.fixed_position', return_value=(-42164, 0, 0)):
            result = self.store.frames(self.request | dict(all_satellites=True))
        self.assertEqual(len(result['satellites']), 1000)

    def test_models_that_fail_to_propagate_are_still_rejected(self):
        with self.assertRaisesRegex(ValueError, 'No valid orbits'):
            with patch('orbit_visualizer.fixed_position', side_effect=ValueError('decayed orbit')):
                self.store.frames(self.request)


class VisualizerHTTPTests(unittest.TestCase):
    def setUp(self):
        self.files = [Path(tempfile.gettempdir())/f'orbit-test-{uuid4().hex}-{name}.json'
                      for name in ('source', 'desktop', 'cache')]
        source, desktop, cache = self.files
        source.write_text(json.dumps(dict(records=RECORDS)), encoding='utf-8')
        self.store = OrbitStore(desktop_cache=desktop, cache=cache, sample=source, clock=lambda:START)
        self.server = VisualizerServer(('127.0.0.1', 0), self.store)
        self.thread = Thread(target=self.server.serve_forever, daemon=True); self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(2)
        for path in self.files:
            path.unlink(missing_ok=True); path.with_name(path.name+'.tmp').unlink(missing_ok=True)

    def request(self, path, body=None, headers=None):
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            connection.request('GET' if body is None else 'POST', path,
                               body=json.dumps(body) if body is not None else None,
                               headers={'Content-Type':'application/json'} | (headers or {}))
            response = connection.getresponse(); return response.status, response.read()
        finally: connection.close()

    def test_bootstrap_and_orbit_frames_work_without_network_or_hardware(self):
        code, data = self.request('/api/bootstrap')
        self.assertEqual(code, 200); self.assertTrue(json.loads(data)['live_available'])
        code, data = self.request('/api/frames', dict(time=START.isoformat(), stations=[dict(lat=53, lon=8)],
                                                   window=120))
        self.assertEqual(code, 200)
        expected = {s.norad for s in parse_catalog(RECORDS).values() if any(
            elevation(fixed_position(s, START+timedelta(seconds=t)), 53, 8) >= 0 for t in range(0, 121, 10))}
        self.assertEqual({s['id'] for s in json.loads(data)['satellites']}, expected)

    def test_local_assets_are_served_without_exposing_project_settings(self):
        for path in ('/', '/walk.mjs', '/navigation.mjs', '/field_scene.js', '/scene.js', '/vendor/three.module.min.js',
                     '/data/land.geojson'):
            self.assertEqual(self.request(path)[0], 200)
        for path in ('/../.observer.json', '/%2e%2e/.satellites.json', '/.visualizer-orbits.json'):
            self.assertEqual(self.request(path)[0], 404)

    def test_cross_origin_mutations_and_invalid_requests_are_rejected(self):
        self.assertEqual(self.request('/api/frames', {}, {'Origin':'https://example.invalid'})[0], 403)
        self.assertEqual(self.request('/api/frames', dict(time=None))[0], 400)

    def test_removed_geographic_routes_return_not_found(self):
        self.assertEqual(self.request('/api/geodata/map/0/0/0.png')[0], 404)

    def test_canceling_requests_does_not_log_transport_tracebacks(self):
        from unittest.mock import Mock
        from orbit_visualizer import VisualizerHandler
        handler = object.__new__(VisualizerHandler)
        handler.send_response, handler.send_header = Mock(), Mock()
        handler.end_headers, handler.wfile = Mock(), Mock()
        handler.end_headers.side_effect = ConnectionAbortedError('browser canceled headers')
        handler.reply(200, b'asset')
        handler.wfile.write.assert_not_called()
        handler.end_headers.side_effect = None
        for error in (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            handler.wfile.write.side_effect = error('browser canceled body')
            handler.reply(200, b'asset')

    def test_real_stars_load_without_a_satellite_catalog(self):
        self.store.models = {}
        code, raw = self.request('/api/stars', dict(time=START.isoformat()))
        data = json.loads(raw)
        self.assertEqual(code, 200); self.assertEqual(len(data['stars']), 919)
        self.assertEqual(data['epoch'], START.isoformat())
        self.assertEqual(self.request('/api/stars', dict(time=None))[0], 400)

    def test_aircraft_route_is_separate_from_mount_simulation(self):
        expected = dict(observer=dict(lat=53, lon=8), aircraft=[], source='ADSB.lol')
        with patch.object(self.server.aircraft, 'snapshot', return_value=expected) as snapshot, patch.object(self.server.simulations, 'step') as move:
            code, data = self.request('/api/aircraft', dict(time=START.isoformat(), lat=53, lon=8))
            self.assertEqual(code, 200); self.assertEqual(json.loads(data), expected)
            snapshot.assert_called_once(); move.assert_not_called()

    def test_generating_the_full_sky_does_not_block_mount_updates(self):
        entered, release, served = Event(), Event(), Event()
        replies = []
        def frames(request):
            entered.set(); release.wait(5)
            return dict(start=START.isoformat(), satellites=[])
        def mounts():
            replies.append(self.request('/api/mounts', dict(time=START.isoformat())))
            served.set()
        frame_thread = Thread(target=lambda:self.request('/api/frames', dict(time=START.isoformat())), daemon=True)
        mount_thread = Thread(target=mounts, daemon=True)
        with patch.object(self.store, 'frames', side_effect=frames), patch.object(
                self.server.simulations, 'step', return_value=dict(time=START.isoformat(), pointers=[])):
            try:
                frame_thread.start(); self.assertTrue(entered.wait(2))
                mount_thread.start()
                self.assertTrue(served.wait(2), 'mount requests must run while frame generation is busy')
                self.assertEqual(replies[0][0], 200)
            finally:
                release.set(); frame_thread.join(5)
                if mount_thread.ident is not None: mount_thread.join(5)

    def test_second_server_cannot_silently_share_the_preview_port(self):
        with self.assertRaises(OSError):
            VisualizerServer(('127.0.0.1', self.server.server_port), self.store)

    def test_older_snapshot_uses_the_current_time(self):
        self.store.clock = lambda:START+timedelta(days=100)
        metadata = self.store.metadata()
        self.assertTrue(metadata['live_available'])
        self.assertEqual(parse_utc(metadata['default_time']), self.store.clock())

    def test_explicit_update_is_throttled_and_uses_only_its_own_cache(self):
        with patch('orbit_visualizer.download_records') as network:
            self.store.update(download=lambda group:RECORDS)
            with self.assertRaises(ValueError): self.store.update(download=lambda group:RECORDS)
            network.assert_not_called()
        self.assertTrue(self.files[2].exists())
        self.assertFalse(self.files[1].exists())

    def test_catalog_selection_matches_desktop_and_does_not_change_its_cache(self):
        desktop = self.files[1]
        imported = [dict(RECORDS[0], NORAD_CAT_ID=99999, OBJECT_NAME='Imported target')]
        desktop.write_text(json.dumps(dict(version=2, selected_group='imported', groups={
            'visual':dict(records=RECORDS), 'imported':dict(records=imported)})), encoding='utf-8')
        original = desktop.read_bytes()
        store = OrbitStore(desktop_cache=desktop, cache=self.files[2], sample=self.files[0], clock=lambda:START)
        self.assertEqual(store.group, 'imported')
        self.assertEqual(set(store.models), {99999})
        store.select('visual')
        self.assertEqual(set(store.models), set(parse_catalog(RECORDS)))
        store.select('combined')
        self.assertEqual(set(store.models), set(parse_catalog(RECORDS)) | {99999})
        self.assertEqual(desktop.read_bytes(), original)

    def test_viewer_refresh_survives_group_changes_restart_and_keeps_group_throttle(self):
        self.store.update(download=lambda group:RECORDS)
        self.store.select('visual')
        self.store.select('active')
        self.assertEqual(set(self.store.models), set(parse_catalog(RECORDS)))
        with self.assertRaises(ValueError): self.store.update(download=lambda group:RECORDS)
        restarted = OrbitStore(desktop_cache=self.files[1], cache=self.files[2], sample=self.files[0], clock=lambda:START)
        self.assertEqual(restarted.group, 'active')
        with self.assertRaises(ValueError): restarted.update(download=lambda group:RECORDS)


if __name__ == '__main__':
    unittest.main()
