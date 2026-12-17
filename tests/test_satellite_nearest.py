"""Compare angular/physical proximity independently of list search and reach."""
from pathlib import Path
import sys
from types import SimpleNamespace
import tkinter as tk
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from satellites import nearest_satellites
from satellite_browser import SatelliteBrowser


def row(norad, name, elevation, distance):
    return (SimpleNamespace(norad=norad, name=name), 90, elevation, distance)


class NearestSatelliteTests(unittest.TestCase):
    def test_zenith_and_physical_distance_are_different_comparisons(self):
        overhead = row(1, 'High overhead', 89, 35000)
        near = row(2, 'Low nearby', 15, 600)
        zenith, distance = nearest_satellites((near, overhead))
        self.assertIs(zenith, overhead)
        self.assertIs(distance, near)

    def test_horizon_filter_is_explicit_and_includes_the_horizon(self):
        below = row(1, 'Below', -2, 400)
        horizon = row(2, 'Horizon', 0, 1200)
        self.assertIs(nearest_satellites((below, horizon))[1], below)
        self.assertEqual(nearest_satellites((below, horizon), True), (horizon, horizon))
        self.assertEqual(nearest_satellites((below,), True), (None, None))

    def test_empty_and_single_object_catalogs(self):
        self.assertEqual(nearest_satellites(()), (None, None))
        only = row(1, 'Only', 90, 400)
        self.assertEqual(nearest_satellites((only,)), (only, only))

    def test_unrounded_values_determine_the_winner_and_ties_are_stable(self):
        first = row(1, 'A', 80.001, 500.001)
        second = row(2, 'B', 80.002, 500.002)
        self.assertEqual(nearest_satellites((first, second)), (second, first))
        tied = row(3, 'C', 80.001, 500.001)
        self.assertEqual(nearest_satellites((tied, first)), (first, first))


class NearestInterfaceTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tcl()
        self.browser = b = SatelliteBrowser.__new__(SatelliteBrowser)
        b.positions = (row(1, 'Overhead', 80, 1500), row(2, 'Nearby', 20, 600))
        b.above_horizon = tk.BooleanVar(root, value=False)
        b.zenith_summary = tk.StringVar(root)
        b.distance_summary = tk.StringVar(root)
        b.comparison_scope = tk.StringVar(root)
        b.search = tk.StringVar(root, value='unrelated search')
        b.zenith_button, b.distance_button = Mock(), Mock()
        b.on_select, b.tree = Mock(), Mock()
        b.plot = Mock()

    def test_summaries_name_both_winners_and_make_units_explicit(self):
        self.browser._update_nearest()
        self.assertIn('Overhead', self.browser.zenith_summary.get())
        self.assertIn('10.0° from zenith', self.browser.zenith_summary.get())
        self.assertIn('Nearby', self.browser.distance_summary.get())
        self.assertIn('600 km (straight line)', self.browser.distance_summary.get())
        self.assertIn('2 positioned objects', self.browser.comparison_scope.get())

    def test_search_does_not_change_winners_but_horizon_filter_does(self):
        below = row(3, 'Below', -1, 300)
        self.browser.positions += (below,)
        self.browser._update_nearest()
        self.assertIn('Below', self.browser.distance_summary.get())
        self.assertIn('below horizon', self.browser.distance_summary.get())
        self.browser.above_horizon.set(True)
        self.browser._update_nearest()
        self.assertIn('Nearby', self.browser.distance_summary.get())
        self.assertIn('above horizon', self.browser.comparison_scope.get())

    def test_clicking_a_summary_selects_and_reveals_the_current_winner_only(self):
        self.browser._select_nearest('distance')
        self.browser.on_select.assert_called_once_with(2)
        self.browser.tree.see.assert_called_once_with('2')
        self.assertEqual(self.browser.search.get(), '')
        self.browser.positions = (row(4, 'New nearby', 50, 450),)
        self.browser._select_nearest('distance')
        self.browser.on_select.assert_called_with(4)

    def test_missing_positions_clear_the_summaries_and_disable_selection(self):
        self.browser._update_nearest()
        self.browser.positions = ()
        self.browser._update_nearest()
        self.assertEqual(self.browser.distance_summary.get(), 'No current positions')
        self.browser.zenith_button.configure.assert_called_with(state='disabled')
        self.browser.distance_button.configure.assert_called_with(state='disabled')
        self.browser._select_nearest('zenith')
        self.browser.on_select.assert_not_called()


if __name__ == '__main__':
    unittest.main()
