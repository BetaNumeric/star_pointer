"""Short constant-motion aircraft estimates for display, using reported ground track."""
from dataclasses import replace
import math

from aircraft import MAX_AGE_SECONDS, horizontal


def projected_aircraft(plane, seconds):
    """Continue the reported ground track/speed on a spherical Earth.

    Keep the reported vertical rate if available, otherwise hold altitude.
    The original observation and its timestamp are retained as provenance.
    """
    if plane.speed_knots is None or plane.track_degrees is None or plane.speed_knots <= 0:
        return None
    lat, lon, bearing = map(math.radians, (plane.latitude, plane.longitude, plane.track_degrees))
    angle = plane.speed_knots * 1.852 / 3600 * seconds / 6371
    next_lat = math.asin(max(-1, min(1, math.sin(lat)*math.cos(angle)
                                   + math.cos(lat)*math.sin(angle)*math.cos(bearing))))
    next_lon = lon + math.atan2(math.sin(bearing)*math.sin(angle)*math.cos(lat),
                                math.cos(angle)-math.sin(lat)*math.sin(next_lat))
    altitude = plane.altitude_km + (plane.vertical_rate_fpm or 0)*.0003048*seconds/60
    return replace(plane, latitude=math.degrees(next_lat),
                   longitude=(math.degrees(next_lon)+180) % 360-180, altitude_km=altitude)


def prediction_path(plane, latitude, longitude, now, seconds):
    """Observer-relative samples ending `seconds` from now, accounting for report age."""
    if not math.isfinite(seconds) or not 5 <= seconds <= 300:
        raise ValueError('Prediction time must be 5–300 seconds.')
    age = (now-plane.observed).total_seconds()
    if not -5 <= age <= MAX_AGE_SECONDS or plane.track_degrees is None or not plane.speed_knots:
        return ()
    elapsed = max(0., age)+seconds
    steps = min(32, max(2, math.ceil(elapsed/5)))
    points = []
    for step in range(steps+1):
        estimate = projected_aircraft(plane, elapsed*step/steps)
        if estimate is None:
            return ()
        points.append(horizontal(estimate, latitude, longitude))
    return tuple(points)
