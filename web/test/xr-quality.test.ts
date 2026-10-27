// Unit tests for the immersive quality (src/world/quality.ts): the XR profile, its step-down ladder (outlines and
// shadows first) and the frame budget that assumes 90 Hz with a slow factor of 1.6. Run with: cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { XRFrameBudget, XR_ASSUMED_HZ, XR_SLOW_FACTOR, profile, stepDownXR, xrFramebufferScale, xrQuality } from '../src/world/quality.ts';

test('the XR profile: no reflection unless forced high, 1024 shadows, fewer particles', () => {
  const q = xrQuality(profile('high', false));
  assert.equal(q.reflectScale, 0);
  assert.equal(q.shadowSize, 1024);
  assert.equal(q.petals, 750);
  assert.ok(q.outlines && q.characterShadows && q.treeShadows);
  assert.equal(xrQuality(profile('high', true)).reflectScale, 0.3);
  assert.equal(xrQuality(profile('low', true)).reflectScale, 0);
});

test('the step-down ladder: reflection, outlines, character shadows, tree shadows, 512, particles, then nothing', () => {
  const q = xrQuality(profile('high', true));
  const steps: string[] = [];
  for (let s = stepDownXR(q); s; s = stepDownXR(q)) steps.push(s);
  assert.deepEqual(steps.slice(0, 5), ['reflection off', 'outlines off', 'character shadows off', 'tree shadows off', 'shadows 512']);
  assert.ok(steps.slice(5).every((s) => s.startsWith('particles')));
  assert.ok(steps.length <= 8);
  assert.ok(q.petals <= 150);
  assert.equal(stepDownXR(q), null);
});

test('the framebuffer scale: 0.85 by default, ?xrscale clamped to 0.5..1', () => {
  assert.equal(xrFramebufferScale(null), 0.85);
  assert.equal(xrFramebufferScale('0.7'), 0.7);
  assert.equal(xrFramebufferScale('2'), 1);
  assert.equal(xrFramebufferScale('0.1'), 0.5);
  assert.equal(xrFramebufferScale('x'), 0.85);
});

/** Feed `n` frames `dt` apart from `t`; returns the time after. */
function feed(b: XRFrameBudget, t: number, n: number, dt: number): number {
  for (let i = 0; i < n; i++) b.frame((t += dt));
  return t;
}

test('the frame budget assumes 90 Hz when the session reports no rate, and steps down at 1.6 intervals', () => {
  assert.equal(XR_ASSUMED_HZ, 90);
  assert.equal(XR_SLOW_FACTOR, 1.6);
  const calls: [number, number][] = [];
  const b = new XRFrameBudget((median, reference) => (calls.push([median, reference]), true));
  b.start(0);
  // 60 Hz frames (16.7 ms) on a display taken for 90 Hz (11.1 ms): 1.5 intervals, not slow
  let t = feed(b, 0, 600, 1000 / 60);
  assert.equal(calls.length, 0);
  // two intervals (a missed frame each time): slow, once per window after the settling time
  t = feed(b, t, 150, 2000 / 90);
  assert.equal(calls.length, 1);
  assert.ok(Math.abs(calls[0][1] - 1000 / 90) < 1e-6);
  // a new level settles 3 s before it is judged again
  t = feed(b, t, 100, 2000 / 90);
  assert.equal(calls.length, 1);
  t = feed(b, t, 300, 2000 / 90);
  assert.equal(calls.length, 2);
});

test('the frame budget waits 5 s, follows a faster display, and stops when nothing is left', () => {
  let n = 0;
  const b = new XRFrameBudget(() => (++n, false));
  b.start(0, 72);
  // slow from the first frame: judged only after the settling time
  let t = feed(b, 0, 200, 25);
  assert.equal(n, 0);
  t = feed(b, t, 150, 25);
  assert.equal(n, 1);
  // nothing left to drop: never again
  feed(b, t, 1000, 40);
  assert.equal(n, 1);
  // a display faster than reported (120 Hz for a reported 60): the reference follows the 10th percentile down,
  // so 60 Hz frames then are slow (two display intervals)
  let slow = 0;
  const c = new XRFrameBudget(() => (++slow, true));
  c.start(0, 60);
  t = feed(c, 0, 1000, 1000 / 120);
  assert.equal(slow, 0);
  // (a window still holds 100 fast frames: the second window of 60 Hz frames is the slow one)
  feed(c, t, 300, 1000 / 60);
  assert.equal(slow, 1);
  // the same 60 Hz frames on a display that is 60 Hz: fine
  let ok = 0;
  const d = new XRFrameBudget(() => (++ok, true));
  d.start(0, 60);
  feed(d, 0, 1000, 1000 / 60);
  assert.equal(ok, 0);
});
