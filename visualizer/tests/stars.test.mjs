import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {skyDirections, skyArc, siderealDegrees} from '../stars.mjs';

test('catalog sky orientation agrees with independent Astropy/ERFA reference directions', async () => {
  const reference = JSON.parse(await readFile(new URL('./stellar_reference.json', import.meta.url), 'utf8'));
  for (const row of reference.cases) {
    const [actual] = skyDirections([row.direction], row.epoch, Date.parse(row.epoch), {lat: row.latitude, lon: row.longitude});
    const az = row.azimuth * Math.PI / 180, el = row.elevation * Math.PI / 180;
    const expected = [Math.sin(az) * Math.cos(el), Math.sin(el), -Math.cos(az) * Math.cos(el)];
    const separation = 2 * Math.asin(Math.min(1, Math.hypot(...actual.map((v, i) => v - expected[i])) / 2)) * 180 / Math.PI;
    assert.ok(separation < .02, `HIP ${row.hip}: ${separation}°`);
  }
});

test('Earth rotation moves the sky westward and longitude changes its local orientation', () => {
  const epoch = '2000-01-01T12:00:00Z', time = Date.parse(epoch);
  assert.ok(Math.abs(siderealDegrees(time) - 280.46061837) < 1e-9);
  const [then] = skyDirections([[1, 0, 0]], epoch, time + 3600000, {lat: 0, lon: 0});
  assert.ok(then[0] < 0); assert.ok(Math.abs(Math.atan2(-then[0], then[1]) * 180 / Math.PI - 15.04106864) < 1e-7);
  const [east] = skyDirections([[1, 0, 0]], epoch, time, {lat: 0, lon: 90});
  assert.ok(Math.abs(east[0] + 1) < 1e-10);
});

test('constellation arcs stay on the sky sphere and cross coordinate seams without chords', () => {
  for (const [a, b] of [[[1, 0, 0], [0, 1, 0]], [[1, 0, 0], [1, 0, 0]], [[0, .01, Math.sqrt(.9999)], [0, -.01, Math.sqrt(.9999)]]]) {
    const points = skyArc(a, b);
    assert.ok(points.length >= 2);
    for (const p of points) assert.ok(Math.abs(Math.hypot(...p) - 1) < 1e-12);
  }
});
