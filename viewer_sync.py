"""One-way, local desktop status for the 3D viewer. Never sends motor commands."""
from datetime import datetime
import json
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Thread
import time
from uuid import uuid4

from astronomy import UTC, parse_utc
from controller import ACCELERATION, CAL_ID, LIMITS, validate_target
from satellites import CATALOG_GROUPS, MAX_CACHE_BYTES, parse_catalog

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / '.pointer-state.json'
CATALOG_PATH = ROOT / '.pointer-catalog.json'
MAX_AGE_SECONDS = 3.0


def read_json(path, maximum=MAX_CACHE_BYTES):
    with Path(path).open('rb') as source:
        raw = source.read(maximum+1)
    if len(raw) > maximum:
        raise ValueError('Shared data exceeds its size limit.')
    return json.loads(raw.decode('utf-8-sig'))


def atomic_json(path, data):
    temporary = path.with_name(path.name+'.tmp')
    # Streaming also lets the GUI run between chunks of a large catalog.
    with temporary.open('w', encoding='utf-8') as output:
        json.dump(data, output, allow_nan=False)
    temporary.replace(path)


class SyncPublisher:
    """Serialize on a worker; the Tk/heartbeat thread only captures small values."""
    def __init__(self, state_path=None, catalog_path=None, clock=time.monotonic):
        self.state_path = Path(state_path or STATE_PATH)
        self.catalog_path = Path(catalog_path or CATALOG_PATH)
        self.clock, self.last_publish = clock, float('-inf')
        self.session = uuid4().hex
        self.queue = Queue(maxsize=1)
        self.closed = False
        self.error = ''
        self._catalog_key = None
        self._revision = 0
        self.thread = Thread(target=self._run, daemon=True, name='viewer-status')
        self.thread.start()

    def publish_app(self, app):
        if self.closed or self.clock()-self.last_publish < .2:
            return
        self.last_publish = self.clock()
        browser, controller, tracker = app.satellite_browser, app.controller, app.tracker
        catalog = browser.catalog
        observer = settings = None
        error = ''
        try:
            lat, lon, moment = app.star_browser.observer()
            observer = dict(lat=lat, lon=lon, time=moment.isoformat(), live=bool(app.star_browser.live.get()))
            alignment = app._sky_alignment()
            settings = dict(speed=validate_target(0, 0, app.speed.get())[2],
                            reference_azimuth=alignment.reference_azimuth, clockwise=alignment.clockwise,
                            gap_wait_seconds=browser.gap_seconds(), mode=browser.tracking_mode(),
                            selected=browser.selected, acceleration=ACCELERATION, limits=LIMITS, calibration=CAL_ID,
                            protocol=controller.protocol, laser_pin=controller.laser_pin)
        except (ValueError, TypeError) as exc:
            error = str(exc)
        state = controller.state
        pose = {name: getattr(state, name) for name in ('mode', 'pan', 'tilt', 'target_pan', 'target_tilt')} if state else None
        laser = {name:getattr(state, name) for name in ('laser_requested', 'laser_on', 'blank_on_slew', 'beam_mode')} if state else None
        if laser is not None:
            laser['laser_inhibited'] = getattr(state, 'laser_inhibited', False)
            laser['laser_duty'] = state.laser_duty
        target_id = tracker.target_id if tracker.active else (
            app._selected_satellite if app._target_mode == 'satellite' else None)
        snapshot = dict(session=self.session, published_at=datetime.now(UTC).isoformat(),
                        observer=observer, settings=settings, error=error,
                        device=dict(connected=controller.transport is not None, ready=controller.ready,
                                    demo=bool(app.demo.get()), pose=pose, laser=laser),
                        tracking=dict(active=tracker.active, target_id=target_id, phase=tracker.phase,
                                      status=tracker.status, gap_return=tracker.gap_plan.at.isoformat() if tracker.gap_plan else None),
                        catalog=dict(group=catalog.group, name=CATALOG_GROUPS[catalog.group], count=len(catalog.satellites),
                                     downloaded=catalog.downloaded.isoformat() if catalog.downloaded else None))
        if (tracker.active and getattr(app, '_tracking_source', 'satellite') == 'probe') or app._target_mode == 'probe':
            # Keep JPL IDs out of the viewer's Earth-orbit selection. The real
            # pointer still mirrors its reported angles and laser output.
            snapshot['tracking']['kind'] = 'probe'
            settings.update(mode='selected', selected=None)
        # Catalog lists are replaced, not edited, when a load/group changes.
        key = (catalog.group, id(catalog.records), browser._revision)
        self.submit(snapshot, key, catalog.records)

    def submit(self, snapshot, catalog_key, records):
        if self.closed:
            return
        try:
            self.queue.get_nowait()
        except Empty:
            pass
        try:
            self.queue.put_nowait((snapshot, catalog_key, records))
        except Full:
            pass

    def _run(self):
        while True:
            item = self.queue.get()
            if item is None:
                return
            snapshot, key, records = item
            try:
                if key != self._catalog_key:
                    revision = f'{self.session}:{self._revision+1}'
                    atomic_json(self.catalog_path, dict(revision=revision, records=records, **snapshot['catalog']))
                    self._catalog_key = key
                    self._revision += 1
                snapshot = dict(snapshot, catalog_revision=f'{self.session}:{self._revision}')
                atomic_json(self.state_path, snapshot)
                self.error = ''
            except (OSError, ValueError, TypeError) as exc:
                self.error = str(exc)

    def close(self):
        self.closed = True
        try:
            self.queue.get_nowait()
        except Empty:
            pass
        self.queue.put_nowait(None)
        self.thread.join(.5)
        if not self.thread.is_alive():
            try:
                if read_json(self.state_path, 64_000).get('session') == self.session:
                    self.state_path.unlink(missing_ok=True)
            except (OSError, ValueError, AttributeError):
                pass


class SyncReader:
    def __init__(self, state_path=None, catalog_path=None, clock=None):
        self.state_path = Path(state_path or STATE_PATH)
        self.catalog_path = Path(catalog_path or CATALOG_PATH)
        self.clock = clock or (lambda: datetime.now(UTC))
        self.revision, self.models, self.records = None, {}, []

    def read(self):
        try:
            state = read_json(self.state_path, 64_000)
            age = (self.clock()-parse_utc(state['published_at'])).total_seconds()
            if not -1 <= age <= MAX_AGE_SECONDS:
                return dict(online=False, error='Servo app offline. Waiting to reconnect.')
            if not state.get('observer') or not state.get('settings'):
                return dict(online=False, error=state.get('error') or 'Check location and settings in the servo app.')
            if state['settings']['calibration'] != CAL_ID:
                return dict(online=False, error='Servo calibration differs. Restart both programs from the same project.')
            return dict(state, online=True)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return dict(online=False, error='Open the servo app to connect.')

    def catalog(self, state):
        revision = state['catalog_revision']
        if revision != self.revision:
            data = read_json(self.catalog_path)
            if data['revision'] != revision:
                raise ValueError('Shared catalog is updating. Waiting for the servo app.')
            records = data['records']
            models = parse_catalog(records) if records else {}
            self.models, self.records, self.revision = models, records, revision
        return self.models
