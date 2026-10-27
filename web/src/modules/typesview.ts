// The Types board: interfaces as nodes, functors as pills; an interface node carries its provider and
// requirer counts, and the orphans (no provider, no requirer, several providers) are highlighted.
import type { Catalog, FunctorType } from './engine.ts';
import type { GEdge, GNode } from './layout.ts';
import type { Graph } from './graph.ts';

export interface IfaceInfo {
  name: string;
  versions: number[];
  protocol: string | null;
  providers: string[];
  requirers: string[];
  /** how many functors require it as `many` (then several providers are the point, not an ambiguity) */
  manyRequirers: number;
}

export function interfaces(catalog: Catalog): Map<string, IfaceInfo> {
  const list = Symbol.iterator in Object(catalog) ? [...(catalog as Iterable<FunctorType>)] : Object.values(catalog);
  const out = new Map<string, IfaceInfo>();
  const get = (name: string): IfaceInfo => {
    let i = out.get(name);
    if (!i) {
      i = { name, versions: [], protocol: null, providers: [], requirers: [], manyRequirers: 0 };
      out.set(name, i);
    }
    return i;
  };
  for (const f of list) {
    for (const p of f.provides) {
      const i = get(p.name);
      if (!i.versions.includes(p.version)) i.versions.push(p.version);
      if (p.protocol && !i.protocol) i.protocol = p.protocol;
      i.providers.push(f.id);
    }
    for (const r of f.requires) {
      const i = get(r.name);
      if (!i.versions.includes(r.version)) i.versions.push(r.version);
      i.requirers.push(f.id);
      if (r.many) i.manyRequirers++;
    }
  }
  for (const i of out.values()) {
    i.versions.sort((a, b) => a - b);
    i.providers.sort();
    i.requirers.sort();
  }
  return new Map([...out.entries()].sort(([a], [b]) => (a < b ? -1 : 1)));
}

export const ifaceId = (name: string): string => `iface:${name}`;
export const functorId = (id: string): string => `functor:${id}`;

/** Orphan status: 'unprovided' | 'unused' | 'several' | null. */
export function orphan(i: IfaceInfo): string | null {
  if (!i.providers.length) return 'unprovided';
  if (!i.requirers.length) return 'unused';
  if (i.providers.length > 1 && i.manyRequirers === 0) return 'several';
  return null;
}

export function typesGraph(catalog: Catalog, instanceCounts: Map<string, number>): Graph {
  const list = Symbol.iterator in Object(catalog) ? [...(catalog as Iterable<FunctorType>)] : Object.values(catalog);
  const ifs = interfaces(catalog);
  const nodes: GNode[] = [];
  const edges: GEdge[] = [];
  for (const f of list.sort((a, b) => (a.id < b.id ? -1 : 1))) {
    const n = instanceCounts.get(f.id) ?? 0;
    nodes.push({ id: functorId(f.id), label: f.id, kind: f.kind, pill: true, sub: n ? `${n} instance${n > 1 ? 's' : ''}` : undefined });
    // a functor rests on the interfaces it requires; an interface rests on the functors that provide it
    for (const r of f.requires) edges.push({ from: functorId(f.id), to: ifaceId(r.name), iface: r.name, many: r.many, optional: r.optional });
    for (const p of f.provides) edges.push({ from: ifaceId(p.name), to: functorId(f.id), iface: p.name });
  }
  for (const i of ifs.values()) {
    const o = orphan(i);
    nodes.push({
      id: ifaceId(i.name),
      label: `${i.name} v${i.versions.join('/')}`,
      kind: 'interface',
      sub: `${i.providers.length} provider${i.providers.length === 1 ? '' : 's'} · ${i.requirers.length} requirer${i.requirers.length === 1 ? '' : 's'}${o ? ` · ${o}` : ''}`,
      status: o === 'unprovided' ? 'removed' : o === 'several' ? 'replaced' : o === 'unused' ? 'rebound' : undefined,
    });
  }
  return { nodes, edges };
}
