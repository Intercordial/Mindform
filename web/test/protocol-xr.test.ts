// Unit tests for the XR parts of the viewer protocol v2 (src/protocol.ts): `heard.to` (live and in the transcript)
// and `reload`. Run with: cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { validateServerMsg, type ClientMsg, type WorldMsg } from '../src/protocol.ts';

const FP = '367afbb3eca9d431';
const FP2 = 'a1b2c3d4e5f60718';

test('heard names whom the line was for (distinct ids, bad entries left out)', () => {
  assert.deepEqual(validateServerMsg({ type: 'heard', text: '你好', from: 'Yingte', plot: [0, 0], to: [FP, FP, 'not an id!', 7, FP2], extra: 1 }), {
    type: 'heard',
    text: '你好',
    from: 'Yingte',
    plot: [0, 0],
    to: [FP, FP2],
  });
  // without `to` (or not a list) there is none; an empty list stays empty (said to nobody)
  assert.deepEqual(validateServerMsg({ type: 'heard', text: 'x' }), { type: 'heard', text: 'x', from: undefined });
  assert.equal('to' in (validateServerMsg({ type: 'heard', text: 'x', to: FP }) as object), false);
  assert.deepEqual((validateServerMsg({ type: 'heard', text: 'x', to: [] }) as { to?: string[] }).to, []);
  // user_said never carries it
  assert.equal('to' in (validateServerMsg({ type: 'user_said', text: 'x', to: [FP] }) as object), false);
  // bounded
  const many = Array.from({ length: 1000 }, (_, i) => `id${i}`);
  assert.equal((validateServerMsg({ type: 'heard', text: 'x', to: many }) as { to: string[] }).to.length, 320);
});

test('the transcript keeps heard.to', () => {
  const msg = validateServerMsg({
    type: 'world',
    you: { key: '', name: 'Y' },
    home: [0, 0],
    focus: [0, 0],
    transcript: [
      { type: 'heard', text: 'a', from: 'Y', ts: 1, plot: [0, 0], to: [FP] },
      { type: 'heard', text: 'b', to: 'x' },
      { type: 'user_said', text: 'c', to: [FP] },
    ],
  }) as WorldMsg;
  assert.deepEqual(msg.transcript, [
    { type: 'heard', text: 'a', from: 'Y', ts: 1, plot: [0, 0], to: [FP] },
    { type: 'heard', text: 'b', from: undefined, ts: undefined, plot: undefined },
    { type: 'user_said', text: 'c', from: undefined, ts: undefined, plot: undefined },
  ]);
});

test('reload is a bare message', () => {
  assert.deepEqual(validateServerMsg({ type: 'reload', anything: 'else' }), { type: 'reload' });
});

test('the XR client messages have the agreed shapes', () => {
  // (compile-time: these must type-check as ClientMsg; `npm test` type-checks the tests first, test/tsconfig.json)
  const msgs: ClientMsg[] = [
    { type: 'xr_pose', plot: [0, 0], xr: true, pos: [65.18, 1.6, 65.75], yaw: -2.51, facing: FP },
    { type: 'xr_pose', xr: false },
    { type: 'point', plot: [0, 0], target: 'lanterns' },
    { type: 'gesture', kind: 'wave', to: null },
    { type: 'voice', text: '你好', final: true, mode: 'ptt', to: FP, by: 'pinch' },
    { type: 'xr_debug', event: 'hello', data: { path: '/' } },
  ];
  assert.deepEqual(
    msgs.map((m) => m.type),
    ['xr_pose', 'xr_pose', 'point', 'gesture', 'voice', 'xr_debug'],
  );
});
