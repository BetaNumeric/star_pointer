"""Optional real-Tk map view check: python tests/gui_map_modes_smoke.py.

Uses a synthetic satellite, simulated servos and temporary settings. It never
opens a hardware port, downloads data or changes saved user preferences.
"""
from datetime import datetime, timedelta
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from ui_fixture import demo_app


def main():
    epoch = datetime.now(UTC)
    satellite = SimpleNamespace(norad=1001, name="Map view test", epoch=epoch)
    # Bound the background pass search while keeping the immediate target fixed.
    satellite.position = lambda lat, lon, moment: (90, 60 if moment < epoch+timedelta(minutes=2) else -5, 500)
    with demo_app(satellites={satellite.norad:satellite}, pump_ms=450) as session:
        root, app, pump = session.root, session.app, session.pump

        def footer_visible():
            button = app.stop_button
            assert button.winfo_ismapped()
            assert button.winfo_rootx() >= root.winfo_rootx()
            assert button.winfo_rootx()+button.winfo_width() <= root.winfo_rootx()+root.winfo_width()
            assert button.winfo_rooty()+button.winfo_height() <= root.winfo_rooty()+root.winfo_height()
            assert app.center_button.winfo_ismapped()

        def snapshot():
            return (plot._zoom, plot._offset, plot.selected_satellite,
                    plot.show_stars.get(), plot.show_star_labels.get(),
                    plot.show_satellite_labels.get(), app._target_mode, app._target_angles())

        pump(500)
        assert app.controller.ready and app.controller.state.mode == 'HOLD'
        app._select_satellite(satellite.norad)
        plot = app.sky_plot
        assert not plot.options.winfo_ismapped()
        assert plot.legend.winfo_ismapped()
        height = plot.canvas.winfo_height()
        plot.layers_toggle.invoke();pump()
        assert plot.options.winfo_ismapped() and plot.canvas.winfo_height() < height
        plot.layers_toggle.invoke();pump()
        assert not plot.options.winfo_ismapped()
        plot.legend_toggle.invoke();pump()
        assert not plot.legend.winfo_ismapped() and plot.canvas.winfo_height() > height
        plot.legend_toggle.invoke();pump()
        plot.zoom(1.7, 250, 180)
        plot.star_labels_button.invoke()
        expected = snapshot()
        normal_size = (plot.canvas.winfo_width(), plot.canvas.winfo_height())
        app.controller.move = Mock(wraps=app.controller.move)
        app.controller.stop = Mock(wraps=app.controller.stop)
        app.satellite_browser.follow_button.invoke();pump(250)
        assert app.tracker.active
        # Let acquisition finish before counting commands; switching to the
        # normal following beam mode sends one legitimate final MOVE.
        for _ in range(20):
            if app.tracker.phase == 'following' and not app.controller.pending:
                break
            pump(100)
        assert app.tracker.phase == 'following'
        moves = app.controller.move.call_count

        app.expand_map_button.invoke();pump()
        assert app._map_expanded and not app._fullscreen
        assert app.header.winfo_ismapped() and app.star_browser.winfo_ismapped()
        assert not app.sidebar_panel.winfo_ismapped()
        assert app.expand_map_button.cget('text') == '‹'
        assert plot.canvas.winfo_width() > normal_size[0]+200
        assert plot.canvas.winfo_height() >= normal_size[1]
        assert snapshot() == expected and app.tracker.active
        footer_visible()

        app.toggle_fullscreen();pump(300)
        assert app._fullscreen and app._map_expanded
        assert bool(root.attributes('-fullscreen'))
        assert not app.header.winfo_ismapped() and not app.star_browser.winfo_ismapped()
        footer_visible()
        app.toggle_fullscreen();pump(250)
        assert not app._fullscreen and app._map_expanded
        assert snapshot() == expected and app.tracker.active
        app.toggle_map_expanded();pump()
        assert not app._map_expanded and not app._fullscreen
        assert app.header.winfo_ismapped() and app.star_browser.winfo_ismapped()
        assert app.sidebar_panel.winfo_ismapped()
        assert app.expand_map_button.cget('text') == '›'
        assert abs(plot.canvas.winfo_width()-normal_size[0]) <= 2
        assert abs(plot.canvas.winfo_height()-normal_size[1]) <= 2

        # Native key bindings must preserve tracking and restore the prior view.
        root.focus_force();pump(50)
        root.event_generate('<F11>');pump(250)
        assert app._fullscreen and app._map_expanded
        root.event_generate('<F11>');pump(250)
        assert not app._fullscreen and not app._map_expanded
        root.event_generate('<F10>');pump()
        assert app._map_expanded and not app._fullscreen
        app.toggle_fullscreen();pump(250)
        root.event_generate('<F10>');pump(250)
        assert not app._fullscreen and not app._map_expanded
        assert snapshot() == expected and app.tracker.active
        assert app.controller.move.call_count == moves
        app.controller.stop.assert_not_called()

        plot.satellites_button.invoke();pump()
        assert not plot._satellite_pixels and not plot.canvas.find_withtag('satellite')
        assert not plot.canvas.find_withtag('satellite-path')
        assert app.tracker.active and snapshot() == expected
        assert app.controller.move.call_count == moves
        plot.satellites_button.invoke();pump()
        assert plot._satellite_pixels and app.tracker.active
        assert snapshot() == expected and app.controller.move.call_count == moves
        app.controller.stop.assert_not_called()

        app.toggle_map_expanded();pump()
        root.event_generate('<Escape>');pump(250)
        assert not app._fullscreen and not app._map_expanded
        assert not app.tracker.active and app.controller.state.mode == 'HOLD'
        assert app.controller.stop.call_count == 1
        held = (app.controller.state.pan, app.controller.state.tilt)
        pump(250)
        assert (app.controller.state.pan, app.controller.state.tilt) == held
        app.toggle_fullscreen();pump(250)
        root.event_generate('<Escape>');pump(250)
        assert not app._fullscreen and not app._map_expanded
        assert snapshot() == expected
        footer_visible()
        root.geometry('960x650');pump()
        plot.layers_toggle.invoke();pump()
        for widget in (app.expand_map_button, app.fullscreen_button,
                       plot.stars_button, plot.star_labels_button,
                       plot.satellite_labels_button, plot.all_paths_button, plot.aircraft_button,
                       plot.satellites_button, plot.aircraft_paths_button, plot.aircraft_labels_button,
                       plot.guides_button, plot.layers_toggle, plot.legend_toggle):
            assert widget.winfo_ismapped(), str(widget)
            assert widget.winfo_rootx() >= plot.winfo_rootx(), str(widget)
            assert widget.winfo_rootx()+widget.winfo_width() <= plot.winfo_rootx()+plot.winfo_width(), str(widget)
        for key, _, _ in plot.legend.entries:
            bounds = plot.legend.bbox('legend-' + key)
            assert bounds and 0 <= bounds[0] < bounds[2] <= plot.legend.winfo_width(), (key, bounds)
            assert 0 <= bounds[1] < bounds[3] <= plot.legend.winfo_height(), (key, bounds)
        assert plot.canvas.winfo_height() >= 140
        footer_visible()
    print('PASS: expanded/full-screen map, F10/F11/Escape, layout restoration, preserved map state and tracking, persistent STOP and immediate hold.')


if __name__ == '__main__':
    main()
