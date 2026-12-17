// Pure geometry and assignment logic; all coordinates are Earth-fixed kilometres.
export const EARTH_KM = 6378.137;
export const E2 = 6.69437999014e-3;
export const DEFAULT_FIELD = {lat: 53.073635, lon: 8.806422, rows: 6, columns: 6, spacing: 8, height: 1.25};
export const DEFAULT_BEAM_COLOR = '#54f58a';
export const MOUNT_COLOR = '#a8a8a8';
export const INDOOR_DEFAULTS = {ceilingHeight: 3.6, trailSeconds: 8, trailColor: DEFAULT_BEAM_COLOR,
  trailMm: 170, roomTransparency: 0, stopAtCeiling: true};
export const radians = degrees => degrees * Math.PI / 180;
export const degrees = angle => angle * 180 / Math.PI;
export const length = vector => Math.hypot(...vector);
export const subtract = (a, b) => a.map((v, i) => v - b[i]);

export function groundPosition(lat, lon, altitude = 0) {
  const p = radians(lat), l = radians(lon);
  const n = EARTH_KM / Math.sqrt(1 - E2 * Math.sin(p) ** 2);
  return [(n + altitude) * Math.cos(p) * Math.cos(l), (n + altitude) * Math.cos(p) * Math.sin(l),
    (n * (1 - E2) + altitude) * Math.sin(p)];
}

export function localAxes(station) {
  const p = radians(station.lat), l = radians(station.lon);
  return {up: [Math.cos(p) * Math.cos(l), Math.cos(p) * Math.sin(l), Math.sin(p)],
    north: [-Math.sin(p) * Math.cos(l), -Math.sin(p) * Math.sin(l), Math.cos(p)],
    east: [-Math.sin(l), Math.cos(l), 0]};
}

export function lookAt(station, position) {
  const d = subtract(position, groundPosition(station.lat, station.lon, (station.heightM || 0) / 1000));
  const axes = localAxes(station);
  const dot = a => a.reduce((sum, v, i) => sum + v * d[i], 0);
  const east = dot(axes.east), north = dot(axes.north), up = dot(axes.up);
  return {az: (degrees(Math.atan2(east, north)) + 360) % 360,
    el: degrees(Math.atan2(up, Math.hypot(east, north))), range: length(d)};
}

export function geodetic(position) {
  const [x, y, z] = position, radius = Math.hypot(x, y);
  const lon = degrees(Math.atan2(y, x));
  if (radius < 1e-8) return {lat: Math.sign(z) * 90, lon, altitude: Math.abs(z) - EARTH_KM * Math.sqrt(1 - E2)};
  let lat = Math.atan2(z, radius * (1 - E2)), altitude = 0;
  for (let i = 0; i < 8; i++) {
    const n = EARTH_KM / Math.sqrt(1 - E2 * Math.sin(lat) ** 2);
    altitude = radius / Math.cos(lat) - n;
    lat = Math.atan2(z, radius * (1 - E2 * n / (n + altitude)));
  }
  return {lat: degrees(lat), lon, altitude};
}

export const toWorld = p => [p[0] / EARTH_KM, p[2] / EARTH_KM, -p[1] / EARTH_KM];
export const fromWorld = p => [p[0] * EARTH_KM, -p[2] * EARTH_KM, p[1] * EARTH_KM];

export function fieldConfig(values = {}) {
  const field = {...DEFAULT_FIELD, ...values};
  for (const [name, low, high] of [['lat', -90, 90], ['lon', -180, 180], ['rows', 1, 100], ['columns', 1, 100]]) {
    if (!Number.isFinite(field[name]) || field[name] < low || field[name] > high) throw new Error(`Invalid field ${name}.`);
  }
  if (!Number.isInteger(field.rows) || !Number.isInteger(field.columns)) throw new Error('Rows and columns must be whole numbers.');
  if (field.rows * field.columns > 100) throw new Error('Use up to 100 pointers.');
  for (const name of ['spacing', 'height']) {
    if (!Number.isFinite(field[name]) || field[name] <= 0) throw new Error(`Field ${name} must be a positive number.`);
  }
  return field;
}

export function fieldStations(values = {}) {
  const field = fieldConfig(values), center = groundPosition(field.lat, field.lon), axes = localAxes(field);
  return Array.from({length: field.rows * field.columns}, (_, i) => {
    const eastM = (i % field.columns - (field.columns - 1) / 2) * field.spacing;
    const northM = (Math.floor(i / field.columns) - (field.rows - 1) / 2) * field.spacing;
    const xyz = center.map((v, axis) => v + (eastM * axes.east[axis] + northM * axes.north[axis]) / 1000);
    const geo = geodetic(xyz);
    return {id: i + 1, name: `Pointer ${String(i + 1).padStart(2, '0')}`, lat: geo.lat, lon: geo.lon,
      eastM, northM, heightM: field.height, color: MOUNT_COLOR, enabled: true, pinned: null};
  });
}

export function toLocal(position, reference) {
  const d = subtract(position, groundPosition(reference.lat, reference.lon)), axes = localAxes(reference);
  const dot = v => v.reduce((sum, n, i) => sum + n * d[i], 0) * 1000;
  return [dot(axes.east), dot(axes.up), -dot(axes.north)];
}

export function fromLocal(position, reference) {
  const origin = groundPosition(reference.lat, reference.lon), axes = localAxes(reference);
  return origin.map((value, i) => value + (position[0] * axes.east[i] + position[1] * axes.up[i] - position[2] * axes.north[i]) / 1000);
}

export function skyVisibility(positions, observer) {
  const origin = groundPosition(observer.lat, observer.lon), up = localAxes(observer).up;
  return positions.map(position => position.reduce((dot, value, i) => dot + (value - origin[i]) * up[i], 0) >= 0);
}

export function interpolateFrames(frames, milliseconds) {
  const offset = (milliseconds - Date.parse(frames.start)) / 1000 / frames.step;
  if (offset < -1e-6 || offset > frames.duration / frames.step + 1e-6) return null;
  const index = Math.min(Math.floor(Math.max(0, offset)), frames.duration / frames.step);
  const t = Math.max(0, offset - index);
  return frames.satellites.map(sat => {
    const a = sat.positions[index], b = sat.positions[Math.min(index + 1, sat.positions.length - 1)];
    return a.map((value, axis) => value + (b[axis] - value) * t);
  });
}

export function assignTargets(stations, satellites, positions, options, previous = new Map()) {
  const active = stations.filter(s => s.enabled);
  if (options.mode === 'ranked') {
    if (!active.length) return new Map();
    const reference = options.reference || active[0];
    const rows = satellites.map((sat, index) => ({sat, index, ...lookAt(reference, positions[index])}))
      .filter(row => Number.isFinite(row.range) && row.el >= options.minElevation)
      .sort((a, b) => a.range - b.range || a.sat.id - b.sat.id);
    const result = new Map();
    active.forEach((station, i) => {
      const row = rows[i];
      if (!row) return;
      const local = lookAt(station, positions[row.index]);
      if (local.el >= options.minElevation) result.set(station.id, {...row, ...local, rank: i + 1, rankedRange: row.range});
    });
    return result;
  }
  const candidates = station => satellites.map((sat, index) => ({sat, index, ...lookAt(station, positions[index])}))
    .filter(row => Number.isFinite(row.el) && row.el >= options.minElevation);
  const ranked = new Map(active.map(s => [s.id, candidates(s)]));
  const result = new Map(), used = new Set();
  if (options.mode === 'shared') {
    const shared = satellites.map((sat, index) => {
      const rows = active.map(s => ranked.get(s.id).find(r => r.index === index)).filter(Boolean);
      return {sat, rows, count: rows.length, score: rows.reduce((sum, r) => sum + r.el, 0)};
    }).sort((a, b) => b.count - a.count || b.score - a.score || a.sat.id - b.sat.id)[0];
    for (const station of active) {
      const row = ranked.get(station.id).find(r => r.sat.id === shared?.sat.id);
      if (row) result.set(station.id, row);
    }
    return result;
  }
  // Reserve explicit choices and existing held targets before filling free stations.
  for (const station of active) {
    const id = station.pinned ?? (options.mode === 'hold' ? previous.get(station.id) : null);
    const row = ranked.get(station.id).find(r => r.sat.id === id && (!options.distinct || !used.has(id)));
    if (row) { result.set(station.id, row); used.add(id); }
  }
  for (const station of active) {
    if (result.has(station.id) || station.pinned != null) continue;
    const rows = ranked.get(station.id).filter(r => !options.distinct || !used.has(r.sat.id));
    rows.sort(options.mode === 'nearest' ? (a, b) => a.range - b.range || a.sat.id - b.sat.id
      : (a, b) => b.el - a.el || a.sat.id - b.sat.id);
    if (rows.length) { result.set(station.id, rows[0]); used.add(rows[0].sat.id); }
  }
  return result;
}

export function layoutField(values = {}, scenario = 'single') {
  if (!['single', 'array'].includes(scenario)) throw new Error('Choose Single or Array.');
  const field = fieldConfig(values);
  return scenario === 'single' ? {...field, rows: 1, columns: 1} : field;
}

export function makeScenario(name = 'single', values = {}) {
  const field = layoutField(values, name), stations = fieldStations(field);
  if (name === 'single') Object.assign(stations[0], {lat: field.lat, lon: field.lon});
  return stations;
}
