"""Virtual mounts using the desktop Tracker, controller and firmware demo transport."""
import math
import time

from astronomy import observer_coordinates, parse_utc
from controller import Controller, DEFAULT_SPEED, validate_target
from satellite_tracking import GAP_WAIT_SECONDS, Tracker, rank_candidates
from simulator import SimulatedTransport
from sky_geometry import Alignment, mount_to_sky


def pointer_state(identifier, controller, tracker, alignment):
    state = controller.state
    az, el = mount_to_sky(state.pan, state.tilt, alignment)
    return dict(id=identifier, pan=state.pan, tilt=state.tilt, target_pan=state.target_pan,
                target_tilt=state.target_tilt, az=az, el=el, mode=state.mode,
                laser_requested=state.laser_requested, laser_on=state.laser_on,
                blank_on_slew=state.blank_on_slew, beam_mode=state.beam_mode,
                enabled=state.mode in {'HOLD', 'MOVING'} and tracker.target_id is not None
                        and tracker.phase in {'acquiring', 'following', 'repositioning', 'gap_wait'}, target_id=tracker.target_id,
                active=tracker.active, phase=tracker.phase, status=tracker.status,
                gap_return=tracker.gap_plan.at.isoformat() if tracker.gap_plan else None)


def real_pointer(identifier, snapshot):
    device, settings, tracking = snapshot['device'], snapshot['settings'], snapshot['tracking']
    state = device.get('pose')
    if not state or not device['connected'] or not device['ready']:
        return dict(id=identifier, enabled=False, phase='offline', status='Controller disconnected')
    alignment = Alignment(settings['reference_azimuth'], settings['clockwise'])
    az, el = mount_to_sky(state['pan'], state['tilt'], alignment)
    laser = device.get('laser') or dict(laser_requested=False, laser_on=False, blank_on_slew=True, beam_mode=0)
    return dict(id=identifier, **state, **laser, az=az, el=el, enabled=state['mode'] in {'HOLD', 'MOVING'}, **tracking)


class MountSimulation:
    def __init__(self):
        self.elapsed = 0.
        self.moment = None
        self.key = None
        self.mounts = {}
        self.position_cache = {}
        self.last_access = time.monotonic()

    def _new_mount(self):
        controller = Controller(clock=lambda:self.elapsed)
        controller.connect(SimulatedTransport(clock=lambda:self.elapsed))
        for _ in range(3):
            controller.tick()
        controller.arm(0, 0)
        controller.tick()
        controller.laser(True)
        controller.tick()
        return controller, Tracker(controller, clock=lambda:self.elapsed)

    def _positions(self, models, lat, lon, moment, minimum, mode, alignment):
        key = (lat, lon, minimum, mode, alignment)
        prior = self.position_cache.get(key)
        if prior is not None and 0 <= (moment-prior[0]).total_seconds() < .8:
            return prior
        rows = []
        for satellite in models.values():
            try:
                az, el, distance = satellite.position(lat, lon, moment)
                if el >= minimum:
                    rows.append((satellite, az, el, distance))
            except ValueError:
                continue
        rows = tuple(rows)
        ranked = rank_candidates(rows, mode, alignment, models)
        value = moment, rows, ranked
        self.position_cache[key] = value
        return value

    def step(self, request, models, revision, snapshot=None):
        self.last_access = time.monotonic()
        moment = parse_utc(request['time'])
        sites = request.get('stations')
        if not isinstance(sites, list) or not 1 <= len(sites) <= 100:
            raise ValueError('Use one to 100 virtual pointers.')
        identifiers = set()
        for site in sites:
            observer_coordinates(site['lat'], site['lon'])
            if type(site['id']) is not int or not 1 <= site['id'] <= 100 or site['id'] in identifiers:
                raise ValueError('Pointer IDs must be unique integers from one to 100.')
            identifiers.add(site['id'])
            if site.get('pinned') is not None and type(site['pinned']) is not int:
                raise ValueError('Invalid pinned target.')
        mode = request.get('mode', 'ranked')
        if mode not in ('ranked', 'nearest', 'highest', 'hold', 'shared', 'selected'):
            raise ValueError('Unknown assignment mode.')
        settings = snapshot['settings'] if snapshot else request
        alignment = Alignment(settings.get('reference_azimuth', 90), settings.get('clockwise', False))
        speed = validate_target(0, 0, settings.get('speed', DEFAULT_SPEED))[2]
        gap = float(settings.get('gap_wait_seconds', GAP_WAIT_SECONDS))
        minimum = float(request.get('min_elevation', 0))
        if not math.isfinite(gap) or not 0 <= gap <= 60 or not math.isfinite(minimum) or not 0 <= minimum <= 60:
            raise ValueError('Invalid gap window or minimum elevation.')
        actual_id = sites[0]['id'] if snapshot else None
        if snapshot:
            moment = parse_utc(snapshot['observer']['time'])
            mode = {'nearest_distance':'ranked', 'nearest_zenith':'highest', 'selected':'selected'}[settings['mode']]
            minimum = 0
        reference = snapshot['observer'] if snapshot else request.get('reference', sites[0])
        reference_lat, reference_lon = observer_coordinates(reference['lat'], reference['lon'])
        distinct = bool(request.get('distinct', True)) or mode == 'ranked'
        following = not snapshot or (snapshot['tracking']['active'] and snapshot['observer']['live']
                                     and snapshot['device']['connected'] and snapshot['device']['ready']
                                     and (snapshot['device'].get('pose') or {}).get('mode') in {'HOLD', 'MOVING'})
        key = (revision, tuple((s['id'], s['lat'], s['lon'], s.get('enabled', True), s.get('pinned')) for s in sites),
               alignment, gap, minimum, mode, distinct, reference_lat, reference_lon,
               snapshot['session'] if snapshot else None)
        delta = 0 if self.moment is None else (moment-self.moment).total_seconds()
        # Seeking/reconnecting starts a new virtual session; it cannot move hardware.
        if key != self.key or delta < 0 or delta > 3:
            self.key, self.elapsed, self.position_cache = key, 0., {}
            self.mounts = {s['id']:self._new_mount() for s in sites if s['id'] != actual_id}
            delta = 0
        # Pump the same heartbeat and 20 ms ramp used by the desktop demo.
        remaining = delta
        while remaining > 1e-9:
            step = min(.02, remaining)
            self.elapsed += step
            for controller, _ in self.mounts.values():
                controller.tick()
            remaining -= step
        self.moment = moment
        used, result = set(), []
        if snapshot:
            actual = real_pointer(actual_id, snapshot)
            result.append(actual)
            if actual.get('target_id') is not None and distinct:
                used.add(actual['target_id'])
        # Reserve short-gap targets before assigning the remaining distance ranks.
        reservations = {tracker.target_id:identifier for identifier, (_, tracker) in self.mounts.items()
                        if tracker.active and tracker.gap_plan is not None}
        shared_id = None
        for site in sites:
            identifier = site['id']
            if identifier == actual_id:
                continue
            controller, tracker = self.mounts[identifier]
            laser = (snapshot['device'].get('laser') or {}) if snapshot else {}
            requested = bool(laser.get('laser_requested', False)) if snapshot else True
            blank = bool(laser.get('blank_on_slew', True)) if snapshot else bool(request.get('blank_on_slew', True))
            inhibited = bool(laser.get('laser_inhibited', False)) if snapshot else False
            if not controller.pending and controller.state.laser_inhibited != inhibited:
                controller.laser_inhibit(inhibited)
                controller.tick()
            if not controller.pending and (controller.state.laser_requested != requested or controller.state.blank_on_slew != blank):
                controller.laser(requested, blank)
                controller.tick()
            wanted = site.get('pinned')
            if mode == 'selected':
                wanted = settings.get('selected')
            elif mode == 'shared':
                wanted = shared_id
            elif mode == 'hold' and tracker.target_id is not None:
                satellite = models.get(tracker.target_id)
                try:
                    if satellite and satellite.position(site['lat'], site['lon'], moment)[1] >= 0:
                        wanted = tracker.target_id
                except ValueError:
                    pass
            tracker_mode = ('selected' if wanted is not None else
                            'nearest_distance' if mode in ('nearest', 'ranked') else 'nearest_zenith')
            above_minimum = True
            if wanted in models and minimum > 0:
                try:
                    above_minimum = models[wanted].position(site['lat'], site['lon'], moment)[1] >= minimum
                except ValueError:
                    pass  # Let Tracker report unavailable orbit data.
            if not following or not site.get('enabled', True) or not above_minimum or (mode == 'selected' and wanted is None):
                if tracker.active:
                    tracker.stop('Target below elevation limit' if not above_minimum else
                                 'Following stopped in servo app' if snapshot else 'Pointer disabled')
                    controller.tick()
            else:
                if not tracker.active or tracker.mode != tracker_mode or (tracker_mode == 'selected' and tracker.selected != wanted):
                    tracker.start(tracker_mode, selected=wanted)
                lat, lon = (reference_lat, reference_lon) if mode == 'ranked' else (site['lat'], site['lon'])
                positioned_at, positions, ranked = (moment, (), ()) if tracker_mode == 'selected' else self._positions(
                    models, lat, lon, moment, minimum, tracker_mode, alignment)
                excluded = used | {norad for norad, owner in reservations.items() if owner != identifier} if distinct and mode != 'shared' else set()
                tracker.tick(satellites=models, positions=positions, positions_time=positioned_at,
                             latitude=site['lat'], longitude=site['lon'], moment=moment, alignment=alignment,
                             speed=speed, gap_wait_seconds=gap, candidate_order=ranked, excluded_ids=excluded)
                controller.tick()
                if tracker.target_id is not None:
                    used.add(tracker.target_id)
                    if mode == 'shared':
                        shared_id = tracker.target_id
            result.append(pointer_state(identifier, controller, tracker, alignment))
        return dict(time=moment.isoformat(), revision=revision, pointers=result)


class SimulationSessions:
    """Bounded per-tab state; independent viewers do not retarget one another."""
    def __init__(self):
        self.sessions = {}

    def step(self, request, models, revision, snapshot=None):
        token = request.get('session', '')
        if not isinstance(token, str) or not 8 <= len(token) <= 64 or not token.isalnum():
            raise ValueError('Invalid viewer session.')
        now = time.monotonic()
        self.sessions = {key:value for key, value in self.sessions.items() if now-value.last_access < 300}
        if token not in self.sessions:
            if len(self.sessions) >= 8:
                oldest = min(self.sessions, key=lambda key:self.sessions[key].last_access)
                del self.sessions[oldest]
            self.sessions[token] = MountSimulation()
        return self.sessions[token].step(request, models, revision, snapshot)
