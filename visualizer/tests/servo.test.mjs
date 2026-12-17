import test from 'node:test';
import assert from 'node:assert/strict';
import {fieldStations, lookAt, groundPosition, length} from '../model.mjs';
import {linkFresh, mountAssignments, pointAlong, PoseBuffer, syncStations} from '../servo.mjs';

test('commanded beam direction is independent of the selected satellite while slewing', () => {
  const sites = fieldStations({rows: 1, columns: 1}), sat = {id: 123, name: 'Target', positions: []};
  const position = pointAlong(sites[0], 270, 45, 600);
  const snapshot = {pointers: [{id: 1, enabled: true, az: 90, el: 30, target_id: 123, phase: 'repositioning'}]};
  const result = mountAssignments(sites, [sat], [position], snapshot), row = result.assignments.get(1);
  const beam = lookAt(sites[0], row.beamPosition);
  assert.ok(Math.abs(beam.az - 90) < 1e-8);
  assert.ok(Math.abs(beam.el - 30) < 1e-8);
  assert.ok(Math.abs(row.range - 600) < 1e-8);
  assert.equal(row.sat.id, 123);
  assert.equal(row.phase, 'repositioning');
});

test('tracked objects outside the display pool are added without changing frame data', () => {
  const sites = fieldStations({rows: 1, columns: 1}), position = pointAlong(sites[0], 90, 45);
  const satellites = [], positions = [];
  const result = mountAssignments(sites, satellites, positions, {satellites: [{id: 456, name: 'Outside pool', position}],
    pointers: [{id: 1, enabled: true, az: 90, el: 45, target_id: 456}]});
  assert.equal(result.assignments.get(1).sat.id, 456);
  assert.equal(result.satellites.length, 1);
  assert.equal(satellites.length, 0); assert.equal(positions.length, 0);
});

test('manual directions and waiting mounts still show their commanded direction', () => {
  const sites = fieldStations({rows: 1, columns: 1});
  const result = mountAssignments(sites, [], [], {pointers: [{id: 1, enabled: true, az: null, el: 90}]});
  const row = result.assignments.get(1), beam = lookAt(sites[0], row.beamPosition);
  assert.equal(row.hasTarget, false);
  assert.ok(Math.abs(beam.el - 90) < 1e-8);
  assert.equal(mountAssignments(sites, [], [], {pointers: [{id: 1, enabled: false}]}).assignments.size, 0);
});

test('the real stand uses the exact observer and other stands keep their metre spacing', () => {
  const observer = {lat: 40, lon: -70};
  for (const rows of [1, 5, 6]) {
    const sites = fieldStations({rows, columns: rows, ...observer});
    const synced = syncStations(sites, observer), first = synced[0];
    assert.equal(first.lat, observer.lat); assert.equal(first.lon, observer.lon);
    assert.equal(first.eastM, 0); assert.equal(first.northM, 0);
    assert.ok(synced.every(site => site.color === sites[0].color));
    assert.equal(synced.length, rows * rows);
    const distances = synced.slice(1).map(s => length(groundPosition(s.lat, s.lon).map((v, i) => v - groundPosition(first.lat, first.lon)[i])) * 1000);
    assert.ok(distances.every(d => d > 4));
    assert.notEqual(sites[0].name, first.name);
  }
});

test('an expired connection is never treated as live', () => {
  assert.equal(linkFresh(-Infinity, 100), false);
  assert.equal(linkFresh(1000, 3500), true);
  assert.equal(linkFresh(1000, 4001), false);
});

test('report interpolation stays within reported angles and crosses the zenith continuously', () => {
  const buffer = new PoseBuffer(), alignment = {reference_azimuth: 90, clockwise: false};
  buffer.push([{id: 1, mode: 'MOVING', enabled: true, pan: -10, tilt: 10}], 1000);
  buffer.push([{id: 1, mode: 'MOVING', enabled: true, pan: 10, tilt: -10}], 1250);
  const middle = buffer.sample(1375, alignment)[0];
  assert.equal(middle.pan, 0); assert.equal(middle.tilt, 0);
  assert.equal(middle.el, 90); assert.equal(middle.az, null);
  const end = buffer.sample(2000, alignment)[0];
  assert.equal(end.pan, 10); assert.equal(end.tilt, -10);
  buffer.push([{id: 1, mode: 'HOLD', enabled: true, pan: 11, tilt: -11}], 1500);
  assert.equal(buffer.sample(1500, alignment)[0].pan, 11);
  buffer.push([{id: 1, enabled: false}], 1600);
  assert.equal(buffer.sample(1600, alignment)[0].enabled, false);
  buffer.clear(); assert.deepEqual(buffer.sample(1700, alignment), []);
});

test('laser blanking retains target metadata and head pose while marking the beam dark', () => {
  const sites = fieldStations({rows: 1, columns: 1});
  const position = pointAlong(sites[0], 90, 45);
  const pose = {id: 1, enabled: true, laser_on: false, laser_requested: true, mode: 'MOVING',
    az: 100, el: 70, pan: -10, tilt: 20, target_id: 123, phase: 'acquiring'};
  const result = mountAssignments(sites, [{id: 123, name: 'Target', positions: []}], [position], {pointers: [pose]});
  assert.equal(result.assignments.get(1).beam_on, false);
  assert.equal(result.assignments.get(1).sat.id, 123);
  assert.equal(result.assignments.get(1).pan, -10);
  const buffer = new PoseBuffer(), alignment = {reference_azimuth: 90, clockwise: false};
  buffer.push([pose], 1000);
  buffer.push([{...pose, laser_on: true, pan: -20, tilt: 30}], 1250);
  assert.equal(buffer.sample(1250, alignment)[0].pan, -20); // No display-lag flash at an older direction.
  buffer.push([{...pose, laser_requested: false}], 1500);
  assert.equal(buffer.sample(1500, alignment)[0].laser_on, false);
});
