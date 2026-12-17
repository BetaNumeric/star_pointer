// Exercise the real application orchestration with an in-memory DOM and RPCs.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import * as model from '../model.mjs';
import * as servo from '../servo.mjs';
import * as stars from '../stars.mjs';
import * as aircraft from '../aircraft.mjs';
import * as time from '../time.mjs';

const start = '2026-11-08T12:00:00.000Z';
const metadata = {source: 'Test catalog', count: 1, group: 'visual', newest_epoch: start,
  default_time: start, live_available: true, catalogs: [{id: 'visual', name: 'Bright satellites', count: 1}]};

async function harness({mapError = false, starError = false, frameError = false, liveAircraft = false} = {}) {
  const html = await readFile(new URL('../index.html', import.meta.url), 'utf8');
  const elements = new Map(), buttons = [];
  let document, now = 0;
  class Element extends EventTarget {
    constructor() {
      super(); this.children = []; this.value = ''; this.checked = false; this.disabled = false;
      this.dataset = {}; this.style = {}; this.classList = {toggle() {}, add() {}, remove() {}};
    }
    set id(value) { this.identifier = value; elements.set(value, this); }
    get id() { return this.identifier; }
    get options() { return this.children; }
    replaceChildren(...children) { this.children = children; }
    append(...children) { this.children.push(...children); }
    add(option) { this.children.push(option); }
    setAttribute(name, value) { this[name] = value; }
    focus() { document.activeElement = this; }
    blur() { if (document.activeElement === this) document.activeElement = null; }
    reportValidity() { return true; }
    setCustomValidity(message) { this.validationMessage = message; }
  }
  class Option extends Element {
    constructor(text, value) { super(); this.textContent = text; this.value = value; }
  }
  for (const match of html.matchAll(/<(\w+)\b([^>]*\bid="([^"]+)"[^>]*)>/g)) {
    const el = new Element(); el.id = match[3];
    el.value = /\bvalue="([^"]*)"/.exec(match[2])?.[1] || '';
    el.min = /\bmin="([^"]*)"/.exec(match[2])?.[1] || '';
    el.max = /\bmax="([^"]*)"/.exec(match[2])?.[1] || '';
    el.checked = /\bchecked\b/.test(match[2]); el.hidden = /\bhidden\b/.test(match[2]);
    if (match[1] === 'select') {
      const body = html.slice(match.index + match[0].length).split('</select>')[0];
      for (const opt of body.matchAll(/<option\b([^>]*)>([^<]*)<\/option>/g)) {
        const value = /\bvalue="([^"]*)"/.exec(opt[1])?.[1] ?? opt[2];
        el.add(new Option(opt[2], value));
        if (!el.value || /\bselected\b/.test(opt[1])) el.value = value;
      }
    }
  }
  for (const match of html.matchAll(/<button[^>]*data-(view|scenario)="([^"]+)"[^>]*>/g)) {
    const button = new Element(); button.dataset[match[1]] = match[2]; buttons.push(button);
  }
  document = {activeElement: null, getElementById: id => elements.get(id), createElement: () => new Element(),
    querySelectorAll: selector => buttons.filter(b => selector.includes('data-view') && b.dataset.view || selector.includes('data-scenario') && b.dataset.scenario)};
  class Scene {
    constructor(canvas, labels, pick) { this.pick = pick; this.fieldScene = {walker: {x: 0, z: 0, height: 1.7}}; this.viewChanges = []; }
    setView(view) { this.view = view; this.viewChanges.push(view); }
    resetCamera() { this.viewChanges.push('home'); }
    zoom(pixels) { this.zoomPixels = pixels; }
    async loadMap() { if (mapError) throw new Error('Map missing'); }
    update(stations, satellites, positions, assignments, frames, settings) { this.drawn = {stations, satellites, positions, assignments, visibility: settings.skyVisibility, allSatellites: settings.allSatellites, beamColor: settings.beamColor, indoor: settings.indoor, window: frames.start, trailRevision: settings.trailRevision, trailWriting: settings.trailWriting}; }
  }
  const target = {id: 501, name: 'Followed target', epoch: start, position: servo.pointAlong(model.DEFAULT_FIELD, 90, 45)};
  const api = {online: true, session: 'desktop', catalog_revision: 'desktop:1', metadata: {...metadata, group: 'imported'},
    observer: {lat: 53.1, lon: 8.8, time: start, live: true},
    settings: {speed: 80, gap_wait_seconds: 10, reference_azimuth: 100, clockwise: true, mode: 'nearest_distance'},
    device: {demo: true, connected: true, pose: {mode: 'MOVING'},
      laser: {laser_requested: false, laser_on: false, blank_on_slew: false, beam_mode: 2}}, tracking: {active: true, status: 'Repositioning'},
    pointer: {id: 1, enabled: true, mode: 'MOVING', laser_on: false, az: 112, el: 70, target_id: 501, pan: 12, tilt: 20, phase: 'repositioning'}};
  const calls = [];
  let serverMetadata = metadata;
  const blocked = new Map();
  const fetch = async (url, options = {}) => {
    const body = options.body ? JSON.parse(options.body) : null;
    calls.push({url, body});
    if (starError && url === '/api/stars') throw new Error('Stars unavailable');
    if (frameError && url === '/api/frames') throw new Error('Orbits unavailable');
    if (blocked.has(url)) {
      const promise = blocked.get(url); blocked.delete(url);
      return {ok: true, json: async () => {
        const result = await promise;
        if (url === '/api/catalog' || url === '/api/update') serverMetadata = result;
        return result;
      }};
    }
    const result = url === '/api/bootstrap' ? serverMetadata : url === '/api/servo' ? structuredClone(api)
      : url === '/api/stars' ? {epoch: body.time, stars: [{hip: 11767, name: 'Polaris', magnitude: 2, direction: [0, 0, 1]}], patterns: []}
      : url === '/api/aircraft' ? {observer: {lat: body.lat, lon: body.lon}, aircraft: [{id: 'abcdef', name: 'TEST123', registration: 'D-TEST', kind: 'A320',
        observed: start, altitude_km: 10, altitude_source: 'GNSS', position: model.groundPosition(body.lat, body.lon, 10), trail: []}], pending: false, paused: false, retry_seconds: 0, error: ''}
      : url === '/api/frames' ? {start: body.time, step: 10, duration: body.window, all_satellites: body.all_satellites,
        satellites: [{id: 999, name: 'Other satellite', epoch: start, positions: Array.from({length: body.window / 10 + 1}, () => target.position)}]}
      : url === '/api/mounts' ? {revision: api.catalog_revision, pointers: [api.pointer], satellites: [target]} : metadata;
    return {ok: true, json: async () => result};
  };
  const context = vm.createContext({...model, ...servo, ...stars, ...aircraft, ...time, OrbitalScene: Scene, setupPanel: () => ({open() {}}),
    Date: class extends Date {static now() {return Date.parse(start) + (liveAircraft ? now : 86400000);}},
    document, Option, fetch, AbortController, setTimeout, clearTimeout, structuredClone,
    crypto: {randomUUID: () => 'abcdef0123456789'}, performance: {now: () => now}, requestAnimationFrame() {}});
  const source = (await readFile(new URL('../app.js', import.meta.url), 'utf8')).replace(/^import .*;\r?\n/gm, '').replace(/start\(\);\s*$/, 'globalThis.ready = start();');
  vm.runInContext(source, context);
  await context.ready;
  const app = vm.runInContext('({state, setSync, setScenario, applyField, selectStation, pollServo, pollMounts, animate, get scene() { return scene; }})', context);
  const flush = () => new Promise(resolve => setImmediate(resolve));
  return {app, api, target, calls, elements, flush, buttons,
    defer(url) { let resolve; const promise = new Promise(r => { resolve = r; }); blocked.set(url, promise); return resolve; },
    deferFailure(url) { let reject; const promise = new Promise((_, r) => { reject = r; }); blocked.set(url, promise); return reject; },
    change(id, value) { const el = elements.get(id); el.value = value; el.dispatchEvent(new Event('change')); },
    scenario(name) { const button = buttons.find(b => b.dataset.scenario === name); assert.equal(button.disabled, false); button.dispatchEvent(new Event('click')); },
    async tick(ms = 200) { now += ms; app.animate(now); await flush(); }};
}

test('opens with one full-height pointer and no Network or individual-station controls', async () => {
  const h = await harness();
  assert.equal(h.app.state.scenario, 'single'); assert.equal(h.app.state.stations.length, 1);
  assert.equal(h.app.state.layers.field.rows, 1); assert.equal(h.app.state.layers.field.columns, 1);
  assert.equal(h.app.state.stations[0].heightM, 1.25);
  assert.equal(h.elements.get('field-controls').hidden, false);
  assert.equal(h.elements.get('array-shape').hidden, true);
  assert.equal(h.elements.get('field-rows').disabled, true);
  assert.deepEqual(h.buttons.filter(b => b.dataset.scenario).map(b => b.dataset.scenario), ['single', 'array']);
  assert.equal(h.elements.has('add-station'), false); assert.equal(h.elements.has('station-editor'), false);
});

test('the scene settings omit scenery controls and start with a shared green beam color', async () => {
  const h = await harness();
  for (const id of ['show-map', 'show-terrain', 'show-buildings', 'show-people', 'field-surface']) {
    assert.equal(h.elements.has(id), false);
  }
  assert.equal(h.elements.get('beam-color').value, model.DEFAULT_BEAM_COLOR);
  assert.equal(h.app.state.layers.beamColor, model.DEFAULT_BEAM_COLOR);
});

test('real star data loads independently of orbits, with separate layers and labels off', async () => {
  const h = await harness({frameError: true});
  assert.equal(h.app.state.layers.stars, true); assert.equal(h.app.state.layers.constellations, true);
  assert.equal(h.app.state.layers.starLabels, false);
  assert.equal(h.app.state.layers.starData.stars[0].name, 'Polaris');
  assert.equal(h.calls.find(c => c.url === '/api/stars').body.time, start);
  const toggle = h.elements.get('show-constellations'); toggle.checked = false; toggle.dispatchEvent(new Event('change'));
  assert.equal(h.app.state.layers.constellations, false); assert.equal(h.app.state.layers.stars, true);
});

test('star data refreshes after a clock jump but a star failure leaves satellite playback running', async () => {
  const h = await harness();
  const initial = h.calls.filter(c => c.url === '/api/stars').length;
  await h.tick(1000); assert.equal(h.calls.filter(c => c.url === '/api/stars').length, initial);
  await h.app.setSync(true); await h.flush();
  h.api.observer.time = '2019-12-09T20:42:00Z'; await h.app.pollServo(); await h.tick(100);
  assert.equal(Date.parse(h.app.state.layers.starData.epoch), Date.parse(h.api.observer.time));
  const failed = await harness({starError: true});
  assert.equal(failed.app.state.playing, true); assert.equal(failed.elements.get('star-status').hidden, false);
});

test('live aircraft have inspectable ranges but can never be pinned as laser targets', async () => {
  const h = await harness({liveAircraft: true}); await h.tick(500);
  assert.equal(h.app.state.layers.aircraftActive, true);
  assert.equal(h.app.state.layers.aircraftData.aircraft[0].name, 'TEST123');
  h.app.scene.pick({aircraft: 'abcdef'});
  assert.equal(h.elements.get('inspect-id').textContent, 'ABCDEF · Live ADS-B');
  assert.equal(h.elements.get('pin-inspected').hidden, true);
  assert.ok(h.elements.get('inspect-values').children.some(e => e.textContent === '10.0 km'));
  h.elements.get('pin-inspected').dispatchEvent(new Event('click'));
  assert.equal(h.app.state.stations[0].pinned, null);
  assert.equal(h.app.state.mode, 'ranked');
  assert.ok(!h.app.scene.drawn.satellites.some(s => s.id === 'abcdef'));
});

test('aircraft requests stop when disabled, paused, or running accelerated playback', async () => {
  const h = await harness({liveAircraft: true}); await h.tick(500);
  const count = () => h.calls.filter(c => c.url === '/api/aircraft').length;
  const first = count(), control = h.elements.get('show-aircraft');
  control.checked = false; control.dispatchEvent(new Event('change')); await h.tick(2000);
  assert.equal(count(), first); assert.equal(h.app.state.layers.aircraftData, null);
  control.checked = true; control.dispatchEvent(new Event('change'));
  h.app.state.playing = false; await h.tick(1000); assert.equal(count(), first);
  h.app.state.playing = true; h.app.state.speed = 10; await h.tick(1000); assert.equal(count(), first);
  h.app.state.speed = 1; await h.tick(100); assert.equal(count(), first + 1);
});

test('speed works with default servo motion and restores it at 1× without overriding a manual choice', async () => {
  const h = await harness(), before = h.app.state.time;
  for (const id of ['speed', 'timeline', 'observing-time', 'set-time']) assert.equal(h.elements.get(id).disabled, false);
  h.change('speed', '10'); await h.flush();
  assert.equal(h.app.state.speed, 10); assert.equal(h.app.state.servoMotion, false);
  await h.tick(200); assert.equal(h.app.state.time, before + 2000);
  h.change('speed', '1'); await h.flush(); assert.equal(h.app.state.servoMotion, true);
  const motion = h.elements.get('servo-motion'); motion.checked = false; motion.dispatchEvent(new Event('change'));
  h.change('speed', '10'); await h.flush(); h.change('speed', '1'); await h.flush();
  assert.equal(h.app.state.servoMotion, false);
});

test('120x playback preloads a longer window early and keeps the trail continuous across rollover', async () => {
  const h = await harness();
  h.change('speed', '120'); await h.flush();
  const requests = () => h.calls.filter(call => call.url === '/api/frames');
  await h.tick(250); // 30 simulated seconds leave 90 seconds of the initial window.
  assert.equal(requests().length, 2);
  assert.equal(requests().at(-1).body.window, 600);
  const revision = h.app.scene.drawn.trailRevision, firstWindow = h.app.scene.drawn.window;
  for (let i = 0; i < 3; i++) await h.tick(250);
  assert.notEqual(h.app.scene.drawn.window, firstWindow);
  assert.equal(h.app.scene.drawn.trailRevision, revision);
  assert.equal(h.app.scene.drawn.trailWriting, true);
  assert.equal(requests().length, 2);
  h.app.state.playing = false;
  await h.tick(100);
  assert.equal(h.app.scene.drawn.trailWriting, false);
  h.change('timeline', '1800'); await h.flush(); await h.tick(100);
  assert.ok(h.app.scene.drawn.trailRevision > revision, 'seeking still starts a fresh stroke');
});

test('seeking keeps the slider baseline and pause state instead of jumping back to zero', async () => {
  const h = await harness(); h.app.state.playing = false;
  h.change('timeline', '1800'); await h.flush(); await h.tick(300);
  assert.equal(h.app.state.time, Date.parse(start) + 1800000); assert.equal(h.app.state.playing, false);
  assert.equal(h.elements.get('timeline').value, 1800);
  assert.equal(h.elements.get('timeline-start').textContent, '12:00 UTC');
  assert.equal(h.elements.get('timeline-offset').textContent, '+30:00');
});

test('date/time edits survive readout updates until submitted and are interpreted in UTC', async () => {
  const h = await harness(), input = h.elements.get('observing-time');
  input.value = '2026-11-08T18:30'; input.dispatchEvent(new Event('input'));
  await h.tick(500); assert.equal(input.value, '2026-11-08T18:30');
  h.elements.get('time-form').dispatchEvent(new Event('submit', {cancelable: true})); await h.flush();
  assert.equal(h.app.state.time, Date.parse('2026-11-08T18:30:00Z'));
  assert.equal(h.elements.get('clock').textContent, '2026-11-08 18:30:00');
  assert.equal(h.calls.filter(c => c.url === '/api/frames').at(-1).body.time, '2026-11-08T18:30:00.000Z');
});

test('playback edits leave servo sync and survive its asynchronous source restoration', async () => {
  const h = await harness(); await h.app.setSync(true); await h.flush();
  const release = h.defer('/api/bootstrap');
  h.change('speed', '30'); await h.flush();
  const date = '2026-11-08T18:30'; h.elements.get('observing-time').value = date;
  h.elements.get('time-form').dispatchEvent(new Event('submit', {cancelable: true})); await h.flush();
  release(metadata); await h.flush(); await h.flush();
  assert.equal(h.app.state.sync, false); assert.equal(h.elements.get('sync-servo').checked, false);
  assert.equal(h.app.state.speed, 30); assert.equal(h.elements.get('speed').value, '30');
  assert.equal(h.app.state.servoMotion, false); assert.equal(h.app.state.time, Date.parse(date + ':00Z'));
  assert.equal(h.calls.filter(c => c.url === '/api/frames').at(-1).body.sync, false);
});

test('an unavailable orbit date clears old satellites while stars and the clock use the chosen date', async () => {
  const h = await harness(); await h.tick(300); assert.ok(h.app.scene.drawn.satellites.length);
  const fail = h.deferFailure('/api/frames');
  h.elements.get('observing-time').value = '2019-12-09T20:42';
  h.elements.get('time-form').dispatchEvent(new Event('submit', {cancelable: true})); await h.flush();
  await h.tick(300); assert.equal(h.app.scene.drawn.satellites.length, 0);
  fail(new Error('No usable orbits for that date')); await h.flush();
  await h.tick(300);
  assert.equal(h.app.state.playing, true); assert.ok(h.app.state.time > Date.parse('2019-12-09T20:42:00Z'));
  assert.equal(h.app.state.layers.starData.epoch, '2019-12-09T20:42:00.000Z');
  assert.equal(h.elements.get('clock').textContent.slice(0, 16), '2019-12-09 20:42');
  assert.equal(h.app.scene.drawn.assignments.size, 0);
});

test('Now resumes current time at 1× and restores servo motion after fast playback', async () => {
  const h = await harness(); h.change('speed', '120'); await h.flush(); h.app.state.playing = false;
  h.elements.get('now').dispatchEvent(new Event('click')); await h.flush();
  assert.equal(h.app.state.speed, 1); assert.equal(h.app.state.servoMotion, true); assert.equal(h.app.state.playing, true);
  assert.equal(h.app.state.time, Date.parse(start) + 86400000);
});

test('pausing while a date loads stays paused when the orbit response arrives', async () => {
  const h = await harness(), resolve = h.defer('/api/frames');
  h.elements.get('observing-time').value = '2026-11-08T18:30';
  h.elements.get('time-form').dispatchEvent(new Event('submit', {cancelable: true})); await h.flush();
  h.elements.get('play').dispatchEvent(new Event('click')); await h.flush();
  assert.equal(h.app.state.playing, false);
  resolve({start: '2026-11-08T18:30:00Z', step: 10, duration: 120, satellites: []}); await h.flush();
  assert.equal(h.app.state.playing, false);
});

test('late aircraft responses for a previous location are discarded', async () => {
  const h = await harness({liveAircraft: true}), resolve = h.defer('/api/aircraft');
  await h.tick(100);
  h.elements.get('field-lat').value = '40'; h.app.applyField(); await h.flush(); await h.tick(100);
  assert.equal(h.app.state.layers.aircraftData.observer.lat, 40);
  resolve({observer: {lat: 53.073635, lon: 8.806422}, aircraft: []}); await h.flush();
  assert.equal(h.app.state.layers.aircraftData.observer.lat, 40);
});

test('requests the full visible sky in independent and synced modes without sample controls', async () => {
  const h = await harness(), time = h.app.state.time, before = h.app.scene.viewChanges.length;
  const first = h.calls.filter(call => call.url === '/api/frames').at(-1).body;
  for (const key of ['limit', 'ids', 'overview', 'ranking', 'min_elevation']) assert.equal(key in first, false);
  assert.equal(first.all_satellites, false);
  assert.equal(h.elements.get('show-all-satellites').checked, false);
  assert.equal(h.elements.has('satellite-distribution'), false); assert.equal(h.elements.has('satellite-limit'), false);
  assert.equal(h.app.state.mode, 'ranked');
  assert.equal(h.app.state.time, time); assert.equal(h.app.scene.viewChanges.length, before);
  await h.app.setSync(true); await h.flush();
  const request = h.calls.filter(call => call.url === '/api/frames').at(-1).body;
  assert.equal(request.sync, true); assert.equal(request.window, 120);
  assert.equal(request.stations[0].lat, h.api.observer.lat);
});

test('a reported tracked target below the ground horizon stays hidden on the map', async () => {
  const h = await harness();
  h.target.position = servo.pointAlong(model.DEFAULT_FIELD, 90, -20);
  await h.app.pollMounts(); await h.tick(50);
  const drawn = h.app.scene.drawn, index = drawn.satellites.findIndex(s => s.id === h.target.id);
  assert.ok(index >= 0, 'keep the reported target metadata and its stable assignment index');
  assert.equal(drawn.visibility[index], false);
  assert.equal(drawn.assignments.get(1).beam_on, false);
});

test('all-satellite display refresh preserves motion, time and camera, and cached data can be hidden immediately', async () => {
  const h = await harness();
  await h.app.pollMounts(); await h.tick(200);
  assert.equal(h.app.scene.drawn.assignments.get(1).sat.id, 501);
  const beforeTime = h.app.state.time, beforeView = h.app.scene.viewChanges.length;
  const resolve = h.defer('/api/frames'), control = h.elements.get('show-all-satellites');
  control.checked = true; control.dispatchEvent(new Event('change')); await h.flush();
  assert.equal(h.calls.filter(c => c.url === '/api/frames').at(-1).body.all_satellites, true);
  await h.tick(100);
  assert.ok(h.app.state.time > beforeTime, 'clock continues while the display refreshes');
  assert.equal(h.app.scene.drawn.assignments.get(1).sat.id, 501, 'reported motion stays available during refresh');
  const advancedTime = h.app.state.time;
  resolve({start, step: 10, duration: 120, all_satellites: true, satellites: []}); await h.flush();
  assert.equal(h.app.state.time, advancedTime); assert.equal(h.app.scene.viewChanges.length, beforeView);
  assert.equal(h.elements.get('satellite-legend').hidden, false);
  const requests = h.calls.filter(c => c.url === '/api/frames').length;
  control.checked = false; control.dispatchEvent(new Event('change')); await h.flush();
  assert.equal(h.elements.get('satellite-legend').hidden, true);
  control.checked = true; control.dispatchEvent(new Event('change')); await h.flush();
  assert.equal(h.calls.filter(c => c.url === '/api/frames').length, requests, 'reuse the loaded full catalog');
  await h.app.setSync(true); await h.flush();
  const synced = h.calls.filter(c => c.url === '/api/frames').at(-1).body;
  assert.equal(synced.sync, true); assert.equal(synced.all_satellites, true);
});

test('a failed full-catalog display refresh restores the checkbox without stopping playback', async () => {
  const h = await harness(), fail = h.deferFailure('/api/frames');
  const control = h.elements.get('show-all-satellites'); control.checked = true;
  control.dispatchEvent(new Event('change')); await h.flush();
  fail(new Error('Test display refresh failed')); await h.flush();
  assert.equal(control.checked, false); assert.equal(h.app.state.layers.allSatellites, false);
  assert.equal(h.app.state.playing, true); assert.equal(h.elements.get('satellite-legend').hidden, true);
  assert.equal(h.elements.get('message').textContent, 'Test display refresh failed');
});

test('beam color changes apply immediately without applying layout drafts or resetting time and camera', async () => {
  const h = await harness();
  const before = h.app.scene.viewChanges.length, requests = h.calls.length, time = h.app.state.time;
  h.elements.get('field-rows').value = '0';
  const input = h.elements.get('beam-color'); input.value = '#4488ff';
  input.dispatchEvent(new Event('input'));
  assert.equal(h.app.state.layers.beamColor, '#4488ff');
  assert.equal(h.app.state.field.rows, 6); assert.equal(h.app.state.stations.length, 1);
  assert.equal(h.app.scene.viewChanges.length, before); assert.equal(h.app.state.time, time);
  assert.equal(h.calls.length, requests);
  await h.tick();
  assert.equal(h.app.scene.drawn.beamColor, '#4488ff');
});

test('indoor mode sends the scene to Ground from Earth and works with Array', async () => {
  const h = await harness(), clock = h.app.state.time, requests = h.calls.length;
  const checkbox = h.elements.get('indoor-mode');
  assert.equal(h.app.state.layers.indoor, false);
  h.buttons.find(b => b.dataset.view === 'globe').dispatchEvent(new Event('click'));
  h.app.scene.onNavigate({stage: 'globe', walking: false, altitude: 25_000_000});
  checkbox.checked = true; checkbox.dispatchEvent(new Event('change'));
  assert.equal(h.app.scene.viewChanges.at(-1), 'walk');
  assert.equal(h.elements.get('indoor-controls').hidden, false);
  assert.equal(h.app.state.time, clock);
  assert.equal(h.calls.length, requests);
  h.scenario('array');
  await h.tick();
  assert.equal(h.app.scene.drawn.indoor, true);
  assert.equal(h.app.scene.drawn.stations.length, 36);
  for (const [id, key, initial, changed, unit] of [
    ['ceiling-height', 'ceilingHeight', 3.6, 5, 'm'], ['trail-fade', 'trailSeconds', 8, 20, 's']
  ]) {
    const input = h.elements.get(id);
    assert.equal(Number(input.value), initial);
    input.value = String(changed); input.dispatchEvent(new Event('input'));
    assert.equal(h.app.state.layers[key], changed);
    assert.equal(Number(h.elements.get(id + '-label').value), changed);
  }
  checkbox.checked = false; checkbox.dispatchEvent(new Event('change'));
  assert.equal(h.app.state.layers.indoor, false);
  assert.equal(h.elements.get('indoor-controls').hidden, true);
  assert.equal(h.app.state.layers.ceilingHeight, 5);
});

test('direct visual setting values expand sliders and incomplete edits preserve the last valid value', async () => {
  const h = await harness();
  for (const [id, key, value] of [['ceiling-height', 'ceilingHeight', 50.25],
    ['trail-fade', 'trailSeconds', 180], ['trail-width', 'trailMm', 1200],
    ['beam-width', 'beamMm', .5], ['camera-fov', 'cameraFov', 105]]) {
    const number = h.elements.get(id + '-label'), slider = h.elements.get(id);
    number.value = String(value); number.dispatchEvent(new Event('input'));
    assert.equal(h.app.state.layers[key], value);
    assert.equal(Number(slider.value), value);
    assert.ok(Number(slider.min) <= value && Number(slider.max) >= value);
    number.value = ''; number.dispatchEvent(new Event('input'));
    assert.equal(h.app.state.layers[key], value);
    assert.ok(number.validationMessage);
    number.dispatchEvent(new Event('blur'));
    assert.equal(Number(number.value), value);
    assert.equal(number.validationMessage, '');
  }
  const fov = h.elements.get('camera-fov-label');
  fov.value = '180'; fov.dispatchEvent(new Event('input'));
  assert.equal(h.app.state.layers.cameraFov, 105);
});

test('indoor style controls keep trail and laser colors independent and validate transparency', async () => {
  const h = await harness();
  const input = (id, value) => {
    const control = h.elements.get(id); control.value = value; control.dispatchEvent(new Event('input'));
  };
  assert.equal(h.app.state.layers.trailColor, model.DEFAULT_BEAM_COLOR);
  input('beam-color', '#4488ff');
  assert.equal(h.app.state.layers.trailColor, model.DEFAULT_BEAM_COLOR);
  input('trail-color', '#ff7733');
  assert.equal(h.app.state.layers.trailColor, '#ff7733');
  assert.equal(h.app.state.layers.beamColor, '#4488ff');
  input('room-transparency-label', '65');
  assert.equal(h.app.state.layers.roomTransparency, 65);
  input('room-transparency-label', '101');
  assert.equal(h.app.state.layers.roomTransparency, 65);
  input('room-transparency-label', '0');
  assert.equal(h.app.state.layers.roomTransparency, 0);
  const stop = h.elements.get('stop-at-ceiling');
  assert.equal(stop.checked, true);
  stop.checked = false; stop.dispatchEvent(new Event('change'));
  assert.equal(h.app.state.layers.stopAtCeiling, false);
  h.elements.get('field-height').value = '12';
  h.elements.get('field-spacing').value = '50';
  h.scenario('array');
  h.elements.get('field-form').dispatchEvent(new Event('submit', {cancelable: true}));
  assert.equal(h.app.state.layers.field.height, 12);
  assert.equal(h.app.state.layers.field.spacing, 50);
});

test('camera flights and zoom leave orbit time, target choices and data requests alone', async () => {
  const h = await harness(), time = h.app.state.time, calls = h.calls.length, stations = h.app.state.stations;
  for (const name of ['field', 'regional', 'globe', 'walk']) {
    h.buttons.find(b => b.dataset.view === name).dispatchEvent(new Event('click'));
    assert.equal(h.app.scene.viewChanges.at(-1), name);
  }
  h.elements.get('zoom-out').dispatchEvent(new Event('click')); assert.equal(h.app.scene.zoomPixels, 220);
  h.elements.get('zoom-in').dispatchEvent(new Event('click')); assert.equal(h.app.scene.zoomPixels, -220);
  h.elements.get('fly-out').dispatchEvent(new Event('click')); assert.equal(h.app.scene.viewChanges.at(-1), 'globe');
  h.elements.get('return-ground').dispatchEvent(new Event('click')); assert.equal(h.app.scene.viewChanges.at(-1), 'walk');
  h.elements.get('reset-camera').dispatchEvent(new Event('click')); assert.equal(h.app.scene.viewChanges.at(-1), 'home');
  assert.equal(h.app.state.time, time); assert.equal(h.calls.length, calls); assert.equal(h.app.state.stations, stations);
  const before = h.app.scene.viewChanges.length;
  h.scenario('array'); await h.app.setSync(true); h.scenario('array'); await h.app.setSync(false);
  assert.equal(h.app.scene.viewChanges.length, before, 'layout and source changes do not restart a camera flight');
});

test('camera progress updates walking controls and the current scale', async () => {
  const h = await harness();
  h.app.scene.onNavigate({stage: 'globe', walking: false, altitude: 25_000_000});
  assert.equal(h.app.state.view, 'globe'); assert.equal(h.elements.get('crosshair').hidden, true);
  assert.equal(h.elements.get('walk-controls').hidden, true); assert.ok(h.elements.get('view-scale').textContent.includes('km'));
  await h.tick(300);
  h.app.scene.onNavigate({stage: 'walk', walking: true, altitude: 1.7});
  assert.equal(h.app.state.view, 'walk'); assert.equal(h.elements.get('walk-controls').hidden, false);
  assert.equal(h.elements.get('crosshair').hidden, false); assert.ok(h.elements.get('view-scale').textContent.includes('1.7 m'));
});

test('Single and Array share the applied observer and height, and keep the array dimensions', async () => {
  const h = await harness();
  h.elements.get('field-lat').value = '40'; h.elements.get('field-lon').value = '-70';
  h.elements.get('field-height').value = '1.8';
  h.app.applyField(); await h.flush();
  assert.equal(h.app.state.stations[0].lat, 40); assert.equal(h.app.state.stations[0].lon, -70);
  assert.equal(h.app.state.stations[0].heightM, 1.8);
  h.scenario('array');
  h.elements.get('field-rows').value = '3'; h.elements.get('field-columns').value = '4';
  h.elements.get('field-spacing').value = '.25';
  h.elements.get('field-form').dispatchEvent(new Event('submit', {cancelable: true}));
  assert.equal(h.app.state.stations.length, 12);
  assert.equal(h.app.state.layers.field.spacing, .25);
  const before = h.app.scene.viewChanges.length;
  const row = h.elements.get('station-list').children[2]; row.focus();
  h.app.selectStation(3); assert.equal(h.app.scene.viewChanges.length, before);
  assert.equal(h.elements.get('station-list').children[2], row);
  h.scenario('single'); assert.equal(h.app.state.stations.length, 1);
  assert.equal(h.app.state.stations[0].lat, 40); assert.equal(h.app.state.stations[0].heightM, 1.8);
  h.scenario('array'); assert.equal(h.app.state.stations.length, 12);
  assert.equal(h.app.state.layers.field.rows, 3); assert.equal(h.app.state.layers.field.columns, 4);
});

test('sync switches to Single once and allows returning to Array through reconnects', async () => {
  const h = await harness();
  h.scenario('array'); assert.equal(h.app.state.stations.length, 36);
  await h.app.setSync(true); await h.flush();
  assert.equal(h.app.state.scenario, 'single'); assert.equal(h.app.state.stations.length, 1);
  assert.equal(h.elements.get('catalog').disabled, true);
  h.scenario('array'); assert.equal(h.app.state.stations.length, 36);
  assert.equal(h.app.state.stations[0].lat, h.api.observer.lat);
  await h.app.pollServo(); assert.equal(h.app.state.scenario, 'array');
  h.api.online = false; h.api.error = 'Offline'; await h.app.pollServo();
  h.api.online = true; await h.app.pollServo(); await h.flush();
  assert.equal(h.app.state.scenario, 'array'); assert.equal(h.app.state.stations.length, 36);
  h.scenario('single'); assert.equal(h.app.state.stations.length, 1);
});

test('leaving sync keeps visual choices while restoring independent observing and motion settings', async () => {
  const h = await harness();
  await h.app.setSync(true); await h.flush();
  h.scenario('array');
  h.elements.get('field-height').value = '1.6'; h.app.applyField();
  const input = h.elements.get('beam-color'); input.value = '#4488ff';
  input.dispatchEvent(new Event('input'));
  await h.app.setSync(false);
  assert.equal(h.app.state.scenario, 'array'); assert.equal(h.app.state.stations[0].heightM, 1.6);
  assert.equal(h.app.state.layers.beamColor, '#4488ff');
  assert.equal(h.app.state.field.lat, model.DEFAULT_FIELD.lat);
  assert.equal(h.app.state.mountSpeed, 60);
});

test('a late catalog update cannot replace servo data or unlock source controls', async () => {
  for (const group of ['active', 'visual']) {
    const h = await harness(), resolve = h.defer('/api/update');
    h.elements.get('update-orbits').dispatchEvent(new Event('click')); await h.flush();
    assert.equal(h.elements.get('update-orbits').disabled, true);
    await h.app.setSync(true); await h.flush();
    const changed = {...metadata, group, default_time: '2019-12-09T20:42:00Z', newest_epoch: '2019-12-09T20:42:00Z'};
    resolve(changed); await h.flush();
    assert.equal(h.elements.get('catalog').value, 'imported');
    assert.equal(h.elements.get('update-orbits').disabled, true);
    assert.equal(h.app.state.time, Date.parse(start));
    await h.app.setSync(false);
    assert.equal(h.elements.get('catalog').value, group);
    assert.equal(h.app.state.time, Date.parse(changed.default_time));
  }
});

test('a missing Earth texture does not block the scene or sync controls', async () => {
  const h = await harness({mapError: true});
  assert.equal(h.elements.get('sync-servo').disabled, false);
  await h.tick(); assert.ok(h.app.scene.drawn);
});

test('sync inherits desktop settings, clock and catalog and mirrors commanded movement', async () => {
  const h = await harness();
  assert.equal(h.elements.get('servo-motion').checked, true);
  assert.equal(h.elements.get('speed').disabled, false);
  await h.app.setSync(true); await h.flush();
  assert.equal(h.app.state.time, Date.parse(start));
  assert.equal(h.elements.get('catalog').value, 'imported');
  for (const id of ['catalog', 'mount-speed', 'field-lat']) assert.equal(h.elements.get(id).disabled, true, id);
  for (const id of ['play', 'now', 'timeline', 'speed', 'observing-time', 'set-time']) assert.equal(h.elements.get(id).disabled, false, id);
  assert.equal(h.elements.get('mount-speed').value, 80);
  assert.equal(h.elements.get('blank-slew').disabled, true);
  assert.equal(h.elements.get('blank-slew').checked, false);
  assert.equal(h.app.state.stations[0].name, 'Servo pointer');
  assert.equal(h.app.state.stations[0].lat, h.api.observer.lat);
  await h.app.pollMounts(); await h.tick(100);
  const row = h.app.scene.drawn.assignments.get(1);
  assert.equal(row.pan, 12); assert.equal(row.phase, 'repositioning'); assert.equal(row.sat.id, 501);
  assert.equal(row.beam_on, false);
  assert.ok(Math.abs(model.lookAt(h.app.state.stations[0], row.beamPosition).el - 70) < 1e-8);
  assert.equal(h.app.state.time, Date.parse(start));
  assert.ok(h.calls.find(c => c.url === '/api/frames' && c.body.sync));
});

test('offline sync hides movement, reconnects, and switching off restores independent state', async () => {
  const h = await harness();
  h.app.state.mode = 'highest'; h.app.state.mountSpeed = 45; h.app.state.minElevation = 20;
  const originalLat = h.app.state.field.lat;
  await h.app.setSync(true); await h.flush(); await h.app.pollMounts();
  h.api.online = false; h.api.error = 'Servo app offline';
  await h.app.pollServo(); await h.tick(100);
  assert.equal(h.app.scene.drawn.assignments.size, 0);
  assert.equal(h.elements.get('sync-status').textContent, 'Servo app offline');
  h.api.online = true; h.api.catalog_revision = 'desktop:2';
  await h.app.pollServo(); await h.flush(); await h.app.pollMounts(); await h.tick(100);
  assert.equal(h.app.scene.drawn.assignments.get(1).sat.id, 501);
  await h.app.setSync(false);
  assert.equal(h.app.state.field.lat, originalLat);
  assert.equal(h.app.state.mountSpeed, 45); assert.equal(h.app.state.minElevation, 20);
  assert.equal(h.elements.get('mode').value, 'highest');
  assert.equal(h.elements.get('catalog').disabled, false);
  assert.equal(h.elements.get('play').disabled, false);
  assert.equal(h.elements.get('blank-slew').checked, true);
});

test('desktop clock changes reload the orbit window and expired samples are hidden', async () => {
  const h = await harness();
  await h.app.setSync(true); await h.flush();
  const count = () => h.calls.filter(c => c.url === '/api/frames').length;
  const before = count();
  h.api.observer.time = '2026-11-08T13:00:00.000Z'; h.api.observer.live = false;
  await h.app.pollServo(); await h.flush();
  assert.ok(count() > before);
  h.app.state.time += 130000;
  await h.tick(100);
  assert.ok(h.app.scene.drawn.satellites.every(s => s.id !== 999));
});
