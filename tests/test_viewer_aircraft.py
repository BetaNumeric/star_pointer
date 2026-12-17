"""Viewer aircraft snapshots reuse the live feed and never enter mount simulation."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aircraft import Aircraft, AircraftFeed, AircraftResult
from astronomy import UTC
from orbit_visualizer import ground_position
from viewer_aircraft import ViewerAircraft

NOW = datetime(2026, 11, 13, 12, tzinfo=UTC)

def plane(**values):
    return Aircraft(**(dict(icao='abcdef', callsign='TEST123', registration='D-TEST', kind='A320', latitude=0,
        longitude=0, altitude_km=10, altitude_source='GNSS', observed=NOW) | values))

class ViewerAircraftTests(unittest.TestCase):
    def setUp(self):
        self.feed = Mock(pending=False, blocked=False, next_request=100, clock=Mock(return_value=100), poll=Mock(return_value=None))
        self.now = NOW
        self.layer = ViewerAircraft(ground_position, self.feed, clock=lambda:self.now)
        self.request = dict(time=NOW.isoformat(), lat=0, lon=0, radius_km=100)
        self.key = (0., 0., 100)

    def observations(self, rows, key=None):
        self.feed.poll.return_value = AircraftResult(key or self.key, tuple(rows), self.now)

    def test_positions_ranges_freshness_radius_and_altitude_source(self):
        self.layer.snapshot(self.request)
        self.observations([plane(), plane(icao='123abc', observed=NOW-timedelta(seconds=31)), plane(icao='123def', latitude=3)])
        result = self.layer.snapshot(self.request)
        self.assertEqual(len(result['aircraft']), 1)
        row = result['aircraft'][0]
        self.assertEqual(row['position'], ground_position(0, 0, 10)); self.assertAlmostEqual(row['range_km'], 10)
        self.assertAlmostEqual(row['el'], 90); self.assertEqual(row['altitude_source'], 'GNSS')

    def test_results_for_an_old_observer_never_appear_at_the_new_location(self):
        self.layer.snapshot(self.request); self.observations([plane()])
        result = self.layer.snapshot(self.request | dict(lat=40))
        self.assertEqual(result['aircraft'], []); self.assertEqual(result['observer']['lat'], 40)
        self.feed.poll.return_value = None
        self.assertEqual(len(self.layer.snapshot(self.request)['aircraft']), 1)

    def test_trails_keep_real_updates_only_and_old_observations_expire(self):
        self.layer.snapshot(self.request); self.observations([plane()]); self.layer.snapshot(self.request)
        self.now += timedelta(seconds=10)
        self.observations([plane(observed=self.now, longitude=.01)])
        result = self.layer.snapshot(self.request | dict(time=self.now.isoformat()))
        self.assertEqual(len(result['aircraft'][0]['trail']), 2)
        self.feed.poll.return_value = None; self.now += timedelta(seconds=31)
        self.assertEqual(self.layer.snapshot(self.request | dict(time=self.now.isoformat()))['aircraft'], [])

    def test_historical_and_invalid_requests_do_not_contact_the_feed(self):
        for changes in (dict(time=(NOW-timedelta(hours=1)).isoformat()), dict(time=None), dict(lat=91), dict(radius_km=1), dict(radius_km=True), dict(retry='yes')):
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.layer.snapshot(self.request | changes)
        self.feed.request.assert_not_called()

    def test_real_feed_pacing_is_shared_across_repeated_browser_requests(self):
        clock = [100.]
        feed = AircraftFeed(download=lambda *_:((plane(),), NOW), clock=lambda:clock[0])
        layer = ViewerAircraft(ground_position, feed, clock=lambda:NOW)
        with patch('aircraft.Thread') as worker:
            layer.snapshot(self.request); layer.snapshot(self.request)
            self.assertEqual(worker.call_count, 1)
            arguments = worker.call_args.kwargs; arguments['target'](*arguments['args'])
            self.assertEqual(len(layer.snapshot(self.request)['aircraft']), 1)
            self.assertEqual(worker.call_count, 1)
            clock[0] = 111; layer.snapshot(self.request); self.assertEqual(worker.call_count, 2)
