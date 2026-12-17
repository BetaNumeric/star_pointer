"""Optional real-Tk tracking check: python tests/gui_tracking_smoke.py.

Uses moving synthetic satellites and simulated servos, without hardware,
downloads, or changes to saved user settings.
"""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import time
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from ui_fixture import demo_app


class MovingSatellite:
    def __init__(self, norad, start, blocked):
        self.norad, self.epoch, self.blocked = norad, start, blocked
        self.name = f"Demo satellite {norad}"

    def position(self, latitude, longitude, moment):
        elapsed = (moment-self.epoch).total_seconds()
        if elapsed > 120:
            return 120, -5, 2000
        if self.norad == 1001:
            return (90+elapsed*.6) % 360, 2 if self.blocked[0] else 60, 500
        return 120, 55, 1000


def main():
    start, blocked = datetime.now(UTC), [False]
    satellites = {i:MovingSatellite(i, start, blocked) for i in (1001, 1002)}
    gaps = []
    with demo_app(satellites=satellites, pump_ms=300) as session:
        root, app, pump = session.root, session.app, session.pump

        last = [time.monotonic()]
        def probe():
            now = time.monotonic()
            gaps.append(now-last[0]);last[0] = now
            root.after(100, probe)
        root.after(100, probe)
        pump(500)
        browser, plot = app.satellite_browser, app.sky_plot
        app.controller.move = Mock(wraps=app.controller.move)
        app._select_satellite(1001)
        browser.follow_button.invoke();pump(650)
        assert app.tracker.active and app.tracker.target_id == 1001
        assert app.controller.move.call_count >= 2

        blocked[0] = True;pump(400)
        assert app.tracker.active and app.tracker.phase == 'waiting'
        assert app.controller.state.mode == 'HOLD'
        count = app.controller.move.call_count;pump(400)
        assert app.controller.move.call_count == count
        blocked[0] = False;pump(400)
        assert app.controller.move.call_count > count

        app.stop();pump(300)
        count = app.controller.move.call_count;pump(400)
        assert not app.tracker.active and app.controller.state.mode == 'HOLD'
        assert app.controller.move.call_count == count

        browser.follow_mode.set('Nearest distance')
        browser.search.set('no matching satellite')
        browser.follow_button.invoke();pump(400)
        assert app.tracker.active and app.tracker.target_id == 1001
        blocked[0] = True;pump(500)
        assert app.tracker.active and app.tracker.target_id == 1002
        assert app._selected_satellite == 1002
        app.star_browser.latitude.set('53.1');pump(250)
        assert not app.tracker.active and app.controller.state.mode == 'HOLD'

        blocked[0] = False
        browser.search.set('');app._select_satellite(1001)
        browser.follow_mode.set('Selected satellite')
        browser.follow_button.invoke();pump(300)
        assert app.tracker.active
        # One-shot Aim takes over without queuing STOP ahead of its MOVE.
        pump(50)
        if app.controller.pending:
            app.controller.tick()
        assert app.aim()
        assert not app.tracker.active
        pump(200)
        app.star_browser.live.set(False);pump(100)
        assert browser.follow_button.instate(['disabled'])

        moment = datetime.now(UTC)
        preview = tuple((moment+timedelta(seconds=i*10), az, 2 if i == 2 else 30)
                        for i, az in enumerate((90, 90, 0, 90)))
        plot.set_satellites(browser.positions, selected=1001, track=preview)
        red = plot.canvas.find_withtag('unreachable-satellite-path')
        assert red and all(plot.canvas.itemcget(item, 'fill') == app.palette['unreachable'] for item in red)
        assert max(gaps) < 1.0, max(gaps)
    print(f'PASS: selected/nearest tracking, gap waiting/reacquisition, STOP, context cancellation, Aim takeover, Live requirement and red previews; max UI gap {max(gaps)*1000:.0f} ms.')


if __name__ == '__main__':
    main()
