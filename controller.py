"""Calibration, serial protocol, and nonblocking connection management.

All angles are centre-relative degrees. No hardware-position feedback exists.
The GUI calls tick() and thus owns the heartbeat: a blocked GUI stops it too.
"""
from dataclasses import dataclass
import math
import time

CAL_ID = "P1-MS62-P3-v1"
PROTOCOL = "PANTILT/5"
ON_OFF_PROTOCOL = "PANTILT/4"
DEFAULT_LASER_DUTY = 20
SPEED_LIMITS = (0.5, 120.0)
ACCELERATION = 600.0  # commanded degrees/second squared, independently per axis
DEFAULT_SPEED = 60.0
STATE_TIMEOUT = .85  # Firmware sends STATE every .2s, independently of PONG.
CALIBRATION = (  # centre-relative degrees and pulse widths in microseconds
    ((-135, 500), (0, 1500), (135, 2500)),  # MS62, nominal linear curve
    ((-86, 550), (-80, 620), (-45, 990), (0, 1470), (45, 1980), (80, 2330), (83, 2400)),
)
LIMITS = tuple((points[0][0]+1.0, points[-1][0]-1.0) for points in CALIBRATION)
PULSE_LIMITS = ((500, 2500), (544, 2400))


def pulse_for(axis, angle):
    """Preview the same piecewise interpolation performed by the Arduino."""
    angle = float(angle)
    points = CALIBRATION[axis]
    if not math.isfinite(angle) or not points[0][0] <= angle <= points[-1][0]:
        raise ValueError("Angle is outside the calibration range.")
    for (a, u), (b, v) in zip(points, points[1:]):
        if angle <= b:
            return int(u + (angle - a) * (v - u) / (b - a) + 0.5)
    raise ValueError("No calibration segment.")


def validate_target(pan, tilt, speed=DEFAULT_SPEED):
    values = tuple(float(x) for x in (pan, tilt, speed))
    for value, (lo, hi) in zip(values, (*LIMITS, SPEED_LIMITS)):
        if not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f"Value must be between {lo:g} and {hi:g}.")
    return values


@dataclass(frozen=True)
class State:
    mode: str
    pan: float
    tilt: float
    target_pan: float
    target_tilt: float
    pan_us: int
    tilt_us: int
    reason: str
    laser_requested: bool = False
    laser_on: bool = False
    blank_on_slew: bool = True
    beam_mode: int = 0
    laser_inhibited: bool = False
    laser_duty: int = None


def parse_state(line):
    p = line.split()
    if len(p) not in (14, 15) or p[0] != "STATE" or p[1] not in {"OFF", "HOLD", "MOVING", "PAUSED"}:
        raise ValueError("Invalid state message.")
    values = [float(v) for v in p[2:6]]
    for axis, v in zip((0, 1, 0, 1), values):
        if not math.isfinite(v) or not LIMITS[axis][0] - 0.01 <= v <= LIMITS[axis][1] + 0.01:
            raise ValueError("Invalid angle in state message.")
    pulses = [int(v) for v in p[6:8]]
    if not all(lo <= v <= hi for v, (lo, hi) in zip(pulses, PULSE_LIMITS)) or p[8] not in {"NONE", "TIMEOUT", "RECONNECT"}:
        raise ValueError("Invalid pulse or pause reason.")
    if any(v not in {'0', '1'} for v in p[9:12]) or p[12] not in {'0', '1', '2'}:
        raise ValueError("Invalid laser state message.")
    requested, on, blank = (v == '1' for v in p[9:12])
    beam_mode = int(p[12])
    if p[13] not in {'0', '1'}:
        raise ValueError("Invalid laser inhibit state.")
    inhibited = p[13] == '1'
    expected_on = (requested and p[1] in {'HOLD', 'MOVING'} and
                   not inhibited and not (blank and (beam_mode == 2 or (beam_mode == 0 and p[1] == 'MOVING'))))
    if on != expected_on:
        raise ValueError("Inconsistent laser state message.")
    duty = int(p[14]) if len(p) == 15 else None
    if duty is not None and not 1 <= duty <= 100:
        raise ValueError("Invalid laser duty cycle.")
    return State(p[1], *values, *pulses, p[8], requested, on, blank, beam_mode, inhibited, duty)


class Controller:
    def __init__(self, log=lambda text: None, clock=time.monotonic):
        self.log = log
        self.clock = clock
        self.transport = None
        self.protocol = None
        self.ready = False
        self.state = None
        self.state_at = None
        self.has_pose = False
        self.pending = None
        self.commanded_speed = DEFAULT_SPEED
        self.message = "Disconnected"
        self.buffer = bytearray()
        self.last_rx = 0.0
        self.started = 0.0
        self.last_hello = -100.0
        self.last_ping = -100.0
        self.recovery_deadline = None
        self.command_error_revision = 0
        self.command_error = ""
        self.before_move = self.before_laser_on = None
        self.laser_inhibit_target = None

    @property
    def laser_pwm(self):
        return self.protocol == PROTOCOL

    @property
    def laser_pin(self):
        return 3 if self.laser_pwm else 8 if self.protocol == ON_OFF_PROTOCOL else None

    def connect(self, transport):
        if self.transport:
            self.disconnect()
        self.transport = transport
        self.protocol = None
        self.ready = False
        self.state = None
        self.state_at = None
        self.has_pose = False
        self.pending = None
        self.laser_inhibit_target = None
        self.buffer.clear()
        self.started = self.last_rx = self.clock()
        self.last_hello = self.last_ping = -100.0
        self.recovery_deadline = None
        self.message = "Connecting - waiting for Arduino..."
        self.log(self.message)

    def _write(self, text):
        if not self.transport:
            raise RuntimeError("Not connected.")
        data = (text + "\n").encode("ascii")
        written = self.transport.write(data)
        if written != len(data):
            raise OSError("Incomplete serial write.")

    def disconnect(self, reason="Disconnected"):
        transport = self.transport
        if transport:
            try:
                self._write("STOP")
            except Exception:
                pass  # Firmware timeout is the fallback.
            try:
                transport.close()
            except Exception:
                pass
        self.transport = None
        self.protocol = None
        self.ready = False
        self.pending = None
        self.laser_inhibit_target = None
        self.recovery_deadline = None
        self.message = reason
        self.log(reason)

    def _recover_state(self, reason):
        now = self.clock()
        if self.recovery_deadline is None:
            self.recovery_deadline = now + 8
        self._write("STOP")
        # The next HELLO latches the Uno in PAUSED if its outputs are enabled.
        self.ready = False
        self.state = self.state_at = self.protocol = self.pending = None
        self.laser_inhibit_target = None
        self.buffer.clear()
        self.started = now
        self.last_hello = -100.0
        self.message = reason
        self.log(reason)

    def _receive(self, line):
        now = self.clock()
        if line.startswith("BOOT "):
            if line[5:] not in {PROTOCOL, ON_OFF_PROTOCOL}:
                raise RuntimeError("Wrong firmware/calibration. Upload the supplied StarPointer sketch.")
            self.ready = False
            self.protocol = None
            self.state = None
            self.state_at = None
            self.has_pose = False
            self.pending = None
            self.laser_inhibit_target = None
            self.started = now
            self.last_hello = -100.0
            self.message = "Arduino restarted - outputs disabled"
            self.log(self.message)
            return
        p = line.split()
        if p and p[0] == "READY":
            if len(p) != 7 or p[1] not in {PROTOCOL, ON_OFF_PROTOCOL} or p[2] != CAL_ID:
                raise RuntimeError("Wrong firmware/calibration. Upload the supplied StarPointer sketch.")
            if tuple(float(x) for x in p[3:]) != tuple(v for pair in LIMITS for v in pair):
                raise RuntimeError("App/firmware limits differ. Use the matching versions.")
            if not self.ready:
                self.started = now
            self.protocol, self.ready = p[1], True
            self.last_rx = now
            self.message = "Connected"
            self.log("Connected - firmware and calibration match.")
        elif line.startswith("STATE "):
            if not self.ready:
                return
            try:
                state = parse_state(line)
                if (state.laser_duty is not None) != self.laser_pwm:
                    raise ValueError("Laser status does not match firmware")
                if self.recovery_deadline is not None and (state.mode not in {"PAUSED", "OFF"} or
                                                           state.laser_requested):
                    raise ValueError("The Uno reported enabled outputs after reconnecting")
            except ValueError as exc:
                self._recover_state(f"Invalid Uno status ({exc}) [{line[:120]!r}]")
                return
            self.recovery_deadline = None
            old = self.state
            self.state = state
            self.state_at = now
            self.has_pose = self.has_pose or state.mode != "OFF"
            self.last_rx = now
            if state.mode == "PAUSED" and (not old or old.mode != "PAUSED"):
                self.log(f"Motion paused: {state.reason}. Resume must be explicit.")
        elif line == "PONG":
            self.last_rx = now
        elif line.startswith("OK "):
            self.last_rx = now
            if self.pending and line[3:] == self.pending[0]:
                self.pending = None
            self.log(line)
        elif line.startswith("ERR "):
            self.last_rx = now
            self.pending = None
            self.command_error_revision += 1
            self.command_error = line[4:]
            self.log("Arduino rejected command: " + self.command_error)
        # Other text is ignored, including output from an old sketch.

    def tick(self):
        if not self.transport:
            return
        try:
            # Bound work to keep the GUI event loop responsive.
            count = min(int(self.transport.in_waiting), 4096)
            if count:
                self.buffer.extend(self.transport.read(count))
            while b"\n" in self.buffer:
                raw, _, remaining = self.buffer.partition(b"\n")
                self.buffer = bytearray(remaining)
                if len(raw) > 256:
                    raise RuntimeError("Invalid oversized message from device.")
                self._receive(raw.decode("ascii", errors="strict").strip())
            if len(self.buffer) > 256:
                raise RuntimeError("Invalid serial data. Check firmware and baud rate.")
            now = self.clock()
            if self.recovery_deadline is not None and now >= self.recovery_deadline:
                raise RuntimeError("Uno status recovery timed out - reconnecting")
            if not self.ready:
                if now - self.started > 8:
                    raise RuntimeError("No compatible firmware response. Close Serial Monitor and check the port.")
                if now - self.last_hello >= 0.75:
                    self._write("HELLO")
                    self.last_hello = now
                return
            if now - self.last_rx >= 1.5:
                raise RuntimeError("Connection lost - movement stopped by firmware timeout if board stays powered.")
            if self.pending and now - self.pending[1] >= 1.0:
                raise RuntimeError("Command acknowledgement timed out - reconnect before continuing.")
            if now - (self.started if self.state_at is None else self.state_at) >= STATE_TIMEOUT:
                self._recover_state("Uno status reports timed out")
                return
            if now - self.last_ping >= 0.25:
                self._write("PING")
                self.last_ping = now
        except Exception as exc:
            self.disconnect(str(exc))

    def _command(self, line, override=False):
        if not self.ready or self.state is None:
            raise RuntimeError("Wait for a compatible connection and status.")
        if self.pending and not override:
            raise RuntimeError("Waiting for the previous command acknowledgement.")
        try:
            self._write(line)
        except Exception as exc:
            self.disconnect(str(exc))
            raise RuntimeError("Serial write failed; reconnect before continuing.") from exc
        self.pending = (line.split()[0], self.clock())
        self.log("> " + line)

    def arm(self, pan, tilt):
        pan, tilt, _ = validate_target(pan, tilt)
        if not self.state or self.state.mode != "OFF":
            raise RuntimeError("Disable outputs before setting an initial posture.")
        self._command(f"ARM {pan:.3f} {tilt:.3f}")

    def move(self, pan, tilt, speed, beam_mode=0):
        pan, tilt, speed = validate_target(pan, tilt, speed)
        if not self.state or self.state.mode not in {"HOLD", "MOVING"}:
            raise RuntimeError("Enable or resume the controller first.")
        if type(beam_mode) is not int or beam_mode not in (0, 1, 2):
            raise ValueError("Invalid beam movement mode.")
        if self.pending and self.pending[0] != 'INHIBIT':
            raise RuntimeError("Waiting for the previous command acknowledgement.")
        if self.before_move is not None:
            self.before_move(pan, tilt, speed)
        self._command(f"MOVE {pan:.3f} {tilt:.3f} {speed:.3f} {beam_mode}",
                      override=bool(self.pending and self.pending[0] == 'INHIBIT'))
        self.commanded_speed = speed

    def resume(self):
        if not self.state or self.state.mode != "PAUSED":
            raise RuntimeError("Controller is not paused.")
        self._command("RESUME")

    def stop(self, laser_off=True):
        self._command("STOP" if laser_off else "HOLD", override=True)

    def laser(self, enabled, blank_on_slew=True):
        if not isinstance(enabled, bool) or not isinstance(blank_on_slew, bool):
            raise ValueError("Laser settings must be on or off.")
        if enabled and (not self.state or self.state.mode not in {'HOLD', 'MOVING'}):
            raise RuntimeError("Enable or resume the servos before turning the laser on.")
        if enabled and self.before_laser_on is not None:
            self.before_laser_on()
        self._command(f"LASER {int(enabled)} {int(blank_on_slew)}",
                      override=not enabled or bool(self.pending and self.pending[0] == 'INHIBIT'))

    def laser_inhibit(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError('Laser inhibit must be on or off.')
        self._command(f'INHIBIT {int(enabled)}', override=enabled)
        self.laser_inhibit_target = enabled

    def laser_blanking(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError('Laser blanking must be on or off.')
        self._command(f'BLANK {int(enabled)}')

    def laser_duty(self, percent):
        if type(percent) is not int or not 1 <= percent <= 100:
            raise ValueError('Laser duty cycle must be a whole percent from 1 to 100.')
        if not self.laser_pwm:
            raise RuntimeError('The connected firmware only supports on/off laser control.')
        self._command(f'DUTY {percent}')

    def disable(self):
        self._command("DISABLE", override=True)
