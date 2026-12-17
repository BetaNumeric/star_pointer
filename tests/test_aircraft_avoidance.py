"""Aircraft exclusion uses angular distance, including wrap and zenith geometry."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aircraft_avoidance import angular_distance, exclusion_boundary, visible_exclusion_boundary, beam_directions, blocking_aircraft
from sky_geometry import Alignment


class AircraftAvoidanceTests(unittest.TestCase):
    def test_wrap_zenith_and_opposite_directions(self):
        self.assertAlmostEqual(angular_distance((359, 0), (1, 0)), 2)
        self.assertAlmostEqual(angular_distance((None, 90), (250, 90)), 0)
        self.assertAlmostEqual(angular_distance((0, 0), (180, 0)), 180)
        self.assertAlmostEqual(angular_distance((90, 45), (90, 40)), 5)

    def test_display_boundaries_have_the_exact_radius_at_all_sky_positions(self):
        for center in ((359, 45), (0, 2), (90, 89), (None, 90)):
            for radius in (.5, 5, 30):
                for point in exclusion_boundary(*center, radius):
                    self.assertAlmostEqual(angular_distance(center, point), radius, places=7)

    def test_exclusion_cones_can_overlap_the_sky_from_below_the_horizon(self):
        plane = SimpleNamespace(name='TEST')
        self.assertIs(blocking_aircraft(((plane, 90, 45, 10),), ((90, 40),), 5), plane)
        self.assertIsNone(blocking_aircraft(((plane, 90, 45, 10),), ((90, 39),), 5))
        self.assertIs(blocking_aircraft(((plane, 90, -1, 100),), ((90, 0),), 5), plane)
        self.assertIsNone(blocking_aircraft(((plane, 90, -10, 100),), ((90, 0),), 5))

    def test_clipped_zones_close_on_the_horizon_without_covering_unrelated_sky(self):
        for center in ((359, -2), (90, 2), (0, -29)):
            radius = 30 if center[1] == -29 else 5
            boundary = visible_exclusion_boundary(*center, radius)
            self.assertTrue(boundary)
            self.assertTrue(all(el >= 0 for az, el in boundary))
            self.assertTrue(all(angular_distance(center, point) <= radius+1e-5 for point in boundary))
        self.assertEqual(visible_exclusion_boundary(0, -10, 5), ())

    def test_lookahead_detects_a_fast_entry_before_the_reported_beam_reaches_it(self):
        state = SimpleNamespace(pan=0, tilt=0, target_pan=0, target_tilt=60, mode='MOVING')
        rays = beam_directions(state, Alignment(), 60)
        plane = SimpleNamespace(name='AHEAD')
        self.assertGreater(angular_distance(rays[0], (90, 80)), 5)
        self.assertIs(blocking_aircraft(((plane, 90, 80, 10),), rays, 5), plane)
        self.assertTrue(all(72 <= el <= 90 for az, el in rays))

    def test_stationary_state_and_proposed_move_are_checked_separately(self):
        state = SimpleNamespace(pan=0, tilt=0, target_pan=0, target_tilt=60, mode='HOLD')
        self.assertTrue(all(el == 90 for az, el in beam_directions(state, Alignment(), 60)))
        self.assertTrue(any(el < 90 for az, el in beam_directions(state, Alignment(), 60, (0, 60))))

    def test_a_grazing_crossing_between_direction_samples_is_not_missed(self):
        plane = SimpleNamespace(name='BETWEEN')
        rays = ((89.3, 45.49), (90.7, 45.49))
        self.assertTrue(all(angular_distance(ray, (90, 45)) > .5 for ray in rays))
        self.assertIs(blocking_aircraft(((plane, 90, 45, 10),), rays, .5), plane)


if __name__ == '__main__':
    unittest.main()
