"""Convert a level, orthogonal pan/tilt mount to geographic sky directions.

Azimuth increases clockwise from north (east=90 degrees). Elevation is zero
at the horizon and 90 at the zenith. Alignment must be measured on the mount;
servo calibration alone does not establish a geographic heading.
"""
from dataclasses import dataclass
import math

from controller import LIMITS


_TOLERANCE = 1e-9


def _number(value, name):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number.")
    return value


def _azimuth(value, name="Azimuth"):
    value = _number(value, name)
    if not 0 <= value <= 360:
        raise ValueError(f"{name} must be between 0° and 360°.")
    return value % 360


@dataclass(frozen=True)
class Alignment:
    """Heading of positive P3 at P1=0, and the direction of increasing P1."""
    reference_azimuth: float = 90.0
    clockwise: bool = False

    def __post_init__(self):
        object.__setattr__(self, "reference_azimuth",
                           _azimuth(self.reference_azimuth, "Reference azimuth"))
        if not isinstance(self.clockwise, bool):
            raise ValueError("Pan rotation must be clockwise or counterclockwise.")


class UnreachableDirection(ValueError):
    """A valid sky direction has no solution inside the servo operating limits."""


def _check_alignment(alignment):
    if not isinstance(alignment, Alignment):
        raise ValueError("Supply a valid mount alignment.")


def _bounded(value, axis):
    """Allow only roundoff at a limit, never clamp an unreachable command."""
    lo, hi = LIMITS[axis]
    if value < lo - _TOLERANCE or value > hi + _TOLERANCE:
        return None
    return max(lo, min(hi, value))


def mount_to_sky(pan, tilt, alignment):
    """Return (azimuth, elevation); azimuth is None at the zenith.

    Inputs are centre-relative servo angles within the operating limits.
    """
    _check_alignment(alignment)
    pan = _bounded(_number(pan, "Pan"), 0)
    tilt = _bounded(_number(tilt, "Tilt"), 1)
    if pan is None or tilt is None:
        raise ValueError("Mount angles are outside the servo operating limits.")
    elevation = 90 - abs(tilt)
    if tilt == 0:
        return None, 90.0
    sign = 1 if alignment.clockwise else -1
    azimuth = (alignment.reference_azimuth + sign*pan + (180 if tilt < 0 else 0)) % 360
    return azimuth, elevation


def sky_to_mount(azimuth, elevation, alignment, preferred_pan=0.0):
    """Return a reachable (pan, tilt), or raise UnreachableDirection.

    Both tilt signs are considered. At the zenith, azimuth has no physical
    meaning: keep the preferred pan, bounded by the operating limits.
    """
    _check_alignment(alignment)
    azimuth = _azimuth(azimuth)
    elevation = _number(elevation, "Elevation")
    if not 0 <= elevation <= 90:
        raise ValueError("Elevation must be between 0° and 90°.")
    preferred_pan = _number(preferred_pan, "Preferred pan")
    if elevation == 90:
        return max(LIMITS[0][0], min(LIMITS[0][1], preferred_pan)), 0.0

    sign = 1 if alignment.clockwise else -1
    candidates = []
    minimum_elevations = []
    for offset, tilt in ((0, 90-elevation), (180, elevation-90)):
        delta = (azimuth - alignment.reference_azimuth - offset + 180) % 360 - 180
        for turn in (-360, 0, 360):
            pan = _bounded(sign*delta + turn, 0)
            if pan is None:
                continue
            minimum_elevations.append(90 - (LIMITS[1][1] if offset == 0 else -LIMITS[1][0]))
            bounded_tilt = _bounded(tilt, 1)
            if bounded_tilt is not None:
                candidates.append((pan, bounded_tilt))
    if candidates:
        return min(candidates, key=lambda angles: (abs(angles[0]-preferred_pan),
                                                  abs(angles[1]), angles[0], angles[1]))
    if minimum_elevations:
        floor = min(minimum_elevations)
        raise UnreachableDirection(
            f"Elevation is too low in this direction. Minimum reachable elevation here is {floor:g}°.")
    raise UnreachableDirection(
        "This azimuth lies in a missing pan slice. Choose another direction or physically realign the base.")


def is_reachable(azimuth, elevation, alignment):
    """Test valid sky coordinates; invalid input still raises ValueError."""
    try:
        sky_to_mount(azimuth, elevation, alignment)
    except UnreachableDirection:
        return False
    return True


def coverage_sectors(alignment):
    """Return (start azimuth, clockwise span, minimum elevation) sectors.

    Each sector extends from its minimum elevation towards the zenith.
    A start plus span may cross 360°. The zenith is reachable independently
    of the angular slices and should be drawn as a single reachable point.
    """
    _check_alignment(alignment)
    sign = 1 if alignment.clockwise else -1
    ends = [sign*value for value in LIMITS[0]]
    start, span = min(ends), max(ends)-min(ends)
    return tuple(((alignment.reference_azimuth + offset + start) % 360,
                  span, 90-maximum_tilt)
                 for offset, maximum_tilt in ((0, LIMITS[1][1]), (180, -LIMITS[1][0])))
