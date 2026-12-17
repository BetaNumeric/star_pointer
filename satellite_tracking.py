"""Continuous satellite targets for the existing acknowledged MOVE protocol.

The caller owns the live clock, observing context and controller heartbeat.
This module never enables or resumes a device and does not touch Tk.
"""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from datetime import timedelta
from dataclasses import dataclass
import math
from threading import Event
import time

from astronomy import observer_coordinates
from controller import validate_target
from satellites import utc
from sky_geometry import Alignment, UnreachableDirection, sky_to_mount


TRACKING_MODES = ("selected", "nearest_zenith", "nearest_distance")
UPDATE_SECONDS = .2
MAX_SNAPSHOT_AGE = 2.0
LOOKAHEAD_SECONDS = (0, .25, .5, .75, 1.0)
TARGET_DEADBAND = .02
GAP_WAIT_SECONDS = 15.0


@dataclass(frozen=True)
class GapReturn:
    norad: int
    at: object
    angles: tuple
    deadline: object


class _OrbitUnavailable(ValueError):
    pass


def rank_candidates(positions, mode, alignment, satellites, cooperate=None):
    """Order reachable positioned objects using the automatic tracking rules."""
    rows = []
    for index, (satellite, azimuth, elevation, distance) in enumerate(positions):
        if cooperate is not None and index % 128 == 0:
            cooperate()
        if (satellite.norad not in satellites or not all(math.isfinite(value)
                for value in (azimuth, elevation, distance)) or not 0 <= elevation <= 90
                or distance < 0):
            continue
        try:
            sky_to_mount(azimuth, elevation, alignment)
        except ValueError:
            continue
        order = ((-elevation, distance, satellite.norad) if mode == "nearest_zenith"
                 else (distance, -elevation, satellite.norad))
        rows.append((order, satellite.norad))
    rows.sort()
    return tuple(norad for _, norad in rows)


def _solution(satellite, latitude, longitude, moment, alignment, preferred_pan, speed):
    """Check one second of sampled coverage and axis rates before commanding.

    The samples catch travel limits, changes between tilt branches, and fast
    pan rotation near the zenith. They cover only the next second of a pass.
    """
    first = previous = None
    pan = preferred_pan
    for seconds in LOOKAHEAD_SECONDS:
        try:
            azimuth, elevation, _ = satellite.position(
                latitude, longitude, moment+timedelta(seconds=seconds))
        except ValueError as exc:
            raise _OrbitUnavailable(str(exc)) from exc
        if not math.isfinite(elevation) or not 0 <= elevation <= 90:
            if math.isfinite(elevation) and elevation < 0:
                raise UnreachableDirection("Satellite is below the horizon.")
            raise _OrbitUnavailable("Satellite elevation is invalid.")
        try:
            current = sky_to_mount(azimuth, elevation, alignment, preferred_pan=pan)
        except UnreachableDirection:
            raise
        except ValueError as exc:
            raise _OrbitUnavailable(str(exc)) from exc
        if previous is not None:
            required = max(abs(current[axis]-previous[axis])/.25 for axis in (0, 1))
            if required > speed+1e-6:
                raise UnreachableDirection("Required servo speed exceeds the selected speed.")
        if first is None:
            first = current
        previous, pan = current, current[0]
    return first


def find_reentry(satellite, latitude, longitude, moment, alignment, preferred_pan, speed,
                 wait_seconds=GAP_WAIT_SECONDS, cooperate=None):
    """First sampled, stably followable point across a short above-horizon gap."""
    if wait_seconds <= 0:
        return None
    deadline = moment+timedelta(seconds=wait_seconds)
    for index in range(int(math.ceil(wait_seconds/.25))+1):
        if cooperate is not None and index % 16 == 0:
            cooperate()
        future = min(deadline, moment+timedelta(seconds=index*.25))
        try:
            _, elevation, _ = satellite.position(latitude, longitude, future)
            if not math.isfinite(elevation) or elevation < 0:
                return None  # Never reserve a target through a horizon setting.
            if index == 0:
                continue
            angles = _solution(satellite, latitude, longitude, future, alignment, preferred_pan, speed)
        except _OrbitUnavailable:
            return None
        except UnreachableDirection:
            continue
        except ValueError:
            return None
        return GapReturn(satellite.norad, future, angles, deadline)
    return None


class GapSearch:
    """Keep the live control loop responsive while looking for re-entry."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gap-search")
        self.future = self.key = None
        self.cancelled = Event()
        self.retry_at = 0.

    def cancel(self):
        self.cancelled.set()
        self.key = None

    def close(self):
        self.cancel()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def poll(self, satellite, latitude, longitude, moment, alignment, pan, speed, wait_seconds):
        key = (id(satellite), latitude, longitude, alignment, speed, wait_seconds)
        if self.future is not None:
            if self.key != key:
                self.cancel()
            if not self.future.done():
                return True, None
            future, self.future = self.future, None
            if self.key == key:
                plan = future.result()
                self.retry_at = self.clock() + 2
                return False, plan
        if self.key == key and self.clock() < self.retry_at:
            return False, None
        self.key = key
        cancel = self.cancelled = Event()

        def search():
            def cooperate():
                if cancel.is_set():
                    raise CancelledError()
                time.sleep(.001)

            try:
                return find_reentry(satellite, latitude, longitude, moment, alignment, pan, speed,
                                    wait_seconds, cooperate)
            except CancelledError:
                return None

        self.future = self.executor.submit(search)
        return True, None


class Tracker:
    """Explicitly started, speed-limited tracking with a waiting state.

    A selected target can wait for a reachable portion of a pass. Nearest
    modes compare the entire positioned catalog, ignoring UI list filters.
    Device pauses, stale data and command errors end the session; start()
    must be called again after the user resolves them.
    """
    def __init__(self, controller, clock=time.monotonic, *, gap_search=None):
        self.controller, self.clock = controller, clock
        self.gap_search = gap_search
        self.active = False
        self.mode = "selected"
        self.selected = self.target_id = None
        self.status = "Tracking off"
        self.phase = "idle"
        self._last_update = float("-inf")
        self._last_target = None
        self._last_speed = None
        self._last_beam_mode = None
        self._acquired = False
        self._moving = False
        self._error_revision = 0
        self._ranked_key, self._ranked = None, ()
        self.gap_plan = None

    def start(self, mode, selected=None):
        if mode not in TRACKING_MODES:
            raise ValueError("Choose a satellite tracking mode.")
        if mode == "selected" and selected is None:
            raise ValueError("Select a satellite to follow first.")
        controller = self.controller
        if (not controller.transport or not controller.ready or controller.state is None
                or controller.state.mode not in {"HOLD", "MOVING"}):
            raise RuntimeError("Enable or resume the controller before starting tracking.")
        if controller.pending:
            raise RuntimeError("Wait for the previous command acknowledgement.")
        self.mode, self.selected = mode, selected
        self.target_id = selected if mode == "selected" else None
        self.active, self.phase = True, "waiting"
        self.status = "Waiting for a reachable satellite"
        self._last_update = float("-inf")
        self._last_target = None
        self._last_speed = None
        self._last_beam_mode = None
        self._acquired = False
        self._moving = controller.state.mode == "MOVING"
        self._error_revision = getattr(controller, "command_error_revision", 0)
        self._ranked_key, self._ranked = None, ()
        self.gap_plan = None

    def _halt(self):
        controller = self.controller
        state = controller.state
        blank_wait = (getattr(state, 'laser_requested', False) and getattr(state, 'blank_on_slew', True)
                      and self._last_beam_mode != 2)
        if ((self._moving or blank_wait) and controller.transport and controller.ready and controller.state is not None
                and controller.state.mode in {"HOLD", "MOVING"}):
            try:
                controller.stop(laser_off=False)
                self._last_beam_mode = 2
            except (RuntimeError, ValueError):
                # Controller handles failed writes by disconnecting; it must
                # never lead to another automatic MOVE or RESUME here.
                pass
        self._moving = False
        self._last_target = None
        self._last_speed = None
        self._acquired = False

    def stop(self, reason="Tracking stopped", halt=True):
        if self.gap_search is not None:
            self.gap_search.cancel()
        if halt:
            self._halt()
        else:
            self._moving = False
            self._last_target = None
            self._last_speed = None
            self._last_beam_mode = None
            self._acquired = False
        self.active, self.phase = False, "idle"
        self.status = reason
        self.target_id = None
        self.gap_plan = None

    def _wait(self, reason):
        self._halt()
        self.phase, self.status = "waiting", reason
        if self.mode != "selected":
            self.target_id = None
        self.gap_plan = None

    def _move_target(self, satellite, target, speed, dark=False):
        controller = self.controller
        error = max(abs(target[0]-controller.state.pan), abs(target[1]-controller.state.tilt))
        same = self.target_id == satellite.norad and self._last_target is not None
        caught_previous = same and max(abs(self._last_target[0]-controller.state.pan),
                                       abs(self._last_target[1]-controller.state.tilt)) <= .5
        close = error <= (.5 if same else .001)
        # Overlapping sky directions can use two pan angles 180° apart.
        # Treat a large pan jump as a new acquisition even for the same object.
        continuous = same and abs(target[0]-self._last_target[0]) < 90
        acquired = not dark and (close or (continuous and (self._acquired or caught_previous)))
        beam_mode = 2 if dark else 1 if acquired else 0
        changed = (self._last_target is None or self._last_speed != speed or self.target_id != satellite.norad or
                   self._last_beam_mode != beam_mode or
                   max(abs(target[axis]-self._last_target[axis]) for axis in (0, 1)) >= TARGET_DEADBAND)
        if changed:
            try:
                controller.move(*target, speed, beam_mode=beam_mode)
            except (ValueError, RuntimeError) as exc:
                self.stop("Tracking ended: " + str(exc))
                return False
            self._moving = True
            self._last_target, self._last_speed = target, speed
            self._last_beam_mode = beam_mode
        self._acquired = acquired
        self.target_id = satellite.norad
        aligned = error <= .5 if dark else acquired
        self.phase = "following" if aligned else "acquiring"
        self.status = ("Acquiring " if self.phase == "acquiring" else "Following ") + satellite.name
        return True

    def _bridge_gap(self, satellite, latitude, longitude, moment, alignment, speed, wait_seconds):
        """Keep the current identity, pre-position, then resume on re-entry."""
        preferred_pan = self.controller.state.pan
        plan = self.gap_plan
        if plan is None:
            try:
                _solution(satellite, latitude, longitude, moment, alignment, preferred_pan, speed)
                if self.gap_search is not None:
                    self.gap_search.cancel()
                return False
            except UnreachableDirection:
                if self.gap_search is None:
                    plan = find_reentry(satellite, latitude, longitude, moment, alignment, preferred_pan, speed,
                                        wait_seconds)
                else:
                    pending, plan = self.gap_search.poll(satellite, latitude, longitude, moment, alignment,
                                                         preferred_pan, speed, wait_seconds)
                    if pending:
                        self._halt()
                        self.phase = "gap_search"
                        self.status = f"Checking return for {satellite.name}"
                        return True
            except ValueError:
                return False
            if plan is None:
                return False
            self.gap_plan = plan
        try:
            if moment >= plan.at:
                target = _solution(satellite, latitude, longitude, moment, alignment, preferred_pan, speed)
                self.gap_plan = None
                self._move_target(satellite, target, speed)
                return True
            target = _solution(satellite, latitude, longitude, plan.at, alignment, preferred_pan, speed)
        except ValueError:
            # A failed or changed prediction must not extend the reservation.
            self.gap_plan = None
            return False
        if not self._move_target(satellite, target, speed, dark=True):
            return True
        remaining = max(0., (plan.at-moment).total_seconds())
        if self.phase == "following":
            self.phase = "gap_wait"
            self.status = f"Waiting at re-entry for {satellite.name} · ~{remaining:.0f} s"
        else:
            self.phase = "repositioning"
            self.status = f"Repositioning for {satellite.name} · returns in ~{remaining:.0f} s"
        return True

    def _rank(self, positions, positions_time, alignment, satellites):
        key = (id(positions), positions_time, alignment, self.mode)
        if key != self._ranked_key:
            self._ranked = rank_candidates(positions, self.mode, alignment, satellites)
            self._ranked_key = key
        return self._ranked

    def tick(self, *, satellites, positions, positions_time, latitude, longitude, moment, alignment, speed,
             gap_wait_seconds=GAP_WAIT_SECONDS, candidate_order=None, excluded_ids=(), keep_target_on_delay=False):
        """Advance tracking; virtual arrays can share ranked candidates and reserve IDs."""
        if not self.active:
            return
        controller = self.controller
        if (not controller.transport or not controller.ready or controller.state is None
                or controller.state.mode not in {"HOLD", "MOVING"}):
            if controller.ready and controller.transport and controller.state is not None:
                state = controller.state
                cause = (f"Uno paused ({state.reason})" if state.mode == "PAUSED"
                         else f"Uno reported {state.mode}")
            else:
                cause = "controller disconnected"
            self.stop(f"Tracking ended: {cause}. Start tracking again when ready.")
            return
        if getattr(controller, "command_error_revision", 0) != self._error_revision:
            error = getattr(controller, "command_error", "Command rejected")
            self.stop("Tracking ended: " + (error or "command rejected"))
            return
        try:
            latitude, longitude = observer_coordinates(latitude, longitude)
            moment = utc(moment)
            speed = validate_target(0, 0, speed)[2]
            gap_wait_seconds = float(gap_wait_seconds)
            if not math.isfinite(gap_wait_seconds) or not 0 <= gap_wait_seconds <= 60:
                raise ValueError("Gap window must be between 0 and 60 seconds.")
            if not isinstance(alignment, Alignment):
                raise ValueError("Supply a valid mount alignment.")
        except (ValueError, TypeError) as exc:
            self.stop("Tracking ended: " + str(exc))
            return
        if self.mode != "selected":
            try:
                age = None if positions_time is None else abs((moment-utc(positions_time)).total_seconds())
            except (ValueError, TypeError) as exc:
                self.stop("Tracking ended: " + str(exc))
                return
            if age is None or age > MAX_SNAPSHOT_AGE:
                # The ranking is stale. An already selected target can still
                # use a live orbit solution while the next ranking is prepared.
                if keep_target_on_delay and self.target_id in satellites:
                    candidate_order = (self.target_id,)
                elif age is None or keep_target_on_delay:
                    self._wait("Waiting for current satellite positions")
                    return
                else:
                    self.stop("Tracking ended: satellite positions are over 2 seconds old.")
                    return
        if controller.pending or self.clock()-self._last_update < UPDATE_SECONDS-1e-9:
            return
        self._last_update = self.clock()
        preferred_pan = controller.state.pan
        current_id = self.selected if self.mode == "selected" else self.target_id
        if gap_wait_seconds > 0 and current_id in satellites and current_id not in excluded_ids:
            if self._bridge_gap(satellites[current_id], latitude, longitude, moment, alignment, speed, gap_wait_seconds):
                return
        else:
            self.gap_plan = None
        if self.mode == "selected":
            if self.selected in excluded_ids:
                self._wait("Waiting: target is assigned to another pointer")
                return
            if self.selected not in satellites:
                self.stop("Tracking ended: selected satellite is missing from this catalog.")
                return
            candidates = (self.selected,)
        else:
            candidates = (candidate_order if candidate_order is not None else
                          self._rank(positions, positions_time, alignment, satellites))
        reason = "Waiting for a reachable satellite at the selected servo speed"
        unavailable = 0
        geometry_blocked = False
        for norad in candidates:
            if norad in excluded_ids:
                continue
            satellite = satellites.get(norad)
            if satellite is None:
                continue
            try:
                target = _solution(satellite, latitude, longitude, moment, alignment, preferred_pan, speed)
            except _OrbitUnavailable as exc:
                if self.mode == "selected":
                    self.stop("Tracking ended: " + str(exc))
                    return
                unavailable += 1
                continue
            except UnreachableDirection as exc:
                geometry_blocked = True
                reason = "Waiting: " + str(exc)
                continue
            self._move_target(satellite, target, speed)
            return
        if unavailable and not geometry_blocked:
            self.stop("Tracking ended: orbit data is unavailable for the current candidates.")
        else:
            self._wait(reason)
