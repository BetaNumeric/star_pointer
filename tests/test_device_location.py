"""Native location results and nonblocking requests, without accessing sensors."""
import json
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import device_location
from device_location import LocationFix, LocationRequest, LocationResult, read_device_location
from star_browser import DEFAULT_SITE, SITES, StarBrowser


class DeviceLocationTests(unittest.TestCase):
    def read_result(self, data, returncode=0):
        completed = SimpleNamespace(stdout=json.dumps(data), returncode=returncode)
        with patch.object(device_location.sys, 'platform', 'win32'), \
             patch.object(device_location.subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
             patch.object(device_location.subprocess, 'run', return_value=completed) as run:
            result = read_device_location()
        self.assertEqual(run.call_args.kwargs['timeout'], 25)
        return result

    def test_success_keeps_native_accuracy_and_coordinate_precision(self):
        self.assertEqual(self.read_result(dict(latitude=53.073635, longitude=8.806422, accuracy=35)),
                         LocationFix(53.073635, 8.806422, 35))
        self.assertEqual(self.read_result(dict(latitude=53, longitude=8, accuracy=None)),
                         LocationFix(53, 8, None))

    def test_denied_missing_stale_and_invalid_results_have_useful_errors(self):
        for data, text in (({'error': 'denied'}, 'Location access denied'),
                           ({'error': 'unavailable'}, 'could not find'),
                           ({'error': 'stale'}, 'old location'),
                           ({'latitude': 'nan', 'longitude': 8}, 'invalid location'),
                           ({'latitude': 53, 'longitude': 181}, 'invalid location'),
                           ([], 'invalid location')):
            with self.subTest(data=data), self.assertRaisesRegex(RuntimeError, text):
                self.read_result(data)

    def test_timeout_and_missing_powershell_are_reported_without_crashing(self):
        for error, text in ((device_location.subprocess.TimeoutExpired('powershell', 25), 'timed out'),
                            (FileNotFoundError(), 'could not start')):
            with self.subTest(error=error), \
                 patch.object(device_location.sys, 'platform', 'win32'), \
                 patch.object(device_location.subprocess, 'CREATE_NO_WINDOW', 0, create=True), \
                 patch.object(device_location.subprocess, 'run', side_effect=error), \
                 self.assertRaisesRegex(RuntimeError, text):
                read_device_location()

    def test_other_platforms_offer_manual_coordinates(self):
        with patch.object(device_location.sys, 'platform', 'linux'), self.assertRaisesRegex(RuntimeError, 'manually'):
            read_device_location()

    def test_lookup_is_explicit_nonblocking_and_does_not_overlap(self):
        entered, release = Event(), Event()
        def locate():
            entered.set()
            release.wait(timeout=2)
            return LocationFix(53, 8, 25)
        request = LocationRequest(locate)
        self.assertFalse(entered.is_set())
        try:
            self.assertTrue(request.request())
            self.assertTrue(entered.wait(timeout=1))
            self.assertFalse(request.request())
            self.assertIsNone(request.poll())
        finally:
            release.set()
        result = request.results.get(timeout=1)
        request.results.put(result)
        self.assertEqual(request.poll(), LocationResult(fix=LocationFix(53, 8, 25)))
        self.assertFalse(request.pending)

    def test_failure_is_delivered_on_the_queue_for_a_retry(self):
        request = LocationRequest(Mock(side_effect=RuntimeError('Location access denied.')))
        request.request()
        result = request.results.get(timeout=1)
        request.results.put(result)
        self.assertEqual(request.poll().error, 'Location access denied.')
        self.assertFalse(request.pending)


class ObserverLocationTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tcl()
        self.browser = b = StarBrowser.__new__(StarBrowser)
        b.latitude = tk.StringVar(root, value=str(SITES[DEFAULT_SITE][0]))
        b.longitude = tk.StringVar(root, value=str(SITES[DEFAULT_SITE][1]))
        b.site = tk.StringVar(root, value=DEFAULT_SITE)
        b.settings_path = Mock()
        b._updating = False
        b._save_job = None
        b._location_revision = 0
        b._location_revision_at_request = 0
        b._location_notice = ''
        b.location_request = Mock()
        b.location_button = Mock()
        b._refresh = Mock()
        b.after = Mock(return_value='save')
        b.after_cancel = Mock()

    def coordinates(self):
        return float(self.browser.latitude.get()), float(self.browser.longitude.get())

    def test_bremen_is_the_fallback_for_missing_or_invalid_settings(self):
        self.assertEqual(SITES[DEFAULT_SITE], (53.073635, 8.806422))
        for value in ('invalid json', '{}', '{"latitude": 91,"longitude": 8}'):
            self.browser.settings_path.read_text.return_value = value
            self.browser._load_settings()
            self.assertEqual(self.coordinates(), (53.073635, 8.806422))
        self.browser.settings_path.read_text.side_effect = FileNotFoundError()
        self.browser._load_settings()
        self.assertEqual(self.browser.site.get(), 'Bremen')

    def test_saved_location_takes_precedence_over_bremen(self):
        self.browser.settings_path.read_text.return_value = '{"latitude":52.52,"longitude":13.405}'
        self.browser._load_settings()
        self.assertEqual(self.coordinates(), (52.52, 13.405))
        self.assertEqual(self.browser.site.get(), 'Berlin')

    def test_success_applies_coordinates_and_schedules_persistence(self):
        self.browser.location_request.poll.return_value = LocationResult(fix=LocationFix(51.123456, 7.654321, 45))
        self.browser._poll_location()
        self.assertEqual(self.coordinates(), (51.123456, 7.654321))
        self.assertEqual(self.browser.site.get(), 'Device location')
        self.assertIn('45 m', self.browser._location_notice)
        self.assertEqual(self.browser._save_job, 'save')

    def test_error_retains_the_current_location(self):
        self.browser.location_request.poll.return_value = LocationResult(error='Location access denied.')
        self.browser._poll_location()
        self.assertEqual(self.coordinates(), (53.073635, 8.806422))
        self.assertEqual(self.browser.site.get(), 'Bremen')
        self.assertIn('denied', self.browser._location_notice)

    def test_manual_change_during_lookup_is_not_overwritten(self):
        self.browser.latitude.set('40')
        self.browser.longitude.set('-74')
        self.browser._coordinates_changed()
        self.browser.location_request.poll.return_value = LocationResult(fix=LocationFix(51, 7))
        self.browser._poll_location()
        self.assertEqual(self.coordinates(), (40, -74))
        self.assertIn('Kept', self.browser._location_notice)

    def test_live_clock_or_time_edits_preserve_the_site_name(self):
        self.browser._changed()
        self.assertEqual(self.browser.site.get(), 'Bremen')
        self.assertEqual(self.browser._location_revision, 0)


if __name__ == '__main__':
    unittest.main()
