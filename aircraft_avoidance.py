"""Angular aircraft exclusion geometry and short commanded-mount lookahead."""
import math

from sky_geometry import mount_to_sky


def _dot(a, b):
    return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]


def _cross(a, b):
    return a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]


def sky_vector(azimuth, elevation):
    az, el = math.radians(azimuth or 0), math.radians(elevation)
    return math.cos(el)*math.sin(az), math.cos(el)*math.cos(az), math.sin(el)


def angular_distance(first, second):
    a, b = sky_vector(*first), sky_vector(*second)
    return math.degrees(math.atan2(math.hypot(*_cross(a, b)), _dot(a, b)))


def exclusion_boundary(azimuth, elevation, radius, steps=64):
    """A true angular-radius circle, independent of sky-map zoom or projection."""
    center = sky_vector(azimuth, elevation)
    az = math.radians(azimuth or 0)
    east = math.cos(az), -math.sin(az), 0.
    north = _cross(center, east)
    r = math.radians(radius)
    points = []
    for i in range(steps+1):
        angle = i*2*math.pi/steps
        point = tuple(c*math.cos(r)+(e*math.cos(angle)+n*math.sin(angle))*math.sin(r)
                      for c, e, n in zip(center, east, north))
        points.append((math.degrees(math.atan2(point[0], point[1])) % 360,
                       math.degrees(math.atan2(point[2], math.hypot(*point[:2])))))
    return tuple(points)


def visible_exclusion_boundary(azimuth, elevation, radius):
    """Clip the angular cap to the visible hemisphere, closing along the horizon."""
    points = exclusion_boundary(azimuth, elevation, radius)[:-1]
    if all(el >= 0 for az, el in points):
        return points
    if not any(el > 1e-9 for az, el in points):
        return ()
    start = next(i for i, point in enumerate(points) if point[1] >= 0 and points[i-1][1] < 0)
    visible = []
    for step in range(len(points)+1):
        a, b = points[(start+step-1) % len(points)], points[(start+step) % len(points)]
        if (a[1] < 0) != (b[1] < 0):
            va, vb = sky_vector(*a), sky_vector(*b)
            t = va[2]/(va[2]-vb[2])
            x, y = (va[i]+(vb[i]-va[i])*t for i in (0, 1))
            visible.append((math.degrees(math.atan2(x, y)) % 360, 0.))
        if b[1] >= 0:
            visible.append(b)
        else:
            break
    delta = (visible[0][0]-visible[-1][0]+180) % 360-180
    count = max(1, math.ceil(abs(delta)/2))
    end = visible[-1][0]
    visible.extend(((end+delta*i/count) % 360, 0.) for i in range(1, count+1))
    return tuple(visible)


def beam_directions(state, alignment, speed, destination=None, lookahead=.3):
    """Check the reported beam and up to 0.3 s of motion at the configured speed.

    Sampling in mount coordinates preserves the correct path through zenith.
    This is a host-side preview; the mount has no measured position feedback.
    """
    current = state.pan, state.tilt
    if destination is None:
        destination = (state.target_pan, state.target_tilt) if state.mode == 'MOVING' else current
    duration = min(lookahead, max(abs(b-a) for a, b in zip(current, destination))/speed)
    count = max(1, math.ceil(duration*speed/.5))
    rays = []
    for step in range(count+1):
        distance = duration*speed*step/count
        pose = tuple(a+math.copysign(min(abs(b-a), distance), b-a) for a, b in zip(current, destination))
        rays.append(mount_to_sky(*pose, alignment))
    return tuple(rays)


def blocking_aircraft(positions, rays, radius):
    vectors = tuple(sky_vector(*ray) for ray in rays)
    threshold = math.cos(math.radians(radius+1e-8))
    segments = []
    for a, b in zip(vectors, vectors[1:]):
        normal = _cross(a, b)
        length = math.hypot(*normal)
        if length > 1e-12:
            segments.append((a, b, tuple(v/length for v in normal)))
    for plane, az, el, distance in positions:
        if el+radius >= 0:
            point = sky_vector(az, el)
            if any(_dot(point, v) >= threshold for v in vectors):
                return plane
            for a, b, n in segments:
                offset = _dot(point, n)
                if 1-offset*offset < threshold*threshold:
                    continue
                q = tuple(p-offset*v for p, v in zip(point, n))
                if _dot(_cross(a, q), n) >= -1e-12 and _dot(_cross(q, b), n) >= -1e-12:
                    return plane
    return None
