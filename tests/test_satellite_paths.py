"""All-pass overview jobs and label-independent map drawing."""
from concurrent.futures import CancelledError
from datetime import timedelta
from pathlib import Path
from queue import SimpleQueue
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellite_browser import SatelliteBrowser
from satellites import SatellitePass, all_pass_tracks, next_pass
from sky_view import SkyPlot
from ui_theme import LIGHT


START = parse_utc('2026-11-08 12:00:00')


def track(count=3):
    return tuple((START+timedelta(seconds=i*10), 90, 10+i*.01) for i in range(count))


class AllPassCalculationTests(unittest.TestCase):
    def test_all_usable_satellites_are_included_and_paths_are_bounded(self):
        sats = [SimpleNamespace(norad=i) for i in range(3)]
        prediction = SatellitePass(START, START, START+timedelta(minutes=10), 30, track(1000))
        with patch('satellites.next_pass', side_effect=[prediction, ValueError('stale'), None]):
            paths = all_pass_tracks(sats, 53, 8, START)
        self.assertEqual(set(paths), {0})
        self.assertLessEqual(len(paths[0]), 120)
        self.assertEqual(paths[0][0], prediction.track[0])
        self.assertEqual(paths[0][-1], prediction.track[-1])

    def test_cancellation_stops_a_pass_search_and_the_whole_overview(self):
        cancel = Event();cancel.set()
        sat = SimpleNamespace(position=Mock(return_value=(90, -10, 1000)))
        with self.assertRaises(CancelledError):
            next_pass(sat, 53, 8, START, cancel=cancel)
        with self.assertRaises(CancelledError):
            all_pass_tracks((sat,), 53, 8, START, cancel=cancel)


class OverviewJobTests(unittest.TestCase):
    def setUp(self):
        self.browser = b = SatelliteBrowser.__new__(SatelliteBrowser)
        b.plot = Mock()
        b.plot.show_all_paths.get.return_value = True
        b.observer = Mock(return_value=(53, 8, START))
        b.live = Mock(return_value=True)
        b.catalog = SimpleNamespace(satellites={1:object(), 2:object()})
        b._revision = 0
        b._overview_context = None
        b._overview_done = None
        b._overview_pending = False
        b._overview_cancel = Event()
        b._overview_results = SimpleQueue()

    def request(self):
        with patch('satellite_browser.Thread') as worker:
            self.browser._update_overview()
        return worker

    def test_worker_gets_a_catalog_snapshot_and_live_time_bucket_is_reused(self):
        worker = self.request()
        arguments = worker.call_args.kwargs['args']
        self.assertEqual(len(arguments[2]), 2)
        self.assertEqual(arguments[3], START)
        worker.return_value.start.assert_called_once()
        key = self.browser._overview_context[0]
        self.browser._overview_results.put((key, {1:track()}, ''))
        self.browser._update_overview()
        self.browser.plot.set_overview_paths.assert_called_with(
            {1:track()}, 'Satellite paths: 1 passes cached · showing above horizon only')
        self.browser.observer.return_value = (53, 8, START+timedelta(seconds=45))
        worker = self.request()
        worker.assert_not_called()

    def test_turning_off_paths_cancels_work_and_ignores_its_late_result(self):
        self.request()
        key = self.browser._overview_context[0]
        cancel = self.browser._overview_cancel
        self.browser.plot.show_all_paths.get.return_value = False
        self.browser._update_overview()
        self.assertTrue(cancel.is_set())
        self.browser._overview_results.put((key, {1:track()}, ''))
        self.browser._update_overview()
        self.browser.plot.set_overview_paths.assert_called_with({}, '')
        self.assertFalse(self.browser._overview_pending)

    def test_changed_location_cannot_display_a_stale_overview(self):
        self.request()
        old = self.browser._overview_context[0]
        self.browser.observer.return_value = (-33, 151, START)
        self.browser._overview_results.put((old, {1:track()}, ''))
        self.request()
        self.assertNotEqual(old, self.browser._overview_context[0])
        self.assertIsNone(self.browser._overview_done)
        self.browser.plot.set_overview_paths.assert_called_with({}, 'Calculating all next-pass paths (24 h)…')

    def test_manual_time_changes_always_invalidate_the_overview(self):
        self.browser.live.return_value = False
        self.request()
        old = self.browser._overview_context[0]
        self.browser.observer.return_value = (53, 8, START+timedelta(seconds=1))
        self.request()
        self.assertNotEqual(old, self.browser._overview_context[0])


class MapDisplayOptionTests(unittest.TestCase):
    def setUp(self):
        self.plot = p = SkyPlot.__new__(SkyPlot)
        p.theme = LIGHT
        p.canvas = Mock()
        p.canvas.winfo_width.return_value = p.canvas.winfo_height.return_value = 400
        p._geometry = (200, 200, 150)
        p.show_patterns = Mock();p.show_patterns.get.return_value = False
        p.show_stars = Mock();p.show_stars.get.return_value = True
        p.show_star_labels = Mock();p.show_star_labels.get.return_value = False
        p.show_satellite_labels = Mock();p.show_satellite_labels.get.return_value = False
        p.show_all_paths = Mock();p.show_all_paths.get.return_value = False
        p.stars = ((SimpleNamespace(hip=1, name='Star', magnitude=0), 90, 45),)
        p.satellites = ((SimpleNamespace(norad=2, name='Satellite'), 180, 60, 700),
                        (SimpleNamespace(norad=3, name='Overview'), 270, 20, 800))
        p.selected_star, p.selected_satellite = 1, 2
        p.satellite_track = track()
        p.overview_paths = {3:track()}
        p._path_revision = 0
        p._path_key = None
        p._nearest_zenith = p._nearest_distance = None

    def test_hidden_labels_keep_selected_markers_and_pick_targets(self):
        self.plot._draw_stars()
        self.plot._draw_satellites()
        self.plot.canvas.create_text.assert_not_called()
        self.assertEqual(self.plot._star_at(*self.plot._project(90, 45))[0].hip, 1)
        self.assertEqual(self.plot._satellite_at(*self.plot._project(180, 60))[0].norad, 2)
        self.plot.canvas.create_oval.assert_called()
        self.plot.canvas.create_rectangle.assert_called()

    def test_label_switches_are_independent(self):
        self.plot.show_star_labels.get.return_value = True
        self.plot._draw_stars()
        self.plot._draw_satellites()
        labels = [call.kwargs.get('text') for call in self.plot.canvas.create_text.call_args_list]
        self.assertEqual(labels, ['Star'])
        self.plot.canvas.reset_mock()
        self.plot.show_star_labels.get.return_value = False
        self.plot.show_satellite_labels.get.return_value = True
        self.plot._draw_stars()
        self.plot._draw_satellites()
        labels = [call.kwargs.get('text') for call in self.plot.canvas.create_text.call_args_list]
        self.assertEqual(labels, ['Satellite', 'Overview'])

    def test_hiding_stars_also_hides_guides_and_removes_star_pick_targets(self):
        self.plot._draw_stars()
        self.assertTrue(self.plot._star_pixels)
        self.plot.show_stars.get.return_value = False
        self.plot.canvas.reset_mock()
        self.plot._draw_stars()
        self.plot._draw_satellites()
        self.assertEqual(self.plot._star_pixels, [])
        self.plot.canvas.create_text.assert_not_called()
        self.assertTrue(self.plot._satellite_pixels)
        self.plot.canvas.create_rectangle.assert_called()
        self.plot.show_stars.get.return_value = True
        self.plot._draw_stars()
        self.assertTrue(self.plot._star_pixels)

    def test_nearest_paths_have_independent_colors_and_combined_color_for_a_tie(self):
        self.plot.show_all_paths.get.return_value = True
        self.plot.set_path_highlights(zenith=3, distance=2)
        colors = [call.kwargs['fill'] for call in self.plot.canvas.create_line.call_args_list]
        self.assertIn(LIGHT['path_zenith'], colors)
        self.assertIn(LIGHT['path_nearest'], colors)
        self.plot.canvas.create_line.reset_mock()
        self.plot.set_path_highlights(zenith=2, distance=2)
        colors = [call.kwargs['fill'] for call in self.plot.canvas.create_line.call_args_list]
        self.assertIn(LIGHT['path_both'], colors)
        self.assertNotIn(LIGHT['path_zenith'], colors)
        self.assertNotIn(LIGHT['path_nearest'], colors)

    def test_all_paths_draw_once_until_geometry_or_path_data_changes(self):
        self.plot.show_all_paths.get.return_value = True
        self.plot._draw_satellites()
        lines = self.plot.canvas.create_line.call_count
        self.assertEqual(lines, 2)  # Overview and detailed selected pass.
        self.plot._draw_satellites()
        self.assertEqual(self.plot.canvas.create_line.call_count, lines)
        self.plot._geometry = (210, 210, 300)
        self.plot._draw_satellites()
        self.assertEqual(self.plot.canvas.create_line.call_count, lines*2)
        self.plot.show_all_paths.get.return_value = False
        self.plot.canvas.create_line.reset_mock()
        self.plot._draw_satellites()
        self.assertEqual(self.plot.canvas.create_line.call_count, 1)

    def test_hidden_satellite_layer_clears_all_paths_and_can_restore_them(self):
        p = self.plot
        p.show_all_paths.get.return_value = True
        p._draw_paths()
        p.canvas.create_line.reset_mock()
        p.show_satellites = Mock(get=Mock(return_value=False))
        p._draw_paths()
        p.canvas.delete.assert_any_call('satellite-path')
        p.canvas.create_line.assert_not_called()
        p.show_satellites.get.return_value = True
        p._draw_paths()
        self.assertEqual(p.canvas.create_line.call_count,2)

    def test_below_horizon_overview_paths_are_hidden_even_with_a_future_pass(self):
        p = self.plot
        p.show_all_paths.get.return_value = True
        selected,other = p.satellites
        p.satellites = (selected,(other[0],other[1],-1,other[3]))
        p._draw_paths()
        self.assertEqual(p.canvas.create_line.call_count,1)
        self.assertIn('selected-satellite-path',p.canvas.create_line.call_args.kwargs['tags'])

    def test_selected_pass_is_hidden_below_horizon_or_without_a_current_position(self):
        p = self.plot
        selected,other = p.satellites
        for positions in (((selected[0],selected[1],-1,selected[3]),other),(other,)):
            p.satellites = positions
            p._path_key = None
            p._draw_paths()
        p.canvas.create_line.assert_not_called()

    def test_path_visibility_updates_on_rise_set_and_missing_positions_without_new_paths(self):
        p = self.plot
        p.show_all_paths.get.return_value = True
        selected,other = p.satellites
        p._draw_paths()
        p.canvas.create_line.reset_mock()
        # Ordinary motion above the horizon reuses the existing drawing.
        p.satellites = (selected,(other[0],other[1]+1,other[2]+1,other[3]))
        p._draw_paths()
        p.canvas.create_line.assert_not_called()
        # Setting hides the cached overview immediately.
        p.satellites = (selected,(other[0],other[1],-1,other[3]))
        p._draw_paths()
        self.assertEqual(p.canvas.create_line.call_count,1)
        p.canvas.create_line.reset_mock()
        # A satellite at the horizon is included again, with the same cached pass.
        p.satellites = (selected,(other[0],other[1],0,other[3]))
        p._draw_paths()
        self.assertEqual(p.canvas.create_line.call_count,2)
        p.canvas.create_line.reset_mock()
        p.satellites = ()
        p._draw_paths()
        p.canvas.create_line.assert_not_called()
        p.canvas.delete.assert_any_call('satellite-path')


if __name__ == '__main__':
    unittest.main()
