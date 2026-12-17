"""Target editing updates both previews without sending commands."""
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mount_view import pointing_vector
from centering import Centering
from ui_fixture import make_app


class GuiLogicTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(self)

    def test_servo_edit_updates_sky_and_previews_without_moving(self):
        self.app.targets[1].set('-45')
        self.assertEqual(self.app._sky_coordinates(), (270, 45))
        self.assertEqual(self.app.mount_preview.set_pose.call_args.args[1], (0, -45))
        self.assertEqual(self.app.sky_plot.set_view.call_args.kwargs['target'], (270, 45))
        self.app.controller.move.assert_not_called()

    def test_invalid_centering_speed_stops_instead_of_leaving_an_old_move_running(self):
        self.app.centering = Centering(self.app.controller)
        self.app.speed.set('nan')
        self.app.start_centering(close_after=True)
        self.assertFalse(self.app.centering.active)
        self.app.controller.move.assert_not_called()
        self.app.controller.stop.assert_called_once()

    def test_invalid_servo_input_does_not_crash_or_move(self):
        for value in ('', '-', 'nan', 'inf', 'junk', '1000'):
            self.app.targets[0].set(value)
            self.assertIsNone(self.app.mount_preview.set_pose.call_args.args[1])
            self.app.aim_button.configure.assert_called_with(state='disabled')
            self.assertFalse(self.app.aim())
        self.app.controller.move.assert_not_called()

    def test_start_centering_updates_the_shared_target_before_motor_tick(self):
        self.app.controller.command_error_revision = 0
        self.app.controller.clock = lambda: 0
        self.app.centering = Centering(self.app.controller)
        self.app._pick_sky_direction(90, 45)
        self.app.start_centering()
        self.assertTrue(self.app.centering.active)
        self.assertEqual(self.app._target_angles(), (0, 0))
        self.assertEqual(self.app._sky_coordinates(), (90, 90))
        self.app.controller.move.assert_not_called()

    def test_speed_validation_keeps_the_geometric_preview(self):
        self.app._pick_sky_direction(90, 45)
        self.app.speed.set('0')
        self.assertEqual(self.app.mount_preview.set_pose.call_args.args[1], (0, 45))
        self.app.aim_button.configure.assert_called_with(state='disabled')
        self.assertFalse(self.app.aim())
        self.app.controller.move.assert_not_called()

    def test_only_live_enabled_states_show_a_commanded_position(self):
        for mode in ('HOLD', 'MOVING', 'PAUSED'):
            self.app.controller.state.mode = mode
            self.app._update_views()
            self.assertEqual(self.app.mount_preview.set_pose.call_args.args[0], (0, 0))
        for mode, ready, connected in (('OFF', True, True), ('HOLD', False, True), ('HOLD', True, False)):
            self.app.controller.state.mode = mode
            self.app.controller.ready = ready
            self.app.controller.transport = object() if connected else None
            self.app._update_views()
            self.assertIsNone(self.app.mount_preview.set_pose.call_args.args[0])
            self.assertIsNone(self.app.sky_plot.set_view.call_args.kwargs['commanded'])

    def test_background_tracking_selection_preserves_the_open_tab(self):
        self.app._tracking_selection = True
        self.app.satellite_browser.catalog = SimpleNamespace(satellites={123:SimpleNamespace(name='Nearest')})
        self.app.satellite_browser.direction.return_value = (90, 45)
        self.app._select_satellite(123)
        self.app.object_notebook.select.assert_not_called()
        self.app.satellite_browser.select.assert_called_once_with(123, reveal=False)
        self.assertEqual(self.app.mount_preview.set_pose.call_args.args[1], (0, 45))
        self.app.controller.move.assert_not_called()

    def test_slew_preview_uses_the_commanded_speed_when_the_speed_input_is_edited(self):
        c = self.app.controller
        c.commanded_speed = 8
        c.state.mode, c.state.target_pan, c.state.target_tilt = 'MOVING', 40, -30
        self.app._update_views()
        calls = self.app.sky_plot.set_slew_path.call_count
        self.app.speed.set('120')
        self.assertEqual(self.app.sky_plot.set_slew_path.call_count, calls)
        self.assertEqual(self.app._slew_key[2], 8)
        c.state.mode = 'HOLD'
        self.app._update_views()
        self.app.sky_plot.set_slew_path.assert_called_with()


class MountGeometryTests(unittest.TestCase):
    def test_zenith_and_documented_east_west_directions(self):
        from math import sqrt
        cases = ((0, 0, (0, 0, 1)), (45, 0, (0, 0, 1)),
                 (0, 45, (1/sqrt(2), 0, 1/sqrt(2))),
                 (0, -45, (-1/sqrt(2), 0, 1/sqrt(2))))
        for pan, tilt, expected in cases:
            with self.subTest(pan=pan, tilt=tilt):
                for actual, wanted in zip(pointing_vector(pan, tilt), expected):
                    self.assertAlmostEqual(actual, wanted)

    def test_pan_rotates_tilt_plane_and_beam_stays_unit_length(self):
        from math import sqrt
        for actual, wanted in zip(pointing_vector(90, 45), (0, 1/sqrt(2), 1/sqrt(2))):
            self.assertAlmostEqual(actual, wanted)
        direction = pointing_vector(87, 82)
        self.assertAlmostEqual(sum(value*value for value in direction), 1)


if __name__ == '__main__': unittest.main()
