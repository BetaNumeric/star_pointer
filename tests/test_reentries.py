import json
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import gettempdir
import unittest
from unittest.mock import patch
from uuid import uuid4

from reentries import ReentryReports, recent_decays, tip_predictions


class ReentryTests(unittest.TestCase):
    def test_decays_require_a_reported_date_within_the_history_window(self):
        csv = b'''OBJECT_NAME,NORAD_CAT_ID,OBJECT_TYPE,DECAY_DATE
Recent stage,100219,R/B,2026-12-17
Old debris,49352,DEB,2026-09-10
Active satellite,50310,PAY,
Invalid date,52000,PAY,2026-11-40
'''
        self.assertEqual(recent_decays(csv, date(2026, 12, 18)), [
            {'id': 100219, 'name': 'Recent stage', 'kind': 'R/B', 'date': '2026-12-17'},
        ])

    def test_tip_deduplicates_by_issue_time_and_preserves_a_window_in_progress(self):
        now = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)
        initial = {'NORAD_CAT_ID': '100258', 'MSG_EPOCH': '2026-12-18 07:00:00',
                   'DECAY_EPOCH': '2026-12-18 08:00:00', 'WINDOW': '90'}
        revision = dict(initial, MSG_EPOCH='2026-12-18 10:00:00',
                        DECAY_EPOCH='2026-12-18 11:30:00', WINDOW='60')
        expired = dict(initial, NORAD_CAT_ID='53120')
        rows = tip_predictions([revision, initial, expired], [], now)
        self.assertEqual([(row['id'], row['until']) for row in rows], [
            (100258, '2026-12-18T12:30:00+00:00'),
        ])
        self.assertEqual(tip_predictions([initial], rows, now), rows)

    def test_ghost_orbits_are_cached_separately_and_require_a_decay_report(self):
        report = {'id': 64159, 'name': 'STARLINK-34344', 'date': '2026-12-17'}
        last_orbit = {'NORAD_CAT_ID': '64159', 'EPOCH': '2026-12-17T14:00:01.999872'}
        path = Path(gettempdir()) / f'star-pointer-reentry-test-{uuid4().hex}.json'
        self.addCleanup(path.unlink, missing_ok=True)
        path.write_text(json.dumps({'recent': {'rows': [report], 'retry': 1e12}}), encoding='utf-8')
        with patch('reentries._last_orbit', return_value=last_orbit) as fetch:
            data = ReentryReports(path)
            with self.assertRaises(LookupError):
                data.ghost(25544)
            saved = lambda norad, day: last_orbit if (norad, day) == (64159, report['date']) else None
            self.assertTrue(data.ghost(64159, saved)['from_cache'])
            fetch.assert_not_called()
            self.assertEqual(data.ghost(64159)['record'], last_orbit)
            self.assertEqual(ReentryReports(path).ghost(64159)['record'], last_orbit)
            fetch.assert_called_once_with(64159, report['date'])
            self.assertNotIn('ghosts', data.view())
