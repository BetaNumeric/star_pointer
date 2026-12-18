"""Headless Star Pointer service. Run with --demo for simulated hardware."""
import argparse
from concurrent.futures import Future, TimeoutError
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import partial
import errno
import json
import logging
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
import math
import os
from pathlib import Path
from queue import Empty, Full, Queue, SimpleQueue
import secrets
import signal
import subprocess
from threading import Event, Thread
import time

from astronomy import UTC, observer_coordinates, parse_utc
from aircraft_avoidance import beam_directions, blocking_aircraft
from centering import Centering
from controller import ACCELERATION, LIMITS, Controller, validate_target
from pi_aircraft import PiAircraft
from pi_web import serve
from satellite_characteristics import DATA, MISSIONS, OPERATIONAL_FILTERS, SatelliteCharacteristics
from satellite_positions import PositionWorker
from satellite_tracking import GAP_WAIT_SECONDS, MAX_SNAPSHOT_AGE, TRACKING_MODES, GapSearch, Tracker, rank_candidates
from satellites import CATALOG_GROUPS, DOWNLOAD_GROUPS, ORBIT_AGE_NOTICE, SatelliteCatalog
from sky_geometry import Alignment, coverage_sectors, mount_to_sky, sky_to_mount


ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger(__name__)
LARGE_CATALOG = 1000
SWEEP_INTERVAL = 18
SWEEP_MAX_AGE = 25
# Keep objects approaching the horizon between full scans. This observer-up
# margin allows 18 km/s of approach over the entire usable sweep window.
HORIZON_MARGIN_KM = 450
MANUAL_SPEED_CAP = 20.0
LASER_TEST_SECONDS = 2.
JOG_LEASE_SECONDS = .4
POWER_COMMANDS = {
    'restart-controller': ('systemctl', '--user', '--no-block', 'restart', 'star-pointer.service'),
    'reboot-pi': ('busctl', '--system', '--allow-interactive-authorization=no', 'call', 'org.freedesktop.login1',
                  '/org/freedesktop/login1', 'org.freedesktop.login1.Manager', 'Reboot', 'b', 'false'),
    'shutdown-pi': ('busctl', '--system', '--allow-interactive-authorization=no', 'call', 'org.freedesktop.login1',
                     '/org/freedesktop/login1', 'org.freedesktop.login1.Manager', 'PowerOff', 'b', 'false'),
}
DEFAULTS = dict(latitude=53.073635, longitude=8.806422, heading=90, clockwise=False,
                speed=60, pan=0, tilt=0, auto_follow=False, auto_reconnect=False, brightness=20,
                catalog_group='active', mission_filter='all', operational_filter='all',
                auto_refresh=True, gap_wait=GAP_WAIT_SECONDS,
                aircraft_range=100, aircraft_guard=False, guard_radius=5)


def serial_event(message):
    # Routine acknowledgements and outgoing commands include every MOVE.
    if not message.startswith(('> ', 'OK ')):
        LOG.info('Uno: %s', message)


@contextmanager
def event_log(folder):
    # Keep SD card and journal writes off the serial heartbeat loop.
    output = RotatingFileHandler(folder / 'controller.log', maxBytes=256 * 1024,
                                 backupCount=3, encoding='utf-8')
    journal = logging.StreamHandler()
    formatter = logging.Formatter('%(asctime)sZ %(levelname)s %(message)s', '%Y-%m-%dT%H:%M:%S')
    formatter.converter = time.gmtime
    output.setFormatter(formatter)
    queue = SimpleQueue()
    handler = QueueHandler(queue)
    listener = QueueListener(queue, output, journal)
    level = LOG.level
    LOG.setLevel(logging.INFO)
    LOG.addHandler(handler)
    listener.start()
    try:
        yield
    except Exception:
        LOG.exception('Service failed')
        raise
    finally:
        LOG.removeHandler(handler)
        listener.stop()
        LOG.setLevel(level)
        output.close()
        journal.close()
        handler.close()


def bounded_setting(value, low, high, label):
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f'{label} must be between {low:g} and {high:g}.')
    return value


def validated_settings(values):
    settings = {name: values[name] for name in DEFAULTS}
    settings['latitude'], settings['longitude'] = observer_coordinates(settings['latitude'], settings['longitude'])
    alignment = Alignment(settings['heading'], settings['clockwise'])
    settings['heading'] = alignment.reference_azimuth
    settings['pan'], settings['tilt'], settings['speed'] = validate_target(
        settings['pan'], settings['tilt'], settings['speed'])
    for name in ('auto_follow', 'auto_reconnect', 'auto_refresh', 'aircraft_guard'):
        if type(settings[name]) is not bool:
            raise ValueError('Switch settings must be on or off.')
    if not isinstance(settings['catalog_group'], str) or settings['catalog_group'] not in CATALOG_GROUPS:
        raise ValueError('Unknown satellite catalog.')
    if settings['mission_filter'] not in MISSIONS or settings['operational_filter'] not in OPERATIONAL_FILTERS:
        raise ValueError('Choose a listed satellite mission and status filter.')
    for name, low, high, label in (('gap_wait', 0, 60, 'Gap wait (seconds)'),
                                    ('aircraft_range', 10, 250, 'Aircraft range (km)'),
                                    ('guard_radius', .5, 30, 'Aircraft exclusion radius (degrees)')):
        settings[name] = bounded_setting(settings[name], low, high, label)
    brightness = settings['brightness']
    if type(brightness) is not int or not 1 <= brightness <= 100:
        raise ValueError('Brightness must be a whole percent from 1 to 100.')
    return settings


class PhoneClock:
    """Use synchronized system time or a phone time anchored to the monotonic clock."""
    def __init__(self, trusted=False):
        self.trusted = trusted
        self.phone_time = None

    def now(self):
        if self.phone_time is not None:
            stamp, received = self.phone_time
            return stamp + timedelta(seconds=time.monotonic() - received)
        return datetime.now(UTC) if self.trusted else None

    def set_phone_time(self, utc):
        stamp = parse_utc(utc)
        if not 2020 <= stamp.year <= 2099:
            raise ValueError('Check the date set on your phone.')
        self.phone_time = stamp, time.monotonic()

    def watch_system(self, stop):
        while not stop.is_set():
            try:
                result = subprocess.run(['timedatectl', 'show', '-p', 'NTPSynchronized', '--value'],
                                        capture_output=True, text=True, timeout=4, check=True)
                if result.stdout.strip() == 'yes':
                    self.trusted = True
                    return
            except (OSError, subprocess.SubprocessError):
                pass
            stop.wait(10)


class PointerService:
    def __init__(self, catalog, settings_file, port, demo, clock, characteristics=None):
        self.catalog, self.settings_file, self.port, self.demo, self.clock = catalog, settings_file, port, demo, clock
        saved = json.loads(settings_file.read_text()) if settings_file.exists() else {}
        self.settings = validated_settings({**DEFAULTS, **saved})
        if catalog.group != self.settings['catalog_group']:
            catalog.select_group(self.settings['catalog_group'], persist=False)
        self.characteristics = characteristics if characteristics is not None else SatelliteCharacteristics()
        self.controller = Controller(serial_event)
        self.controller.before_move = self.before_move
        self.tracker = Tracker(self.controller, gap_search=GapSearch())
        self.centering = Centering(self.controller)
        self.aircraft = PiAircraft()
        self.guard_reason, self.guard_until = '', 0.
        self.next_guard = 0.
        self.positions = PositionWorker()
        self.sweep = PositionWorker()
        self.shortlist, self.swept_at = None, None
        self.rows, self.candidate_order, self.sample_time = (), (), None
        self.revision = 0
        self.next_connect = self.next_sample = self.next_refresh = 0
        self.intent = 'follow' if self.settings['auto_follow'] else None
        self.reconnecting = False
        self.system_controls = False
        self.power_action = self.power_process = None
        self.power_after = 0.
        self.follow_mode, self.selected = 'nearest_distance', None
        self.aim_direction = None
        self.manual_enabled = False
        self.jog_until = self.test_until = 0.
        self.arming = False
        self.arm_error_revision = 0
        self.commands = Queue(maxsize=8)
        self.message = ''
        self.status = {}
        self.orbit_view = (None, None)
        self.orbit_sequence = 0
        self.orbit_prefix = secrets.token_urlsafe(6)
        self.rebuild_orbit_view()
        self.publish()

    def rebuild_orbit_view(self):
        mission, operational = self.settings['mission_filter'], self.settings['operational_filter']
        self.satellites, records = self.catalog.satellites, self.catalog.records
        if (mission, operational) != ('all', 'all'):
            self.satellites = {norad: satellite for norad, satellite in self.satellites.items()
                               if self.characteristics.matches(norad, mission, operational)}
            records = [row for row in records if int(row['NORAD_CAT_ID']) in self.satellites]
        self.orbit_sequence += 1
        self.orbit_view = f'{self.orbit_prefix}-{self.orbit_sequence}', records

    def alignment(self):
        return Alignment(self.settings['heading'], self.settings['clockwise'])

    def manual_speed(self):
        return min(self.settings['speed'], MANUAL_SPEED_CAP)

    @staticmethod
    def reported_pose(pan, tilt):
        # The serial parser accepts a hundredth of a degree of reporting tolerance.
        return tuple(max(lo, min(hi, angle)) for angle, (lo, hi) in zip((pan, tilt), LIMITS))

    def aircraft_context(self):
        return tuple(self.settings[key] for key in ('latitude', 'longitude', 'aircraft_range'))

    def busy(self):
        return bool(self.intent or self.tracker.active or self.centering.active or self.jog_until or self.test_until)

    def write_settings(self, settings):
        temporary = self.settings_file.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(settings, indent=2) + '\n')
        temporary.replace(self.settings_file)

    def save_settings(self, settings):
        self.write_settings(settings)
        changed_catalog = settings['catalog_group'] != self.catalog.group
        changed_filters = any(settings[name] != self.settings[name]
                              for name in ('mission_filter', 'operational_filter'))
        self.settings = settings
        if changed_catalog:
            self.catalog.select_group(settings['catalog_group'], persist=False)
        if changed_catalog or changed_filters:
            self.rebuild_orbit_view()
        self.clear_positions()
        self.next_refresh = 0
        self.guard_reason, self.guard_until, self.next_guard = '', 0., 0.

    def open_port(self):
        if self.demo:
            from simulator import SimulatedTransport
            return SimulatedTransport()
        import serial
        return serial.Serial(self.port, baudrate=115200, timeout=0, write_timeout=.25, exclusive=True)

    def clear_positions(self):
        self.positions.cancel()
        self.sweep.cancel()
        self.tracker.gap_search.cancel()
        self.shortlist, self.swept_at = None, None
        self.rows, self.candidate_order, self.sample_time = (), (), None
        self.revision += 1
        self.next_sample = 0

    def stop(self, reason='Controller stopped'):
        state = self.controller.state if self.controller.ready else None
        LOG.info('%s [mode=%s reason=%s catalog=%s]', reason,
                 state.mode if state else 'disconnected', state.reason if state else '-', self.catalog.group)
        self.tracker.stop('Following stopped', halt=False)
        self.centering.cancel(halt=False)
        self.intent, self.arming = None, False
        self.reconnecting = False
        self.manual_enabled = False
        self.jog_until = self.test_until = 0.
        c = self.controller
        if c.ready and c.state is not None and (c.state.mode != 'OFF' or c.pending):
            c.disable()
        self.clear_positions()

    def tracking_interrupted(self, reason):
        resume = self.tracker.active and self.settings['auto_reconnect']
        self.stop(reason)
        if resume:
            self.intent = 'follow'
            self.reconnecting = True
            self.message = 'Waiting to resume tracking with the laser off.'
            LOG.info('Automatic reconnect pending [mode=%s]', self.follow_mode)
        else:
            self.message = f"{reason.rstrip('.')}. Press Start to resume."

    def update_power(self):
        if not self.power_action:
            return False
        if self.power_process is not None:
            result = self.power_process.poll()
            if result is None:
                return True
            if result == 0:
                # The OS or user service manager accepted the operation.
                return True
            self.power_process = None
            self.message = ('Pi refused the power command. Check the power-control permissions.'
                            if self.power_action != 'restart-controller' else 'Could not restart Star Pointer.')
        else:
            c, stamp = self.controller, time.monotonic()
            if stamp < self.power_after:
                return True
            if c.transport is None or (c.ready and c.state and c.state.mode == 'OFF' and not c.pending):
                try:
                    self.power_process = subprocess.Popen(POWER_COMMANDS[self.power_action])
                    return True
                except OSError as exc:
                    self.message = f'Could not run the power command: {exc}'
            elif stamp < self.power_after + 4:
                return True
            else:
                self.message = 'Power command cancelled. The Uno did not confirm that outputs are off.'
        LOG.warning('%s', self.message)
        self.power_action = None
        return False

    def aircraft_block(self, now, destination=None, speed=None):
        if not self.settings['aircraft_guard']:
            return ''
        try:
            if self.aircraft.context != self.aircraft_context():
                raise ValueError('Waiting for current aircraft region')
            positions = self.aircraft.guard_positions(now)
            rays = beam_directions(self.controller.state, self.alignment(),
                                   speed or self.controller.commanded_speed, destination)
            plane = blocking_aircraft(positions, rays, self.settings['guard_radius'])
            reason = f'Aircraft zone: {plane.name}' if plane is not None else ''
        except ValueError as exc:
            reason = str(exc)
        stamp = time.monotonic()
        if reason:
            self.guard_until = stamp + .3
        self.guard_reason = reason or ('Clearing aircraft zone' if stamp < self.guard_until else '')
        return self.guard_reason

    def update_guard(self, now, destination=None, speed=None):
        c = self.controller
        if c.state.mode not in {'HOLD', 'MOVING'}:
            return
        blocked = bool(self.aircraft_block(now, destination, speed))
        if c.state.laser_inhibited != blocked or (c.laser_inhibit_target is not None and
                                                 c.laser_inhibit_target != blocked):
            if c.pending and (not blocked or (c.pending[0] == 'INHIBIT' and c.laser_inhibit_target is True)):
                return
            c.laser_inhibit(blocked)

    def before_move(self, pan, tilt, speed):
        if self.settings['aircraft_guard'] and self.controller.state.laser_requested:
            self.update_guard(self.clock.now(), (pan, tilt), speed)

    def jog(self, data):
        c = self.controller
        if (not self.manual_enabled or not c.ready or c.state is None or c.state.mode not in {'HOLD', 'MOVING'}
                or c.pending or c.state.laser_requested or self.test_until or self.intent
                or self.tracker.active or self.centering.active):
            raise ValueError('Enable manual control and wait for the laser and mount to be ready.')
        x = bounded_setting(data.get('x'), -1, 1, 'Pan input')
        y = bounded_setting(data.get('y'), -1, 1, 'Tilt input')
        magnitude = math.hypot(x, y)
        if magnitude < .05:
            self.stop_jog()
            return
        travel = self.manual_speed() * .24 / max(1., magnitude)
        pan = c.state.pan + (x if self.settings['clockwise'] else -x)*travel
        tilt = c.state.tilt + y*travel
        destination = self.reported_pose(pan, tilt)
        c.move(*destination, max(.5, self.manual_speed()*min(1., magnitude)))
        self.jog_until = c.clock() + JOG_LEASE_SECONDS

    def stop_jog(self):
        if self.jog_until:
            self.jog_until = 0.
            if self.controller.ready and self.controller.state is not None:
                self.controller.stop()

    def check_laser(self):
        c = self.controller
        if c.laser_pwm and c.state.laser_duty != self.settings['brightness']:
            raise ValueError('Wait for the brightness setting to reach the Uno.')
        if self.settings['aircraft_guard']:
            self.aircraft.view()
        reason = self.aircraft_block(self.clock.now())
        if reason or c.state.laser_inhibited:
            raise ValueError(reason or 'Waiting for aircraft blanking to clear.')

    def command(self, action, data):
        c = self.controller
        if self.power_action:
            raise ValueError('A system action is already in progress.')
        if action in POWER_COMMANDS:
            if not self.system_controls or data.get('confirm') is not True:
                raise ValueError('System actions require confirmation in the installed Pi controller.')
            self.stop(f'System action requested: {action}')
            self.power_action = action
            self.power_after = time.monotonic() + 1.7
            self.message = {
                'restart-controller': 'Restarting Star Pointer…',
                'reboot-pi': 'Rebooting the Pi…',
                'shutdown-pi': 'Shutting down the Pi…',
            }[action]
            return
        if action == 'stop':
            self.stop('Stop requested from controller')
        elif action == 'settings':
            settings = validated_settings({**self.settings, **data})
            self.stop('Settings applied from controller')
            self.save_settings(settings)
        elif action == 'catalog':
            if self.busy() or self.catalog.pending:
                raise ValueError('Wait for the orbit update or stop motion before changing catalogs.')
            group = data.get('group')
            if not isinstance(group, str) or group not in CATALOG_GROUPS:
                raise ValueError('Unknown satellite catalog.')
            if group != self.catalog.group:
                self.save_settings({**self.settings, 'catalog_group': group})
            if not self.catalog.satellites and group in DOWNLOAD_GROUPS and not self.demo and self.clock.now():
                self.catalog.request()
        elif action == 'orbit-filters':
            if self.busy():
                raise ValueError('Stop motion before changing satellite filters.')
            filters = {name: data[name] for name in ('mission_filter', 'operational_filter') if name in data}
            self.save_settings(validated_settings({**self.settings, **filters}))
        elif action == 'use-phone-time':
            # Validate before interrupting an active session.
            if not isinstance(data.get('utc'), str):
                raise ValueError('Phone time is missing.')
            self.clock.set_phone_time(data['utc'])
            was_waiting = self.intent == 'follow' and not self.arming and not self.tracker.active
            self.stop('Clock set from phone')
            if was_waiting:
                self.intent = 'follow'
        elif action == 'refresh':
            if self.demo or self.clock.now() is None:
                raise ValueError('Orbit updates require a clock and internet access.')
            self.catalog.request()
        elif action == 'brightness':
            percent = data.get('percent')
            if type(percent) is not int or not 1 <= percent <= 100:
                raise ValueError('Brightness must be a whole percent from 1 to 100.')
            if not c.laser_pwm:
                raise ValueError('The connected firmware has on/off laser control only.')
            settings = {**self.settings, 'brightness': percent}
            self.write_settings(settings)
            self.settings = settings
        elif action == 'jog':
            self.jog(data)
        elif action == 'jog-stop':
            self.stop_jog()
        elif action in {'start', 'center', 'aim', 'manual'}:
            if self.busy() or not c.ready or c.state is None or c.pending:
                raise ValueError('Wait for the connection or stop the current operation first.')
            if c.state.laser_requested:
                raise ValueError('Turn the laser off before changing motion modes.')
            if action == 'start':
                mode, selected = data.get('mode', 'nearest_distance'), data.get('norad')
                if mode not in TRACKING_MODES:
                    raise ValueError('Choose a satellite tracking mode.')
                if not self.satellites:
                    raise ValueError('Load a catalog or clear the filters before starting.')
                if mode == 'selected' and (type(selected) is not int or selected not in self.satellites):
                    raise ValueError('Choose a satellite that matches the current catalog and filters.')
            if action == 'aim':
                self.aim_direction = sky_to_mount(data.get('azimuth'), data.get('elevation'), self.alignment(),
                                                  preferred_pan=c.state.pan)
            if c.state.mode == 'PAUSED':
                if action == 'start' and self.clock.now() is None:
                    raise ValueError('Wait for the clock and current orbit data before resuming.')
                c.resume()
            if action == 'start':
                self.follow_mode, self.selected = mode, selected if mode == 'selected' else None
            self.manual_enabled = False
            self.intent = 'follow' if action == 'start' else action
        elif action == 'laser-off':
            self.test_until = 0.
            c.laser(False)
        elif action == 'laser-test':
            if not c.ready or c.state is None or c.state.mode != 'HOLD' or c.pending or self.busy() or c.state.laser_requested:
                raise ValueError('Settle the mount with Center or Manual control before testing the laser.')
            self.check_laser()
            c.laser(True)
            self.test_until = c.clock() + LASER_TEST_SECONDS
        elif action == 'laser-on':
            if not c.ready or c.state is None or c.state.mode not in {'HOLD', 'MOVING'} or (
                    not self.tracker.active or self.tracker.phase != 'following'):
                raise ValueError('Enable the laser after the pointer acquires a satellite.')
            self.check_laser()
            c.laser(True)
        else:
            raise ValueError('Unknown action.')
        self.message = ''

    def update_orbits(self, now):
        idle = not self.busy() or (self.intent == 'follow' and not self.catalog.satellites and not self.arming)
        state = self.controller.state if self.controller.ready else None
        between_targets = (self.tracker.active and self.tracker.phase == 'waiting'
                           and state is not None and state.mode == 'HOLD'
                           and not state.laser_requested and not self.controller.pending)
        if (idle or between_targets) and self.catalog.poll():
            self.rebuild_orbit_view()
            self.clear_positions()
        result = self.positions.poll()
        if (result is not None and result.key == (self.revision, self.follow_mode)
                and result.candidate_order is not None):
            self.rows, self.candidate_order, self.sample_time = result.positions, result.candidate_order, result.at
        if now is None:
            return
        stamp = time.monotonic()
        following = self.intent == 'follow' or self.tracker.active
        if following and self.follow_mode != 'selected' and not (self.intent == 'follow' and self.catalog.cache_write_pending):
            self.sample_catalog(now, stamp)
        else:
            self.sweep.poll()
        if stamp >= self.next_refresh and not self.demo and self.settings['auto_refresh']:
            self.next_refresh = stamp + 30
            self.catalog.request(automatic=True)

    def sample_catalog(self, now, stamp):
        satellites = self.satellites
        location = self.settings['latitude'], self.settings['longitude']
        key = (self.revision,)
        candidates = satellites.values()
        if len(satellites) > LARGE_CATALOG:
            result = self.sweep.poll()
            if (result is not None and result.key == key and result.positions is not None and
                    abs((now-result.at).total_seconds()) <= SWEEP_INTERVAL):
                self.shortlist = tuple(row[0] for row in result.positions)
                self.swept_at = result.at
            age = abs((now-self.swept_at).total_seconds()) if self.swept_at else math.inf
            if age >= SWEEP_INTERVAL and not self.sweep.pending:
                # The first scan may warm the deferred models. If it takes too
                # long, the next scan starts immediately with a fresh timestamp.
                self.sweep.request(key, candidates, *location, now, minimum_up=-HORIZON_MARGIN_KM)
            if self.shortlist is None or age > SWEEP_MAX_AGE:
                return
            candidates = self.shortlist
        if satellites and stamp >= self.next_sample and not self.positions.pending:
            self.next_sample = stamp + (1.1 if len(satellites) > LARGE_CATALOG else .65)
            # Rank this snapshot on its worker. The serial loop only checks the
            # live solution for candidates it actually needs.
            rank = partial(rank_candidates, mode=self.follow_mode, alignment=self.alignment(), satellites=satellites)
            self.positions.request((self.revision, self.follow_mode), candidates, *location, now,
                                   minimum_up=0, rank=rank)

    def update_motion(self, now):
        c = self.controller
        if self.intent == 'follow' and self.catalog.satellites and not self.satellites:
            self.message = 'No satellites match the current filters.'
            self.stop(self.message)
            return
        if not c.ready or c.state is None:
            if (self.arming or self.tracker.active or self.centering.active or self.manual_enabled
                    or self.test_until or (self.intent and not self.reconnecting and c.recovery_deadline is not None)):
                self.tracking_interrupted(f"Connection interrupted: {c.message.rstrip('.')}")
            return
        if self.tracker.active and self.settings['auto_reconnect'] and c.state.mode == 'PAUSED':
            self.tracking_interrupted(f'Uno paused ({c.state.reason})')
            return
        if self.reconnecting and (c.state.laser_requested or c.state.laser_on):
            if not c.pending:
                c.disable()
            return
        if self.test_until and (c.clock() >= self.test_until or c.state.mode != 'HOLD'):
            self.test_until = 0.
            c.laser(False)
            return
        if self.jog_until and c.clock() >= self.jog_until:
            self.stop_jog()
            return
        if self.manual_enabled and c.state.mode not in {'HOLD', 'MOVING'}:
            self.manual_enabled = False
            self.jog_until = 0.
        stamp = time.monotonic()
        if stamp >= self.next_guard and (self.settings['aircraft_guard'] or c.state.laser_inhibited):
            self.next_guard = stamp + .15
            if self.tracker.active or self.test_until or c.state.laser_inhibited:
                self.update_guard(now)
                if self.test_until and self.guard_reason:
                    self.test_until = 0.
                    c.laser(False)
                    return
        if c.pending:
            return
        if self.arming and self.arm_error_revision != c.command_error_revision:
            self.message = c.command_error
            self.stop(self.message)
            return
        if self.intent:
            if self.intent == 'follow':
                if now is None or not self.satellites or self.catalog.cache_write_pending:
                    return
                if self.follow_mode == 'selected':
                    if self.selected not in self.satellites:
                        self.message = 'Selected satellite no longer matches the catalog and filters.'
                        self.stop(self.message)
                        return
                elif self.sample_time is None or abs((now - self.sample_time).total_seconds()) > MAX_SNAPSHOT_AGE:
                    return
            if c.state.mode == 'OFF':
                if not self.arming:
                    pose = self.settings['pan'], self.settings['tilt']
                    if (self.reconnecting or self.intent in {'center', 'aim', 'manual'}) and c.has_pose:
                        pose = self.reported_pose(c.state.pan, c.state.tilt)
                    c.arm(*pose)
                    self.arming = True
                    self.arm_error_revision = c.command_error_revision
                return
            if c.state.mode == 'PAUSED':
                if self.reconnecting and c.state.reason in {'TIMEOUT', 'RECONNECT'}:
                    c.resume()
                    self.arming = True
                    self.arm_error_revision = c.command_error_revision
                    return
                self.intent = None
                self.arming = False
                self.message = f'Uno paused ({c.state.reason}). Press Start again to resume.'
                LOG.info('%s', self.message)
                return
            if self.intent in {'center', 'aim'}:
                self.centering.start(self.manual_speed(), direction=self.aim_direction if self.intent == 'aim' else None)
            elif self.intent == 'manual':
                self.manual_enabled = True
            else:
                self.tracker.start(self.follow_mode, self.selected)
                self.message = ''
                LOG.info('Tracking started [mode=%s catalog=%s objects=%d]',
                         self.follow_mode, self.catalog.group, len(self.satellites))
            self.intent, self.arming = None, False
            self.reconnecting = False
        if c.laser_pwm and c.state.laser_duty != self.settings['brightness']:
            c.laser_duty(self.settings['brightness'])
            return
        if self.centering.active:
            if self.centering.tick() or not self.centering.active:
                self.message = self.centering.status
        elif self.tracker.active:
            if now is None:
                self.message = 'Tracking ended: clock unavailable.'
                self.stop(self.message)
                return
            self.tracker.tick(satellites=self.satellites, positions=self.rows, positions_time=self.sample_time,
                              latitude=self.settings['latitude'], longitude=self.settings['longitude'], moment=now,
                              alignment=self.alignment(), speed=self.settings['speed'],
                              gap_wait_seconds=self.settings['gap_wait'],
                              candidate_order=self.candidate_order,
                              keep_target_on_delay=len(self.satellites) > LARGE_CATALOG)
            if not self.tracker.active:
                self.message = self.tracker.status
                self.stop(self.message)

    def publish(self):
        c = self.controller
        state = c.state if c.ready else None
        target = self.satellites.get(self.tracker.target_id)
        now = self.clock.now()
        distance = element_age = None
        if target and now:
            element_age = (now - target.epoch).total_seconds() / 86400
            try:
                distance = round(target.position(self.settings['latitude'], self.settings['longitude'], now)[2])
            except ValueError:
                pass
        alignment = self.alignment()
        mount = motion = None
        if state and state.mode in {'HOLD', 'MOVING'}:
            pose = self.reported_pose(state.pan, state.tilt)
            mount = mount_to_sky(*pose, alignment)
            moving = state.mode == 'MOVING'
            destination = None
            if moving or self.tracker.gap_plan is not None:
                destination = self.reported_pose(state.target_pan, state.target_tilt)
            motion = dict(pose=pose, target=destination, speed=c.commanded_speed, moving=moving,
                          stamp=c.state_at, limits=LIMITS, acceleration=ACCELERATION)
        self.status = dict(demo=self.demo, ready=bool(state), port=self.port, mode=state.mode if state else None,
                           laser_on=bool(state and state.laser_on), laser_requested=bool(state and state.laser_requested),
                           laser_pwm=c.laser_pwm, laser_test=bool(self.test_until),
                           manual=self.manual_enabled, jogging=bool(self.jog_until),
                           following=self.tracker.active, intent=self.intent, centering=self.centering.active,
                           system_controls=self.system_controls, power_action=self.power_action,
                           acquired=self.tracker.phase == 'following', target=target.name if target else None,
                           target_id=target.norad if target else None, follow_mode=self.follow_mode,
                           coverage=coverage_sectors(alignment), mount=mount, mount_motion=motion,
                           distance_km=distance, target_element_age_days=element_age,
                           clock=now.isoformat(timespec='milliseconds') if now else None,
                           clock_source='Phone' if self.clock.phone_time else 'System' if now else None,
                           orbit_count=len(self.satellites), orbit_total=len(self.catalog.satellites),
                           characteristics_updated=self.characteristics.updated,
                           catalog=self.catalog.message + (' Could not save orbit cache.' if self.catalog.cache_write_failed else ''),
                           orbit_version=self.orbit_view[0], orbit_group=self.catalog.group,
                           orbit_downloaded=self.catalog.downloaded.isoformat() if self.catalog.downloaded else None,
                           orbit_pending=self.catalog.pending, orbit_staged=not self.catalog.results.empty(),
                           groups=self.catalog.group_counts,
                           can_refresh=self.catalog.group in DOWNLOAD_GROUPS or self.catalog.group == 'combined',
                           aircraft_guard_status=self.guard_reason if self.settings['aircraft_guard'] else '',
                           old_orbits=bool(now and self.catalog.downloaded and
                                           now - self.catalog.downloaded > ORBIT_AGE_NOTICE),
                           message=(self.message or (self.tracker.status if self.tracker.active else '') or
                                    (self.centering.status if self.centering.active else '') or
                                    ('Saving the orbit catalog' if self.intent == 'follow' and self.catalog.cache_write_pending else '') or
                                    ('Preparing the large catalog for tracking' if self.intent == 'follow' and
                                     self.sweep.pending and self.shortlist is None else '') or
                                    ('Waiting for clock or orbit data' if self.intent and state else c.message)),
                           settings=dict(self.settings))

    def dispatch(self, action, data):
        reply = Future()
        try:
            self.commands.put_nowait((action, data, reply))
        except Full:
            raise ValueError('Controller busy. Try again.') from None
        try:
            return reply.result(timeout=2)
        except TimeoutError:
            if reply.cancel():
                raise ValueError('Controller busy. Try again.') from None
            raise ValueError('Check the current status before retrying.') from None

    def run(self, stop):
        next_publish = next_aircraft = 0
        c = self.controller
        try:
            while not stop.is_set():
                stamp = time.monotonic()
                if c.transport is None and stamp >= self.next_connect:
                    self.next_connect = stamp + 3
                    try:
                        c.connect(self.open_port())
                    except OSError as exc:
                        c.message = f'Waiting for the Uno at {self.port}.' if exc.errno == errno.ENOENT else str(exc)
                previous_ping = c.last_ping
                c.tick()
                if previous_ping >= 0 and c.last_ping - previous_ping >= .7:
                    LOG.warning('Pi sent heartbeats %.3fs apart', c.last_ping - previous_ping)
                after_serial = time.monotonic()
                try:
                    action, data, reply = self.commands.get_nowait()
                except Empty:
                    pass
                else:
                    if reply.set_running_or_notify_cancel():
                        try:
                            self.command(action, data)
                            self.publish()
                            reply.set_result(self.status)
                        except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
                            reply.set_exception(ValueError(str(exc)))
                now = self.clock.now()
                after_command = after_aircraft = after_orbits = time.monotonic()
                try:
                    if stamp >= next_aircraft:
                        guard_active = bool(self.settings['aircraft_guard'] and c.state and c.state.laser_requested)
                        self.aircraft.update(self.aircraft_context(), guard_active, demo=self.demo)
                        next_aircraft = stamp + .5
                    after_aircraft = time.monotonic()
                    if not self.update_power():
                        self.update_orbits(now)
                        after_orbits = time.monotonic()
                        self.update_motion(now)
                except (ValueError, RuntimeError) as exc:
                    self.message = str(exc)
                    self.stop(f'Control loop error: {exc}')
                after_motion = time.monotonic()
                if stamp >= next_publish:
                    self.publish()
                    next_publish = stamp + .25
                after_publish = time.monotonic()
                stop.wait(.02)
                end = time.monotonic()
                if end - stamp >= .5:
                    LOG.warning('Slow control loop %.3fs [serial=%.3f command=%.3f aircraft=%.3f '
                                'orbits=%.3f motion=%.3f status=%.3f wait=%.3f catalog=%s rows=%d]',
                                end-stamp, after_serial-stamp, after_command-after_serial,
                                after_aircraft-after_command, max(0., after_orbits-after_aircraft),
                                after_motion-max(after_orbits, after_aircraft), after_publish-after_motion,
                                end-after_publish, self.catalog.group, len(self.rows))
        finally:
            try:
                self.stop('Service shutting down')
            finally:
                c.disconnect()
                self.tracker.gap_search.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bind', default='127.0.0.1')
    parser.add_argument('--http-port', type=int, default=8000)
    parser.add_argument('--serial', default='/dev/ttyUSB0')
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--data-dir', type=Path, default=ROOT)
    parser.add_argument('--startup-marker', type=Path, help='Permit automatic following on the first service start per boot.')
    parser.add_argument('--show-key', action='store_true')
    args = parser.parse_args()
    folder = args.data_dir.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    key_path = folder / '.pi-control-key'
    try:
        with os.fdopen(os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
            stream.write(secrets.token_urlsafe(18) + '\n')
    except FileExistsError:
        pass
    key = key_path.read_text().strip()
    if not key or not key.isascii():
        parser.error('Invalid controller access key.')
    if args.show_key:
        print(key)
        return
    with event_log(folder):
        run_server(args, folder, key)


def startup_follow_allowed(marker):
    first_start = True
    if marker is not None:
        try:
            os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            first_start = False
        except OSError as exc:
            LOG.warning('Could not claim startup marker: %s', exc)
            first_start = False
    return first_start and os.environ.get('STAR_POINTER_HOLD_STARTUP') != '1'


def run_server(args, folder, key):
    startup_allowed = startup_follow_allowed(args.startup_marker)
    clock = PhoneClock(trusted=args.demo)
    catalog = SatelliteCatalog(folder / '.satellites.json', clock=lambda: clock.now() or datetime.now(UTC),
                               defer_models=True, background_saves=True,
                               bundled={'historical': json.loads((DATA / 'historical-orbits.json').read_text(encoding='utf-8'))})
    pointer = PointerService(catalog, folder / '.pi-controller.json', args.serial, args.demo, clock)
    pointer.system_controls = args.startup_marker is not None and not args.demo
    if not startup_allowed:
        pointer.intent = None
    stop = Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    if not args.demo:
        Thread(target=clock.watch_system, args=(stop,), daemon=True).start()
    server = serve(args.bind, args.http_port, pointer, key)
    LOG.info('Service listening on %s:%d [startup=%s]', args.bind, server.server_port, pointer.intent or 'idle')
    try:
        pointer.run(stop)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
    main()
