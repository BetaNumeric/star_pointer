from datetime import timedelta
import json
from pathlib import Path
from threading import Event
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from astronomy import parse_utc
from deep_space import (AU_KM, LIGHT_KM_S, PROBES, Probe, ProbeLoader, parse_ephemeris,
                        load_cache, download_ephemeris, distance_text, light_time_text)

DATA = json.loads(Path(__file__).with_name('data').joinpath('probe_ephemerides.json').read_text())
LAT, LON = 53.073635, 8.806422
START = parse_utc('2026-11-13 10:00:00')


def probes():
    return {int(key): parse_ephemeris(value, int(key), LAT, LON) for key, value in DATA.items()}


def finish(loader):
    deadline = time.monotonic()+3
    while time.monotonic() < deadline:
        result = loader.poll()
        if result is not None: return result
        Event().wait(.005)
    raise AssertionError('Ephemeris worker did not finish')


class EphemerisTests(unittest.TestCase):
    def test_real_jpl_tables_have_observer_range_in_km_and_no_sgp4_identity(self):
        models = probes()
        a, b = models[-31], models[-32]
        self.assertEqual((a.name, b.name), ('Voyager 1', 'Voyager 2'))
        self.assertEqual(a.horizons_id, -31)
        az, el, distance = a.position(LAT, LON, START)
        self.assertAlmostEqual(az, 118.917953749, places=8)
        self.assertAlmostEqual(el, 34.168040364, places=8)
        self.assertAlmostEqual(distance, 25_889_179_463.55822, places=4)
        self.assertGreater(distance/AU_KM, 170)
        self.assertLess(b.position(LAT, LON, START)[1], 0)

    def test_added_spacecraft_use_their_own_jpl_directions_and_ranges(self):
        models = probes()
        self.assertEqual(set(models), set(PROBES))
        references = {
            -98: ('New Horizons', 111.569847366, -9.210684516, 9_960_265_675.22083),
            -170: ('James Webb', 316.995720504, -12.591610117, 1_658_849.4128380797),
            -28: ('JUICE', 222.132990874, 30.923331824, 46_757_454.504753806),
            -159: ('Europa Clipper', 133.690263366, -5.193621291, 21_073_349.15492675),
        }
        for target, (name, az, el, distance) in references.items():
            with self.subTest(target=name):
                probe = models[target]
                self.assertEqual(probe.name, name)
                actual = probe.position(LAT, LON, START)
                self.assertAlmostEqual(actual[0], az, places=8)
                self.assertAlmostEqual(actual[1], el, places=8)
                self.assertAlmostEqual(actual[2], distance, places=4)
                with self.assertRaises(ValueError):
                    parse_ephemeris(DATA[str(target)], -31, LAT, LON)

    def test_interpolation_crosses_north_and_zenith_without_aiming_south(self):
        probe = Probe(-31, LAT, LON, START, ((359., 45., 100.), (1., 45., 200.)), START)
        az, el, distance = probe.position(LAT, LON, START+timedelta(seconds=30))
        self.assertTrue(az < .001 or az > 359.999)
        self.assertAlmostEqual(distance, 150.)
        probe = Probe(-31, LAT, LON, START, ((90., 89., 100.), (270., 89., 100.)), START)
        self.assertAlmostEqual(probe.position(LAT, LON, START+timedelta(seconds=30))[1], 90.)

    def test_bounds_location_and_non_utc_times_cannot_reuse_a_stale_direction(self):
        probe = probes()[-31]
        for at in [START-timedelta(microseconds=1), probe.end+timedelta(microseconds=1), START.replace(tzinfo=None)]:
            with self.assertRaises(ValueError): probe.position(LAT, LON, at)
        with self.assertRaisesRegex(ValueError, 'location'): probe.position(52, 13, START)
        self.assertEqual(probe.position(LAT, LON, probe.end)[2], probe.samples[-1][2])

    def test_incomplete_wrong_target_or_invalid_numbers_are_rejected(self):
        payload = DATA['-31']
        for value in [dict(error='No ephemeris'), dict(result='No ephemeris'),
                      dict(result=payload['result'].replace('118.917953749', 'NaN')),
                      dict(result=payload['result'].replace('10:01:00', '10:01:01'))]:
            with self.subTest(value=str(value)[:60]), self.assertRaises(ValueError):
                parse_ephemeris(value, -31, LAT, LON)
        with self.assertRaises(ValueError): parse_ephemeris(payload, -32, LAT, LON)

    def test_light_time_uses_the_observer_range(self):
        self.assertAlmostEqual(AU_KM/LIGHT_KM_S, 499.004783836, places=8)
        self.assertEqual(light_time_text(AU_KM), '8 min 19 s')
        self.assertEqual(light_time_text(25_889_179_463.55822), '23 h 59 min')

    def test_nearby_spacecraft_details_keep_meaningful_distance_and_light_time(self):
        distance = probes()[-170].position(LAT, LON, START)[2]
        self.assertEqual(distance_text(distance), '0.0111 AU · 1.66 million km')
        self.assertEqual(light_time_text(distance), '5.5 s')
        self.assertEqual(distance_text(AU_KM*173), '173.00 AU · 25.88 billion km')

    def test_query_uses_topocentric_airless_directions_and_a_fixed_probe_allowlist(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = json.dumps(DATA['-31']).encode()
        with patch('deep_space.urlopen', return_value=response) as request:
            download_ephemeris(-31, LAT, LON, START)
            from urllib.parse import urlsplit, parse_qs
            query = parse_qs(urlsplit(request.call_args.args[0].full_url).query)
            self.assertEqual(query['CENTER'], ["'coord@399'"])
            self.assertEqual(query['APPARENT'], ["'AIRLESS'"])
            self.assertEqual(query['QUANTITIES'], ["'4,20'"])
            with self.assertRaises(ValueError): download_ephemeris(10, LAT, LON, START)
            self.assertEqual(request.call_count, 1)


class LoaderTests(unittest.TestCase):
    def setUp(self):
        review = Path(__file__).resolve().parents[1]/'.review'
        review.mkdir(exist_ok=True)
        self.path = review/f'probe-cache-{uuid4().hex}.json'
        self.addCleanup(lambda:self.path.unlink(missing_ok=True))
        self.addCleanup(lambda:self.path.with_name(self.path.name+'.tmp').unlink(missing_ok=True))
        self.download = Mock(side_effect=lambda target, *_: DATA[str(target)])
        self.loader = ProbeLoader(self.path, self.download)
        self.addCleanup(self.loader.close)

    def test_loading_is_explicit_and_cached_tables_work_offline(self):
        self.loader.request('offline', LAT, LON, START)
        self.assertFalse(finish(self.loader)[1]); self.download.assert_not_called()
        self.loader.request('online', LAT, LON, START, online=True)
        key, models, errors, cancelled = finish(self.loader)
        self.assertEqual(set(models), set(PROBES)); self.assertFalse(errors); self.assertFalse(cancelled)
        self.assertEqual(self.download.call_count, len(PROBES))
        self.assertEqual(set(load_cache(self.path)), set(PROBES))
        self.loader.request('again', LAT, LON, START, online=True)
        finish(self.loader); self.assertEqual(self.download.call_count, len(PROBES))
        self.loader.request('offline', LAT, LON, START)
        self.assertEqual(set(finish(self.loader)[1]), set(PROBES))

    def test_existing_voyager_cache_fetches_only_the_missing_spacecraft(self):
        saved = [probe.saved() for target, probe in probes().items() if target in (-31, -32)]
        self.path.write_text(json.dumps(dict(version=1, probes=saved)))
        self.loader.request('expanded', LAT, LON, START, online=True)
        _, models, errors, cancelled = finish(self.loader)
        self.assertEqual(set(models), set(PROBES)); self.assertFalse(errors); self.assertFalse(cancelled)
        self.assertEqual([call.args[0] for call in self.download.call_args_list], [-98, -170, -28, -159])
        self.assertEqual(set(load_cache(self.path)), set(PROBES))

    def test_one_unavailable_spacecraft_does_not_block_later_targets_or_offline_cache(self):
        def download(target, *_):
            if target == -170: raise OSError('No current trajectory')
            return DATA[str(target)]
        self.download.side_effect = download
        self.loader.request('partial', LAT, LON, START, online=True)
        _, models, errors, _ = finish(self.loader)
        self.assertEqual(set(models), set(PROBES)-{-170})
        self.assertEqual(errors, ['James Webb: No current trajectory'])
        self.assertEqual(set(load_cache(self.path)), set(models))

    def test_corrupt_cache_and_partial_network_failures_leave_valid_probes_available(self):
        self.path.write_text('{bad json')
        self.assertEqual(load_cache(self.path), {})
        self.download.side_effect = lambda target, *_: DATA['-31'] if target == -31 else (_ for _ in ()).throw(OSError('offline'))
        self.loader.request('partial', LAT, LON, START, online=True)
        _, models, errors, _ = finish(self.loader)
        self.assertEqual(set(models), {-31}); self.assertIn('Voyager 2', errors[0])

    def test_canceling_an_inflight_download_does_not_write_or_start_another_request(self):
        entered, release = Event(), Event()
        self.download.side_effect = lambda *_: (entered.set(), release.wait(2), DATA['-31'])[-1]
        self.loader.request('old location', LAT, LON, START, online=True)
        self.assertTrue(entered.wait(1)); self.assertFalse(self.loader.request('new', 52, 13, START, online=True))
        self.loader.close(); release.set()
        self.assertTrue(finish(self.loader)[3]); self.assertFalse(self.path.exists())
        self.assertEqual(self.download.call_count, 1)
