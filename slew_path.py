"""Preview a commanded servo slew using the firmware's motion profile."""
from dataclasses import dataclass

from controller import validate_target
from simulator import advance_axis
from sky_geometry import mount_to_sky


@dataclass(frozen=True)
class SlewPath:
    seconds: float
    points: tuple


def plan_slew(start, target, speed, alignment):
    """Estimated sky path from reported pose, assuming zero initial velocity.

    Each axis follows the acceleration/braking model at20ms intervals. These
    are commanded positions, not measurements of the physical beam.
    """
    position = list(validate_target(*start, speed)[:2])
    target = tuple(validate_target(*target, speed)[:2])
    speed = float(speed)
    velocity = [0., 0.]
    points = [mount_to_sky(*position, alignment)]
    ticks = 0
    while tuple(position) != target:
        for axis in (0, 1):
            position[axis], velocity[axis] = advance_axis(position[axis], target[axis], velocity[axis], speed, axis)
        ticks += 1
        if ticks % 5 == 0 or tuple(position) == target:
            points.append(mount_to_sky(*position, alignment))
        if ticks > 30_000:
            raise ValueError("Slew could not settle within the planning window.")
    stride = max(1, (len(points)+118)//119)
    sampled = points[::stride]
    if sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return SlewPath(ticks*.02, tuple(sampled))
