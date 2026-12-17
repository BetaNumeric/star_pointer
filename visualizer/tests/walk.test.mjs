import test from 'node:test';
import assert from 'node:assert/strict';
import {DEFAULT_FIELD} from '../model.mjs';
import {EYE_HEIGHT, CROUCH_HEIGHT, LOOK_LIMIT, initialWalker, moveWalker, turnWalker, walkBounds, updateJump} from '../walk.mjs';

test('walker starts outside the array at human eye height', () => {
  const w = initialWalker(DEFAULT_FIELD);
  assert.equal(w.height, 1.7); assert.equal(w.height, EYE_HEIGHT);
  assert.equal(w.x, 0); assert.equal(w.z, 28);
});

test('forward, backward, strafe and heading follow local ground axes', () => {
  const w = initialWalker(DEFAULT_FIELD), z = w.z;
  moveWalker(w, new Set(['KeyW']), .1, DEFAULT_FIELD); assert.ok(Math.abs(w.z - (z - .32)) < 1e-10);
  moveWalker(w, new Set(['KeyS']), .1, DEFAULT_FIELD); assert.ok(Math.abs(w.z - z) < 1e-10);
  moveWalker(w, new Set(['KeyD']), .1, DEFAULT_FIELD); assert.ok(Math.abs(w.x - .32) < 1e-10);
  w.yaw = Math.PI / 2;
  const x = w.x; moveWalker(w, new Set(['ArrowUp']), .1, DEFAULT_FIELD); assert.ok(Math.abs(w.x - x - .32) < 1e-10);
  assert.equal(w.height, 1.7);
});

test('diagonal movement does not walk faster, and opposing inputs cancel', () => {
  const w = initialWalker(DEFAULT_FIELD), old = {...w};
  moveWalker(w, new Set(['KeyW', 'KeyD']), .1, DEFAULT_FIELD);
  assert.ok(Math.abs(Math.hypot(w.x - old.x, w.z - old.z) - .32) < 1e-10);
  const before = {...w};
  moveWalker(w, new Set(['KeyW', 'KeyS', 'KeyA', 'KeyD']), .1, DEFAULT_FIELD);
  assert.deepEqual(w, before);
});

test('Shift slows walking for crouch and Control runs while movement stays bounded per frame', () => {
  const w = initialWalker(DEFAULT_FIELD), before = w.z;
  moveWalker(w, new Set(['KeyW']), 100, DEFAULT_FIELD);
  assert.ok(Math.abs(before - w.z - .32) < 1e-10);
  const z = w.z;
  moveWalker(w, new Set(['KeyW', 'ShiftLeft']), .1, DEFAULT_FIELD);
  assert.ok(Math.abs(z - w.z - .16) < 1e-10);
  const crouchedZ = w.z;
  moveWalker(w, new Set(['KeyW', 'ControlLeft']), .1, DEFAULT_FIELD);
  assert.ok(Math.abs(crouchedZ - w.z - .8) < 1e-10);
});

test('crouch lowers the eye smoothly and releases to stand with ceiling clearance', () => {
  const walker = initialWalker(DEFAULT_FIELD);
  updateJump(walker, new Set(['ShiftLeft']), .05);
  assert.ok(walker.height > CROUCH_HEIGHT && walker.height < EYE_HEIGHT);
  for (let i = 0; i < 30; i++) updateJump(walker, new Set(['ShiftRight']), .05);
  assert.equal(walker.height, CROUCH_HEIGHT);
  updateJump(walker, new Set(['Space', 'ShiftRight']), .1);
  assert.ok(walker.height > CROUCH_HEIGHT);
  for (let i = 0; i < 40; i++) updateJump(walker, new Set(), .05, true, 1.2);
  assert.equal(walker.height, 1.2);
  assert.equal(walker.verticalVelocity, 0);
  for (let i = 0; i < 30; i++) updateJump(walker, new Set(), .05);
  assert.equal(walker.height, EYE_HEIGHT);
});

test('walking does not pass through stands or leave the field boundary', () => {
  const w = initialWalker(DEFAULT_FIELD); w.x = 0; w.z = .6;
  moveWalker(w, new Set(['KeyW']), .1, DEFAULT_FIELD, [[0, 0]]);
  assert.equal(w.z, .6);
  w.x = walkBounds(DEFAULT_FIELD).x;
  moveWalker(w, new Set(['KeyD']), .1, DEFAULT_FIELD);
  assert.equal(w.x, walkBounds(DEFAULT_FIELD).x);
});

test('mouse look has a natural heading and cannot flip the camera', () => {
  const w = initialWalker(DEFAULT_FIELD);
  turnWalker(w, 100, -100); assert.ok(w.yaw > 0); assert.ok(w.pitch > .16);
  turnWalker(w, 0, -1e9); assert.equal(w.pitch, LOOK_LIMIT);
  turnWalker(w, 0, 1e9); assert.equal(w.pitch, -LOOK_LIMIT);
});

test('Space jumps once, lands at eye height, and requires release before another jump', () => {
  const w = initialWalker(DEFAULT_FIELD), keys = new Set(['Space']);
  updateJump(w, keys, .1); assert.ok(w.height > 2);
  for (let i = 0; i < 30; i++) updateJump(w, keys, .05);
  assert.equal(w.height, EYE_HEIGHT); assert.equal(w.verticalVelocity, 0);
  keys.clear(); updateJump(w, keys, .05);
  keys.add('Space'); updateJump(w, keys, .1); assert.ok(w.height > 2);
});

test('jumping cannot retrigger in the air and still settles when leaving the ground view', () => {
  const w = initialWalker(DEFAULT_FIELD), keys = new Set(['Space']);
  updateJump(w, keys, .1); keys.clear(); updateJump(w, keys, .1);
  const velocity = w.verticalVelocity;
  keys.add('Space'); updateJump(w, keys, .1);
  assert.ok(w.verticalVelocity < velocity);
  for (let i = 0; i < 40; i++) updateJump(w, new Set(), .05, false);
  updateJump(w, keys, .1, false); assert.equal(w.height, EYE_HEIGHT);
});
