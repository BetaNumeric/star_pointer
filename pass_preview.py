"""Sampled mount coverage and axis-rate checks for satellite pass previews.

These previews describe the supplied points; they cannot guarantee coverage
between orbital samples or account for mechanical position errors.
"""
from dataclasses import dataclass
import math

from sky_geometry import sky_to_mount


@dataclass(frozen=True)
class PreviewSegment:
    points: tuple
    reachable: bool
    reason: str = ""


@dataclass(frozen=True)
class PassPreview:
    segments: tuple
    reachable_windows: tuple
    reachable_samples: int
    total_samples: int

    @property
    def has_gaps(self):
        return any(not segment.reachable for segment in self.segments)

    @property
    def summary(self):
        if not self.total_samples:
            return "Pass coverage: no samples."
        if not self.has_gaps:
            return "Pass coverage: reachable at all preview samples."
        reasons = {segment.reason for segment in self.segments if not segment.reachable}
        reason = "servo/speed gaps" if len(reasons) > 1 else next(iter(reasons))
        count = len(self.reachable_windows)
        if not count:
            return f"Pass coverage: no reachable window at this sampling ({reason})."
        windows = "window" if count == 1 else "windows"
        return f"Pass coverage: {count} reachable {windows} · {reason} (sampled)."


def _midpoint(first, second):
    """Interpolate sky vectors, including a pass through the zenith.

    Interpolating azimuth directly would invent a missing-slice crossing when
    a pass changes azimuth by 180 degrees through straight overhead.
    """
    vectors = []
    for _, azimuth, elevation in (first, second):
        azimuth, elevation = math.radians(azimuth), math.radians(elevation)
        vectors.append((math.cos(elevation)*math.sin(azimuth),
                        math.cos(elevation)*math.cos(azimuth), math.sin(elevation)))
    x, y, z = (a+b for a, b in zip(*vectors))
    horizontal = math.hypot(x, y)
    azimuth = first[1] if horizontal < 1e-12 else math.degrees(math.atan2(x, y)) % 360
    elevation = math.degrees(math.atan2(z, horizontal))
    if horizontal < 1e-12 and z > 0:
        elevation = 90.0
    return azimuth, elevation


def analyze_pass(track, alignment, speed=None):
    """Split timed (datetime, azimuth, elevation) samples into mount windows.

    Segment endpoints and their spherical midpoint must all be reachable.
    Optional speed is a per-axis degrees/second limit. Windows are bounded by
    safe sampled edges; their times are deliberately not refined to a promise
    of exact mechanical entry/exit times.
    """
    if speed is not None:
        speed = float(speed)
        if not math.isfinite(speed) or speed <= 0:
            raise ValueError("Preview speed must be a finite positive number.")
    points = []
    for point in track:
        point = tuple(point)
        if not points or point != points[-1]:
            points.append(point)
    if not points:
        return PassPreview((), (), 0, 0)

    solutions = []
    preferred_pan = 0
    for _, azimuth, elevation in points:
        try:
            solution = sky_to_mount(azimuth, elevation, alignment, preferred_pan=preferred_pan)
            preferred_pan = solution[0]
        except (TypeError, ValueError):
            solution = None
        solutions.append(solution)

    if len(points) == 1:
        reachable = solutions[0] is not None
        return PassPreview((PreviewSegment(tuple(points), reachable, "" if reachable else "servo limit"),),
                           (), int(reachable), 1)

    segments, windows = [], []
    run, run_reason, window_start = [], None, None
    for index, (first, second) in enumerate(zip(points, points[1:])):
        before, after = solutions[index:index+2]
        reason = ""
        if before is None or after is None:
            reason = "servo limit"
        else:
            try:
                middle = sky_to_mount(*_midpoint(first, second), alignment, preferred_pan=before[0])
            except (TypeError, ValueError):
                reason = "servo limit"
            if not reason and speed is not None:
                try:
                    half_seconds = (second[0]-first[0]).total_seconds()/2
                    if half_seconds <= 0:
                        reason = "invalid sample times"
                    elif any(abs(b-a) > speed*half_seconds+1e-9
                             for start, finish in ((before, middle), (middle, after))
                             for a, b in zip(start, finish)):
                        reason = "speed limit"
                except (TypeError, AttributeError):
                    reason = "invalid sample times"
        if reason != run_reason:
            if run:
                segments.append(PreviewSegment(tuple(run), not run_reason, run_reason))
            run, run_reason = [first, second], reason
        else:
            run.append(second)
        if not reason:
            if window_start is None:
                window_start = first[0]
        elif window_start is not None:
            windows.append((window_start, first[0]))
            window_start = None
    if run:
        segments.append(PreviewSegment(tuple(run), not run_reason, run_reason))
    if window_start is not None:
        windows.append((window_start, points[-1][0]))
    return PassPreview(tuple(segments), tuple(windows), sum(s is not None for s in solutions), len(points))
