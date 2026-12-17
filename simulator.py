"""Offline demo transport. Estimates commanded motion; no physical servo model."""
import time
import math
from controller import ACCELERATION, CAL_ID, DEFAULT_LASER_DUTY, DEFAULT_SPEED, LIMITS, PROTOCOL, pulse_for, validate_target


def advance_axis(position, target, velocity, speed, axis):
    """One firmware-equivalent 20 ms commanded ramp/braking step."""
    dt, dv = .02, ACCELERATION*.02
    difference = target-position
    if difference == 0 or (abs(difference) <= .0001 and abs(velocity) <= dv):
        return target, 0.0
    braking_speed = math.sqrt(dv*dv+2*ACCELERATION*abs(difference))-dv
    desired = min(speed, braking_speed) * (-1 if difference < 0 else 1)
    velocity += max(-dv, min(dv, desired-velocity))
    step = velocity*dt
    if (difference > 0 and step >= difference) or (difference < 0 and step <= difference):
        return target, 0.0
    position += step
    if position <= LIMITS[axis][0]:
        return LIMITS[axis][0], 0.0
    if position >= LIMITS[axis][1]:
        return LIMITS[axis][1], 0.0
    return position, velocity


class SimulatedTransport:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.rx = bytearray(("BOOT "+PROTOCOL+"\n").encode('ascii'))
        self.mode = "OFF"
        self.reason = "NONE"
        self.position = [0.0, 0.0]
        self.target = [0.0, 0.0]
        self.velocity = [0.0, 0.0]
        self.speed = DEFAULT_SPEED
        self.handshake = False
        self.laser_requested = self.laser_on = False
        self.laser_duty = DEFAULT_LASER_DUTY
        self.laser_inhibited = False
        self.blank_on_slew = True
        self.beam_mode = 0
        self.closed = False
        self.started = clock()
        self.last_tick_ms = self.last_contact_ms = self.last_report_ms = 0

    def _emit(self, text):
        self.rx.extend((text + "\n").encode("ascii"))

    def _state(self):
        self._update_laser()
        self._emit(f"STATE {self.mode} {self.position[0]:.3f} {self.position[1]:.3f} "
                   f"{self.target[0]:.3f} {self.target[1]:.3f} "
                   f"{pulse_for(0, self.position[0])} {pulse_for(1, self.position[1])} {self.reason} "
                   f"{int(self.laser_requested)} {int(self.laser_on)} {int(self.blank_on_slew)} {self.beam_mode} "
                   f"{int(self.laser_inhibited)} {self.laser_duty}")

    def _update_laser(self):
        blank = self.blank_on_slew and (self.beam_mode == 2 or (self.beam_mode == 0 and self.mode == 'MOVING'))
        self.laser_on = self.handshake and self.mode in {'HOLD', 'MOVING'} and self.laser_requested and not blank and not self.laser_inhibited

    def _millis(self):
        return max(0, round((self.clock() - self.started) * 1000))

    def _advance(self):
        now = self._millis()
        deadline = self.last_contact_ms + 1200
        # The Uno keeps running while its host is frozen. Replay the 20 ms
        # motion ticks up to now, excluding the tick at the watchdog deadline:
        # firmware checks the timeout before it updates motion.
        motion_until = min(now, deadline - 1)
        ticks = max(0, (motion_until - self.last_tick_ms) // 20)
        if self.mode == "MOVING":
            for _ in range(ticks):
                for i in (0, 1):
                    self.position[i], self.velocity[i] = advance_axis(
                        self.position[i], self.target[i], self.velocity[i], self.speed, i)
            if self.position == self.target:
                self.mode = "HOLD"
        self.last_tick_ms += max(0, (now - self.last_tick_ms) // 20) * 20
        if self.mode in {"MOVING", "HOLD"} and now >= deadline:
            self.target = self.position.copy()
            self.velocity = [0.0, 0.0]
            self.mode, self.reason = "PAUSED", "TIMEOUT"
            self.laser_requested = False
            self.beam_mode = 0
            self._state()
        self._update_laser()
        if self.handshake and now - self.last_report_ms >= 200:
            self.last_report_ms = now
            self._state()

    @property
    def in_waiting(self):
        self._advance()
        return len(self.rx)

    def read(self, count):
        result = bytes(self.rx[:count])
        del self.rx[:count]
        return result

    def write(self, data):
        if self.closed:
            raise OSError("Demo port closed.")
        self._advance()
        for line in data.decode("ascii").splitlines():
            p = line.split()
            if not p:
                continue
            cmd = p[0]
            try:
                if cmd == "HELLO":
                    self.handshake = True
                    self.laser_requested = False
                    self.laser_inhibited = False
                    self.beam_mode = 0
                    self.target = self.position.copy()
                    self.velocity = [0.0, 0.0]
                    if self.mode != "OFF":
                        self.mode, self.reason = "PAUSED", "RECONNECT"
                    limits = ' '.join(f'{value:.1f}' for axis in LIMITS for value in axis)
                    self._emit(f"READY {PROTOCOL} {CAL_ID} {limits}")
                elif cmd == "PING":
                    self._emit("PONG")
                elif cmd == "ARM":
                    if self.mode != "OFF":
                        raise ValueError("ALREADY_ENABLED")
                    pan, tilt, _ = validate_target(*p[1:3])
                    self.position = [pan, tilt]
                    self.target = self.position.copy()
                    self.velocity = [0.0, 0.0]
                    self.mode, self.reason = "HOLD", "NONE"
                    self.laser_requested = False
                    self.beam_mode = 0
                    self.last_tick_ms = self._millis()
                elif cmd == "MOVE":
                    if self.mode not in {"HOLD", "MOVING"}:
                        raise ValueError("ENABLE_REQUIRED")
                    if len(p) not in (4, 5) or (len(p) == 5 and p[4] not in {'0', '1', '2'}):
                        raise ValueError('ARGUMENTS')
                    pan, tilt, self.speed = validate_target(*p[1:4])
                    self.beam_mode = int(p[4]) if len(p) == 5 else 0
                    self.target = [pan, tilt]
                    for i in (0, 1):
                        if self.target[i] == self.position[i]:
                            self.velocity[i] = 0.0
                    self.mode = "MOVING" if self.target != self.position or any(self.velocity) else "HOLD"
                elif cmd == "STOP":
                    self.laser_requested = False
                    self.beam_mode = 0
                    self.target = self.position.copy()
                    self.velocity = [0.0, 0.0]
                    if self.mode == "MOVING":
                        self.mode = "HOLD"
                elif cmd == "DISABLE":
                    self.laser_requested = False
                    self.beam_mode = 0
                    self.target = self.position.copy()
                    self.velocity = [0.0, 0.0]
                    self.mode, self.reason = "OFF", "NONE"
                elif cmd == "RESUME" and self.mode == "PAUSED":
                    self.target = self.position.copy()
                    self.velocity = [0.0, 0.0]
                    self.mode, self.reason = "HOLD", "NONE"
                    self.laser_requested = False
                    self.beam_mode = 0
                    self.last_tick_ms = self._millis()
                elif cmd == 'HOLD' and len(p) == 1:
                    if not self.handshake or self.mode not in {'HOLD', 'MOVING'}:
                        raise ValueError('ENABLE_REQUIRED')
                    self.target = self.position.copy()
                    self.velocity = [0., 0.]
                    self.mode, self.beam_mode = 'HOLD', 2
                elif cmd == 'LASER':
                    if len(p) != 3 or any(value not in {'0', '1'} for value in p[1:]):
                        raise ValueError('ARGUMENTS')
                    if p[1] == '1' and (not self.handshake or self.mode not in {'HOLD', 'MOVING'}):
                        raise ValueError('ENABLE_REQUIRED')
                    self.laser_requested, self.blank_on_slew = p[1] == '1', p[2] == '1'
                elif cmd == 'INHIBIT':
                    if not self.handshake:
                        raise ValueError('HELLO_REQUIRED')
                    if len(p) != 2 or p[1] not in {'0', '1'}:
                        raise ValueError('ARGUMENTS')
                    self.laser_inhibited = p[1] == '1'
                elif cmd == 'BLANK':
                    if not self.handshake:
                        raise ValueError('HELLO_REQUIRED')
                    if len(p) != 2 or p[1] not in {'0', '1'}:
                        raise ValueError('ARGUMENTS')
                    self.blank_on_slew = p[1] == '1'
                elif cmd == 'DUTY':
                    if not self.handshake:
                        raise ValueError('HELLO_REQUIRED')
                    if (len(p) != 2 or not p[1].removeprefix('+').isdigit() or not 1 <= int(p[1]) <= 100):
                        raise ValueError('ARGUMENTS')
                    self.laser_duty = int(p[1])
                elif cmd != "STATUS":
                    raise ValueError("COMMAND")
                self.last_contact_ms = self._millis()
                if cmd not in {"HELLO", "PING"}:
                    self._emit("OK " + cmd)
                if cmd != "PING":
                    self._state()
            except (ValueError, TypeError) as exc:
                self._emit("ERR " + str(exc))
        return len(data)

    def close(self):
        self.laser_requested = self.laser_on = False
        self.closed = True
