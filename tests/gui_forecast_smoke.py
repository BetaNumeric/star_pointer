"""Real-Tk next-target/label check, with synthetic orbits and demo servos."""
from datetime import datetime
from pathlib import Path
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import UTC
from ui_fixture import demo_app


class ForecastSatellite:
    def __init__(self, norad, epoch, switched):
        self.norad, self.epoch, self.switched = norad, epoch, switched
        self.name = 'Current test' if norad == 1001 else 'Next test'

    def position(self, latitude, longitude, moment):
        t = (moment-self.epoch).total_seconds()
        if self.switched[0]:
            distance = 3000 if self.norad == 1001 else 1000
        else:
            distance = 500+10*t if self.norad == 1001 else 740-10*t
        return 90 if self.norad == 1001 else 110, 60 if t < 120 else -5, distance


def main():
    epoch, switched = datetime.now(UTC), [False]
    satellites = {i:ForecastSatellite(i, epoch, switched) for i in (1001, 1002)}
    with demo_app(satellites=satellites, pump_ms=150) as session:
        root, app, pump = session.root, session.app, session.pump

        def names():
            return [plot.canvas.itemcget(item, 'text') for item in plot.canvas.find_withtag('satellite-label')]

        pump(500)
        browser, plot = app.satellite_browser, app.sky_plot
        app.object_notebook.select(3)
        browser.follow_mode.set('Nearest distance')
        app.toggle_tracking()
        for _ in range(30):
            pump(100)
            if app._forecast_next is not None:break
        assert app.tracker.active and app.tracker.target_id == 1001
        assert app.object_notebook.index('current') == 3
        assert app._forecast_next is not None and app._forecast_next.norad == 1002
        assert abs((app._forecast_next.at-epoch).total_seconds()-12) < 1
        assert 'Next test' in browser.forecast_summary.get()
        assert plot.canvas.find_withtag('next-satellite')
        x, y = plot._next_satellite_pixel[:2]
        plot._hover(SimpleNamespace(x=x, y=y))
        assert 'Predicted next: Next test' in plot.readout.cget('text')

        assert plot.show_tracked_distance.get()
        plot.tracked_distance_button.invoke();pump()
        assert plot.show_tracked_label_only.get() and not plot.show_satellite_labels.get()
        assert names() == ['Current test']
        assert not plot.show_star_labels.get()
        plot.tracked_distance_button.invoke();pump()
        distance = next(row[3] for row in plot.satellites if row[0].norad == 1001)
        assert names() == [f'Current test · {distance:,.0f} km']
        plot.tracked_distance_button.invoke();pump()
        plot.tracked_label_button.invoke();pump()
        assert names() == []
        plot.tracked_distance_button.invoke();pump()
        distance = next(row[3] for row in plot.satellites if row[0].norad == 1001)
        assert names() == [f'{distance:,.0f} km']
        plot.tracked_distance_button.invoke();pump()
        plot.satellite_labels_button.invoke();pump()
        assert set(names()) == {'Current test', 'Next test'}
        plot.tracked_label_button.invoke();pump()
        app.theme_button.invoke();pump()
        marker = plot.canvas.find_withtag('next-satellite')
        assert marker and plot.canvas.itemcget(marker[0], 'outline') == app.palette['forecast']
        assert names() == ['Current test']
        app.theme_button.invoke();pump()
        app.toggle_map_expanded();pump()
        assert plot.canvas.find_withtag('next-satellite') and names() == ['Current test']
        app.toggle_map_expanded();pump()

        plot.tracked_distance_button.invoke();pump()
        switched[0] = True
        for _ in range(20):
            pump(100)
            if app.tracker.target_id == 1002:break
        assert app.tracker.active and app.tracker.target_id == 1002
        assert names() == ['Next test · 1,000 km']
        assert app.object_notebook.index('current') == 3
        app.stop();pump()
        assert not app.tracker.active and plot.tracked_satellite is None
        assert not plot.canvas.find_withtag('next-satellite') and names() == []
        assert not browser.forecast_summary.get()
        root.geometry('960x650');pump(350)
        plot.layers_toggle.invoke();pump()
        for widget in (plot.tracked_label_button, plot.tracked_distance_button):
            assert widget.winfo_rootx()+widget.winfo_width() <= plot.winfo_rootx()+plot.winfo_width()
    print('PASS: next-target forecast, tracked labels/distance, live handoff, theme/expanded view, STOP clearing and compact layout.')


if __name__ == '__main__':
    main()
