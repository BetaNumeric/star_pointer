import test from 'node:test';
import assert from 'node:assert/strict';
import {utcInput, parseUtcInput} from '../time.mjs';

test('the date picker round-trips in UTC, including leap days and daylight-saving boundaries', () => {
  for (const iso of ['2024-02-29T00:00:00Z', '2026-03-29T02:30:00Z', '2026-10-25T02:30:00Z', '1970-01-01T00:00:00Z'])
    assert.equal(parseUtcInput(utcInput(Date.parse(iso))), Date.parse(iso));
  assert.equal(parseUtcInput('2026-11-13T08:30'), Date.parse('2026-11-13T08:30:00Z'));
});

test('invalid dates and times fail instead of rolling over to a different day', () => {
  for (const value of ['', '2025-02-29T12:00', '2026-13-01T12:00', '2026-11-13T24:00', '1899-12-31T23:59', '2101-01-01T00:00', '2026-11-13T12:00Z'])
    assert.throws(() => parseUtcInput(value));
});
