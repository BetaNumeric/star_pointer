"""Optional real-Tk stress check: python tests/gui_path_smoke.py (desktop required).

Uses synthetic copies of the historical ISS fixture and simulated transport;
does not open hardware ports, download data, or change saved observer settings.
"""
import json
from pathlib import Path
import sys
import time
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from satellites import parse_catalog
from ui_fixture import demo_app


def main():
    fixture = json.loads(Path(__file__).with_name('data').joinpath('satellite_omm.json').read_text())[0]
    with demo_app() as session:
        root, app, pump = session.root, session.app, session.pump
        catalog = session.catalog

        pump(500)
        assert app.controller.ready and app.controller.state.mode == 'HOLD'
        catalog.satellites = parse_catalog([
            dict(fixture, NORAD_CAT_ID=100000+i, OBJECT_NAME=f'Test satellite {i}') for i in range(32)])
        browser = app.satellite_browser
        browser._revision += 1
        app.star_browser.live.set(False)
        app.star_browser.time_text.set('2019-12-09 20:42:00')
        app.controller.move = Mock(wraps=app.controller.move)
        gaps, last, completed = [], [time.monotonic()], [None]

        def probe():
            now = time.monotonic()
            gaps.append(now-last[0]);last[0] = now
            # Exercise native canvas calls while the CPU worker is active.
            app.sky_plot.star_labels_button.invoke()
            if browser._overview_done is not None:
                if completed[0] is None:
                    completed[0] = now
                elif now-completed[0] > .3:
                    root.quit()
                    return
            root.after(100, probe)

        root.after(50, probe)
        app.sky_plot.all_paths_button.invoke()
        root.after(20000, root.quit);root.mainloop()
        assert completed[0] is not None, 'Path overview did not finish within 20 seconds.'
        assert len(app.sky_plot.overview_paths) == 32
        assert app.controller.ready and app.controller.state.mode == 'HOLD', 'Heartbeat was interrupted.'
        assert max(gaps) < 1.0, f'UI stalled for {max(gaps):.2f} seconds.'
        # Reuse the completed overview to exercise live horizon changes on Tk.
        plot = app.sky_plot
        satellite = next(iter(catalog.satellites.values()))
        plot.set_satellites(())
        assert not plot.canvas.find_withtag('satellite-path')
        plot.set_satellites(((satellite,90,45,1000),))
        assert plot.canvas.find_withtag('satellite-path')
        assert set(plot._path_analysis) == {satellite.norad}
        plot.set_satellites(((satellite,90,-1,1000),))
        assert not plot.canvas.find_withtag('satellite-path')
        plot.set_satellites(((satellite,90,0,1000),))
        assert plot.canvas.find_withtag('satellite-path')
        app.controller.move.assert_not_called()
    print(f'PASS: 32 cached paths, live horizon filtering, repeated label redraws, largest UI gap {max(gaps)*1000:.0f} ms; no movement or timeout.')


if __name__ == '__main__':
    main()
