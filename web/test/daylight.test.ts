// Unit tests for the plot's time of day (src/daylight.ts): the HUD and the clocks in a plot say the plot's time,
// from the UTC offset the server's time carries, wherever the viewer is. Run with: cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isoOffset, plotDate } from '../src/daylight.ts';

test('a plot date reads the plot time in its local fields', () => {
  const ms = Date.parse('2026-10-27T01:35:42Z');
  const d = plotDate(480, ms); // UTC+8: 09:35 on Tuesday
  assert.equal(d.getHours(), 9);
  assert.equal(d.getMinutes(), 35);
  assert.equal(d.getDay(), 2);
  const west = plotDate(-300, ms); // UTC-5: 20:35 on Monday
  assert.equal(west.getHours(), 20);
  assert.equal(west.getDay(), 1);
  assert.equal(plotDate(null, ms).getTime(), ms); // no offset known: the viewer's own time
});

test('the offset an ISO time carries', () => {
  assert.equal(isoOffset('2026-10-27T09:35:42+08:00'), 480);
  assert.equal(isoOffset('2026-10-27T09:35:42-05:30'), -330);
  assert.equal(isoOffset('2026-10-27T01:35:42Z'), 0);
  assert.equal(isoOffset('2026-10-27T01:35:42'), null);
});
