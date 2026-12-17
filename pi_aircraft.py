"""Share one aircraft feed between the phone map and the Pi's beam interlock."""
import time

from aircraft import AircraftFeed, MAX_AGE_SECONDS, ground_distance, horizontal
from aircraft_prediction import projected_aircraft


class PiAircraft:
    def __init__(self, feed=None):
        self.feed = feed if feed is not None else AircraftFeed()
        self.context, self.at = None, None
        self.rows, self.contacts, self.positions = (), (), ()
        self.error = ''
        self.view_until = 0.
        self.snapshot = {}

    def view(self):
        self.view_until = time.monotonic() + 16
        return self.snapshot

    def update(self, context, guard_active=False, *, demo=False):
        if self.context != context:
            self.context, self.at = context, None
            self.rows, self.contacts, self.positions = (), (), ()
            self.error = ''
        result = self.feed.poll()
        if result is not None and result.key == context:
            self.error = result.error
            if not self.error:
                lat, lon, radius = context
                self.rows = tuple(plane for plane in result.aircraft if ground_distance(plane, lat, lon) <= radius)
                self.positions = tuple((plane, *horizontal(plane, lat, lon)) for plane in self.rows)
                self.at = result.at
                self.contacts = tuple(dict(id=plane.icao, name=plane.name, lat=plane.latitude,
                                           lon=plane.longitude, height=plane.altitude_km,
                                           speed=plane.speed_knots, track=plane.track_degrees,
                                           climb=plane.vertical_rate_fpm, observed=plane.observed.timestamp()*1000)
                                      for plane in self.rows)
        if not demo and (guard_active or time.monotonic() < self.view_until):
            self.feed.request(context, *context)
        self.snapshot = dict(observer=context, at=self.at.timestamp()*1000 if self.at else None,
                             aircraft=self.contacts, pending=self.feed.pending, paused=self.feed.blocked,
                             error=self.error or ('Aircraft feed disabled in demo.' if demo and not self.at else ''))

    def guard_positions(self, now):
        if self.error or now is None or self.at is None or not -5 <= (now-self.at).total_seconds() <= 15:
            raise ValueError('Waiting for fresh aircraft data')
        lat, lon, _ = self.context
        estimates = []
        for plane in self.rows:
            age = (now-plane.observed).total_seconds()
            if not -5 <= age <= MAX_AGE_SECONDS:
                raise ValueError('Aircraft reports are stale')
            predicted = projected_aircraft(plane, max(0, age))
            if predicted is not None:
                estimates.append((plane, *horizontal(predicted, lat, lon)))
        return (*self.positions, *estimates)
