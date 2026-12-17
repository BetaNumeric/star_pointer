"""NASA/JPL Horizons observer ephemerides for deep-space pointing.

Tables contain airless apparent azimuth/elevation and observer range. Never
extrapolate them or treat spacecraft IDs as Earth-orbit/NORAD catalog entries.
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
from queue import Empty, SimpleQueue
import re
from threading import Event, Lock, Thread
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from astronomy import UTC, observer_coordinates, parse_utc
from sky_motion import vector, direction

PROBES = {
    -31: 'Voyager 1',
    -32: 'Voyager 2',
    -98: 'New Horizons',
    -170: 'James Webb',
    -28: 'JUICE',
    -159: 'Europa Clipper',
}
AU_KM = 149_597_870.7
LIGHT_KM_S = 299_792.458
CACHE_PATH = Path(__file__).with_name('.deep-space.json')
MAX_BYTES = 4_000_000
_API_LOCK = Lock()  # JPL asks clients to submit one request at a time.
_MONTHS = {name: i+1 for i, name in enumerate('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split())}


def _utc(moment):
    if not isinstance(moment, datetime) or moment.tzinfo is None:
        raise ValueError('Supply a UTC observing time.')
    return moment.astimezone(UTC)


def _calendar(text):
    match = re.fullmatch(r'\s*(\d{4})-([A-Za-z]{3})-(\d{2}) (\d{2}):(\d{2}):(\d{2})\s*', text)
    if match is None or match[2] not in _MONTHS:
        raise ValueError('Unrecognized Horizons time format.')
    return datetime(int(match[1]), _MONTHS[match[2]], *(int(match[i]) for i in range(3, 7)), tzinfo=UTC)


@dataclass(frozen=True)
class Probe:
    horizons_id: int
    latitude: float
    longitude: float
    start: datetime
    samples: tuple  # One-minute (azimuth degrees, elevation degrees, range km).
    downloaded: datetime

    def __post_init__(self):
        if self.horizons_id not in PROBES:
            raise ValueError('Unknown deep-space target.')
        observer_coordinates(self.latitude, self.longitude)
        _utc(self.start); _utc(self.downloaded)
        if not 2 <= len(self.samples) <= 3000:
            raise ValueError('Invalid Horizons table size.')
        for row in self.samples:
            if (len(row) != 3 or not all(math.isfinite(v) for v in row) or
                    not 0 <= row[0] <= 360 or not -90 <= row[1] <= 90 or row[2] <= 0):
                raise ValueError('Invalid Horizons coordinates.')

    @property
    def name(self):
        return PROBES[self.horizons_id]

    @property
    def norad(self):
        # Adapter for Tracker's stable target-ID interface; these are JPL IDs.
        return self.horizons_id

    @property
    def end(self):
        return self.start + timedelta(minutes=len(self.samples)-1)

    def position(self, latitude, longitude, moment):
        lat, lon = observer_coordinates(latitude, longitude)
        if abs(lat-self.latitude) > 1e-8 or abs(lon-self.longitude) > 1e-8:
            raise ValueError('Load deep-space data for this location.')
        offset = (_utc(moment)-self.start).total_seconds()/60
        if not 0 <= offset <= len(self.samples)-1:
            raise ValueError('Load deep-space data for this date; the cached table has ended.')
        i = min(int(offset), len(self.samples)-2)
        fraction = offset-i
        a, b = self.samples[i:i+2]
        # Interpolate unit directions, not azimuths, across north and the zenith.
        v, w = vector(*a[:2]), vector(*b[:2])
        az, el, _ = direction(tuple(x+(y-x)*fraction for x, y in zip(v, w)))
        return az, el, a[2]+(b[2]-a[2])*fraction

    def saved(self):
        return dict(id=self.horizons_id, lat=self.latitude, lon=self.longitude,
                    start=self.start.isoformat(), samples=self.samples, downloaded=self.downloaded.isoformat())


def parse_ephemeris(payload, target, latitude, longitude, downloaded=None):
    if payload.get('error'):
        raise ValueError(str(payload['error'])[:200])
    text = payload.get('result', '')
    if not isinstance(text, str) or '$$SOE' not in text or '$$EOE' not in text:
        raise ValueError('JPL has no ephemeris for this probe and date.')
    if not re.search(r'Target body name:.*\('+str(target)+r'\)', text):
        raise ValueError('JPL returned a different target.')
    header, table = text.split('$$SOE', 1)
    headings = next((line for line in reversed(header.splitlines()) if 'Date__' in line and ',' in line), None)
    if headings is None:
        raise ValueError('Missing Horizons column headings.')
    names = [v.strip().casefold() for v in next(csv.reader([headings]))]
    try:
        azi = next(i for i, name in enumerate(names) if name.startswith('azi'))
        elev = next(i for i, name in enumerate(names) if name.startswith('elev'))
        delta = names.index('delta')
        samples, times = [], []
        for row in csv.reader(table.split('$$EOE', 1)[0].strip().splitlines()):
            times.append(_calendar(row[0]))
            samples.append((float(row[azi]), float(row[elev]), float(row[delta])*AU_KM))
        if not times or any(t != times[0]+timedelta(minutes=i) for i, t in enumerate(times)):
            raise ValueError('Horizons table must contain uninterrupted one-minute samples.')
        return Probe(target, latitude, longitude, times[0], tuple(samples), downloaded or datetime.now(UTC))
    except (StopIteration, IndexError, TypeError) as exc:
        raise ValueError('Incomplete Horizons observer table.') from exc


def download_ephemeris(target, latitude, longitude, start):
    if target not in PROBES:
        raise ValueError('Unknown deep-space target.')
    lat, lon = observer_coordinates(latitude, longitude)
    start = _utc(start)
    params = dict(format='json', COMMAND=f"'{target}'", MAKE_EPHEM="'YES'", OBJ_DATA="'NO'",
                  EPHEM_TYPE="'OBSERVER'", CENTER="'coord@399'", COORD_TYPE="'GEODETIC'",
                  SITE_COORD=f"'{lon:.9f},{lat:.9f},0'", START_TIME=f"'{start:%Y-%m-%d %H:%M}'",
                  STOP_TIME=f"'{start+timedelta(days=2):%Y-%m-%d %H:%M}'", STEP_SIZE="'1 m'",
                  QUANTITIES="'4,20'", CSV_FORMAT="'YES'", TIME_DIGITS="'SECONDS'",
                  APPARENT="'AIRLESS'", EXTRA_PREC="'YES'")
    request = Request('https://ssd.jpl.nasa.gov/api/horizons.api?'+urlencode(params),
                      headers={'User-Agent': 'StarPointer/1.0'})
    with _API_LOCK, urlopen(request, timeout=20) as response:
        data = response.read(MAX_BYTES+1)
    if len(data) > MAX_BYTES:
        raise ValueError('JPL response exceeds the table size limit.')
    return json.loads(data)


def load_cache(path):
    try:
        with Path(path).open('rb') as source:
            data = source.read(MAX_BYTES+1)
        if len(data) > MAX_BYTES:
            return {}
        saved = json.loads(data)
        if saved['version'] != 1:
            return {}
        probes = {}
        for row in saved['probes']:
            probe = Probe(row['id'], row['lat'], row['lon'], parse_utc(row['start']),
                          tuple(tuple(v) for v in row['samples']), parse_utc(row['downloaded']))
            probes[probe.horizons_id] = probe
        return probes
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


class ProbeLoader:
    """One background request at a time; canceled/old results never touch Tk."""
    def __init__(self, path=CACHE_PATH, download=download_ephemeris):
        self.path, self.download = Path(path), download
        self.results = SimpleQueue()
        self.pending = False
        self.cancel = Event()

    def request(self, key, latitude, longitude, moment, *, online=False):
        if self.pending:
            return False
        moment = _utc(moment)
        self.pending = True; self.cancel = Event()
        Thread(target=self._run, args=(key, latitude, longitude, moment, online, self.cancel), daemon=True).start()
        return True

    def _run(self, key, latitude, longitude, moment, online, cancel):
        models, errors, changed = load_cache(self.path), [], False
        start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        for target, name in PROBES.items():
            if cancel.is_set():
                break
            probe = models.get(target)
            usable = False
            if probe:
                try:
                    probe.position(latitude, longitude, moment+timedelta(seconds=2))
                    usable = True
                except ValueError:
                    pass
            if not online or usable and datetime.now(UTC)-probe.downloaded < timedelta(hours=1):
                continue
            try:
                probe = parse_ephemeris(self.download(target, latitude, longitude, start), target, latitude, longitude)
                # Check the requested instant, not merely the presence of any table.
                probe.position(latitude, longitude, moment+timedelta(seconds=2))
                models[target], changed = probe, True
            except (OSError, ValueError, TypeError, KeyError) as exc:
                errors.append(f'{name}: {exc}')
        if changed and not cancel.is_set():
            try:
                temporary = self.path.with_name(self.path.name+'.tmp')
                temporary.write_text(json.dumps(dict(version=1, probes=[p.saved() for p in models.values()]), allow_nan=False), encoding='utf-8')
                temporary.replace(self.path)
            except OSError:
                errors.append('Could not save the deep-space cache.')
        self.results.put((key, models, errors, cancel.is_set()))

    def poll(self):
        try:
            result = self.results.get_nowait()
        except Empty:
            return None
        self.pending = False
        return result

    def close(self):
        self.cancel.set()


def distance_text(km):
    au = f'{km/AU_KM:.4f}' if km < AU_KM else f'{km/AU_KM:.2f}'
    distance = (f'{km/1e9:.2f} billion km' if km >= 1e9 else
                f'{km/1e6:.2f} million km' if km >= 1e6 else f'{km:,.0f} km')
    return f'{au} AU · {distance}'


def light_time_text(km):
    seconds = km/LIGHT_KM_S
    if seconds < 60:
        return f'{seconds:.1f} s'
    if seconds < 3600:
        return f'{int(seconds//60)} min {int(seconds%60):02} s'
    return f'{int(seconds//3600)} h {int(seconds%3600//60):02} min'
