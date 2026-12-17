"""Keep a satellite across short gaps and preview the actual servo-space slew."""
from datetime import timedelta
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellite_tracking import GapSearch, Tracker, find_reentry
from satellite_forecast import forecast_next
from sky_geometry import Alignment, is_reachable
from slew_path import plan_slew


START = parse_utc('2026-11-08 12:00:00')


def satellite(norad, path):
    return SimpleNamespace(norad=norad, name=f'Sat {norad}',
                           position=Mock(side_effect=lambda lat, lon, moment:path((moment-START).total_seconds())))


class GapTrackingTests(unittest.TestCase):
    def setUp(self):
        self.seconds = 0.
        self.controller = SimpleNamespace(transport=object(), ready=True, pending=None,
            state=SimpleNamespace(mode='HOLD', pan=0, tilt=30), move=Mock(), stop=Mock(),
            command_error_revision=0, command_error='')
        self.tracker = Tracker(self.controller, lambda:self.seconds)
        self.original = satellite(1, lambda t:(90+3*t, 7 if 1.1 <= t < 4.4 else 60, 500))
        self.other = satellite(2, lambda t:(120, 55, 1000))
        self.satellites = {1:self.original, 2:self.other}
        self.tracker.start('nearest_distance')
        self.tick()
        self.assertEqual(self.tracker.target_id, 1)

    def tick(self, delta=0, **overrides):
        self.seconds += delta
        moment = START+timedelta(seconds=self.seconds)
        positions = tuple((sat,*sat.position(53,8,moment)) for sat in self.satellites.values())
        args = dict(satellites=self.satellites, positions=positions, positions_time=moment,
                    latitude=53, longitude=8, moment=moment, alignment=Alignment(), speed=8)
        args.update(overrides)
        self.tracker.tick(**args)

    def test_short_gap_prepositions_then_waits_and_resumes_same_satellite(self):
        self.tick(.2)
        plan = self.tracker.gap_plan
        self.assertIsNotNone(plan)
        self.assertEqual(self.tracker.target_id, 1)
        self.assertEqual(self.tracker.phase, 'repositioning')
        self.assertTrue(4.3 < (plan.at-START).total_seconds() < 4.6)
        self.assertLess(plan.angles[0], -12)
        self.assertEqual(plan.angles[1], 30)
        self.assertEqual(self.controller.move.call_args.args[:2], plan.angles)
        count = self.controller.move.call_count
        self.controller.state.pan, self.controller.state.tilt = plan.angles
        self.tick(.2)
        self.assertEqual(self.tracker.phase, 'gap_wait')
        self.assertEqual(self.controller.move.call_count, count)
        self.tick((plan.at-START).total_seconds()-self.seconds+.1)
        self.assertIsNone(self.tracker.gap_plan)
        self.assertEqual(self.tracker.target_id, 1)
        self.assertEqual(self.tracker.phase, 'following')
        self.controller.stop.assert_not_called()

    def test_background_gap_search_holds_then_reserves_the_same_target(self):
        search = GapSearch(lambda: self.seconds)
        self.addCleanup(search.close)
        self.tracker.gap_search = search
        proceed = Event()
        self.addCleanup(proceed.set)

        def delayed(*args):
            if not proceed.wait(3):
                raise TimeoutError('Test did not release gap search.')
            return find_reentry(*args)

        with patch('satellite_tracking.find_reentry', side_effect=delayed):
            self.tick(.2)
            self.tick(.2)
            self.assertEqual(self.tracker.phase, 'gap_search')
            self.assertEqual(self.tracker.target_id, 1)
            self.assertEqual(self.controller.move.call_count, 1)
            self.controller.stop.assert_called_once_with(laser_off=False)
            proceed.set()
            search.future.result(timeout=3)
            self.tick(.2)
        self.assertEqual(self.tracker.phase, 'repositioning')
        self.assertEqual(self.tracker.target_id, 1)
        self.assertEqual(self.controller.move.call_count, 2)

    def test_disabled_or_too_short_window_uses_the_next_candidate(self):
        for window in (0, 2):
            with self.subTest(window=window):
                self.setUp()
                self.tick(.2, gap_wait_seconds=window)
                self.assertEqual(self.tracker.target_id, 2)
                self.assertIsNone(self.tracker.gap_plan)

    def test_slow_slew_keeps_acquiring_the_original_after_it_reappears(self):
        self.tick(.2)
        plan = self.tracker.gap_plan
        # Leave the commanded pose on the original side, as a slow mount
        # would be when the satellite returns before the slew is complete.
        self.tick((plan.at-START).total_seconds()-self.seconds+.1)
        self.assertEqual(self.tracker.target_id, 1)
        self.assertEqual(self.tracker.phase, 'acquiring')
        self.tick(.2)
        self.assertEqual(self.tracker.target_id, 1)

    def test_a_horizon_setting_does_not_reserve_the_satellite(self):
        self.original.position.side_effect = lambda lat,lon,moment:(90, 60 if (moment-START).total_seconds() < 2 else -5, 500)
        self.tick(1.2)
        self.assertEqual(self.tracker.target_id, 2)
        self.assertIsNone(self.tracker.gap_plan)

    def test_failed_prediction_falls_back_instead_of_extending_the_wait(self):
        self.tick(.2)
        self.assertIsNotNone(self.tracker.gap_plan)
        self.original.position.side_effect = lambda *args:(90,7,500)
        self.tick(.2)
        self.assertEqual(self.tracker.target_id, 2)
        self.assertIsNone(self.tracker.gap_plan)

    def test_stop_clears_the_reservation_and_future_moves(self):
        self.tick(.2)
        self.tracker.stop()
        count = self.controller.move.call_count
        self.tick(1)
        self.assertFalse(self.tracker.active)
        self.assertIsNone(self.tracker.gap_plan)
        self.assertEqual(self.controller.move.call_count, count)
        self.controller.stop.assert_called_once()

    def test_selected_following_can_also_preposition_for_a_short_gap(self):
        self.tracker.stop(halt=False)
        self.tracker.start('selected', 1)
        self.tick(.2)
        self.assertEqual(self.tracker.target_id, 1)
        self.assertIsNotNone(self.tracker.gap_plan)

    def test_forecast_does_not_predict_a_handoff_that_gap_bridging_will_skip(self):
        args = dict(satellites=self.satellites, mode='nearest_distance', current_id=1, latitude=53, longitude=8,
                    start=START, alignment=Alignment(), speed=8, horizon_seconds=10, step_seconds=1)
        self.assertEqual(forecast_next(**args, gap_wait_seconds=0).norad, 2)
        self.assertIsNone(forecast_next(**args, gap_wait_seconds=15))


class SlewPlanningTests(unittest.TestCase):
    def test_slew_uses_motor_space_instead_of_drawing_across_the_missing_slice(self):
        alignment = Alignment()
        preview = plan_slew((-80,30), (85,-30), 120, alignment)
        self.assertEqual(preview.points[0], (170,60))
        self.assertEqual(preview.points[-1], (185,60))
        self.assertTrue(1.3 < preview.seconds < 2)
        self.assertLessEqual(len(preview.points), 120)
        self.assertGreater(max(el for az,el in preview.points), 80)
        self.assertTrue(all(is_reachable(az or 0,el,alignment) for az,el in preview.points))

    def test_long_slew_is_bounded_and_stationary_plan_has_no_line(self):
        preview = plan_slew((-134,82), (134,-85), .5, Alignment())
        self.assertLessEqual(len(preview.points), 120)
        self.assertTrue(536 <= preview.seconds < 537)
        still = plan_slew((0,0), (0,0), 8, Alignment())
        self.assertEqual(still.seconds, 0)
        self.assertEqual(still.points, ((None,90),))


if __name__ == '__main__':
    unittest.main()
