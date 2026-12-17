import test from 'node:test';
import assert from 'node:assert/strict';
import {liveAircraftTime, visibleAircraft} from '../aircraft.mjs';
import {groundPosition} from '../model.mjs';

test('live aircraft are available only at current time and normal playback', () => {
  const now = Date.parse('2026-11-13T12:00:00Z');
  assert.equal(liveAircraftTime(now, true, 1, now), true);
  for (const [time, playing, speed] of [[now, false, 1], [now, true, 10], [now-31000, true, 1], [NaN, true, 1]])
    assert.equal(liveAircraftTime(time, playing, speed, now), false);
});

test('only fresh aircraft above the current observer horizon are shown', () => {
  const now = Date.parse('2026-11-13T12:00:00Z'), observer = {lat: 0, lon: 0};
  const make = (id, position, age = 0) => ({id, position, observed: new Date(now-age).toISOString()});
  const data = {observer, aircraft: [make('above', groundPosition(0, 0, 10)), make('below', groundPosition(0, 1, .1)),
    make('old', groundPosition(0, 0, 10), 31000), make('future', groundPosition(0, 0, 10), -6000)]};
  assert.deepEqual(visibleAircraft(data, observer, now).map(p => p.id), ['above']);
  assert.deepEqual(visibleAircraft(data, {lat: 1, lon: 0}, now), []);
});
