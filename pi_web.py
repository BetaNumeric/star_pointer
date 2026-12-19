"""Serve the local controller and its authenticated command interface."""
from datetime import datetime
from gzip import compress
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
import time
from urllib.parse import parse_qs, urlsplit

from astronomy import UTC
from reentries import ReentryReports
from stellar_sky import stellar_sky


ROOT = Path(__file__).resolve().parent
CONTROLLER_VERSION = '1.5.8'
ORBIT_FIELDS = ('NORAD_CAT_ID', 'OBJECT_NAME', 'EPOCH', 'MEAN_MOTION', 'ECCENTRICITY', 'INCLINATION',
                'RA_OF_ASC_NODE', 'ARG_OF_PERICENTER', 'MEAN_ANOMALY', 'MEAN_MOTION_DOT', 'MEAN_MOTION_DDOT', 'BSTAR')
ASSETS = {
    '/': ('phone_controller/index.html', 'text/html'),
    '/index.html': ('phone_controller/index.html', 'text/html'),
    '/controller.css': ('phone_controller/controller.css', 'text/css'),
    '/controller.js': ('phone_controller/controller.js', 'text/javascript'),
    '/compass.css': ('phone_controller/compass.css', 'text/css'),
    '/compass.mjs': ('phone_controller/compass.mjs', 'text/javascript'),
    '/meteosat.mjs': ('phone_controller/meteosat.mjs', 'text/javascript'),
    '/reentries.mjs': ('phone_controller/reentries.mjs', 'text/javascript'),
    '/sky.mjs': ('phone_controller/sky.mjs', 'text/javascript'),
    '/mount-path.mjs': ('phone_controller/mount-path.mjs', 'text/javascript'),
    '/manual-pad.mjs': ('phone_controller/manual-pad.mjs', 'text/javascript'),
    '/orbits.mjs': ('phone_controller/orbits.mjs', 'text/javascript'),
    '/orbit-worker.mjs': ('phone_controller/orbit-worker.mjs', 'text/javascript'),
    '/aircraft-layer.mjs': ('phone_controller/aircraft-layer.mjs', 'text/javascript'),
    '/satellite.min.js': ('phone_controller/vendor/satellite.min.js', 'text/javascript'),
    '/visualizer/model.mjs': ('visualizer/model.mjs', 'text/javascript'),
    '/visualizer/stars.mjs': ('visualizer/stars.mjs', 'text/javascript'),
    '/manifest.json': ('phone_controller/manifest.json', 'application/manifest+json'),
    '/service-worker.js': ('phone_controller/service-worker.js', 'text/javascript'),
    '/starter.css': ('pwa-starter/styles.css', 'text/css'),
    '/icons/app-192.png': ('pwa-starter/icons/app-192.png', 'image/png'),
    '/icons/app-512.png': ('pwa-starter/icons/app-512.png', 'image/png'),
}


class PhoneServer(ThreadingHTTPServer):
    def __init__(self, address, handler):
        self.clients = BoundedSemaphore(6)
        super().__init__(address, handler)

    def process_request(self, request, address):
        if not self.clients.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            request.settimeout(4)
            super().process_request(request, address)
        except BaseException:
            self.clients.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.clients.release()


def serve(host, port, pointer, key):
    authorized = f'Bearer {key}'.encode('ascii')
    assets = {url: ((ROOT / name).read_bytes(), content_type) for url, (name, content_type) in ASSETS.items()}
    for path in ('/', '/index.html', '/service-worker.js'):
        content, kind = assets[path]
        assets[path] = content.replace(b'__CONTROLLER_VERSION__', CONTROLLER_VERSION.encode('ascii')), kind
    assets['/sky-stars.json'] = (json.dumps(stellar_sky(datetime.now(UTC).replace(microsecond=0)), separators=(',', ':')).encode(),
                                 'application/json')
    orbit_lock = Lock()
    orbit_payload = (None, b'[]', b'')
    reentries = ReentryReports(pointer.settings_file.with_name('.reentries.json'))

    def encoded_orbits(version, records):
        nonlocal orbit_payload
        with orbit_lock:
            if orbit_payload[0] != version:
                # Give the serial loop time during a full catalog's first transfer.
                chunks = []
                for start in range(0, len(records), 256):
                    block = json.dumps([{k: row[k] for k in ORBIT_FIELDS} for row in records[start:start+256]],
                                       allow_nan=False, separators=(',', ':'))
                    chunks.append(block[1:-1].encode())
                    time.sleep(.001)
                payload = b'[' + b','.join(chunks) + b']'
                orbit_payload = version, payload, compress(payload, compresslevel=1, mtime=0)
            return orbit_payload[1:]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_bytes(self, status, payload, content_type, encoding=None):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Controller-Version', CONTROLLER_VERSION)
            if encoding:
                self.send_header('Content-Encoding', encoding)
                self.send_header('Vary', 'Accept-Encoding')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                             "connect-src 'self' https://view.eumetsat.int/geoserver/msg_rss/wms; img-src 'self' blob:")
            self.end_headers()
            self.wfile.write(payload)

        def send_json(self, status, payload):
            self.send_bytes(status, json.dumps(payload, allow_nan=False).encode(), 'application/json')

        def authenticated(self):
            supplied = self.headers.get('Authorization', '').encode('latin-1')
            if compare_digest(supplied, authorized):
                return True
            self.send_json(401, {'error': 'Enter the controller key.'})
            return False

        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            if path == '/api/status':
                if self.authenticated():
                    self.send_json(200, pointer.status)
            elif path == '/api/orbits':
                if self.authenticated():
                    version, records = pointer.orbit_view
                    requested = parse_qs(url.query).get('version', [version])[0]
                    if requested != version:
                        self.send_json(409, {'error': 'Satellite catalog changed. Retrying.'})
                        return
                    plain, zipped = encoded_orbits(version, records)
                    accepts_gzip = any(item.strip() == 'gzip' for item in self.headers.get('Accept-Encoding', '').split(','))
                    self.send_bytes(200, zipped if accepts_gzip else plain, 'application/json',
                                    'gzip' if accepts_gzip else None)
            elif path == '/api/aircraft':
                if self.authenticated():
                    self.send_json(200, pointer.aircraft.view())
            elif path == '/api/reentries':
                if self.authenticated():
                    self.send_json(200, reentries.view())
            elif path == '/api/reentries/ghost':
                if self.authenticated():
                    self.ghost_orbit(parse_qs(url.query).get('id', [''])[0])
            elif path in assets:
                self.send_bytes(200, *assets[path])
            else:
                self.send_json(404, {'error': 'Page not found.'})

        def ghost_orbit(self, value):
            if not value.isascii() or not value.isdigit() or len(value) > 9:
                self.send_json(400, {'error': 'Choose a cataloged object.'})
                return
            try:
                result = reentries.ghost(int(value), pointer.catalog.saved_orbit)
            except LookupError as exc:
                self.send_json(404, {'error': str(exc)})
            except RuntimeError as exc:
                self.send_json(503, {'error': str(exc)})
            except (OSError, ValueError):
                self.send_json(502, {'error': 'CelesTrak last-orbit data unavailable.'})
            else:
                self.send_json(200, result)

        def do_POST(self):
            if self.path != '/api/command':
                self.send_json(404, {'error': 'Page not found.'})
                return
            if not self.authenticated():
                return
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 2048 or self.headers.get_content_type() != 'application/json':
                    raise ValueError('Expected a small JSON command.')
                command = json.loads(self.rfile.read(length))
                if not isinstance(command, dict) or not isinstance(command.get('action'), str):
                    raise ValueError('Command is missing.')
                data = command.get('data', {})
                if not isinstance(data, dict):
                    raise ValueError('Invalid command data.')
                self.send_json(200, pointer.dispatch(command['action'], data))
            except (ValueError, UnicodeError) as exc:
                self.send_json(400, {'error': str(exc)})

    server = PhoneServer((host, port), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server
