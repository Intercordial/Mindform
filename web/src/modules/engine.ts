// The static analysis engine: a line-for-line port of the Python resolution in
// packages/kit/src/mindform/env/compose.py (`Composite.check`, `Composite.resolve_plan`, `_resolve`, `_topo_order`) and
// the name rules of packages/kit/src/mindform/module.py (`check_name`, `reserved_kind`). It must say exactly what the
// reference implementation says ([S-6], [S-14]): same error for the same plan, same message, same order of
// bindings and the same start order. Pure: no DOM, no imports (node --test loads it directly).
//
// What cannot be reproduced statically: the structural Protocol check (`isinstance(provider, protocol)`)
// needs instances; like Python's `check`, this engine skips it. An unknown functor id is a tool-side error
// (`unknown`): Python looks the functor up before `check` is ever called.

export interface Iface {
  name: string;
  version: number;
  protocol?: string | null;
}

export interface Req {
  name: string;
  version: number;
  optional?: boolean;
  many?: boolean;
}

/** A functor's type: what `Functor.type()` gives, plus its kind (the reserved-name rule needs it). */
export interface FunctorType {
  id: string;
  kind: string;
  requires: Req[];
  provides: Iface[];
}

export type Catalog = Iterable<FunctorType> | Record<string, FunctorType>;
/** instance name -> functor id */
export type Plan = Record<string, string>;
/** "instance.interface" -> provider instance name (an interface name may itself contain dots: split at the first) */
export type Binds = Record<string, string>;
export type Bound = string | string[] | null;

export type ErrorKind = 'name' | 'reserved' | 'bind' | 'version' | 'ambiguous' | 'missing' | 'cycle' | 'unknown';

export interface Problem {
  kind: ErrorKind;
  message: string;
  instance?: string;
  interface?: string;
}

export interface BindingEntry {
  instance: string;
  interface: string;
  to: Bound;
  req: Req;
  /** the problem that left this requirement unmet (lenient analysis only) */
  problem?: Problem;
}

export interface Analysis {
  /** every problem, in the order Python would raise them (the first one is what `check` raises) */
  problems: Problem[];
  /** every requirement of every planned instance, members sorted by name, requirements in declared order */
  bindings: BindingEntry[];
  /** start order (dependency order, ties by name); with a cycle, the order with the back edge ignored */
  order: string[];
  members: Member[];
}

export interface Member {
  name: string;
  functor: string | null;
  kind: string;
  provides: Iface[];
  requires: Req[];
}

export type Resolution =
  | { ok: true; order: string[]; bindings: BindingEntry[]; map: Record<string, Bound> }
  | { ok: false; error_kind: ErrorKind; message: string };

// ---- names (module.py) --------------------------------------------------------------------------------
const NAME_RE = /^[a-z][a-z0-9_]*\n?$/; // Python's `$` also matches before a trailing newline
const WIRE_SEP = '__';
const KERNEL_MEMBERS = new Set(['kernel', 'organizer', 'codec', 'router', 'harness']);

export function nameError(name: string, kind = 'module'): string | null {
  if (!NAME_RE.test(name) || name.includes(WIRE_SEP)) {
    return `invalid ${kind} name ${repr(name)}: use lowercase letters, digits and single underscores`;
  }
  return null;
}

/** The kind of kernel member an instance name is reserved for, or null if the name is free. */
export function reservedKind(name: string): string | null {
  if (name === 'llm' || name.startsWith('llm_')) return 'llm';
  return KERNEL_MEMBERS.has(name) ? name : null;
}

/** Python's repr() of a str, for messages that must match the reference byte for byte. */
export function repr(s: string): string {
  const quote = s.includes("'") && !s.includes('"') ? '"' : "'";
  let out = quote;
  for (const ch of s) {
    const c = ch.codePointAt(0) ?? 0;
    if (ch === '\\') out += '\\\\';
    else if (ch === quote) out += '\\' + quote;
    else if (ch === '\n') out += '\\n';
    else if (ch === '\r') out += '\\r';
    else if (ch === '\t') out += '\\t';
    else if (c < 0x20 || c === 0x7f) out += '\\x' + c.toString(16).padStart(2, '0');
    else out += ch;
  }
  return out + quote;
}

const reqText = (r: Req): string => `${r.name} v${r.version}`;
/** Python compares str by code point; JS `<` compares UTF-16 units (the same for the BMP names we see). */
const cmp = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

export function catalogMap(catalog: Catalog): Map<string, FunctorType> {
  const list = Symbol.iterator in Object(catalog) ? [...(catalog as Iterable<FunctorType>)] : Object.values(catalog);
  return new Map(list.map((f) => [f.id, f]));
}

export function splitKey(key: string): [string, string] {
  const i = key.indexOf('.');
  return i < 0 ? [key, ''] : [key.slice(0, i), key.slice(i + 1)];
}

// ---- resolution (compose.py) --------------------------------------------------------------------------
/**
 * The lenient analysis: every problem, every binding (unmet ones with their problem) and an order, so a
 * scenario that does not compose can still be drawn. `resolve` is its strict reading.
 */
export function analyze(catalog: Catalog, plan: Plan, binds: Binds = {}): Analysis {
  const types = catalogMap(catalog);
  const problems: Problem[] = [];
  const members: Member[] = [];
  // _resolve_plan: members in name order; check_name then the reserved kinds
  for (const name of Object.keys(plan).sort(cmp)) {
    const fid = plan[name];
    const f = types.get(fid);
    const bad = nameError(name);
    if (bad) problems.push({ kind: 'name', message: bad, instance: name });
    else if (!f) problems.push({ kind: 'unknown', message: `unknown functor ${repr(fid)} for instance ${repr(name)}`, instance: name });
    else {
      const expected = reservedKind(name);
      if (expected !== null && f.kind !== expected) {
        problems.push({
          kind: 'reserved',
          message: `instance name ${repr(name)} is reserved for the mind's ${expected} member; a ${f.kind} cannot take it`,
          instance: name,
        });
      }
    }
    members.push({ name, functor: f ? fid : null, kind: f?.kind ?? 'module', provides: f?.provides ?? [], requires: f?.requires ?? [] });
  }
  const byName = new Map(members.map((m) => [m.name, m]));
  // _resolve: the explicit binds are checked first, sorted by (instance, interface)
  const bindKeys = Object.keys(binds)
    .map((k) => [...splitKey(k), binds[k]] as [string, string, string])
    .sort((a, b) => cmp(a[0], b[0]) || cmp(a[1], b[1]) || cmp(a[2], b[2]));
  const badBinds = new Set<string>();
  for (const [name, iface, target] of bindKeys) {
    const m = byName.get(name);
    let msg: string | null = null;
    if (!m) msg = `bind ${name}.${iface}: ${repr(name)} is not in the composition`;
    else if (!m.requires.some((r) => r.name === iface)) msg = `bind ${name}.${iface}: module ${repr(name)} does not require ${repr(iface)}`;
    else if (!byName.has(target)) msg = `bind ${name}.${iface} = ${repr(target)}: ${repr(target)} is not in the composition`;
    if (msg) {
      problems.push({ kind: 'bind', message: msg, instance: name, interface: iface });
      badBinds.add(`${name}.${iface}`);
    }
  }
  const bindings: BindingEntry[] = [];
  for (const m of members) {
    for (const req of m.requires) {
      const key = `${m.name}.${req.name}`;
      const explicit = key in binds && !badBinds.has(key) ? binds[key] : undefined;
      const candidates = explicit !== undefined ? [byName.get(explicit)!] : members.filter((p) => p !== m);
      const offers: [Member, Iface][] = [];
      for (const p of candidates) for (const i of p.provides) if (i.name === req.name) offers.push([p, i]);
      const fits: Member[] = [];
      const wrong: [Member, string][] = [];
      for (const [p, i] of offers) {
        if (i.version !== req.version) wrong.push([p, `version ${i.version}`]);
        else fits.push(p);
      }
      const entry: BindingEntry = { instance: m.name, interface: req.name, to: null, req };
      let problem: Problem | undefined;
      if (explicit !== undefined && offers.length === 0) {
        problem = { kind: 'bind', message: `bind ${m.name}.${req.name} = ${repr(explicit)}: it does not provide ${reqText(req)}` };
      } else if (wrong.length && (req.many || fits.length === 0)) {
        const [p, why] = wrong[0];
        problem = { kind: 'version', message: `module ${repr(m.name)} requires ${reqText(req)}, but ${repr(p.name)} offers ${why}` };
      } else if (req.many) {
        entry.to = fits.map((p) => p.name).sort(cmp);
      } else if (fits.length > 1) {
        problem = {
          kind: 'ambiguous',
          message: `module ${repr(m.name)} requires ${reqText(req)}, provided by several: ${fits.map((p) => p.name).join(', ')}`,
        };
      } else if (fits.length === 1) {
        entry.to = fits[0].name;
      } else if (req.optional) {
        entry.to = null;
      } else {
        problem = { kind: 'missing', message: `module ${repr(m.name)} requires ${reqText(req)}, which no module provides` };
      }
      if (problem) {
        problem.instance = m.name;
        problem.interface = req.name;
        problems.push(problem);
        entry.problem = problem;
      }
      bindings.push(entry);
    }
  }
  // _topo_order: visit members by name; a member's deps are its bindings' members in declared order
  const deps = depsOf(bindings);
  const order: string[] = [];
  const state = new Map<string, 1 | 2>();
  let cycle: string | null = null;
  const visit = (name: string): void => {
    const s = state.get(name);
    if (s === 2) return;
    if (s === 1) {
      if (cycle === null) cycle = name;
      return;
    }
    state.set(name, 1);
    for (const d of deps.get(name) ?? []) visit(d);
    state.set(name, 2);
    order.push(name);
  };
  for (const m of members) visit(m.name);
  if (cycle !== null) problems.push({ kind: 'cycle', message: `dependency cycle through ${repr(cycle)}`, instance: cycle });
  return { problems, bindings, order, members };
}

/** The strict reading of `analyze`: what Python's `Composite.check` / `resolve_plan` raise or return. */
export function resolve(catalog: Catalog, plan: Plan, binds: Binds = {}): Resolution {
  const a = analyze(catalog, plan, binds);
  if (a.problems.length) return { ok: false, error_kind: a.problems[0].kind, message: a.problems[0].message };
  return { ok: true, order: a.order, bindings: a.bindings, map: bindingMap(a.bindings) };
}

export function bindingMap(bindings: BindingEntry[]): Record<string, Bound> {
  const out: Record<string, Bound> = {};
  for (const b of bindings) out[`${b.instance}.${b.interface}`] = b.to;
  return out;
}

const membersOf = (to: Bound): string[] => (to === null ? [] : Array.isArray(to) ? to : [to]);

/** instance -> the members it depends on (its providers, requirements in declared order, `many` by name). */
export function depsOf(bindings: BindingEntry[]): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const b of bindings) {
    const list = out.get(b.instance) ?? [];
    list.push(...membersOf(b.to));
    out.set(b.instance, list);
  }
  return out;
}

/** instance -> the members that depend on it. */
export function dependentsOf(bindings: BindingEntry[]): Map<string, string[]> {
  const out = new Map<string, string[]>();
  for (const b of bindings) {
    for (const p of membersOf(b.to)) {
      const list = out.get(p) ?? [];
      if (!list.includes(b.instance)) list.push(b.instance);
      out.set(p, list);
    }
  }
  return out;
}

function closure(start: Iterable<string>, next: Map<string, string[]>): Set<string> {
  const seen = new Set<string>();
  const stack = [...start];
  while (stack.length) {
    const n = stack.pop()!;
    if (seen.has(n)) continue;
    seen.add(n);
    for (const d of next.get(n) ?? []) stack.push(d);
  }
  return seen;
}

/** Everything `names` rest on, transitively (the names themselves included). */
export function restsOn(bindings: BindingEntry[], names: Iterable<string>): Set<string> {
  return closure(names, depsOf(bindings));
}

/** Everything that uses `names`, transitively (the names themselves included). */
export function usedBy(bindings: BindingEntry[], names: Iterable<string>): Set<string> {
  return closure(names, dependentsOf(bindings));
}

// ---- diff ---------------------------------------------------------------------------------------------
export interface PlanSet {
  instances: Plan;
  binds: Binds;
}

export interface PlanDiff {
  added: string[];
  removed: string[];
  replaced: { name: string; from: string; to: string }[];
  /** a requirement of an instance in both plans whose resolved provider differs */
  rebound: { instance: string; interface: string; from: Bound; to: Bound }[];
}

export function diffPlans(catalog: Catalog, a: PlanSet, b: PlanSet): PlanDiff {
  const names = new Set([...Object.keys(a.instances), ...Object.keys(b.instances)]);
  const out: PlanDiff = { added: [], removed: [], replaced: [], rebound: [] };
  const ra = bindingMap(analyze(catalog, a.instances, a.binds).bindings);
  const rb = bindingMap(analyze(catalog, b.instances, b.binds).bindings);
  for (const n of [...names].sort(cmp)) {
    const fa = a.instances[n];
    const fb = b.instances[n];
    if (fa === undefined) out.added.push(n);
    else if (fb === undefined) out.removed.push(n);
    else if (fa !== fb) out.replaced.push({ name: n, from: fa, to: fb });
    else {
      for (const key of Object.keys(rb).sort(cmp)) {
        const [inst, iface] = splitKey(key);
        if (inst !== n || !(key in ra)) continue;
        if (!sameBound(ra[key], rb[key])) out.rebound.push({ instance: inst, interface: iface, from: ra[key], to: rb[key] });
      }
    }
  }
  return out;
}

export function sameBound(x: Bound, y: Bound): boolean {
  if (Array.isArray(x) || Array.isArray(y)) {
    return Array.isArray(x) && Array.isArray(y) && x.length === y.length && x.every((v, i) => v === y[i]);
  }
  return x === y;
}
