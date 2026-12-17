#!/usr/bin/env python3
"""Local 3D orbit viewer, virtual mounts and a read-only desktop status connection."""
import argparse
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import socket
from threading import Lock, Timer
from urllib.parse import unquote, urlsplit
import webbrowser

from astronomy import UTC, local_sidereal_degrees, observer_coordinates, parse_utc
from satellites import (CATALOG_GROUPS, DOWNLOAD_GROUPS, MAX_CACHE_BYTES, ORBIT_AGE_NOTICE,
                        UPDATE_INTERVAL, SatelliteCatalog, download_records, parse_catalog)
from mount_simulation import SimulationSessions, real_pointer
from viewer_sync import SyncReader
from sgp4.api import jday
from stellar_sky import stellar_sky
from viewer_aircraft import ViewerAircraft


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / 'visualizer'
EARTH_KM = 6378.137
ECCENTRICITY_SQUARED = 6.69437999014e-3
FRAME_SECONDS = 10
WINDOW_SECONDS = 600
MAX_BODY = 16_000_000


def ground_position(latitude, longitude, altitude_km=0):
    latitude, longitude = observer_coordinates(latitude, longitude)
    lat, lon = math.radians(latitude), math.radians(longitude)
    n = EARTH_KM / math.sqrt(1-ECCENTRICITY_SQUARED*math.sin(lat)**2)
    return ((n+altitude_km)*math.cos(lat)*math.cos(lon),
            (n+altitude_km)*math.cos(lat)*math.sin(lon),
            (n*(1-ECCENTRICITY_SQUARED)+altitude_km)*math.sin(lat))


def fixed_position(satellite, moment):
    """SGP4 TEME -> approximate Earth-fixed km, matching the desktop's GMST model."""
    jd, fraction = jday(moment.year, moment.month, moment.day, moment.hour, moment.minute,
                        moment.second+moment.microsecond/1e6)
    with satellite._model_lock:
        error, position, _ = satellite.model.sgp4(jd, fraction)
    if error or not all(math.isfinite(v) for v in position):
        raise ValueError('SGP4 could not propagate this orbit.')
    angle = math.radians(local_sidereal_degrees(moment, 0))
    c, s = math.cos(angle), math.sin(angle)
    x, y, z = position
    return c*x+s*y, -s*x+c*y, z


def elevation(vector, latitude, longitude):
    origin = ground_position(latitude, longitude)
    d = tuple(a-b for a, b in zip(vector, origin))
    lat, lon = math.radians(latitude), math.radians(longitude)
    up = (math.cos(lat)*math.cos(lon), math.cos(lat)*math.sin(lon), math.sin(lat))
    distance = math.hypot(*d)
    return math.degrees(math.asin(max(-1, min(1, sum(a*b for a, b in zip(d, up))/distance))))


def read_json(path):
    with Path(path).open('rb') as source:
        data = source.read(MAX_CACHE_BYTES+1)
    if len(data) > MAX_CACHE_BYTES:
        raise ValueError('Orbit file exceeds the catalog size limit.')
    return json.loads(data.decode('utf-8-sig'))


class OrbitStore:
    """Read desktop data; explicit downloads write only the visualizer's own cache."""
    def __init__(self, desktop_cache=None, cache=None, sample=None, clock=None):
        self.cache = Path(cache or ROOT / '.visualizer-orbits.json')
        self.desktop_cache = Path(desktop_cache or ROOT / '.satellites.json')
        self.viewer_views = {}
        self.viewer_selected = 'active'
        try:
            saved = read_json(self.cache)
            self.viewer_selected = saved.get('selected_group', saved.get('group', 'active'))
            self.viewer_views = saved.get('views', {saved.get('group', 'active'):saved})
        except (OSError, ValueError, AttributeError):
            pass
        if not isinstance(self.viewer_selected, str) or self.viewer_selected not in CATALOG_GROUPS:
            self.viewer_selected = 'active'
        self._reload_catalogs()
        self.group = self.desktop_catalog.group
        self.clock = clock or (lambda: datetime.now(UTC))
        self.records, self.models = [], {}
        self.source, self.downloaded, self.attempted = '', None, None
        self.lock = Lock()
        candidates = []
        for path, source in ((sample or ASSETS/'data/sample-orbits.json', 'Bundled CelesTrak snapshot'),
                             (self.desktop_cache, 'CelesTrak · desktop cache'),
                             (self.cache, 'CelesTrak · visualizer cache')):
            try:
                saved = read_json(path)
                if not isinstance(saved, dict):
                    raise ValueError('Expected an orbit cache object.')
                if 'views' in saved:
                    saved = saved['views'].get(saved.get('selected_group', 'active'), {})
                if 'groups' in saved:
                    # Honor the desktop's selected view, including imported/combined data.
                    saved = dict(records=self.desktop_catalog.records,
                                 downloaded=self.desktop_catalog.downloaded.isoformat() if self.desktop_catalog.downloaded else None,
                                 attempted=self.desktop_catalog.attempted.isoformat() if self.desktop_catalog.attempted else None)
                attempted = parse_utc(saved['attempted']) if saved.get('attempted') else None
                if attempted and (self.attempted is None or attempted > self.attempted):
                    self.attempted = attempted
                records = saved.get('records', [])
                if records:
                    models = parse_catalog(records)
                    downloaded = parse_utc(saved['downloaded']) if saved.get('downloaded') else None
                    candidates.append((downloaded or min(s.epoch for s in models.values()),
                                       records, models, source, downloaded, saved.get('group', 'active')))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
        if not candidates:
            raise ValueError('No usable orbit data. Restore visualizer/data/sample-orbits.json.')
        _, self.records, self.models, self.source, self.downloaded, fallback_group = max(
            candidates, key=lambda item:(item[0], len(item[2])))
        saved_view = self.desktop_catalog._entries.get(self.viewer_selected)
        if self.desktop_catalog.satellites:
            self._use_desktop(self.desktop_catalog.group)
        elif self.viewer_selected in self.viewer_views and saved_view is not None and saved_view.records:
            self._use_desktop(self.viewer_selected)
        else:
            self.group = fallback_group if fallback_group in CATALOG_GROUPS else 'active'

    def _use_desktop(self, group):
        self.desktop_catalog._activate(group)  # Read-only selection: never save the hardware app's preferences.
        self.group = group
        self.records, self.models = self.desktop_catalog.records, self.desktop_catalog.satellites
        self.downloaded, self.attempted = self.desktop_catalog.downloaded, self.desktop_catalog.attempted
        self.source = ('Visualizer cache · ' if group in self._local_groups else 'Servo catalog · ')+CATALOG_GROUPS[group]

    def _reload_catalogs(self):
        self.desktop_catalog = SatelliteCatalog(self.desktop_cache)
        self._local_groups = set()
        if not isinstance(self.viewer_views, dict):
            self.viewer_views = {}
        for group, saved in self.viewer_views.items():
            if group not in DOWNLOAD_GROUPS:
                continue
            try:
                entry = SatelliteCatalog._read_entry(saved)
                previous = self.desktop_catalog._entries.get(group)
                if entry.records and (previous is None or not previous.records or
                        (entry.downloaded is not None and (previous.downloaded is None or entry.downloaded >= previous.downloaded))):
                    self.desktop_catalog._entries[group] = entry
                    self._local_groups.add(group)
                elif previous is not None and entry.attempted is not None:
                    previous.attempted = max(previous.attempted or entry.attempted, entry.attempted)
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
        self.desktop_catalog._activate(self.desktop_catalog.group)

    def select(self, group):
        if group not in CATALOG_GROUPS:
            raise ValueError('Unknown satellite catalog.')
        with self.lock:
            self._reload_catalogs()
            self._use_desktop(group)
        return self.metadata()

    def metadata(self):
        with self.lock:
            epochs = sorted(s.epoch for s in self.models.values())
            now = self.clock()
            counts = dict(self.desktop_catalog.group_counts) if hasattr(self, 'desktop_catalog') else {}
            counts[self.group] = len(self.models)
            combined = len(self.desktop_catalog._combined().satellites) if hasattr(self, 'desktop_catalog') else 0
            return dict(source=self.source, count=len(self.models),
                        downloaded=self.downloaded.isoformat() if self.downloaded else None,
                        oldest_epoch=epochs[0].isoformat() if epochs else None, newest_epoch=epochs[-1].isoformat() if epochs else None,
                        default_time=now.isoformat(), live_available=bool(epochs),
                        group=self.group, catalogs=[dict(id=key, name=name, count=(combined if key == 'combined' else counts.get(key, 0)))
                                                    for key, name in CATALOG_GROUPS.items()],
                        source_url='https://celestrak.org/NORAD/elements/',
                        frame_seconds=FRAME_SECONDS, window_seconds=WINDOW_SECONDS)

    def _save(self):
        self.viewer_views[self.group] = dict(records=self.records, group=self.group,
                                            downloaded=self.downloaded.isoformat() if self.downloaded else None,
                                            attempted=self.attempted.isoformat() if self.attempted else None)
        data = dict(selected_group=self.group, views=self.viewer_views)
        temporary = self.cache.with_name(self.cache.name+'.tmp')
        temporary.write_text(json.dumps(data), encoding='utf-8')
        temporary.replace(self.cache)

    def update(self, download=download_records):
        # The lock also prevents simultaneous HTTP requests from bypassing the limit.
        with self.lock:
            if self.group not in DOWNLOAD_GROUPS:
                raise ValueError('Update or import this catalog in the servo app, then select it again here.')
            now = self.clock()
            if self.attempted and now-self.attempted < UPDATE_INTERVAL:
                remaining = math.ceil((UPDATE_INTERVAL-(now-self.attempted)).total_seconds()/60)
                raise ValueError(f'Orbit downloads are limited to once per two hours. Try again in {remaining} min.')
            self.attempted = now
            self._save()
            records = download(self.group)
            models = parse_catalog(records)
            self.records, self.models = records, models
            self.downloaded = now
            self.source = 'CelesTrak · '+CATALOG_GROUPS[self.group]
            self._save()
            self._reload_catalogs()
            self._use_desktop(self.group)
        return self.metadata()

    def frames(self, request):
        if not isinstance(request.get('time'), str):
            raise ValueError('Choose a UTC simulation time.')
        moment = parse_utc(request['time'])
        stations = request.get('stations', [])
        if not isinstance(stations, list) or not 1 <= len(stations) <= 8:
            raise ValueError('Use one to eight ground stations.')
        coordinates = [observer_coordinates(s['lat'], s['lon']) for s in stations]
        all_satellites = request.get('all_satellites', False)
        if type(all_satellites) is not bool:
            raise ValueError('All satellites must be true or false.')
        duration = request.get('window', WINDOW_SECONDS)
        if type(duration) is not int or duration not in (120, WINDOW_SECONDS):
            raise ValueError('Choose a 120 or 600 second sample window.')
        with self.lock:
            models = tuple(self.models.values())
            total = len(self.models)
        older_orbits = sum(abs(moment-sat.epoch) > ORBIT_AGE_NOTICE for sat in models)
        satellites, propagated = [], 0
        # Normally preload every object rising during the window; all mode also
        # retains below-horizon objects. The browser updates visibility and color.
        for satellite in sorted(models, key=lambda sat:sat.norad):
            try:
                vectors = [fixed_position(satellite, moment+timedelta(seconds=seconds))
                    for seconds in range(0, duration+1, FRAME_SECONDS)]
            except ValueError:
                continue
            propagated += 1
            if not all_satellites and not any(elevation(vector, lat, lon) >= 0 for vector in vectors for lat, lon in coordinates):
                continue
            satellites.append(dict(id=satellite.norad, name=satellite.name,
                                   epoch=satellite.epoch.isoformat(),
                                   positions=[tuple(round(v, 4) for v in vector) for vector in vectors]))
        if total and not propagated:
            raise ValueError('No valid orbits at this time. Refresh orbit data or use the recorded epoch.')
        return dict(start=moment.isoformat(), step=FRAME_SECONDS, duration=duration,
                    catalog_count=total, older_orbits=older_orbits, satellites=satellites, all_satellites=all_satellites)


class VisualizerServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def server_bind(self):
        # Windows SO_REUSEADDR can let two previews serve the same port at random.
        if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address, store, assets=ASSETS, sync=None, aircraft_feed=None, aircraft_clock=None):
        super().__init__(address, VisualizerHandler)
        self.store, self.assets = store, Path(assets).resolve()
        self.calculation_lock = Lock()
        self.sync_lock = Lock()
        self.sync = sync or SyncReader()
        self.shared = None
        self.simulations = SimulationSessions()
        self.aircraft = ViewerAircraft(ground_position, aircraft_feed, **({'clock': aircraft_clock} if aircraft_clock else {}))

    def servo(self):
        with self.sync_lock:
            state = self.sync.read()
            if not state['online']:
                return state, None
            try:
                models = self.sync.catalog(state)
                if self.shared is None or self.shared.revision != state['catalog_revision']:
                    shared = OrbitStore.__new__(OrbitStore)
                    shared.lock, shared.clock = Lock(), self.store.clock
                    shared.models, shared.records = models, self.sync.records
                    shared.revision = state['catalog_revision']
                    shared.group = state['catalog']['group']
                    shared.source = 'Servo app · '+state['catalog']['name']
                    shared.downloaded = parse_utc(state['catalog']['downloaded']) if state['catalog'].get('downloaded') else None
                    self.shared = shared
                return state, self.shared
            except (OSError, ValueError, KeyError, TypeError) as exc:
                return dict(online=False, error=str(exc) or 'Shared catalog unavailable.'), None

    def scene_store(self, data):
        if not data.get('sync'):
            return self.store, None
        state, store = self.servo()
        if store is None:
            raise ValueError(state['error'])
        return store, state


class VisualizerHandler(BaseHTTPRequestHandler):
    def reply(self, code, data, content_type='application/json; charset=utf-8', cache='no-cache'):
        data = json.dumps(data, allow_nan=False).encode('utf-8') if isinstance(data, (dict, list)) else data
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' blob:")
        try:
            self.end_headers()
            self.wfile.write(data)
        except ConnectionError:
            pass

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == '/api/bootstrap':
            self.reply(200, self.server.store.metadata())
            return
        if path == '/api/servo':
            state, store = self.server.servo()
            if store is not None:
                state = dict(state, metadata=store.metadata(), pointer=real_pointer(1, state))
            self.reply(200, state)
            return
        relative = path.lstrip('/') or 'index.html'
        file = (self.server.assets/relative).resolve()
        if (not file.is_relative_to(self.server.assets) or
                any(part.startswith('.') for part in Path(relative).parts) or not file.is_file()):
            self.reply(404, dict(error='Not found.'))
            return
        types = {'.html':'text/html', '.js':'text/javascript', '.mjs':'text/javascript',
                 '.css':'text/css', '.json':'application/json', '.geojson':'application/json',
                 '.svg':'image/svg+xml', '.txt':'text/plain', '.md':'text/plain'}
        if file.suffix not in types:
            self.reply(404, dict(error='Not found.'))
            return
        self.reply(200, file.read_bytes(), types[file.suffix]+'; charset=utf-8')

    def do_POST(self):
        origin = self.headers.get('Origin')
        if origin and origin != 'http://'+self.headers.get('Host', ''):
            self.reply(403, dict(error='Use the local visualizer tab.'))
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= MAX_BODY or self.headers.get_content_type() != 'application/json':
                raise ValueError('Expected a JSON request.')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('Expected a JSON object.')
            if self.path == '/api/frames':
                # Frame generation is read-only and must not delay mount heartbeats.
                store, state = self.server.scene_store(data)
                result = store.frames(data)
            elif self.path == '/api/aircraft':
                result = self.server.aircraft.snapshot(data)
            elif self.path == '/api/stars':
                if not isinstance(data.get('time'), str):
                    raise ValueError('Choose a UTC sky time.')
                result = stellar_sky(parse_utc(data['time']))
            elif self.path == '/api/mounts':
                with self.server.calculation_lock:
                    store, state = self.server.scene_store(data)
                    result = self.server.simulations.step(data, store.models,
                                                          state['catalog_revision'] if state else str(id(store.models)), state)
                    moment = parse_utc(result['time'])
                    targets = {p.get('target_id') for p in result['pointers']}
                    result['satellites'] = []
                    for norad in targets:
                        satellite = store.models.get(norad)
                        if satellite is None:
                            continue
                        try:
                            vector = fixed_position(satellite, moment)
                            result['satellites'].append(dict(id=norad, name=satellite.name, epoch=satellite.epoch.isoformat(), position=vector))
                        except ValueError:
                            continue
            elif self.path == '/api/catalog':
                result = self.server.store.select(data['group'])
            elif self.path == '/api/update':
                result = self.server.store.update(download=download_records)
            else:
                self.reply(404, dict(error='Not found.'))
                return
            self.reply(200, result)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            self.reply(400, dict(error=str(exc) or 'Invalid request.'))
        except OSError:
            self.reply(503, dict(error='Could not read or save the orbit cache.'))

    def log_message(self, *_):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    try:
        server = VisualizerServer(('127.0.0.1', args.port), OrbitStore())
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Could not start the visualizer: {exc}\n')
    url = f'http://127.0.0.1:{server.server_port}'
    print(f'Orbital Field visualizer: {url}\nSimulation only. Press Ctrl+C to stop.', flush=True)
    if not args.no_browser:
        Timer(.3, lambda:webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
