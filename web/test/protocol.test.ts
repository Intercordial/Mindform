// Unit tests for the viewer protocol v2 validation (src/protocol.ts), run with Node's own test runner
// and type stripping (no extra dependency):  cd web && npm test
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  LIMITS,
  agentInfo,
  elementLabel,
  isPlotId,
  jsonValue,
  kindBase,
  parsePlotInfo,
  parseServerMsg,
  plotKey,
  validateServerMsg,
  type PlotMsg,
  type SayMsg,
  type WorldMsg,
} from '../src/protocol.ts';

const template = (name: string): unknown => JSON.parse(readFileSync(new URL(`../../world/plots/${name}`, import.meta.url), 'utf-8'));
const KEY = 'A'.repeat(43) + '=';
const OTHER = 'B'.repeat(43) + '=';
const HASH = 'ab'.repeat(32);

test('the plot templates parse completely (offline mode imports house.json)', () => {
  const house = parsePlotInfo(template('house.json'), { template: true });
  assert.ok(house);
  assert.equal(house.title, "Sora's house");
  assert.equal(house.areas.length, 3);
  assert.equal(house.zones.length, 15);
  assert.equal(house.elements.length, 26);
  assert.equal(house.spawn, 'garden_path');
  // a template is ours: its elements count as attributed
  assert.ok(house.elements.every((e) => e.attributed));
  const meadow = parsePlotInfo(template('meadow.json'), { template: true });
  assert.ok(meadow);
  assert.deepEqual(
    meadow.zones.find((z) => z.id === 'west_gate')?.gate,
    'west',
  );
});

test('elements from a server are unattributed unless the house says so', () => {
  // X-27
  const info = parsePlotInfo({
    areas: [{ id: 'a', label: 'A' }],
    zones: [],
    elements: [
      { id: 'e1', kind: 'std/box@1', pos: [1, 0, 1], params: {}, attributed: true, author: KEY },
      { id: 'e2', kind: 'std/box@1', pos: [2, 0, 2], params: {} },
      { id: 'e3', kind: 'std/box@1', pos: [3, 0, 3], params: {}, attributed: 'yes' },
    ],
  });
  assert.ok(info);
  assert.deepEqual(
    info.elements.map((e) => e.attributed),
    [true, false, false],
  );
  assert.equal(info.elements[0].author, KEY);
});

test('a malformed element, zone or floor is dropped on its own', () => {
  // X-16: bounded and validated before use
  const deep: Record<string, unknown> = {};
  let cur = deep;
  for (let i = 0; i < 20; i++) cur = (cur.x = {}) as Record<string, unknown>;
  const info = parsePlotInfo({
    areas: [{ id: 'a', label: 'A' }],
    floors: [
      { area: 'a', polygon: [[0, 0], [128, 0], [128, 128]], y: 0 },
      { area: 'a', polygon: [[0, 0], [1, 1]], y: 0 },
    ],
    zones: [
      { id: 'z1', area: 'a', label: 'ok', pos: [1, 0, 1], links: ['z2', 'bad id!'] },
      { id: 'z2', pos: [1, 0, Number.NaN] },
      { id: 'z3', pos: [2, 0, 2] },
    ],
    elements: [
      { id: 'ok', kind: 'std/computer@1', pos: [1, 0, 1], params: { label: 'Desk\u0000computer' } },
      { id: 'bad_kind', kind: 'std/Computer@1', pos: [1, 0, 1], params: {} },
      { id: 'bad_pos', kind: 'std/box@1', pos: [1, 0], params: {} },
      { id: 'deep', kind: 'plot/thing', pos: [1, 0, 1], params: deep },
      { id: 'ok', kind: 'std/box@1', pos: [9, 0, 9], params: {} },
    ],
  });
  assert.ok(info);
  assert.equal(info.floors.length, 1);
  assert.deepEqual(
    info.zones.map((z) => z.id),
    ['z1', 'z3'],
  );
  assert.deepEqual(info.zones[0].links, ['z2']);
  // a zone without an area is in the first area; without a face it looks ahead
  assert.equal(info.zones[1].area, 'a');
  assert.deepEqual(info.zones[1].face, [2, 1.2, 3]);
  // duplicates keep the first; labels lose control characters
  assert.deepEqual(
    info.elements.map((e) => e.id),
    ['ok'],
  );
  assert.equal(info.elements[0].params.label, 'Desk computer');
});

test('plot information without areas is unusable', () => {
  assert.equal(parsePlotInfo({ areas: [], zones: [] }), null);
  assert.equal(parsePlotInfo({ zones: [] }), null);
  assert.equal(parsePlotInfo(null), null);
});

test('asset references and manifests are checked ([X-30])', () => {
  const info = parsePlotInfo({
    areas: [{ id: 'a', label: 'A' }],
    zones: [],
    elements: [
      { id: 'ok', kind: 'plot/totem', pos: [1, 0, 1], params: {}, asset: { package: HASH, path: 'models/totem.glb' } },
      { id: 'dots', kind: 'plot/totem', pos: [1, 0, 1], params: {}, asset: { package: HASH, path: 'models/../x.glb' } },
      { id: 'upper', kind: 'plot/totem', pos: [1, 0, 1], params: {}, asset: { package: HASH, path: 'Totem.glb' } },
      { id: 'abs', kind: 'plot/totem', pos: [1, 0, 1], params: {}, asset: { package: HASH, path: '/etc/passwd' } },
      { id: 'pkg', kind: 'plot/totem', pos: [1, 0, 1], params: {}, asset: { package: 'xyz', path: 'totem.glb' } },
    ],
    assets: [
      { package: HASH, files: [{ path: 'models/totem.glb', type: 'model/gltf-binary', size: 10, sha256: HASH }], author: KEY, licence: 'CC0' },
      { files: [{ path: '../up.glb', type: 'model/gltf-binary', size: 10, sha256: HASH }] },
      { files: [] },
    ],
  });
  assert.ok(info);
  assert.deepEqual(info.elements.find((e) => e.id === 'ok')?.asset, { package: HASH, path: 'models/totem.glb' });
  for (const id of ['dots', 'upper', 'abs', 'pkg']) assert.equal(info.elements.find((e) => e.id === id)?.asset, undefined, id);
  assert.equal(info.assets.length, 1);
  assert.equal(info.assets[0].package, HASH);
});

test('plot kinds: bounding boxes fixed or from a parameter', () => {
  // X-3: an unknown kind is drawn as a generic shape of its declared size
  const info = parsePlotInfo({
    areas: [{ id: 'a', label: 'A' }],
    zones: [],
    kinds: [
      { id: 'plot/kiosk', label: 'Kiosk', bbox: [2, 2.5, 1.5], uses: [{ id: 'buy', label: 'Buy' }, { id: 'bad id', label: 'x' }] },
      { id: 'plot/crate', label: 'Crate', bbox: { param: 'size', default: [1, 1, 1] } },
      { id: 'plot/void', label: 'Void', bbox: [0, 1, 1] },
      { id: 'std/nope', label: 'Nope' },
    ],
  });
  assert.ok(info);
  assert.deepEqual(
    info.kinds.map((k) => k.id),
    ['plot/kiosk', 'plot/crate', 'plot/void'],
  );
  assert.deepEqual(info.kinds[0].uses, [{ id: 'buy', label: 'Buy' }]);
  assert.deepEqual(info.kinds[1].bbox, { param: 'size', default: [1, 1, 1] });
  assert.equal(info.kinds[2].bbox, undefined);
});

test('presences: avatars, windows and verified agents', () => {
  // X-7: the AI mark only for an agent whose certificate verified (an operator key)
  const a = agentInfo({
    id: '0123456789abcdef',
    key: KEY,
    name: '  天野空\u0007 ',
    avatar: 'char/sora',
    mine: true,
    agent: { operator: OTHER, operator_name: '主人' },
    zone: 'desk',
    expression: 'happy',
    status: 'working',
  });
  assert.ok(a);
  assert.equal(a.name, '天野空');
  assert.equal(a.avatar, 'char/sora');
  assert.deepEqual(a.agent, { operator: OTHER, operator_name: '主人' });
  assert.equal(a.window, false);
  const b = agentInfo({ id: 'p2', name: 'x'.repeat(500), avatar: 'https://evil/x.vrm', agent: { operator: 'not a key' }, zone: null, expression: 'evil', window: true });
  assert.ok(b);
  assert.equal(b.name.length, LIMITS.name);
  assert.equal(b.avatar, null);
  assert.equal(b.agent, null);
  assert.equal(b.zone, null);
  assert.equal(b.expression, 'neutral');
  assert.equal(b.window, true);
  assert.equal(b.mine, false);
  assert.equal(agentInfo({ id: '' }), null);
});

test('world: home, focus, and the talk so far', () => {
  const msg = validateServerMsg({
    type: 'world',
    you: { key: KEY, name: '主人' },
    home: [0, 0],
    focus: [1, 0],
    time: { iso: '2026-10-26T12:00:00+08:00', daylight: 3 },
    transcript: [
      { type: 'say', agent: 'abc', name: 'Sora', avatar: 'char/sora', text: 'hi', plot: [1, 0] },
      { type: 'say', text: 'no agent' },
      { type: 'user_said', text: 'hello', from: 'me' },
      { type: 'say', agent: 'def', avatar: '../../x', text: 'a bad avatar is left out' },
    ],
    watching: true,
  }) as WorldMsg;
  assert.equal(msg.type, 'world');
  assert.deepEqual(msg.focus, [1, 0]);
  assert.equal(msg.time?.daylight, 1);
  assert.equal(msg.transcript?.length, 3);
  const [first, , last] = msg.transcript ?? [];
  assert.equal(first.type === 'say' && first.avatar, 'char/sora'); // a house mind's colour before her plot arrives
  assert.equal(last.type === 'say' && 'avatar' in last, false);
  assert.equal(msg.watching, true);
  assert.equal(validateServerMsg({ type: 'world', you: {}, home: [0, 0], focus: [0.5, 0] }), null);
});

test('plot: status, holder, states and presences are validated', () => {
  const msg = validateServerMsg({
    type: 'plot',
    plot: [1, 0],
    status: 'live',
    holder: { key: KEY, name: 'Owner' },
    readonly: false,
    info: template('meadow.json'),
    states: { well: { drawn: 1 }, 'bad id!': {}, bench: 'not an object' },
    presences: [{ id: 'p1', name: 'A', zone: 'path' }, { name: 'no id' }],
    version: 3,
  }) as PlotMsg;
  assert.equal(msg.status, 'live');
  assert.equal(msg.holder?.key, KEY);
  assert.ok(msg.info);
  assert.ok(msg.info.elements.every((e) => !e.attributed));
  assert.deepEqual(Object.keys(msg.states ?? {}), ['well']);
  assert.equal(msg.presences?.length, 1);
  assert.equal(msg.version, 3);
  assert.equal(validateServerMsg({ type: 'plot', plot: [0, 0], status: 'gone' }), null);
  // free land: no information
  const free = validateServerMsg({ type: 'plot', plot: [2, 2], status: 'free', readonly: true }) as PlotMsg;
  assert.equal(free.info, undefined);
});

test('say: audio only from the house, area null for the owner window', () => {
  const msg = validateServerMsg({ type: 'say', plot: [0, 0], area: null, agent: 'p1', text: 'hi', audio: 'https://evil/x.mp3', tone: 'cheerful', duration_ms: 1e9 }) as SayMsg;
  assert.equal(msg.area, null);
  assert.equal(msg.audio, undefined);
  assert.equal(msg.tone, 'cheerful');
  assert.equal(msg.duration_ms, 120_000);
  const ok = validateServerMsg({ type: 'say', plot: [0, 0], area: 'garden', agent: 'p1', text: 'hi', audio: '/audio/p1-3.mp3', tone: 'loud' }) as SayMsg;
  assert.equal(ok.audio, '/audio/p1-3.mp3');
  for (const audio of ['/audio/..', '/audio/x.mp3/../../ws', '/audio/x.exe', '//evil/audio/x.mp3', '/audio/x.mp3?y']) {
    assert.equal((validateServerMsg({ type: 'say', plot: [0, 0], agent: 'p1', text: 'hi', audio }) as SayMsg).audio, undefined, audio);
  }
  assert.equal(ok.tone, undefined);
  assert.equal(validateServerMsg({ type: 'say', area: 'garden', agent: 'p1', text: 'no plot' }), null);
  assert.equal(validateServerMsg({ type: 'say', plot: [0, 0], agent: 'p1', text: 'x'.repeat(LIMITS.sayText + 1) }), null);
});

test('element: bounded state, effect hints only as identifiers', () => {
  const msg = validateServerMsg({ type: 'element', plot: [0, 0], id: 'pond', state: {}, agent: 'p1', event: { text: 'The koi gather.', effect: 'feed' } });
  assert.deepEqual(msg, { type: 'element', plot: [0, 0], id: 'pond', state: {}, agent: 'p1', event: { text: 'The koi gather.', effect: 'feed' } });
  const odd = validateServerMsg({ type: 'element', plot: [0, 0], id: 'x', state: { lit: true }, event: { effect: '<img src=x>' } });
  assert.deepEqual(odd, { type: 'element', plot: [0, 0], id: 'x', state: { lit: true } });
  const huge = { list: Array.from({ length: 1100 }, (_, i) => ({ i })) }; // 2201 values > LIMITS.stateNodes
  assert.equal(validateServerMsg({ type: 'element', plot: [0, 0], id: 'x', state: huge }), null);
});

test('play: instruments by name, pieces bounded', () => {
  const notes = [{ t: 0, d: 1, midi: [60] }];
  const ok = validateServerMsg({ type: 'play', plot: [0, 0], area: 'studio', agent: 'p1', element: 'keyboard_instrument', instrument: 'piano', bpm: 1000, notes, duration_ms: 99_000 });
  assert.ok(ok && ok.type === 'play');
  assert.equal(ok.bpm, 240);
  assert.equal(ok.duration_ms, LIMITS.durationMs);
  assert.equal(ok.element, 'keyboard_instrument');
  assert.equal(validateServerMsg({ type: 'play', agent: 'p1', instrument: 'Piano!', notes, duration_ms: 1 }), null);
  assert.equal(validateServerMsg({ type: 'play', agent: 'p1', instrument: 'piano', notes: [{ t: 0, d: 1, midi: [200] }], duration_ms: 1 }), null);
});

test('joined, left, move, look, unplot', () => {
  assert.ok(validateServerMsg({ type: 'joined', plot: [1, 0], agent: { id: 'p1', name: 'A', zone: 'west_gate' } }));
  assert.equal(validateServerMsg({ type: 'joined', plot: [1, 0], agent: { name: 'A' } }), null);
  assert.deepEqual(validateServerMsg({ type: 'left', plot: [0, 0], agent: 'p1' }), { type: 'left', plot: [0, 0], agent: 'p1' });
  assert.equal(validateServerMsg({ type: 'move', plot: [0, 0], agent: 'p1', to: '../x' }), null);
  assert.deepEqual(validateServerMsg({ type: 'look', plot: [0, 0], agent: 'p1' }), { type: 'look', plot: [0, 0], agent: 'p1', target: null });
  assert.deepEqual(validateServerMsg({ type: 'unplot', plot: [-1, 1] }), { type: 'unplot', plot: [-1, 1] });
});

test('unknown and v1 messages are ignored; oversized ones are not parsed', () => {
  assert.equal(validateServerMsg({ type: 'snapshot', agents: [] }), null);
  assert.equal(validateServerMsg({ type: 'object', id: 'x', state: {} }), null);
  assert.equal(parseServerMsg('{"type":"time","iso":"x","daylight":0.5'), null);
  assert.deepEqual(parseServerMsg('{"type":"time","iso":"x","daylight":0.5}'), { type: 'time', iso: 'x', daylight: 0.5 });
  const big = JSON.stringify({ type: 'error', error: 'x'.repeat(LIMITS.rawChars) });
  assert.equal(parseServerMsg(big), null);
});

test('plot ids are pairs of integers below 2^31', () => {
  // X-5
  assert.ok(isPlotId([0, 0]));
  assert.ok(isPlotId([-5, 2 ** 31 - 1]));
  assert.ok(!isPlotId([0, 2 ** 31]));
  assert.ok(!isPlotId([0.5, 0]));
  assert.ok(!isPlotId([true, 0]));
  assert.ok(!isPlotId([0, 0, 0]));
  assert.equal(plotKey([-1, 2]), '-1,2');
});

test('bounded JSON copies', () => {
  assert.deepEqual(jsonValue({ a: [1, 'b', null, true] }, { nodes: 10 }), { a: [1, 'b', null, true] });
  assert.equal(jsonValue({ a: [1, 2, 3] }, { nodes: 3 }), undefined);
  assert.equal(jsonValue({ a: Number.POSITIVE_INFINITY }, { nodes: 10 }), undefined);
  assert.equal(jsonValue(JSON.parse('{"__proto__": {"x": 1}}'), { nodes: 10 }), undefined);
  assert.equal(jsonValue('x'.repeat(LIMITS.jsonString + 1), { nodes: 10 }), undefined);
  assert.equal(jsonValue([[[[1]]]], { nodes: 10 }, 2), undefined);
});

test('kind names and element labels', () => {
  assert.equal(kindBase('std/koi_pond@1'), 'std/koi_pond');
  assert.equal(kindBase('plot/kiosk'), 'plot/kiosk');
  const base = { pos: [0, 0, 0] as [number, number, number], yaw: 0, area: 'a', attributed: true };
  assert.equal(elementLabel({ ...base, id: 'e', kind: 'std/koi_pond@1', params: { label: 'Koi pond' } }), 'Koi pond');
  assert.equal(elementLabel({ ...base, id: 'e', kind: 'std/koi_pond@1', params: {} }), 'koi pond');
  assert.equal(elementLabel({ ...base, id: 'e', kind: 'plot/kiosk', params: {} }, [{ id: 'plot/kiosk', label: 'Tea kiosk', uses: [] }]), 'Tea kiosk');
});

test('speech_cut names the character to stop (barge-in, R1)', () => {
  assert.deepEqual(validateServerMsg({ type: 'speech_cut', plot: [0, 0], agent: '367afbb3eca9d431' }), {
    type: 'speech_cut',
    agent: '367afbb3eca9d431',
    plot: [0, 0],
  });
  assert.deepEqual(validateServerMsg({ type: 'speech_cut', agent: 'sora' }), { type: 'speech_cut', agent: 'sora' });
  assert.equal(validateServerMsg({ type: 'speech_cut', agent: 5 }), null);
});
