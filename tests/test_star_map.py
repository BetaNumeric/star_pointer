"""Star-selection integration and zoom/pan coordinate behavior."""
from pathlib import Path
from concurrent.futures import Future
from datetime import timedelta
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import load_stars, parse_utc
from star_browser import StarBrowser, sky_positions
from sky_view import SkyPlot
from ui_fixture import make_app


class StarPositionRefreshTests(unittest.TestCase):
    def setUp(self):
        self.browser = b = StarBrowser.__new__(StarBrowser)
        self.start = parse_utc('2026-12-02 00:00:00')
        b.time_entry, b.time_text, b.plot, b.status = Mock(), Mock(), Mock(), Mock()
        b.live = Mock(get=Mock(return_value=True))
        b.observer = Mock(return_value=(53, 8, self.start))
        b._position_executor = Mock()
        self.future = Future()
        b._position_executor.submit.return_value = self.future
        b._position_future = b._position_request = b._position_context = b._key = None
        b.positions = ()
        b._populate, b.on_refresh = Mock(), Mock()
        b._location_notice = ''
        b.calculate_positions = lambda: True

    def test_positions_run_in_background_and_keep_the_sample_time(self):
        b = self.browser
        b._refresh()
        b._position_executor.submit.assert_called_once_with(sky_positions, 53, 8, self.start, foreground_busy=None)
        self.assertEqual(b.positions, ())
        rows = ((SimpleNamespace(hip=1), 90, 45),)
        self.future.set_result(rows)
        b.observer.return_value = (53, 8, self.start + timedelta(seconds=1))
        b._refresh()
        self.assertEqual(b.positions, rows)
        b.plot.set_stars.assert_called_with(rows, sample_time=self.start)

    def test_location_change_rejects_an_old_result(self):
        b = self.browser
        b._refresh()
        self.future.set_result(((SimpleNamespace(hip=1), 90, 45),))
        b.observer.return_value = (52, 9, self.start)
        b._refresh()
        self.assertEqual(b.positions, ())
        b.plot.set_stars.assert_called_with(())
        b._position_executor.submit.assert_called_with(sky_positions, 52, 9, self.start, foreground_busy=None)

    def test_error_from_a_previous_location_does_not_replace_current_status(self):
        b = self.browser
        b._refresh()
        self.future.set_exception(ValueError('Previous location failed'))
        b.observer.return_value = (52, 9, self.start)
        b._refresh()
        b.status.set.assert_called_with('Updating stars…')


class StarTargetTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(self)
        self.app.star_browser.stars = {star.hip: star for star in load_stars()}
        self.app.star_browser.direction.return_value = (90, 45)

    def test_selecting_a_star_updates_both_previews_without_motion(self):
        self.app._select_star(91262)
        self.assertEqual(self.app._target_mode, 'star')
        self.assertEqual(self.app._selected_star, 91262)
        self.assertEqual(self.app._target_angles(), (0, 45))
        self.app.star_browser.select.assert_called_with(91262)
        self.assertIn('Vega', self.app.sky_status.get())
        self.app.mount_preview.set_pose.assert_called_with((0, 0), (0, 45))
        self.app.controller.move.assert_not_called()

    def test_aim_recomputes_star_position_at_the_current_observer_time(self):
        self.app._select_star(91262)
        self.app.star_browser.direction.return_value = (100, 50)
        self.assertTrue(self.app.aim())
        self.app.controller.move.assert_called_once_with(-10, 40, 8)

    def test_observer_changes_only_update_the_preview(self):
        self.app._select_star(91262)
        self.app.star_browser.direction.return_value = (270, 45)
        self.app._sync_target()
        self.assertEqual(self.app._target_angles(), (0, -45))
        self.assertEqual(self.app._sky_coordinates(), (270, 45))
        self.app.controller.move.assert_not_called()

    def test_stars_below_horizon_or_in_a_servo_gap_cannot_be_aimed(self):
        for direction, message in (((90, -10), 'below the horizon'), ((90, 7), 'Minimum reachable elevation')):
            with self.subTest(direction=direction):
                self.app.star_browser.direction.return_value = direction
                self.app._select_star(91262)
                self.assertIn(message, self.app.sky_status.get())
                self.assertEqual([v.get() for v in self.app.targets], ['', ''])
                self.assertFalse(self.app.aim())
        self.app.controller.move.assert_not_called()

    def test_invalid_observer_clears_the_previous_star_solution(self):
        self.app._select_star(91262)
        self.app.star_browser.direction.side_effect = ValueError('Enter your latitude and longitude.')
        self.app._sync_target()
        self.assertEqual([v.get() for v in self.app.targets], ['', ''])
        self.app.aim_button.configure.assert_called_with(state='disabled')
        self.assertFalse(self.app.aim())
        self.app.controller.move.assert_not_called()

    def test_manual_coordinate_or_servo_input_exits_star_selection(self):
        self.app._select_star(91262)
        self.app.sky_azimuth.set('100')
        self.assertEqual(self.app._target_mode, 'sky')
        self.app.star_browser.select.assert_called_with(None)
        self.app._select_star(91262)
        self.app.targets[0].set('10')
        self.assertEqual(self.app._target_mode, 'servo')
        self.app.star_browser.select.assert_called_with(None)
        self.app.controller.move.assert_not_called()


class MapNavigationTests(unittest.TestCase):
    def setUp(self):
        self.plot = SkyPlot.__new__(SkyPlot)
        self.plot.canvas = Mock()
        self.plot.canvas.winfo_width.return_value = 400
        self.plot.canvas.winfo_height.return_value = 400
        self.plot._geometry = (200, 200, 160)
        self.plot._zoom = 1.0
        self.plot._offset = (0.0, 0.0)
        self.plot._coverage_valid = True
        self.plot._star_pixels = []
        self.plot._satellite_pixels = []
        self.plot.on_satellite = Mock()
        self.plot._drag_start = None
        self.plot.on_pick = Mock()
        self.plot.on_star = Mock()
        def draw():
            self.plot._geometry = (200+160*self.plot._offset[0],
                                   200+160*self.plot._offset[1], 160*self.plot._zoom)
        self.plot._draw = Mock(side_effect=draw)

    def test_zoom_keeps_the_direction_under_the_pointer(self):
        before = self.plot._direction_at(250, 150)
        self.plot.zoom(2, 250, 150)
        after = self.plot._direction_at(250, 150)
        for first, second in zip(before, after):
            self.assertAlmostEqual(first, second)
        self.assertEqual(self.plot._zoom, 2)

    def test_projection_round_trips_after_zoom_and_pan(self):
        self.plot.zoom(3, 250, 150)
        self.plot._press(SimpleNamespace(x=200, y=200))
        self.plot._drag(SimpleNamespace(x=260, y=240))
        for direction in ((90, 45), (270, 80), (15, 20)):
            actual = self.plot._direction_at(*self.plot._project(*direction))
            for first, second in zip(direction, actual):
                self.assertAlmostEqual(first, second)
        self.plot._release(SimpleNamespace(x=260, y=240))
        self.plot.on_pick.assert_not_called()

    def test_zoom_limits_and_fit_restore_the_full_sky(self):
        self.plot.zoom(100)
        self.assertEqual(self.plot._zoom, 8)
        self.plot.reset_zoom()
        self.assertEqual(self.plot._geometry, (200, 200, 160))
        self.plot.zoom(.01)
        self.assertEqual(self.plot._zoom, 1)
        self.assertEqual(self.plot._offset, (0, 0))

    def test_click_snaps_to_a_nearby_star_but_drag_never_selects(self):
        star = load_stars()[0]
        self.plot._star_pixels = [(250, 150, star, 45, 50)]
        event = SimpleNamespace(x=253, y=151)
        self.plot._press(event)
        self.plot._release(event)
        self.plot.on_star.assert_called_once_with(star.hip)
        self.plot.on_pick.assert_not_called()
        self.assertIsNone(self.plot._star_at(290, 150))

    def test_zoom_wheel_stops_outer_window_scrolling(self):
        self.assertEqual(self.plot._wheel(SimpleNamespace(x=250, y=150, delta=120)), 'break')
        self.assertGreater(self.plot._zoom, 1)

    def test_satellite_click_takes_precedence_over_a_star_in_the_same_pixel(self):
        satellite = SimpleNamespace(norad=25544)
        self.plot._satellite_pixels = [(250, 150, satellite, 90, 45, 800)]
        self.plot._star_pixels = [(250, 150, load_stars()[0], 90, 45)]
        self.plot._pick(SimpleNamespace(x=252, y=151))
        self.plot.on_satellite.assert_called_once_with(25544)
        self.plot.on_star.assert_not_called()
        self.plot.on_pick.assert_not_called()


if __name__ == '__main__':
    unittest.main()
