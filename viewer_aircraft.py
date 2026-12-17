"""Nonblocking, shared live-aircraft observations for the browser viewer."""
from collections import OrderedDict, deque
from datetime import datetime, timedelta
import math
from threading import Lock

from aircraft import AircraftFeed, MAX_AGE_SECONDS, TRAIL_SECONDS, ground_distance, horizontal
from astronomy import UTC, observer_coordinates, parse_utc


class ViewerAircraft:
    def __init__(self, position, feed=None, clock=lambda:datetime.now(UTC)):
        self.position, self.feed, self.clock = position, feed or AircraftFeed(), clock
        self.lock = Lock()
        self.contexts = OrderedDict()

    def snapshot(self, request):
        latitude, longitude = observer_coordinates(request.get('lat'), request.get('lon'))
        radius = request.get('radius_km', 100)
        if type(radius) not in (int, float) or not math.isfinite(radius) or not 10 <= radius <= 250:
            raise ValueError('Aircraft radius must be 10–250 km.')
        if not isinstance(request.get('time'), str):
            raise ValueError('Choose a current UTC time for live aircraft.')
        now = self.clock()
        if abs((parse_utc(request['time'])-now).total_seconds()) > MAX_AGE_SECONDS:
            raise ValueError('Aircraft require current time at 1× playback.')
        if type(request.get('retry', False)) is not bool:
            raise ValueError('Invalid aircraft retry option.')
        context = (latitude, longitude, radius)
        with self.lock:
            result = self.feed.poll()
            if result is not None and result.key in self.contexts:
                cached = self.contexts[result.key]
                cached['error'] = result.error
                if not result.error:
                    cached['rows'] = result.aircraft
                    for plane in result.aircraft:
                        path = cached['history'].setdefault(plane.icao, deque(maxlen=64))
                        if not path or plane.observed > path[-1][0]:
                            path.append((plane.observed, self.position(plane.latitude, plane.longitude, plane.altitude_km)))
            if context not in self.contexts:
                if len(self.contexts) >= 4:
                    self.contexts.popitem(last=False)
                self.contexts[context] = dict(rows=(), history={}, error='')
            self.contexts.move_to_end(context)
            cached = self.contexts[context]
            if request.get('retry'):
                self.feed.blocked = False
            self.feed.request(context, *context)
            cutoff = now-timedelta(seconds=TRAIL_SECONDS)
            for icao, path in list(cached['history'].items()):
                while path and path[0][0] < cutoff:
                    path.popleft()
                if not path:
                    del cached['history'][icao]
            planes = []
            for plane in cached['rows']:
                if not -5 <= (now-plane.observed).total_seconds() <= MAX_AGE_SECONDS:
                    continue
                if ground_distance(plane, latitude, longitude) > radius:
                    continue
                az, el, distance = horizontal(plane, latitude, longitude)
                planes.append(dict(id=plane.icao, name=plane.name, registration=plane.registration, kind=plane.kind,
                                   observed=plane.observed.isoformat(), altitude_km=plane.altitude_km,
                                   altitude_source=plane.altitude_source, speed_knots=plane.speed_knots,
                                   position=self.position(plane.latitude, plane.longitude, plane.altitude_km),
                                   az=az, el=el, range_km=distance,
                                   trail=[dict(time=t.isoformat(), position=p) for t, p in cached['history'].get(plane.icao, ())]))
            return dict(observer=dict(lat=latitude, lon=longitude), radius_km=radius, at=now.isoformat(), aircraft=planes,
                        pending=self.feed.pending, paused=self.feed.blocked, error=cached['error'],
                        retry_seconds=max(0, math.ceil(self.feed.next_request-self.feed.clock())),
                        source='ADSB.lol · ODbL 1.0')
