"""Next-target forecasts share tracking rules and cannot command movement."""
from concurrent.futures import CancelledError
from datetime import timedelta
from pathlib import Path
from queue import SimpleQueue
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from satellite_forecast import ForecastResult, ForecastWorker, NextTarget, forecast_next
from sky_geometry import Alignment
from ui_fixture import make_app


START = parse_utc('2026-11-08 12:00:00')


def satellite(norad, path):
    return SimpleNamespace(norad=norad, name=f'Sat {norad}',
                           position=Mock(side_effect=lambda lat, lon, moment:path((moment-START).total_seconds())))


class ForecastTests(unittest.TestCase):
    def forecast(self, satellites, **overrides):
        args = dict(satellites={s.norad:s for s in satellites}, mode='nearest_distance', current_id=1,
                    latitude=53, longitude=8, start=START, alignment=Alignment(), speed=8, horizon_seconds=60)
        args.update(overrides)
        return forecast_next(**args)

    def test_distance_handoff_is_predicted_and_refined(self):
        current = satellite(1, lambda t:(90, 60, 500+10*t))
        upcoming = satellite(2, lambda t:(110, 60, 900-10*t))
        result = self.forecast((current, upcoming))
        self.assertEqual(result.norad, 2)
        self.assertTrue(20 < (result.at-START).total_seconds() <= 21)
        self.assertEqual((result.azimuth, result.elevation), (110, 60))

    def test_zenith_mode_uses_elevation_instead_of_distance(self):
        current = satellite(1, lambda t:(90, 70-t*.5, 100))
        upcoming = satellite(2, lambda t:(110, 50+t*.5, 1000))
        result = self.forecast((current, upcoming), mode='nearest_zenith')
        self.assertEqual(result.norad, 2)
        self.assertTrue(20 < (result.at-START).total_seconds() <= 21)

    def test_next_target_is_not_simply_the_present_runner_up(self):
        current = satellite(1, lambda t:(90, 60, 500+10*t))
        runner_up = satellite(2, lambda t:(100, 60 if t < 5 else -5, 900))
        upcoming = satellite(3, lambda t:(110, 60, 1000-10*t))
        result = self.forecast((current, runner_up, upcoming))
        self.assertEqual(result.norad, 3)
        self.assertTrue(25 < (result.at-START).total_seconds() <= 26)

    def test_servo_and_speed_limits_exclude_unfollowable_targets(self):
        current = satellite(1, lambda t:(90, 60, 1000))
        blocked = satellite(2, lambda t:(90, 7, 1))
        too_fast = satellite(3, lambda t:((90-40*t) % 360, 85, 2))
        upcoming = satellite(4, lambda t:(110, 60, 2000-100*t))
        result = self.forecast((current, blocked, too_fast, upcoming))
        self.assertEqual(result.norad, 4)
        self.assertTrue(10 < (result.at-START).total_seconds() <= 11)

    def test_selected_mode_and_no_future_change_have_no_next_marker(self):
        current = satellite(1, lambda t:(90, 60, 500))
        self.assertIsNone(self.forecast((current,), mode='selected'))
        current.position.assert_not_called()
        self.assertIsNone(self.forecast((current,), horizon_seconds=10))

    def test_waiting_can_predict_a_target_that_is_not_yet_above_horizon(self):
        rising = satellite(2, lambda t:(90, 10 if t >= 12 else -5, 500))
        result = self.forecast((rising,), current_id=None)
        self.assertEqual(result.norad, 2)
        self.assertTrue(12 <= (result.at-START).total_seconds() < 13)

    def test_cancellation_discards_partial_work(self):
        cancel = Event();cancel.set()
        current = satellite(1, lambda t:(90, 60, 500))
        with self.assertRaises(CancelledError):
            self.forecast((current,), cancel=cancel)
        current.position.assert_not_called()
        results = SimpleQueue()
        ForecastWorker._calculate(results, ('old',), dict(satellites={1:current}, mode='nearest_distance', current_id=1,
                                  latitude=53, longitude=8, start=START, alignment=Alignment(), speed=8, cancel=cancel))
        self.assertTrue(results.get_nowait().cancelled)

    def test_worker_snapshots_the_catalog_and_limits_pending_jobs(self):
        worker, sources = ForecastWorker(), {1:object()}
        with patch('satellite_forecast.Thread') as thread:
            self.assertTrue(worker.request(('first',), satellites=sources))
            sources.clear()
            self.assertFalse(worker.request(('second',), satellites={}))
        self.assertEqual(len(thread.call_args.kwargs['args'][2]['satellites']), 1)
        worker.results.put(ForecastResult(('first',)))
        self.assertEqual(worker.poll().key, ('first',))
        self.assertFalse(worker.pending)

    def test_forecast_can_be_cancelled_while_yielding_to_the_interface(self):
        busy, cancel = Event(), Event()
        busy.set()
        current = satellite(1, lambda t:(90, 60, 500))
        with patch('satellite_forecast.time.sleep', side_effect=lambda seconds:cancel.set()):
            with self.assertRaises(CancelledError):
                self.forecast((current,), cancel=cancel, foreground_busy=busy)
        current.position.assert_not_called()


class ForecastIntegrationTests(unittest.TestCase):
    def test_outdated_forecast_cannot_replace_the_next_target_after_a_switch(self):
        app = make_app(self)
        app.tracker = SimpleNamespace(active=True, mode='nearest_distance', target_id=1)
        app._tracking_context = ('live',)
        app._forecast_context = app._forecast_key = None
        app._forecast_serial = 0
        app._forecast_next = app._forecast_refresh_at = None
        app._forecast_status = ''
        app._forecast_worker = Mock(pending=False, poll=Mock(return_value=None))
        sat = satellite(1, lambda t:(90, 60, 500))
        app.satellite_browser.catalog = SimpleNamespace(satellites={1:sat})
        params = (53, 8, START, Alignment(), 8, ('live',))
        app._forecast_tick(params)
        old_key = app._forecast_key
        app.tracker.target_id = 2
        prediction = NextTarget(1, START+timedelta(seconds=20), 90, 60, 500)
        app._forecast_worker.poll.return_value = ForecastResult(old_key, prediction)
        app._forecast_tick(params)
        self.assertIsNone(app._forecast_next)
        app.sky_plot.set_tracking_state.assert_called_with(2, None)
        self.assertNotEqual(app._forecast_key, old_key)
        app._forecast_worker.poll.return_value = ForecastResult(app._forecast_key, prediction)
        app._forecast_tick(params)
        app.sky_plot.set_tracking_state.assert_called_with(2, (sat, prediction))
        app.tracker.active = False
        app._forecast_worker.poll.return_value = None
        app._forecast_tick(None)
        app.sky_plot.set_tracking_state.assert_called_with(None, None)
        app.satellite_browser.show_forecast.assert_called_with('')
        app.controller.move.assert_not_called()


if __name__ == '__main__':
    unittest.main()
