import test from 'node:test';
import assert from 'node:assert/strict';
import {DEFAULT_FIELD, fromLocal, toLocal, groundPosition, geodetic} from '../model.mjs';
import {initialWalker} from '../walk.mjs';
import {Navigation, cameraPose, presetRange, MIN_RANGE, MAX_RANGE, earthOccludes} from '../navigation.mjs';

const finish = (nav, walker, field = DEFAULT_FIELD) => {
  let pose;
  for (let i = 0; i < 500; i++) pose = nav.update(1 / 60, walker, field);
  return pose;
};

test('Earth-fixed coordinates round-trip from millimetres to orbital distances', () => {
  for (const field of [DEFAULT_FIELD, {lat: 90, lon: 0}, {lat: -90, lon: 180}, {lat: 0, lon: -179.99}]) {
    for (const p of [[.001, 1.7, 8], [10, 0, -30], [1e7, -1e6, 5e7]]) {
      const result = toLocal(fromLocal(p, field), field);
      assert.ok(Math.hypot(...result.map((v, i) => v - p[i])) < 1e-7);
    }
  }
});

test('all flight shortcuts use intermediate camera positions and return to the saved walking spot', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  Object.assign(walker, {x: 3, z: 4, yaw: .4, pitch: .2});
  const saved = {...walker};
  for (const name of ['field', 'regional', 'globe', 'walk']) {
    const old = nav.range;
    nav.flyTo(name, DEFAULT_FIELD, walker);
    assert.equal(nav.range, old, 'clicking a shortcut does not teleport the camera');
    const start = nav.update(1 / 60, walker, DEFAULT_FIELD);
    assert.equal(start.flying, true);
    assert.notEqual(start.range, presetRange(name, DEFAULT_FIELD));
    const end = finish(nav, walker);
    assert.equal(end.range, presetRange(name, DEFAULT_FIELD));
    assert.equal(end.walking, name === 'walk');
  }
  assert.deepEqual(walker, saved);
});

test('wheel zoom crosses every scale, clamps extremes, and cancels an active flight', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD), stages = new Set();
  for (let i = 0; i < 40; i++) {
    nav.zoom(120, walker); const pose = finish(nav, walker); stages.add(pose.stage);
  }
  assert.equal(nav.range, MAX_RANGE); assert.deepEqual([...stages], ['field', 'regional', 'globe']);
  nav.flyTo('walk', DEFAULT_FIELD, walker); nav.update(.1, walker, DEFAULT_FIELD);
  const current = nav.range; nav.zoom(100, walker);
  assert.equal(nav.flight, null); assert.ok(nav.targetRange > current);
  for (let i = 0; i < 40; i++) nav.zoom(-500, walker);
  const end = finish(nav, walker); assert.equal(end.range, MIN_RANGE); assert.equal(end.walking, true);
});

test('flights follow elapsed time even at low frame rates, while walking steps stay bounded', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  nav.flyTo('globe', DEFAULT_FIELD, walker);
  for (let i = 0; i < 6; i++) nav.update(.5, walker, DEFAULT_FIELD);
  assert.equal(nav.flight, null); assert.equal(nav.range, presetRange('globe', DEFAULT_FIELD));
  nav.flyTo('walk', DEFAULT_FIELD, walker); nav.update(5, walker, DEFAULT_FIELD);
  assert.equal(nav.walking, true);
  const z = walker.z; nav.update(5, walker, DEFAULT_FIELD, new Set(['KeyW']));
  assert.ok(Math.abs(walker.z - z) <= .321);
});

test('camera stays outside the ellipsoid at every scale and extreme orbit angle', () => {
  for (const location of [DEFAULT_FIELD, {lat: 0, lon: 0}, {lat: 90, lon: 180}, {lat: -89.99, lon: -179.99}]) {
    const field = {...DEFAULT_FIELD, ...location};
    const walker = initialWalker(field);
    for (let i = 0; i <= 180; i++) {
      const range = MIN_RANGE * (MAX_RANGE / MIN_RANGE) ** (i / 180);
      for (const polar of [0, .95, Math.PI / 2, Math.PI]) {
        const pose = cameraPose(range, i * .4, polar, walker, field);
        assert.ok([...pose.position, ...pose.target, pose.fov].every(Number.isFinite));
        assert.ok(geodetic(fromLocal(pose.position, field)).altitude * 1000 >= 1.699, `${field.lat}, ${range}, ${polar}`);
        assert.ok(Math.hypot(...pose.position.map((v, k) => v - pose.target[k])) > .1);
      }
    }
  }
});

test('walking input works on the ground and does not move the saved walking spot in orbit', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD), z = walker.z;
  nav.update(.1, walker, DEFAULT_FIELD, new Set(['KeyW'])); assert.ok(walker.z < z);
  nav.drag(40, -20, walker); assert.ok(walker.yaw > 0); assert.ok(walker.pitch > .16);
  nav.flyTo('globe', DEFAULT_FIELD, walker); finish(nav, walker);
  const position = [walker.x, walker.z];
  nav.drag(30, -100_000, walker); nav.update(.1, walker, DEFAULT_FIELD, new Set(['KeyW']));
  assert.deepEqual([walker.x, walker.z], position); assert.ok(Number.isFinite(nav.polar));
});

test('the ground camera follows jump height while walking, but Space cannot jump in orbit', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD), z = walker.z;
  const jumping = nav.update(.1, walker, DEFAULT_FIELD, new Set(['Space', 'KeyW']));
  assert.equal(jumping.walking, true); assert.ok(walker.height > 2); assert.ok(walker.z < z);
  assert.ok(Math.abs(jumping.position[1] - walker.height) < 1e-6);
  nav.flyTo('field', DEFAULT_FIELD, walker); finish(nav, walker);
  nav.update(.1, walker, DEFAULT_FIELD, new Set(['Space']));
  assert.equal(walker.height, 1.7); assert.equal(walker.verticalVelocity, 0);
});

test('the camera follows crouched eye height and restores standing height when Shift is released', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  let pose;
  for (let i = 0; i < 30; i++) pose = nav.update(.05, walker, DEFAULT_FIELD, new Set(['ShiftLeft']));
  assert.ok(Math.abs(pose.position[1] - .9) < 1e-6);
  assert.ok(Math.abs(pose.altitude - .9) < .001);
  assert.equal(pose.walking, true);
  for (let i = 0; i < 30; i++) pose = nav.update(.05, walker, DEFAULT_FIELD);
  assert.ok(Math.abs(pose.position[1] - 1.7) < 1e-6);
});

test('home returns smoothly to the entrance while Ground keeps the previous walking position', () => {
  const nav = new Navigation(), walker = {...initialWalker(DEFAULT_FIELD), x: 10, z: 3, yaw: 2};
  nav.flyTo('globe', DEFAULT_FIELD, walker); finish(nav, walker);
  nav.flyTo('walk', DEFAULT_FIELD, walker, true);
  assert.equal(walker.x, 10); finish(nav, walker);
  assert.equal(walker.x, 0); assert.equal(walker.z, initialWalker(DEFAULT_FIELD).z); assert.equal(walker.yaw, 0);
});

test('Earth hides far-side satellites and labels without hiding overhead or ground endpoints', () => {
  const observer = groundPosition(DEFAULT_FIELD.lat, DEFAULT_FIELD.lon, .0017);
  assert.equal(earthOccludes(observer, groundPosition(DEFAULT_FIELD.lat, DEFAULT_FIELD.lon, 500)), false);
  assert.equal(earthOccludes(observer, groundPosition(DEFAULT_FIELD.lat, DEFAULT_FIELD.lon)), false);
  assert.equal(earthOccludes(observer, groundPosition(-DEFAULT_FIELD.lat, DEFAULT_FIELD.lon + 180, 500)), true);
  assert.equal(earthOccludes(groundPosition(90, 0, 1000), groundPosition(-90, 0, 500)), true);
  assert.equal(earthOccludes(observer, observer), false);
});

test('field free look reaches the zenith without moving the camera or losing ground clearance', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  nav.flyTo('field', DEFAULT_FIELD, walker); const start = finish(nav, walker);
  nav.drag(0, -1000, walker, true); const sky = nav.update(.1, walker, DEFAULT_FIELD);
  assert.deepEqual(sky.position, start.position);
  assert.ok(nav.viewAngles().pitch > Math.PI * .49);
  nav.drag(0, 10, walker, true); nav.update(.1, walker, DEFAULT_FIELD);
  assert.ok(nav.viewAngles().pitch < Math.PI * .49, 'dragging away from the look limit responds immediately');
});

test('mouse look during the last zoom step does not cancel landing or turn the view away', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  nav.range = nav.targetRange = 8; nav.update(.1, walker, DEFAULT_FIELD);
  nav.zoom(-500, walker);
  for (let i = 0; i < 120; i++) { nav.drag(1, -1, walker); nav.update(1 / 60, walker, DEFAULT_FIELD); }
  assert.equal(nav.targetRange, MIN_RANGE); assert.equal(nav.walking, true);
  assert.ok(walker.pitch > 0);
  assert.ok(Math.abs(nav.viewAngles().yaw - walker.yaw) < 1e-8);
  assert.ok(Math.abs(nav.viewAngles().pitch - walker.pitch) < 1e-8);
});

test('the last small inward wheel gesture lands, and zero pointer motion leaves flights running', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  nav.range = nav.targetRange = MIN_RANGE * 1.15; nav.walking = false;
  nav.zoom(-1, walker); assert.equal(finish(nav, walker).walking, true);
  nav.flyTo('field', DEFAULT_FIELD, walker); nav.drag(0, 0, walker);
  assert.notEqual(nav.flight, null);
});

test('shortcuts smoothly restore orbit framing after free look', () => {
  const nav = new Navigation(), walker = initialWalker(DEFAULT_FIELD);
  nav.flyTo('field', DEFAULT_FIELD, walker); finish(nav, walker);
  nav.drag(30, -600, walker, true); const start = nav.update(.1, walker, DEFAULT_FIELD);
  nav.flyTo('field', DEFAULT_FIELD, walker);
  const first = nav.update(.001, walker, DEFAULT_FIELD);
  assert.ok(Math.hypot(...first.target.map((v, i) => v - start.target[i])) < .01);
  finish(nav, walker); assert.equal(nav.freeLook, null);
  assert.ok(nav.viewAngles().pitch < 0);
});
