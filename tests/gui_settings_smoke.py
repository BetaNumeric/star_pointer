"""Real-Tk regression check for stable settings, scrolling and live updates.

Uses demo servos, synthetic satellites and temporary preferences only.
Run: python tests/gui_settings_smoke.py (desktop required).
"""
from datetime import datetime, timedelta
from pathlib import Path
import sys
from tkinter import ttk
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from ui_fixture import demo_app


class TestSatellite:
    def __init__(self, norad, epoch, switched):
        self.norad, self.epoch, self.switched = norad, epoch, switched
        self.name = f"Settings test {norad}"

    def position(self, latitude, longitude, moment):
        distance = (3000 if self.switched[0] else 1000) if self.norad == 1001 else 2000
        return (90 if self.norad == 1001 else 110,
                60 if moment < self.epoch+timedelta(minutes=2) else -5, distance)


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def main():
    switched, epoch = [False], datetime.now(UTC)
    satellites = {i:TestSatellite(i, epoch, switched) for i in (1001, 1002)}
    with demo_app(satellites=satellites, pump_ms=250) as session:
        root, app, pump = session.root, session.app, session.pump

        def field(variable):
            return next(widget for widget in descendants(app.sidebar_panel)
                        if isinstance(widget, ttk.Spinbox) and str(widget.cget('textvariable')) == str(variable))

        pump(500);root.geometry('960x650');pump()
        assert [app.object_notebook.tab(tab, 'text') for tab in app.object_notebook.tabs()] == ['Stars', 'Satellites', 'Direction', 'Setup', 'Aircraft']
        assert not app.mount_preview.winfo_ismapped()
        app.controller.move = Mock(wraps=app.controller.move)
        app.object_notebook.select(3);pump()
        canvas = app.sidebar_canvas
        disclosure = next(widget for widget in app.activity.master.master.winfo_children() if isinstance(widget, ttk.Button))
        disclosure.invoke();pump()
        canvas.yview_moveto(0);pump()
        entry = field(app.start_position[1])
        value, top = app.start_position[1].get(), canvas.canvasy(0)
        entry.event_generate('<MouseWheel>', delta=-120);pump()
        assert app.start_position[1].get() == value
        assert 0 < canvas.canvasy(0)-top <= 20, (top, canvas.canvasy(0))
        before = canvas.canvasy(0)
        entry.event_generate('<ButtonPress-1>', x=5, y=5)
        entry.event_generate('<ButtonRelease-1>', x=5, y=5);pump()
        assert canvas.canvasy(0) == before, 'Mouse focus moved the settings.'

        heading = field(app.reference_azimuth)
        canvas.yview_moveto(0);pump()
        origin = heading.winfo_rooty()
        for text in ('', '1', '18', '180', '90'):
            app.reference_azimuth.set(text);pump(80)
            assert heading.winfo_rooty() == origin, 'Editing changed the settings position.'
        speed = app.speed.get()
        app.speed_entry.event_generate('<MouseWheel>', delta=120);pump()
        assert app.speed.get() == speed

        # Tab navigation still reveals controls below the viewport.
        app.mount_preview_toggle.invoke();pump()
        root.focus_force();entry.focus_set();pump(50)
        for _ in range(8):
            root.focus_get().event_generate('<Tab>');pump(80)
            if root.focus_get() is disclosure:
                break
        assert root.focus_get() is disclosure
        assert disclosure.winfo_rooty() >= canvas.winfo_rooty()
        assert disclosure.winfo_rooty()+disclosure.winfo_height() <= canvas.winfo_rooty()+canvas.winfo_height()
        app.mount_preview_toggle.invoke();pump()
        for i in range(20):app.log(f'Test log line {i}')
        pump()
        top = canvas.canvasy(0)
        app.activity.event_generate('<MouseWheel>', delta=120);pump()
        assert canvas.canvasy(0) == top, 'Log scrolling also scrolled settings.'
        saved = canvas.canvasy(0)
        app.object_notebook.select(1);pump()
        box = app.satellite_browser.catalog_box
        selected = app.satellite_browser.catalog_choice.get()
        box.event_generate('<MouseWheel>', delta=-120);pump()
        assert app.satellite_browser.catalog_choice.get() == selected
        app.object_notebook.select(3);pump()
        assert app.sidebar_canvas is canvas and canvas.canvasy(0) == saved
        app.mount_preview_toggle.invoke();pump()
        assert app.mount_preview.winfo_ismapped()
        app.mount_preview_toggle.invoke();pump()
        assert not app.mount_preview.winfo_ismapped()
        app.controller.move.assert_not_called()

        # Background nearest-target switches must not steal the Setup tab.
        app.satellite_browser.follow_mode.set('Nearest distance')
        app.toggle_tracking();pump(400)
        assert app.tracker.active and app.tracker.target_id == 1001
        assert app.object_notebook.index('current') == 3
        switched[0] = True;pump(1300)
        assert app.tracker.active and app.tracker.target_id == 1002
        assert app.object_notebook.index('current') == 3
        app.stop();pump()
        assert app.controller.state.mode == 'HOLD'
    print('PASS: stable mouse edits, wheel isolation, keyboard reveal, independent tab scrolling, collapsed preview and background tracking without tab changes.')


if __name__ == '__main__':
    main()
