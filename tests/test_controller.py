import math
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controller import ACCELERATION, CALIBRATION, CAL_ID, DEFAULT_LASER_DUTY, PROTOCOL, SPEED_LIMITS, Controller, parse_state, pulse_for, validate_target
from simulator import SimulatedTransport


class Clock:
    def __init__(self): self.t = 0.0
    def __call__(self): return self.t
    def advance(self, amount): self.t += amount


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.log = []
        self.c = Controller(self.log.append, self.clock)
        self.transport = SimulatedTransport(self.clock)
        self.c.connect(self.transport)
        self.c.tick(); self.c.tick()

    def tick(self, amount=0.02):
        self.clock.advance(amount); self.c.tick(); self.c.tick()

    def test_calibration(self):
        for axis, points in enumerate(CALIBRATION):
            for angle, pulse in points:
                self.assertEqual(pulse_for(axis, angle), pulse)
        self.assertEqual(pulse_for(0, -30), 1278)
        self.assertEqual(pulse_for(1, -45), 990)
        self.assertEqual(pulse_for(1, 45), 1980)
        with self.assertRaises(ValueError): pulse_for(0, float('nan'))

    def test_invalid_targets(self):
        for args in [(-135, 0, 8), (135, 0, 8), (0, 83, 8), (0, 0, 121), (0, 0, 0), (math.inf, 0, 8), ('nan', 0, 8)]:
            with self.assertRaises(ValueError): validate_target(*args)
        validate_target(-134, 82, 0.5)
        self.assertEqual(validate_target(0, 0, 120)[2], SPEED_LIMITS[1])

    def test_handshake_and_disabled_start(self):
        self.assertTrue(self.c.ready)
        self.assertEqual(self.c.state.mode, 'OFF')
        with self.assertRaises(RuntimeError): self.c.move(10, 20, 8)

    def test_move_and_stop(self):
        self.c.arm(0, 0); self.tick()
        self.c.move(10, -10, 8)
        for _ in range(20): self.tick()
        self.assertEqual(self.c.state.mode, 'MOVING')
        self.c.stop(); self.tick()
        self.assertEqual(self.c.state.mode, 'HOLD')
        position = self.c.state.pan
        for _ in range(20): self.tick()
        self.assertEqual(self.c.state.pan, position)

    def test_repeated_tracking_moves_keep_motion_and_stop_overrides_pending_move(self):
        self.c.arm(0, 0); self.tick()
        for index in range(100):
            if index % 10 == 0:
                self.c.move(20+index*.05, 0, 8)
            self.tick()
        self.transport.write(b'STATUS\n')
        self.c.tick()
        self.assertEqual(self.c.state.mode, 'MOVING')
        self.assertAlmostEqual(self.c.state.pan, 16, places=2)
        self.c.move(-20, 10, 8)
        self.c.stop()  # A STOP must not wait for the last tracking MOVE ACK.
        self.assertEqual(self.c.pending[0], 'STOP')
        self.tick()
        self.assertIsNone(self.c.pending)
        self.assertEqual(self.c.state.mode, 'HOLD')
        position = (self.c.state.pan, self.c.state.tilt)
        for _ in range(20): self.tick()
        self.assertEqual((self.c.state.pan, self.c.state.tilt), position)

    def test_command_rejection_revision_survives_reconnect(self):
        self.c.arm(0, 0)
        self.c._receive('ERR LIMIT')
        self.assertIsNone(self.c.pending)
        self.assertEqual(self.c.command_error_revision, 1)
        self.assertEqual(self.c.command_error, 'LIMIT')
        self.c._receive('ERR ENABLE_REQUIRED')
        self.assertEqual(self.c.command_error_revision, 2)
        self.assertEqual(self.c.command_error, 'ENABLE_REQUIRED')
        self.c.connect(SimulatedTransport(self.clock))
        self.assertEqual(self.c.command_error_revision, 2)
        self.assertEqual(self.c.command_error, 'ENABLE_REQUIRED')

    def test_gui_freeze_times_out_and_does_not_resume(self):
        self.c.arm(0, 0); self.tick()
        self.c.move(70, 70, 8); self.tick()
        self.tick(1.4)
        self.assertEqual(self.c.state.mode, 'PAUSED')
        with self.assertRaises(RuntimeError): self.c.move(0, 0, 8)
        self.tick()
        self.assertEqual(self.c.state.mode, 'PAUSED')
        self.c.resume(); self.tick()
        self.assertEqual(self.c.state.mode, 'HOLD')

    def test_wrong_firmware(self):
        self.transport.rx.extend(b'READY PANTILT/1 wrong -83 87 -85 82\n')
        self.tick()
        self.assertFalse(self.c.ready)
        self.assertIsNone(self.c.transport)

    def test_old_pan_calibration_is_rejected_even_with_matching_protocol(self):
        self.transport.rx.extend(b'READY PANTILT/4 P1P3-20261108-v1 -83 87 -85 82\n')
        self.tick()
        self.assertFalse(self.c.ready)
        self.assertIsNone(self.c.transport)

    def test_legacy_firmware_keeps_its_d8_on_off_controls(self):
        self.c._receive(f'READY PANTILT/4 {CAL_ID} -134 134 -85 82')
        self.c._receive('STATE HOLD 0 0 0 0 1500 1470 NONE 0 0 1 0 0')
        self.assertTrue(self.c.ready)
        self.assertEqual(self.c.laser_pin, 8)
        self.assertFalse(self.c.laser_pwm)
        self.assertIsNone(self.c.state.laser_duty)
        with self.assertRaises(RuntimeError):
            self.c.laser_duty(40)
        with patch.object(self.transport, 'write', side_effect=len) as write:
            self.c.laser(True)
        write.assert_called_once_with(b'LASER 1 1\n')

    def test_old_constant_speed_firmware_is_rejected(self):
        self.transport.rx.extend(f'READY PANTILT/1 {CAL_ID} -83 87 -85 82\n'.encode('ascii'))
        self.tick()
        self.assertFalse(self.c.ready)
        self.assertIsNone(self.c.transport)
        self.assertIn('firmware', self.c.message)

    def test_firmware_without_laser_protocol_is_rejected(self):
        self.transport.rx.extend(f'READY PANTILT/2 {CAL_ID} -83 87 -85 82\n'.encode('ascii'))
        self.tick()
        self.assertFalse(self.c.ready)
        self.assertIsNone(self.c.transport)

    def test_firmware_without_independent_inhibit_is_rejected(self):
        self.transport.rx.extend(f'READY PANTILT/3 {CAL_ID} -83 87 -85 82\n'.encode('ascii'))
        self.tick()
        self.assertFalse(self.c.ready)
        self.assertIsNone(self.c.transport)

    def test_inhibited_state_cannot_claim_the_laser_is_on(self):
        state = parse_state('STATE HOLD 0 0 0 0 1450 1470 NONE 1 0 0 1 1')
        self.assertTrue(state.laser_requested and state.laser_inhibited)
        self.assertFalse(state.laser_on)
        for flags in ('1 1 0 1 1', '1 0 0 1 3'):
            with self.assertRaises(ValueError):
                parse_state('STATE HOLD 0 0 0 0 1450 1470 NONE '+flags)

    def test_old_boot_protocol_invalidates_an_existing_connection(self):
        self.assertTrue(self.c.ready)
        self.transport.rx.extend(b'BOOT PANTILT/1\n')
        self.tick()
        self.assertFalse(self.c.ready)
        self.assertIsNone(self.c.transport)
        self.assertIn('Upload', self.c.message)

    def test_invalid_state(self):
        for line in ['STATE HOLD nan 0 0 0 1450 1470 NONE 0 0 1 0 0',
                     'STATE HOLD 0 0 0 0 9999 1470 NONE 0 0 1 0 0',
                     'STATE HOLD 0 0 0 0 1450 1470 NONE 0 0 1 0', 'STATE HOLD 0']:
            with self.assertRaises(ValueError): parse_state(line)

    def test_bad_status_stops_and_recovers_without_reopening_port(self):
        self.c.arm(0, 0)
        self.tick()
        self.c.laser(True)
        self.tick()
        self.c.move(30, 0, 10)
        self.tick()
        self.transport.rx.extend(b'STATE HOLD 0\n')
        self.c.tick()
        self.assertIsNone(self.c.state)
        self.assertFalse(self.transport.laser_requested)
        self.assertTrue(any('Invalid Uno status' in line for line in self.log))
        self.tick()
        self.assertIs(self.c.transport, self.transport)
        self.assertEqual(self.c.state.mode, 'PAUSED')
        self.assertFalse(self.c.state.laser_requested)

    def test_heartbeats_do_not_keep_an_old_status_alive(self):
        self.c.arm(0, 0)
        self.tick()
        original_read = self.transport.read

        def replies_without_state(count):
            return b''.join(line for line in original_read(count).splitlines(keepends=True)
                            if not line.startswith(b'STATE '))

        with patch.object(self.transport, 'read', side_effect=replies_without_state):
            for _ in range(20):
                self.tick(.05)
            self.assertIsNone(self.c.state)
            self.assertTrue(any('status reports timed out' in line for line in self.log))
        self.tick(.8)
        self.assertEqual(self.c.state.mode, 'PAUSED')

    def test_laser_flags_are_validated_and_match_motion_and_blanking(self):
        prefix = 'STATE HOLD 0 0 0 0 1450 1470 NONE '
        for flags in ('2 0 1 0', '0 1 1 0', '1 0 1 1', '1 1 1 2', '1 1 1 3'):
            with self.subTest(flags=flags), self.assertRaises(ValueError): parse_state(prefix+flags+' 0')
        self.assertTrue(parse_state(prefix+'1 1 1 0 0').laser_on)
        self.assertFalse(parse_state(prefix+'1 0 1 2 0').laser_on)
        moving = prefix.replace('HOLD', 'MOVING')
        self.assertFalse(parse_state(moving+'1 0 1 0 0').laser_on)
        self.assertTrue(parse_state(moving+'1 1 1 1 0').laser_on)

    def test_reboot_does_not_auto_arm(self):
        self.c.arm(0, 0); self.tick()
        self.transport = SimulatedTransport(self.clock)
        self.c.transport = self.transport  # board reboot on same link
        self.tick()
        self.assertEqual(self.c.state.mode, 'OFF')

    def test_missing_ack_disconnects(self):
        self.c.arm(0, 0)
        self.transport.rx.clear()  # lose ACK, keep future STATE/PONG traffic
        for _ in range(60): self.tick()
        self.assertIsNone(self.c.transport)
        self.assertIn('acknowledgement', self.c.message)

    def test_serial_write_failure(self):
        self.transport.closed = True
        with self.assertRaises(RuntimeError): self.c.arm(0, 0)
        self.assertIsNone(self.c.transport)

    def test_read_failure(self):
        class Broken:
            @property
            def in_waiting(self): raise OSError('unplugged')
            def write(self, data): raise OSError('unplugged')
            def close(self): pass
        self.c.transport = Broken()
        self.tick()
        self.assertIsNone(self.c.transport)
        self.assertEqual(self.c.message, 'unplugged')


class NativeTransport:
    """Bridge the Python controller to compiled real .ino code, no Servo model duplication."""
    def __init__(self, executable, clock):
        self.clock, self.started = clock, clock()
        self.last_ms = 0
        self.rx = bytearray()
        self.proc = subprocess.Popen([str(executable)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    def exchange(self, line):
        self.proc.stdin.write(line+'\n'); self.proc.stdin.flush()
        while True:
            reply = self.proc.stdout.readline()
            if reply == '@END\n': break
            if not reply: raise OSError('native firmware exited')
            self.rx.extend(reply.encode())
    def _advance(self):
        now_ms = round((self.clock() - self.started) * 1000)
        self.exchange('@TICK '+str(now_ms - self.last_ms))
        self.last_ms = now_ms
    @property
    def in_waiting(self):
        self._advance()
        return len(self.rx)
    def read(self, count):
        result = bytes(self.rx[:count]); del self.rx[:count]; return result
    def write(self, data):
        self._advance()
        for line in data.decode().splitlines(): self.exchange(line)
        return len(data)
    def close(self):
        self.proc.stdin.close(); self.proc.wait(timeout=2); self.proc.stdout.close()


def firmware_runner():
    name = 'firmware_runner.exe' if sys.platform == 'win32' else 'firmware_runner'
    return Path(__file__).with_name(name)


class MotionTimingChecks:
    """Run the same host-stall scenarios against the demo and real .ino logic."""
    def setUp(self):
        self.clock = Clock()
        self.transport = self.make_transport()
        self.addCleanup(self.transport.close)
        self.transport.write(b'HELLO\nARM 0 0\nMOVE 60 -60 30\n')

    def status(self):
        self.transport.write(b'STATUS\n')
        lines = self.transport.read(self.transport.in_waiting).decode().splitlines()
        return parse_state([line for line in lines if line.startswith('STATE ')][-1])

    def test_short_host_stall_keeps_moving(self):
        self.clock.advance(0.6)
        state = self.status()
        self.assertEqual(state.mode, 'MOVING')
        # First three20ms velocities are12,24,30deg/s; then cruise at30.
        self.assertAlmostEqual(state.pan, 17.52, places=2)
        self.assertAlmostEqual(state.tilt, -17.52, places=2)

    def test_long_host_stall_moves_until_timeout_then_holds(self):
        self.clock.advance(1.4)
        state = self.status()
        self.assertEqual((state.mode, state.reason), ('PAUSED', 'TIMEOUT'))
        self.assertAlmostEqual(state.pan, 34.92, places=2)
        self.assertAlmostEqual(state.tilt, -34.92, places=2)
        self.assertEqual((state.target_pan, state.target_tilt), (state.pan, state.tilt))
        self.clock.advance(2)
        self.transport.write(b'PING\n')
        self.assertEqual(self.status(), state)
        self.transport.write(b'RESUME\n')
        resumed = self.status()
        self.assertEqual(resumed.mode, 'HOLD')
        self.assertEqual((resumed.pan, resumed.tilt), (state.pan, state.tilt))

    def test_late_ping_at_deadline_cannot_prevent_pause(self):
        self.clock.advance(1.2)
        self.transport.write(b'PING\n')
        state = self.status()
        self.assertEqual((state.mode, state.reason), ('PAUSED', 'TIMEOUT'))
        self.assertAlmostEqual(state.pan, 34.92, places=2)

    def test_target_reached_during_stall_does_not_overshoot(self):
        self.transport.write(b'MOVE 5 -2 30\n')
        self.clock.advance(1.4)
        state = self.status()
        self.assertEqual((state.mode, state.reason), ('PAUSED', 'TIMEOUT'))
        self.assertEqual((state.pan, state.tilt), (5, -2))


class SimulatedMotionTimingTests(MotionTimingChecks, unittest.TestCase):
    def make_transport(self):
        return SimulatedTransport(self.clock)


class NativeMotionTimingTests(MotionTimingChecks, unittest.TestCase):
    def make_transport(self):
        exe = firmware_runner()
        if not exe.exists(): self.skipTest('Compile firmware_runner.cpp first for native integration test')
        return NativeTransport(exe, self.clock)


class LaserChecks:
    """The same laser scenarios run against the demo and the real compiled sketch."""
    def setUp(self):
        self.clock = Clock()
        self.transport = self.make_transport()
        self.addCleanup(self.transport.close)
        self.c = Controller(clock=self.clock)
        self.c.connect(self.transport); self.c.tick(); self.c.tick()
        self.assertTrue(self.c.ready)

    def tick(self, seconds=.02):
        self.clock.advance(seconds); self.c.tick(); self.c.tick()

    def laser_on(self, blank=True):
        self.c.arm(0, 0); self.tick()
        self.c.laser(True, blank); self.tick()
        self.assertTrue(self.c.state.laser_on)

    def arrive(self):
        for _ in range(160):
            self.tick()
            if self.c.state.mode == 'HOLD': break
        self.assertEqual(self.c.state.mode, 'HOLD')

    def test_boot_and_arming_start_off_and_on_requires_enabled_servos(self):
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)
        with self.assertRaises(RuntimeError): self.c.laser(True)
        self.transport.write(b'LASER 1 1\n'); self.tick()
        self.assertFalse(self.c.state.laser_on)
        self.c.arm(0, 0); self.tick()
        self.assertFalse(self.c.state.laser_on)
        self.c.laser(True); self.tick(); self.assertTrue(self.c.state.laser_on)

    def test_duty_adjustments_preserve_laser_off_and_inhibit(self):
        self.assertEqual(self.c.laser_pin, 3)
        self.assertEqual(self.c.state.laser_duty, DEFAULT_LASER_DUTY)
        self.c.laser_duty(1); self.tick()
        self.assertEqual(self.c.state.laser_duty, 1)
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)

        self.laser_on()
        self.c.laser_inhibit(True); self.tick()
        self.c.laser_duty(65); self.tick()
        self.assertEqual(self.c.state.laser_duty, 65)
        self.assertTrue(self.c.state.laser_requested and self.c.state.laser_inhibited)
        self.assertFalse(self.c.state.laser_on)

        self.c.laser_inhibit(False); self.tick()
        self.assertTrue(self.c.state.laser_on)
        self.c.stop(); self.tick()
        self.c.laser_duty(100); self.tick()
        self.assertEqual(self.c.state.laser_duty, 100)
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)
        for duty in (0, 101, 20.5, True):
            with self.assertRaises(ValueError):
                self.c.laser_duty(duty)

    def test_manual_slew_blanks_before_motion_and_restores_at_arrival(self):
        self.laser_on()
        self.c.move(60, 20, 60); self.tick()
        self.assertEqual(self.c.state.mode, 'MOVING')
        self.assertTrue(self.c.state.laser_requested)
        self.assertFalse(self.c.state.laser_on)
        self.arrive()
        self.assertTrue(self.c.state.laser_on)

    def test_routine_tracking_moves_stay_lit(self):
        self.laser_on()
        for index in range(20):
            self.c.move(60+index*.1, 20, 60, beam_mode=1); self.tick(.2)
            self.assertTrue(self.c.state.laser_on)
        self.c.stop(); self.tick()
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)
        self.c.move(0, 0, 60, beam_mode=1); self.tick()
        self.assertFalse(self.c.state.laser_on)

    def test_gap_reposition_and_wait_stay_dark_until_following_resumes(self):
        self.laser_on()
        self.c.move(40, 20, 60, beam_mode=2); self.tick()
        self.assertFalse(self.c.state.laser_on)
        self.arrive()
        self.assertTrue(self.c.state.laser_requested)
        self.assertFalse(self.c.state.laser_on)
        self.c.move(40.1, 20.1, 60, beam_mode=1); self.tick()
        self.assertTrue(self.c.state.laser_on)
        self.c.stop(laser_off=False); self.tick()
        self.assertEqual(self.c.state.mode, 'HOLD')
        self.assertTrue(self.c.state.laser_requested)
        self.assertFalse(self.c.state.laser_on)

    def test_blanking_can_be_disabled_and_laser_off_overrides_pending_move(self):
        self.laser_on(blank=False)
        self.c.move(60, 20, 60); self.tick()
        self.assertTrue(self.c.state.laser_on)
        self.c.move(0, 0, 60, beam_mode=2); self.tick()
        self.assertTrue(self.c.state.laser_on)
        self.c.move(-20, -20, 60)
        self.c.laser(False, False)
        self.assertEqual(self.c.pending[0], 'LASER')
        self.tick()
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)
        self.arrive(); self.assertFalse(self.c.state.laser_on)

    def test_timeout_reconnect_resume_disable_and_disconnect_do_not_rearm_laser(self):
        self.laser_on()
        self.tick(1.4)
        self.assertEqual(self.c.state.mode, 'PAUSED')
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)
        self.c.resume(); self.tick(); self.assertFalse(self.c.state.laser_on)
        self.c.laser(True); self.tick()
        self.transport.write(b'HELLO\n'); self.tick()
        self.assertEqual(self.c.state.mode, 'PAUSED')
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)
        self.c.resume(); self.tick(); self.c.laser(True); self.tick()
        self.c.disable(); self.tick(); self.assertFalse(self.c.state.laser_on)
        self.c.arm(0, 0); self.tick(); self.assertFalse(self.c.state.laser_on)
        self.c.laser(True); self.tick(); self.c.disconnect()
        replies = bytes(self.transport.rx).decode().splitlines()
        state = parse_state([line for line in replies if line.startswith('STATE ')][-1])
        self.assertFalse(state.laser_requested or state.laser_on)

    def test_blanking_change_cannot_rearm_after_off_when_older_ack_arrives_first(self):
        self.laser_on()
        self.c.laser(True, False)
        self.c.laser(False, True)  # Supersedes the pending LASER command.
        data = bytes(self.transport.rx)
        boundary = data.find(b'\n', data.find(b'\n')+1)+1
        original_read = self.transport.read
        self.transport.read = lambda count:original_read(min(count, boundary))
        try:
            self.c.tick()  # Only the earlier LASER ACK/STATE arrive in this read.
        finally:
            self.transport.read = original_read
        self.assertTrue(self.c.state.laser_requested)
        self.assertIsNone(self.c.pending)
        self.c.laser_blanking(True)  # Policy updates never carry an ON request.
        self.tick()
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)

    def test_inhibit_overrides_following_and_blank_policy_without_stopping_motion(self):
        self.laser_on(blank=False)
        self.c.laser_inhibit(True); self.tick()
        self.assertTrue(self.c.state.laser_requested and self.c.state.laser_inhibited)
        self.assertFalse(self.c.state.laser_on)
        self.c.move(60, 20, 60, beam_mode=1); self.tick()
        self.assertEqual(self.c.state.mode, 'MOVING')
        self.assertFalse(self.c.state.laser_on)
        self.c.laser_blanking(False); self.tick()
        self.c.laser(True, False); self.tick()
        self.assertFalse(self.c.state.laser_on)
        self.c.laser_inhibit(False); self.tick()
        self.assertTrue(self.c.state.laser_on)
        self.assertEqual(self.c.state.mode, 'MOVING')

    def test_a_pending_move_can_be_inhibited_and_later_moves_cannot_clear_it(self):
        self.laser_on(blank=False)
        self.c.move(60, 20, 60, beam_mode=1)
        self.c.laser_inhibit(True)
        self.c.move(50, 10, 60, beam_mode=1)
        self.tick()
        self.assertTrue(self.c.state.laser_inhibited)
        self.assertFalse(self.c.state.laser_on)
        self.assertEqual((self.c.state.target_pan, self.c.state.target_tilt), (50, 10))

    def test_gate_is_sent_before_laser_on_and_stop_prevents_automatic_relit(self):
        self.c.arm(0, 0); self.tick()
        self.c.before_laser_on = lambda:self.c.laser_inhibit(True)
        self.c.laser(True, False); self.tick()
        self.assertTrue(self.c.state.laser_requested and self.c.state.laser_inhibited)
        self.assertFalse(self.c.state.laser_on)
        self.c.stop(); self.tick()
        self.c.laser_inhibit(False); self.tick()
        self.assertFalse(self.c.state.laser_requested or self.c.state.laser_on)

    def test_move_hook_can_blank_before_the_new_trajectory_is_sent(self):
        self.laser_on(blank=False)
        self.c.before_move = lambda *args:self.c.laser_inhibit(True)
        self.c.move(60, 20, 60, beam_mode=1); self.tick()
        self.assertEqual(self.c.state.mode, 'MOVING')
        self.assertTrue(self.c.state.laser_inhibited)
        self.assertFalse(self.c.state.laser_on)

    def test_inhibit_can_supersede_a_release_that_has_not_been_acknowledged(self):
        self.laser_on(blank=False)
        self.c.laser_inhibit(True); self.tick()
        self.c.laser_inhibit(False)
        self.assertFalse(self.c.laser_inhibit_target)
        self.c.laser_inhibit(True)
        self.assertTrue(self.c.laser_inhibit_target)
        self.tick()
        self.assertTrue(self.c.state.laser_inhibited)
        self.assertFalse(self.c.state.laser_on)

    def test_clearing_inhibit_does_not_override_the_existing_gap_blanking_policy(self):
        self.laser_on()
        self.c.move(10, 10, 60, beam_mode=2); self.tick(); self.arrive()
        self.c.laser_inhibit(True); self.tick()
        self.c.laser_inhibit(False); self.tick()
        self.assertTrue(self.c.state.laser_requested and self.c.state.blank_on_slew)
        self.assertFalse(self.c.state.laser_inhibited or self.c.state.laser_on)


class SimulatedLaserTests(LaserChecks, unittest.TestCase):
    def make_transport(self): return SimulatedTransport(self.clock)


class NativeLaserTests(LaserChecks, unittest.TestCase):
    def make_transport(self):
        executable = firmware_runner()
        if not executable.exists(): self.skipTest('Compile firmware_runner.cpp first')
        return NativeTransport(executable, self.clock)


class IntegrationTests(unittest.TestCase):
    def test_python_to_actual_firmware(self):
        exe = firmware_runner()
        if not exe.exists(): self.skipTest('Compile firmware_runner.cpp first for native integration test')
        clock = Clock(); log=[]
        transport = NativeTransport(exe, clock)
        c = Controller(log.append, clock)
        c.connect(transport)
        def tick(dt=0.02):
            clock.advance(dt); c.tick(); c.tick()
        try:
            tick(); self.assertTrue(c.ready)
            c.arm(0, 0); tick(); self.assertEqual(c.state.pan_us, 1500)
            self.assertEqual(c.state.tilt_us, 1470)
            c.move(0, -45, 30)
            for _ in range(100): tick()
            self.assertEqual(c.state.mode, 'HOLD')
            self.assertEqual(c.state.tilt_us, 990)
            c.move(0, 45, 30)
            for _ in range(170): tick()
            self.assertEqual(c.state.tilt_us, 1980)
            c.move(60, 0, 8); tick()
            tick(1.4); self.assertEqual(c.state.mode, 'PAUSED')
            self.assertEqual(c.state.reason, 'TIMEOUT')
            c.resume();tick(); self.assertEqual(c.state.mode, 'HOLD')
            c.disable();tick();self.assertEqual(c.state.mode, 'OFF')
            # Cross-check every interior calibration knot against real firmware,
            # not the demo's duplicate interpolation function.
            for axis, points in enumerate(CALIBRATION):
                operating_endpoints = (-134, 134) if axis == 0 else (-85, 82)
                samples = points[1:-1] + tuple((a, pulse_for(axis, a)) for a in operating_endpoints)
                for angle, expected_pulse in samples:
                    target = [0.0, 0.0]
                    target[axis] = angle
                    c.arm(*target); tick()
                    actual = (c.state.pan_us, c.state.tilt_us)[axis]
                    self.assertEqual(actual, expected_pulse)
                    c.disable(); tick()
        finally:
            c.disconnect()


if __name__ == '__main__': unittest.main()
