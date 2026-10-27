// From an analysis to the board's graph: instances as nodes (kind-coloured, ghosts for absent ones,
// services outside), one edge per resolved requirement (a `many` one carrying its targets), red stubs for
// unmet ones. Also the two-plan diff graph.
import { analyze, type Analysis, type Catalog, type Plan, type PlanDiff, type PlanSet } from './engine.ts';
import type { GEdge, GNode } from './layout.ts';

export interface Graph {
  nodes: GNode[];
  edges: GEdge[];
}

export const INTERACTION = new Set(['world', 'voice', 'glance', 'watch', 'xirang']);

/** The kind a node is coloured by: environments of the interaction layer get their own colour. */
export function colourKind(kind: string, name: string, functor: string | null): string {
  if (kind === 'env' && (INTERACTION.has(name) || (functor !== null && INTERACTION.has(functor)))) return 'interaction';
  return kind;
}

export function instanceGraph(a: Analysis, absent: Plan, services: string[]): Graph {
  const nodes: GNode[] = a.members.map((m) => ({
    id: m.name,
    label: m.name,
    kind: colourKind(m.kind, m.name, m.functor),
    sub: m.functor && m.functor !== m.name ? m.functor : undefined,
  }));
  for (const name of Object.keys(absent).sort()) {
    if (a.members.some((m) => m.name === name)) continue;
    nodes.push({ id: name, label: name, kind: INTERACTION.has(name) ? 'interaction' : 'env', ghost: true });
  }
  for (const sv of services) nodes.push({ id: `service:${sv}`, label: sv, kind: 'service', outside: true });
  const edges: GEdge[] = [];
  for (const b of a.bindings) {
    if (Array.isArray(b.to)) edges.push({ from: b.instance, to: null, iface: b.interface, many: true, targets: b.to });
    else edges.push({ from: b.instance, to: b.to, iface: b.interface, optional: Boolean(b.req.optional) && !b.problem });
  }
  return { nodes, edges };
}

/** Both plans on one board: what B adds (green), what it drops (red, dashed), replaces (amber) or rebinds (blue). */
export function diffGraph(catalog: Catalog, a: PlanSet, b: PlanSet, diff: PlanDiff): Graph {
  const ra = analyze(catalog, a.instances, a.binds);
  const rb = analyze(catalog, b.instances, b.binds);
  const status = new Map<string, string>();
  for (const n of diff.added) status.set(n, 'added');
  for (const n of diff.removed) status.set(n, 'removed');
  for (const r of diff.replaced) status.set(r.name, 'replaced');
  for (const r of diff.rebound) if (!status.has(r.instance)) status.set(r.instance, 'rebound');
  const nodes: GNode[] = [];
  const seen = new Set<string>();
  for (const m of [...rb.members, ...ra.members]) {
    if (seen.has(m.name)) continue;
    seen.add(m.name);
    const st = status.get(m.name);
    const rep = diff.replaced.find((r) => r.name === m.name);
    nodes.push({
      id: m.name,
      label: m.name,
      kind: colourKind(m.kind, m.name, m.functor),
      status: st,
      sub: rep ? `${rep.from} → ${rep.to}` : m.functor && m.functor !== m.name ? m.functor : undefined,
    });
  }
  nodes.sort((x, y) => (x.id < y.id ? -1 : 1));
  const edges: GEdge[] = [];
  const keyOf = (inst: string, iface: string, to: string): string => `${inst}.${iface}>${to}`;
  const inA = new Set<string>();
  for (const bd of ra.bindings) for (const t of Array.isArray(bd.to) ? bd.to : bd.to ? [bd.to] : []) inA.add(keyOf(bd.instance, bd.interface, t));
  const inB = new Set<string>();
  for (const bd of rb.bindings) {
    const targets = Array.isArray(bd.to) ? bd.to : bd.to ? [bd.to] : [];
    for (const t of targets) inB.add(keyOf(bd.instance, bd.interface, t));
    if (Array.isArray(bd.to)) {
      const fresh = bd.to.filter((t) => !inA.has(keyOf(bd.instance, bd.interface, t)));
      const kept = bd.to.filter((t) => inA.has(keyOf(bd.instance, bd.interface, t)));
      if (kept.length) edges.push({ from: bd.instance, to: null, iface: bd.interface, many: true, targets: kept });
      for (const t of fresh) edges.push({ from: bd.instance, to: t, iface: bd.interface, many: true, status: status.get(bd.instance) === 'rebound' ? 'rebound' : 'added' });
    } else if (bd.to) {
      const k = keyOf(bd.instance, bd.interface, bd.to);
      edges.push({ from: bd.instance, to: bd.to, iface: bd.interface, optional: Boolean(bd.req.optional), status: inA.has(k) ? undefined : status.get(bd.instance) === 'rebound' ? 'rebound' : 'added' });
    }
  }
  for (const bd of ra.bindings) {
    const targets = Array.isArray(bd.to) ? bd.to : bd.to ? [bd.to] : [];
    for (const t of targets) if (!inB.has(keyOf(bd.instance, bd.interface, t))) edges.push({ from: bd.instance, to: t, iface: bd.interface, status: 'removed' });
  }
  return { nodes, edges };
}
