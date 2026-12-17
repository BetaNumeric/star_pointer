import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {interpolateFrames, lookAt} from '../model.mjs';
import {demoData} from '../demo.mjs';

const require = createRequire(import.meta.url);
globalThis.satellite = require('../../phone_controller/vendor/satellite.min.js');
const sample = JSON.parse(await readFile(new URL('../data/sample-orbits.json', import.meta.url), 'utf8'));

test('browser data uses recorded orbits and the same Earth-fixed frame as the local viewer', () => {
  const stars = {stars: []};
  const request = demoData(sample, stars);
  const metadata = request('/api/bootstrap');
  const station = {lat: 53.073635, lon: 8.806422};
  const input = {time: metadata.default_time, window: 120, stations: [station]};
  assert.equal(metadata.default_time, sample.downloaded);
  assert.equal(request('/api/stars'), stars);
  const all = request('/api/frames', {...input, all_satellites: true});
  const visible = request('/api/frames', {...input, all_satellites: false});
  assert.equal(all.satellites.length, metadata.count);
  assert.ok(visible.satellites.length > 0 && visible.satellites.length < all.satellites.length);
  assert.ok(visible.satellites.every(sat => sat.positions.some(position => lookAt(station, position).el >= 0)));
  const sat = all.satellites.find(sat => sat.id === 900);
  const expected = [-1488.87188, 928.02875, 7147.84499]; // Python SGP4 at the bundled snapshot time.
  sat.positions[0].forEach((value, i) => assert.ok(Math.abs(value - expected[i]) < .02));
  assert.equal(sat.positions.length, 13);
  assert.ok(interpolateFrames(all, Date.parse(input.time) + 5000));
  assert.throws(() => request('/api/servo'), /requires the local visualizer/);
});
