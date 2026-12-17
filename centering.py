"""Explicit centering that keeps the heartbeat alive while waiting to close."""
from controller import ACCELERATION, LIMITS, validate_target


class Centering:
    def __init__(self, controller):
        self.controller = controller
        self.active = False
        self.close_after = False
        self.status = ""
        self._sent = False

    def start(self, speed, close_after=False, *, direction=None):
        c = self.controller
        if not c.transport or not c.ready or c.state is None or c.state.mode not in {"HOLD", "MOVING"}:
            raise RuntimeError("Enable or resume the servos before centering.")
        pan, tilt, self.speed = validate_target(*(direction or (0, 0)), speed)
        self.goal = pan, tilt
        self.label = "Centering" if direction is None else "Aiming"
        self.arrived = "Centered." if direction is None else "At the requested direction."
        self.active, self.close_after, self._sent = True, close_after, False
        self._error_revision = c.command_error_revision
        # A previous move may still be awaiting its ACK. Allow the full stroke
        # to center rather than timing out from an older reported pose.
        distance = max(abs(bound-target) for target, limits in zip(self.goal, LIMITS) for bound in limits)
        self._deadline = c.clock()+distance/self.speed+2*self.speed/ACCELERATION+5
        self.status = "Centering before closing…" if close_after else self.label + "…"

    def cancel(self, reason="Centering canceled.", halt=True):
        if self.active and halt:
            c = self.controller
            if c.ready and c.state is not None and c.state.mode in {"HOLD", "MOVING"}:
                try:
                    c.stop()
                except RuntimeError:
                    pass
        self.active = self.close_after = False
        self.status = reason

    def tick(self):
        """Return True on arrival at the commanded pose, never on interruption."""
        if not self.active:
            return False
        c = self.controller
        if not c.transport or not c.ready or c.state is None or c.state.mode not in {"HOLD", "MOVING"}:
            self.cancel(self.label + " interrupted; window left open.", halt=False)
            return False
        if c.command_error_revision != self._error_revision:
            self.cancel(self.label + " rejected: "+c.command_error)
            return False
        if c.clock() >= self._deadline:
            self.cancel(self.label + " timed out; window left open.")
            return False
        if c.pending:
            return False
        if not self._sent:
            try:
                c.move(*self.goal, self.speed)
            except (ValueError, RuntimeError) as exc:
                self.cancel(str(exc))
                return False
            self._sent = True
            return False
        if max(abs(a-b) for a, b in zip(self.goal, (c.state.target_pan, c.state.target_tilt))) > .001:
            # OK MOVE and its STATE can arrive in separate serial reads.
            # Wait for matching status instead of accepting an older HOLD.
            return False
        if c.state.mode == "HOLD" and max(abs(a-b) for a, b in zip(self.goal, (c.state.pan, c.state.tilt))) <= .01:
            self.active = False
            self.status = self.arrived
            return True
        return False
