"""Real-Tk smooth motion, retained markers, picking and heartbeat regression.

Synthetic moving satellites, demo servos, temporary settings, no downloads.
"""
from datetime import datetime
from pathlib import Path
import sys
import time
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from ui_fixture import demo_app


class MovingSatellite:
    def __init__(self, norad, epoch):
        self.norad, self.epoch, self.name = norad, epoch, f'Motion {norad}'

    def position(self, lat, lon, moment):
        return (90 + (moment-self.epoch).total_seconds()*2 + (self.norad % 20)*.2) % 360, 45, 600


def main():
    epoch = datetime.now(UTC)
    satellites = {i: MovingSatellite(i, epoch) for i in range(1001, 2501)}
    with demo_app(satellites=satellites, pump_ms=200) as session:
        root, app, pump = session.root, session.app, session.pump
        plot, browser = app.sky_plot, app.satellite_browser
        pump(2300)
        assert len(plot._satellite_pixels) == 1500
        assert app.controller.ready and app.controller.state.mode == 'HOLD'
        app.controller.move = Mock(wraps=app.controller.move)
        samples, frames, gaps, last, probe_job = [], [], [], [time.monotonic()], [None]

        def probe():
            now = time.monotonic()
            gaps.append(now-last[0]); last[0] = now
            samples.append(plot._satellite_pixels[0][:2])
            frames.append(plot._animation_last)
            probe_job[0] = root.after(20, probe)

        probe(); pump(1250)
        root.after_cancel(probe_job[0])
        assert len(set(samples)) >= 12 and len(set(frames)) >= 15, (len(samples), len(set(samples)), len(set(frames)), max(gaps),
            plot._live_motion, plot._motion['satellite'].active_until-time.monotonic(),
            plot._motion['satellite'].points[1001])
        assert max(gaps) < .3, f'UI stalled for {max(gaps):.3f} s'
        assert app.controller.ready and app.controller.state.mode == 'HOLD'
        assert plot._satellite_pixels[0][-1] == 600, 'Range annotations must retain the source range'
        x, y = map(round, plot._satellite_pixels[0][:2])
        assert plot._satellite_photo.get(x, y) == tuple(bytes.fromhex(plot.theme['satellite'][1:]))
        assert plot._satellite_photo.transparency_get(0, 0)
        # Stop snapshot delivery briefly: existing canvas objects must move,
        # together with selection rings, without being rebuilt.
        browser.after_cancel(browser._timer)
        app.star_browser.after_cancel(app.star_browser._timer)
        sat = satellites[1001]
        plot.set_satellites(browser.positions, selected=sat.norad,
                            sample_time=browser._position_time, context=browser._position_context)
        row = next(row for row in plot._satellite_pixels if row[2].norad == sat.norad)
        markers = plot.canvas.find_withtag(f'satellite-{sat.norad}')
        pump(100)
        moved = next(row for row in plot._satellite_pixels if row[2].norad == sat.norad)
        assert moved[:2] != row[:2]
        assert plot.canvas.find_withtag(f'satellite-{sat.norad}') == markers
        assert plot._satellite_at(*moved[:2]) is not None
        browser._timer = browser.after(250, browser._tick)
        app.star_browser._timer = app.star_browser.after(1000, app.star_browser._tick)
        # Manual dates snap and stay fixed, rather than flying between epochs.
        app.star_browser.live.set(False)
        app.star_browser.time_text.set(epoch.strftime('%Y-%m-%d %H:%M:%S'))
        pump(800)
        fixed = plot._satellite_pixels[0][:2]
        pump(300)
        assert plot._satellite_pixels[0][:2] == fixed
        app.controller.move.assert_not_called()
    print(f'PASS: 1,500 animated satellites ({len(set(frames))} frames / 1.25 s), retained markers/picking, fixed manual time, no moves; largest UI gap {max(gaps)*1000:.0f} ms.')


if __name__ == '__main__':
    main()
