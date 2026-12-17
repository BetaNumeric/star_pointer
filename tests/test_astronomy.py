"""Offline coordinate checks, including independent Astropy/ERFA fixtures."""
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import (CONSTELLATIONS, J2000, PATTERNS, days_since_j2000,
                       equatorial_to_horizontal, load_stars, local_sidereal_degrees,
                       observer_coordinates, parse_utc, sky_positions, star_direction)


def vector(azimuth, elevation):
    az, el = math.radians(azimuth), math.radians(elevation)
    return (math.cos(el)*math.sin(az), math.cos(el)*math.cos(az), math.sin(el))


class AstronomyTests(unittest.TestCase):
    def test_catalog_is_consistent_and_has_every_guide_endpoint(self):
        stars = load_stars()
        ids = {s.hip for s in stars}
        self.assertEqual(len(stars), 919)
        self.assertEqual(len(ids), len(stars))
        for star in stars:
            self.assertLessEqual(star.magnitude, 4.5)
            self.assertIn(star.constellation, CONSTELLATIONS)
            self.assertTrue(all(math.isfinite(v) for v in star.vector + star.velocity))
            self.assertAlmostEqual(math.hypot(*star.vector), 1, places=10)
        self.assertTrue({hip for paths in PATTERNS.values() for path in paths for hip in path} <= ids)
        self.assertEqual(stars[0].name, 'Sirius')

    def test_independent_astropy_fixtures_within_point_zero_two_degrees(self):
        reference = json.loads(Path(__file__).with_name('star_reference.json').read_text(encoding='utf-8'))
        stars = {star.hip: star for star in load_stars()}
        for case in reference['cases']:
            with self.subTest(hip=case['hip'], utc=case['utc'], latitude=case['latitude']):
                actual = star_direction(stars[case['hip']], case['latitude'], case['longitude'], parse_utc(case['utc']))
                a, b = vector(*actual), vector(case['azimuth'], case['elevation'])
                separation = math.degrees(2*math.asin(min(1, math.dist(a, b)/2)))
                self.assertLess(separation, .02)

    def test_cardinal_directions_and_zenith_at_equator(self):
        for ra, dec, expected in ((90, 0, (90, 0)), (270, 0, (270, 0)),
                                  (0, 90, (0, 0)), (0, -90, (180, 0))):
            actual = equatorial_to_horizontal(ra, dec, 0, 0)
            for value, goal in zip(actual, expected):
                self.assertAlmostEqual(value, goal, places=8)
        self.assertAlmostEqual(equatorial_to_horizontal(0, 0, 0, 0)[1], 90)
        self.assertAlmostEqual(equatorial_to_horizontal(180, 0, 0, 0)[1], -90)

    def test_east_longitude_advances_sidereal_time_and_earth_rotates(self):
        self.assertAlmostEqual(local_sidereal_degrees(J2000, 0), 280.46061837)
        self.assertAlmostEqual((local_sidereal_degrees(J2000, 30) - local_sidereal_degrees(J2000, 0)) % 360, 30)
        advance = (local_sidereal_degrees(J2000 + timedelta(hours=1), 0) - local_sidereal_degrees(J2000, 0)) % 360
        self.assertAlmostEqual(advance, 15.04106864, places=6)

    def test_explicit_utc_and_offset_represent_the_same_instant(self):
        expected = parse_utc('2026-11-08 22:00:00')
        self.assertEqual(expected, parse_utc('2026-11-08T22:00:00Z'))
        self.assertEqual(expected, parse_utc('2026-11-08T23:00:00+01:00'))
        self.assertEqual(expected.tzinfo, timezone.utc)
        self.assertEqual(days_since_j2000(J2000), 0)
        with self.assertRaises(ValueError):
            days_since_j2000(datetime(2026, 11, 8))

    def test_invalid_observer_and_times_are_rejected(self):
        for lat, lon in (('', '13'), ('nan', 0), (0, 'inf'), (91, 0), (-91, 0), (0, 181), (0, -181)):
            with self.subTest(lat=lat, lon=lon), self.assertRaises(ValueError):
                observer_coordinates(lat, lon)
        for text in ('', 'tomorrow', '2026-02-30 10:00:00', '1899-12-31', '2101-01-01'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_utc(text)
        self.assertEqual(observer_coordinates('-90', '-180'), (-90, -180))

    def test_sky_positions_include_both_hemispheres_and_stay_finite_at_poles(self):
        for lat in (90, -90):
            positions = sky_positions(lat, 180, J2000)
            self.assertEqual(len(positions), len(load_stars()))
            self.assertTrue(any(el < 0 for star, az, el in positions))
            self.assertTrue(any(el > 0 for star, az, el in positions))
            self.assertTrue(all(0 <= az < 360 and -90 <= el <= 90 for star, az, el in positions))


if __name__ == '__main__':
    unittest.main()
