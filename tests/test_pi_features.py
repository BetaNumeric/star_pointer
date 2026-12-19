import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from queue import SimpleQueue
from tempfile import gettempdir
from threading import Event
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from aircraft import Aircraft, AircraftResult
from astronomy import UTC
from controller import PROTOCOL, State
from pi_controller import PhoneClock, PointerService, startup_follow_allowed
from satellite_characteristics import SatelliteCharacteristics
from satellite_positions import PositionSnapshot, PositionWorker
from satellites import SatelliteCatalog, import_records, parse_catalog


FIXTURE = Path(__file__).with_name('data') / 'satellite_sample.tle'


class PiFeatureTests(unittest.TestCase):
    def setUp(self):
        path = Path(gettempdir()) / f'star-pointer-pi-test-{uuid4().hex}'
        records = import_records(FIXTURE)
        cache, settings = path.with_suffix('.orbits.json'), path.with_suffix('.settings.json')
        for file in (cache, settings):
            self.addCleanup(file.unlink, missing_ok=True)
        cache.write_text(json.dumps({'version': 2, 'selected_group': 'stations',
                                     'groups': {'active': {'records': records}, 'visual': {'records': records},
                                                'stations': {'records': records[:1]}}}))
        self.clock = PhoneClock(trusted=True)
        self.pointer = PointerService(SatelliteCatalog(cache, defer_models=True), settings, 'demo', True, self.clock)

    def test_mobile_catalog_switch_keeps_saved_sets_and_boot_choice(self):
        pointer = self.pointer
        self.assertEqual(pointer.catalog.group, 'active')
        pointer.command('catalog', {'group': 'stations'})
        loaded = PointerService(SatelliteCatalog(pointer.catalog.path), pointer.settings_file, 'demo', True, self.clock)
        self.assertEqual(loaded.catalog.group, 'stations')
        self.assertEqual(len(loaded.catalog.satellites), 1)
        self.assertTrue(loaded.catalog.group_counts['visual'])
        loaded.tracker.active = True
        with self.assertRaisesRegex(ValueError, 'stop motion'):
            loaded.command('catalog', {'group': 'visual'})

    def test_filters_share_the_same_subset_for_map_and_tracking(self):
        p = self.pointer
        matching, excluded = tuple(p.catalog.satellites)[:2]
        p.characteristics.updated = '2026-12-17'
        p.characteristics.records = {
            matching: {'known_purpose': True, 'missions': ['weather'], 'ended': True},
            excluded: {'known_purpose': True, 'missions': ['weather']},
        }
        version = p.orbit_view[0]
        p.command('orbit-filters', {'mission_filter': 'weather', 'operational_filter': 'ended'})
        p.publish()
        self.assertNotEqual(p.orbit_view[0], version)
        self.assertEqual(p.status['orbit_count'], 1)
        self.assertEqual(tuple(p.satellites), (matching,))
        self.assertEqual([int(row['NORAD_CAT_ID']) for row in p.orbit_view[1]], [matching])
        self.assertEqual(len(p.catalog.satellites), p.status['orbit_total'])
        p.controller.ready = True
        p.controller.state = State('OFF', 0, 0, 0, 0, 1500, 1470, 'NONE')
        with self.assertRaisesRegex(ValueError, 'matches'):
            p.command('start', {'mode': 'selected', 'norad': excluded})
        p.positions.request = Mock()
        p.sample_catalog(self.clock.now(), 10)
        self.assertEqual([sat.norad for sat in p.positions.request.call_args.args[1]], [matching])
        p.command('start', {'mode': 'selected', 'norad': matching})
        with self.assertRaisesRegex(ValueError, 'Stop motion'):
            p.command('orbit-filters', {'mission_filter': 'all'})

    def test_reported_mission_and_documented_status_are_independent(self):
        metadata = SatelliteCharacteristics()
        self.assertTrue(metadata.matches(25338, 'weather', 'decommissioned'))
        self.assertFalse(metadata.matches(25338, 'navigation', 'decommissioned'))
        self.assertTrue(metadata.matches(1002, 'communications', 'zombie'))
        self.assertTrue(metadata.matches(7530, 'communications', 'zombie'))
        self.assertFalse(metadata.matches(7530, 'all', 'decommissioned'))
        self.assertFalse(metadata.matches(7530, 'unknown', 'all'))
        self.assertTrue(metadata.matches(123456789, 'unknown', 'all'))

    def test_combined_mission_filter_matches_each_category_and_respects_status(self):
        metadata = self.pointer.characteristics
        metadata.updated = '2026-12-17'
        metadata.records = {
            1: {'known_purpose': True, 'missions': ['observation'], 'ended': True},
            2: {'known_purpose': True, 'missions': ['surveillance']},
            3: {'known_purpose': False, 'missions': []},
            4: {'known_purpose': True, 'missions': ['weather']},
        }
        mission = 'observation-surveillance-unknown'
        self.pointer.command('orbit-filters', {'mission_filter': mission})
        self.assertEqual(self.pointer.settings['mission_filter'], mission)
        self.assertEqual([norad for norad in range(1, 6) if metadata.matches(norad, mission, 'all')], [1, 2, 3, 5])
        self.assertEqual([norad for norad in range(1, 6) if metadata.matches(norad, mission, 'ended')], [1])

    def test_only_first_service_start_in_a_boot_can_follow_automatically(self):
        marker = self.pointer.settings_file.with_suffix('.started')
        self.addCleanup(marker.unlink, missing_ok=True)
        self.assertTrue(startup_follow_allowed(marker))
        self.assertFalse(startup_follow_allowed(marker))

    def test_refresh_downloads_during_tracking_and_applies_while_waiting(self):
        p = self.pointer
        p.demo = False
        p.tracker.active, p.tracker.phase = True, 'following'
        p.catalog.request = Mock()
        p.catalog.poll = Mock(return_value=True)
        p.sample_catalog = Mock()
        now = self.clock.now()
        p.update_orbits(now)
        p.catalog.request.assert_called_once_with(automatic=True)
        p.catalog.poll.assert_not_called()
        p.controller.ready = True
        p.controller.state = State('HOLD', 0, 0, 0, 0, 1500, 1470, 'NONE')
        p.tracker.phase = 'waiting'
        p.update_orbits(now)
        p.catalog.poll.assert_called_once()
        self.assertTrue(p.tracker.active)
        self.assertEqual(p.revision, 1)

    def test_status_uses_target_element_epoch_for_age(self):
        p = self.pointer
        target = next(iter(p.catalog.satellites.values()))
        p.tracker.target_id = target.norad
        p.clock.now = lambda: target.epoch + timedelta(days=4, hours=12)
        p.publish()
        self.assertEqual(p.status['target_element_age_days'], 4.5)

    def test_watchdog_stop_preserves_reason_after_uno_disables(self):
        pointer = self.pointer
        c = pointer.controller
        c.ready, c.transport = True, Mock()
        c.state = State('PAUSED', 0, 0, 0, 0, 1500, 1470, 'TIMEOUT')
        c.disable = Mock()
        pointer.tracker.active = True
        with self.assertLogs('pi_controller', level='INFO') as captured:
            pointer.update_motion(self.clock.now())
        c.disable.assert_called_once()
        c.state = replace(c.state, mode='OFF', reason='NONE')
        pointer.publish()
        self.assertIn('Uno paused (TIMEOUT)', pointer.status['message'])
        self.assertTrue(any('reason=TIMEOUT' in line for line in captured.output))

    def test_auto_reconnect_rearms_dark_at_previous_pose_and_stop_cancels(self):
        p = self.pointer
        c = p.controller
        p.settings['auto_reconnect'] = True
        p.tracker.active = True
        p.follow_mode = 'selected'
        p.selected = next(iter(p.catalog.satellites))
        c.ready, c.has_pose = True, True
        c.state = State('PAUSED', 27, -16, 27, -16, 1700, 1300, 'TIMEOUT')
        c.disable, c.arm, c.laser = Mock(), Mock(), Mock()
        p.update_motion(self.clock.now())
        c.disable.assert_called_once()
        self.assertTrue(p.reconnecting)
        c.state = replace(c.state, mode='OFF', reason='NONE')
        p.update_motion(self.clock.now())
        c.arm.assert_called_once_with(27, -16)
        c.laser.assert_not_called()
        p.command('stop', {})
        self.assertIsNone(p.intent)
        self.assertFalse(p.reconnecting)

    def test_power_action_requires_confirmation_and_off_state(self):
        p = self.pointer
        c = p.controller
        p.system_controls = True
        c.ready, c.transport = True, Mock()
        c.state = State('HOLD', 0, 0, 0, 0, 1500, 1470, 'NONE')
        c.disable = Mock()
        with self.assertRaises(ValueError):
            p.command('reboot-pi', {})
        p.command('reboot-pi', {'confirm': True})
        c.disable.assert_called_once()
        with self.assertRaises(ValueError):
            p.command('start', {})
        with patch('pi_controller.time.monotonic', return_value=p.power_after + .1):
            with patch('pi_controller.subprocess.Popen') as launch:
                self.assertTrue(p.update_power())
                launch.assert_not_called()
                c.state = replace(c.state, mode='OFF')
                self.assertTrue(p.update_power())
                launch.return_value.poll.return_value = 0
                self.assertTrue(p.update_power())
                self.assertTrue(p.update_power())
                launch.assert_called_once()

    def test_mobile_center_rearms_at_reported_pose_and_caps_slew_speed(self):
        pointer = self.pointer
        c = pointer.controller
        c.transport, c.ready, c.has_pose = object(), True, True
        c.state = State('OFF', 36, -21, 36, -21, 1767, 1266, 'NONE')
        c.arm, c.move = Mock(), Mock()
        pointer.command('center', {})
        pointer.update_motion(self.clock.now())
        c.arm.assert_called_once_with(36, -21)
        c.state = replace(c.state, mode='HOLD')
        pointer.update_motion(self.clock.now())
        c.move.assert_called_once_with(0, 0, 20)
        c.state = replace(c.state, mode='MOVING', target_pan=0, target_tilt=0)
        c.commanded_speed = 20
        pointer.publish()
        self.assertEqual(pointer.status['mount_motion']['target'], (0, 0))
        self.assertTrue(pointer.status['mount_motion']['moving'])

    def test_idle_laser_test_expires_and_cannot_start_during_motion(self):
        pointer = self.pointer
        c = pointer.controller
        c.ready, c.protocol = True, PROTOCOL
        c.state = State('HOLD', 0, 0, 0, 0, 1500, 1470, 'NONE', laser_duty=20)
        c.clock = Mock(return_value=10.)
        c.laser = Mock()
        pointer.command('laser-test', {})
        c.laser.assert_called_once_with(True)
        with self.assertRaises(ValueError):
            pointer.command('aim', {'azimuth': 90, 'elevation': 60})
        c.clock.return_value = 12.
        pointer.update_motion(self.clock.now())
        c.laser.assert_called_with(False)
        self.assertFalse(pointer.test_until)
        c.state = replace(c.state, mode='MOVING')
        with self.assertRaises(ValueError):
            pointer.command('laser-test', {})

    def test_manual_jog_is_bounded_dark_and_times_out(self):
        pointer = self.pointer
        c = pointer.controller
        c.ready, pointer.manual_enabled = True, True
        c.state = State('HOLD', 133, 0, 133, 0, 2485, 1470, 'NONE')
        c.clock = Mock(return_value=10.)
        c.move, c.stop = Mock(), Mock()
        pointer.command('jog', {'x': -1, 'y': 0})
        c.move.assert_called_once_with(134, 0, 20)
        c.clock.return_value = 11.
        pointer.update_motion(self.clock.now())
        c.stop.assert_called_once_with()
        c.state = replace(c.state, laser_requested=True)
        with self.assertRaises(ValueError):
            pointer.command('jog', {'x': 1, 'y': 0})
        c.move.assert_called_once()

    def test_mobile_saved_orbits_allocate_models_only_on_first_use(self):
        catalog = self.pointer.catalog
        satellite = next(iter(catalog.satellites.values()))
        eager = SatelliteCatalog(catalog.path).satellites[satellite.norad]
        self.assertIsNone(satellite.model.model)
        self.assertEqual(eager.position(53, 8, satellite.epoch), satellite.position(53, 8, satellite.epoch))
        self.assertIsNotNone(satellite.model.model)

    def test_mobile_batch_snapshot_matches_individual_positions(self):
        record = import_records(FIXTURE)[0]
        models = tuple(parse_catalog([dict(record, NORAD_CAT_ID=30000 + i) for i in range(129)]).values())
        at = models[0].epoch
        results = SimpleQueue()
        PositionWorker._calculate(results, ('batch',), models, 53, 8, at, Event(), minimum_up=-10000)
        snapshot = results.get_nowait()
        self.assertEqual(len(snapshot.positions), len(models))
        for satellite, az, el, distance in snapshot.positions:
            for measured, expected in zip((az, el, distance), satellite.position(53, 8, at)):
                self.assertAlmostEqual(measured, expected, places=8)

    def test_mobile_position_worker_returns_ranking_with_its_snapshot(self):
        p = self.pointer
        now = self.clock.now()
        p.positions.request = Mock()
        p.sample_catalog(now, 10)
        args, kwargs = p.positions.request.call_args
        key, satellites, lat, lon, at = args
        self.assertEqual(key, (p.revision, 'nearest_distance'))
        PositionWorker._calculate(p.positions.results, key, tuple(satellites), lat, lon, at, Event(), **kwargs)
        p.update_orbits(now)
        self.assertEqual(p.sample_time, at)
        self.assertEqual(p.candidate_order, kwargs['rank'](p.rows))
        p.clear_positions()
        p.positions.results.put(PositionSnapshot(key, (), at=at, candidate_order=(123,)))
        p.update_orbits(now)
        self.assertIsNone(p.sample_time)
        self.assertEqual(p.candidate_order, ())

    def test_aircraft_guard_blocks_an_overhead_contact_and_stale_feed(self):
        pointer = self.pointer
        pointer.settings['aircraft_guard'] = True
        c = pointer.controller
        c.state = State('HOLD', 0, 0, 0, 0, 1500, 1470, 'NONE')
        c.ready = True
        c.laser, c.laser_inhibit = Mock(), Mock()
        pointer.tracker.active, pointer.tracker.phase = True, 'following'
        context = pointer.aircraft_context()
        stamp = datetime(2026, 12, 4, tzinfo=UTC)
        plane = Aircraft('123456', 'OVERHEAD', '', '', *context[:2], 10., 'GNSS', stamp)
        pointer.aircraft.feed.poll = Mock(return_value=AircraftResult(context, (plane,), stamp))
        pointer.aircraft.update(context, demo=True)
        self.clock.now = lambda: stamp
        with self.assertRaisesRegex(ValueError, 'Aircraft zone: OVERHEAD'):
            pointer.command('laser-on', {})
        self.clock.now = lambda: stamp + timedelta(seconds=16)
        with self.assertRaisesRegex(ValueError, 'fresh aircraft data'):
            pointer.command('laser-on', {})
        c.laser.assert_not_called()
        pointer.update_guard(self.clock.now())
        c.laser_inhibit.assert_called_once_with(True)
