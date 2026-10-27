// The SVG board: nodes by kind, cubic edges from the user (orange) to the used (blue), buses for `many`
// requirements, a dashed composition boundary, names drawn last over halos; pan (drag), zoom (wheel, pinch,
// buttons), fit; lit / dim highlighting and bus expansion on selection. The board paints with palette values
// as attributes so its markup exports as it looks.
import { s, clear } from './dom.ts';
import { fitTransform, type Bus, type Layout, type Placed, type Rect } from './layout.ts';
import { reducedMotion, type Palette, kindColor } from './theme.ts';

export interface Highlight {
  /** the nodes in the lit closure (null: nothing selected, everything at rest) */
  lit: Set<string> | null;
  selected: Set<string>;
  hover: string | null;
  showEdges: boolean;
}

export interface BoardEvents {
  onSelect: (id: string, additive: boolean) => void;
  onOpen: (id: string) => void;
  onHover: (id: string | null) => void;
  onClear: () => void;
  onView: () => void;
}

const REST_EDGE = 0.28;
const DIM = 0.3;

export class Board {
  readonly svg: SVGSVGElement;
  readonly defs: SVGDefsElement;
  readonly world: SVGGElement;
  private edgesG: SVGGElement;
  private nodesG: SVGGElement;
  private labelsG: SVGGElement;
  private frameG: SVGGElement;
  private layout: Layout | null = null;
  private palette: Palette | null = null;
  private title = '';
  private nodeEls = new Map<string, { g: SVGGElement; rect: SVGRectElement; label: SVGGElement }>();
  private highlight: Highlight = { lit: null, selected: new Set(), hover: null, showEdges: true };
  k = 1;
  tx = 0;
  ty = 0;
  private gradN = 0;
  private pointers = new Map<number, { x: number; y: number }>();
  private drag: { x: number; y: number; tx: number; ty: number; moved: boolean; node: string | null } | null = null;
  private lastTap: { id: string; t: number } | null = null;
  private pinch: { d: number; k: number; mx: number; my: number } | null = null;

  constructor(
    readonly host: HTMLElement,
    private events: BoardEvents,
  ) {
    this.svg = s('svg', { class: 'board', xmlns: 'http://www.w3.org/2000/svg', role: 'img', 'aria-label': 'module board' });
    this.defs = s('defs');
    this.world = s('g', { class: 'world' });
    this.frameG = s('g', { class: 'frame' });
    this.edgesG = s('g', { class: 'edges' });
    this.nodesG = s('g', { class: 'nodes' });
    this.labelsG = s('g', { class: 'labels' });
    this.world.append(this.frameG, this.edgesG, this.nodesG, this.labelsG);
    this.svg.append(this.defs, this.world);
    host.append(this.svg);
    this.bindPointer();
  }

  // ---- content ----------------------------------------------------------------------------------------
  setLayout(layout: Layout, palette: Palette, title: string): void {
    this.layout = layout;
    this.palette = palette;
    this.title = title;
    this.svg.style.background = palette.canvas;
    clear(this.defs);
    clear(this.frameG);
    clear(this.nodesG);
    clear(this.labelsG);
    this.nodeEls.clear();
    this.gradN = 0;
    this.defs.append(
      s('linearGradient', { id: 'sel-grad', x1: 0, y1: 0, x2: 1, y2: 0 }, s('stop', { offset: '0', 'stop-color': palette.gradient[0] }), s('stop', { offset: '.5', 'stop-color': palette.gradient[1] }), s('stop', { offset: '1', 'stop-color': palette.gradient[2] })),
      s('filter', { id: 'sel-glow', x: '-20%', y: '-40%', width: '140%', height: '180%' }, s('feGaussianBlur', { stdDeviation: 3, result: 'b' }), s('feMerge', {}, s('feMergeNode', { in: 'b' }), s('feMergeNode', { in: 'SourceGraphic' }))),
    );
    if (layout.box) {
      const b = layout.box;
      this.frameG.append(
        s('rect', { x: b.x, y: b.y, width: b.w, height: b.h, rx: 14, fill: 'none', stroke: palette.line, 'stroke-width': 1.2, 'stroke-dasharray': '7 5' }),
        s('text', { x: b.x + 14, y: b.y + 20, fill: palette.muted, 'font-size': 11.5, 'font-family': FONT }, title),
      );
      const outside = [...layout.nodes.values()].filter((p) => p.node.outside);
      if (outside.length) {
        const top = Math.min(...outside.map((p) => p.y));
        const left = Math.min(...outside.map((p) => p.x));
        this.frameG.append(s('text', { x: left, y: top - 12, fill: palette.muted, 'font-size': 10.5, 'font-family': FONT }, 'services outside the composition'));
      }
    }
    for (const p of layout.nodes.values()) this.addNode(p, palette);
    this.renderEdges();
  }

  private addNode(p: Placed, palette: Palette): void {
    const n = p.node;
    const color = n.status ? palette.diff[n.status as keyof Palette['diff']] ?? kindColor(palette, n.kind) : kindColor(palette, n.kind);
    const rect = s('rect', {
      x: p.x,
      y: p.y,
      width: p.w,
      height: p.h,
      rx: n.outside || n.pill ? p.h / 2 : 8,
      fill: n.outside ? 'none' : palette.surface,
      stroke: color,
      'stroke-width': n.status ? 2 : 1.4,
      'stroke-dasharray': n.ghost || n.status === 'removed' ? '4 3' : n.outside ? '2 3' : null,
    });
    const bar = n.outside ? null : s('rect', { x: p.x + 1, y: p.y + 7, width: 3, height: p.h - 14, rx: 1.5, fill: color });
    const g = s('g', { class: 'node', 'data-id': n.id, tabindex: 0, role: 'button', 'aria-label': n.label }, rect, bar);
    const halo = { 'paint-order': 'stroke', stroke: palette.canvas, 'stroke-width': 4, 'stroke-linejoin': 'round' };
    const label = s(
      'g',
      { class: 'label' },
      s('text', { x: p.x + p.w / 2 + (n.outside ? 0 : 2), y: p.y + (n.sub ? p.h / 2 - 1 : p.h / 2 + 4), 'text-anchor': 'middle', 'font-family': MONO, 'font-size': 12, fill: n.ghost ? palette.faint : palette.ink, ...halo }, n.label),
      n.sub ? s('text', { x: p.x + p.w / 2 + 2, y: p.y + p.h / 2 + 11, 'text-anchor': 'middle', 'font-family': FONT, 'font-size': 9.5, fill: palette.muted, ...halo }, n.sub) : null,
    );
    // selection happens on pointerup (the svg captures the pointer, which retargets `click`); keyboard too
    g.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        this.events.onSelect(n.id, e.shiftKey);
      }
    });
    g.addEventListener('pointerenter', () => this.events.onHover(n.id));
    g.addEventListener('pointerleave', () => this.events.onHover(null));
    this.nodesG.append(g);
    this.labelsG.append(label);
    this.nodeEls.set(n.id, { g, rect, label });
  }

  setHighlight(hl: Highlight): void {
    this.highlight = hl;
    if (!this.layout || !this.palette) return;
    const p = this.palette;
    for (const [id, el] of this.nodeEls) {
      const placed = this.layout.nodes.get(id)!;
      const sel = hl.selected.has(id);
      const dim = hl.lit !== null && !hl.lit.has(id) && hl.hover !== id;
      el.g.setAttribute('opacity', dim ? String(DIM) : '1');
      el.label.setAttribute('opacity', dim ? String(DIM + 0.15) : '1');
      const n = placed.node;
      const base = n.status ? p.diff[n.status as keyof Palette['diff']] ?? kindColor(p, n.kind) : kindColor(p, n.kind);
      el.rect.setAttribute('stroke', sel ? 'url(#sel-grad)' : base);
      el.rect.setAttribute('stroke-width', sel ? '2.6' : hl.hover === id ? '2.2' : n.status ? '2' : '1.4');
      if (sel) el.rect.setAttribute('filter', 'url(#sel-glow)');
      else el.rect.removeAttribute('filter');
    }
    this.renderEdges();
  }

  private renderEdges(): void {
    const L = this.layout;
    const p = this.palette;
    if (!L || !p) return;
    clear(this.edgesG);
    // remove the per-edge gradients of the previous render
    for (const g of [...this.defs.querySelectorAll('linearGradient[data-edge]')]) g.remove();
    this.gradN = 0;
    const hl = this.highlight;
    if (!hl.showEdges) return;
    const anyLit = hl.lit !== null;
    const litEdge = (a: string, b: string): boolean => (hl.lit ? hl.lit.has(a) && hl.lit.has(b) : false);
    const touched = (a: string, b: string): boolean => hl.hover === a || hl.hover === b;
    const opacity = (a: string, b: string): number => (touched(a, b) ? 1 : anyLit ? (litEdge(a, b) ? 1 : DIM * REST_EDGE * 2) : REST_EDGE);
    const labelled = new Set<SVGElement>();
    for (const pair of L.pairs) {
      const a = L.nodes.get(pair.from)!;
      const b = L.nodes.get(pair.to)!;
      const op = opacity(pair.from, pair.to);
      const show = touched(pair.from, pair.to) || (anyLit && litEdge(pair.from, pair.to) && (hl.selected.has(pair.from) || hl.selected.has(pair.to)));
      const el = this.edge(a, b, p, { opacity: op, width: pair.many ? 1.6 : 1.5, dash: pair.optional ? '5 4' : null, status: pair.status });
      this.edgesG.append(el);
      if (show) labelled.add(this.edgeLabel(a, b, pair.ifaces.join(' · '), p));
    }
    const groupKey = (b: Bus): string => `${b.box.x},${b.box.y},${b.box.w},${b.box.h}`;
    const perGroup = new Map<string, Bus[]>();
    for (const bus of L.buses) perGroup.set(groupKey(bus), [...(perGroup.get(groupKey(bus)) ?? []), bus]);
    for (const bus of L.buses) {
      const a = L.nodes.get(bus.from)!;
      const siblings = perGroup.get(groupKey(bus))!;
      const stagger = (siblings.indexOf(bus) - (siblings.length - 1) / 2) * 16;
      const expand = hl.selected.has(bus.from) || hl.hover === bus.from || bus.targets.some((t) => hl.selected.has(t) || hl.hover === t);
      if (expand) {
        for (const t of bus.targets) {
          const b = L.nodes.get(t)!;
          const op = touched(bus.from, t) || hl.selected.has(t) || hl.selected.has(bus.from) ? 1 : opacity(bus.from, t);
          this.edgesG.append(this.edge(a, b, p, { opacity: op, width: 1.3, dash: null, status: bus.status }));
        }
        labelled.add(this.edgeLabel(a, { x: bus.box.x + bus.box.w, y: bus.box.y, w: 0, h: bus.box.h }, bus.label, p));
      } else {
        const litBus = anyLit && hl.lit!.has(bus.from) && bus.targets.some((t) => hl.lit!.has(t));
        const op = anyLit ? (litBus ? 1 : DIM * REST_EDGE * 2) : REST_EDGE;
        this.edgesG.append(this.bus(a, bus, p, op, stagger));
      }
    }
    for (const st of L.stubs) {
      const a = L.nodes.get(st.from)!;
      const x0 = a.x;
      const y0 = a.y + a.h / 2;
      const op = anyLit && !hl.lit!.has(st.from) ? DIM : 1;
      this.edgesG.append(
        s('g', { opacity: op },
          s('path', { d: `M${x0},${y0} C${x0 - 22},${y0} ${x0 - 30},${y0 - 10} ${x0 - 44},${y0 - 12}`, fill: 'none', stroke: p.unmet, 'stroke-width': 2, 'stroke-linecap': 'round' }),
          s('circle', { cx: x0 - 46, cy: y0 - 13, r: 3.2, fill: p.unmet }),
          s('text', { x: x0 - 52, y: y0 - 9, 'text-anchor': 'end', 'font-family': MONO, 'font-size': 10.5, fill: p.unmet }, `${st.iface}?`),
        ),
      );
    }
    for (const l of labelled) this.edgesG.append(l);
  }

  private gradient(x1: number, y1: number, x2: number, y2: number, p: Palette, status?: string): string {
    const id = `eg${this.gradN++}`;
    const from = status ? p.diff[status as keyof Palette['diff']] ?? p.edgeFrom : p.edgeFrom;
    const to = status ? p.diff[status as keyof Palette['diff']] ?? p.edgeTo : p.edgeTo;
    this.defs.append(
      s('linearGradient', { id, 'data-edge': 1, gradientUnits: 'userSpaceOnUse', x1, y1, x2, y2 }, s('stop', { offset: 0, 'stop-color': from }), s('stop', { offset: 1, 'stop-color': to })),
    );
    return `url(#${id})`;
  }

  /** A cubic from the user's left side to the used's right side (or the other way round when it sits right). */
  private edge(a: Rect, b: Rect, p: Palette, o: { opacity: number; width: number; dash: string | null; status?: string }): SVGElement {
    const [x1, y1, x2, y2] = ends(a, b);
    const mx = (x1 + x2) / 2;
    return s('path', {
      d: `M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`,
      fill: 'none',
      stroke: this.gradient(x1, y1, x2, y2, p, o.status),
      'stroke-width': o.width,
      'stroke-dasharray': o.dash,
      'stroke-linecap': 'round',
      opacity: o.opacity,
    });
  }

  /** A `many` requirement as one thick line to the edge of its target group (a faint halo), staggered when
   * several buses end at the same group. */
  private bus(a: Rect, bus: Bus, p: Palette, opacity: number, stagger: number): SVGElement {
    const pad = 8;
    const bx = bus.box.x + bus.box.w + pad;
    const by = Math.max(bus.box.y + 12, Math.min(bus.box.y + bus.box.h - 12, a.y + a.h / 2 + stagger));
    const x1 = a.x;
    const y1 = a.y + a.h / 2;
    const mx = (x1 + bx) / 2;
    const stroke = this.gradient(x1, y1, bx, by, p, bus.status);
    const g = s('g', { opacity },
      s('rect', { x: bus.box.x - pad, y: bus.box.y - pad, width: bus.box.w + 2 * pad, height: bus.box.h + 2 * pad, rx: 12, fill: p.edgeTo, 'fill-opacity': 0.06, stroke: 'none' }),
      s('path', { d: `M${x1},${y1} C${mx},${y1} ${mx},${by} ${bx},${by}`, fill: 'none', stroke, 'stroke-width': 5, 'stroke-linecap': 'round' }),
      s('path', { d: `M${bx},${by - 11} L${bx},${by + 11}`, fill: 'none', stroke: p.edgeTo, 'stroke-width': 3, 'stroke-linecap': 'round' }),
    );
    // the label sits on the requirer's third of the line, where buses to one group do not meet
    const t = 0.3;
    const lx = x1 + (bx - x1) * t;
    const ly = cubicY(y1, by, t) - 9;
    g.append(this.pill(lx, ly, bus.label, p));
    return g;
  }

  private edgeLabel(a: Rect, b: Rect, text: string, p: Palette): SVGElement {
    const [x1, y1, x2, y2] = ends(a, b);
    return this.pill((x1 + x2) / 2, (y1 + y2) / 2 - 9, text, p);
  }

  private pill(cx: number, cy: number, text: string, p: Palette): SVGElement {
    const w = text.length * 6.4 + 14;
    return s('g', { class: 'elabel' },
      s('rect', { x: cx - w / 2, y: cy, width: w, height: 16, rx: 8, fill: p.surfaceSolid, stroke: p.line, 'stroke-width': 1 }),
      s('text', { x: cx, y: cy + 11.5, 'text-anchor': 'middle', 'font-family': MONO, 'font-size': 10.5, fill: p.muted }, text),
    );
  }

  // ---- viewport -----------------------------------------------------------------------------------------
  private apply(): void {
    this.world.setAttribute('transform', `translate(${this.tx},${this.ty}) scale(${this.k})`);
    this.events.onView();
  }

  /** Space the chrome covers at the host's edges (the legend, the controls), kept clear by `fit`. */
  insets = { top: 0, right: 0, bottom: 0, left: 0 };

  fit(): void {
    if (!this.layout) return;
    const r = this.host.getBoundingClientRect();
    const w = Math.max(50, r.width - this.insets.left - this.insets.right);
    const h = Math.max(50, r.height - this.insets.top - this.insets.bottom);
    const t = fitTransform(this.layout.bounds, w, h, 32);
    this.k = t.k;
    this.tx = t.tx + this.insets.left;
    this.ty = t.ty + this.insets.top;
    this.apply();
  }

  zoomBy(f: number, cx?: number, cy?: number): void {
    const r = this.host.getBoundingClientRect();
    const x = cx ?? r.width / 2;
    const y = cy ?? r.height / 2;
    const k = Math.max(0.1, Math.min(6, this.k * f));
    const ratio = k / this.k;
    this.tx = x - (x - this.tx) * ratio;
    this.ty = y - (y - this.ty) * ratio;
    this.k = k;
    this.apply();
  }

  /** Where a node sits on screen, in pixels relative to the host. */
  screenRect(id: string): Rect | null {
    const p = this.layout?.nodes.get(id);
    if (!p) return null;
    return { x: p.x * this.k + this.tx, y: p.y * this.k + this.ty, w: p.w * this.k, h: p.h * this.k };
  }

  get bounds(): Rect | null {
    return this.layout?.bounds ?? null;
  }

  get currentTitle(): string {
    return this.title;
  }

  private bindPointer(): void {
    const svg = this.svg;
    svg.style.touchAction = 'none';
    svg.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      svg.setPointerCapture(e.pointerId);
      this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const node = (e.target as Element | null)?.closest?.('.node') as SVGGElement | null;
      if (this.pointers.size === 1) this.drag = { x: e.clientX, y: e.clientY, tx: this.tx, ty: this.ty, moved: false, node: node?.dataset.id ?? null };
      else if (this.pointers.size === 2) {
        const [a, b] = [...this.pointers.values()];
        const r = this.host.getBoundingClientRect();
        this.pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), k: this.k, mx: (a.x + b.x) / 2 - r.left, my: (a.y + b.y) / 2 - r.top };
        this.drag = null;
      }
    });
    svg.addEventListener('pointermove', (e) => {
      if (!this.pointers.has(e.pointerId)) return;
      this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (this.pinch && this.pointers.size === 2) {
        const [a, b] = [...this.pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        const k = Math.max(0.1, Math.min(6, (this.pinch.k * d) / Math.max(1, this.pinch.d)));
        const ratio = k / this.k;
        this.tx = this.pinch.mx - (this.pinch.mx - this.tx) * ratio;
        this.ty = this.pinch.my - (this.pinch.my - this.ty) * ratio;
        this.k = k;
        this.apply();
      } else if (this.drag) {
        const dx = e.clientX - this.drag.x;
        const dy = e.clientY - this.drag.y;
        if (Math.hypot(dx, dy) > 4) this.drag.moved = true;
        if (this.drag.moved) {
          this.tx = this.drag.tx + dx;
          this.ty = this.drag.ty + dy;
          this.apply();
        }
      }
    });
    const up = (e: PointerEvent): void => {
      this.pointers.delete(e.pointerId);
      if (this.pointers.size < 2) this.pinch = null;
      if (this.pointers.size === 0) {
        const d = this.drag;
        this.drag = null;
        if (!d || d.moved || e.type !== 'pointerup') return;
        if (d.node === null) {
          this.events.onClear();
          return;
        }
        const now = performance.now();
        if (this.lastTap && this.lastTap.id === d.node && now - this.lastTap.t < 350) {
          this.lastTap = null;
          this.events.onOpen(d.node);
        } else {
          this.lastTap = { id: d.node, t: now };
          this.events.onSelect(d.node, e.shiftKey || e.metaKey || e.ctrlKey);
        }
      }
    };
    svg.addEventListener('pointerup', up);
    svg.addEventListener('pointercancel', up);
    svg.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault();
        const r = this.host.getBoundingClientRect();
        const f = Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015));
        this.zoomBy(f, e.clientX - r.left, e.clientY - r.top);
      },
      { passive: false },
    );
    if (!reducedMotion()) svg.style.transition = 'background .2s';
  }
}

const FONT = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
const MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';

/** y on the cubic `M x1,y1 C mx,y1 mx,y2 x2,y2` at parameter t (its x and y are independent). */
function cubicY(y1: number, y2: number, t: number): number {
  const u = 1 - t;
  return u * u * u * y1 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t * y2;
}

function ends(a: Rect, b: Rect): [number, number, number, number] {
  if (b.x + b.w <= a.x + 1) return [a.x, a.y + a.h / 2, b.x + b.w, b.y + b.h / 2];
  if (a.x + a.w <= b.x + 1) return [a.x + a.w, a.y + a.h / 2, b.x, b.y + b.h / 2];
  // overlapping columns: top to bottom
  return a.y > b.y ? [a.x + a.w / 2, a.y, b.x + b.w / 2, b.y + b.h] : [a.x + a.w / 2, a.y + a.h, b.x + b.w / 2, b.y];
}
