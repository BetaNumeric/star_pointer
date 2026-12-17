"""Real-Tk aircraft layer test with synthetic feed, demo servos and temp settings."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tkinter as tk
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aircraft import Aircraft, AircraftFeed
from astronomy import UTC
from ui_fixture import demo_app


def main():
    clock = [100.]
    feed = AircraftFeed(clock=lambda:clock[0])
    def download(lat,lon,radius):
        now = datetime.now(UTC)
        drift = .02*feed.download.call_count
        return (Aircraft('abcdef','TEST123','D-TEST','A320',lat+.06+drift,lon+.06,
                         10,'GNSS',now-timedelta(seconds=1)),
                Aircraft('123abc','SECOND','D-TEST2','B738',lat-.1,lon-.1,
                         5,'barometric (approx.)',now-timedelta(seconds=2))),now
    feed.download = Mock(side_effect=download)
    with demo_app(feed=feed) as session:
        root, app, pump = session.root, session.app, session.pump

        pump(500)
        app.controller.move = Mock(wraps=app.controller.move)
        plot,browser = app.sky_plot,app.aircraft_browser
        assert plot.show_aircraft.get() and not plot.show_aircraft_labels.get()
        assert plot.show_tracked_distance.get() and plot.show_tracked_label_only.get()
        assert plot.show_satellites.get() and not plot.show_aircraft_paths.get()
        feed.download.assert_not_called()
        target = (app._target_mode,app._target_angles())
        pump(1500)
        assert len(plot._aircraft_pixels) == 2, browser.status.get()
        assert len(browser.tree.get_children()) == 2
        assert feed.download.call_count == 1
        assert app.object_notebook.index('current') == 0
        texts = [plot.canvas.itemcget(i,'text') for i in plot.canvas.find_withtag('aircraft-label')]
        assert len(texts) == 2 and all(text.endswith(' km') and 'TEST' not in text for text in texts)
        plot.tracked_distance_button.invoke();pump()
        assert not plot.canvas.find_withtag('aircraft-label')
        plot.tracked_distance_button.invoke();pump()
        x,y,*_ = plot._aircraft_pixels[0]
        plot.canvas.event_generate('<ButtonPress-1>',x=round(x),y=round(y))
        plot.canvas.event_generate('<ButtonRelease-1>',x=round(x),y=round(y));pump()
        assert browser.selected == 'abcdef'
        assert app.object_notebook.index('current') == 4
        assert str(app.aim_button.cget('state')) == 'disabled'
        assert (app._target_mode,app._target_angles()) == target
        assert not app.aim()
        app.controller.move.assert_not_called()
        assert 'straight-line range' in browser.details.get()
        assert 'GNSS' in browser.details.get()
        assert browser.tree.selection() == ('abcdef',)

        plot.show_aircraft_labels.set(True);browser._redraw();pump()
        labels = [i for i in plot.canvas.find_withtag('aircraft') if plot.canvas.type(i)=='text']
        assert len(labels) == 2
        for left,top,right,bottom in [plot.canvas.bbox(item) for item in labels]:
            plot._pick(type('Event',(),dict(x=right-1,y=(top+bottom)/2))())
        app.controller.move.assert_not_called()
        assert all(' km' in plot.canvas.itemcget(item,'text') for item in plot.canvas.find_withtag('aircraft-label'))
        plot.aircraft_paths_button.invoke();pump()
        assert not plot.canvas.find_withtag('aircraft-path')  # One report per contact so far.
        clock[0] += 11;pump(1500)
        assert len(plot.canvas.find_withtag('aircraft-path')) == 2
        plot.aircraft_paths_button.invoke();pump()
        assert not plot.canvas.find_withtag('aircraft-path') and len(plot._aircraft_pixels) == 2
        plot.aircraft_paths_button.invoke();pump()
        assert len(plot.canvas.find_withtag('aircraft-path')) == 2
        before = plot._aircraft_pixels[0][:2]
        plot.zoom(1.5,250,200);pump()
        assert before != plot._aircraft_pixels[0][:2]
        plot.reset_zoom();pump()
        app.dark_mode.set(False);pump()
        assert plot.canvas.itemcget(plot.canvas.find_withtag('aircraft')[0],'fill') == app.palette['aircraft']
        app.dark_mode.set(True);pump()

        app.toggle_fullscreen();pump()
        assert len(plot._aircraft_pixels) == 2
        assert app.stop_button.winfo_ismapped() and app.center_button.winfo_ismapped()
        app.toggle_fullscreen();pump()
        root.geometry('960x650');pump()
        app.object_notebook.select(4);pump()
        assert browser.tree.winfo_ismapped()
        assert app.object_notebook.index('current') == 4
        visible_tabs = set()
        for x in range(app.object_notebook.winfo_width()):
            try:visible_tabs.add(app.object_notebook.index(f'@{x},10'))
            except tk.TclError:pass
        assert visible_tabs == set(range(5)),visible_tabs
        assert plot.aircraft_button.winfo_rootx()+plot.aircraft_button.winfo_width() <= plot.winfo_rootx()+plot.winfo_width()

        app.star_browser.live.set(False);pump()
        assert not plot._aircraft_pixels and not browser.tree.get_children()
        assert not plot.canvas.find_withtag('aircraft-path') and not browser._history.tracks
        assert 'live time' in browser.status.get()
        assert feed.download.call_count == 2
        app.star_browser.live.set(True)
        clock[0] += 11
        pump(1500)
        assert len(plot._aircraft_pixels) == 2
        assert feed.download.call_count == 3
        app.star_browser.latitude.set('');pump()
        assert not plot._aircraft_pixels
        assert 'valid observer' in browser.status.get()
        app.star_browser.latitude.set('53.073635');pump()
        plot.aircraft_button.invoke();pump()
        assert not plot._aircraft_pixels and not browser.tree.get_children()
        app.object_notebook.select(2);pump()
        assert str(app.aim_button.cget('state')) == 'normal'
        app.controller.move.assert_not_called()
    print('PASS: new defaults, aircraft trails and range labels, read-only clicks and Aim guard, zoom/theme/fullscreen, invalid location/manual time clearing and request pacing.')


if __name__ == '__main__':
    main()
