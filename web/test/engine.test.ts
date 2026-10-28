// Tests of the static analysis engine (src/modules/engine.ts) against hand-written fixtures, the sample
// report and, when W1's generator has produced it, the shared golden set testdata/modules_golden.json
// ([S-14]: the tool and the reference implementation agree word for word).  cd web && npm test
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import {
  analyze,
  diffPlans,
  nameError,
  repr,
  reservedKind,
  resolve,
  restsOn,
  usedBy,
  type Binds,
  type Catalog,
  type FunctorType,
  type Plan,
} from '../src/modules/engine.ts';

const F = (id: string, kind: string, requires: FunctorType['requires'], provides: FunctorType['provides']): FunctorType => ({
  id,
  kind,
  requires,
  provides,
});
const I = (name: string, version = 1) => ({ name, version, protocol: null });
const R = (name: string, opts: { version?: number; optional?: boolean; many?: boolean } = {}) => ({
  name,
  version: opts.version ?? 1,
  optional: opts.optional ?? false,
  many: opts.many ?? false,
});

const CATALOG: Catalog = [
  F('kernel', 'kernel', [], [I('kernel.design'), I('kernel.events'), I('kernel.services')]),
  F('organizer', 'organizer', [R('kernel.services'), R('env', { many: true })], [I('organizer')]),
  F('native', 'codec', [], [I('codec')]),
  F('fake', 'llm', [], [I('llm')]),
  F('router', 'router', [R('llm', { many: true })], [I('router')]),
  F('harness', 'harness', [R('kernel.services'), R('kernel.events'), R('organizer'), R('codec'), R('router'), R('env', { many: true })], [I('harness')]),
  F('time', 'env', [], [I('env')]),
  F('identity', 'env', [], [I('env'), I('identity')]),
  F('social', 'env', [R('identity')], [I('env')]),
  F('xirang', 'env', [R('identity', { optional: true }), R('kernel.events', { optional: true })], [I('env')]),
  F('identity2', 'env', [], [I('env'), I('identity', 2)]),
  F('ping', 'env', [R('pong')], [I('env'), I('ping')]),
  F('pong', 'env', [R('ping')], [I('env'), I('pong')]),
  F('lonely', 'env', [R('nobody')], [I('env')]),
];

const BASE: Plan = {
  kernel: 'kernel',
  organizer: 'organizer',
  codec: 'native',
  llm: 'fake',
  router: 'router',
  harness: 'harness',
  time: 'time',
  identity: 'identity',
  social: 'social',
};

test('names and reserved kinds follow module.py', () => {
  assert.equal(nameError('board'), null);
  assert.equal(nameError('a_b1'), null);
  assert.equal(nameError('Board'), "invalid module name 'Board': use lowercase letters, digits and single underscores");
  assert.ok(nameError('a__b'));
  assert.ok(nameError('1a'));
  assert.ok(nameError(''));
  assert.equal(nameError('abc\n'), null); // Python's `$` matches before a trailing newline
  assert.equal(reservedKind('llm'), 'llm');
  assert.equal(reservedKind('llm_fast'), 'llm');
  assert.equal(reservedKind('codec'), 'codec');
  assert.equal(reservedKind('llmx'), null);
  assert.equal(reservedKind('time'), null);
  assert.equal(repr("it's"), '"it\'s"');
  assert.equal(repr('a"b'), "'a\"b'");
  assert.equal(repr('x\\y\n'), "'x\\\\y\\n'");
});

test('a full plan resolves to the bindings and start order Python gives', () => {
  const r = resolve(CATALOG, BASE);
  assert.ok(r.ok);
  // members are visited by name; a member's providers come first, in the order of its requirements
  assert.deepEqual(r.order, ['codec', 'kernel', 'identity', 'social', 'time', 'organizer', 'llm', 'router', 'harness']);
});

test('bindings come in member-name order, requirements in declared order, many sorted by name', () => {
  const r = resolve(CATALOG, BASE);
  assert.ok(r.ok);
  assert.deepEqual(
    r.bindings.map((b) => `${b.instance}.${b.interface}`),
    [
      'harness.kernel.services',
      'harness.kernel.events',
      'harness.organizer',
      'harness.codec',
      'harness.router',
      'harness.env',
      'organizer.kernel.services',
      'organizer.env',
      'router.llm',
      'social.identity',
    ],
  );
  assert.deepEqual(r.map['harness.env'], ['identity', 'social', 'time']);
  assert.deepEqual(r.map['router.llm'], ['llm']);
  assert.equal(r.map['social.identity'], 'identity');
});

test('optional requirements bind null when nobody provides them', () => {
  const r = resolve(CATALOG, { kernel: 'kernel', xirang: 'xirang' });
  assert.ok(r.ok);
  assert.equal(r.map['xirang.identity'], null);
  assert.equal(r.map['xirang.kernel.events'], 'kernel');
});

test('many may be empty', () => {
  const r = resolve(CATALOG, { kernel: 'kernel', organizer: 'organizer' });
  assert.ok(r.ok);
  assert.deepEqual(r.map['organizer.env'], []);
});

test('error kinds and messages match compose.py', () => {
  const cases: [Plan, Binds, string, string][] = [
    [{ ...BASE, Bad: 'time' }, {}, 'name', "invalid module name 'Bad': use lowercase letters, digits and single underscores"],
    [{ ...BASE, llm_x: 'time' }, {}, 'reserved', "instance name 'llm_x' is reserved for the mind's llm member; a env cannot take it"],
    [{ ...BASE, codec: 'time' }, {}, 'reserved', "instance name 'codec' is reserved for the mind's codec member; a env cannot take it"],
    [{ kernel: 'kernel', social: 'social' }, {}, 'missing', "module 'social' requires identity v1, which no module provides"],
    [{ ...BASE, id2: 'identity' }, {}, 'ambiguous', "module 'social' requires identity v1, provided by several: id2, identity"],
    [{ kernel: 'kernel', identity: 'identity2', social: 'social' }, {}, 'version', "module 'social' requires identity v1, but 'identity' offers version 2"],
    [{ ...BASE, id2: 'identity' }, { 'social.identity': 'id2' }, 'ok', ''],
    [{ ...BASE, id2: 'identity' }, { 'social.identity': 'nope' }, 'bind', "bind social.identity = 'nope': 'nope' is not in the composition"],
    [{ ...BASE, id2: 'identity' }, { 'social.nothing': 'id2' }, 'bind', "bind social.nothing: module 'social' does not require 'nothing'"],
    [{ ...BASE, id2: 'identity' }, { 'ghost.identity': 'id2' }, 'bind', "bind ghost.identity: 'ghost' is not in the composition"],
    [{ ...BASE, id2: 'identity' }, { 'social.identity': 'time' }, 'bind', "bind social.identity = 'time': it does not provide identity v1"],
    [{ ...BASE, id2: 'identity2' }, { 'social.identity': 'id2' }, 'version', "module 'social' requires identity v1, but 'id2' offers version 2"],
    [{ kernel: 'kernel', ping: 'ping', pong: 'pong' }, {}, 'cycle', "dependency cycle through 'ping'"],
    [{ kernel: 'kernel', lonely: 'lonely' }, {}, 'missing', "module 'lonely' requires nobody v1, which no module provides"],
    [{ kernel: 'kernel', x: 'nope' }, {}, 'unknown', "unknown functor 'nope' for instance 'x'"],
  ];
  for (const [plan, binds, kind, message] of cases) {
    const r = resolve(CATALOG, plan, binds);
    if (kind === 'ok') assert.ok(r.ok, JSON.stringify(plan));
    else {
      assert.ok(!r.ok, `${kind}: expected an error`);
      assert.equal(r.error_kind, kind);
      assert.equal(r.message, message);
    }
  }
});

test('the first problem wins in the order Python raises them', () => {
  // the name error of 'Bad' is found while walking the plan, before any resolution; the explicit-bind checks
  // come before the per-requirement ones; a cycle is found last
  const r1 = resolve(CATALOG, { Bad: 'time', social: 'social' }, { 'x.y': 'z' });
  assert.ok(!r1.ok && r1.error_kind === 'name');
  const r2 = resolve(CATALOG, { social: 'social' }, { 'x.y': 'z' });
  assert.ok(!r2.ok && r2.error_kind === 'bind');
  const r3 = resolve(CATALOG, { ping: 'ping', pong: 'pong', social: 'social' });
  assert.ok(!r3.ok && r3.error_kind === 'missing');
});

test('the lenient analysis keeps every problem and still gives an order', () => {
  const a = analyze(CATALOG, { kernel: 'kernel', ping: 'ping', pong: 'pong', social: 'social' });
  assert.deepEqual(
    a.problems.map((p) => p.kind),
    ['missing', 'cycle'],
  );
  assert.equal(a.order.length, 4);
  const unmet = a.bindings.filter((b) => b.problem);
  assert.deepEqual(unmet.map((b) => `${b.instance}.${b.interface}`), ['social.identity']);
});

test('closures', () => {
  const r = resolve(CATALOG, BASE);
  assert.ok(r.ok);
  assert.deepEqual([...restsOn(r.bindings, ['social'])].sort(), ['identity', 'social']);
  assert.deepEqual([...usedBy(r.bindings, ['identity'])].sort(), ['harness', 'identity', 'organizer', 'social']);
  assert.deepEqual([...restsOn(r.bindings, ['harness'])].sort(), Object.keys(BASE).sort());
});

test('diff: added, removed, replaced, rebound', () => {
  const a = { instances: { ...BASE }, binds: {} };
  const b: { instances: Plan; binds: Binds } = { instances: { ...BASE, codec: 'native', board: 'time', id2: 'identity' }, binds: { 'social.identity': 'id2' } };
  delete b.instances.time;
  b.instances.llm = 'fake';
  const d = diffPlans(CATALOG, a, b);
  assert.deepEqual(d.added, ['board', 'id2']);
  assert.deepEqual(d.removed, ['time']);
  assert.deepEqual(d.replaced, []);
  assert.deepEqual(
    d.rebound.map((x) => `${x.instance}.${x.interface}`),
    ['harness.env', 'organizer.env', 'social.identity'],
  );
  const d2 = diffPlans(CATALOG, a, { instances: { ...BASE, codec: 'fake' }, binds: {} });
  assert.deepEqual(d2.replaced, [{ name: 'codec', from: 'native', to: 'fake' }]);
});

test('the sample report resolves to its own composition (schema 1 or 2)', () => {
  const file = new URL('../../testdata/modules_sample.json', import.meta.url);
  const report = JSON.parse(readFileSync(file, 'utf-8'));
  const minds: Record<string, { composition: { instances: { name: string; functor: string }[]; order: string[]; bindings: { instance: string; interface: string; to: unknown }[] } }> =
    report.minds ?? { [report.mind ?? 'mind']: report };
  let checked = 0;
  for (const m of Object.values(minds)) {
    const comp = m.composition;
    const plan: Plan = {};
    for (const inst of comp.instances) plan[inst.name] = inst.functor;
    const r = resolve(report.catalog, plan);
    assert.ok(r.ok, (r as { message?: string }).message ?? 'not resolved');
    assert.deepEqual(r.order, comp.order);
    const expected: Record<string, unknown> = {};
    for (const b of comp.bindings) expected[`${b.instance}.${b.interface}`] = b.to;
    assert.deepEqual(r.map, expected);
    checked++;
  }
  assert.ok(checked > 0);
});

// ---- the shared golden set ([S-14]) ---------------------------------------------------------------------
// The file (apps/house/house_tests/test_report.py generates it) is a list of cases:
//   [ { "name", "catalog": [...], "plan": {"instances": {inst: functor}, "binds": {"inst.iface": provider}},
//       "expected": {"ok": true, "bindings": {"inst.iface": to}, "order": [...]}
//                 | {"ok": false, "error_kind": "...", "message": "..."} } ]
// The loader also accepts a {"catalog", "cases"} object, binds as [[inst, iface, provider]] and the result under
// "result" / "expect", so the two waves need not meet exactly.
const GOLDEN = new URL('../../testdata/modules_golden.json', import.meta.url);

type Case = Record<string, unknown>;

function bindsOf(raw: unknown): Binds {
  if (!raw) return {};
  if (Array.isArray(raw)) {
    const out: Binds = {};
    for (const b of raw) {
      if (Array.isArray(b)) out[`${b[0]}.${b[1]}`] = String(b[2]);
      else if (b && typeof b === 'object') {
        const o = b as Record<string, string>;
        out[`${o.instance}.${o.interface}`] = o.to ?? o.provider ?? o.target;
      }
    }
    return out;
  }
  return raw as Binds;
}

function bindingsOf(raw: unknown): Record<string, unknown> | null {
  if (!raw) return null;
  if (Array.isArray(raw)) {
    const out: Record<string, unknown> = {};
    for (const b of raw as Record<string, unknown>[]) out[`${b.instance}.${b.interface}`] = b.to;
    return out;
  }
  return raw as Record<string, unknown>;
}

// The Lean spec exports a golden set of the same shape (`lake exe golden`, spec/lean/Golden/Module.lean; [S-14]):
// Python's cases plus `unknown_functor`, whose error kind is the tool side's "unknown".
const LEAN_GOLDEN = new URL('../../testdata/lean_golden/modules_golden.json', import.meta.url);

function goldenBody(file: URL) {
  const raw = JSON.parse(readFileSync(file, 'utf-8')) as unknown;
  const golden = (Array.isArray(raw) ? { cases: raw } : raw) as Record<string, unknown>;
  const cases = (golden.cases ?? golden.plans ?? []) as Case[];
  assert.ok(cases.length > 0, 'the golden set has cases');
  let checked = 0;
  for (const c of cases) {
    const catalog = (c.catalog ?? golden.catalog) as Catalog;
    const plan = (c.plan ?? c.instances) as Plan | { instances?: Plan; binds?: unknown };
    const instances = (plan as { instances?: Plan }).instances ?? (plan as Plan);
    const binds = bindsOf(c.binds ?? (plan as { binds?: unknown }).binds);
    const exp = (c.expected ?? c.result ?? c.expect ?? c) as Case;
    const label = String(c.name ?? c.id ?? JSON.stringify(instances));
    const r = resolve(catalog, instances, binds);
    const ok = exp.ok ?? (exp.error === undefined && exp.error_kind === undefined);
    if (ok) {
      assert.ok(r.ok, `${label}: expected ok, got ${(r as { message?: string }).message}`);
      const bindings = bindingsOf(exp.bindings);
      if (bindings) assert.deepEqual(r.map, bindings, `${label}: bindings`);
      if (Array.isArray(exp.order)) assert.deepEqual(r.order, exp.order, `${label}: order`);
    } else {
      assert.ok(!r.ok, `${label}: expected an error`);
      const kind = exp.error_kind ?? exp.kind ?? (exp.error as Case | undefined)?.kind;
      const message = exp.message ?? exp.error_message ?? (exp.error as Case | undefined)?.message ?? (typeof exp.error === 'string' ? exp.error : undefined);
      if (kind !== undefined) assert.equal(r.error_kind, kind, `${label}: error_kind`);
      if (message !== undefined) assert.equal(r.message, message, `${label}: message`);
    }
    checked++;
  }
  assert.equal(checked, cases.length);
}

test('golden set: every case says what Python said', { skip: existsSync(GOLDEN) ? false : 'testdata/modules_golden.json is absent (W1 generates it)' }, () => {
  goldenBody(GOLDEN);
});

test('Lean golden set: every case says what the Lean spec said', { skip: existsSync(LEAN_GOLDEN) ? false : 'testdata/lean_golden/modules_golden.json is absent (lake exe golden exports it)' }, () => {
  goldenBody(LEAN_GOLDEN);
  const cases = JSON.parse(readFileSync(LEAN_GOLDEN, 'utf-8')) as Case[];
  const unknown = cases.find((c) => c.name === 'unknown_functor') as { expected: { error_kind: string } } | undefined;
  assert.ok(unknown, 'the Lean set has the unknown_functor case');
  assert.equal(unknown.expected.error_kind, 'unknown');
});
