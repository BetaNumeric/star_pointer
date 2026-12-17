"""Commanded acceleration, braking and hard-stop behavior in the demo."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controller import ACCELERATION, LIMITS
from simulator import SimulatedTransport


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t


class MotionProfileTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.transport = SimulatedTransport(self.clock)
        self.transport.write(b'HELLO\nARM 0 0\n')

    def step(self, count=1):
        for _ in range(count):
            self.clock.t += .02
            self.transport.in_waiting
            self.transport.write(b'PING\n')

    def test_high_speed_ramps_then_brakes_without_overshooting(self):
        t = self.transport
        t.write(b'MOVE 80 -80 120\n')
        self.step()
        self.assertAlmostEqual(t.position[0], .24)
        self.assertEqual(t.velocity, [12., -12.])
        self.step(9)
        self.assertEqual(t.velocity, [120., -120.])
        self.assertAlmostEqual(t.position[0], 13.2)
        braked = False
        for _ in range(100):
            before = t.velocity[:]
            self.step()
            for axis in (0, 1):
                self.assertLessEqual(abs(t.velocity[axis]-before[axis]), ACCELERATION*.02+1e-8)
            self.assertTrue(0 <= t.position[0] <= 80)
            self.assertTrue(-80 <= t.position[1] <= 0)
            braked |= 0 <= t.velocity[0] < before[0]
            if t.mode == 'HOLD': break
        self.assertTrue(braked)
        self.assertEqual(t.position, [80., -80.])
        self.assertEqual(t.velocity, [0., 0.])

    def test_retarget_preserves_velocity_and_reversal_brakes_first(self):
        t = self.transport
        t.write(b'MOVE 80 0 120\n');self.step(10)
        t.write(b'MOVE 75 0 120\n');self.step()
        self.assertEqual(t.velocity[0], 120)
        before = t.position[0]
        t.write(b'MOVE -80 0 120\n');self.step()
        self.assertEqual(t.velocity[0], 108)
        self.assertGreater(t.position[0], before)
        for _ in range(120):
            self.step()
            self.assertTrue(LIMITS[0][0] <= t.position[0] <= LIMITS[0][1])
        self.assertEqual((t.position[0], t.velocity[0]), (-80., 0.))

    def test_stop_and_watchdog_zero_velocity_immediately(self):
        t = self.transport
        t.write(b'MOVE 80 -80 120\n');self.step(8)
        self.assertNotEqual(t.velocity, [0., 0.])
        t.write(b'STOP\n')
        frozen = t.position[:]
        self.assertEqual(t.velocity, [0., 0.])
        self.step(5)
        self.assertEqual(t.position, frozen)
        t.write(b'MOVE 80 -80 120\n');self.step(3)
        self.clock.t += 1.4;t.in_waiting
        self.assertEqual((t.mode, t.reason), ('PAUSED', 'TIMEOUT'))
        self.assertEqual(t.velocity, [0., 0.])
        paused = t.position[:]
        self.clock.t += 1;t.in_waiting
        self.assertEqual(t.position, paused)

    def test_exact_current_axis_target_never_drifts_while_other_axis_moves(self):
        t = self.transport
        t.write(b'MOVE 80 80 120\n');self.step(10)
        pan = t.position[0]
        t.write(f'MOVE {pan!r} 80 120\n'.encode('ascii'))
        self.assertEqual(t.velocity[0], 0.)
        for _ in range(40):
            self.step()
            self.assertEqual(t.position[0], pan)
        self.assertEqual(t.velocity[0], 0.)
        self.assertEqual(t.position[1], 80.)

    def test_commanded_endpoints_remain_bounded_and_settle(self):
        t = self.transport
        t.write(b'MOVE 87 -85 120\n')
        for _ in range(100):
            self.step()
            for axis in (0, 1):
                self.assertTrue(LIMITS[axis][0] <= t.position[axis] <= LIMITS[axis][1])
        self.assertEqual(t.position, [87., -85.])
        self.assertEqual(t.velocity, [0., 0.])


if __name__ == '__main__':
    unittest.main()
