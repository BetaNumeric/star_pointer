// Exercise the scene geometry and materials with bundled Three.js, without a GPU.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import * as THREE from '../vendor/three.module.min.js';
import * as model from '../model.mjs';
import * as walk from '../walk.mjs';
import * as navigation from '../navigation.mjs';
import * as servo from '../servo.mjs';

const source = (await readFile(new URL('../field_scene.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '').replace('export class FieldScene', 'class FieldScene');
const roomSource = (await readFile(new URL('../indoor_scene.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '').replace('export class IndoorScene', 'class IndoorScene');
const mountSource = (await readFile(new URL('../mount_scene.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '').replace(/^export /gm, '');
const context = vm.createContext({THREE, ...model, ...walk, ...navigation, ...servo, performance,
  window: new EventTarget(), document: {querySelectorAll: () => []}});
vm.runInContext(roomSource + '\nglobalThis.IndoorScene = IndoorScene;', context);
vm.runInContext(mountSource, context);
vm.runInContext(source + '\nglobalThis.FieldScene = FieldScene;', context);

function drawingScene() {
  context.window = new EventTarget();
  const canvas = Object.assign(new EventTarget(), {clientWidth: 1200, clientHeight: 900});
  const view = new context.FieldScene({render() {}}, canvas, {append() {}}, () => {});
  view.updateLabels = () => {};
  return view;
}

test('active pointers share one solid beam color and update it in place', () => {
  const view = drawingScene(), layout = {rows: 1, columns: 2};
  const field = model.layoutField(layout, 'array'), sites = model.makeScenario('array', layout);
  const target = model.groundPosition(field.lat, field.lon, 500), sat = {id: 1, positions: [target]};
  const rows = new Map(sites.map(site => [site.id, {sat, index: 0, beam_on: true, beamPosition: target}]));
  const frames = {start: 'test'};
  view.update(sites, [sat], [target], rows, frames, {field}, 1);
  const [first, second] = view.beams.children;
  assert.equal(view.beams.children.length, 2);
  assert.equal(first.material, second.material);
  assert.equal(first.material.transparent, false);
  assert.equal(first.material.color.getHexString(), model.DEFAULT_BEAM_COLOR.slice(1));
  assert.equal(sites[0].color, sites[1].color);
  const origin = first.position.clone().addScaledVector(new THREE.Vector3(0, -1, 0).applyQuaternion(first.quaternion), first.scale.y / 2);
  assert.ok(Math.abs(origin.y - sites[0].heightM) < 1e-6);
  view.update(sites, [sat], [target], rows, frames, {field, beamColor: '#c45eff'}, 1);
  assert.equal(view.beams.children[0], first);
  assert.equal(first.material.color.getHexString(), 'c45eff');
  rows.get(sites[0].id).beam_on = false;
  view.update(sites, [sat], [target], rows, frames, {field, beamColor: '#c45eff'}, 1);
  assert.deepEqual(view.beams.children.map(beam => beam.userData.station), [sites[1].id]);
  assert.equal(view.beams.children[0].material.color.getHexString(), 'c45eff');
});

test('all mode colors below-horizon dots and updates their colors as visibility changes', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  const above = model.groundPosition(field.lat, field.lon, 500), below = model.groundPosition(-field.lat, field.lon + 180, 500);
  const satellites = [{id: 1}, {id: 2}], frames = {start: 'test'}, settings = {field, satellites: true};
  const colorAt = i => new THREE.Color().fromBufferAttribute(view.skyPoints.geometry.getAttribute('color'), i).getHexString();
  view.update(sites, satellites, [above, below], new Map(), frames, settings, 1);
  assert.equal(view.skyPoints.geometry.getAttribute('position').count, 1); assert.equal(colorAt(0), 'b9d8eb');
  view.update(sites, satellites, [above, below], new Map(), frames, {...settings, allSatellites: true}, 1);
  assert.equal(view.skyPoints.geometry.getAttribute('position').count, 2);
  assert.equal(colorAt(0), 'b9d8eb'); assert.equal(colorAt(1), 'f39c68');
  const attribute = view.skyPoints.geometry.getAttribute('color'), version = attribute.version;
  view.update(sites, satellites, [below, above], new Map(), frames, {...settings, allSatellites: true}, 1);
  assert.equal(view.skyPoints.geometry.getAttribute('color'), attribute);
  assert.ok(attribute.version > version);
  assert.equal(colorAt(0), 'f39c68'); assert.equal(colorAt(1), 'b9d8eb');
  assert.equal(view.displayed.every(Boolean), true);
});

test('a below-horizon tracked path is amber in all mode and hidden in horizon-only mode', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  const above = model.groundPosition(field.lat, field.lon, 500), below = model.groundPosition(-field.lat, field.lon + 180, 500);
  const satellite = {id: 1, positions: [below, below]}, assignments = new Map([[1, {sat: satellite, index: 0, hasTarget: true, beam_on: false}]]);
  const settings = {field, satellites: true, paths: true}, frames = {start: 'test'};
  view.update(sites, [satellite], [below], assignments, frames, settings, 1);
  assert.equal(view.paths.children.length, 0);
  view.update(sites, [satellite], [below], assignments, frames, {...settings, allSatellites: true}, 1);
  assert.equal(view.paths.children.length, 1); assert.equal(view.paths.children[0].material.color.getHexString(), 'f39c68');
  view.update(sites, [satellite], [above], assignments, frames, {...settings, allSatellites: true}, 1);
  assert.equal(view.paths.children[0].material.color.getHexString(), new THREE.Color(sites[0].color).getHexString());
});

test('the local scene draws the pointer stand and optional grid without scenery meshes', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  view.update(sites, [], [], new Map(), {start: 'test'}, {field, grid: true}, 1);
  const meshes = [];
  view.scene.traverse(object => { if (object.isMesh) meshes.push(object); });
  assert.equal(meshes.length, 3);
  assert.ok(meshes.every(mesh => mesh.material === view.mountMaterial));
  for (const mesh of meshes) {
    const color = mesh.geometry.getAttribute('color');
    for (let i = 0; i < color.count; i++) {
      assert.equal(color.getX(i), color.getY(i)); assert.equal(color.getY(i), color.getZ(i));
    }
  }
  assert.equal(view.grid.visible, true);
  view.update(sites, [], [], new Map(), {start: 'test'}, {field, grid: false}, 1);
  assert.equal(view.grid.visible, false);
});

test('indoor mode confines walking, clips visible beams and disposes the room on exit', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  const position = servo.pointAlong(sites[0], 0, 60, 500), sat = {id: 1, positions: [position]};
  const frame = {start: 'test'}, settings = {field, grid: true, satellites: true, indoor: true};
  const row = {sat, index: 0, beam_on: true, beamPosition: position};
  const assignments = new Map([[1, row]]);
  view.configure(field, sites);
  view.walker.z = 21;
  view.update(sites, [sat], [position], assignments, frame, settings, 1);
  const room = view.room;
  assert.equal(view.walker.z, room.walkBounds.z);
  assert.equal(view.skyPoints.visible, false);
  const [beam] = view.beams.children;
  const end = beam.position.clone().addScaledVector(new THREE.Vector3(0, 1, 0).applyQuaternion(beam.quaternion), beam.scale.y / 2);
  assert.ok(Math.abs(end.y - room.height) < 1e-6);
  assert.ok(room.hits.has(1));
  row.beam_on = false;
  view.update(sites, [sat], [position], assignments, frame, settings, 1);
  assert.equal(room.hits.size, 0);
  assert.equal(room.stampCount, 1);
  view.walker.height = 2.8;
  view.update(sites, [sat], [position], assignments, frame, {...settings, ceilingHeight: 2.4}, 1);
  assert.equal(view.room, room);
  assert.equal(room.ceiling.position.y, 2.4);
  assert.ok(room.walls.every(wall => wall.position.y === 1.2 && wall.scale.y === 2.4));
  assert.equal(room.stampCount, 0);
  assert.equal(view.walker.height, room.walkBounds.maxEyeHeight);
  row.beam_on = true;
  view.update(sites, [sat], [position], assignments, frame, {...settings, ceilingHeight: 2.4}, 1);
  const updatedBeam = view.beams.children[0];
  assert.ok(Math.abs(updatedBeam.position.y + updatedBeam.scale.y / 2 * Math.sin(Math.PI / 3) - 2.4) < 1e-6);
  let disposed = false;
  room.trail.geometry.addEventListener('dispose', () => { disposed = true; });
  view.update(sites, [sat], [position], assignments, frame, {...settings, indoor: false}, 1);
  assert.equal(room.group.parent, null); assert.equal(disposed, true);
  assert.equal(view.grid.visible, true); assert.equal(view.skyPoints.visible, true);
});

test('ceiling marks join continuous hits and break when the beam is blanked or intercepted', () => {
  const room = new context.IndoorScene(model.layoutField(), 1);
  const origin = new THREE.Vector3(0, 1.25, 0), green = new THREE.Color('#54f58a'), blue = new THREE.Color('#4488ff');
  const hit = (time, direction, color = green) => {
    room.beginFrame(time, 'test');
    const stop = room.clipBeam(1, origin, direction, 100, 1);
    room.drawTrail(color, .01, 1.7);
    return stop;
  };
  assert.equal(hit(0, new THREE.Vector3(0, 1, 0)), room.height - origin.y);
  hit(70, new THREE.Vector3(0, 3, 1).normalize());
  assert.equal(room.stampCount, 1);
  assert.equal(room.starts.getY(1), 0);
  assert.ok(room.ends.getY(1) > 0);
  assert.equal(hit(140, new THREE.Vector3(1, 0, 0)), room.halfWidth);
  assert.equal(hit(210, new THREE.Vector3(0, -1, 0)), origin.y);
  assert.equal(room.stampCount, 1);
  assert.equal(room.starts.getZ(0), 0);
  hit(280, new THREE.Vector3(0, 2, -1).normalize(), blue);
  assert.equal(room.stampCount, 2);
  assert.equal(room.starts.getY(2), room.ends.getY(2));
  assert.ok(Math.abs(room.colors.getX(2) - blue.r) < 1e-6);
  assert.ok(Math.abs(room.colors.getX(1) - green.r) < 1e-6);
  const fadeBefore = room.fadeTime;
  room.beginFrame(1280, 'test', 2);
  room.drawTrail(blue, .01, 1.7);
  assert.equal(room.fadeTime - fadeBefore, .5);
  assert.equal(room.stampCount, 2);
});

test('a moving stroke reaches every frame and keeps shared edges and fade times through slow frames', () => {
  const room = new context.IndoorScene(model.layoutField(), 1);
  const origin = new THREE.Vector3(0, 1.25, 0), green = new THREE.Color('#54f58a');
  const step = (time, x, z) => {
    room.beginFrame(time, 'test');
    room.clipBeam(1, origin, new THREE.Vector3(x, room.height - origin.y, z).normalize(), 100, 1);
    room.drawTrail(green, .01, 1.7);
  };
  step(0, 0, 0);
  step(16, .04, 0);
  assert.equal(room.stampCount, 1);
  assert.ok(Math.abs(room.ends.getX(1) - .04) < 1e-6);
  step(32, .08, .02);
  assert.equal(room.stampCount, 1);
  assert.ok(Math.abs(room.ends.getX(1) - .08) < 1e-6);
  step(96, .2, .08);
  step(450, .6, .15);
  step(900, 1.2, .3);
  assert.equal(room.stampCount, 4);
  for (let slot = 2; slot <= 4; slot++) {
    assert.equal(room.starts.getX(slot), room.ends.getX(slot - 1));
    assert.equal(room.starts.getY(slot), room.ends.getY(slot - 1));
    assert.equal(room.colors.getW(slot), room.ends.getZ(slot - 1));
    assert.equal(room.joins.getX(slot), room.joins.getZ(slot - 1));
    assert.equal(room.joins.getY(slot), room.joins.getW(slot - 1));
    assert.ok(Math.hypot(room.joins.getX(slot), room.joins.getY(slot)) >= 1);
  }
  const count = room.stampCount;
  for (let i = 1; i < 50; i++) step(900 + i * 60, 1.2, .3);
  assert.equal(room.stampCount, count, 'a stationary beam refreshes its endpoint without stacking dots');
  room.beginFrame(4000, 'test');
  room.drawTrail(green, .01, 1.7);
  step(4500, 2, .5);
  assert.equal(room.starts.getX(5), room.ends.getX(5));
  assert.equal(room.joins.getX(5), 0);
});

test('a stopped playback clock preserves stroke age and resumes with a swept highlight', () => {
  const room = new context.IndoorScene(model.layoutField(), 1);
  const origin = new THREE.Vector3(0, 1.25, 0), green = new THREE.Color('#54f58a');
  const step = (time, x, writing) => {
    room.beginFrame(time, 'session');
    room.clipBeam(1, origin, new THREE.Vector3(x, 2.35, -2).normalize(), 100, 1);
    room.drawTrail(green, .01, 1.7, writing);
  };
  step(0, 0, true); step(60, .3, true);
  const tail = room.hits.get(1).tail, age = room.ends.getZ(tail.slot);
  for (let i = 1; i < 20; i++) step(60 + i * 100, .3, false);
  assert.equal(room.stampCount, 1);
  assert.equal(room.ends.getZ(tail.slot), age);
  assert.equal(room.hits.get(1).tail, tail);
  step(2100, 1, true);
  assert.ok(Math.abs(room.starts.getX(0) - .3) < 1e-6);
  assert.ok(Math.abs(room.ends.getX(0) - 1) < 1e-6);
  assert.equal(room.starts.getX(2), room.ends.getX(1));
});

test('orbit window changes keep the same indoor stroke and hidden paths remain unbuilt', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  const positions = [servo.pointAlong(sites[0], 0, 60, 500)];
  const sat = {id: 1, positions}, assignments = new Map([[1, {sat, index: 0, beam_on: true}]]);
  const settings = {field, indoor: true, trailRevision: 7, paths: true};
  view.update(sites, [sat], positions, assignments, {start: 'first'}, settings, 1);
  const tail = view.room.hits.get(1).tail;
  view.update(sites, [sat], positions, assignments, {start: 'next'}, settings, 1);
  assert.equal(view.room.hits.get(1).tail, tail);
  assert.equal(view.paths.children.length, 0);
  assert.equal(view.skyPoints.geometry.getAttribute('position').count, 0);
  view.update(sites, [sat], positions, assignments, {start: 'next'}, {...settings, trailRevision: 8}, 1);
  assert.notEqual(view.room.hits.get(1).tail, tail);
});

test('long fades grow trail storage while preserving glowing marks and reuse expired slots', () => {
  const room = new context.IndoorScene(model.layoutField(), 1);
  const origin = new THREE.Vector3(0, 1.25, 0), green = new THREE.Color('#54f58a');
  const capacity = room.capacity;
  for (let i = 0; i < capacity * 3; i++) {
    room.beginFrame(i * 60, 'test', 180);
    room.clipBeam(1, origin, new THREE.Vector3(i % 2 ? .5 : -.5, 1, 0).normalize(), 100, 1);
    room.drawTrail(green, .01, 1.7);
  }
  assert.equal(room.stampCount, capacity * 3 - 1);
  assert.ok(room.capacity > room.stampCount);
  assert.equal(room.colors.getW(1), 0);
  assert.ok(room.fadeTime < 1);
  room.setHeight(.8);
  room.beginFrame(capacity * 180 + 2000, 'test', .1);
  assert.equal(room.clipBeam(1, origin, new THREE.Vector3(0, 1, 0), 100, 1), 100);
  assert.equal(room.hits.size, 0);
  room.setHeight(3.6);
  const grownCapacity = room.capacity;
  for (let i = 0; i < grownCapacity + 2; i++) {
    room.beginFrame(capacity * 180 + 4000 + i * 60, 'test', .1);
    room.clipBeam(1, origin, new THREE.Vector3(i % 2 ? .5 : -.5, 1, 0).normalize(), 100, 1);
    room.drawTrail(green, .01, 1.7);
  }
  assert.equal(room.capacity, grownCapacity);
  room.dispose();
});

test('camera FOV applies at walking and field scales', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  for (const range of [1.7, 100]) {
    view.navigation.range = view.navigation.targetRange = range;
    view.update(sites, [], [], new Map(), {start: 'test'}, {field, cameraFov: 105}, 1);
    assert.equal(view.camera.fov, 105);
    assert.equal(view.navigation.pose.fov, 105);
  }
});

test('trail style is independent of the beam and updates existing marks without clearing them', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  const position = servo.pointAlong(sites[0], 0, 60), sat = {id: 1, positions: [position]};
  const assignments = new Map([[1, {sat, index: 0, beam_on: true, beamPosition: position}]]);
  const settings = {field, indoor: true, beamColor: '#4488ff', beamMm: 10};
  view.update(sites, [sat], [position], assignments, {start: 'test'}, settings, 1);
  const room = view.room, geometry = room.trail.geometry;
  assert.equal(room.trail.material.uniforms.trailColor.value.getHexString(), '54f58a');
  assert.equal(room.trail.material.uniforms.trailRadius.value, .085);
  assert.equal(view.beamMaterial.color.getHexString(), '4488ff');
  view.update(sites, [sat], [position], assignments, {start: 'test'},
    {...settings, trailColor: '#ff7733', trailMm: 400}, 1);
  assert.equal(view.room, room); assert.equal(room.trail.geometry, geometry);
  assert.equal(room.stampCount, 1);
  assert.equal(room.trail.material.uniforms.trailColor.value.getHexString(), 'ff7733');
  assert.equal(room.trail.material.uniforms.trailRadius.value, .2);
  assert.equal(view.beams.children[0].scale.x, .005);
});

test('transparent rooms reveal the sky and ceiling pass-through retains the glowing hit', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  const position = servo.pointAlong(sites[0], 0, 60), sat = {id: 1, positions: [position]};
  const assignments = new Map([[1, {sat, index: 0, beam_on: true, beamPosition: position}]]);
  const settings = {field, indoor: true, satellites: true};
  view.update(sites, [sat], [position], assignments, {start: 'test'}, settings, 1);
  const room = view.room, stopped = view.beams.children[0].scale.y;
  view.update(sites, [sat], [position], assignments, {start: 'test'},
    {...settings, roomTransparency: 60, stopAtCeiling: false}, 1);
  assert.ok(view.beams.children[0].scale.y > stopped * 100);
  assert.equal(room.hits.size, 1);
  assert.equal(room.opacity, .4);
  assert.ok(room.surfaces.every(mesh => mesh.material.transparent && !mesh.material.depthWrite && mesh.material.opacity === .4));
  assert.equal(view.insideRoom, true); assert.equal(view.skyHidden, false);
  assert.equal(view.skyPoints.visible, true);
  view.update(sites, [sat], [position], assignments, {start: 'test'}, {...settings, roomTransparency: 100}, 1);
  assert.ok(room.surfaces.every(mesh => !mesh.visible));
  assert.equal(room.seams.visible, false); assert.equal(room.hits.size, 1);
  const wall = room.clipBeam(1, new THREE.Vector3(0, 1.25, 0), new THREE.Vector3(1, 0, 0), 100, 1, false);
  assert.equal(wall, room.halfWidth);
  room.setTransparency(0);
  assert.ok(room.surfaces.every(mesh => mesh.visible && mesh.material.depthWrite && !mesh.material.transparent));
});

test('visual height and spacing support large values and very short mounts remain finite', () => {
  const view = drawingScene();
  for (const height of [.05, 15]) {
    const field = model.layoutField({height, spacing: 5000, rows: 2, columns: 2}, 'array');
    view.configure(field, model.makeScenario('array', field));
    for (const geometry of Object.values(view.mountGeometry.get(height))) {
      assert.ok([...geometry.getAttribute('position').array].every(Number.isFinite));
      assert.ok([...geometry.getAttribute('normal').array].every(Number.isFinite));
    }
    assert.ok(view.grid.geometry.getAttribute('position').count <= 404);
  }
});

test('height changes preserve the walking position and viewing direction', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  view.configure(field, sites);
  Object.assign(view.walker, {x: 3, z: 4, yaw: 1.2, pitch: .8});
  const walker = view.walker;
  const taller = {...field, height: 1.8};
  view.configure(taller, model.makeScenario('single', taller));
  assert.equal(view.walker, walker);
  assert.equal(walker.x, 3); assert.equal(walker.z, 4); assert.equal(walker.yaw, 1.2); assert.equal(walker.pitch, .8);
  assert.equal(view.playerNodes.get(1).mount.pan.position.y, 1.8);
});

test('changing the layout disposes the old grid and mount geometry while reusing the material', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  view.configure(field, sites);
  const oldGrid = view.grid;
  let disposed = 0;
  oldGrid.geometry.addEventListener('dispose', () => disposed++);
  oldGrid.material.addEventListener('dispose', () => disposed++);
  for (const geometry of Object.values(view.mountGeometry.get(field.height))) geometry.addEventListener('dispose', () => disposed++);
  let materialDisposed = false;
  view.mountMaterial.addEventListener('dispose', () => { materialDisposed = true; });
  view.configure(model.layoutField({}, 'array'), model.makeScenario('array'));
  assert.equal(disposed, 5);
  assert.equal(materialDisposed, false);
  assert.equal(oldGrid.parent, null); assert.equal(view.grid.parent, view.scene);
  assert.equal(view.players.children.length, 36); assert.equal(view.playerNodes.size, 36);
  assert.equal(view.mountGeometry.size, 1);
});

test('both servo joints follow reported angles, including pan at zenith and negative tilt with a blanked laser', () => {
  const view = drawingScene(), field = model.layoutField(), sites = model.makeScenario();
  for (const clockwise of [false, true]) {
    const alignment = {reference_azimuth: 137, clockwise};
    for (const [pan, tilt] of [[35, 40], [-50, 40], [-50, -30], [65, 0]]) {
      const az = tilt === 0 ? null : (137 + (clockwise ? pan : -pan) + (tilt < 0 ? 180 : 0) + 360) % 360;
      const pose = {id: 1, pan, tilt, az, el: 90 - Math.abs(tilt), laser_on: false};
      view.update(sites, [], [], new Map(), {start: 'test'}, {field, alignment, mountPoses: [pose]}, 1);
      const mount = view.playerNodes.get(1).mount;
      assert.equal(mount.pan.rotation.y, model.radians(clockwise ? -pan : pan));
      assert.equal(mount.tilt.rotation.x, -model.radians(tilt));
      mount.group.updateMatrixWorld(true);
      const direction = new THREE.Vector3(0, 1, 0).transformDirection(mount.tilt.matrixWorld);
      const origin = new THREE.Vector3(0, field.height, 0);
      const expected = new THREE.Vector3(...model.toLocal(servo.pointAlong(sites[0], az, pose.el), field)).sub(origin).normalize();
      assert.ok(direction.angleTo(expected) < 1e-7);
      assert.equal(view.beams.children.length, 0);
    }
  }
});

test('a closely spaced layout keeps all models identical and moves a trapped walker outside the cluster', () => {
  const view = drawingScene(), layout = {rows: 5, columns: 5, spacing: .25};
  view.configure(model.layoutField(), model.makeScenario());
  Object.assign(view.walker, {x: 0, z: 0});
  const field = model.layoutField(layout, 'array'), sites = model.makeScenario('array', layout);
  view.configure(field, sites);
  const first = view.playerNodes.get(1).mount;
  for (const node of view.playerNodes.values()) {
    assert.equal(node.mount.group.children[0].geometry, first.group.children[0].geometry);
    assert.equal(node.mount.group.children[0].material, first.group.children[0].material);
    assert.ok(Math.hypot(view.walker.x - node.position[0], view.walker.z - node.position[2]) >= .5);
  }
});

test('switching layouts preserves the view direction and avoids placing the walker inside a new stand', () => {
  const view = drawingScene(), field = model.layoutField();
  view.configure(field, model.makeScenario());
  Object.assign(view.walker, {x: 4, z: 4, yaw: 1.2, pitch: .8});
  const array = model.layoutField({}, 'array');
  view.configure(array, model.makeScenario('array'));
  assert.equal(view.walker.yaw, 1.2); assert.equal(view.walker.pitch, .8);
  assert.ok(Math.hypot(view.walker.x - 4, view.walker.z - 4) < 1);
  for (const {position} of view.playerNodes.values()) assert.ok(Math.hypot(view.walker.x - position[0], view.walker.z - position[2]) >= .5);
});

const globeSource = (await readFile(new URL('../scene.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '').replace(/^export /gm, '');
const globeContext = vm.createContext({THREE, ...model, ...navigation});
vm.runInContext(globeSource + '\nglobalThis.geometry = {planetMatrix, earthOccluderGeometry};', globeContext);

test('the globe, satellites and walking scene share exactly the same metre frame', () => {
  for (const field of [model.DEFAULT_FIELD, {lat: 0, lon: 180}, {lat: -89.9, lon: -179.9}, {lat: 90, lon: 0}]) {
    const matrix = globeContext.geometry.planetMatrix(field);
    for (const p of [model.groundPosition(field.lat, field.lon), model.groundPosition(30, -40, 500), [0, 0, 0]]) {
      const actual = new THREE.Vector3(...model.toWorld(p)).applyMatrix4(matrix).toArray();
      const expected = model.toLocal(p, field);
      assert.ok(Math.hypot(...actual.map((v, i) => v - expected[i])) < 1e-7);
    }
  }
});

test('the Earth occluder meets the observer and stays finite at the dateline and poles', () => {
  for (const field of [model.DEFAULT_FIELD, {lat: 0, lon: 179.9}, {lat: -90, lon: 0}, {lat: 90, lon: 180}]) {
    const geometry = globeContext.geometry.earthOccluderGeometry(field), p = geometry.getAttribute('position');
    assert.ok([...p.array].every(Number.isFinite));
    const centre = 48 * 97 + 48;
    assert.ok(Math.hypot(p.getX(centre), p.getY(centre), p.getZ(centre)) < .001);
    const a = new THREE.Vector3().fromBufferAttribute(p, 48 * 97 + 48);
    const b = new THREE.Vector3().fromBufferAttribute(p, 49 * 97 + 48);
    const c = new THREE.Vector3().fromBufferAttribute(p, 48 * 97 + 49);
    assert.ok(b.sub(a).cross(c.sub(a)).y > 0, 'front faces point above the ground');
    geometry.dispose();
  }
});
