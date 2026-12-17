// One camera in field-relative metres, from human eye height to the whole Earth.
import {EARTH_KM, E2, fromLocal, toLocal, groundPosition, geodetic} from './model.mjs';
import {EYE_HEIGHT, LOOK_LIMIT, initialWalker, moveWalker, turnWalker, updateJump} from './walk.mjs';

export const EARTH_METRES = EARTH_KM * 1000;
export const MIN_RANGE = EYE_HEIGHT;
export const MAX_RANGE = EARTH_METRES * 24;
const clamp = (v, low, high) => Math.max(low, Math.min(high, v));
const mix = (a, b, t) => a + (b - a) * t;
const dot = (a, b) => a.reduce((sum, value, i) => sum + value * b[i], 0);
const angleBetween = (a, b) => Math.atan2(Math.sin(b - a), Math.cos(b - a));
const maximumPolar = range => Math.min(Math.PI - .08, Math.acos(-Math.min(1, range / (2 * EARTH_METRES))) - .08);
export const smooth = (low, high, value) => {
  const t = clamp((value - low) / (high - low), 0, 1);
  return t * t * (3 - 2 * t);
};
export const logBlend = (low, high, value) => smooth(Math.log(low), Math.log(high), Math.log(Math.max(value, low)));

export function presetRange(name, field) {
  if (name === 'walk') return MIN_RANGE;
  if (name === 'field') return Math.max(30, Math.max(field.rows - 1, field.columns - 1) * field.spacing * 1.6 + 20);
  if (name === 'regional') return 300_000;
  if (name === 'globe') return EARTH_METRES * 4;
  throw new Error('Unknown camera destination.');
}

export function cameraPose(range, yaw, polar, walker, field, freeLook = null, lookBlend = 1) {
  const amount = logBlend(MIN_RANGE, 25, range);
  const centre = toLocal([0, 0, 0], field);
  const planet = smooth(EARTH_METRES * 2, EARTH_METRES * 4, range);
  const focus = centre.map(value => value * planet);
  // Keep low orbits outside the Earth while allowing a full orbit at a distance.
  const angle = clamp(polar, .015, maximumPolar(range));
  const orbit = [focus[0] - Math.sin(yaw) * Math.sin(angle) * range,
    focus[1] + Math.cos(angle) * range, focus[2] + Math.cos(yaw) * Math.sin(angle) * range];
  const eye = [walker.x, walker.height, walker.z];
  let position = eye.map((value, i) => mix(value, orbit[i], amount));
  let ecef = fromLocal(position, field), geo = geodetic(ecef);
  const clearance = Math.min(EYE_HEIGHT, walker.height);
  if (geo.altitude * 1000 < clearance) {
    ecef = groundPosition(geo.lat, geo.lon, clearance / 1000);
    position = toLocal(ecef, field); geo = geodetic(ecef);
  }
  const forward = [Math.sin(walker.yaw) * Math.cos(walker.pitch), Math.sin(walker.pitch),
    -Math.cos(walker.yaw) * Math.cos(walker.pitch)];
  let target = eye.map((value, i) => mix(value + forward[i] * 10, focus[i], amount));
  if (freeLook) {
    const d = target.map((value, i) => value - position[i]);
    const baseYaw = Math.atan2(d[0], -d[2]), basePitch = Math.atan2(d[1], Math.hypot(d[0], d[2]));
    const heading = baseYaw + angleBetween(baseYaw, freeLook.yaw) * lookBlend;
    const pitch = mix(basePitch, freeLook.pitch, lookBlend);
    const direction = [Math.sin(heading) * Math.cos(pitch), Math.sin(pitch), -Math.cos(heading) * Math.cos(pitch)];
    target = position.map((value, i) => value + direction[i] * 10);
  }
  return {position, target, fov: mix(70, 45, logBlend(MIN_RANGE, 80, range)),
    altitude: Math.max(clearance, geo.altitude * 1000), range};
}

export function earthOccludes(camera, point) {
  const flatten = Math.sqrt(1 - E2);
  const a = [camera[0], camera[1], camera[2] / flatten];
  const d = [point[0] - camera[0], point[1] - camera[1], (point[2] - camera[2]) / flatten];
  const squared = dot(d, d);
  if (squared < 1e-18) return false;
  const last = Math.max(0, 1 - .00005 / Math.sqrt(squared));
  const t = clamp(-dot(a, d) / squared, 0, last);
  return dot(a.map((value, i) => value + d[i] * t), a.map((value, i) => value + d[i] * t)) < EARTH_KM ** 2 * (1 - 1e-11);
}

export class Navigation {
  constructor() {
    this.range = this.targetRange = MIN_RANGE;
    this.yaw = 0; this.polar = .95; this.flight = null; this.walking = true;
    this.freeLook = null; this.pose = null;
  }

  zoom(pixels, walker) {
    if (this.flight) {
      this.targetRange = this.range;
      if (this.freeLook && this.pose) this.freeLook = this.viewAngles();
    }
    this.flight = null;
    if (this.walking) this.yaw = walker.yaw;
    this.targetRange = clamp(this.targetRange * Math.exp(clamp(pixels, -500, 500) * .005), MIN_RANGE, MAX_RANGE);
    if (pixels < 0 && this.targetRange < MIN_RANGE * 1.2) this.targetRange = MIN_RANGE;
    if (this.targetRange > MIN_RANGE) this.walking = false;
  }

  drag(dx, dy, walker, look = false) {
    if (!dx && !dy) return;
    if (this.flight) {
      this.flight = null; this.targetRange = this.range;
      // Keep the visible direction when interrupting a partly recentered flight.
      if (this.freeLook && this.pose) this.freeLook = this.viewAngles();
    }
    if (this.walking) turnWalker(walker, dx, dy);
    else if (look || this.range < 25 || this.freeLook) {
      this.freeLook ??= this.viewAngles();
      this.freeLook.yaw += dx * .004;
      this.freeLook.pitch = clamp(this.freeLook.pitch - dy * .004, -LOOK_LIMIT, LOOK_LIMIT);
    }
    else {
      this.yaw += dx * .004;
      this.polar = clamp(clamp(this.polar, .015, maximumPolar(this.range)) - dy * .004, .015, maximumPolar(this.range));
      walker.yaw = this.yaw;
    }
  }

  viewAngles() {
    if (!this.pose) return {yaw: this.yaw, pitch: .16};
    const d = this.pose.target.map((value, i) => value - this.pose.position[i]);
    return {yaw: Math.atan2(d[0], -d[2]), pitch: Math.atan2(d[1], Math.hypot(d[0], d[2]))};
  }

  flyTo(name, field, walker, home = false) {
    const destination = presetRange(name, field);
    if (this.walking) this.yaw = walker.yaw;
    if (this.freeLook && this.pose) this.freeLook = this.viewAngles();
    this.targetRange = destination;
    if (!home && this.range === destination && name === 'walk') { this.flight = null; this.walking = true; return; }
    this.flight = {time: 0, duration: Math.max(.65, Math.min(3, Math.abs(Math.log(destination / this.range)) * .15)),
      start: Math.log(this.range), end: Math.log(destination),
      startPolar: this.polar, endPolar: name === 'walk' ? this.polar : .95,
      destination: name,
      home: home ? {start: {...walker}, end: initialWalker(field)} : null};
    this.walking = false;
  }

  update(seconds, walker, field, keys = new Set(), obstacles = [], bounds, fov) {
    const dt = Math.max(0, seconds);
    let lookBlend = 1;
    if (this.flight) {
      const flight = this.flight;
      flight.time += dt;
      const t = smooth(0, flight.duration, flight.time);
      if (flight.destination !== 'walk' || flight.home) lookBlend = 1 - t;
      this.range = Math.exp(mix(flight.start, flight.end, t));
      this.polar = mix(flight.startPolar, flight.endPolar, t);
      if (flight.home) {
        for (const key of ['x', 'z', 'pitch']) walker[key] = mix(flight.home.start[key], flight.home.end[key], t);
        const angle = Math.atan2(Math.sin(flight.home.end.yaw - flight.home.start.yaw), Math.cos(flight.home.end.yaw - flight.home.start.yaw));
        walker.yaw = flight.home.start.yaw + angle * t; this.yaw = walker.yaw;
      }
      if (flight.time >= flight.duration) {
        this.range = this.targetRange; this.flight = null;
        if (lookBlend === 0) this.freeLook = null;
      }
    } else {
      this.range = Math.exp(mix(Math.log(this.range), Math.log(this.targetRange), 1 - Math.exp(-dt / .18)));
      if (Math.abs(Math.log(this.range / this.targetRange)) < .0001) this.range = this.targetRange;
    }
    this.walking = !this.flight && this.range <= MIN_RANGE + .01 && this.targetRange <= MIN_RANGE;
    if (this.walking && this.freeLook) {
      walker.yaw = this.freeLook.yaw; walker.pitch = this.freeLook.pitch; this.freeLook = null;
    }
    if (this.walking) { moveWalker(walker, keys, dt, field, obstacles, bounds); this.yaw = walker.yaw; }
    updateJump(walker, keys, dt, this.walking, bounds?.maxEyeHeight);
    const pose = cameraPose(this.range, this.yaw, this.polar, walker, field, this.freeLook, lookBlend);
    pose.fov = fov ?? pose.fov;
    this.pose = pose;
    const stage = this.walking ? 'walk' : this.range < 2500 ? 'field' : this.range < 2_000_000 ? 'regional' : 'globe';
    return {...pose, walking: this.walking, stage, flying: Boolean(this.flight)};
  }
}
