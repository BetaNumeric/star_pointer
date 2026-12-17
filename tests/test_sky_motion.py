"""Display motion is continuous across snapshots, wrap, zenith and stale data."""
import json
import math
from datetime import timedelta
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellites import parse_catalog
from sky_motion import SkyMotion, vector
from sky_view import SkyPlot


class StarMarkerRefreshTests(unittest.TestCase):
    def setUp(self):
        self.plot = SkyPlot.__new__(SkyPlot)
        self.plot._motion = {'star': SkyMotion(predict=True)}
        self.plot._live_motion = True
        self.plot.stars = ()
        self.plot._draw_stars = Mock()
        self.star = SimpleNamespace(hip=1)
        self.start = parse_utc('2026-12-02 00:00:00')

    def update(self, seconds, elevation=45):
        self.plot.set_stars(((self.star, 90 + seconds, elevation),),
                            sample_time=self.start + timedelta(seconds=seconds))

    def test_live_updates_retain_markers_and_update_motion(self):
        self.update(0)
        self.update(1)
        self.plot._draw_stars.assert_called_once()
        point = self.plot._motion['star'].points[1]
        self.assertEqual(point.stamp, (self.start + timedelta(seconds=1)).timestamp())
        self.assertTrue(any(point.velocity))

    def test_horizon_crossing_and_observer_reset_rebuild_markers(self):
        self.update(0)
        self.update(1, elevation=-1)
        self.assertEqual(self.plot._draw_stars.call_count, 2)
        self.plot._motion['star'].clear()
        self.update(2, elevation=-2)
        self.assertEqual(self.plot._draw_stars.call_count, 3)

    def test_stale_snapshot_snaps_retained_markers_and_manual_time_rebuilds(self):
        self.update(0)
        self.update(10)
        self.plot._draw_stars.assert_called_once()
        self.assertAlmostEqual(self.plot._motion['star'].sample(1)[0], 100)
        self.assertGreater(self.plot._motion['star'].active_until, 0)
        self.plot._live_motion = False
        self.update(11)
        self.assertEqual(self.plot._draw_stars.call_count, 2)


class SkyMotionTests(unittest.TestCase):
    def setUp(self):
        self.clock = [0.]
        self.motion = SkyMotion(predict=True, clock=lambda: self.clock[0])

    def update(self, az, el=45, at=None):
        self.motion.update(((1, az, el, 1000),), stamp=self.clock[0] if at is None else at)

    def test_updates_are_continuous_and_keep_moving_between_seconds(self):
        self.update(90)
        self.clock[0] = 1
        before = self.motion.sample(1)
        self.update(91)
        self.assertEqual(self.motion.sample(1), before)
        positions = [self.motion.sample(1, now=t)[0] for t in (1.1, 1.2, 1.4, 1.6, 1.8)]
        self.assertTrue(all(b > a for a, b in zip(positions, positions[1:])))
        self.clock[0] = 2
        before = self.motion.sample(1)
        self.update(92)
        self.assertEqual(self.motion.sample(1), before)

    def test_azimuth_wrap_takes_the_short_route(self):
        self.update(359)
        self.clock[0] = 1
        self.update(1)
        self.assertAlmostEqual(self.motion.sample(1, now=1.5)[0], 2, delta=.01)

    def test_zenith_crossing_remains_finite_and_passes_overhead(self):
        motion = SkyMotion(blend=1, clock=lambda: self.clock[0])
        motion.update(((1, 90, 89),))
        self.clock[0] = 1
        motion.update(((1, 270, 89),))
        az, el, distance = motion.sample(1, now=1.5)
        self.assertTrue(all(math.isfinite(v) for v in (az, el, distance)))
        self.assertAlmostEqual(el, 90)

    def test_prediction_stops_if_snapshots_stop(self):
        self.update(90)
        self.clock[0] = 1
        self.update(91)
        self.assertEqual(self.motion.sample(1, now=2.5), self.motion.sample(1, now=100))

    def test_manual_changes_backwards_clocks_and_long_gaps_snap(self):
        self.update(90)
        for at in (-1, 10):
            self.clock[0] = at
            self.update(180, at=at)
            self.assertAlmostEqual(self.motion.sample(1)[0], 180)
        self.motion.update(((1, 270, 45, 1000),), smooth=False)
        self.assertAlmostEqual(self.motion.sample(1)[0], 270)
        self.motion.clear()
        self.assertIsNone(self.motion.sample(1))

    def test_removed_objects_disappear_and_rediscovered_objects_start_fresh(self):
        self.update(90)
        self.motion.update(())
        self.assertIsNone(self.motion.sample(1))
        self.clock[0] = 1
        self.update(270)
        self.assertAlmostEqual(self.motion.sample(1)[0], 270)

    def test_selection_redraws_do_not_restart_a_transition(self):
        self.update(90)
        self.clock[0] = 1
        self.update(91)
        self.clock[0] = 1.1
        before = self.motion.sample(1)
        self.update(91, at=1)
        self.assertEqual(self.motion.sample(1), before)
        self.assertEqual(self.motion.points[1].received, 1)

    def test_aircraft_ease_to_ten_second_reports_without_predicting_a_route(self):
        motion = SkyMotion(blend=.6, max_gap=30, clock=lambda: self.clock[0])
        motion.update(((1, 90, 45, 100),))
        self.clock[0] = 10
        motion.update(((1, 100, 50, 110),))
        self.assertAlmostEqual(motion.sample(1)[0], 90)
        self.assertTrue(90 < motion.sample(1, now=10.3)[0] < 100)
        self.assertAlmostEqual(motion.sample(1, now=10.6)[0], 100)
        self.assertEqual(motion.sample(1, now=11), motion.sample(1, now=100))

    def test_motion_matches_independent_sgp4_samples_between_updates(self):
        records = json.loads(Path(__file__).with_name('data').joinpath('satellite_omm.json').read_text())
        satellite = next(iter(parse_catalog(records).values()))
        start = parse_utc('2019-12-09 20:42:00')
        for second in (0, 1, 2):
            self.clock[0] = second
            self.motion.update(((1, *satellite.position(53.073635, 8.806422, start+timedelta(seconds=second))),), stamp=second)
        actual = satellite.position(53.073635, 8.806422, start+timedelta(seconds=2.5))
        estimated = self.motion.sample(1, now=2.5)
        a, b = vector(*actual[:2]), vector(*estimated[:2])
        error = math.degrees(math.acos(max(-1, min(1, sum(x*y for x, y in zip(a, b))))))
        self.assertLess(error, .02)
        self.assertLess(abs(actual[2]-estimated[2]), .1)


if __name__ == '__main__':
    unittest.main()
