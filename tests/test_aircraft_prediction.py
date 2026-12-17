"""Aircraft forecast units, geometry, age and missing-motion behavior."""
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aircraft import Aircraft, ground_distance, horizontal, parse_aircraft
from aircraft_prediction import prediction_path, projected_aircraft
from astronomy import UTC

NOW = datetime(2026, 11, 13, 12, tzinfo=UTC)


def plane(**changes):
    value = Aircraft('abcdef', 'TEST', '', 'A320', 0, 0, 10, 'GNSS', NOW,
                      speed_knots=60, track_degrees=90)
    return replace(value, **changes)


class AircraftPredictionTests(unittest.TestCase):
    def test_parser_retains_true_ground_track_and_prefers_geometric_vertical_rate(self):
        payload = dict(now=NOW.timestamp()*1000, ac=[dict(hex='abcdef', lat=0, lon=0, alt_geom=10000,
            seen_pos=1, gs=210, track=0, mag_heading=180, geom_rate=640, baro_rate=-640)])
        value = parse_aircraft(payload)[0][0]
        self.assertEqual((value.speed_knots, value.track_degrees, value.vertical_rate_fpm), (210, 0, 640))
        payload['ac'][0].update(geom_rate=None, track=360)
        value = parse_aircraft(payload)[0][0]
        self.assertEqual(value.track_degrees, 0)
        self.assertEqual(value.vertical_rate_fpm, -640)

    def test_bad_optional_motion_does_not_discard_an_aircraft_or_use_its_heading(self):
        rows, _ = parse_aircraft(dict(now=NOW.timestamp(), ac=[dict(hex='abcdef', lat=0, lon=0,
            alt_geom=10000, seen_pos=0, gs=None, track=float('nan'), mag_heading=90,
            geom_rate='bad', baro_rate=float('inf'))]))
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0].track_degrees)
        self.assertIsNone(rows[0].vertical_rate_fpm)
        self.assertFalse(prediction_path(rows[0], 0, 0, NOW, 60))

    def test_ground_speed_knots_and_true_track_have_the_expected_distance_and_bearing(self):
        original = plane()
        east = projected_aircraft(original, 60)
        self.assertAlmostEqual(ground_distance(east, original.latitude, original.longitude), 1.852, places=6)
        self.assertAlmostEqual(east.latitude, 0)
        self.assertGreater(east.longitude, 0)
        north = projected_aircraft(plane(track_degrees=0), 60)
        self.assertGreater(north.latitude, 0)
        self.assertAlmostEqual(north.longitude, 0)
        self.assertEqual(original.longitude, 0)
        self.assertEqual(east.observed, original.observed)

    def test_climb_and_descent_use_feet_per_minute_and_missing_rate_holds_altitude(self):
        self.assertAlmostEqual(projected_aircraft(plane(vertical_rate_fpm=600), 60).altitude_km, 10.18288)
        self.assertAlmostEqual(projected_aircraft(plane(vertical_rate_fpm=-1200), 60).altitude_km, 9.63424)
        self.assertEqual(projected_aircraft(plane(), 60).altitude_km, 10)

    def test_longitude_wrap_and_polar_positions_stay_finite(self):
        for latitude in (0, 89.999, -89.999):
            result = projected_aircraft(plane(latitude=latitude, longitude=179.99, speed_knots=500), 300)
            self.assertTrue(all(math.isfinite(v) for v in (result.latitude, result.longitude, result.altitude_km)))
            self.assertTrue(-180 <= result.longitude <= 180)
            self.assertTrue(-90 <= result.latitude <= 90)
        self.assertLess(projected_aircraft(plane(longitude=179.99, speed_knots=500), 300).longitude, 0)

    def test_endpoint_is_seconds_from_now_and_accounts_for_report_age(self):
        value = plane(observed=NOW-timedelta(seconds=12))
        path = prediction_path(value, 0, 0, NOW, 60)
        expected = horizontal(projected_aircraft(value, 72), 0, 0)
        for actual, wanted in zip(path[-1], expected):
            self.assertAlmostEqual(actual, wanted)
        self.assertLessEqual(len(path), 33)

    def test_missing_or_stationary_motion_and_expired_reports_have_no_vector(self):
        for value in (plane(track_degrees=None), plane(speed_knots=None), plane(speed_knots=0),
                      plane(observed=NOW-timedelta(seconds=31)), plane(observed=NOW+timedelta(seconds=6))):
            self.assertEqual(prediction_path(value, 0, 0, NOW, 60), ())
        for seconds in (0, 4, 301, float('nan')):
            with self.assertRaises(ValueError):
                prediction_path(plane(), 0, 0, NOW, seconds)

    def test_a_low_inbound_climbing_aircraft_can_cross_the_observer_horizon(self):
        value = plane(longitude=1, altitude_km=.3, speed_knots=250, track_degrees=270, vertical_rate_fpm=2000)
        path = prediction_path(value, 0, 0, NOW, 60)
        self.assertLess(path[0][1], 0)
        self.assertGreater(path[-1][1], 0)
        self.assertLess(path[-1][2], path[0][2])


if __name__ == '__main__':
    unittest.main()
