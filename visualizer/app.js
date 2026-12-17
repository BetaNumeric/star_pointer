import {OrbitalScene} from './scene.js';
import {setupPanel} from './panel.mjs';
import {DEFAULT_BEAM_COLOR, DEFAULT_FIELD, INDOOR_DEFAULTS, fieldConfig, layoutField, makeScenario, interpolateFrames, assignTargets, lookAt, geodetic, skyVisibility} from './model.mjs';
import {linkFresh, mountAssignments, PoseBuffer, syncStations} from './servo.mjs';
import {STAR_REFRESH_MS} from './stars.mjs';
import {liveAircraftTime, visibleAircraft} from './aircraft.mjs';
import {utcInput, parseUtcInput} from './time.mjs';

const $ = id => document.getElementById(id);
const demoMode = globalThis.location && (document.documentElement.hasAttribute('data-demo') ||
  new URLSearchParams(location.search).has('demo'));
let demoRequest;
const state = {stations: makeScenario(), field: {...DEFAULT_FIELD}, scenario: 'single', selected: 1, mode: 'ranked', distinct: true,
  minElevation: 0, time: 0, playing: true, speed: 1, view: 'walk',
  sync: false, servoMotion: true, restoreServoMotion: false, mountSpeed: 60, gapWait: 15, referenceAzimuth: 90, clockwise: false, blankOnSlew: true,
  layers: {aircraft: true, aircraftLabels: false, aircraftPaths: false, stars: true, constellations: true, starLabels: false,
    satellites: true, allSatellites: false, paths: false, labels: false, satelliteLabels: false, grid: true,
    beamColor: DEFAULT_BEAM_COLOR, beamMm: 20, cameraFov: 70, indoor: false, trailRevision: 0,
    ...INDOOR_DEFAULTS, field: layoutField()}};
let scene, metadata, frames, nextFrames, assignments = new Map(), held = new Map();
let currentPositions = [], generation = 0, fetching = false, prefetching = false, prefetchError = '';
let origin = 0, inspected = null, lastUpdate = 0, previousTick = performance.now();
let panel;
const session = crypto.randomUUID().replaceAll('-', '');
let independentState, independentMetadata, servoState, servoReceived = -Infinity, syncGeneration = 0, syncFetching = false, lastSyncPoll = -Infinity;
let mounts, mountGeneration = 0, mountFetching = false, lastMountPoll = -Infinity, mountReceived = -Infinity;
let sceneSatellites = [], scenePositions = [];
const realPoses = new PoseBuffer(), virtualPoses = new PoseBuffer();
const inheritedSettings = ['time', 'playing', 'speed', 'mode', 'minElevation', 'servoMotion', 'mountSpeed',
  'gapWait', 'referenceAzimuth', 'clockwise', 'blankOnSlew', 'distinct', 'restoreServoMotion'];
let dataPending = false, dataTask = Promise.resolve();
let starFetching = false, starRetryAt = -Infinity;
let aircraftKey = null, aircraftGeneration = 0, aircraftFetching = false, aircraftPoll = -Infinity;
let playbackRelease = Promise.resolve(), timeDraft = false;
let previousSceneTime = null;
const station = () => state.stations.find(s => s.id === state.selected) || state.stations[0];
const iso = time => new Date(time).toISOString();
const clock = time => iso(time).slice(0, 19).replace('T', ' ');
const coordinate = (value, positive, negative) => `${Math.abs(value).toFixed(4)}° ${value >= 0 ? positive : negative}`;

function message(text = '') {
  $('message').textContent = text; $('message').hidden = !text;
}

async function json(url, body, timeout = 30000) {
  if (demoRequest) return demoRequest(url, body);
  let response;
  const abort = new AbortController(), timer = setTimeout(() => abort.abort(), timeout);
  try {
    response = await fetch(url, {...(body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {}), signal: abort.signal});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Could not load orbit data.');
    return data;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('Local server is taking too long. Waiting to reconnect.');
    if (error instanceof TypeError) throw new Error('Local server offline. Restart the visualizer.');
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

function resetMounts() {
  mountGeneration++; mounts = null; mountFetching = false; mountReceived = -Infinity; lastMountPoll = -Infinity;
  virtualPoses.clear();
}

function updateMotionControls() {
  $('servo-motion').checked = state.servoMotion; $('servo-motion').disabled = state.sync;
  for (const id of ['mount-speed', 'gap-wait', 'mount-reference', 'mount-clockwise', 'blank-slew']) $(id).disabled = state.sync || !state.servoMotion;
  for (const id of ['play', 'now', 'timeline', 'speed', 'observing-time', 'set-time']) $(id).disabled = false;
  $('playback-note').hidden = !state.sync && state.speed === 1;
  $('playback-note').textContent = state.sync ? 'Editing playback switches to an independent view.'
    : `Fast playback uses direct pointing.${state.restoreServoMotion ? ' Servo motion returns at 1×.' : ''}`;
  for (const id of ['mode', 'elevation', 'distinct', 'pinned', 'field-lat', 'field-lon']) $(id).disabled = state.sync;
  for (const id of ['catalog', 'update-orbits']) $(id).disabled = state.sync || dataPending;
  if (!state.sync) updateAssignmentControls();
}

function disconnected(text) {
  servoState = null; mounts = null; state.layers.mountPoses = [];
  realPoses.clear(); virtualPoses.clear();
  $('sync-status').textContent = text; message(text);
}

function syncLayout(observer) {
  Object.assign(state.field, {lat: observer.lat, lon: observer.lon});
  $('field-lat').value = observer.lat; $('field-lon').value = observer.lon;
  rebuildLayout();
}

function rebuildLayout(pins = new Map(state.stations.map(s => [s.id, s.pinned]))) {
  state.layers.field = layoutField(state.field, state.scenario);
  state.stations = makeScenario(state.scenario, state.field);
  if (state.sync) state.stations = syncStations(state.stations, state.field);
  else for (const site of state.stations) site.pinned = pins.get(site.id) ?? null;
  if (!state.stations.some(s => s.id === state.selected)) state.selected = 1;
  renderStations(); updatePinned(); updateFocusReadout();
}

function setScenario(scenario) {
  const changed = state.scenario !== scenario;
  layoutField(state.field, scenario);
  state.scenario = scenario;
  rebuildLayout();
  if (changed) { held.clear(); resetMounts(); }
}

function reflectFieldForm() {
  for (const key of ['rows', 'columns', 'spacing', 'height', 'lat', 'lon']) $('field-' + key).value = state.field[key];
}

function applyField() {
  const before = state.layers.field;
  const next = {...state.field, height: Number($('field-height').value)};
  if (!state.sync) Object.assign(next, {lat: Number($('field-lat').value), lon: Number($('field-lon').value)});
  if (state.scenario === 'array') for (const key of ['rows', 'columns', 'spacing']) next[key] = Number($('field-' + key).value);
  state.field = fieldConfig(next);
  rebuildLayout(); reflectFieldForm();
  const moved = before.lat !== next.lat || before.lon !== next.lon;
  const resized = ['rows', 'columns', 'spacing'].some(key => before[key] !== state.layers.field[key]);
  if (resized) { held.clear(); resetMounts(); }
  if (moved) loadScene(state.time);
}

async function pollServo() {
  const token = syncGeneration;
  syncFetching = true; lastSyncPoll = performance.now();
  try {
    const data = await json('/api/servo', null, 3000);
    if (!state.sync || token !== syncGeneration) return;
    if (!data.online) { disconnected(data.error); return; }
    const changed = !servoState || servoState.session !== data.session || servoState.catalog_revision !== data.catalog_revision;
    const moved = !servoState || servoState.observer.lat !== data.observer.lat || servoState.observer.lon !== data.observer.lon;
    const clockDelta = servoState ? Date.parse(data.observer.time) - Date.parse(servoState.observer.time) : 0;
    const jumped = clockDelta < -1000 || clockDelta > 5000 || (servoState && servoState.observer.live !== data.observer.live);
    servoState = data; servoReceived = performance.now(); state.time = Date.parse(data.observer.time);
    realPoses.push([data.pointer], servoReceived, `${data.session}:${data.settings.reference_azimuth}:${data.settings.clockwise}:${data.observer.lat}:${data.observer.lon}`);
    state.playing = data.observer.live; state.speed = 1;
    state.minElevation = 0; $('elevation').value = '0'; $('elevation-label').value = '0°';
    $('sync-status').textContent = `${data.device.demo ? 'Demo' : 'Servo app'} · ${data.device.connected ? data.tracking.active ? data.tracking.status : data.device.pose?.mode || 'Connecting' : 'Controller disconnected'}`;
    $('mount-speed').value = data.settings.speed; $('gap-wait').value = data.settings.gap_wait_seconds;
    $('mount-reference').value = data.settings.reference_azimuth; $('mount-clockwise').checked = data.settings.clockwise;
    $('blank-slew').checked = data.device.laser?.blank_on_slew ?? true;
    state.mode = ({nearest_distance: 'ranked', nearest_zenith: 'highest', selected: 'selected'})[data.settings.mode];
    $('mode').value = state.mode;
    if (moved) syncLayout(data.observer);
    if (changed || moved || jumped) {
      frames = {start: data.observer.time, step: 10, duration: 120, satellites: []}; currentPositions = [];
      resetMounts(); updateMetadata(data.metadata); updateMotionControls();
      loadScene(state.time, true);
    }
    updatePlay();
  } catch {
    if (state.sync && token === syncGeneration) disconnected('Servo connection unavailable. Waiting to reconnect.');
  } finally {
    if (token === syncGeneration) syncFetching = false;
  }
}

async function setSync(enabled) {
  if (state.sync === enabled) return;
  const token = ++syncGeneration;
  syncFetching = false; servoState = null; resetMounts();
  realPoses.clear();
  generation++; fetching = false; prefetching = false; nextFrames = null;
  frames = null; currentPositions = []; state.layers.mountPoses = [];
  inspected = null; $('inspector').hidden = true;
  if (enabled) {
    independentState = {settings: Object.fromEntries(inheritedSettings.map(key => [key, state[key]])),
      location: {lat: state.field.lat, lon: state.field.lon}, pins: new Map(state.stations.map(s => [s.id, s.pinned]))};
    state.sync = true; state.servoMotion = true; state.restoreServoMotion = false; state.speed = 1; $('speed').value = '1';
    setScenario('single');
    updateMotionControls(); disconnected('Connecting to servo app…');
    await pollServo();
  } else {
    Object.assign(state, independentState.settings); state.sync = false;
    Object.assign(state.field, independentState.location);
    $('sync-status').textContent = 'Independent simulation';
    $('speed').value = String(state.speed);
    $('mount-speed').value = state.mountSpeed; $('gap-wait').value = state.gapWait;
    $('mount-reference').value = state.referenceAzimuth; $('mount-clockwise').checked = state.clockwise;
    $('blank-slew').checked = state.blankOnSlew;
    reflectFieldForm();
    $('elevation').value = state.minElevation; $('elevation-label').value = `${state.minElevation}°`;
    $('mode').value = state.mode;
    rebuildLayout(independentState.pins); updateMetadata(independentMetadata); updateMotionControls();
    try {
      await dataTask.catch(() => {});
      if (token !== syncGeneration || state.sync) return;
      const data = await json('/api/bootstrap');
      if (token !== syncGeneration || state.sync) return;
      const changed = ['group', 'downloaded', 'newest_epoch'].some(key => data[key] !== independentMetadata[key]);
      updateMetadata(data);
      await loadScene(changed ? Date.parse(data.default_time) : state.time, true);
    } catch (error) { if (token === syncGeneration) message(error.message); }
  }
}

async function independentPlayback() {
  if (state.sync) {
    $('sync-servo').checked = false;
    playbackRelease = setSync(false);
  }
  await playbackRelease;
}

function setPlaybackSpeed(speed) {
  if (speed !== 1 && state.servoMotion) {
    state.servoMotion = false; state.restoreServoMotion = true; resetMounts();
  } else if (speed === 1 && state.restoreServoMotion) {
    state.servoMotion = true; state.restoreServoMotion = false; resetMounts();
  }
  state.speed = speed; $('speed').value = String(speed); updateMotionControls();
}

async function seekTime(time, playing = state.playing, timelineOrigin = time) {
  await independentPlayback();
  state.time = time; state.playing = playing; origin = timelineOrigin; timeDraft = false;
  frames = nextFrames = null; currentPositions = []; scenePositions = []; sceneSatellites = [];
  assignments.clear(); state.layers.mountPoses = []; state.layers.skyVisibility = [];
  updateTimeReadouts();
  updatePlay(); await loadScene(time);
}

async function pollMounts() {
  const token = mountGeneration;
  mountFetching = true; lastMountPoll = performance.now();
  try {
    const data = await json('/api/mounts', {session, sync: state.sync, time: iso(state.time),
      stations: state.stations.map(s => ({id: s.id, lat: s.lat, lon: s.lon, enabled: s.enabled, pinned: s.pinned})),
      reference: state.scenario === 'array' ? state.field : state.stations[0], mode: state.mode, distinct: state.distinct,
      min_elevation: state.minElevation, speed: state.mountSpeed, gap_wait_seconds: state.gapWait,
      reference_azimuth: state.referenceAzimuth, clockwise: state.clockwise, blank_on_slew: state.blankOnSlew});
    if (token !== mountGeneration) return;
    if (state.sync && (!servoState || data.revision !== servoState.catalog_revision)) return;
    mounts = data; mountReceived = performance.now();
    virtualPoses.push(data.pointers, mountReceived);
  } catch (error) {
    if (token === mountGeneration) { mounts = null; message(error.message); }
  } finally {
    if (token === mountGeneration) mountFetching = false;
  }
}

function frameRequest(time) {
  return json('/api/frames', {time: iso(time), sync: state.sync,
    stations: [{lat: state.field.lat, lon: state.field.lon}],
    window: state.speed > 1 && !(demoMode && state.layers.allSatellites) ? 600 : 120,
    ...(demoMode ? {group: metadata.group} : {}),
    all_satellites: state.layers.allSatellites});
}

async function refreshStars() {
  if (!metadata || starFetching || performance.now() < starRetryAt || (!state.layers.stars && !state.layers.constellations)) return;
  if (state.layers.starData && (demoMode || Math.abs(state.time - Date.parse(state.layers.starData.epoch)) < STAR_REFRESH_MS)) return;
  const time = state.time; starFetching = true;
  try {
    const data = await json('/api/stars', {time: iso(time)});
    if (Math.abs(state.time - time) <= STAR_REFRESH_MS) state.layers.starData = data;
    $('star-status').hidden = true;
  } catch {
    $('star-status').textContent = 'Star data unavailable. Retrying…'; $('star-status').hidden = false;
    starRetryAt = performance.now() + 10000;
  } finally { starFetching = false; }
}

async function refreshAircraft(tick, retry = false) {
  if (demoMode) return;
  const live = liveAircraftTime(state.time, state.playing, state.speed, Date.now()) && (!state.sync || Boolean(servoState));
  state.layers.aircraftActive = state.layers.aircraft && live;
  const key = state.layers.aircraftActive ? `${state.field.lat},${state.field.lon}` : null;
  if (key !== aircraftKey) {
    aircraftKey = key; aircraftGeneration++; aircraftFetching = false; aircraftPoll = -Infinity;
    state.layers.aircraftData = null;
  }
  $('aircraft-status').hidden = !state.layers.aircraft;
  if (!state.layers.aircraftActive) {
    $('aircraft-status').textContent = 'Live aircraft need current time at 1×. Use Now.';
    $('retry-aircraft').hidden = true; return;
  }
  if (aircraftFetching || (!retry && tick - aircraftPoll < 1000)) return;
  const token = aircraftGeneration; aircraftFetching = true; aircraftPoll = tick;
  try {
    const data = await json('/api/aircraft', {lat: state.field.lat, lon: state.field.lon, radius_km: 100, time: iso(state.time), retry});
    if (token !== aircraftGeneration) return;
    state.layers.aircraftData = data;
    const rows = visibleAircraft(data, state.field, Date.now());
    $('aircraft-status').textContent = data.error || (data.paused ? 'Aircraft feed paused. Use Retry.' : rows.length
      ? `${rows.length} aircraft above horizon · 100 km` : data.pending ? 'Loading live aircraft…' : 'No recent aircraft above horizon · 100 km');
    $('retry-aircraft').hidden = !data.paused && !data.error;
    $('retry-aircraft').disabled = data.pending || data.retry_seconds > 0;
  } catch (error) {
    if (token === aircraftGeneration) $('aircraft-status').textContent = error.message;
  } finally { if (token === aircraftGeneration) aircraftFetching = false; }
}

async function loadScene(time, resetTimeline = false, displayOnly = false) {
  const token = ++generation;
  if (!displayOnly) { resetMounts(); state.layers.trailRevision++; }
  fetching = !displayOnly || !frames; nextFrames = null; prefetching = false; prefetchError = '';
  $('scene-status').textContent = 'Updating…';
  if (!frames) $('loading').hidden = false;
  try {
    const data = await frameRequest(time);
    if (token !== generation) return;
    frames = data; if (!state.sync && !displayOnly) state.time = Date.parse(data.start);
    if (!displayOnly) held.clear();
    if (resetTimeline || !origin) origin = state.time;
    $('loading').hidden = true; message(); updatePinned();
    if (!metadata.count) message('No saved satellites in this catalog. Update it here or import data in the servo app.');
    return true;
  } catch (error) {
    if (token !== generation) return;
    message(error.message); if (!displayOnly && frames) state.playing = false; $('loading').hidden = true;
    return false;
  } finally {
    if (token === generation) { fetching = false; updatePlay(); }
  }
}

async function prefetch() {
  const token = generation, oldFrames = frames;
  prefetching = true;
  try {
    const start = Date.parse(oldFrames.start) + (oldFrames.duration - Math.min(30, oldFrames.duration / 4)) * 1000;
    const data = await frameRequest(start);
    if (token === generation) nextFrames = data;
  } catch (error) {
    if (token === generation) prefetchError = error.message;
  } finally {
    if (token === generation) prefetching = false;
  }
}

function updatePlay() {
  $('play').textContent = state.playing ? 'Ⅱ' : '▶';
  $('play').setAttribute('aria-label', state.playing ? 'Pause simulation' : 'Play simulation');
}

function updateAssignmentControls() {
  const ranked = state.mode === 'ranked';
  $('distinct').disabled = state.sync || ranked || state.mode === 'shared';
  if (ranked) { state.distinct = true; $('distinct').checked = true; }
  $('pinned').disabled = state.sync || ranked;
  $('pin-inspected').disabled = state.sync || ranked || typeof inspected !== 'number';
  $('ranking-note').textContent = state.sync ? 'Targets and movement from servo app.' : ranked
    ? state.scenario === 'single' ? 'Nearest reachable target.' : 'Distance ranks from field center.'
    : 'Targets above the elevation limit.';
}

function setView(view) {
  scene?.setView(view, station(), state.stations, state.layers.field);
  $('scene').focus({preventScroll: true});
}

let navigationReadout = -Infinity;
function updateCameraReadout(pose) {
  if (state.view !== pose.stage) {
    state.view = pose.stage;
    document.querySelectorAll('[data-view]').forEach(b => b.classList.toggle('active', b.dataset.view === pose.stage));
    updateFocusReadout();
  }
  $('walk-controls').hidden = !pose.walking; $('crosshair').hidden = !pose.walking;
  $('scene-wrap').dataset.view = pose.stage;
  const now = performance.now();
  if (now - navigationReadout > 200) {
    navigationReadout = now;
    const height = pose.altitude < 1000 ? `${pose.altitude.toFixed(1)} m` : `${(pose.altitude / 1000).toLocaleString(undefined, {maximumFractionDigits: 1})} km`;
    $('view-scale').textContent = `Height: ${height}`;
    if (!pose.walking) $('walk-position').textContent = 'Scroll: zoom · drag: orbit / look · right-drag: free look';
  }
}

function selectStation(id) {
  if (!state.stations.some(s => s.id === id)) return;
  state.selected = id;
  for (const button of $('station-list').children) {
    const active = Number(button.dataset.stationId) === id;
    button.classList.toggle('active', active); button.setAttribute('aria-pressed', String(active));
  }
  updateFocusReadout(); updatePinned();
  $('player-select').value = String(state.selected);
}

function renderStations() {
  const list = $('station-list'); list.replaceChildren();
  const array = state.scenario === 'array';
  $('array-shape').hidden = $('spacing-wrap').hidden = !array;
  for (const key of ['rows', 'columns', 'spacing']) $('field-' + key).disabled = !array;
  $('player-select-wrap').hidden = !array;
  $('station-list').classList.toggle('array-list', array);
  document.querySelectorAll('[data-scenario]').forEach(button => {
    const active = button.dataset.scenario === state.scenario;
    button.classList.toggle('active', active); button.setAttribute('aria-pressed', String(active));
  });
  $('player-select').replaceChildren(...state.stations.map(s => new Option(s.name, String(s.id))));
  $('player-select').value = String(state.selected);
  $('field-dimensions').textContent = array ? `${state.stations.length} pointers · ${(state.field.columns - 1) * state.field.spacing} × ${(state.field.rows - 1) * state.field.spacing} m` : '1 pointer';
  for (const site of state.stations) {
    const button = document.createElement('button'); button.className = `station${site.id === state.selected ? ' active' : ''}`;
    button.dataset.stationId = String(site.id); button.setAttribute('aria-pressed', String(site.id === state.selected));
    button.setAttribute('aria-label', `Select ${site.name}`);
    const dot = document.createElement('span'); dot.className = 'station-dot'; dot.style.background = site.color;
    const copy = document.createElement('span'); copy.className = 'station-copy';
    const name = document.createElement('strong'); name.textContent = site.name;
    const status = document.createElement('small'); status.id = `station-status-${site.id}`; status.textContent = 'Waiting for orbit samples';
    const symbol = document.createElement('span'); symbol.className = 'station-state'; symbol.textContent = '↗';
    copy.append(name, status); button.append(dot, copy, symbol);
    button.addEventListener('click', () => selectStation(site.id)); list.append(button);
  }
}

function updatePinned() {
  const select = $('pinned'); select.replaceChildren(new Option('Automatic', ''));
  if (frames) {
    for (const sat of [...frames.satellites].sort((a, b) => a.name.localeCompare(b.name))) {
      select.add(new Option(`${sat.name} · ${sat.id}`, String(sat.id)));
    }
  }
  const pinned = station().pinned;
  if (pinned != null && ![...select.options].some(o => o.value === String(pinned))) {
    select.add(new Option(`NORAD ${pinned} · outside scene`, String(pinned)));
  }
  select.value = pinned == null ? '' : String(pinned);
  updateAssignmentControls();
}

function renderInspector() {
  if (inspected == null) return;
  $('pin-inspected').hidden = typeof inspected === 'string';
  if (typeof inspected === 'string') { renderAircraftInspector(); return; }
  if (!frames) return;
  const index = sceneSatellites.findIndex(s => s.id === inspected);
  if (index < 0) { $('inspector').hidden = true; return; }
  const sat = sceneSatellites[index], p = scenePositions[index];
  if (!p) return;
  const view = lookAt(station(), p), geo = geodetic(p);
  $('inspect-name').textContent = sat.name; $('inspect-id').textContent = `NORAD ${sat.id} · SGP4`;
  $('pin-inspected').disabled = state.sync || state.mode === 'ranked';
  const age = (state.time - Date.parse(sat.epoch)) / 86400000;
  const rows = [['Pointer', station().name], ['Azimuth', `${view.az.toFixed(1)}°`],
    ['Elevation', `${view.el.toFixed(1)}°`], ['Straight-line range', `${view.range.toFixed(1)} km`],
    ['Altitude', `${geo.altitude.toFixed(1)} km`], ['Orbit epoch', sat.epoch.slice(0, 16).replace('T', ' ')],
    ['Epoch age', `${age.toFixed(2)} days`], ['Horizon', view.el >= 0 ? 'Above' : 'Below']];
  $('inspect-values').replaceChildren(...rows.flatMap(([key, value]) => {
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = key; dd.textContent = value; return [dt, dd];
  }));
}

function renderAircraftInspector() {
  const plane = state.layers.aircraftActive && visibleAircraft(state.layers.aircraftData, state.field, Date.now()).find(p => p.id === inspected);
  if (!plane) { $('inspector').hidden = true; return; }
  const direction = lookAt(state.field, plane.position);
  $('inspect-name').textContent = plane.name; $('inspect-id').textContent = `${plane.id.toUpperCase()} · Live ADS-B`;
  const rows = [['Aircraft', plane.kind || '—'], ['Registration', plane.registration || '—'],
    ['Azimuth', `${direction.az.toFixed(1)}°`], ['Elevation', `${direction.el.toFixed(1)}°`],
    ['Straight-line range', `${direction.range.toFixed(1)} km`], ['Altitude', `${plane.altitude_km.toFixed(2)} km · ${plane.altitude_source}`],
    ['Observed', `${Math.max(0, (Date.now() - Date.parse(plane.observed)) / 1000).toFixed(0)} s ago`], ['Source', 'ADSB.lol · ODbL 1.0']];
  $('inspect-values').replaceChildren(...rows.flatMap(([key, value]) => {
    const dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = key; dd.textContent = value; return [dt, dd];
  }));
}

function updateTimeReadouts() {
  $('clock').textContent = clock(state.time);
  if (!timeDraft && document.activeElement !== $('observing-time')) $('observing-time').value = utcInput(state.time);
  if (state.time - origin > 3600000) origin = state.time;
  const elapsed = Math.max(0, Math.floor((state.time - origin) / 1000));
  if (document.activeElement !== $('timeline')) $('timeline').value = Math.min(3600, elapsed);
  $('timeline-start').textContent = iso(origin).slice(11, 16) + ' UTC';
  $('timeline-offset').textContent = '+' + String(Math.floor(elapsed / 60)).padStart(2, '0') + ':' + String(elapsed % 60).padStart(2, '0');
}

function updateReadouts() {
  updateTimeReadouts();
  for (const site of state.stations) {
    const row = assignments.get(site.id), label = $(`station-status-${site.id}`);
    if (label) label.textContent = row ? row.hasTarget === false ? row.status || row.mode : `${row.rank ? '#' + row.rank + ' · ' : ''}${row.sat.name} · ${row.range.toFixed(1)} km${row.phase ? ' · ' + row.phase.replaceAll('_', ' ') : ''}` : site.pinned != null ? 'Pinned target outside elevation limit' : 'No eligible target for this rank';
  }
  const buffering = frames && !state.sync && state.playing && state.time >= Date.parse(frames.start) + frames.duration * 1000;
  const beams = [...assignments.values()].filter(row => row.beam_on !== false).length;
  $('scene-status').textContent = state.sync && !servoState ? 'Servo app offline' : fetching ? 'Updating…' : buffering ? 'Buffering…' : `${state.playing ? '' : 'Paused · '}${beams} beams`;
  $('epoch-mode').textContent = state.sync ? 'Servo app · commanded angles' : `${state.speed}× · ${state.servoMotion ? 'Servo motion' : 'SGP4'}`;
  $('metric-stations').textContent = state.stations.length;
  $('metric-beams').textContent = beams;
  const visible = (state.layers.skyVisibility || []).filter(Boolean).length;
  $('metric-visible').textContent = visible;
  $('metric-shown').textContent = metadata.count;
  const ageNotice = frames?.older_orbits ? ` · ${frames.older_orbits.toLocaleString()} older orbits, approximate positions` : '';
  $('scene-sample').textContent = `${state.layers.allSatellites ? `${scenePositions.length.toLocaleString()} displayed · ` : ''}${visible} above horizon · ${metadata.count.toLocaleString()} in catalog${ageNotice}`;
  const walker = scene?.fieldScene?.walker;
  if (walker && state.view === 'walk') $('walk-position').textContent = `${walker.x.toFixed(1)} m E · ${(-walker.z).toFixed(1)} m N · eye ${walker.height.toFixed(2)} m`;
  renderInspector(); updateFocusReadout();
}

function updateFocusReadout() {
  const s = station();
  $('focus-name').textContent = state.view === 'walk' ? state.scenario === 'single' ? 'Walking beside the pointer' : 'Walking through the array' : state.view === 'field' ? 'Field overview' : state.view === 'globe' ? 'Earth' : s.name + ' · regional view';
  $('focus-coordinates').textContent = coordinate(s.lat, 'N', 'S') + ' · ' + coordinate(s.lon, 'E', 'W');
}

function updateMetadata(data) {
  metadata = data;
  if (!state.sync) independentMetadata = data;
  $('source-short').textContent = `${data.count.toLocaleString()} satellites`;
  $('data-info').textContent = `${data.source}\nEpoch: ${data.newest_epoch?.slice(0, 16).replace('T', ' ') || '—'} UTC` +
    (demoMode ? `\nCaptured: ${clock(Date.parse(data.default_time))} UTC` : '');
  const choices = data.catalogs || [];
  $('catalog').replaceChildren(...choices.map(c => new Option(`${c.name}${c.count ? ' · ' + c.count.toLocaleString() : ''}`, c.id)));
  if (![...$('catalog').options].some(o => o.value === data.group)) $('catalog').add(new Option(data.source, data.group));
  $('catalog').value = data.group;
}

async function changeData(url, body) {
  if (state.sync || dataPending) return;
  const token = syncGeneration;
  dataPending = true; updateMotionControls();
  if (url === '/api/update') $('update-orbits').textContent = 'Updating…';
  try {
    dataTask = json(url, body);
    const data = await dataTask;
    if (token !== syncGeneration || state.sync) return;
    updateMetadata(data); await loadScene(Date.parse(data.default_time), true);
  } catch (error) { if (token === syncGeneration) message(error.message); }
  finally {
    dataPending = false; $('update-orbits').textContent = '↻ Refresh CelesTrak'; updateMotionControls();
  }
}

function bindControls() {
  panel = setupPanel();
  $('sync-servo').disabled = true;
  $('sync-servo').addEventListener('change', e => {
    playbackRelease = setSync(e.target.checked).catch(error => message(error.message));
  });
  $('servo-motion').addEventListener('change', e => {
    state.servoMotion = e.target.checked; state.restoreServoMotion = false; resetMounts();
    if (state.servoMotion) { state.speed = 1; $('speed').value = '1'; }
    updateMotionControls();
  });
  for (const [id, name] of [['mount-speed', 'mountSpeed'], ['gap-wait', 'gapWait'], ['mount-reference', 'referenceAzimuth']]) {
    $(id).addEventListener('change', e => {
      if (!e.target.reportValidity() || !e.target.value) { e.target.value = state[name]; return; }
      state[name] = Number(e.target.value); resetMounts();
    });
  }
  $('mount-clockwise').addEventListener('change', e => { state.clockwise = e.target.checked; resetMounts(); });
  $('blank-slew').addEventListener('change', e => { state.blankOnSlew = e.target.checked; });
  $('catalog').addEventListener('change', e => { changeData('/api/catalog', {group: e.target.value}); });
  $('play').addEventListener('click', async () => {
    const playing = !state.playing;
    await independentPlayback(); state.playing = playing; updatePlay();
  });
  $('speed').addEventListener('change', async e => {
    const speed = Number(e.target.value);
    await independentPlayback(); setPlaybackSpeed(speed);
  });
  $('now').addEventListener('click', async () => {
    if (demoMode && !metadata) return;
    await independentPlayback(); setPlaybackSpeed(1);
    await seekTime(demoMode ? Date.parse(metadata.default_time) : Date.now(), true);
  });
  $('observing-time').addEventListener('input', () => { timeDraft = true; });
  $('time-form').addEventListener('submit', async event => {
    event.preventDefault();
    let time;
    try { time = parseUtcInput($('observing-time').value); }
    catch (error) { message(error.message); return; }
    await seekTime(time);
  });
  $('timeline').addEventListener('input', e => {
    const seconds = Number(e.target.value);
    $('timeline-offset').textContent = `+${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
  });
  $('timeline').addEventListener('change', e => {
    const timelineOrigin = origin, time = timelineOrigin + Number(e.target.value) * 1000;
    e.target.blur(); seekTime(time, state.playing, timelineOrigin);
  });
  document.querySelectorAll('[data-scenario]').forEach(button => button.addEventListener('click', () => setScenario(button.dataset.scenario)));
  document.querySelectorAll('[data-view]').forEach(button => button.addEventListener('click', () => setView(button.dataset.view)));
  $('reset-camera').addEventListener('click', () => { scene?.resetCamera(state.stations, state.layers.field); $('scene').focus({preventScroll: true}); });
  $('zoom-in').addEventListener('click', () => scene?.zoom(-220));
  $('zoom-out').addEventListener('click', () => scene?.zoom(220));
  $('fly-out').addEventListener('click', () => setView('globe'));
  $('return-ground').addEventListener('click', () => setView('walk'));
  $('fullscreen').addEventListener('click', async () => {
    try { if (document.fullscreenElement) await document.exitFullscreen(); else await document.documentElement.requestFullscreen(); }
    catch { message('Full screen is unavailable in this browser window.'); }
  });
  $('mode').addEventListener('change', e => { state.mode = e.target.value; held.clear(); updateAssignmentControls(); loadScene(state.time); });
  $('distinct').addEventListener('change', e => { state.distinct = e.target.checked; held.clear(); resetMounts(); });
  $('elevation').addEventListener('input', e => { state.minElevation = Number(e.target.value); $('elevation-label').value = `${state.minElevation}°`; });
  for (const [id, key] of [['beam-color', 'beamColor'], ['trail-color', 'trailColor']]) {
    $(id).value = state.layers[key];
    $(id).addEventListener('input', e => { state.layers[key] = e.target.value; });
  }
  $('stop-at-ceiling').checked = state.layers.stopAtCeiling;
  $('stop-at-ceiling').addEventListener('change', e => { state.layers.stopAtCeiling = e.target.checked; });
  $('indoor-mode').addEventListener('change', e => {
    state.layers.indoor = e.target.checked;
    $('indoor-controls').hidden = !state.layers.indoor;
    if (state.layers.indoor && ['regional', 'globe'].includes(state.view)) setView('walk');
  });
  for (const [id, key] of [['ceiling-height', 'ceilingHeight'], ['trail-fade', 'trailSeconds'],
    ['trail-width', 'trailMm'], ['room-transparency', 'roomTransparency'],
    ['beam-width', 'beamMm'], ['camera-fov', 'cameraFov']]) {
    const slider = $(id), number = $(id + '-label');
    const reflect = () => {
      const value = state.layers[key];
      slider.min = Math.min(Number(slider.min), value);
      slider.max = Math.max(Number(slider.max), value);
      slider.value = value;
      number.value = value;
      number.setCustomValidity('');
    };
    const update = event => {
      const value = Number(event.target.value);
      const percent = key === 'roomTransparency';
      const valid = event.target.value !== '' && Number.isFinite(value) &&
        (percent ? value >= 0 && value <= 100 : value > 0 && (key !== 'cameraFov' || value < 180));
      number.setCustomValidity(valid ? '' : percent ? 'Enter a percentage from 0 to 100.'
        : key === 'cameraFov' ? 'Enter a value between 0 and 180 degrees.' : 'Enter a positive number.');
      if (!valid) return;
      state.layers[key] = value;
      slider.min = Math.min(Number(slider.min), value);
      slider.max = Math.max(Number(slider.max), value);
      slider.value = value;
      if (event.target === slider) number.value = value;
    };
    slider.addEventListener('input', update);
    number.addEventListener('input', update);
    number.addEventListener('blur', reflect);
    reflect();
  }
  for (const id of ['satellites', 'paths', 'labels', 'grid']) {
    $('show-' + id).addEventListener('change', e => { state.layers[id] = e.target.checked; });
  }
  $('show-satellite-labels').addEventListener('change', e => { state.layers.satelliteLabels = e.target.checked; });
  for (const [id, key] of [['show-stars', 'stars'], ['show-constellations', 'constellations'], ['show-star-labels', 'starLabels']]) {
    $(id).addEventListener('change', e => { state.layers[key] = e.target.checked; });
  }
  for (const [id, key] of [['show-aircraft', 'aircraft'], ['show-aircraft-labels', 'aircraftLabels'], ['show-aircraft-paths', 'aircraftPaths']]) {
    $(id).addEventListener('change', e => { state.layers[key] = e.target.checked; });
  }
  $('retry-aircraft').addEventListener('click', () => refreshAircraft(performance.now(), true));
  $('show-all-satellites').addEventListener('change', async e => {
    state.layers.allSatellites = e.target.checked;
    $('satellite-legend').hidden = !state.layers.allSatellites;
    if (state.layers.allSatellites && frames && !frames.all_satellites) {
      const loaded = await loadScene(state.time, false, true);
      if (loaded === false) {
        state.layers.allSatellites = false; $('show-all-satellites').checked = false; $('satellite-legend').hidden = true;
      }
    }
  });
  $('player-select').addEventListener('change', e => selectStation(Number(e.target.value)));
  $('field-form').addEventListener('submit', event => {
    event.preventDefault();
    try {
      applyField();
    } catch (error) { message(error.message); }
  });
  $('pinned').addEventListener('change', e => { station().pinned = e.target.value ? Number(e.target.value) : null; held.delete(state.selected); resetMounts(); });
  $('update-orbits').addEventListener('click', () => { changeData('/api/update', {}); });
  $('close-inspector').addEventListener('click', () => { inspected = null; $('inspector').hidden = true; });
  $('pin-inspected').addEventListener('click', () => {
    if (typeof inspected !== 'number') return;
    station().pinned = inspected; state.mode = 'hold'; $('mode').value = 'hold'; updatePinned(); resetMounts();
  });
  updateMotionControls();
}

function animate(tick) {
  requestAnimationFrame(animate);
  const dt = Math.min(.25, Math.max(0, (tick - previousTick) / 1000)); previousTick = tick;
  if (!scene) return;
  if (state.sync) {
    if (servoState && !linkFresh(servoReceived, tick)) disconnected('Servo app offline. Waiting to reconnect.');
    if (!syncFetching && tick - lastSyncPoll >= 250) pollServo();
  }
  state.layers.time = state.time;
  state.layers.alignment = state.sync && servoState ? servoState.settings
    : {reference_azimuth: state.referenceAzimuth, clockwise: state.clockwise};
  refreshStars();
  refreshAircraft(tick);
  if (!frames) {
    if (!state.sync && state.playing && !fetching) state.time += dt * state.speed * 1000;
    state.layers.time = state.time;
    scene.update(state.stations, [], [], new Map(), {start: 'waiting'}, state.layers, state.selected);
    if (metadata && tick - lastUpdate > 250) { lastUpdate = tick; updateReadouts(); }
    return;
  }
  const end = Date.parse(frames.start) + frames.duration * 1000;
  if (!state.sync && state.playing && !fetching) state.time = Math.min(end, state.time + dt * state.speed * 1000);
  const preloadSeconds = Math.min(frames.duration * .75, Math.max(60, state.speed * 3));
  if ((!state.sync || servoState) && !fetching && !nextFrames && !prefetching && !prefetchError &&
      end - state.time <= preloadSeconds * 1000) prefetch();
  if (nextFrames && state.time >= Date.parse(nextFrames.start)) {
    frames = nextFrames; nextFrames = null; updatePinned();
  } else if (state.time >= end && !fetching) {
    if (prefetchError) { if (!state.sync) state.playing = false; updatePlay(); message(prefetchError); }
    $('scene-status').textContent = 'Waiting for the next orbit sample window';
  }
  const interpolated = interpolateFrames(frames, state.time);
  currentPositions = interpolated || (state.sync ? [] : currentPositions);
  if (!state.sync && currentPositions.length !== frames.satellites.length) currentPositions = frames.satellites.map(s => s.positions[0]);
  const visibleSatellites = currentPositions.length === frames.satellites.length ? frames.satellites : [];
  sceneSatellites = visibleSatellites; scenePositions = currentPositions;
  if (state.servoMotion) {
    if ((!state.sync || servoState) && !mountFetching && tick - lastMountPoll >= 200) pollMounts();
    let snapshot = mounts && linkFresh(mountReceived, tick) ? mounts : {pointers: []};
    const alignment = state.layers.alignment;
    if (snapshot.pointers.length) snapshot = {...snapshot, pointers: virtualPoses.sample(tick, alignment, state.playing)};
    if (state.sync && servoState) snapshot = {...snapshot, pointers: [...realPoses.sample(tick, alignment), ...snapshot.pointers.filter(p => p.id !== state.stations[0].id)]};
    if (state.sync && !servoState) snapshot = {pointers: []};
    state.layers.mountPoses = snapshot.pointers;
    const result = mountAssignments(state.stations, visibleSatellites, currentPositions, snapshot);
    assignments = result.assignments; sceneSatellites = result.satellites; scenePositions = result.positions;
  } else {
    state.layers.mountPoses = [];
    assignments = assignTargets(state.stations, frames.satellites, currentPositions,
      {...state, reference: state.scenario === 'array' ? state.field : state.stations[0]}, held);
    held = new Map([...assignments].map(([id, row]) => [id, row.sat.id]));
  }
  state.layers.skyVisibility = skyVisibility(scenePositions, state.field);
  state.layers.time = state.time;
  state.layers.trailWriting = state.servoMotion || state.time !== previousSceneTime;
  previousSceneTime = state.time;
  scene.update(state.stations, sceneSatellites, scenePositions, assignments, frames, state.layers, state.selected);
  if (tick - lastUpdate > 250) { lastUpdate = tick; updateReadouts(); }
}

async function start() {
  try {
    if (demoMode) {
      document.documentElement.dataset.demo = 'true';
      state.servoMotion = state.layers.aircraft = false;
      state.layers.staticStars = true;
      $('sync-status').textContent = 'Recorded orbit playback';
      $('now').textContent = 'Snapshot time';
    }
    renderStations(); reflectFieldForm(); updateFocusReadout(); bindControls();
    scene = new OrbitalScene($('scene'), $('labels'), item => {
      if (item.station != null) selectStation(item.station);
      if (item.satellite != null) { inspected = item.satellite; $('inspector').hidden = false; panel.open('info'); renderInspector(); }
      if (item.aircraft != null) { inspected = item.aircraft; $('inspector').hidden = false; panel.open('info'); renderInspector(); }
    });
    scene.onError = message; scene.onNavigate = updateCameraReadout;
    if (demoMode) demoRequest = await (await import('./demo.mjs')).loadDemo();
    setView('walk'); requestAnimationFrame(animate);
    scene.loadMap().catch(() => message('Earth outline unavailable. The simulation can still run.'));
    const data = await json('/api/bootstrap');
    updateMetadata(data); state.time = Date.parse(data.default_time);
    refreshStars(); await loadScene(state.time, true);
    $('sync-servo').disabled = !!demoMode;
  } catch (error) {
    $('loading').hidden = true;
    message(`The visualizer could not start: ${error.message}${scene ? '' : ' This page needs WebGL2 support.'}`);
  }
}

start();
