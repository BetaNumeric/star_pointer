"""Sampled pass coverage distinguishes servo gaps and excessive axis rates."""
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from pass_preview import analyze_pass
from sky_geometry import Alignment
from sky_view import SkyPlot
from ui_theme import DARK


START = parse_utc('2026-11-08 12:00:00')


def points(*directions, seconds=10):
    return tuple((START+timedelta(seconds=index*seconds), az, el)
                 for index, (az, el) in enumerate(directions))


class PassPreviewTests(unittest.TestCase):
    def test_complete_reachable_pass_has_one_sampled_window(self):
        track = points((90, 10), (100, 20), (110, 30))
        preview = analyze_pass(track, Alignment(), 8)
        self.assertFalse(preview.has_gaps)
        self.assertEqual(preview.reachable_windows, ((track[0][0], track[-1][0]),))
        self.assertEqual((preview.reachable_samples, preview.total_samples), (3, 3))
        self.assertIn('preview samples', preview.summary)

    def test_low_elevation_limit_splits_two_reachable_windows(self):
        track = points((90, 20), (91, 20), (92, 6), (91, 20), (90, 20))
        preview = analyze_pass(track, Alignment())
        self.assertEqual([segment.reachable for segment in preview.segments], [True, False, True])
        self.assertEqual(preview.reachable_windows, ((track[0][0], track[1][0]), (track[3][0], track[4][0])))
        self.assertIn('2 reachable windows', preview.summary)
        self.assertIn('servo limit', preview.summary)

    def test_tilt_limit_between_two_reachable_endpoints_is_blocked(self):
        preview = analyze_pass(points((44, 5), (136, 5)), Alignment())
        self.assertEqual(preview.reachable_samples, 2)
        self.assertTrue(preview.has_gaps)
        self.assertEqual(preview.segments[0].reason, 'servo limit')

    def test_vector_midpoint_does_not_invent_a_gap_through_zenith(self):
        preview = analyze_pass(points((90, 89), (270, 89)), Alignment(), 8)
        self.assertFalse(preview.has_gaps)

    def test_reachable_positions_can_require_more_axis_speed(self):
        track = points((10, 45), (170, 45))
        self.assertFalse(analyze_pass(track, Alignment()).has_gaps)
        preview = analyze_pass(track, Alignment(), 8)
        self.assertTrue(preview.has_gaps)
        self.assertEqual(preview.segments[0].reason, 'speed limit')
        self.assertFalse(preview.reachable_windows)
        self.assertIn('no reachable window', preview.summary)

    def test_duplicate_endpoints_do_not_create_false_timing_gaps(self):
        track = points((90, 20), (91, 21))
        preview = analyze_pass(track+(track[-1],), Alignment(), 8)
        self.assertFalse(preview.has_gaps)
        self.assertEqual(preview.total_samples, 2)

    def test_low_elevation_and_invalid_alignment_are_not_reachable(self):
        for track, alignment in ((points((90, 3), (91, 3)), Alignment()),
                                 (points((90, 30), (91, 30)), None)):
            preview = analyze_pass(track, alignment)
            self.assertTrue(preview.has_gaps)
            self.assertEqual(preview.reachable_samples, 0)

    def test_empty_single_and_invalid_speed(self):
        self.assertEqual(analyze_pass((), Alignment()).total_samples, 0)
        self.assertFalse(analyze_pass(points((90, 20)), Alignment()).has_gaps)
        for speed in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                analyze_pass((), Alignment(), speed)


class MapPassCoverageTests(unittest.TestCase):
    def setUp(self):
        self.plot = p = SkyPlot.__new__(SkyPlot)
        p.canvas = Mock()
        p.theme = DARK
        p._geometry = (200, 200, 150)
        p._path_key, p._path_revision = None, 0
        p._path_analysis, p._path_analysis_context = {}, None
        p.alignment, p._tracking_speed = Alignment(), 8
        p.selected_satellite, p._nearest_zenith, p._nearest_distance = 1, 1, None
        p.show_all_paths = Mock()
        p.show_all_paths.get.return_value = True
        p.satellite_track = points((90, 20), (91, 20), (92, 6))
        p.overview_paths = {2:points((90, 20), (91, 20), (92, 6))}
        p.satellites = tuple((SimpleNamespace(norad=i),90,20,1000) for i in (1,2))

    def test_red_gaps_and_nearest_color_appear_in_both_path_layers(self):
        self.plot._draw_paths()
        lines = self.plot.canvas.create_line.call_args_list
        self.assertEqual(len(lines), 4)
        gaps = [call for call in lines if 'unreachable-satellite-path' in call.kwargs['tags']]
        self.assertEqual(len(gaps), 2)
        self.assertTrue(all(call.kwargs['fill'] == DARK['unreachable'] for call in gaps))
        self.assertTrue(all(call.kwargs['dash'] == (2, 4) for call in gaps))
        self.assertTrue(any(call.kwargs['fill'] == DARK['path_zenith'] for call in lines))

    def test_geometry_redraw_reuses_coverage_but_alignment_and_speed_invalidate_it(self):
        with patch('sky_view.analyze_pass', wraps=analyze_pass) as analyze:
            self.plot._draw_paths()
            self.assertEqual(analyze.call_count, 2)
            self.plot._geometry = (220, 220, 200)
            self.plot._draw_paths()
            self.assertEqual(analyze.call_count, 2)
            self.plot.set_tracking_speed(9)
            self.assertEqual(analyze.call_count, 4)
            self.plot.alignment = Alignment(100)
            self.plot._draw_paths()
            self.assertEqual(analyze.call_count, 6)


if __name__ == '__main__':
    unittest.main()
