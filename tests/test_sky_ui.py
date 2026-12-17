"""One target and one Aim action, with coordinate and hardware guards."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sky_view import SkyPlot
from controller import Controller
from simulator import SimulatedTransport
from ui_fixture import make_app


class SkyInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(self)

    def test_sky_selection_updates_both_previews_and_servo_fields_without_motion(self):
        self.app._pick_sky_direction(270, 45)
        self.assertEqual([variable.get() for variable in self.app.targets], ['0', '-45'])
        self.assertEqual(self.app.mount_preview.set_pose.call_args.args[1], (0, -45))
        self.assertEqual(self.app.sky_plot.set_view.call_args.kwargs['target'], (270, 45))
        self.app.controller.move.assert_not_called()

    def test_single_aim_action_uses_the_selected_target_and_speed(self):
        self.app._pick_sky_direction(90, 45)
        self.app.speed.set('2')
        self.assertTrue(self.app.aim())
        self.app.controller.move.assert_called_once_with(0, 45, 2)

    def test_hardware_aim_needs_no_alignment_acknowledgement_checkbox(self):
        self.app.demo.set(False)
        self.app._pick_sky_direction(90, 45)
        self.assertTrue(self.app.aim())
        self.app.controller.move.assert_called_once_with(0, 45, 8)

    def test_unreachable_target_clears_the_servo_solution_and_cannot_move(self):
        self.app._pick_sky_direction(90, 7)
        self.assertIn('Minimum reachable elevation here is 8°', self.app.sky_status.get())
        self.assertEqual([variable.get() for variable in self.app.targets], ['', ''])
        self.assertIsNone(self.app.mount_preview.set_pose.call_args.args[1])
        self.assertEqual(self.app.sky_plot.set_view.call_args.kwargs['target'], (90, 7))
        self.app.aim_button.configure.assert_called_with(state='disabled')
        self.assertFalse(self.app.aim())
        self.app.controller.move.assert_not_called()

    def test_invalid_and_too_low_coordinates_are_rejected_inline(self):
        for azimuth, elevation in (('nan', '45'), ('-1', '45'), ('361', '45'),
                                   ('90', ''), ('90', 'inf'), ('90', '-1'),
                                   ('90', '91'), ('90', '7.9'), ('270', '4.9')):
            with self.subTest(azimuth=azimuth, elevation=elevation):
                self.app.sky_azimuth.set(azimuth)
                self.app.sky_elevation.set(elevation)
                self.assertEqual(self.app._target_mode, 'sky')
                self.assertFalse(self.app.aim())
                self.assertTrue(self.app.sky_status.get())
        self.app.controller.move.assert_not_called()

    def test_alignment_edit_preserves_requested_direction_in_sky_mode(self):
        self.app._pick_sky_direction(90, 45)
        self.app.reference_azimuth.set('100')
        self.assertEqual(self.app._sky_coordinates(), (90, 45))
        self.assertEqual(self.app._target_angles(), (10, 45))
        self.app.controller.move.assert_not_called()

    def test_alignment_edit_preserves_mount_angles_in_servo_mode(self):
        self.app.targets[0].set('10')
        self.app.targets[1].set('45')
        self.app.reference_azimuth.set('100')
        self.assertEqual(self.app._target_angles(), (10, 45))
        self.assertEqual(self.app._sky_coordinates(), (90, 45))
        self.app.controller.move.assert_not_called()

    def test_zenith_keeps_current_pan(self):
        self.app.controller.state.pan = 42
        self.app._pick_sky_direction(0, 90)
        self.assertTrue(self.app.aim())
        self.app.controller.move.assert_called_once_with(42, 0, 8)
        self.assertEqual(self.app.sky_plot.set_view.call_args.kwargs['target'], (None, 90))

    def test_invalid_alignment_disables_sky_aim_but_manual_servos_still_work(self):
        self.app.reference_azimuth.set('nan')
        self.app.aim_button.configure.assert_called_with(state='disabled')
        self.assertFalse(self.app.aim())
        self.app.targets[0].set('0')
        self.app.targets[1].set('45')
        self.assertTrue(self.app.aim())
        self.app.controller.move.assert_called_once_with(0, 45, 8)

    def test_enable_uses_known_start_pose_instead_of_the_aim_target(self):
        self.app.start_position[1].set('-10')
        self.app._pick_sky_direction(90, 45)
        self.app.enable()
        self.app.controller.arm.assert_called_once_with(0, -10)
        self.app.controller.move.assert_not_called()

    def test_stop_keeps_target_for_a_later_explicit_aim(self):
        self.app._pick_sky_direction(90, 45)
        self.app.stop()
        self.app.controller.stop.assert_called_once()
        self.assertEqual(self.app._target_angles(), (0, 45))
        self.app.controller.move.assert_not_called()

    def test_disable_remembers_last_command_for_the_enable_pose(self):
        self.app.controller.state.pan = 12
        self.app.controller.state.tilt = -13
        self.app._pick_sky_direction(90, 45)
        self.app.disable()
        self.assertEqual([v.get() for v in self.app.start_position], ['12', '-13'])
        self.assertEqual(self.app._target_angles(), (0, 45))
        self.app.controller.disable.assert_called_once()

    def test_disable_acknowledgement_captures_motion_since_last_position_report(self):
        now = [0.0]
        clock = lambda: now[0]
        controller = Controller(clock=clock)
        controller.connect(SimulatedTransport(clock))
        self.addCleanup(controller.disconnect)
        controller.tick(); controller.tick()
        controller.arm(0, 0); controller.tick()
        self.app.controller = controller
        self.app._render()
        self.app._pick_sky_direction(90, 45)
        self.app.aim(); controller.tick(); self.app._render()
        now[0] = .12
        self.app.disable()
        controller.tick(); self.app._render()
        self.assertEqual(controller.state.mode, 'OFF')
        self.assertAlmostEqual(float(self.app.start_position[1].get()), .96)


class SkyPlotPickingTests(unittest.TestCase):
    def test_visible_zenith_dot_can_be_picked_at_fractional_pixel_centres(self):
        plot = SkyPlot.__new__(SkyPlot)
        plot._geometry = (140, 122.5, 100)
        plot._coverage_valid = True
        for x, y in ((140, 122), (140, 123), (141, 122), (139, 123)):
            self.assertEqual(plot._direction_at(x, y), (0, 90))
        azimuth, elevation = plot._direction_at(140, 119)
        self.assertEqual(azimuth, 0)
        self.assertLess(elevation, 90)


if __name__ == '__main__': unittest.main()
