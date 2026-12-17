"""Short display-only motion between sky snapshots; no orbit or motor updates."""
from dataclasses import dataclass
import math
import time


def vector(azimuth, elevation, distance=1):
    az, el = math.radians(azimuth or 0), math.radians(elevation)
    radius = distance * math.cos(el)
    return radius * math.sin(az), radius * math.cos(az), distance * math.sin(el)


def direction(point):
    east, north, up = point
    distance = math.hypot(*point)
    if distance < 1e-12:
        return 0., 90., 0.
    return (math.degrees(math.atan2(east, north)) % 360,
            math.degrees(math.atan2(up, math.hypot(east, north))), distance)


@dataclass
class MotionPoint:
    position: tuple
    velocity: tuple
    correction: tuple
    stamp: float
    received: float


class SkyMotion:
    """Predict ephemeris motion briefly, or ease to a received observation.

    Cartesian directions avoid azimuth wrap and the singularity at zenith.
    Prediction stops after 1.5 s without another snapshot. Discontinuous
    contexts, backwards timestamps and gaps over 3 s snap to the new data.
    """
    def __init__(self, *, predict=False, blend=.2, max_gap=3., clock=time.monotonic):
        self.predict, self.blend, self.clock = predict, blend, clock
        self.max_gap = max_gap
        self.points = {}
        self.active_until = 0.

    def clear(self):
        self.points.clear()
        self.active_until = 0.

    def _sample(self, point, now):
        age = max(0., now - point.received)
        lead = min(age, 1.5) if self.predict else 0.
        correction = max(0., 1 - age / self.blend)
        return tuple(p + v * lead + c * correction
                     for p, v, c in zip(point.position, point.velocity, point.correction))

    def update(self, rows, *, stamp=None, smooth=True):
        """Rows are (stable ID, azimuth, elevation[, range]); stamps are seconds."""
        now = self.clock()
        at = now if stamp is None else stamp
        updated = {}
        for row in rows:
            key, az, el, *distance = row
            value = vector(az, el, distance[0] if distance else 1.)
            old = self.points.get(key)
            if old is not None and value == old.position and (stamp is None or at == old.stamp):
                updated[key] = old
                continue
            velocity = correction = (0., 0., 0.)
            if smooth and old is not None and 0 < at - old.stamp <= self.max_gap:
                if self.predict:
                    velocity = tuple((p - q) / (at - old.stamp) for p, q in zip(value, old.position))
                correction = tuple(p - q for p, q in zip(self._sample(old, now), value))
            updated[key] = MotionPoint(value, velocity, correction, at, now)
            if any(velocity) or any(correction):
                self.active_until = max(self.active_until, now + (1.5 if any(velocity) else self.blend))
        self.points = updated
        if not updated:
            self.active_until = 0.

    def sample(self, key, now=None):
        point = self.points.get(key)
        return direction(self._sample(point, self.clock() if now is None else now)) if point else None
