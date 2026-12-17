"""Real-Tk short-gap pre-positioning, waiting, reacquisition and slew overlay."""
from datetime import datetime, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from ui_fixture import demo_app


class GapSatellite:
    def __init__(self, norad, epoch, setting, gap_start):
        self.norad, self.epoch, self.setting, self.gap_start = norad, epoch, setting, gap_start
        self.name = 'Gap satellite' if norad == 1001 else 'Alternative'

    def position(self, latitude, longitude, moment):
        if self.norad == 1001:
            gap = self.gap_start[0]
            elapsed = (moment-gap).total_seconds() if gap is not None else -1
            in_gap = 0 <= elapsed < 3.5
            elevation = -5 if self.setting[0] else 7 if in_gap else 60
            azimuth = 155 if elapsed >= 3.5 else 90
            return azimuth, elevation, 500
        return 120, 55, 1000


def main():
    epoch, setting = datetime.now(UTC), [False]
    gap_start = [None]
    satellites = {i:GapSatellite(i, epoch, setting, gap_start) for i in (1001,1002)}
    with demo_app(satellites=satellites, pump_ms=100) as session:
        root, app, pump = session.root, session.app, session.pump

        def lines():
            return [item for item in app.sky_plot.canvas.find_withtag('planned-slew')
                    if app.sky_plot.canvas.type(item) == 'line']

        for _ in range(10):
            pump(150)
            controller = app.controller
            if controller.ready and controller.state.mode == 'HOLD' and not controller.pending:
                break
        assert controller.ready and controller.state.mode == 'HOLD', app.motion.get()
        app.speed.set('30')
        app.object_notebook.select(1)
        browser, plot = app.satellite_browser, app.sky_plot
        browser.follow_mode.set('Nearest distance')
        assert plot.show_tracked_label_only.get() and plot.show_tracked_distance.get()
        plot.tracked_distance_button.invoke()
        app.laser_button.invoke()
        for _ in range(6):
            pump(100)
            if controller.state.laser_on: break
        assert controller.state.laser_on, (app.motion.get(), app.laser_label.get())
        app.toggle_tracking()
        assert app.tracker.target_id == 1001
        gap_start[0] = datetime.now(UTC)+timedelta(seconds=1.6)
        for _ in range(45):
            pump()
            if app.tracker.gap_plan is not None:break
        assert app.tracker.gap_plan is not None
        assert app.tracker.target_id == 1001 and app.tracker.phase == 'repositioning'
        for _ in range(8):
            pump(50)
            if lines() and not controller.state.laser_on: break
        assert app.controller.state.laser_requested and not app.controller.state.laser_on
        assert lines(), 'No planned route while moving to the re-entry point.'
        assert 'Reserved re-entry' in browser.forecast_summary.get()
        assert not plot.canvas.find_withtag('next-satellite')
        app.theme_button.invoke();pump()
        assert all(plot.canvas.itemcget(item,'fill') == app.palette['slew'] for item in lines())
        app.theme_button.invoke();pump()
        for _ in range(30):
            pump()
            if app.tracker.phase == 'gap_wait' and app.controller.state.mode == 'HOLD':break
        assert app.tracker.phase == 'gap_wait' and app.controller.state.mode == 'HOLD'
        assert app.tracker.target_id == 1001
        assert not app.controller.state.laser_on
        assert not lines() and plot.canvas.find_withtag('planned-slew'), 'Waiting endpoint should remain marked.'
        for _ in range(40):
            pump()
            if app.tracker.gap_plan is None:break
        assert app.tracker.active and app.tracker.target_id == 1001 and app.tracker.gap_plan is None
        labels = []
        for _ in range(12):
            pump(100)
            labels = [plot.canvas.itemcget(item,'text') for item in plot.canvas.find_withtag('satellite-label')]
            if controller.state.laser_on and labels == ['Gap satellite']: break
        assert controller.state.laser_on, (app.tracker.status, app.motion.get(), app.laser_label.get())
        assert labels == ['Gap satellite'], (app.tracker.status, labels)

        # A horizon setting cannot be bridged: ordinary handoff also shows a route.
        setting[0] = True
        for _ in range(12):
            pump(50)
            if app.tracker.target_id == 1002 and lines():break
        assert app.tracker.active and app.tracker.target_id == 1002 and lines()
        app.stop();pump(250)
        assert not app.tracker.active and app.tracker.gap_plan is None
        assert app.controller.state.mode == 'HOLD' and not plot.canvas.find_withtag('planned-slew')
        assert not app.controller.state.laser_requested and not app.controller.state.laser_on
    print('PASS: short-gap identity retained, pre-positioned and held, same satellite reacquired, handoff route shown, theme/STOP clearing correct.')


if __name__ == '__main__':
    main()
