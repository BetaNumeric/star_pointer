"""Geographic direction, servo reachability and plot-coverage regressions."""
from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controller import LIMITS
from sky_geometry import (Alignment, UnreachableDirection, coverage_sectors,
                          is_reachable, mount_to_sky, sky_to_mount)


class SkyGeometryTests(unittest.TestCase):
    def setUp(self):
        self.alignment = Alignment()

    def assertDirectionEqual(self, actual, expected):
        if expected[0] is None:
            self.assertIsNone(actual[0])
        else:
            difference = (actual[0]-expected[0]+180) % 360 - 180
            self.assertAlmostEqual(difference, 0, places=8)
        self.assertAlmostEqual(actual[1], expected[1], places=8)

    def test_documented_east_west_and_zenith(self):
        for pan in (LIMITS[0][0], 0, LIMITS[0][1]):
            self.assertDirectionEqual(mount_to_sky(pan, 0, self.alignment), (None, 90))
        self.assertDirectionEqual(mount_to_sky(0, 45, self.alignment), (90, 45))
        self.assertDirectionEqual(mount_to_sky(0, -45, self.alignment), (270, 45))
        self.assertEqual(sky_to_mount(90, 45, self.alignment), (0, 45))
        self.assertEqual(sky_to_mount(270, 45, self.alignment), (0, -45))
        self.assertEqual(mount_to_sky(0, 1e-10, self.alignment)[0], 90)

    def test_pan_rotation_and_reference_heading_are_configurable(self):
        self.assertDirectionEqual(mount_to_sky(30, 45, Alignment(90, False)), (60, 45))
        self.assertDirectionEqual(mount_to_sky(30, 45, Alignment(90, True)), (120, 45))
        self.assertDirectionEqual(mount_to_sky(30, -45, Alignment(350, True)), (200, 45))
        self.assertDirectionEqual(mount_to_sky(-20, 45, Alignment(350, False)), (10, 45))

    def test_exact_pan_and_tilt_endpoints_are_reachable(self):
        for pan in LIMITS[0]:
            for tilt in LIMITS[1]:
                azimuth, elevation = mount_to_sky(pan, tilt, self.alignment)
                actual = sky_to_mount(azimuth, elevation, self.alignment, preferred_pan=pan)
                self.assertAlmostEqual(actual[0], pan)
                self.assertAlmostEqual(actual[1], tilt)

    def test_wider_pan_closes_both_slices_at_eight_degrees_and_above(self):
        for alignment in (Alignment(), Alignment(350, True), Alignment(4, False)):
            for azimuth in range(360):
                for elevation in (8, 45, 89.99):
                    self.assertTrue(is_reachable(azimuth, elevation, alignment), (alignment, azimuth, elevation))

    def test_overlap_lets_the_mount_keep_its_current_tilt_branch(self):
        self.assertEqual(sky_to_mount(0, 45, self.alignment, preferred_pan=89), (90, 45))
        self.assertEqual(sky_to_mount(0, 45, self.alignment, preferred_pan=-89), (-90, -45))
        self.assertEqual(sky_to_mount(0, 6, self.alignment, preferred_pan=89), (-90, -84))

    def test_elevation_floor_depends_on_tilt_branch(self):
        self.assertEqual(sky_to_mount(90, 8, self.alignment), (0, 82))
        self.assertEqual(sky_to_mount(270, 5, self.alignment), (0, -85))
        for azimuth, floor in ((90, 8), (270, 5)):
            for elevation in (0, floor-0.001):
                with self.subTest(azimuth=azimuth, elevation=elevation):
                    with self.assertRaisesRegex(UnreachableDirection, f'{floor}°'):
                        sky_to_mount(azimuth, elevation, self.alignment)
        self.assertFalse(is_reachable(90, 6, self.alignment))
        self.assertTrue(is_reachable(270, 6, self.alignment))

    def test_zenith_accepts_every_azimuth_and_preserves_preferred_pan(self):
        for alignment in (Alignment(), Alignment(0, True), Alignment(360, False)):
            for azimuth in (0, 178, 270, 358, 360):
                self.assertEqual(sky_to_mount(azimuth, 90, alignment, preferred_pan=42), (42, 0))
                self.assertTrue(is_reachable(azimuth, 90, alignment))
        self.assertEqual(sky_to_mount(0, 90, self.alignment, -1000), (-134, 0))
        self.assertEqual(sky_to_mount(0, 90, self.alignment, 1000), (134, 0))

    def test_complete_mount_grid_round_trips_in_both_pan_directions(self):
        for alignment in (Alignment(90, False), Alignment(353, True), Alignment(0, False)):
            for pan in (-134, -90, -60, -5, 0, 3, 45, 90, 134):
                for tilt in (-85, -70, -1, 1, 35, 82):
                    with self.subTest(alignment=alignment, pan=pan, tilt=tilt):
                        direction = mount_to_sky(pan, tilt, alignment)
                        actual = sky_to_mount(*direction, alignment, preferred_pan=pan)
                        self.assertAlmostEqual(actual[0], pan, places=8)
                        self.assertAlmostEqual(actual[1], tilt, places=8)
                        self.assertDirectionEqual(mount_to_sky(*actual, alignment), direction)

    def test_plotted_sectors_match_inverse_reachability_including_wrapped_sectors(self):
        self.assertEqual(coverage_sectors(self.alignment), ((316, 268, 8), (136, 268, 5)))
        for alignment in (self.alignment, Alignment(4, True), Alignment(350, False)):
            for azimuth in range(0, 360, 3):
                for elevation in (0, 4.999, 5, 6, 7.999, 8, 30, 89.999, 90):
                    plotted = elevation == 90 or any(
                        elevation >= floor and (azimuth-start) % 360 <= span
                        for start, span, floor in coverage_sectors(alignment))
                    self.assertEqual(is_reachable(azimuth, elevation, alignment), plotted,
                                     (alignment, azimuth, elevation))

    def test_rotation_wrap_and_360_input_are_normalized(self):
        alignment = Alignment(360, True)
        self.assertEqual(alignment.reference_azimuth, 0)
        self.assertEqual(sky_to_mount(360, 45, alignment), (0, 45))
        self.assertEqual(sky_to_mount(0, 45, alignment), (0, 45))
        self.assertDirectionEqual(mount_to_sky(-30, 45, alignment), (330, 45))

    def test_nonfinite_and_out_of_range_input_is_rejected(self):
        for azimuth, elevation in ((-0.001, 45), (360.001, 45), (90, -0.001),
                                   (90, 90.001), (math.nan, 45), (90, math.inf),
                                   ('invalid', 45), (90, None)):
            with self.subTest(azimuth=azimuth, elevation=elevation):
                with self.assertRaises(ValueError):
                    sky_to_mount(azimuth, elevation, self.alignment)
                with self.assertRaises(ValueError):
                    is_reachable(azimuth, elevation, self.alignment)
        for reference in (-1, 361, math.nan, math.inf, None):
            with self.assertRaises(ValueError): Alignment(reference)
        with self.assertRaises(ValueError): Alignment(90, 1)
        with self.assertRaises(ValueError): sky_to_mount(90, 45, None)
        with self.assertRaises(ValueError): sky_to_mount(90, 90, self.alignment, math.inf)
        for pan, tilt in ((-134.001, 0), (134.001, 0), (0, 82.001), (math.nan, 0), (0, math.inf)):
            with self.assertRaises(ValueError): mount_to_sky(pan, tilt, self.alignment)


if __name__ == '__main__': unittest.main()
