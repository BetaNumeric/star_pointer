"""SGP4, independent horizon references, passes, cached downloads and imports."""
from datetime import timedelta
import json
import math
from pathlib import Path
import sys
import tempfile
from uuid import uuid4
from threading import Event
from queue import SimpleQueue
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellites import (SatelliteCatalog, import_records, next_pass, parse_catalog,
                        teme_to_horizontal)
from ui_fixture import make_app
from satellite_browser import SatelliteBrowser

DATA = Path(__file__).with_name('data')


def records():
    return json.loads((DATA/'satellite_omm.json').read_text(encoding='utf-8'))


def complete(catalog):
    result = catalog.results.get(timeout=2)
    catalog.results.put(result)
    return catalog.poll()


class SatelliteCalculationTests(unittest.TestCase):
    def setUp(self):
        self.satellites = parse_catalog(records())
        self.moment = parse_utc('2019-12-09 20:42:00')

    def test_independent_astropy_altaz_and_range_fixtures(self):
        reference = json.loads((DATA/'satellite_reference.json').read_text(encoding='utf-8'))
        for case in reference['cases']:
            with self.subTest(norad=case['norad'], time=case['utc'], lat=case['latitude']):
                az, el, distance = self.satellites[case['norad']].position(
                    case['latitude'], case['longitude'], parse_utc(case['utc']))
                def unit(a, e):
                    a, e = math.radians(a), math.radians(e)
                    return (math.sin(a)*math.cos(e), math.cos(a)*math.cos(e), math.sin(e))
                chord = math.dist(unit(az, el), unit(case['azimuth'], case['elevation']))
                self.assertLess(math.degrees(2*math.asin(chord/2)), .005)
                self.assertLess(abs(distance-case['range_km']), .1)

    def test_old_orbits_propagate_but_invalid_observers_and_naive_times_are_rejected(self):
        sat = self.satellites[25544]
        for delta in (-8, 8, 30):
            _, _, distance = sat.position(53, 8, sat.epoch+timedelta(days=delta))
            self.assertGreater(distance, 0)
        for lat, lon, moment in ((float('nan'), 8, self.moment),
                                  (53, 181, self.moment), (53, 8, self.moment.replace(tzinfo=None))):
            with self.subTest(lat=lat, lon=lon, moment=moment), self.assertRaises(ValueError):
                sat.position(lat, lon, moment)

    def test_future_six_digit_catalog_numbers_and_equivalent_epoch_formats(self):
        row = records()[0]
        row['NORAD_CAT_ID'] = 100001
        row['EPOCH'] = row['EPOCH'].split('.')[0]+'Z'
        sat = parse_catalog([row])[100001]
        self.assertEqual(sat.norad, 100001)
        self.assertTrue(all(math.isfinite(v) for v in sat.position(53, 8, self.moment)))

    def test_bad_elements_and_foreign_frames_are_rejected(self):
        for key, value in (('MEAN_MOTION', 'nan'), ('MEAN_MOTION', -1), ('ECCENTRICITY', 1.2),
                           ('INCLINATION', 181), ('TIME_SYSTEM', 'TAI'), ('REF_FRAME', 'ICRF')):
            with self.subTest(key=key), self.assertRaises(ValueError):
                parse_catalog([dict(records()[0], **{key:value})])
        with self.assertRaises(ValueError):
            parse_catalog([])

    def test_equivalent_utc_offset_has_the_same_position(self):
        sat = self.satellites[25544]
        self.assertEqual(sat.position(53, 8, self.moment),
                         sat.position(53, 8, parse_utc('2019-12-09T21:42:00+01:00')))

    def test_tle_and_omm_imports_produce_matching_orbits(self):
        tle = parse_catalog(import_records(DATA/'satellite_sample.tle'))
        omm = parse_catalog(import_records(DATA/'satellite_omm.json'))
        for norad in tle:
            for actual, expected in zip(tle[norad].position(53, 8, self.moment),
                                        omm[norad].position(53, 8, self.moment)):
                self.assertAlmostEqual(actual, expected, places=5)

    def test_next_pass_is_chronological_and_crosses_the_horizon(self):
        satellite = self.satellites[25544]
        prediction = next_pass(satellite, 53.073635, 8.806422, self.moment)
        self.assertLess(self.moment, prediction.rise)
        self.assertLess(prediction.rise, prediction.peak)
        self.assertLess(prediction.peak, prediction.setting)
        for moment in (prediction.rise, prediction.setting):
            self.assertLess(abs(satellite.position(53.073635, 8.806422, moment)[1]), .1)
        self.assertGreater(prediction.maximum_elevation, 0)
        in_progress = next_pass(satellite, 53.073635, 8.806422, prediction.peak)
        self.assertIsNone(in_progress.rise)
        self.assertLess(abs((prediction.setting-in_progress.setting).total_seconds()), 1)
        self.assertTrue(all(el >= 0 for moment, az, el in prediction.track))

    def test_no_pass_in_a_short_window_returns_none(self):
        self.assertIsNone(next_pass(self.satellites[25544], 53.073635, 8.806422,
                                    self.moment, hours=.01))


class SatelliteCatalogTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.gettempdir())/f'star-pointer-test-{uuid4().hex}.json'
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.addCleanup(self.path.with_name(self.path.name+'.tmp').unlink, missing_ok=True)
        self.now = parse_utc('2019-12-09 20:42:00')

    def catalog(self, download=None):
        return SatelliteCatalog(self.path, download=download or Mock(return_value=records()), clock=lambda:self.now)

    def test_cache_round_trip_and_two_hour_limit_survive_restarts(self):
        download = Mock(return_value=records())
        catalog = self.catalog(download)
        self.assertTrue(catalog.request())
        self.assertTrue(complete(catalog))
        self.assertIn(25544, catalog.satellites)
        restored = self.catalog(download)
        self.assertIn(25544, restored.satellites)
        self.assertFalse(restored.request())
        self.assertIn('2 hours', restored.message)
        self.now += timedelta(hours=2)
        self.assertTrue(restored.request())
        complete(restored)
        self.assertEqual(download.call_count, 2)

    def test_failed_refresh_retains_working_orbits_and_does_not_retry(self):
        catalog = self.catalog()
        catalog.request();complete(catalog)
        self.now += timedelta(hours=2)
        catalog.download = Mock(side_effect=ValueError('CelesTrak returned HTTP 403.'))
        catalog.request();complete(catalog)
        self.assertIn(25544, catalog.satellites)
        self.assertIn('403', catalog.message)
        self.assertFalse(catalog.request())
        catalog.download.assert_called_once()

    def test_import_works_while_download_is_rate_limited_and_is_persisted(self):
        catalog = self.catalog()
        catalog.request();complete(catalog)
        self.assertTrue(catalog.request(import_path=DATA/'satellite_sample.tle'))
        complete(catalog)
        self.assertIn(25544, self.catalog().satellites)

    def test_empty_corrupt_catalog_does_not_replace_good_data(self):
        catalog = self.catalog()
        catalog.request();complete(catalog)
        self.now += timedelta(hours=2)
        catalog.download = Mock(return_value=[])
        catalog.request();complete(catalog)
        self.assertIn(25544, catalog.satellites)
        self.assertIn('nonempty', catalog.message)

    def test_download_is_background_only_and_cannot_overlap(self):
        entered, release = Event(), Event()
        def download():
            entered.set();release.wait(timeout=2)
            return records()
        catalog = self.catalog(download)
        self.assertFalse(entered.is_set())
        try:
            self.assertTrue(catalog.request())
            self.assertTrue(entered.wait(timeout=1))
            self.assertFalse(catalog.request())
            self.assertFalse(catalog.poll())
        finally:
            release.set()
        complete(catalog)
        self.assertFalse(catalog.pending)

    def test_missing_propagator_explains_setup_without_a_network_request(self):
        download = Mock()
        with patch('satellites._sgp4', side_effect=ValueError('Install requirements.txt to enable satellites.')):
            catalog = self.catalog(download)
        self.assertFalse(catalog.request())
        self.assertIn('requirements.txt', catalog.message)
        download.assert_not_called()


class SatelliteTargetTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app(self)
        self.app.satellite_browser.catalog.satellites = parse_catalog(records())
        self.app.satellite_browser.direction.return_value = (90, 45)

    def test_selection_updates_both_previews_without_moving(self):
        self.app._select_satellite(25544)
        self.assertEqual(self.app._target_mode, 'satellite')
        self.assertIn('ISS', self.app.sky_status.get())
        self.assertEqual(self.app._sky_coordinates(), (90, 45))
        self.app.mount_preview.set_pose.assert_called_with((0, 0), (0, 45))
        self.app.controller.move.assert_not_called()

    def test_aim_uses_the_current_satellite_position_exactly_once(self):
        self.app._select_satellite(25544)
        self.app.satellite_browser.direction.return_value = (100, 50)
        self.app._observer_refreshed()
        self.app.controller.move.assert_not_called()
        self.assertTrue(self.app.aim())
        self.app.controller.move.assert_called_once_with(-10, 40, 8)

    def test_below_horizon_servo_gaps_and_failed_propagation_cannot_move(self):
        for direction in ((90, -10), (90, 7)):
            self.app.satellite_browser.direction.return_value = direction
            self.app._select_satellite(25544)
            self.assertFalse(self.app.aim())
            self.assertEqual([v.get() for v in self.app.targets], ['', ''])
        self.app.satellite_browser.direction.side_effect = ValueError('Satellite position unavailable: decayed orbit.')
        self.app._observer_refreshed()
        self.assertFalse(self.app.aim())
        self.app.controller.move.assert_not_called()

    def test_selecting_a_star_or_editing_coordinates_leaves_satellite_selection(self):
        self.app._select_satellite(25544)
        self.app.sky_azimuth.set('100')
        self.assertEqual(self.app._target_mode, 'sky')
        self.app.satellite_browser.select.assert_called_with(None)
        from astronomy import load_stars
        self.app.star_browser.stars = {s.hip:s for s in load_stars()}
        self.app.star_browser.direction.return_value = (90, 45)
        self.app._select_star(91262)
        self.assertEqual(self.app._target_mode, 'star')
        self.app.satellite_browser.select.assert_called_with(None)
        self.app.controller.move.assert_not_called()


class PassRequestTests(unittest.TestCase):
    def setUp(self):
        self.browser = b = SatelliteBrowser.__new__(SatelliteBrowser)
        b.catalog = Mock()
        b.catalog.poll.return_value = False
        b.catalog.satellites = parse_catalog(records())
        b.selected = 25544
        b._revision = 0
        b.live = Mock(return_value=False)
        b.observer = Mock(return_value=(53, 8, parse_utc('2019-12-09 20:42:10')))
        b._pass_results = SimpleQueue()
        b._pass_key = None
        b._pass_pending = False
        b._pass = None
        b._pass_error = ''
        b._update_map = Mock()
        b._update_details = Mock()
        b._update_overview = Mock()
        b.refresh_positions = Mock(return_value=False)
        b._automatic_pending = False
        b.auto_refresh = None
        b.after = Mock()

    def test_manual_time_edits_within_a_minute_invalidate_pass_results(self):
        old = self.browser._desired_pass_key()
        self.browser.observer.return_value = (53, 8, parse_utc('2019-12-09 20:42:20'))
        self.assertNotEqual(old, self.browser._desired_pass_key())
        self.browser.live.return_value = True
        live = self.browser._desired_pass_key()
        self.browser.observer.return_value = (53, 8, parse_utc('2019-12-09 20:42:30'))
        self.assertEqual(live, self.browser._desired_pass_key())

    def test_old_pass_job_cannot_replace_a_new_selection(self):
        b = self.browser
        old = b._desired_pass_key()
        b.selected = 20580
        b._pass_pending = True
        b._pass_results.put((old, object(), ''))
        with patch('satellite_browser.Thread') as worker:
            b._tick()
        self.assertIsNone(b._pass)
        self.assertEqual(b._pass_key[0], 20580)
        self.assertTrue(b._pass_pending)
        worker.return_value.start.assert_called_once()

    def test_auto_refresh_waits_for_live_time_and_does_not_interrupt_following(self):
        b = self.browser
        b.selected = None
        b.auto_refresh = Mock()
        b.auto_refresh.get.return_value = True
        b.automatic_allowed = Mock(return_value=True)
        b.following = Mock(return_value=False)
        b._update_status = Mock()
        b._invalidate_catalog = Mock()
        b.on_refresh = Mock()
        b.catalog_choice = Mock()
        b.catalog.group = 'visual'
        b.catalog.poll.return_value = False
        b.catalog.request.return_value = True

        b.live.return_value = False
        b._tick()
        b.catalog.request.assert_not_called()
        b.live.return_value = True
        b._tick()
        b.catalog.request.assert_called_once_with(automatic=True)

        b.following.return_value = True
        b.catalog.poll.reset_mock()
        b.catalog.poll.return_value = True
        b._tick()
        b.catalog.poll.assert_not_called()
        b._invalidate_catalog.assert_not_called()
        b.following.return_value = False
        b.catalog.request.return_value = False
        b._tick()
        b.catalog.poll.assert_called_once()
        b._invalidate_catalog.assert_called_once()
        self.assertFalse(b._automatic_pending)



if __name__ == '__main__':
    unittest.main()
