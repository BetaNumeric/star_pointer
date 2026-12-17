"""Live ADS-B observations and observer-relative geometry; no motor control."""
from dataclasses import dataclass
from collections import deque
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
import json
import math
from queue import Empty, SimpleQueue
import re
from threading import Thread
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from astronomy import UTC, observer_coordinates


SOURCE = 'https://www.adsb.lol/'
REFRESH_SECONDS = 10
MAX_AGE_SECONDS = 30
MAX_RESPONSE_BYTES = 2_000_000
TRAIL_SECONDS = 300
TRAIL_GAP_SECONDS = 30


class AircraftHistory:
    """Five minutes of observed sky positions for the current observer only."""
    def __init__(self):
        self.tracks = {}

    def clear(self):
        self.tracks.clear()

    def update(self, positions, now):
        for aircraft, az, el, distance in positions:
            points = self.tracks.setdefault(aircraft.icao, deque(maxlen=64))
            if not points or aircraft.observed > points[-1][0]:
                points.append((aircraft.observed, az, el))
        cutoff = now-timedelta(seconds=TRAIL_SECONDS)
        for icao, points in list(self.tracks.items()):
            while points and points[0][0] < cutoff:
                points.popleft()
            if not points:
                del self.tracks[icao]

    def paths(self, positions):
        # Contacts with stale/missing current positions have no visible trail.
        return {plane.icao:tuple(self.tracks[plane.icao]) for plane, *_ in positions
                if plane.icao in self.tracks}


@dataclass(frozen=True)
class Aircraft:
    icao: str
    callsign: str
    registration: str
    kind: str
    latitude: float
    longitude: float
    altitude_km: float
    altitude_source: str
    observed: object
    speed_knots: object = None
    track_degrees: object = None
    vertical_rate_fpm: object = None

    @property
    def name(self):
        return self.callsign or self.registration or self.icao.upper()


def _number(value, low, high):
    try:
        value = float(value)
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid aircraft field.') from exc
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError('Invalid aircraft field.')
    return value


def _text(value, length=32):
    return ''.join(c for c in str(value or '') if c.isprintable()).strip()[:length]


def _optional_number(value, low, high):
    try:
        return _number(value, low, high)
    except (ValueError, OverflowError):
        return None


def parse_aircraft(payload):
    """ADSB.lol v2 uses milliseconds; readsb-compatible seconds also accepted."""
    if not isinstance(payload, dict):
        raise ValueError('Invalid aircraft response.')
    stamp = _number(payload.get('now'), 0, 10**14)
    if stamp > 10**11:
        stamp /= 1000
    moment = datetime.fromtimestamp(stamp, UTC)
    rows = payload.get('ac')
    if not isinstance(rows, list) or len(rows) > 5000:
        raise ValueError('Invalid aircraft list.')
    result = {}
    for row in rows:
        try:
            if not isinstance(row, dict) or row.get('alt_baro') == 'ground' or row.get('on_ground') is True:
                continue
            icao = str(row['hex']).lower()
            if not re.fullmatch(r'~?[0-9a-f]{6}', icao):
                continue
            lat, lon = observer_coordinates(row['lat'], row['lon'])
            age = _number(row['seen_pos'], 0, MAX_AGE_SECONDS)
            source, raw_altitude = 'GNSS', row.get('alt_geom')
            if raw_altitude is None:
                source, raw_altitude = 'barometric (approx.)', row.get('alt_baro')
            altitude = _number(raw_altitude, -2000, 100000)*.0003048
            speed = _optional_number(row.get('gs'), 0, 2000)
            track = _optional_number(row.get('track'), 0, 360)
            rate = _optional_number(row.get('geom_rate'), -20000, 20000)
            if rate is None:
                rate = _optional_number(row.get('baro_rate'), -20000, 20000)
            aircraft = Aircraft(icao, _text(row.get('flight')), _text(row.get('r')), _text(row.get('t')),
                                lat, lon, altitude, source, moment-timedelta(seconds=age), speed,
                                track % 360 if track is not None else None, rate)
            if icao not in result or aircraft.observed > result[icao].observed:
                result[icao] = aircraft
        except (ValueError, TypeError, KeyError, OverflowError):
            continue
    return tuple(result.values()), moment


def horizontal(aircraft, latitude, longitude):
    """WGS84 ECEF -> ENU azimuth/elevation/range; observer at ellipsoid zero."""
    latitude, longitude = observer_coordinates(latitude, longitude)
    def ecef(lat, lon, altitude):
        lat, lon = math.radians(lat), math.radians(lon)
        slat, clat = math.sin(lat), math.cos(lat)
        n = 6378.137/math.sqrt(1-6.69437999014e-3*slat*slat)
        return ((n+altitude)*clat*math.cos(lon), (n+altitude)*clat*math.sin(lon),
                (n*(1-6.69437999014e-3)+altitude)*slat)
    xyz = ecef(aircraft.latitude, aircraft.longitude, aircraft.altitude_km)
    origin = ecef(latitude, longitude, 0)
    x, y, z = (a-b for a, b in zip(xyz, origin))
    lat, lon = math.radians(latitude), math.radians(longitude)
    east = -math.sin(lon)*x+math.cos(lon)*y
    north = -math.sin(lat)*math.cos(lon)*x-math.sin(lat)*math.sin(lon)*y+math.cos(lat)*z
    up = math.cos(lat)*math.cos(lon)*x+math.cos(lat)*math.sin(lon)*y+math.sin(lat)*z
    return (math.degrees(math.atan2(east, north)) % 360,
            math.degrees(math.atan2(up, math.hypot(east, north))), math.hypot(x, y, z))


def ground_distance(aircraft, latitude, longitude):
    a, b = math.radians(latitude), math.radians(aircraft.latitude)
    dlat, dlon = b-a, math.radians(aircraft.longitude-longitude)
    h = math.sin(dlat/2)**2+math.cos(a)*math.cos(b)*math.sin(dlon/2)**2
    return 12742*math.asin(min(1, math.sqrt(max(0, h))))


class FeedError(ValueError):
    def __init__(self, message, retry_after=60, stop_auto=False):
        super().__init__(message)
        self.retry_after, self.stop_auto = retry_after, stop_auto


def download_aircraft(latitude, longitude, radius_km):
    latitude, longitude = observer_coordinates(latitude, longitude)
    radius_km = _number(radius_km, 10, 250)
    nautical_miles = math.ceil(radius_km/1.852)
    url = f'https://api.adsb.lol/v2/point/{latitude:.6f}/{longitude:.6f}/{nautical_miles}'
    request = Request(url, headers={'User-Agent': 'StarPointer/1.0 (aircraft display; adsb.lol attribution in app)'})
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read(MAX_RESPONSE_BYTES+1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise FeedError('Aircraft response exceeded 2 MB.', stop_auto=True)
        return parse_aircraft(json.loads(raw.decode('utf-8')))
    except HTTPError as exc:
        retry = 60
        header = (exc.headers or {}).get('Retry-After', '60')
        try:
            retry = max(REFRESH_SECONDS, _number(header, 0, math.inf))
        except ValueError:
            try:
                retry = max(REFRESH_SECONDS, (parsedate_to_datetime(header)-datetime.now(UTC)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
        exc.close()
        raise FeedError(f'Aircraft feed returned HTTP {exc.code}.', retry,
                        stop_auto=400 <= exc.code < 500 and exc.code != 429) from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise FeedError('Aircraft feed unavailable; retrying after a pause.') from exc


@dataclass(frozen=True)
class AircraftResult:
    key: object
    aircraft: tuple = ()
    at: object = None
    error: str = ''
    retry_after: float = 0
    stop_auto: bool = False


class AircraftFeed:
    def __init__(self, download=download_aircraft, clock=time.monotonic):
        self.download, self.clock = download, clock
        self.pending, self.blocked = False, False
        self.next_request = 0.
        self.results = SimpleQueue()

    def request(self, key, latitude, longitude, radius_km):
        if self.pending or self.blocked or self.clock() < self.next_request:
            return False
        self.pending = True
        self.next_request = self.clock()+REFRESH_SECONDS
        Thread(target=self._load, args=(key, latitude, longitude, radius_km), daemon=True).start()
        return True

    def _load(self, key, latitude, longitude, radius):
        try:
            rows, at = self.download(latitude, longitude, radius)
            result = AircraftResult(key, rows, at)
        except Exception as exc:
            result = AircraftResult(key, error=str(exc), retry_after=getattr(exc, 'retry_after', 60),
                                    stop_auto=getattr(exc, 'stop_auto', False))
        self.results.put(result)

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return None
        self.pending = False
        self.blocked = result.stop_auto
        if result.error:
            self.next_request = max(self.next_request, self.clock()+result.retry_after)
        return result
