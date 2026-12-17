"""Real-Tk laser controls with demo servos only; no hardware or saved preferences."""
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ui_fixture import demo_app
from viewer_sync import SyncReader


def main():
    with demo_app() as session:
        app, root, pump = session.app, session.root, session.pump
        root.withdraw()
        c = app.controller
        def wait_for(predicate, timeout=3000):
            for _ in range(timeout//40):
                pump(40)
                if predicate(): return
            raise AssertionError((app.laser_label.get(), c.state, c.pending))
        wait_for(lambda:c.ready and c.state.mode == 'HOLD')
        assert app.laser_blank_slew.get() and not c.state.laser_requested
        assert app.laser_label.get() == 'Laser: OFF'
        assert c.state.laser_duty == 20 and c.laser_pin == 3
        app.laser_duty_scale.set(30)
        assert app._laser_duty_change is not None
        app.toggle_laser()  # Wait for the staged change before turning on.
        assert not c.pending and not c.state.laser_requested
        wait_for(lambda:c.state.laser_duty == 30)
        assert app.laser_duty_label.get() == '30%' and not c.state.laser_on
        app.laser_button.invoke(); wait_for(lambda:c.state.laser_on)
        assert app.laser_label.get() == 'Laser: ON'
        app.laser_duty_scale.set(45); wait_for(lambda:c.state.laser_duty == 45)
        assert c.state.laser_on
        app.sky_azimuth.set('120'); app.sky_elevation.set('45')
        assert app.aim()
        wait_for(lambda:c.state.mode == 'MOVING' and not c.state.laser_on)
        assert c.state.laser_requested and app.laser_label.get() == 'Laser: blanked'
        wait_for(lambda:c.state.mode == 'HOLD')
        assert c.state.laser_on

        app.laser_blank_check.invoke(); wait_for(lambda:not c.state.blank_on_slew)
        app.sky_azimuth.set('240'); assert app.aim()
        wait_for(lambda:c.state.mode == 'MOVING')
        assert c.state.laser_on
        app.laser_button.invoke(); wait_for(lambda:not c.state.laser_requested)
        assert not c.state.laser_on and c.state.mode == 'MOVING'
        app.stop(); wait_for(lambda:c.state.mode == 'HOLD')
        app.laser_blank_check.invoke(); wait_for(lambda:c.state.blank_on_slew)

        app.laser_button.invoke(); wait_for(lambda:c.state.laser_on)
        app.start_centering()
        wait_for(lambda:not c.state.laser_requested)
        assert not c.state.laser_on
        wait_for(lambda:not app.centering.active)
        assert (c.state.pan, c.state.tilt) == (0, 0)
        assert not c.state.laser_on

        app.laser_button.invoke(); wait_for(lambda:c.state.laser_on)
        old_transport = c.transport
        app.connect(); pump(100)
        assert old_transport.closed and not old_transport.laser_on
        assert app.laser_label.get() == 'Laser: —'
        app.connect(); wait_for(lambda:c.ready and c.state.mode == 'HOLD')
        assert not c.state.laser_requested and not c.state.laser_on
        app.laser_button.invoke(); wait_for(lambda:c.state.laser_on)
        time.sleep(1.25)  # Simulate a frozen host: firmware/demo timeout must clear the request.
        pump(100)
        assert c.state.mode == 'PAUSED' and not c.state.laser_requested and not c.state.laser_on
        app.enable(); wait_for(lambda:c.state.mode == 'HOLD')
        assert not c.state.laser_on
        pump(250)
        shared = SyncReader(session.sync_state, session.sync_catalog).read()
        assert shared['online'] and not shared['device']['laser']['laser_on']
        assert not shared['device']['laser']['laser_requested']
        assert shared['device']['laser']['laser_duty'] == 20 and shared['settings']['laser_pin'] == 3
    print('PASS: PWM slider and laser button, slew blanking, centering, disconnect/reconnect, timeout/resume and viewer state.')


if __name__ == '__main__': main()
