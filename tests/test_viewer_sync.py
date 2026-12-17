"""Read-only desktop publication, catalog identity and shared tracking behavior."""
from datetime import timedelta
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from tempfile import gettempdir
import time
from threading import Thread
from types import SimpleNamespace
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from astronomy import parse_utc
from controller import CAL_ID, Controller
from mount_simulation import MountSimulation, SimulationSessions
from orbit_visualizer import OrbitStore, VisualizerServer
from satellite_tracking import Tracker
from simulator import SimulatedTransport
from sky_geometry import Alignment
from viewer_sync import SyncPublisher, SyncReader, atomic_json, read_json

START = parse_utc('2019-12-09 20:42:00')
RECORDS = json.loads(Path(__file__).with_name('data').joinpath('satellite_omm.json').read_text())


def snapshot():
    return dict(session='desktop-session', catalog_revision='desktop-session:1', published_at=START.isoformat(),
                observer=dict(lat=53., lon=8., time=START.isoformat(), live=True), error='',
                settings=dict(speed=60, gap_wait_seconds=15, reference_azimuth=90, clockwise=False,
                              mode='nearest_distance', selected=None, calibration=CAL_ID),
                catalog=dict(group='imported', name='Imported orbit file', count=len(RECORDS), downloaded=None),
                device=dict(connected=True, ready=True, demo=True,
                            laser=dict(laser_requested=True, laser_on=False, blank_on_slew=True, beam_mode=2),
                            pose=dict(mode='MOVING', pan=12, tilt=34, target_pan=-20, target_tilt=50)),
                tracking=dict(active=True, target_id=12345, phase='repositioning', status='Across gap', gap_return=None))


class ViewerSyncTests(unittest.TestCase):
    def setUp(self):
        token = uuid4().hex
        self.state = Path(gettempdir())/f'pointer-sync-{token}-state.json'
        self.catalog = Path(gettempdir())/f'pointer-sync-{token}-catalog.json'
        def cleanup():
            for path in (self.state, self.catalog):
                path.unlink(missing_ok=True)
                path.with_name(path.name+'.tmp').unlink(missing_ok=True)
        self.addCleanup(cleanup)
        self.reader = SyncReader(self.state, self.catalog, clock=lambda:START)

    def write(self, state=None):
        data = state or snapshot()
        atomic_json(self.catalog, dict(revision=data['catalog_revision'], records=RECORDS))
        atomic_json(self.state, data)

    def test_same_imported_records_and_orbit_models_are_shared(self):
        self.write()
        state = self.reader.read()
        self.assertTrue(state['online'])
        models = self.reader.catalog(state)
        self.assertEqual(self.reader.records, RECORDS)
        self.assertEqual(set(models), {int(r['NORAD_CAT_ID']) for r in RECORDS})
        self.assertIs(self.reader.catalog(state), models)
        self.assertEqual(state['tracking']['phase'], 'repositioning')

    def test_missing_stale_invalid_and_wrong_calibration_are_offline(self):
        self.assertFalse(self.reader.read()['online'])
        for edit in ('stale', 'future', 'calibration', 'settings'):
            data = snapshot()
            if edit == 'stale': data['published_at'] = (START-timedelta(seconds=4)).isoformat()
            if edit == 'future': data['published_at'] = (START+timedelta(seconds=5)).isoformat()
            if edit == 'calibration': data['settings']['calibration'] = 'old'
            if edit == 'settings': data['settings'] = None
            self.write(data)
            with self.subTest(edit=edit): self.assertFalse(self.reader.read()['online'])
        self.state.write_text('{partial', encoding='utf-8')
        self.assertFalse(self.reader.read()['online'])

    def test_catalog_rollover_cannot_mix_old_status_with_new_elements(self):
        self.write()
        state = self.reader.read()
        atomic_json(self.catalog, dict(revision='new-session:2', records=RECORDS))
        with self.assertRaises(ValueError): self.reader.catalog(state)

    def test_worker_publishes_catalog_once_and_close_removes_own_live_status(self):
        publisher = SyncPublisher(self.state, self.catalog)
        self.addCleanup(publisher.close)
        data = snapshot()
        data['session'] = publisher.session
        publisher.submit(data, ('imported', 1), RECORDS)
        deadline = time.monotonic()+2
        while not self.state.exists() and time.monotonic() < deadline: time.sleep(.005)
        published = read_json(self.state)
        self.assertEqual(read_json(self.catalog)['revision'], published['catalog_revision'])
        before = self.catalog.stat().st_mtime_ns
        data['tracking']['phase'] = 'following'
        publisher.submit(data, ('imported', 1), RECORDS)
        while read_json(self.state)['tracking']['phase'] != 'following' and time.monotonic() < deadline: time.sleep(.005)
        self.assertEqual(self.catalog.stat().st_mtime_ns, before)
        publisher.close()
        self.assertFalse(self.state.exists())

    def test_http_sync_reports_authoritative_pose_catalog_and_disconnect(self):
        data = snapshot()
        data['tracking']['target_id'] = int(RECORDS[0]['NORAD_CAT_ID'])
        self.write(data)
        store = OrbitStore(desktop_cache=self.state.with_suffix('.missing'),
                           cache=self.state.with_suffix('.cache'), sample=self.catalog, clock=lambda:START)
        server = VisualizerServer(('127.0.0.1', 0), store, sync=self.reader)
        thread = Thread(target=server.serve_forever, daemon=True); thread.start()
        def query(path, body=None):
            connection = HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            try:
                connection.request('GET' if body is None else 'POST', path,
                                   body=json.dumps(body) if body is not None else None,
                                   headers={'Content-Type':'application/json'})
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally: connection.close()
        try:
            code, state = query('/api/servo')
            self.assertEqual(code, 200); self.assertTrue(state['online'])
            self.assertEqual(state['metadata']['group'], 'imported')
            self.assertEqual(state['metadata']['count'], len(self.reader.models))
            self.assertEqual(state['pointer']['pan'], 12)
            self.assertEqual(state['pointer']['phase'], 'repositioning')
            code, result = query('/api/mounts', request(session='httpbrowser', sync=True))
            self.assertEqual(code, 200)
            self.assertEqual(result['pointers'][0]['target_id'], data['tracking']['target_id'])
            self.assertEqual(result['satellites'][0]['id'], data['tracking']['target_id'])
            before = read_json(self.state)
            self.assertEqual(query('/api/move', dict(pan=80, tilt=80))[0], 404)
            self.assertEqual(read_json(self.state), before)
            self.reader.clock = lambda:START+timedelta(seconds=5)
            self.assertFalse(query('/api/servo')[1]['online'])
            self.assertEqual(query('/api/mounts', request(session='httpbrowser', sync=True))[0], 400)
        finally:
            server.shutdown(); server.server_close(); thread.join(2)


class Satellite:
    def __init__(self, norad, az=90, el=45, distance=500):
        self.norad, self.name, self.epoch = norad, f'SAT {norad}', START
        self.az, self.el, self.distance = az, el, distance

    def position(self, latitude, longitude, moment):
        seconds = (moment-START).total_seconds()
        return (self.az(seconds) if callable(self.az) else self.az,
                self.el(seconds) if callable(self.el) else self.el, self.distance)


def request(seconds=0, count=1, **changes):
    return dict(time=(START+timedelta(seconds=seconds)).isoformat(),
                stations=[dict(id=i+1, lat=53, lon=8) for i in range(count)], mode='ranked',
                speed=60, gap_wait_seconds=15, reference=dict(lat=53, lon=8), **changes)


class SharedMotionTests(unittest.TestCase):
    def test_distance_ranks_skip_unreachable_targets_and_are_distinct(self):
        models = {1:Satellite(1, el=7, distance=100), 2:Satellite(2, az=0), 3:Satellite(3, az=270, distance=600)}
        simulation = MountSimulation()
        result = simulation.step(request(count=3), models, 'catalog-1')
        self.assertEqual([p['target_id'] for p in result['pointers']], [2, 3, None])
        self.assertEqual(result['pointers'][0]['phase'], 'acquiring')
        self.assertEqual(result['pointers'][0]['tilt'], 0)
        self.assertEqual(abs(result['pointers'][0]['target_tilt']), 45)
        self.assertEqual(abs(result['pointers'][0]['target_pan']), 90)

    def test_virtual_mount_matches_desktop_controller_and_acceleration(self):
        models = {2:Satellite(2, az=120, el=30)}
        simulation = MountSimulation()
        result = simulation.step(request(), models, 'catalog-1')
        clock = SimpleNamespace(t=0.)
        controller = Controller(clock=lambda:clock.t)
        controller.connect(SimulatedTransport(clock=lambda:clock.t))
        for _ in range(3): controller.tick()
        controller.arm(0, 0); controller.tick()
        tracker = Tracker(controller, clock=lambda:clock.t)
        tracker.start('nearest_distance')
        def tick():
            moment = START+timedelta(seconds=clock.t)
            tracker.tick(satellites=models, positions=((models[2], 120, 30, 500),), positions_time=moment,
                         latitude=53, longitude=8, moment=moment, alignment=Alignment(), speed=60)
            controller.tick()
        tick()
        for step in range(1, 51):
            clock.t = step*.02; controller.tick()
            if step % 10 == 0:
                tick()
                result = simulation.step(request(clock.t), models, 'catalog-1')
                actual = result['pointers'][0]
                self.assertAlmostEqual(actual['pan'], controller.state.pan, places=3)
                self.assertAlmostEqual(actual['tilt'], controller.state.tilt, places=3)
                self.assertEqual(actual['target_id'], tracker.target_id)
        self.assertLessEqual(abs(simulation.mounts[1][0].transport.velocity[0]), 60)

    def test_short_gap_retains_target_and_prepositions_instead_of_handing_off(self):
        models = {1:Satellite(1, az=lambda t:90 if t < 4 else 270,
                              el=lambda t:7 if 3 <= t < 4 else 45),
                  2:Satellite(2, az=150, distance=600)}
        simulation = MountSimulation()
        saw_gap = False
        for step in range(27):
            result = simulation.step(request(step*.2, count=2), models, 'catalog-1')
            first, second = result['pointers']
            self.assertEqual(first['target_id'], 1)
            self.assertEqual(second['target_id'], 2)
            if first['phase'] in {'repositioning', 'gap_wait'}:
                saw_gap = True
                self.assertIsNotNone(first['gap_return'])
                self.assertEqual(first['target_tilt'], -45)
        self.assertTrue(saw_gap)
        self.assertIn(first['phase'], {'acquiring', 'following'})

    def test_synced_pointer_uses_reported_pose_even_when_it_is_far_from_target(self):
        simulation = MountSimulation()
        data = snapshot()
        result = simulation.step(request(count=2), {2:Satellite(2)}, 'catalog-1', data)
        first = result['pointers'][0]
        self.assertEqual((first['pan'], first['tilt'], first['target_id']), (12, 34, 12345))
        self.assertEqual(first['phase'], 'repositioning')
        self.assertTrue(first['laser_requested'])
        self.assertFalse(first['laser_on'])
        data['tracking']['active'] = False
        data['observer']['time'] = (START+timedelta(seconds=.2)).isoformat()
        result = simulation.step(request(.2, count=2), {2:Satellite(2)}, 'catalog-1', data)
        self.assertFalse(result['pointers'][1]['active'])
        data['device']['connected'] = False
        result = simulation.step(request(.2, count=2), {}, 'catalog-1', data)
        self.assertFalse(result['pointers'][0]['enabled'])

    def test_seeking_resets_only_virtual_movement_and_sessions_are_independent(self):
        sessions = SimulationSessions()
        models = {2:Satellite(2)}
        first = sessions.step(request(session='browserone'), models, 'catalog')
        sessions.step(request(.8, session='browserone'), models, 'catalog')
        other = sessions.step(request(.8, session='browsertwo'), models, 'catalog')
        self.assertEqual(first['pointers'][0]['tilt'], other['pointers'][0]['tilt'])
        reset = sessions.step(request(300, session='browserone'), models, 'catalog')
        self.assertEqual(reset['pointers'][0]['tilt'], 0)

    def test_invalid_settings_and_unbounded_station_lists_are_rejected(self):
        for change in (dict(speed=121), dict(gap_wait_seconds=float('nan')), dict(stations=[]), dict(mode='unknown')):
            data = request(); data.update(change)
            with self.subTest(change=change), self.assertRaises(ValueError): MountSimulation().step(data, {}, 'catalog')

    def test_pinned_and_held_targets_obey_the_viewer_elevation_limit(self):
        models = {1:Satellite(1, el=10), 2:Satellite(2, el=50, distance=600)}
        data = request(min_elevation=20)
        data['stations'][0]['pinned'] = 1
        simulation = MountSimulation()
        result = simulation.step(data, models, 'catalog')
        self.assertFalse(result['pointers'][0]['enabled'])
        models[1].el = 40
        data['time'] = (START+timedelta(seconds=.2)).isoformat()
        result = simulation.step(data, models, 'catalog')
        self.assertEqual(result['pointers'][0]['target_id'], 1)

    def test_virtual_lasers_blank_during_acquisition_and_follow_the_option(self):
        models = {1:Satellite(1, el=45)}
        simulation = MountSimulation()
        result = simulation.step(request(), models, 'catalog')
        self.assertTrue(result['pointers'][0]['enabled'])
        self.assertTrue(result['pointers'][0]['laser_requested'])
        self.assertFalse(result['pointers'][0]['laser_on'])
        result = simulation.step(request(.2, blank_on_slew=False), models, 'catalog')
        self.assertTrue(result['pointers'][0]['laser_on'])
        result = simulation.step(request(.4), models, 'catalog')
        self.assertFalse(result['pointers'][0]['laser_on'])
        for step in range(3, 12):
            result = simulation.step(request(step*.2), models, 'catalog')
        self.assertEqual(result['pointers'][0]['phase'], 'following')
        self.assertTrue(result['pointers'][0]['laser_on'])


if __name__ == '__main__': unittest.main()
