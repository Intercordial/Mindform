// The layered layout (docs/design/M11.md §1.4): layers by longest path over the requires graph, drawn left
// to right (what is used sits left of what uses it: kernel first, harness last), barycenter ordering within
// a layer, `many` requirements collapsed to one bus per requirer ending at the edge of the target group,
// 1:1 edges aggregated per pair, services outside the composition box to the left. Coordinates are board
// units; the board pans and zooms them. Pure (node --test can load it).

export interface GNode {
  id: string;
  label: string;
  kind: string;
  /** planned but not a member in this run (drawn dashed) */
  ghost?: boolean;
  /** a service outside the composition */
  outside?: boolean;
  /** a diff status: added | removed | replaced | rebound */
  status?: string;
  /** a second line under the name (a functor id, a count) */
  sub?: string;
  /** drawn as a pill (functors on the Types board) */
  pill?: boolean;
}

export interface GEdge {
  from: string; // the user (requirer)
  to: string | null; // the used (provider); null for an unmet requirement
  iface: string;
  many?: boolean;
  optional?: boolean;
  /** the providers of a `many` requirement (with `to` null) */
  targets?: string[];
  status?: string;
}

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Placed extends Rect {
  id: string;
  layer: number;
  node: GNode;
}

export interface Bus {
  from: string;
  iface: string;
  targets: string[];
  label: string;
  box: Rect; // the target group's bounding box
  status?: string;
}

export interface Pair {
  from: string;
  to: string;
  ifaces: string[];
  optional: boolean;
  many: boolean;
  status?: string;
}

export interface Stub {
  from: string;
  iface: string;
  optional: boolean;
}

export interface Layout {
  nodes: Map<string, Placed>;
  layers: string[][];
  buses: Bus[];
  pairs: Pair[];
  stubs: Stub[];
  /** the composition boundary (null when every node is outside) */
  box: Rect | null;
  bounds: Rect;
}

export interface LayoutOptions {
  nodeH?: number;
  gapX?: number;
  gapY?: number;
  charW?: number;
  /** when a `many` requirement has fewer providers than this it is drawn as plain edges, not a bus */
  busMin?: number;
}

const cmp = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0);

export function labelWidth(n: GNode, charW: number): number {
  const chars = Math.max(n.label.length, n.sub ? n.sub.length * 0.85 : 0);
  return Math.round(chars * charW + 30);
}

export function layout(nodes: GNode[], edges: GEdge[], opts: LayoutOptions = {}): Layout {
  const nodeH = opts.nodeH ?? 32;
  const gapX = opts.gapX ?? 96;
  const gapY = opts.gapY ?? 14;
  const charW = opts.charW ?? 7.3;
  const busMin = opts.busMin ?? 2;
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const inside = nodes.filter((n) => !n.outside);
  const insideIds = new Set(inside.map((n) => n.id));
  // dependency lists (requirer -> providers), declared order; only between inside nodes
  const deps = new Map<string, string[]>(inside.map((n) => [n.id, []]));
  const dependents = new Map<string, string[]>(inside.map((n) => [n.id, []]));
  const link = (a: string, b: string): void => {
    if (!insideIds.has(a) || !insideIds.has(b) || a === b) return;
    deps.get(a)!.push(b);
    dependents.get(b)!.push(a);
  };
  for (const e of edges) {
    if (e.to) link(e.from, e.to);
    for (const t of e.targets ?? []) link(e.from, t);
  }
  // longest path from the providers' side; a back edge of a cycle is ignored
  const layerOf = new Map<string, number>();
  const onStack = new Set<string>();
  const visit = (id: string): number => {
    const known = layerOf.get(id);
    if (known !== undefined) return known;
    if (onStack.has(id)) return -1;
    onStack.add(id);
    let l = 0;
    for (const d of deps.get(id) ?? []) l = Math.max(l, visit(d) + 1);
    onStack.delete(id);
    layerOf.set(id, l);
    return l;
  };
  for (const n of inside) visit(n.id);
  const hasKernel = inside.some((n) => n.kind === 'kernel');
  if (hasKernel) for (const n of inside) layerOf.set(n.id, n.kind === 'kernel' ? 0 : (layerOf.get(n.id) ?? 0) + 1);
  let maxLayer = Math.max(0, ...layerOf.values());
  const harness = inside.filter((n) => n.kind === 'harness');
  if (harness.length && inside.some((n) => n.kind !== 'harness' && layerOf.get(n.id) === maxLayer)) {
    for (const n of harness) layerOf.set(n.id, maxLayer + 1);
    maxLayer += 1;
  }
  // close the gaps an empty layer would leave
  const used = [...new Set(layerOf.values())].sort((a, b) => a - b);
  const compact = new Map(used.map((l, i) => [l, i]));
  for (const [id, l] of layerOf) layerOf.set(id, compact.get(l)!);
  const layers: string[][] = [];
  for (const n of inside) (layers[layerOf.get(n.id)!] ??= []).push(n.id);
  for (let i = 0; i < layers.length; i++) layers[i] ??= [];
  // barycenter ordering: sweeps alternate providers (left) and dependents (right)
  const pos = new Map<string, number>();
  const tie = (a: string, b: string): number => cmp(byId.get(a)!.kind, byId.get(b)!.kind) || cmp(a, b);
  for (const ids of layers) {
    ids.sort(tie);
    ids.forEach((id, i) => pos.set(id, i));
  }
  const bary = (id: string, side: Map<string, string[]>): number => {
    const nb = (side.get(id) ?? []).filter((x) => pos.has(x));
    return nb.length ? nb.reduce((sum, x) => sum + pos.get(x)!, 0) / nb.length : pos.get(id)!;
  };
  for (let sweep = 0; sweep < 4; sweep++) {
    const side = sweep % 2 === 0 ? deps : dependents;
    const range = sweep % 2 === 0 ? layers.keys() : [...layers.keys()].reverse();
    for (const li of range) {
      const ids = layers[li];
      const b = new Map(ids.map((id) => [id, bary(id, side)]));
      ids.sort((x, y) => b.get(x)! - b.get(y)! || tie(x, y));
      ids.forEach((id, i) => pos.set(id, i));
    }
  }
  // coordinates: columns of centred nodes
  const placed = new Map<string, Placed>();
  const widths = layers.map((ids) => Math.max(0, ...ids.map((id) => labelWidth(byId.get(id)!, charW))));
  const heights = layers.map((ids) => (ids.length ? ids.length * nodeH + gapY * (ids.length - 1) : 0));
  const total = Math.max(0, ...heights);
  let x = 0;
  layers.forEach((ids, li) => {
    let y = (total - heights[li]) / 2;
    for (const id of ids) {
      const n = byId.get(id)!;
      const w = labelWidth(n, charW);
      placed.set(id, { id, x: x + (widths[li] - w) / 2, y, w, h: nodeH, layer: li, node: n });
      y += nodeH + gapY;
    }
    x += widths[li] + gapX;
  });
  // the composition box and the services outside it, to the left
  const padX = 36;
  const padTop = 44;
  const padBottom = 28;
  const box: Rect | null = inside.length ? { x: -padX, y: -padTop, w: Math.max(0, x - gapX) + 2 * padX, h: total + padTop + padBottom } : null;
  const outside = nodes.filter((n) => n.outside);
  if (outside.length) {
    const w = Math.max(...outside.map((n) => labelWidth(n, charW)));
    const hh = outside.length * nodeH + gapY * (outside.length - 1);
    const ox = (box ? box.x : 0) - 72 - w;
    let y = (box ? box.y + box.h / 2 : 0) - hh / 2;
    for (const n of outside) {
      placed.set(n.id, { id: n.id, x: ox, y, w: labelWidth(n, charW), h: nodeH, layer: -1, node: n });
      y += nodeH + gapY;
    }
  }
  // edges: buses, pairs, stubs
  const buses: Bus[] = [];
  const pairMap = new Map<string, Pair>();
  const stubs: Stub[] = [];
  const addPair = (from: string, to: string, iface: string, optional: boolean, many: boolean, status?: string): void => {
    const key = `${from}\u0000${to}`;
    const p = pairMap.get(key);
    if (p) {
      p.ifaces.push(iface);
      p.optional &&= optional;
      p.many &&= many;
      if (status && !p.status) p.status = status;
    } else pairMap.set(key, { from, to, ifaces: [iface], optional, many, status });
  };
  for (const e of edges) {
    if (!placed.has(e.from)) continue;
    if (e.targets) {
      const targets = e.targets.filter((t) => placed.has(t)).sort(cmp);
      if (targets.length >= busMin) {
        const rects = targets.map((t) => placed.get(t)!);
        const x0 = Math.min(...rects.map((r) => r.x));
        const y0 = Math.min(...rects.map((r) => r.y));
        const x1 = Math.max(...rects.map((r) => r.x + r.w));
        const y1 = Math.max(...rects.map((r) => r.y + r.h));
        buses.push({ from: e.from, iface: e.iface, targets, label: `${e.iface}* ×${targets.length}`, box: { x: x0, y: y0, w: x1 - x0, h: y1 - y0 }, status: e.status });
      } else for (const t of targets) addPair(e.from, t, e.iface, false, true, e.status);
      continue;
    }
    if (e.to && placed.has(e.to)) addPair(e.from, e.to, e.iface, Boolean(e.optional), Boolean(e.many), e.status);
    else if (!e.to && !e.optional) stubs.push({ from: e.from, iface: e.iface, optional: false });
  }
  const all = [...placed.values()];
  const bx0 = Math.min(box ? box.x : Infinity, ...all.map((r) => r.x)) - 8;
  const by0 = Math.min(box ? box.y : Infinity, ...all.map((r) => r.y)) - 8;
  const bx1 = Math.max(box ? box.x + box.w : -Infinity, ...all.map((r) => r.x + r.w)) + 8;
  const by1 = Math.max(box ? box.y + box.h : -Infinity, ...all.map((r) => r.y + r.h)) + 8;
  const bounds: Rect = all.length ? { x: bx0, y: by0, w: bx1 - bx0, h: by1 - by0 } : { x: 0, y: 0, w: 1, h: 1 };
  return { nodes: placed, layers, buses, pairs: [...pairMap.values()], stubs, box, bounds };
}

/** The scale and translation that fit `bounds` into a viewport of w×h with a margin. */
export function fitTransform(bounds: Rect, w: number, h: number, margin = 24): { k: number; tx: number; ty: number } {
  const k = Math.min(2, Math.max(0.1, Math.min((w - 2 * margin) / Math.max(1, bounds.w), (h - 2 * margin) / Math.max(1, bounds.h))));
  return { k, tx: (w - bounds.w * k) / 2 - bounds.x * k, ty: (h - bounds.h * k) / 2 - bounds.y * k };
}
