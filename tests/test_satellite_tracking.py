"""Continuous tracking obeys geometry, fresh snapshots and protocol state."""
from datetime import timedelta
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from controller import Controller
from satellite_tracking import Tracker
from simulator import SimulatedTransport
from sky_geometry import Alignment


START = parse_utc('2026-11-08 12:00:00')


class Clock:
    def __init__(self):
        self.t = 0.

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def satellite(norad=1, path=lambda seconds:(90-seconds, 60, 700)):
    return SimpleNamespace(norad=norad, name=f'Sat {norad}',
                           position=Mock(side_effect=lambda lat, lon, moment:path((moment-START).total_seconds())))


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.controller = SimpleNamespace(transport=object(), ready=True, pending=None,
            state=SimpleNamespace(mode='HOLD', pan=0, tilt=30),
            move=Mock(), stop=Mock(), command_error_revision=0, command_error='')
        self.tracker = Tracker(self.controller, self.clock)
        self.satellite = satellite()
        self.kwargs = dict(satellites={1:self.satellite}, positions=((self.satellite, 90, 60, 700),),
            positions_time=START, latitude=53, longitude=8, moment=START, alignment=Alignment(), speed=8)

    def tick(self, seconds=0, **kwargs):
        self.clock.advance(seconds)
        current = dict(self.kwargs, moment=START+timedelta(seconds=self.clock.t))
        current.update(kwargs)
        self.tracker.tick(**current)

    def test_start_is_explicit_and_requires_ready_enabled_controller(self):
        self.tick()
        self.controller.move.assert_not_called()
        for mode in ('OFF', 'PAUSED'):
            self.controller.state.mode = mode
            with self.assertRaises(RuntimeError):
                self.tracker.start('selected', 1)
        self.controller.state.mode = 'HOLD'
        self.tracker.start('selected', 1)
        self.controller.move.assert_not_called()
        self.tick()
        self.controller.move.assert_called_once_with(0., 30., 8., beam_mode=1)
        self.assertEqual(self.tracker.phase, 'following')

    def test_updates_are_limited_to_five_hz_and_wait_for_acknowledgement(self):
        self.tracker.start('selected', 1)
        self.tick()
        self.tick(.1)
        self.assertEqual(self.controller.move.call_count, 1)
        self.controller.pending = ('MOVE', .0)
        self.tick(.2)
        self.assertEqual(self.controller.move.call_count, 1)
        self.controller.pending = None
        self.tick()
        self.assertEqual(self.controller.move.call_count, 2)
        self.assertAlmostEqual(self.controller.move.call_args.args[0], .3)

    def test_handoffs_blank_even_short_moves_but_routine_following_keeps_beam_permission(self):
        other = satellite(2, path=lambda t:(89.6, 60, 600))
        self.kwargs['satellites'][2] = other
        self.satellite.position.side_effect = lambda *args:(90, 60, 500)
        self.tracker.start('nearest_distance')
        self.tick()
        self.assertEqual(self.controller.move.call_args.kwargs['beam_mode'], 1)
        self.tick(.2, positions=((other, 89.6, 60, 400), (self.satellite, 90, 60, 500)), positions_time=START+timedelta(seconds=.2))
        self.assertEqual(self.tracker.target_id, 2)
        self.assertEqual(self.controller.move.call_args.kwargs['beam_mode'], 0)
        self.controller.state.pan = .4
        other.position.side_effect = lambda lat, lon, at:(89.6-(at-START).total_seconds()*3, 60, 400)
        self.tick(.2, positions=((other, 89.6, 60, 400), (self.satellite, 90, 60, 500)), positions_time=START+timedelta(seconds=.4))
        self.assertEqual(self.controller.move.call_args.kwargs['beam_mode'], 1)

    def test_mobile_can_keep_a_live_target_until_a_fresh_ranking_arrives(self):
        nearer = satellite(2, path=lambda t:(91, 60, 400))
        self.kwargs['satellites'][2] = nearer
        self.tracker.start('nearest_distance')
        self.tick()
        old_order = ((nearer, 91, 60, 400), (self.satellite, 90, 60, 700))
        self.tick(2.2, positions=old_order, keep_target_on_delay=True)
        self.assertTrue(self.tracker.active)
        self.assertEqual(self.tracker.target_id, 1)
        self.assertAlmostEqual(self.controller.move.call_args.args[0], 2.2)
        self.tick(.3, positions=old_order, positions_time=START+timedelta(seconds=2.5), keep_target_on_delay=True)
        self.assertEqual(self.tracker.target_id, 2)

    def test_acquired_moving_target_does_not_blank_on_each_tracking_update(self):
        self.satellite.position.side_effect = lambda lat, lon, at:(90-(at-START).total_seconds()*3, 60, 700)
        self.tracker.start('selected', 1)
        for _ in range(5):
            self.tick(.2)
            # Simulate following the prior commanded point, with a normal report delay.
            target = self.controller.move.call_args.args[:2]
            self.controller.state.pan, self.controller.state.tilt = target
        self.assertEqual(self.controller.move.call_args.kwargs['beam_mode'], 1)

    def test_slewing_to_the_other_pan_branch_reacquires_the_same_target(self):
        self.controller.state.pan = -134
        self.satellite.position.side_effect = lambda *args:(224, 60, 700)
        self.tracker.start('selected', 1)
        self.tick()
        self.controller.move.assert_called_with(-134, 30, 8, beam_mode=1)
        self.satellite.position.side_effect = lambda *args:(224.1, 60, 700)
        self.tick(.2)
        pan, tilt, speed = self.controller.move.call_args.args
        self.assertAlmostEqual(pan, 45.9)
        self.assertEqual((tilt, speed), (-30, 8))
        self.assertEqual(self.controller.move.call_args.kwargs['beam_mode'], 0)
        self.assertEqual((self.tracker.target_id, self.tracker.phase), (1, 'acquiring'))

    def test_servo_limit_lookahead_stops_once_and_waits_without_clamping(self):
        self.satellite.position.side_effect = lambda lat, lon, moment: (90, 60, 700)
        self.tracker.start('selected', 1)
        self.tick()
        # Present elevation is reachable, but the next second crosses the
        # positive tilt limit. No edge-clamped MOVE is sent.
        self.satellite.position.side_effect = lambda lat, lon, moment: (90, 9-(moment-START).total_seconds()*2, 700)
        self.tick(.2)
        self.assertTrue(self.tracker.active)
        self.assertEqual(self.tracker.phase, 'waiting')
        self.assertEqual(self.controller.move.call_count, 1)
        self.controller.stop.assert_called_once()
        self.tick(.2)
        self.controller.stop.assert_called_once()
        # A reachable later portion can be acquired without ever resuming a
        # paused device or sending coordinates outside the valid range.
        self.satellite.position.side_effect = lambda *args:(100, 60, 700)
        self.tick(.2)
        self.assertEqual(self.controller.move.call_count, 2)
        self.assertEqual(self.tracker.phase, 'acquiring')

    def test_fast_zenith_pan_and_insufficient_speed_wait_instead_of_flipping(self):
        self.satellite.position.side_effect = lambda lat, lon, moment:(90-(moment-START).total_seconds()*20, 89, 700)
        self.tracker.start('selected', 1)
        self.tick()
        self.controller.move.assert_not_called()
        self.assertTrue(self.tracker.active)
        self.assertIn('speed', self.tracker.status)

    def test_below_horizon_waits_and_bad_orbit_ends_the_session(self):
        self.tracker.start('selected', 1)
        self.satellite.position.side_effect = lambda *args:(90, -1, 700)
        self.tick()
        self.assertTrue(self.tracker.active)
        self.assertIn('horizon', self.tracker.status)
        self.satellite.position.side_effect = ValueError('Satellite position unavailable')
        self.tick(.2)
        self.assertFalse(self.tracker.active)
        self.assertIn('position unavailable', self.tracker.status)
        self.controller.move.assert_not_called()

    def test_selected_missing_and_invalid_context_end_tracking(self):
        for overrides in ({'satellites':{}}, {'speed':float('nan')}, {'latitude':91}, {'alignment':None}):
            with self.subTest(overrides=overrides):
                self.tracker.start('selected', 1)
                self.tick(.2, **overrides)
                self.assertFalse(self.tracker.active)
        self.controller.move.assert_not_called()

    def test_controller_pause_and_rejection_never_automatically_resume(self):
        self.tracker.start('selected', 1)
        self.tick()
        self.controller.state.mode = 'PAUSED'
        self.controller.state.reason = 'TIMEOUT'
        self.tick(.2)
        self.assertFalse(self.tracker.active)
        self.assertIn('Uno paused (TIMEOUT)', self.tracker.status)
        self.controller.state.mode = 'HOLD'
        self.tick(.2)
        self.assertEqual(self.controller.move.call_count, 1)
        self.tracker.start('selected', 1)
        self.tick(.2)
        self.controller.command_error_revision += 1
        self.controller.command_error = 'ARGUMENTS'
        self.tick(.2)
        self.assertFalse(self.tracker.active)
        self.assertIn('ARGUMENTS', self.tracker.status)
        self.controller.stop.assert_called_once()

    def test_static_target_deadband_and_speed_change(self):
        self.satellite.position.side_effect = lambda *args:(90, 60, 700)
        self.tracker.start('selected', 1)
        self.tick()
        self.tick(.2)
        self.assertEqual(self.controller.move.call_count, 1)
        self.tick(.2, speed=12)
        self.assertEqual(self.controller.move.call_count, 2)
        self.assertEqual(self.controller.move.call_args.args[-1], 12)

    def test_nearest_modes_rank_all_reachable_objects_then_recheck_now(self):
        below = satellite(2, lambda seconds:(90, -10, 100))
        missing = satellite(3, lambda seconds:(90, 7, 200))
        fast = satellite(4, lambda seconds:(90-seconds*20, 85, 300))
        valid = satellite(5, lambda seconds:(90, 70, 800))
        kwargs = dict(satellites={sat.norad:sat for sat in (self.satellite, below, missing, fast, valid)},
            positions=((below, 90, -10, 100), (missing, 90, 7, 200), (fast, 90, 85, 300),
                       (valid, 90, 70, 800), (self.satellite, 90, 60, 700)))
        self.tracker.start('nearest_zenith')
        self.tick(**kwargs)
        self.assertEqual(self.tracker.target_id, 5)
        below.position.assert_not_called()
        missing.position.assert_not_called()
        self.tracker.stop()
        self.tracker.start('nearest_distance')
        self.tick(.2, **kwargs)
        self.assertEqual(self.tracker.target_id, 1)

    def test_nearest_stale_snapshot_halts_and_requires_a_new_start(self):
        self.tracker.start('nearest_distance')
        self.tick()
        self.tick(2.01)
        self.assertFalse(self.tracker.active)
        self.controller.stop.assert_called_once()
        self.tick(.2, positions_time=START+timedelta(seconds=2.21))
        self.assertEqual(self.controller.move.call_count, 1)

    def test_nearest_waits_for_first_snapshot_and_empty_reachable_pool(self):
        self.tracker.start('nearest_distance')
        self.tick(positions_time=None)
        self.assertTrue(self.tracker.active)
        self.tick(.2, positions=())
        self.assertTrue(self.tracker.active)
        self.assertEqual(self.tracker.phase, 'waiting')
        self.controller.move.assert_not_called()

    def test_stop_can_leave_global_stop_to_the_calling_ui(self):
        self.tracker.start('selected', 1)
        self.tick()
        self.tracker.stop(halt=False)
        self.assertFalse(self.tracker.active)
        self.controller.stop.assert_not_called()
        self.tick(.2)
        self.assertEqual(self.controller.move.call_count, 1)


class ProtocolTrackingTests(unittest.TestCase):
    def test_retargeted_motion_and_global_stop_with_real_controller(self):
        clock = Clock()
        controller = Controller(clock=clock)
        transport = SimulatedTransport(clock)
        controller.connect(transport)
        controller.tick(); controller.tick()
        controller.arm(0, 30)
        controller.tick()
        tracker = Tracker(controller, clock)
        sat = satellite(path=lambda seconds:(90-seconds*2, 60, 700))
        tracker.start('selected', 1)
        for _ in range(100):
            clock.advance(.02)
            controller.tick()
            tracker.tick(satellites={1:sat}, positions=(), positions_time=None, latitude=53, longitude=8,
                         moment=START+timedelta(seconds=clock.t), alignment=Alignment(), speed=8)
        self.assertTrue(tracker.active)
        self.assertIn(controller.state.mode, {'HOLD', 'MOVING'})
        self.assertGreater(controller.state.pan, 3)
        self.assertAlmostEqual(controller.state.target_pan, 4, delta=.4)
        tracker.stop()
        controller.tick()
        self.assertEqual(controller.state.mode, 'HOLD')
        held = controller.state.pan
        for _ in range(50):
            clock.advance(.02); controller.tick()
        self.assertEqual(controller.state.pan, held)


if __name__ == '__main__':
    unittest.main()
