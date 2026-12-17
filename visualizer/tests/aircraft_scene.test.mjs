import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import vm from 'node:vm';
import * as THREE from '../vendor/three.module.min.js';
import * as model from '../model.mjs';
import * as navigation from '../navigation.mjs';
import * as aircraft from '../aircraft.mjs';

const document = {createElement(tag) {
  if (tag === 'canvas') return {getContext: () => ({beginPath() {}, moveTo() {}, lineTo() {}, closePath() {}, fill() {}})};
  return {style: {}, remove() {}};
}};
const context = vm.createContext({THREE, ...model, ...navigation, ...aircraft, document, Date});
const source = (await readFile(new URL('../aircraft_scene.js', import.meta.url), 'utf8'))
  .replace(/^import .*;\r?\n/gm, '').replace('export class AircraftScene', 'class AircraftScene');
vm.runInContext(source + '\nglobalThis.AircraftScene=AircraftScene;', context);

test('aircraft keep their real altitude and distance, expire, and respect display toggles', () => {
  const view = new context.AircraftScene(new THREE.Scene(), {clientWidth: 1200, clientHeight: 900}, {append() {}});
  const camera = new THREE.PerspectiveCamera(70, 4/3, .05, 2e9); camera.position.set(0, 1.7, 8); camera.lookAt(0, 20, 0); camera.updateMatrixWorld();
  const now = Date.now(), field = model.fieldConfig({lat: 0, lon: 0}), position = model.groundPosition(0, 0, 10);
  const plane = {id: 'abcdef', name: 'TEST123', observed: new Date(now).toISOString(), position,
    trail: [{time: new Date(now-10000).toISOString(), position: model.groundPosition(0, .001, 10)}, {time: new Date(now).toISOString(), position}]};
  const data = {observer: field, aircraft: [plane]}, settings = {field, aircraft: true, aircraftActive: true, aircraftPaths: true, aircraftLabels: true, aircraftData: data};
  view.update(camera, settings);
  assert.equal(view.points.geometry.attributes.position.count, 1);
  assert.ok(Math.abs(view.points.geometry.attributes.position.getY(0)-10000)<.001);
  assert.equal(view.paths.geometry.attributes.position.count, 2); assert.equal(view.labels.get('abcdef').textContent, 'TEST123 · 10.0 km');
  view.update(camera, {...settings, aircraftActive: false});
  assert.equal(view.points.geometry.attributes.position.count, 0); assert.equal(view.labels.size, 0); assert.equal(view.paths.visible, false);
  plane.observed = new Date(now-31000).toISOString(); view.update(camera, settings);
  assert.equal(view.rows.length, 0);
});

test('aircraft paths omit long report gaps and expire with the five-minute history window', () => {
  const view = new context.AircraftScene(new THREE.Scene(), {clientWidth: 1200, clientHeight: 900}, {append() {}});
  const camera = new THREE.PerspectiveCamera(), now = Date.now(), field = model.fieldConfig({lat: 0, lon: 0});
  const position = model.groundPosition(0, 0, 10), observed = new Date(now).toISOString();
  const trail = [now-400000, now-40000, now].map(t => ({time: new Date(t).toISOString(), position}));
  view.update(camera, {field, aircraft: true, aircraftActive: true, aircraftPaths: true,
    aircraftData: {observer: field, aircraft: [{id: 'a', observed, trail, position}]}});
  assert.equal(view.paths.geometry.attributes.position.count, 0);
});
