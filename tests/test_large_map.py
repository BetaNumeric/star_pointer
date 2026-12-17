"""Large catalogs retain satellite markers while limiting map name clutter."""
from pathlib import Path
from datetime import datetime, timezone
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sky_view import MAX_SATELLITE_LABELS, SkyPlot
from satellite_forecast import NextTarget
from ui_theme import DARK


class LargeMapTests(unittest.TestCase):
    def setUp(self):
        self.plot = p = SkyPlot.__new__(SkyPlot)
        p.canvas = Mock()
        p.canvas.winfo_width.return_value = p.canvas.winfo_height.return_value = 600
        p._geometry = (300, 300, 250)
        p.theme = DARK
        p._draw_paths = Mock()
        p.show_satellite_labels = Mock()
        p.show_satellite_labels.get.return_value = True
        p.selected_satellite = 1000
        p._nearest_zenith, p._nearest_distance = 1001, 1002
        p.satellites = tuple((SimpleNamespace(norad=1000+i, name=f'SAT {i}'),
                              i*17 % 360, 5+i/10, 1000+i) for i in range(500))

    def test_names_are_capped_but_all_visible_markers_and_pick_targets_remain(self):
        self.plot._draw_satellites()
        self.assertEqual(len(self.plot._satellite_pixels), 500)
        self.assertEqual(self.plot.canvas.create_rectangle.call_count, 500)
        self.assertEqual(self.plot.canvas.create_text.call_count, MAX_SATELLITE_LABELS)
        self.assertTrue(self.plot.satellite_labels_limited)
        self.assertEqual(self.plot.satellite_label_count, MAX_SATELLITE_LABELS)
        labelled = {call.kwargs['text'] for call in self.plot.canvas.create_text.call_args_list}
        # The three important labels have low elevation but remain visible.
        self.assertTrue({'SAT 0', 'SAT 1', 'SAT 2'} <= labelled)
        self.assertIn('SAT 499', labelled)
        self.assertNotIn('SAT 3', labelled)
        unlabelled = next(row for row in self.plot._satellite_pixels if row[2].name == 'SAT 3')
        self.assertEqual(self.plot._satellite_at(*unlabelled[:2])[0].name, 'SAT 3')

    def test_names_can_be_hidden_without_hiding_any_satellites(self):
        self.plot.show_satellite_labels.get.return_value = False
        self.plot._draw_satellites()
        self.assertEqual(len(self.plot._satellite_pixels), 500)
        self.plot.canvas.create_text.assert_not_called()
        self.assertEqual(self.plot.satellite_label_count, 0)
        self.assertFalse(self.plot.satellite_labels_limited)

    def test_satellite_layer_hides_markers_labels_forecast_and_pick_targets(self):
        p = self.plot
        p._draw_satellites()
        self.assertTrue(p._satellite_pixels)
        p.canvas.reset_mock()
        p.show_satellites = Mock(get=Mock(return_value=False))
        p._draw_satellites()
        self.assertEqual(p._satellite_pixels,[])
        self.assertIsNone(p._next_satellite_pixel)
        self.assertIsNone(p._satellite_at(200,200))
        p.canvas.create_rectangle.assert_not_called()
        p.canvas.create_text.assert_not_called()
        self.assertEqual(p.selected_satellite,1000)
        self.assertEqual(len(p.satellites),500)
        p.show_satellites.get.return_value = True
        p._draw_satellites()
        self.assertEqual(len(p._satellite_pixels),500)

    def test_small_catalogs_show_every_label(self):
        self.plot.satellites = self.plot.satellites[:20]
        self.plot._draw_satellites()
        self.assertEqual(self.plot.canvas.create_text.call_count, 20)
        self.assertFalse(self.plot.satellite_labels_limited)

    def test_tracked_only_shows_the_active_name_with_other_labels_off(self):
        p = self.plot
        p.show_satellite_labels.get.return_value = False
        p.show_tracked_label_only = Mock(get=Mock(return_value=True))
        p.tracked_satellite = 1004
        p._draw_satellites()
        self.assertEqual(p.canvas.create_rectangle.call_count, 500)
        self.assertEqual(p.canvas.create_text.call_count, 1)
        self.assertEqual(p.canvas.create_text.call_args.kwargs['text'], 'SAT 4')
        p.canvas.create_text.reset_mock()
        p.tracked_satellite = None
        p._draw_satellites()
        p.canvas.create_text.assert_not_called()

    def test_next_diamond_marks_the_current_position_and_remains_pickable(self):
        p = self.plot
        sat, az, el, distance = p.satellites[7]
        prediction = NextTarget(sat.norad, datetime(2026, 11, 8, 12, tzinfo=timezone.utc), 90, 65, 500)
        p.next_satellite = (sat, prediction)
        p._draw_satellites()
        x, y = p._project(az, el)
        self.assertEqual(p._next_satellite_pixel[:2], (x, y))
        self.assertFalse(p._next_satellite_pixel[4])
        self.assertEqual(p._satellite_at(x, y)[0], sat)
        self.assertEqual(p.canvas.create_polygon.call_args.kwargs['outline'], DARK['forecast'])

    def test_future_rising_candidate_uses_a_distinct_forecast_position(self):
        p = self.plot
        sat = p.satellites[7][0]
        p.satellites = ((sat, 90, -5, 1000),)
        p.next_satellite = (sat, NextTarget(sat.norad, datetime(2026, 11, 8, 12, tzinfo=timezone.utc), 90, 65, 500))
        p._draw_satellites()
        self.assertEqual(len(p._satellite_pixels), 0)
        x, y = p._project(90, 65)
        self.assertEqual(p._next_satellite_pixel[:2], (x, y))
        self.assertTrue(p._next_satellite_pixel[4])
        self.assertEqual(p._satellite_at(x, y)[0], sat)

    def test_tracked_only_and_all_labels_are_mutually_exclusive(self):
        p = self.plot
        p.show_tracked_label_only = Mock(get=Mock(return_value=True))
        p._draw_satellites = Mock()
        p._tracked_labels_changed()
        p.show_satellite_labels.set.assert_called_once_with(False)
        p._satellite_labels_changed()
        p.show_tracked_label_only.set.assert_called_once_with(False)

    def test_distance_alone_follows_the_active_target_with_all_names_off(self):
        p = self.plot
        p.show_satellite_labels.get.return_value = False
        p.show_tracked_distance = Mock(get=Mock(return_value=True))
        p.tracked_satellite = 1004
        p._draw_satellites()
        self.assertEqual(p.canvas.create_text.call_args.kwargs['text'], '1,004 km')
        self.assertEqual(len(p._satellite_pixels), 500)
        p.tracked_satellite = 1005
        p._draw_satellites()
        self.assertEqual(p.canvas.create_text.call_args.kwargs['text'], '1,005 km')
        p.canvas.create_text.reset_mock()
        p.tracked_satellite = None
        p._draw_satellites()
        p.canvas.create_text.assert_not_called()

    def test_distance_can_be_added_to_the_tracked_name_without_other_ranges(self):
        p = self.plot
        p.show_tracked_distance = Mock(get=Mock(return_value=True))
        p.tracked_satellite = 1004
        p._draw_satellites()
        texts = [call.kwargs['text'] for call in p.canvas.create_text.call_args_list]
        self.assertIn('SAT 4 · 1,004 km', texts)
        self.assertEqual(sum(' km' in text for text in texts), 1)


if __name__ == '__main__':
    unittest.main()
