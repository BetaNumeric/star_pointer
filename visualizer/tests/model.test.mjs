import test from 'node:test';
import assert from 'node:assert/strict';
import {DEFAULT_FIELD, MOUNT_COLOR, fieldConfig, fieldStations, layoutField, makeScenario, groundPosition, localAxes, toLocal, lookAt,
  interpolateFrames, assignTargets, skyVisibility} from '../model.mjs';

test('sky visibility uses the ground horizon at every orbital distance', () => {
  const station = makeScenario()[0], origin = groundPosition(station.lat, station.lon), up = localAxes(station).up;
  const positions = [35786, 500, -1000].map(range => origin.map((v, i) => v + up[i] * range));
  assert.ok(Math.abs(lookAt(station, positions[0]).range - (35786 - station.heightM / 1000)) < 1e-7);
  assert.deepEqual(skyVisibility(positions, station), [true, true, false]);
  assert.deepEqual(skyVisibility(positions, {lat: -station.lat, lon: station.lon + 180}), [false, false, false]);
});

test('rising and setting objects change visibility between orbit samples', () => {
  const station = makeScenario()[0], origin = groundPosition(station.lat, station.lon), axes = localAxes(station);
  const point = height => origin.map((v, i) => v + axes.east[i] * 2000 + axes.up[i] * height);
  const frames = {start: '2026-11-08T12:00:00Z', duration: 20, step: 10,
    satellites: [{id: 1, positions: [point(-10), point(10), point(-10)]}]};
  const start = Date.parse(frames.start);
  for (const [seconds, visible] of [[0, false], [6, true], [14, true], [16, false], [20, false]]) {
    assert.deepEqual(skyVisibility(interpolateFrames(frames, start + seconds * 1000), station), [visible]);
  }
});

const reference = {lat: 53.073635, lon: 8.806422};
const xyz = (east, north, up) => {
  const origin = groundPosition(reference.lat, reference.lon), axes = localAxes(reference);
  return origin.map((v, i) => v + east * axes.east[i] + north * axes.north[i] + up * axes.up[i]);
};
const ranked = (stations, points, previous = new Map(), minElevation = 0) => assignTargets(
  stations, points.map((_, i) => ({id: i + 100, name: `SAT ${i}`})), points,
  {mode: 'ranked', distinct: true, reference, minElevation}, previous);

test('array template is a 36-player, 40 by 40 metre field centered on Bremen', () => {
  const players = fieldStations();
  assert.equal(players.length, 36);
  const local = players.map(s => toLocal(groundPosition(s.lat, s.lon), reference));
  assert.ok(Math.abs(Math.max(...local.map(p => p[0])) - 20) < .001);
  assert.ok(Math.abs(Math.min(...local.map(p => p[0])) + 20) < .001);
  assert.ok(Math.abs(Math.max(...local.map(p => p[2])) - 20) < .001);
  assert.ok(Math.abs(Math.hypot(...local[0].map((v, i) => v - local[1][i])) - 8) < .001);
  assert.ok(players.every(s => s.heightM === 1.25 && s.color === MOUNT_COLOR));
});

test('Single is the default layout and uses the configured location and height', () => {
  assert.equal(makeScenario().length, 1);
  const saved = {...DEFAULT_FIELD, lat: -33.8, lon: 151.2, height: 1.8, rows: 4, columns: 5};
  const field = layoutField(saved), sites = makeScenario('single', saved);
  assert.equal(field.rows, 1); assert.equal(field.columns, 1);
  assert.equal(sites[0].lat, saved.lat); assert.equal(sites[0].lon, saved.lon);
  assert.equal(sites[0].heightM, 1.8);
  assert.equal(makeScenario('array', saved).length, 20);
  assert.equal(saved.rows, 4); assert.equal(saved.columns, 5);
  assert.throws(() => makeScenario('network'));
});

test('one to 100 pointers preserve metre spacing and unique IDs', () => {
  assert.equal(fieldStations({rows: 1, columns: 1}).length, 1);
  const players = fieldStations({rows: 10, columns: 10, spacing: 2});
  assert.equal(players.length, 100); assert.equal(new Set(players.map(p => p.id)).size, 100);
  assert.ok(Math.abs(toLocal(groundPosition(players[0].lat, players[0].lon), reference)[0] + 9) < .001);
  assert.equal(fieldStations({rows: 1, columns: 100, height: 12, spacing: 50}).length, 100);
  assert.equal(fieldConfig({height: .01, spacing: .001}).height, .01);
});

test('positive sub-metre spacing produces correctly placed pointers', () => {
  for (const spacing of [.1, .25, .5, .75]) {
    const sites = fieldStations({rows: 2, columns: 3, spacing});
    const a = toLocal(groundPosition(sites[0].lat, sites[0].lon), reference);
    const b = toLocal(groundPosition(sites[1].lat, sites[1].lon), reference);
    assert.ok(Math.abs(Math.hypot(...a.map((v, i) => v - b[i])) - spacing) < .000001);
  }
});

test('invalid layouts cannot generate a corrupt or unbounded array', () => {
  for (const value of [{rows: 0}, {columns: 101}, {rows: 11, columns: 10}, {rows: 2.5}, {spacing: NaN}, {spacing: 0}, {spacing: -.1},
    {height: 0}, {height: Infinity}, {lat: 91}, {lon: Infinity}]) assert.throws(() => fieldConfig(value));
});

test('Earth-fixed geometry converts to east/up/south metre axes', () => {
  assert.ok(toLocal(groundPosition(reference.lat, reference.lon), reference).every(v => Math.abs(v) < 1e-9));
  const p = toLocal(xyz(.008, .012, .0017), reference);
  [8, 1.7, -12].forEach((n, i) => assert.ok(Math.abs(p[i] - n) < 1e-6));
});

test('distance ranks are slant range, not elevation or altitude', () => {
  const players = fieldStations({rows: 1, columns: 3});
  const points = [xyz(0, 0, 1000), xyz(100, 0, 100), xyz(0, 0, 300)];
  const rows = ranked(players, points);
  assert.deepEqual([...rows.values()].map(r => r.sat.id), [101, 102, 100]);
  assert.deepEqual([...rows.values()].map(r => r.rank), [1, 2, 3]);
  assert.ok(rows.get(1).el < rows.get(3).el);
});

test('ranks change when the closest satellites swap, ignoring held or pinned choices', () => {
  const players = fieldStations({rows: 1, columns: 2}); players[0].pinned = 101;
  const previous = new Map([[1, 101], [2, 100]]);
  assert.deepEqual([...ranked(players, [xyz(0, 0, 200), xyz(0, 0, 300)], previous).values()].map(r => r.sat.id), [100, 101]);
  assert.deepEqual([...ranked(players, [xyz(0, 0, 400), xyz(0, 0, 300)], previous).values()].map(r => r.sat.id), [101, 100]);
});

test('equal ranges use deterministic NORAD ID ordering', () => {
  const players = fieldStations({rows: 1, columns: 2}), points = [xyz(0, 0, 500), xyz(0, 0, 500)];
  const rows = ranked(players, points); assert.deepEqual([...rows.values()].map(r => r.sat.id), [100, 101]);
});

test('below-horizon targets are excluded, and surplus pointers wait', () => {
  const players = fieldStations({rows: 2, columns: 2});
  const rows = ranked(players, [xyz(0, 0, -10), xyz(0, 0, 500)]);
  assert.equal(rows.size, 1); assert.equal(rows.get(1).sat.id, 101); assert.equal(rows.has(2), false);
  assert.equal(ranked(players, [xyz(100, 0, 10)], new Map(), 20).size, 0);
});

test('directions and displayed range come from each actual elevated emitter', () => {
  const players = fieldStations({rows: 1, columns: 2, spacing: 20, height: 1.5});
  const p = xyz(50, 20, 400), rows = ranked(players, [p, p]);
  for (const player of players) {
    const actual = lookAt(player, p), row = rows.get(player.id);
    assert.ok(Math.abs(row.range - actual.range) < 1e-10);
    assert.ok(Math.abs(row.az - actual.az) < 1e-10);
    assert.ok(Math.abs(row.rankedRange - lookAt(reference, p).range) < 1e-10);
  }
  assert.notEqual(rows.get(1).az, rows.get(2).az);
});

test('all 36 pointers get different targets with coherent rank order', () => {
  const players = fieldStations(), points = Array.from({length: 50}, (_, i) => xyz(50, 50, 250 + (49 - i) * 10));
  const rows = ranked(players, points);
  assert.equal(rows.size, 36); assert.equal(new Set([...rows.values()].map(r => r.sat.id)).size, 36);
  const ranges = [...rows.values()].map(r => r.rankedRange);
  assert.deepEqual(ranges, [...ranges].sort((a, b) => a - b));
});

test('frame interpolation never extrapolates beyond known orbit samples', () => {
  const start = Date.parse('2026-11-08T12:00:00Z');
  const frames = {start: new Date(start).toISOString(), duration: 10, step: 10,
    satellites: [{positions: [[1, 2, 3], [11, 22, 33]]}]};
  assert.deepEqual(interpolateFrames(frames, start + 5000), [[6, 12, 18]]);
  assert.deepEqual(interpolateFrames(frames, start + 10000), [[11, 22, 33]]);
  assert.equal(interpolateFrames(frames, start - 1), null);
  assert.equal(interpolateFrames(frames, start + 10001), null);
});
