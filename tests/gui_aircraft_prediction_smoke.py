"""Native aircraft context dots/vectors with mocked reports and demo servos only."""
from datetime import datetime, timedelta
import math
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aircraft import Aircraft, AircraftFeed
from astronomy import UTC
from ui_fixture import demo_app


def main():
    clock = [100.]
    feed = AircraftFeed(clock=lambda:clock[0])

    def download(lat, lon, radius):
        now = datetime.now(UTC)
        return (Aircraft('abcdef', 'VECTOR1', '', 'A320', lat+.06, lon+.06, 10, 'GNSS',
                         now-timedelta(seconds=1), 400, 45, 0),
                Aircraft('123abc', 'LOW', '', 'C172', lat+.8, lon, .05, 'GNSS',
                         now-timedelta(seconds=1), 230, 180, 2000)), now

    feed.download = Mock(side_effect=download)
    with demo_app(feed=feed, pump_ms=150) as session:
        root, app, pump = session.root, session.app, session.pump
        plot, browser = app.sky_plot, app.aircraft_browser
        pump(1600)
        app.controller.move = Mock(wraps=app.controller.move)
        assert plot.show_below_aircraft.get() and plot.show_aircraft_vectors.get()
        assert len(plot._aircraft_pixels) == 2
        assert len(plot._aircraft_vector_hits) == 2
        below = next(row for row in plot._aircraft_pixels if row[2].icao == '123abc')
        x, y, _, _, el, _ = below
        cx, cy, radius = plot._geometry
        assert el < 0 and abs(math.hypot(x-cx, y-cy) - (radius+10)) < .01
        dots = plot.canvas.find_withtag('aircraft-below')
        assert len(dots) == 1 and plot.canvas.type(dots[0]) == 'oval'
        assert plot.canvas.itemcget(dots[0], 'fill') == app.palette['aircraft_below']
        before = app._target_mode, app._target_angles()
        plot._pick(SimpleNamespace(x=x, y=y));pump()
        assert browser.selected == '123abc' and app.object_notebook.index('current') == 4
        assert (app._target_mode, app._target_angles()) == before
        assert str(app.aim_button.cget('state')) == 'disabled'
        assert '+60s' in [plot.canvas.itemcget(i, 'text') for i in plot.canvas.find_withtag('aircraft-vector')
                          if plot.canvas.type(i) == 'text']
        coords = next(coords for plane, coords, *_ in plot._aircraft_vector_hits if plane.icao == '123abc')
        assert math.hypot(coords[-2]-cx, coords[-1]-cy) < radius, 'The climbing estimate should enter the sky'
        plot._pick(SimpleNamespace(x=coords[-2], y=coords[-1]));pump()
        assert browser.selected == '123abc' and (app._target_mode, app._target_angles()) == before

        requests = feed.download.call_count
        root.focus_force();plot.vector_seconds_entry.focus_set();pump(50)
        plot.aircraft_vector_seconds.set('120')
        plot.vector_seconds_entry.event_generate('<Return>');pump()
        assert plot._aircraft_vector_horizon == 120
        plot.aircraft_vector_seconds.set('bad')
        plot.vector_seconds_entry.event_generate('<Return>');pump()
        assert plot.aircraft_vector_seconds.get() == '120'
        plot.aircraft_vectors_button.invoke();pump()
        assert not plot.canvas.find_withtag('aircraft-vector') and not plot._aircraft_vector_hits
        plot.aircraft_vectors_button.invoke();pump()
        assert len(plot._aircraft_vector_hits) == 2
        browser.below_button.invoke();pump()
        assert len(plot._aircraft_pixels) == 1 and len(plot._aircraft_vector_hits) == 1
        assert not plot.canvas.find_withtag('aircraft-below')
        browser.below_button.invoke();pump()
        assert len(plot._aircraft_pixels) == 2 and feed.download.call_count == requests
        below = next(row for row in plot._aircraft_pixels if row[2].icao == '123abc')
        plot.zoom(1.5, below[0], below[1]);pump()
        for plane, coords, *_ in plot._aircraft_vector_hits:
            marker = next(row for row in plot._aircraft_pixels if row[2].icao == plane.icao)
            assert math.hypot(coords[0]-marker[0], coords[1]-marker[1]) < .01
        plot.reset_zoom();pump()
        app.theme_button.invoke();pump()
        assert plot.canvas.itemcget(plot.canvas.find_withtag('aircraft-below')[0], 'fill') == app.palette['aircraft_below']
        root.geometry('960x650');pump()
        assert plot.canvas.winfo_height() >= 140
        app.star_browser.live.set(False);pump()
        assert not plot._aircraft_pixels and not plot.canvas.find_withtag('aircraft-vector')
        assert feed.download.call_count == requests
        app.controller.move.assert_not_called()
    print('PASS: below-horizon context dots, predictive arrows/time controls, horizon crossing, picking, toggles/themes and live-time clearing; no moves or extra requests.')


if __name__ == '__main__':
    main()
