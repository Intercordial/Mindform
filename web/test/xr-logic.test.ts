// Unit tests for the XR mode's scene-free decisions (src/xr/logic.ts): facing with dwell and hysteresis, the
// addressee of a hands-free line, the `xr_pose` pump, and waving. Run with: cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { XRPoseMsg } from '../src/protocol.ts';
import { FACING, FacingHistory, FacingTracker, POSE, PosePump, WaveTracker, angleDiff, round2, type PoseSample } from '../src/xr/logic.ts';

const DEG = Math.PI / 180;

test('facing needs a dwell inside the entry cone', () => {
  const f = new FacingTracker();
  assert.equal(f.step(0, 'a', Infinity), false);
  assert.equal(f.step(FACING.enterMs - 1, 'a', Infinity), false);
  assert.equal(f.facing, null);
  assert.equal(f.step(FACING.enterMs, 'a', Infinity), true);
  assert.equal(f.facing, 'a');
  assert.equal(f.since, FACING.enterMs);
  // a glance away and back within the dwell restarts it
  const g = new FacingTracker();
  g.step(0, 'b', Infinity);
  g.step(200, null, Infinity);
  g.step(300, 'b', Infinity);
  assert.equal(g.step(600, 'b', Infinity), false);
  assert.equal(g.step(700, 'b', Infinity), true);
});

test('facing is kept between the cones and let go after the exit dwell', () => {
  const f = new FacingTracker();
  f.step(0, 'a', Infinity);
  f.step(500, 'a', Infinity);
  assert.equal(f.facing, 'a');
  // 24 degrees: out of the entry cone (no candidate), inside the exit cone: kept as long as it stays there
  for (let t = 600; t < 5000; t += 100) assert.equal(f.step(t, null, 24 * DEG), false);
  assert.equal(f.facing, 'a');
  // beyond 28 degrees: gone after 0.6 s, and a return in between resets the clock
  f.step(5000, null, 40 * DEG);
  f.step(5400, null, 24 * DEG);
  f.step(5500, null, 40 * DEG);
  assert.equal(f.step(6000, null, 40 * DEG), false);
  assert.equal(f.step(6100, null, 40 * DEG), true);
  assert.equal(f.facing, null);
});

test('another character replaces the faced one only once that one is outside the entry cone', () => {
  const f = new FacingTracker();
  f.step(0, 'a', Infinity);
  f.step(400, 'a', Infinity);
  // b is nearer the line of sight, but a is still within 20 degrees: no switch however long
  for (let t = 500; t < 3000; t += 100) f.step(t, 'b', 15 * DEG);
  assert.equal(f.facing, 'a');
  // a drifts to 25 degrees (kept by hysteresis), b is in the cone: b after the dwell
  f.step(3000, 'b', 25 * DEG);
  assert.equal(f.step(3399, 'b', 25 * DEG), false);
  assert.equal(f.step(3400, 'b', 25 * DEG), true);
  assert.equal(f.facing, 'b');
});

test('a hands-free line is for whoever was faced for at least half of it', () => {
  const h = new FacingHistory();
  h.record(0, null);
  h.record(1000, 'sora');
  h.record(3000, null);
  h.record(3500, 'yui');
  assert.deepEqual(h.addresseeFor(1000, 3000), { to: 'sora', by: 'facing' });
  // [2000, 4000]: sora 1000 ms, yui 500 ms of 2000: sora has exactly half
  assert.deepEqual(h.addresseeFor(2000, 4000), { to: 'sora', by: 'facing' });
  // [2500, 4500]: sora 500, yui 1000: yui
  assert.deepEqual(h.addresseeFor(2500, 4500), { to: 'yui', by: 'facing' });
  // [2800, 4000]: sora 200, nobody 500, yui 500 of 1200: no one has half
  assert.equal(h.addresseeFor(2800, 4000), null);
  // order of the ends does not matter; an instant reads the state then
  assert.deepEqual(h.addresseeFor(4500, 2500), { to: 'yui', by: 'facing' });
  assert.deepEqual(h.addresseeFor(1500, 1500), { to: 'sora', by: 'facing' });
  assert.equal(h.addresseeFor(500, 500), null);
});

test('the facing history adds up repeated faces and forgets beyond its window', () => {
  const h = new FacingHistory();
  h.record(0, 'a');
  h.record(400, 'b');
  h.record(600, 'a');
  h.record(1000, null);
  // a: 400 + 400 of 1000
  assert.deepEqual(h.addresseeFor(0, 1000), { to: 'a', by: 'facing' });
  // 20 s later the old entries are gone, but the state at the window's start is kept
  h.record(20_000, 'c');
  assert.equal(h.at(19_000), null);
  assert.deepEqual(h.addresseeFor(20_000, 21_000), { to: 'c', by: 'facing' });
});

const sample = (x: number, yaw = 0, facing: string | null = null, plot: [number, number] = [0, 0]): PoseSample => ({ plot, pos: [x, 1.6, 64], yaw, facing });

test('xr_pose: rounded, plot-local, on change at most 4 per second, a keepalive every 5 s', () => {
  const sent: XRPoseMsg[] = [];
  const send = (m: XRPoseMsg) => (sent.push(m), true);
  const p = new PosePump();
  // the first sample goes out at once, cm-rounded (the yaw in hundredths of a radian)
  assert.ok(p.tick(0, { plot: [0, 0], pos: [65.1789, 1.60449, 65.7531], yaw: -2.5134, facing: null }, send));
  assert.deepEqual(sent[0], { type: 'xr_pose', plot: [0, 0], xr: true, pos: [65.18, 1.6, 65.75], yaw: -2.51, facing: null });
  // nothing changed: nothing until the keepalive
  assert.equal(p.tick(1000, { plot: [0, 0], pos: [65.1789, 1.60449, 65.7531], yaw: -2.5134, facing: null }, send), null);
  assert.ok(p.tick(POSE.keepaliveMs, { plot: [0, 0], pos: [65.1789, 1.60449, 65.7531], yaw: -2.5134, facing: null }, send));
  assert.equal(sent.length, 2);
  // small moves and turns stay quiet; past 0.25 m, 15 degrees, a new facing or plot it goes out
  const q = new PosePump();
  const out: XRPoseMsg[] = [];
  const s = (m: XRPoseMsg) => (out.push(m), true);
  q.tick(0, sample(64), s);
  assert.equal(q.tick(300, sample(64.2, 10 * DEG), s), null);
  assert.ok(q.tick(600, sample(64.3), s));
  assert.ok(q.tick(900, sample(64.3, 20 * DEG), s));
  assert.ok(q.tick(1200, sample(64.3, 20 * DEG, 'sora'), s));
  assert.ok(q.tick(1500, sample(64.3, 20 * DEG, 'sora', [1, 0]), s));
  // never faster than every 250 ms
  assert.equal(q.tick(1600, sample(70, 0, 'yui'), s), null);
  assert.ok(q.tick(1750, sample(70, 0, 'yui'), s));
  assert.deepEqual(
    out.map((m) => (m.xr ? [m.plot, m.pos[0], m.facing] : null)),
    [[[0, 0], 64, null], [[0, 0], 64.3, null], [[0, 0], 64.3, null], [[0, 0], 64.3, 'sora'], [[1, 0], 64.3, 'sora'], [[0, 0], 70, 'yui']],
  );
});

test('xr_pose: unsent samples are tried again, a reconnect forces one', () => {
  let open = false;
  const sent: XRPoseMsg[] = [];
  const send = (m: XRPoseMsg) => (open ? (sent.push(m), true) : false);
  const p = new PosePump();
  assert.ok(p.tick(0, sample(64), send)); // tried, not sent
  assert.equal(p.tick(100, sample(64), send), null); // the rate limit holds for failures too
  open = true;
  assert.ok(p.tick(300, sample(64), send));
  assert.equal(sent.length, 1);
  assert.equal(p.tick(600, sample(64), send), null);
  p.force = true; // the connection came back: the server forgot the body
  assert.ok(p.tick(900, sample(64), send));
  assert.equal(sent.length, 2);
});

test('rounding and angle differences', () => {
  assert.equal(round2(1.005), 1);
  assert.equal(round2(-2.5134), -2.51);
  assert.ok(Math.abs(angleDiff(Math.PI - 0.1, -Math.PI + 0.1) - 0.2) < 1e-9);
  assert.equal(angleDiff(0.3, 0.3), 0);
});

test('a wave is three wide swings within 1.5 s', () => {
  const w = new WaveTracker();
  let t = 0;
  let waved = false;
  // +-0.12 m swings every 200 ms
  for (const x of [0, 0.12, -0.12, 0.12, -0.12, 0.12]) {
    waved = w.push(x, t) || waved;
    t += 200;
  }
  assert.ok(waved);
  // jitter and slow drifts are not waves
  const j = new WaveTracker();
  let any = false;
  for (let i = 0; i < 40; i++) any = j.push(0.01 * Math.sin(i), i * 50) || any;
  assert.equal(any, false);
  // swings too far apart in time do not add up
  const s = new WaveTracker();
  any = false;
  for (const [x, at] of [[0, 0], [0.12, 300], [-0.12, 1400], [0.12, 2600], [-0.12, 3800]] as const) any = s.push(x, at) || any;
  assert.equal(any, false);
});
