"""Grouped public catalogs, independent caches and imports without network access."""
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
from threading import Event, Lock
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellites import (CATALOG_GROUPS, DOWNLOAD_GROUPS, Satellite, SatelliteCatalog,
                        _read_bounded, download_records, import_records, parse_catalog)

DATA = Path(__file__).with_name('data')


def records():
    return json.loads((DATA/'satellite_omm.json').read_text(encoding='utf-8'))


def csv_text(rows):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def finish(catalog):
    result = catalog.results.get(timeout=3)
    catalog.results.put(result)
    assert catalog.poll()


class CatalogGroupTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.gettempdir())/f'star-pointer-groups-{uuid4().hex}.json'
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.addCleanup(self.path.with_name(self.path.name+'.tmp').unlink, missing_ok=True)
        self.now = parse_utc('2019-12-09 20:42:00')

    def catalog(self, provider=None):
        return SatelliteCatalog(self.path, download=provider or Mock(return_value=records()), clock=lambda:self.now)

    def test_requested_groups_and_offline_views_are_explicit(self):
        self.assertEqual(DOWNLOAD_GROUPS, {
            'visual', 'active', 'stations', 'weather', 'gnss', 'last-30-days', 'analyst',
            'fengyun-1c-debris', 'iridium-33-debris', 'cosmos-2251-debris',
        })
        self.assertEqual(set(CATALOG_GROUPS)-DOWNLOAD_GROUPS, {'combined', 'imported', 'historical'})
        c = self.catalog()
        self.assertEqual(c.group, 'visual')
        with self.assertRaises(ValueError):
            c.select_group('all')
        c.select_group('combined')
        self.assertFalse(c.request())
        self.assertIn('source catalog', c.message)
        c.select_group('imported')
        self.assertFalse(c.request())
        self.assertIn('Import', c.message)

    def test_legacy_cache_migrates_without_losing_bright_data_or_rate_limit(self):
        self.path.write_text(json.dumps(dict(records=records(), downloaded=self.now.isoformat(),
                                             attempted=self.now.isoformat())), encoding='utf-8')
        provider = Mock(return_value=[dict(records()[0], NORAD_CAT_ID=100001)])
        c = self.catalog(provider)
        self.assertEqual(c.group, 'visual')
        self.assertEqual(set(c.satellites), {25544, 20580})
        self.assertFalse(c.request())
        c.select_group('active')
        self.assertFalse(c.satellites)
        self.assertTrue(c.request());finish(c)
        self.assertEqual(set(c.satellites), {100001})
        c.select_group('visual')
        self.assertEqual(set(c.satellites), {25544, 20580})
        self.assertFalse(c.request())
        saved = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(saved['version'], 2)
        self.assertEqual(len(saved['groups']['visual']['records']), 2)
        self.assertEqual(saved['groups']['visual']['attempted'], self.now.isoformat())
        provider.assert_called_once()

    def test_download_limits_are_independent_for_each_source_and_survive_restart(self):
        called = []
        def provider(group):
            called.append(group)
            return records()
        c = self.catalog(provider)
        c.request();finish(c)
        c.select_group('active');c.request();finish(c)
        c.select_group('stations');c.request();finish(c)
        self.assertEqual(called, ['visual', 'active', 'stations'])
        restored = self.catalog(provider)
        self.assertEqual(restored.group, 'stations')
        for group in ('visual', 'active', 'stations'):
            restored.select_group(group)
            self.assertEqual(len(restored.satellites), 2)
            self.assertFalse(restored.request())
        self.assertEqual(called, ['visual', 'active', 'stations'])
        self.now += timedelta(hours=2)
        self.assertTrue(restored.request());finish(restored)
        self.assertEqual(called[-1], 'stations')

    def test_public_analyst_objects_are_cached_and_added_to_the_combined_view(self):
        baseline = records()
        analyst = [dict(baseline[0], NORAD_CAT_ID=270440, OBJECT_NAME='UNKNOWN')]
        provider = Mock(side_effect=[baseline, analyst])
        catalog = self.catalog(provider)
        catalog.request()
        finish(catalog)
        catalog.select_group('analyst')
        self.assertFalse(catalog.satellites)
        self.assertTrue(catalog.request())
        finish(catalog)
        self.assertEqual(set(catalog.satellites), {270440})
        self.assertEqual(catalog.downloaded, self.now)
        self.assertFalse(catalog.request())
        catalog.select_group('combined')
        self.assertEqual(set(catalog.satellites), {25544, 20580, 270440})
        self.assertEqual(self.catalog(provider).group_counts['analyst'], 1)
        self.assertEqual([call.args for call in provider.call_args_list], [('visual',), ('analyst',)])

    def test_combined_catalog_deduplicates_newest_epoch_and_preserves_sources(self):
        old = records()
        new = [dict(old[0], EPOCH='2019-12-10T01:00:00Z', OBJECT_NAME='New ISS'),
               dict(old[0], NORAD_CAT_ID=100001, OBJECT_NAME='Other satellite')]
        c = self.catalog(Mock(side_effect=[old, new]))
        c.request();finish(c)
        c.select_group('active');c.request();finish(c)
        c.select_group('combined')
        self.assertEqual(set(c.satellites), {25544, 20580, 100001})
        self.assertEqual(c.satellites[25544].name, 'New ISS')
        self.assertEqual(len(c.records), 3)
        self.assertEqual(c.group_counts['visual'], 2)
        self.assertEqual(c.group_counts['active'], 2)
        restored = self.catalog()
        self.assertEqual(restored.group, 'combined')
        self.assertEqual(restored.satellites[25544].name, 'New ISS')
        restored.select_group('visual')
        self.assertEqual(restored.satellites[25544].name, old[0]['OBJECT_NAME'])

    def test_combined_update_refreshes_due_sources_and_keeps_data_from_failed_sources(self):
        bright, active = records()
        weather = dict(active, NORAD_CAT_ID=100001)
        c = self.catalog(Mock(side_effect=[[bright], [active], [weather]]))
        c.request();finish(c)
        c.select_group('active');c.request();finish(c)
        self.now += timedelta(hours=1)
        c.select_group('weather');c.request();finish(c)
        self.now += timedelta(hours=1)
        c.select_group('combined')
        updated = dict(active, EPOCH='2019-12-10T01:00:00Z')
        c.download = Mock(side_effect=[OSError('No response'), [updated]])
        self.assertTrue(c.request());finish(c)
        self.assertEqual([call.args for call in c.download.call_args_list], [('visual',), ('active',)])
        self.assertEqual(c.group, 'combined')
        self.assertEqual(set(c.satellites), {25544, 20580, 100001})
        self.assertEqual(c.satellites[20580].epoch, parse_utc(updated['EPOCH']))
        self.assertIn('Bright satellites: No response', c.message)
        restored = self.catalog(c.download)
        self.assertEqual(restored.satellites[20580].epoch, c.satellites[20580].epoch)
        self.assertFalse(restored.request())
        self.assertEqual(c.download.call_count, 2)

    def test_automatic_requests_keep_errors_visible_until_the_next_due_retry(self):
        provider = Mock(side_effect=[OSError('Connection lost'), records()])
        c = self.catalog(provider)
        self.assertTrue(c.request(automatic=True));finish(c)
        self.assertIn('Connection lost', c.message)
        self.now += timedelta(hours=1, minutes=59)
        self.assertFalse(c.request(automatic=True))
        self.assertIn('Connection lost', c.message)
        provider.assert_called_once()
        self.now += timedelta(minutes=1)
        self.assertTrue(c.request(automatic=True));finish(c)
        self.assertIn(25544, c.satellites)

    def test_inflight_download_is_cached_under_its_original_group(self):
        entered, release = Event(), Event()
        def provider(group):
            self.assertEqual(group, 'active')
            entered.set();release.wait(timeout=2)
            return records()
        c = self.catalog(provider)
        c.select_group('active')
        try:
            self.assertTrue(c.request())
            self.assertTrue(entered.wait(timeout=1))
            c.select_group('weather')
            self.assertFalse(c.request())
        finally:
            release.set()
        finish(c)
        self.assertEqual(c.group, 'weather')
        self.assertFalse(c.satellites)
        c.select_group('active')
        self.assertEqual(len(c.satellites), 2)

    def test_import_has_its_own_view_and_does_not_overwrite_bright_data(self):
        c = self.catalog()
        c.request();finish(c)
        c.request(import_path=DATA/'satellite_sample.tle');finish(c)
        self.assertEqual(c.group, 'imported')
        self.assertEqual(len(c.satellites), 2)
        self.assertIsNone(c.downloaded)
        c.select_group('visual')
        self.assertEqual(len(c.satellites), 2)
        self.assertFalse(c.request())

    def test_import_result_does_not_undo_a_newer_catalog_selection(self):
        c = self.catalog()
        c.request(import_path=DATA/'satellite_omm.json')
        c.select_group('gnss')
        finish(c)
        self.assertEqual(c.group, 'gnss')
        c.select_group('imported')
        self.assertEqual(len(c.satellites), 2)

    def test_one_bad_record_is_reported_without_losing_a_large_source(self):
        good = records()[0]
        bad = dict(good, NORAD_CAT_ID=100001, MEAN_MOTION='nan')
        c = self.catalog(Mock(return_value=[good, bad]))
        c.select_group('active');c.request();finish(c)
        self.assertEqual(set(c.satellites), {25544})
        self.assertEqual(c.skipped, 1)
        self.assertIn('Skipped 1', c.message)
        restored = self.catalog()
        self.assertEqual(set(restored.satellites), {25544})
        self.assertEqual(restored.skipped, 1)
        with self.assertRaises(ValueError):
            parse_catalog([good, bad])  # Direct parser stays strict.

    def test_empty_or_failed_refresh_keeps_source_and_other_catalogs(self):
        c = self.catalog()
        c.request();finish(c)
        c.select_group('active');c.request();finish(c)
        self.now += timedelta(hours=2)
        c.download = Mock(return_value=[])
        c.request();finish(c)
        self.assertEqual(len(c.satellites), 2)
        self.assertIn('nonempty', c.message)
        c.select_group('visual')
        self.assertEqual(len(c.satellites), 2)

    def test_catalogs_larger_than_the_old_five_thousand_limit_are_supported(self):
        base = records()[0]
        large = [dict(base, NORAD_CAT_ID=100000+i) for i in range(5001)]
        self.assertEqual(len(parse_catalog(large)), 5001)

    def test_zero_argument_injected_providers_remain_supported(self):
        provider = Mock(side_effect=lambda:records())
        c = self.catalog(provider)
        c.select_group('active');c.request();finish(c)
        provider.assert_called_once_with()
        self.assertEqual(len(c.satellites), 2)


class CatalogTransportTests(unittest.TestCase):
    def test_only_registered_download_groups_are_requested(self):
        row = dict(records()[0], OBJECT_NAME='Payload, incl. adapter', NORAD_CAT_ID=100001)
        with patch('satellites.urlopen', return_value=io.BytesIO(csv_text([row]).encode())) as open_url:
            parsed = parse_catalog(download_records('active'))
        self.assertEqual(parsed[100001].name, row['OBJECT_NAME'])
        self.assertIn('FORMAT=csv&GROUP=active', open_url.call_args.args[0].full_url)
        with patch('satellites.urlopen') as open_url, self.assertRaises(ValueError):
            download_records('all')
        open_url.assert_not_called()

    def test_downloaded_csv_can_also_be_imported_from_disk(self):
        path = Path(tempfile.gettempdir())/f'star-pointer-omm-{uuid4().hex}.csv'
        self.addCleanup(path.unlink, missing_ok=True)
        path.write_text(csv_text(records()), encoding='utf-8')
        self.assertEqual(set(parse_catalog(import_records(path))), {25544, 20580})

    def test_file_reads_stop_at_the_configured_byte_limit(self):
        path = Path(tempfile.gettempdir())/f'star-pointer-bounded-{uuid4().hex}.json'
        try:
            path.write_bytes(b'0123456789')
            with self.assertRaisesRegex(ValueError, 'too large'):
                _read_bounded(path, limit=8)
        finally:
            path.unlink(missing_ok=True)


class SatelliteConcurrencyTests(unittest.TestCase):
    def test_shared_orbit_model_serializes_concurrent_propagation(self):
        class MutableModel:
            def __init__(self):
                self.guard = Lock()
                self.active = self.maximum = 0

            def sgp4(self, jd, fraction):
                with self.guard:
                    self.active += 1
                    self.maximum = max(self.maximum, self.active)
                time.sleep(.001)
                with self.guard:
                    self.active -= 1
                return 0, (7000., 0., 0.), (0., 0., 0.)

        model = MutableModel()
        moment = parse_utc('2019-12-09 20:42:00')
        satellite = Satellite(25544, 'Shared model', moment, model)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: satellite.position(53.073635, 8.806422, moment), range(32)))
        self.assertEqual(model.maximum, 1)
        self.assertEqual(len(results), 32)
        self.assertNotIn('_model_lock', repr(satellite))


if __name__ == '__main__':
    unittest.main()
