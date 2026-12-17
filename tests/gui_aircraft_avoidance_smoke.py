"""Aircraft laser-inhibit integration: temporary preferences, demo servos and mocked feed."""
from datetime import datetime, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aircraft import Aircraft, AircraftFeed
from astronomy import UTC
from ui_fixture import demo_app
from viewer_sync import SyncReader


def main():
    clock = [100.]

    def download(lat, lon, radius):
        now = datetime.now(UTC)
        return (Aircraft('abcdef', 'ZONE', '', 'A320', lat, lon, 10, 'GNSS', now),), now

    feed = AircraftFeed(clock=lambda:clock[0], download=download)
    with demo_app(feed=feed, pump_ms=80) as session:
        root, app, pump = session.root, session.app, session.pump
        c, plot = app.controller, app.sky_plot

        def wait_for(predicate, timeout=4000):
            for _ in range(timeout//40):
                pump(40)
                if predicate(): return
            raise AssertionError((app.aircraft_guard_status.get(), c.state, c.pending))

        wait_for(lambda:c.ready and c.state.mode == 'HOLD')
        assert not plot.avoid_aircraft.get() and not c.state.laser_inhibited
        assert not plot.canvas.find_withtag('aircraft-exclusion')
        app.laser_button.invoke();wait_for(lambda:c.state.laser_on)
        wait_for(lambda:app.aircraft_browser._observation_time is not None)
        assert c.state.laser_on, 'The disabled feature must not blank an overhead aircraft'
        app.aircraft_guard_check.invoke()
        wait_for(lambda:c.state.laser_inhibited and not c.state.laser_on)
        assert c.state.laser_requested and c.state.mode == 'HOLD'
        assert plot.canvas.find_withtag('aircraft-exclusion')
        assert app.laser_label.get() == 'Laser: blocked'
        assert 'ZONE' in app.aircraft_guard_status.get()
        c.laser_inhibit(False)  # Model a release already in flight when a fresh collision is detected.
        app._poll_aircraft_guard()
        assert c.laser_inhibit_target is True
        wait_for(lambda:c.state.laser_inhibited and not c.state.laser_on)
        pump(260)
        shared = SyncReader(session.sync_state, session.sync_catalog).read()
        assert shared['device']['laser']['laser_inhibited'] and not shared['device']['laser']['laser_on']

        # Leaving the 5-degree zone re-enables only the requested laser.
        c.move(0, 6, 60, beam_mode=1)
        wait_for(lambda:c.state.mode == 'HOLD' and c.state.laser_on)
        plot.aircraft_exclusion_radius.set('8');app._aircraft_guard_radius_changed()
        wait_for(lambda:c.state.laser_inhibited and not c.state.laser_on)
        assert c.state.laser_requested and c.state.mode == 'HOLD'
        plot.aircraft_exclusion_radius.set('2');app._aircraft_guard_radius_changed()
        wait_for(lambda:not c.state.laser_inhibited and c.state.laser_on)
        plot.aircraft_exclusion_radius.set('bad');app._aircraft_guard_radius_changed()
        assert plot.aircraft_exclusion_radius.get() == '2'

        # A new trajectory is blanked before it can enter the overhead zone.
        c.move(0, 0, 60, beam_mode=1)
        wait_for(lambda:c.state.laser_inhibited and not c.state.laser_on)
        wait_for(lambda:c.state.mode == 'HOLD')
        app.laser_button.invoke();wait_for(lambda:not c.state.laser_requested)
        c.move(0, 45, 60, beam_mode=1)
        wait_for(lambda:c.state.mode == 'HOLD' and not c.state.laser_inhibited)
        assert not c.state.laser_on

        # Hiding markers neither stops the guard's feed nor removes its zones.
        plot.aircraft_button.invoke();pump(160)
        assert not plot._aircraft_pixels and app.aircraft_browser.positions
        assert plot.canvas.find_withtag('aircraft-exclusion')
        app.laser_button.invoke();wait_for(lambda:c.state.laser_on)
        app.aircraft_browser._observation_time = datetime.now(UTC)-timedelta(seconds=20)
        wait_for(lambda:c.state.laser_inhibited and not c.state.laser_on)
        assert c.state.laser_requested and 'data' in app.aircraft_guard_status.get()
        app.aircraft_browser._observation_time = datetime.now(UTC)
        wait_for(lambda:c.state.laser_on and not c.state.laser_inhibited)
        app.star_browser.live.set(False)
        wait_for(lambda:c.state.laser_inhibited and not c.state.laser_on)
        assert c.state.mode == 'HOLD' and c.state.laser_requested
        app.stop();wait_for(lambda:not c.state.laser_requested)
        app.aircraft_guard_check.invoke()
        wait_for(lambda:not c.state.laser_inhibited)
        assert not c.state.laser_on and not plot.canvas.find_withtag('aircraft-exclusion')
        app.aircraft_guard_check.invoke();pump(100)  # Closing with the option enabled must clean up callbacks too.
    print('PASS: disabled default, angular zones/radius, entry/exit blanking, unchanged movement/request, hidden markers, stale/manual-time blocking, STOP and viewer output.')


if __name__ == '__main__':
    main()
