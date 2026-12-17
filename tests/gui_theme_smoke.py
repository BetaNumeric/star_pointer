"""Optional real-Tk layout/theme check: python tests/gui_theme_smoke.py.

Desktop required. Uses simulated servos and temporary preferences; no network
request, hardware port access, or changes to saved user settings.
"""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from tkinter import ttk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import load_dark_mode
from ui_fixture import demo_app
from ui_theme import DARK, LIGHT


def main():
    with demo_app(pump_ms=300) as session:
        root, app, pump = session.root, session.app, session.pump
        preferences = session.preferences

        pump(500)
        plot = app.sky_plot
        assert app.dark_mode.get()
        assert not plot.options.winfo_ismapped()
        assert plot.legend.winfo_ismapped()
        assert not app.mount_preview.winfo_ismapped()
        app.mount_preview_toggle.invoke();pump()
        assert plot.canvas.winfo_width() > 650 and plot.canvas.winfo_height() > 300
        assert plot.winfo_rooty()+plot.winfo_height() <= app.stop_button.winfo_rooty()
        assert app.mount_preview.winfo_rooty()+app.mount_preview.winfo_height() <= app.stop_button.winfo_rooty()
        app.star_browser.live.set(False)
        app.star_browser.time_text.set('2026-11-08 22:00:00')
        app._select_star(91262)
        plot.zoom(2, 250, 180)
        plot.star_labels_button.invoke()
        app.controller.move = Mock(wraps=app.controller.move)

        def snapshot():
            return (plot._zoom, plot._offset, plot.selected_star, plot.show_stars.get(),
                    plot.show_star_labels.get(), app._target_mode, app._target_angles())

        expected = snapshot()
        for dark, palette in ((False, LIGHT), (True, DARK), (False, LIGHT), (True, DARK)):
            app.theme_button.invoke()
            pump(100)
            assert app.dark_mode.get() == dark
            assert plot.canvas.cget('bg') == palette['plot_bg']
            assert plot.legend.cget('bg') == palette['surface']
            symbols = plot.legend.find_withtag('legend-target')
            assert plot.legend.itemcget(symbols[0], 'outline') == palette['target']
            assert app.mount_preview.canvas.cget('bg') == palette['plot_bg']
            assert app.activity.cget('bg') == palette['field']
            assert str(app.center_menu.cget('bg')) == palette['field']
            assert app.sidebar_canvas.cget('bg') == palette['bg']
            style = ttk.Style(root)
            assert style.lookup('Treeview', 'background') == palette['field']
            assert style.lookup('Accent.TButton', 'foreground') == palette['accent_text']
            popdown = root.tk.call('ttk::combobox::PopdownWindow', str(app.port_box))
            assert root.tk.call(str(popdown)+'.f.l', 'cget', '-background') == palette['field']
            assert snapshot() == expected
            assert load_dark_mode(preferences) == dark

        root.geometry('960x650');pump()
        small_radius = plot._geometry[2]
        assert plot.all_paths_button.winfo_rootx()+plot.all_paths_button.winfo_width() <= plot.winfo_rootx()+plot.winfo_width()
        app.controller.disconnect('Test diagnostic: '+('long status message ' * 14))
        app._render();pump()
        for button in (app.aim_button, app.center_button, app.enable_button, app.disable_button, app.stop_button):
            assert button.winfo_rootx()+button.winfo_width() <= root.winfo_rootx()+root.winfo_width()
            assert button.winfo_rooty()+button.winfo_height() <= root.winfo_rooty()+root.winfo_height()
        origin = (plot.winfo_rootx(), plot.winfo_rooty())
        app.object_notebook.select(3);pump()
        app.sidebar_canvas.yview_moveto(1);pump()
        assert (plot.winfo_rootx(), plot.winfo_rooty()) == origin
        # Expanding a distant section must not move/resize the main map.
        disclosure = next(widget for widget in app.activity.master.master.winfo_children()
                          if isinstance(widget, ttk.Button))
        disclosure.invoke();pump()
        root.focus_force()
        app._sidebar_key_interaction(SimpleNamespace(keysym='Tab'))
        app.activity.focus_set();pump()
        assert app.activity.winfo_rooty() >= app.sidebar_canvas.winfo_rooty()
        assert app.activity.winfo_rooty() < app.sidebar_canvas.winfo_rooty()+app.sidebar_canvas.winfo_height()
        root.geometry('1280x900')
        for _ in range(10):
            pump(100)
            if plot._geometry[2] > small_radius:
                break
        assert plot._geometry[2] > small_radius, (
            small_radius, plot._geometry, plot.canvas.winfo_width(), plot.canvas.winfo_height(),
            root.winfo_width(), root.winfo_height())
        app.controller.move.assert_not_called()
    print('PASS: large responsive map, fixed actions, scrolling/focus, dark/light persistence, themed widgets, unchanged targets/zoom and no movement.')


if __name__ == '__main__':
    main()
