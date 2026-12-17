from unittest import TestCase
from unittest.mock import Mock

from sky_geometry import Alignment
from satellite_tracking import Tracker
from test_deep_space import probes, LAT, LON, START
from ui_fixture import make_app


class ProbeTargetTests(TestCase):
    def setUp(self):
        self.app = app = make_app(self)
        app.probe_browser = Mock(models=probes(), selected=None)
        app.space_notebook = Mock()
        app.probe_browser.direction.side_effect = lambda key:app.probe_browser.models[key].position(LAT, LON, START)[:2]
        app.star_browser.observer.return_value = (LAT, LON, START)

    def test_probe_selection_stages_coordinates_without_moving_or_polluting_the_earth_catalog(self):
        app = self.app
        app._select_probe(-31)
        self.assertEqual((app._target_mode, app._selected_probe), ('probe', -31))
        app.space_notebook.select.assert_called_with(1)
        self.assertAlmostEqual(app._sky_coordinates()[0], 118.917953749)
        self.assertIn('Voyager 1', app.sky_status.get())
        app.controller.move.assert_not_called()
        self.assertTrue(app.aim())
        move = app.controller.move.call_args.args
        self.assertAlmostEqual(move[0], -28.917953749)
        self.assertAlmostEqual(move[1], 55.831959636)

    def test_juice_can_be_selected_and_aimed_with_the_existing_mount_controls(self):
        app = self.app
        app._select_probe(-28)
        self.assertEqual(app._selected_probe, -28)
        self.assertIn('JUICE', app.sky_status.get())
        app.controller.move.assert_not_called()
        self.assertTrue(app.aim())
        pan, tilt, _ = app.controller.move.call_args.args
        self.assertAlmostEqual(pan, 47.867009126)
        self.assertAlmostEqual(tilt, -59.076668176)

    def test_below_horizon_limit_missing_or_expired_data_never_produce_an_aim(self):
        app = self.app
        app._select_probe(-32)
        self.assertFalse(app.aim()); app.controller.move.assert_not_called()
        app.probe_browser.direction.side_effect = ValueError('Load deep-space data for this date')
        app._select_probe(-31)
        self.assertFalse(app.aim()); self.assertIn('Load deep-space', app.sky_status.get())
        app.controller.move.assert_not_called()
        app.probe_browser.direction.side_effect = None
        app.probe_browser.direction.return_value = (90, 7)
        self.assertFalse(app.aim()); app.controller.move.assert_not_called()

    def test_switching_to_other_target_types_clears_probe_selection(self):
        app = self.app
        app._select_probe(-31); app.sky_azimuth.set('100')
        self.assertEqual(app._target_mode, 'sky')
        app.probe_browser.select.assert_called_with(None)

    def test_existing_tracker_accepts_probes_and_stops_when_the_table_runs_out(self):
        app = self.app; at = [0.]
        app.controller.command_error_revision = 0
        tracker = Tracker(app.controller, clock=lambda:at[0])
        tracker.start('selected', selected=-31)
        parameters = dict(satellites=probes(), positions=(), positions_time=None, latitude=LAT,
                          longitude=LON, moment=START, alignment=Alignment(), speed=8, gap_wait_seconds=0)
        tracker.tick(**parameters)
        self.assertTrue(tracker.active); self.assertEqual(tracker.target_id, -31)
        self.assertIn('Voyager 1', tracker.status); self.assertTrue(app.controller.move.called)
        at[0] += 1
        tracker.tick(**(parameters | dict(moment=probes()[-31].end)))
        self.assertFalse(tracker.active); self.assertIn('cached table', tracker.status)
