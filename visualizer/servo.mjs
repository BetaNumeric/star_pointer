import {groundPosition, localAxes, lookAt, radians} from './model.mjs';

export const LINK_TIMEOUT_MS = 3000;

export function pointAlong(station, azimuth, elevation, distance = 500) {
  const origin = groundPosition(station.lat, station.lon, (station.heightM || 0) / 1000);
  const axes = localAxes(station), az = radians(azimuth ?? 0), el = radians(elevation);
  return origin.map((v, i) => v + distance * (Math.cos(el) * Math.sin(az) * axes.east[i]
    + Math.cos(el) * Math.cos(az) * axes.north[i] + Math.sin(el) * axes.up[i]));
}

// Keep one existing stand at the observer, without adding a duplicate in odd grids.
export function syncStations(stations, observer) {
  const result = stations.map(s => ({...s}));
  const first = result[0];
  const center = result.reduce((a, b) => Math.hypot(b.eastM || 0, b.northM || 0) < Math.hypot(a.eastM || 0, a.northM || 0) ? b : a, first);
  if (center !== first) Object.assign(center, {lat: first.lat, lon: first.lon, eastM: first.eastM, northM: first.northM});
  Object.assign(first, {lat: observer.lat, lon: observer.lon, eastM: 0, northM: 0, name: 'Servo pointer'});
  return result;
}

export function mountAssignments(stations, satellites, positions, snapshot) {
  const objects = [...satellites], vectors = [...positions], rows = new Map();
  for (const sat of snapshot.satellites || []) {
    let index = objects.findIndex(s => s.id === sat.id);
    if (index < 0) { index = objects.length; objects.push({...sat, positions: [sat.position]}); vectors.push(sat.position); }
    else vectors[index] = sat.position;
  }
  for (const pose of snapshot.pointers || []) {
    const station = stations.find(s => s.id === pose.id);
    if (!station || !station.enabled || !pose.enabled || !Number.isFinite(pose.el)) continue;
    const index = objects.findIndex(s => s.id === pose.target_id);
    const hasTarget = index >= 0;
    const target = hasTarget ? lookAt(station, vectors[index]) : {range: 0};
    rows.set(station.id, {...pose, index, range: target.range, hasTarget, beam_on: pose.laser_on ?? true,
      sat: hasTarget ? objects[index] : {id: -station.id, name: 'Direction', positions: []},
      beamPosition: pointAlong(station, pose.az, pose.el, target.range || 500)});
  }
  return {satellites: objects, positions: vectors, assignments: rows};
}

export function linkFresh(receivedAt, now) {
  return Number.isFinite(receivedAt) && now - receivedAt <= LINK_TIMEOUT_MS;
}

export class PoseBuffer {
  clear() { this.previous = this.current = null; }

  push(pointers, at, key = '') {
    this.previous = this.current && this.current.key === key && at - this.current.at <= 1000 ? this.current : null;
    this.current = {pointers, at, key};
  }

  sample(now, alignment, smooth = true) {
    if (!this.current) return [];
    const previous = this.previous, current = this.current;
    const span = previous ? current.at - previous.at : 0;
    const alpha = span > 0 ? Math.max(0, Math.min(1, (now - 250 - previous.at) / span)) : 1;
    return current.pointers.map(pose => {
      const prior = previous?.pointers.find(p => p.id === pose.id);
      if (!smooth || pose.mode !== 'MOVING' || !pose.enabled || !prior?.enabled || pose.laser_on !== prior.laser_on ||
          ![pose.pan, pose.tilt, prior.pan, prior.tilt].every(Number.isFinite)) return pose;
      const pan = prior.pan + (pose.pan - prior.pan) * alpha;
      const tilt = prior.tilt + (pose.tilt - prior.tilt) * alpha;
      const az = tilt === 0 ? null : (alignment.reference_azimuth + (alignment.clockwise ? pan : -pan) + (tilt < 0 ? 180 : 0) + 360) % 360;
      return {...pose, pan, tilt, az, el: 90 - Math.abs(tilt)};
    });
  }
}
