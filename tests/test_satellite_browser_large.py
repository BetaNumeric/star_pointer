"""Large-catalog paging and asynchronous results preserve whole-catalog behavior."""
from datetime import timedelta
from pathlib import Path
from queue import SimpleQueue
import sys
from threading import Event
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellite_browser import SatelliteBrowser
from satellite_positions import PositionSnapshot, PositionWorker


START = parse_utc('2026-11-08 12:00:00')


class Table:
    """Small Treeview substitute that enforces unique rows and real selection."""
    def __init__(self):
        self.rows = {}
        self.order = []
        self.selected = ()
        self.scroll = None

    def get_children(self):
        return tuple(self.order)

    def delete(self, key):
        del self.rows[key]
        self.order.remove(key)
        if key in self.selected:
            self.selected = ()

    def item(self, key, *, values):
        self.rows[key] = values

    def set_children(self, parent, *keys):
        assert set(keys) == set(self.rows)
        self.order = list(keys)

    def insert(self, parent, index, *, iid, values):
        assert iid not in self.rows
        self.rows[iid] = values
        self.order.append(iid)

    def selection(self):
        return self.selected

    def selection_set(self, key):
        assert key in self.rows
        self.selected = (key,)

    def selection_remove(self, keys):
        self.selected = tuple(key for key in self.selected if key not in keys)

    def yview_moveto(self, value):
        self.scroll = value


def table_browser(count=450):
    root = tk.Tcl()
    b = SatelliteBrowser.__new__(SatelliteBrowser)
    satellites = [SimpleNamespace(norad=index, name=f'Sat {index:04}') for index in range(count)]
    b.catalog = SimpleNamespace(satellites={sat.norad:sat for sat in satellites})
    b.positions = tuple((sat, 90, 20+sat.norad/100, 10000-sat.norad) for sat in satellites)
    b.above_horizon = tk.BooleanVar(root, value=False)
    b.search = tk.StringVar(root)
    b.page_status = tk.StringVar(root)
    b.zenith_summary = tk.StringVar(root)
    b.distance_summary = tk.StringVar(root)
    b.comparison_scope = tk.StringVar(root)
    b.zenith_button, b.distance_button = Mock(), Mock()
    b.previous_button, b.next_button = Mock(), Mock()
    b.plot = Mock()
    b.alignment = None
    b.selected = None
    b._page, b._page_size, b._filtered_count = 0, 200, 0
    b._sort_mode = 'name'
    b.list_expanded = True
    b._reveal_selected = False
    b._pass_key, b._pass, b._pass_error = None, None, ''
    b._update_map, b._update_details = Mock(), Mock()
    b.tree = Table()
    return b


class PagedCatalogTests(unittest.TestCase):
    def test_only_page_is_rendered_but_nearest_uses_all_positions(self):
        b = table_browser()
        b._populate()
        self.assertEqual(len(b.tree.rows), 200)
        self.assertEqual(b._filtered_count, 450)
        self.assertNotIn('449', b.tree.rows)
        self.assertIn('Sat 0449', b.zenith_summary.get())
        self.assertIn('Sat 0449', b.distance_summary.get())
        self.assertIn('450 positioned objects', b.comparison_scope.get())
        b._change_page(1)
        self.assertEqual((len(b.tree.rows), b.tree.order[0]), (200, '200'))
        b._change_page(1)
        self.assertEqual((len(b.tree.rows), b.tree.order[0]), (50, '400'))
        b.next_button.configure.assert_called_with(state='disabled')

    def test_search_and_sort_cover_the_complete_catalog(self):
        b = table_browser()
        b.search.set('0449')
        b._filter_changed()
        self.assertEqual(b.tree.order, ['449'])
        self.assertIn('Sat 0449', b.distance_summary.get())
        b.search.set('')
        b._sort_by('distance')
        self.assertEqual(b.tree.order[0], '449')
        self.assertEqual(len(b.tree.rows), 200)

    def test_reachability_checks_cover_the_page_or_the_reach_sort(self):
        b = table_browser()
        b.alignment = object()
        b.above_horizon = Mock(wraps=b.above_horizon)
        with patch('satellite_browser.is_reachable', side_effect=lambda az, el, alignment: el > 24) as reachable:
            b._populate()
            self.assertEqual(b.above_horizon.get.call_count, 2)
            self.assertEqual(reachable.call_count, 200)
            self.assertEqual(b.tree.rows['0'][-1], 'Limit')
            reachable.reset_mock()
            b._sort_by('reach')
            self.assertEqual(reachable.call_count, 450)
            self.assertEqual(b.tree.order[0], '401')
            self.assertEqual(b.tree.rows['401'][-1], 'Yes')

    def test_map_selection_reveals_page_but_refresh_keeps_user_page(self):
        b = table_browser()
        b.select(449)
        self.assertEqual(b._page, 2)
        self.assertEqual(b.tree.selection(), ('449',))
        b._change_page(-1)
        b._populate()
        self.assertEqual(b._page, 1)
        self.assertEqual(b.tree.selection(), ())
        # Selecting the same object again also reveals it.
        b.select(449)
        self.assertEqual(b._page, 2)
        self.assertEqual(b.tree.selection(), ('449',))

    def test_background_selection_preserves_the_visible_page(self):
        b = table_browser()
        b._populate()
        b._change_page(1)
        b.select(449, reveal=False)
        self.assertEqual(b._page, 1)
        self.assertEqual(b.selected, 449)
        self.assertEqual(b.tree.selection(), ())


class PositionWorkerTests(unittest.TestCase):
    def test_snapshot_skips_bad_orbits_and_carries_its_original_key(self):
        bad = SimpleNamespace(position=Mock(side_effect=ValueError('stale')))
        good = SimpleNamespace(position=Mock(return_value=(90, 45, 600)))
        results = SimpleQueue()
        PositionWorker._calculate(results, ('request',), (bad, good), 53, 8, START, Event())
        result = results.get_nowait()
        self.assertEqual(result.key, ('request',))
        self.assertEqual(result.positions, ((good, 90, 45, 600),))
        self.assertEqual(result.error, '')
        self.assertEqual(result.at, START)

    def test_cancelled_snapshot_never_publishes_a_partial_position_set(self):
        cancel = Event()
        first = SimpleNamespace(position=Mock(side_effect=lambda *args:(cancel.set() or (90, 45, 600))))
        second = SimpleNamespace(position=Mock())
        results = SimpleQueue()
        PositionWorker._calculate(results, ('cancelled',), (first, second), 53, 8, START, cancel)
        self.assertIsNone(results.get_nowait().positions)
        second.position.assert_not_called()

    def test_worker_snapshots_input_and_allows_only_one_pending_job(self):
        worker = PositionWorker()
        satellites = [object()]
        with patch('satellite_positions.Thread') as thread:
            self.assertTrue(worker.request(('first',), satellites, 53, 8, START))
            satellites.clear()
            self.assertFalse(worker.request(('second',), (), 53, 8, START))
        args = thread.call_args.kwargs['args']
        self.assertEqual(len(args[2]), 1)
        worker.results.put(PositionSnapshot(('first',), ()))
        self.assertEqual(worker.poll().key, ('first',))
        self.assertFalse(worker.pending)


class PositionSnapshotInterfaceTests(unittest.TestCase):
    def setUp(self):
        self.browser = b = SatelliteBrowser.__new__(SatelliteBrowser)
        b.catalog = SimpleNamespace(satellites={index:SimpleNamespace(epoch=START) for index in range(1001)})
        b.catalog.satellites[0].epoch = START-timedelta(days=8)
        b.observer = Mock(return_value=(53, 8, START))
        b.live = Mock(return_value=True)
        b._revision = 0
        b._position_context = None
        b._key = None
        b._position_time = None
        b._position_error = ''
        b.positions = ()
        b._position_worker = Mock(pending=False)
        b._position_worker.poll.return_value = None
        b._populate, b._update_map, b._update_details = Mock(), Mock(), Mock()
        b._update_status, b._update_overview = Mock(), Mock()

    def test_new_location_rejects_old_result_and_requests_new_context(self):
        b = self.browser
        old_context = (0, 0, 0, True, None)
        old_key = (0, 0, START, 0)
        b._position_worker.poll.return_value = PositionSnapshot((old_context, old_key), ('obsolete',))
        b.refresh_positions()
        self.assertEqual(b.positions, ())
        context, key = b._position_worker.request.call_args.args[0]
        self.assertEqual(context, (53, 8, 0, True, None))
        self.assertEqual(key, (53, 8, START, 0))

    def test_completed_live_snapshot_remains_coherent_while_next_second_is_requested(self):
        b = self.browser
        context = b._position_context = (53, 8, 0, True, None)
        old_key = (53, 8, START, 0)
        rows = ((b.catalog.satellites[0], 90, 45, 600),)
        captured_at = START+timedelta(microseconds=750000)
        b._position_worker.poll.return_value = PositionSnapshot((context, old_key), rows, at=captured_at)
        b.observer.return_value = (53, 8, START+timedelta(seconds=1))
        self.assertTrue(b.refresh_positions())
        self.assertIs(b.positions, rows)
        self.assertEqual(b._position_time, captured_at)
        self.assertEqual(b._older_orbits, 1)
        self.assertEqual(b._position_worker.request.call_args.args[0][1][2], START+timedelta(seconds=1))

    def test_manual_time_change_rejects_results_even_within_same_second(self):
        b = self.browser
        b.live.return_value = False
        old_context = b._position_context = (53, 8, 0, False, START)
        old_key = (53, 8, START, 0)
        b.observer.return_value = (53, 8, START+timedelta(microseconds=1))
        b._position_worker.poll.return_value = PositionSnapshot((old_context, old_key), ('obsolete',))
        b.refresh_positions()
        self.assertEqual(b.positions, ())
        self.assertEqual(b._position_worker.request.call_args.args[0][0][-1], START+timedelta(microseconds=1))

    def test_tracking_can_consume_ready_positions_before_the_scheduled_redraw(self):
        b = self.browser
        context = b._position_context = (53, 8, 0, True, None)
        key = (53, 8, START, 0)
        rows = ((object(), 90, 45, 600),)
        captured = START+timedelta(microseconds=750000)
        b._position_worker.poll.return_value = PositionSnapshot((context, key), rows, at=captured)
        self.assertTrue(b.poll_positions())
        self.assertIs(b.positions, rows)
        self.assertEqual(b._position_time, captured)
        b._update_map.assert_not_called()
        b._position_worker.poll.return_value = None
        self.assertTrue(b.refresh_positions())
        b._update_map.assert_called_once()


class ProgressiveOverviewTests(unittest.TestCase):
    def setUp(self):
        self.browser = b = SatelliteBrowser.__new__(SatelliteBrowser)
        b.plot = Mock()
        b.plot.show_all_paths.get.return_value = True
        b.catalog = SimpleNamespace(satellites={index:object() for index in range(1001)})
        b.observer = Mock(return_value=(53, 8, START))
        b.live = Mock(return_value=True)
        b._revision = 0
        b._overview_context = None
        b._overview_done = None
        b._overview_pending = False
        b._overview_cancel = Event()
        b._overview_results = SimpleQueue()

    def test_partial_results_display_without_finishing_or_restarting_worker(self):
        b = self.browser
        with patch('satellite_browser.Thread') as thread:
            b._update_overview()
            key = b._overview_context[0]
            paths = {1:((START, 90, 30),)}
            b._overview_results.put((key, paths, '', False, 200, 1001))
            b._update_overview()
        self.assertTrue(b._overview_pending)
        self.assertIsNone(b._overview_done)
        self.assertEqual(thread.call_count, 1)
        shown_paths, notice = b.plot.set_overview_paths.call_args.args
        self.assertEqual(shown_paths, paths)
        self.assertIn('200/1,001 checked', notice)
        self.assertIn('sampled every 60 s', notice)

    def test_long_job_survives_live_bucket_boundary_and_refreshes_after_completion(self):
        b = self.browser
        with patch('satellite_browser.Thread') as thread:
            b._update_overview()
            key = b._overview_context[0]
            cancel = b._overview_cancel
            b.observer.return_value = (53, 8, START+timedelta(minutes=11))
            b._update_overview()
            self.assertEqual(b._overview_context[0], key)
            self.assertFalse(cancel.is_set())
            b._overview_results.put((key, {}, '', True, 1001, 1001))
            b._update_overview()
            b.observer.return_value = (53, 8, START+timedelta(minutes=15))
            b._update_overview()
            self.assertEqual(thread.call_count, 1)
            b.observer.return_value = (53, 8, START+timedelta(minutes=16))
            b._update_overview()
            self.assertEqual(thread.call_count, 2)

    def test_worker_publishes_only_latest_snapshot_and_uses_coarse_large_catalog_step(self):
        results = SimpleQueue()
        key = (53, 8, START, 0, True)
        def calculate(*args, **kwargs):
            kwargs['progress']({1:()}, 20, 1001)
            kwargs['progress']({1:(), 2:()}, 40, 1001)
            return {1:(), 2:(), 3:()}
        with patch('satellite_browser.all_pass_tracks', side_effect=calculate) as calculate_mock:
            SatelliteBrowser._overview_worker(results, key, tuple(range(1001)), START, Event())
        self.assertEqual(results.qsize(), 1)
        result = results.get_nowait()
        self.assertEqual(result, (key, {1:(), 2:(), 3:()}, '', True, 1001, 1001))
        self.assertEqual(calculate_mock.call_args.kwargs['step_seconds'], 60)


if __name__ == '__main__':
    unittest.main()
