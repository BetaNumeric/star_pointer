"""Centering requires explicit intent, live status and confirmed completion."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from centering import Centering
from controller import Controller, DEFAULT_SPEED
from simulator import SimulatedTransport


class CenteringTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.c = SimpleNamespace(transport=object(), ready=True, pending=None, clock=lambda:self.now,
            command_error_revision=0, command_error='', move=Mock(), stop=Mock(),
            state=SimpleNamespace(mode='HOLD', pan=45, tilt=-30, target_pan=45, target_tilt=-30))
        self.job = Centering(self.c)

    def test_does_not_enable_or_resume_an_unavailable_controller(self):
        for mode in ('OFF','PAUSED'):
            self.c.state.mode = mode
            with self.assertRaises(RuntimeError):self.job.start(60, True)
            self.assertFalse(self.job.active)
        self.c.move.assert_not_called()

    def test_pending_move_is_acknowledged_before_center_is_commanded(self):
        self.c.pending = ('MOVE', 0)
        self.job.start(60, True)
        self.assertFalse(self.job.tick())
        self.c.move.assert_not_called()
        self.c.pending = None
        self.assertFalse(self.job.tick())
        self.c.move.assert_called_once_with(0,0,60)
        # An ACK without its newer STATE must not close or cancel the job.
        self.assertFalse(self.job.tick())
        self.assertTrue(self.job.active)
        self.c.state.mode = 'MOVING'
        self.c.state.target_pan = self.c.state.target_tilt = 0
        self.assertFalse(self.job.tick())
        self.c.state.mode = 'HOLD'
        self.assertFalse(self.job.tick())
        self.c.state.pan = self.c.state.tilt = 0
        self.assertTrue(self.job.tick())
        self.assertFalse(self.job.active)
        self.assertTrue(self.job.close_after)
        self.c.move.assert_called_once()

    def test_stop_cancels_completion_and_clears_close_after(self):
        self.job.start(60, True);self.job.tick()
        self.job.cancel()
        self.c.state.pan = self.c.state.tilt = self.c.state.target_pan = self.c.state.target_tilt = 0
        self.assertFalse(self.job.tick())
        self.assertFalse(self.job.close_after)
        self.c.stop.assert_called_once()

    def test_pause_disconnect_and_rejection_leave_the_window_open(self):
        for failure in ('pause','disconnect','rejection'):
            with self.subTest(failure=failure):
                self.setUp();self.job.start(60, True);self.job.tick()
                if failure == 'pause':self.c.state.mode = 'PAUSED'
                elif failure == 'disconnect':self.c.ready = False
                else:self.c.command_error_revision += 1;self.c.command_error = 'LIMIT'
                self.assertFalse(self.job.tick())
                self.assertFalse(self.job.active or self.job.close_after)

    def test_timeout_stops_motion_instead_of_closing(self):
        self.job.start(60, True);self.job.tick()
        self.now = 10
        self.assertFalse(self.job.tick())
        self.assertFalse(self.job.close_after)
        self.c.stop.assert_called_once()

    def test_real_controller_and_demo_complete_center_before_close_is_allowed(self):
        now = [0.]
        c = Controller(clock=lambda:now[0])
        transport = SimulatedTransport(clock=lambda:now[0])
        c.connect(transport);c.tick();c.tick();c.arm(65,-30);c.tick()
        job = Centering(c);job.start(DEFAULT_SPEED, True)
        completed = False
        for _ in range(150):
            now[0] += .02;c.tick()
            if job.tick():completed = True;break
        self.assertTrue(completed and job.close_after)
        self.assertEqual((c.state.mode,c.state.pan,c.state.tilt), ('HOLD',0,0))
        self.assertFalse(transport.closed)
        c.disconnect()


if __name__ == '__main__':unittest.main()
