import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import * as THREE from '../vendor/three.module.min.js';
import * as model from '../model.mjs';
import * as navigation from '../navigation.mjs';
import * as stars from '../stars.mjs';

const document = {createElement(tag) {
  if (tag === 'canvas') return {getContext: () => ({createRadialGradient: () => ({addColorStop() {}}), fillRect() {}})};
  return {style: {}, remove() {this.removed = true;}};
}};
const context = vm.createContext({THREE, ...model, ...navigation, ...stars, document});
const source = (await readFile(new URL('../star_scene.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '').replace('export class StarScene', 'class StarScene');
vm.runInContext(source + '\nglobalThis.StarScene = StarScene;', context);
const epoch = '2000-01-01T12:00:00Z';
const data = {epoch, stars: [{hip: 1, name: 'A', magnitude: 1, direction: [1, 0, 0]},
  {hip: 2, name: 'B', magnitude: 2, direction: [Math.cos(.2), Math.sin(.2), 0]}],
  patterns: [{name: 'Guide', paths: [[1, 2]]}]};
function fixture() {
  const sky = new context.StarScene(new THREE.Scene(), {clientWidth: 1200, clientHeight: 900}, {append() {}});
  const camera = new THREE.PerspectiveCamera(70, 4/3, .05, 2e9);
  camera.position.set(0, 1.7, 8); camera.up.set(0, 0, -1); camera.lookAt(0, 10, 8); camera.updateMatrixWorld();
  return {sky, camera, settings: {starData: data, time: Date.parse(epoch), field: model.fieldConfig({lat: 0, lon: 0}), stars: true, constellations: true, starLabels: false}};
}

test('real stars and curved guides live on a camera-centered sky sphere without zoom parallax', () => {
  const {sky, camera, settings} = fixture(); sky.update(camera, settings);
  assert.equal(sky.points.reduce((n, p) => n + p.geometry.attributes.position.count, 0), 2);
  const line = sky.lines.geometry.attributes.position;
  assert.ok(line.count > 2);
  for (let i = 0; i < line.count; i++) assert.ok(Math.abs(new THREE.Vector3().fromBufferAttribute(line, i).length() / stars.SKY_RADIUS - 1) < 1e-6);
  const before = [...sky.points[0].geometry.attributes.position.array];
  camera.position.set(1e8, 5e7, 1e7); camera.updateMatrixWorld(); sky.update(camera, settings);
  assert.deepEqual([...sky.points[0].geometry.attributes.position.array], before);
  assert.equal(sky.shell.position.equals(camera.position), true);
});

test('stars, constellation lines and sky labels toggle independently', () => {
  const {sky, camera, settings} = fixture(); sky.update(camera, settings);
  assert.equal(sky.labels.size, 0);
  sky.update(camera, {...settings, starLabels: true}); assert.equal(sky.labels.size, 2);
  sky.update(camera, {...settings, stars: false, starLabels: true});
  assert.equal(sky.points.every(p => !p.visible), true); assert.equal(sky.lines.visible, true);
  assert.equal(sky.labels.size, 1);
  sky.update(camera, {...settings, constellations: false});
  assert.equal(sky.lines.visible, false); assert.equal(sky.points.every(p => p.visible), true);
  sky.update(camera, {...settings, stars: false, constellations: false}); assert.equal(sky.shell.visible, false);
});

test('a large clock jump hides old sky data and rebuilding disposes the previous geometry', () => {
  const {sky, camera, settings} = fixture(); sky.update(camera, settings);
  let disposed = 0; sky.lines.geometry.addEventListener('dispose', () => disposed++);
  const time = settings.time + stars.STAR_REFRESH_MS + 1;
  sky.update(camera, {...settings, time}); assert.equal(sky.shell.visible, false);
  sky.update(camera, {...settings, time, starData: {...data, epoch: new Date(time).toISOString()}});
  assert.equal(sky.shell.visible, true); assert.equal(disposed, 1);
});
