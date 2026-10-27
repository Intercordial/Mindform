// DOM cards for the selected instances, hung on lead lines, placed so they overlap neither each other nor
// the panels (flip left/right, above/below, then slide down).
import { h, s, clear } from './dom.ts';
import type { Rect } from './layout.ts';
import type { Palette } from './theme.ts';

export interface CardContent {
  id: string;
  name: string;
  kind: string;
  color: string;
  functor: string | null;
  lines: { label: string; value: string; bad?: boolean }[];
}

export class Cards {
  private layer: HTMLDivElement;
  private lines: SVGSVGElement;
  private items: { el: HTMLDivElement; id: string }[] = [];

  constructor(
    private host: HTMLElement,
    private onOpen: (id: string) => void,
  ) {
    this.lines = s('svg', { class: 'leads', 'aria-hidden': 'true' });
    this.layer = h('div', { class: 'cards' });
    host.append(this.lines, this.layer);
  }

  set(contents: CardContent[], palette: Palette): void {
    clear(this.layer);
    this.items = [];
    for (const c of contents) {
      const el = h(
        'div',
        { class: 'card', 'data-id': c.id, style: `--c:${c.color}` },
        h('div', { class: 'card-head' }, h('span', { class: 'card-name' }, c.name), h('span', { class: 'kind-pill' }, c.kind)),
        c.functor && c.functor !== c.name ? h('div', { class: 'card-sub' }, 'functor ', h('code', {}, c.functor)) : null,
        ...c.lines.map((l) => h('div', { class: `card-line${l.bad ? ' bad' : ''}` }, h('span', { class: 'card-k' }, l.label), h('span', { class: 'card-v' }, l.value))),
        h('button', { class: 'card-more', type: 'button', onclick: () => this.onOpen(c.id) }, 'details'),
      );
      this.layer.append(el);
      this.items.push({ el, id: c.id });
    }
    this.lines.style.stroke = palette.accent;
    this.place(() => null, []);
  }

  /** Place every card near its node, avoiding the other cards and the `avoid` rectangles (host coordinates). */
  place(anchor: (id: string) => Rect | null, avoid: Rect[]): void {
    const hostR = this.host.getBoundingClientRect();
    const W = hostR.width;
    const H = hostR.height;
    const taken: Rect[] = [...avoid];
    clear(this.lines);
    this.lines.setAttribute('viewBox', `0 0 ${Math.max(1, W)} ${Math.max(1, H)}`);
    this.lines.setAttribute('width', String(W));
    this.lines.setAttribute('height', String(H));
    for (const it of this.items) {
      const a = anchor(it.id);
      if (!a) {
        it.el.style.display = 'none';
        continue;
      }
      it.el.style.display = '';
      const cw = it.el.offsetWidth;
      const ch = it.el.offsetHeight;
      const gap = 18;
      const candidates: Rect[] = [
        { x: a.x + a.w + gap, y: a.y - ch - 6, w: cw, h: ch },
        { x: a.x - cw - gap, y: a.y - ch - 6, w: cw, h: ch },
        { x: a.x + a.w + gap, y: a.y + a.h + 6, w: cw, h: ch },
        { x: a.x - cw - gap, y: a.y + a.h + 6, w: cw, h: ch },
        { x: a.x + a.w / 2 - cw / 2, y: a.y - ch - gap, w: cw, h: ch },
        { x: a.x + a.w / 2 - cw / 2, y: a.y + a.h + gap, w: cw, h: ch },
      ];
      let best: Rect | null = null;
      let bestScore = Infinity;
      for (const c0 of candidates) {
        for (let shift = 0; shift < 8; shift++) {
          for (const dir of shift ? [1, -1] : [1]) {
            const c = { ...c0, y: c0.y + dir * shift * (ch / 2 + 8) };
            const inside = c.x >= 4 && c.y >= 4 && c.x + c.w <= W - 4 && c.y + c.h <= H - 4;
            const hit = taken.some((t) => overlaps(c, t));
            const score = (inside ? 0 : 1000) + (hit ? 500 : 0) + shift * 10;
            if (score < bestScore) {
              bestScore = score;
              best = c;
            }
            if (score === 0) break;
          }
          if (bestScore === 0) break;
        }
        if (bestScore === 0) break;
      }
      const r = best ?? candidates[0];
      it.el.style.left = `${Math.round(r.x)}px`;
      it.el.style.top = `${Math.round(r.y)}px`;
      taken.push(r);
      // the lead line: from the card's nearest edge midpoint to the node's top centre
      const nx = a.x + a.w / 2;
      const ny = a.y + a.h / 2;
      const cx = Math.max(r.x, Math.min(r.x + r.w, nx));
      const cy = Math.max(r.y, Math.min(r.y + r.h, ny));
      this.lines.append(
        s('line', { x1: cx, y1: cy, x2: nx, y2: ny, 'stroke-width': 1.2, 'stroke-dasharray': '3 3' }),
        s('circle', { cx: nx, cy: ny, r: 2.6, fill: 'currentColor', stroke: 'none' }),
      );
    }
  }
}

function overlaps(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}
