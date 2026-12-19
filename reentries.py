"""Cache reported decays and optional Space-Track re-entry predictions."""
import csv
from datetime import date, datetime, timedelta, timezone
import gzip
from http.cookiejar import CookieJar
import io
import json
from threading import Lock, Thread
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen

from satellites import parse_catalog


UTC = timezone.utc
SATCAT = 'https://celestrak.org/pub/satcat.csv'
LAST_ORBIT = 'https://celestrak.org/NORAD/elements/gp-last.php'
SPACE_TRACK = 'https://www.space-track.org'
INTERVALS = {'recent': 24 * 3600, 'predicted': 3600}
MAX_SATCAT_BYTES = 16_000_000
MAX_TIP_BYTES = 2_000_000


def _read(response, limit):
    if response.headers.get('Content-Encoding', '').lower() == 'gzip':
        with gzip.GzipFile(fileobj=response) as decoded:
            data = decoded.read(limit + 1)
    else:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Re-entry feed exceeds its expected size.')
    return data


def recent_decays(data, today):
    cutoff = (today - timedelta(days=60)).isoformat()
    reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
    required = {'NORAD_CAT_ID', 'OBJECT_NAME', 'OBJECT_TYPE', 'DECAY_DATE'}
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError('Unexpected SATCAT fields.')
    rows = []
    for row in reader:
        decay = (row['DECAY_DATE'] or '').strip()
        if not cutoff <= decay[:10] <= today.isoformat():
            continue
        try:
            day = date.fromisoformat(decay[:10])
            norad = int(row['NORAD_CAT_ID'])
        except (ValueError, TypeError):
            continue
        rows.append(dict(id=norad, name=row['OBJECT_NAME'], kind=row['OBJECT_TYPE'], date=day.isoformat()))
    return sorted(rows, key=lambda row: (row['date'], row['id']), reverse=True)


def _utc(value):
    moment = datetime.fromisoformat(value)
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def tip_predictions(data, previous, now):
    if not isinstance(data, list):
        raise ValueError('Unexpected Space-Track response.')
    rows = {row['id']: row for row in previous}
    for record in data:
        try:
            norad = int(record['NORAD_CAT_ID'])
            issued = _utc(record['MSG_EPOCH'])
            estimate = _utc(record['DECAY_EPOCH'])
            window = int(record['WINDOW'])
            if not 0 <= window <= 30 * 24 * 60:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        if norad in rows and issued.isoformat() < rows[norad]['issued']:
            continue
        rows[norad] = dict(id=norad, issued=issued.isoformat(), estimate=estimate.isoformat(),
                           until=(estimate + timedelta(minutes=window)).isoformat(), window=window)
    return sorted((row for row in rows.values() if row['until'] >= now.isoformat()), key=lambda row: row['estimate'])


def _satcat(previous, now):
    headers = {'Accept-Encoding': 'gzip', 'User-Agent': 'Star Pointer'}
    if previous.get('modified'):
        headers['If-Modified-Since'] = previous['modified']
    try:
        with urlopen(Request(SATCAT, headers=headers), timeout=20) as response:
            return dict(rows=recent_decays(_read(response, MAX_SATCAT_BYTES), now.date()),
                        modified=response.headers.get('Last-Modified'))
    except HTTPError as error:
        if error.code == 304:
            return dict(rows=previous['rows'], modified=previous['modified'])
        raise


def _spacetrack(previous, now, credentials):
    login = urlencode({'identity': credentials['identity'], 'password': credentials['password']}).encode()
    session = build_opener(HTTPCookieProcessor(CookieJar()))
    with session.open(Request(SPACE_TRACK + '/ajaxauth/login', data=login), timeout=12) as response:
        response.read(4096)
    checked = previous.get('checked')
    since = (_utc(checked) - timedelta(minutes=5) if checked else now - timedelta(days=2))
    after = quote('>' + since.strftime('%Y-%m-%d %H:%M:%S'))
    url = f'{SPACE_TRACK}/basicspacedata/query/class/tip/INSERT_EPOCH/{after}/format/json'
    with session.open(url, timeout=12) as response:
        data = json.loads(_read(response, MAX_TIP_BYTES))
    return dict(rows=tip_predictions(data, previous.get('rows', []), now))


def _last_orbit(norad, decay_date):
    url = f'{LAST_ORBIT}?CATNR={norad}&FORMAT=CSV'
    request = Request(url, headers={'Accept-Encoding': 'gzip', 'User-Agent': 'Star Pointer'})
    with urlopen(request, timeout=12) as response:
        rows = list(csv.DictReader(io.StringIO(_read(response, 16_384).decode('utf-8-sig'))))
    if not rows:
        return None
    try:
        models = parse_catalog(rows)
        orbit = models[norad]
        if orbit.epoch.date().isoformat() > decay_date:
            return None
        record = max((row for row in rows if int(row['NORAD_CAT_ID']) == norad), key=lambda row: _utc(row['EPOCH']))
        return dict(record, EPOCH=orbit.epoch.replace(tzinfo=None).isoformat(), OBJECT_NAME=orbit.name)
    except (KeyError, ValueError, TypeError):
        return None


class ReentryReports:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.ghost_lock = Lock()
        self.loading = False
        self.cache = {}
        self.credentials = {}
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.cache = {name: saved[name] for name in (*INTERVALS, 'ghosts') if isinstance(saved.get(name), dict)}
        except (OSError, ValueError, AttributeError):
            pass
        try:
            options = json.loads(path.with_name('.space-track.json').read_text(encoding='utf-8'))
            if all(isinstance(options.get(field), str) and options[field] for field in ('identity', 'password')):
                self.credentials = options
        except (OSError, ValueError, AttributeError):
            pass

    def view(self):
        with self.lock:
            now = datetime.now(UTC)
            due = []
            if not self.loading:
                for source, interval in INTERVALS.items():
                    if source == 'predicted' and not self.credentials:
                        continue
                    previous = self.cache.get(source, {})
                    if time.time() >= previous.get('retry', 0):
                        due.append(source)
                if due:
                    self.loading = True
                    Thread(target=self._refresh, args=(due, now), daemon=True).start()
            feeds = {name: {key: value for key, value in self.cache.get(name, {}).items()
                            if key in ('rows', 'checked', 'error')} for name in INTERVALS}
            return dict(loading=self.loading, forecast_configured=bool(self.credentials), **feeds)

    def ghost(self, norad, saved_orbit=None):
        with self.lock:
            report = next((row for row in self.cache.get('recent', {}).get('rows', []) if row['id'] == norad), None)
            if report is None:
                raise LookupError('Choose an object from the reported decays list.')
            key = str(norad)
            cached = self.cache.get('ghosts', {}).get(key)
            if cached and cached['date'] == report['date'] and cached['record']:
                return cached
        if saved_orbit is not None:
            saved = saved_orbit(norad, report['date'])
            if saved is not None:
                return dict(record=saved, date=report['date'], name=report['name'], from_cache=True)
        if cached and cached['date'] == report['date']:
            return cached
        if not self.ghost_lock.acquire(blocking=False):
            raise RuntimeError('Another ghost orbit is loading. Try again shortly.')
        try:
            record = _last_orbit(norad, report['date'])
            result = dict(record=record, date=report['date'], name=report['name'])
            with self.lock:
                self.cache.setdefault('ghosts', {})[key] = result
                self._save()
            return result
        finally:
            self.ghost_lock.release()

    def _save(self):
        temporary = self.path.with_suffix('.json.tmp')
        try:
            temporary.write_text(json.dumps(self.cache), encoding='utf-8')
            temporary.replace(self.path)
        except OSError:
            pass  # Keep the new data available in memory.

    def _refresh(self, due, now):
        try:
            for name in due:
                previous = self.cache.get(name, {})
                retry = time.time() + INTERVALS[name]
                try:
                    result = (_satcat(previous, now) if name == 'recent' else _spacetrack(previous, now, self.credentials))
                    snapshot = dict(**result, checked=now.isoformat(), retry=retry)
                except (OSError, ValueError) as error:
                    # Preserve the last successful data and respect each service's retrieval interval.
                    message = f'HTTP {error.code}' if isinstance(error, HTTPError) else 'Update unavailable'
                    snapshot = dict(previous, error=message, retry=retry)
                with self.lock:
                    self.cache[name] = snapshot
                    if name == 'recent' and 'error' not in snapshot:
                        dates = {str(row['id']): row['date'] for row in snapshot['rows']}
                        self.cache['ghosts'] = {key: value for key, value in self.cache.get('ghosts', {}).items()
                                                if dates.get(key) == value['date']}
                    self._save()
        finally:
            with self.lock:
                self.loading = False
