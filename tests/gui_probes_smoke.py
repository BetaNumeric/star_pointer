"""Real Tk, recorded JPL tables and simulated servos; no network or hardware."""
from datetime import timedelta
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from deep_space import AU_KM, PROBES
from ui_fixture import demo_app


def main():
    payloads = json.loads(Path(__file__).with_name('data').joinpath('probe_ephemerides.json').read_text())
    start = parse_utc('2026-11-13 10:00:00')
    began = time.monotonic()
    with demo_app() as session:
        app, root, pump = session.app, session.root, session.pump
        browser, plot = app.probe_browser, app.sky_plot
        app.star_browser.observer = lambda:(float(app.star_browser.latitude.get()), float(app.star_browser.longitude.get()),
                                            start+timedelta(seconds=time.monotonic()-began))
        app.satellite_browser.observer = app.star_browser.observer
        app.star_browser.live.set(True)
        app._observer_refreshed(); pump(1000)
        app.controller.move = Mock(wraps=app.controller.move)
        assert len(browser.positions) == 0 and not browser.loader.pending
        browser.loader.download = Mock(side_effect=lambda target, *_:payloads[str(target)])
        app.object_notebook.select(1); app.space_notebook.select(1)
        browser.load_button.invoke(); pump(800)
        assert browser.tree.winfo_ismapped() and browser.follow_button.winfo_ismapped()
        assert {probe.horizons_id for probe, *_ in browser.positions} == set(PROBES), browser.status.get()
        assert browser.loader.download.call_count == len(PROBES)
        assert int(browser.tree.cget('height')) >= len(PROBES)
        assert set(browser.tree.get_children()) == {str(target) for target in PROBES}
        assert {row[2].horizons_id for row in plot._probe_pixels} == {-31, -28}, 'Only Voyager 1 and JUICE are above the Bremen horizon'
        assert not app.controller.move.called, 'Loading and showing probes never moves the pointer'
        for target in (-98, -170, -28, -159):
            assert browser.tree.bbox(str(target)), 'All six spacecraft rows fit in the list'
            browser.tree.selection_set(str(target)); pump(100)
            assert browser.selected == target and app._selected_probe == target
            assert PROBES[target] in browser.details.get() and 'AU' in browser.details.get()
            assert 'light time' in browser.details.get()
            if target == -170:
                assert '1.66 million km' in browser.details.get() and '5.5 s' in browser.details.get()
        assert not app.controller.move.called, 'Browsing the new spacecraft only stages their directions'
        row = next(row for row in plot._probe_pixels if row[2].horizons_id == -31)
        assert row[2].horizons_id == -31 and row[-1]/AU_KM > 170
        plot._pick(SimpleNamespace(x=row[0], y=row[1])); pump(150)
        assert browser.selected == -31 and app._target_mode == 'probe'
        assert app.object_notebook.index('current') == 1 and app.space_notebook.index('current') == 1
        assert 'AU' in browser.details.get() and 'light time' in browser.details.get()
        assert not app.controller.move.called, 'Map selection stages the target without a MOVE'
        assert str(app.aim_button.cget('state')) == 'normal'
        assert app.aim(); pump(1500)
        assert app.controller.move.called
        app.controller.move.reset_mock()
        browser.follow_button.invoke(); pump(1000)
        assert app.tracker.active and app.tracker.target_id == -31 and app._tracking_source == 'probe', app.tracker.status
        assert str(browser.follow_button.cget('text')) == 'Stop'
        shared = json.loads(session.sync_state.read_text())
        assert shared['tracking']['target_id'] == -31 and shared['tracking']['kind'] == 'probe'
        assert shared['settings']['mode'] == 'selected' and shared['settings']['selected'] is None
        labels = [plot.canvas.itemcget(item, 'text') for item in plot.canvas.find_withtag('probe') if plot.canvas.type(item) == 'text']
        assert any('Voyager 1' in text and 'AU' in text for text in labels), labels
        assert not plot.show_satellite_labels.get() and not plot.show_probe_labels.get()
        plot.tracked_label_button.invoke(); pump(100)
        labels = [plot.canvas.itemcget(item, 'text') for item in plot.canvas.find_withtag('probe') if plot.canvas.type(item) == 'text']
        assert any('AU' in text and 'Voyager' not in text for text in labels), labels
        plot.tracked_label_button.invoke(); pump(100)
        plot.probes_button.invoke(); pump(100)
        assert not plot._probe_pixels and app.tracker.active
        plot.probes_button.invoke(); pump(100)
        assert {row[2].horizons_id for row in plot._probe_pixels} == {-31, -28}
        app.dark_mode.set(False); pump(150); app.dark_mode.set(True); pump(150)
        assert plot.canvas.find_withtag('probe')
        root.geometry('960x650'); plot.layers_toggle.invoke(); pump(250)
        assert plot.canvas.winfo_height() >= 140, plot.canvas.winfo_height()
        for button in (plot.probes_button, plot.probe_labels_button):
            assert button.winfo_ismapped()
            assert button.winfo_rootx()+button.winfo_width() <= plot.winfo_rootx()+plot.winfo_width()
        # Aircraft blanking is still the controller hook used by probe moves.
        app._poll_aircraft_guard = Mock(wraps=app._poll_aircraft_guard)
        app.tracker._last_target = None
        pump(300)
        assert app._poll_aircraft_guard.called
        browser.follow_button.invoke(); pump(300)
        assert not app.tracker.active
        app._select_probe(-28); pump(100)
        assert app.aim(); pump(1500)
        browser.follow_button.invoke(); pump(750)
        assert app.tracker.active and app.tracker.target_id == -28, app.tracker.status
        shared = json.loads(session.sync_state.read_text())
        assert shared['tracking']['target_id'] == -28 and shared['tracking']['kind'] == 'probe'
        browser.follow_button.invoke(); pump(300)
        assert not app.tracker.active
        before = app.controller.move.call_count
        app._select_probe(-32); pump(100)
        assert 'below the horizon' in app.sky_status.get()
        assert str(app.aim_button.cget('state')) == 'disabled' and not app.aim()
        browser.follow_button.invoke(); pump(500)
        assert app.tracker.active and app.tracker.phase == 'waiting'
        assert app.controller.move.call_count == before
        app.star_browser.latitude.set('52.52'); pump(150)
        assert not app.tracker.active and not browser.positions
        assert not app.aim() and app.controller.move.call_count == before
        assert len(app.satellite_browser.catalog.satellites) == 0, 'No probe IDs enter the SGP4 catalog'
        print('PASS: six spacecraft, real JPL tables, row/map picking, near/far range and light time, Voyager/JUICE Aim/Follow, labels, themes, limits, location changes and aircraft hook.')


if __name__ == '__main__':
    main()
