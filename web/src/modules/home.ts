// The home view (docs/design/M11.md §10.3): one card per mind (design version and pending, members,
// source, the report's change counter), the packages, a summary of the catalog, the site's sources and the
// API docs link. The models are pure (tested); `homeView` puts them in the DOM through dom.ts.
import { h } from './dom.ts';
import type { Report } from './report.ts';

export interface MindCard {
  name: string;
  version: number;
  pending: number | null;
  codec: string;
  members: number;
  absent: number;
  source: 'home' | 'house' | null;
  reason: string;
  seq: number | null;
}

export interface CatalogSummary {
  total: number;
  byKind: [string, number][]; // sorted by count desc, then name
  byOrigin: [string, number][]; // builtin, package <id>, instance (typed from the report)
}

export interface SourceLine {
  name: 'home' | 'house';
  where: string;
  ok: boolean;
  note: string;
}

export function mindCards(report: Report): MindCard[] {
  return Object.keys(report.minds)
    .sort()
    .map((name) => {
      const m = report.minds[name];
      return {
        name,
        version: m.definition.version,
        pending: m.definition.pending,
        codec: m.definition.codec,
        members: m.instances.length,
        absent: m.absent.length,
        source: m.source,
        reason: m.definition.reason,
        seq: report.seq,
      };
    });
}

export function catalogSummary(report: Report): CatalogSummary {
  const kinds = new Map<string, number>();
  const origins = new Map<string, number>();
  for (const f of report.catalog) {
    kinds.set(f.kind, (kinds.get(f.kind) ?? 0) + 1);
    const o = f.origin === 'package' && f.package ? `package ${f.package}` : f.origin;
    origins.set(o, (origins.get(o) ?? 0) + 1);
  }
  const byCount = (a: [string, number], b: [string, number]): number => b[1] - a[1] || (a[0] < b[0] ? -1 : 1);
  return { total: report.catalog.length, byKind: [...kinds.entries()].sort(byCount), byOrigin: [...origins.entries()].sort(byCount) };
}

export function sourceLines(report: Report): SourceLine[] {
  const out: SourceLine[] = [];
  const s = report.sources;
  if (!s) return out;
  if (s.home) out.push({ name: 'home', where: s.home.minds_dir, ok: s.home.ok, note: s.home.ok ? 'watched' : 'not readable' });
  if (s.house) out.push({ name: 'house', where: s.house.url, ok: s.house.ok, note: s.house.ok ? 'connected' : s.house.error || 'unreachable' });
  return out;
}

export interface HomeContext {
  report: Report;
  hrefOf(mind: string): string; // the link of a mind's page
  open: ((mind: string) => void) | null; // in-page navigation; null when the link must load another page
  docsHref: string | null; // `/api/docs` when served
}

export function homeView(ctx: HomeContext): HTMLElement {
  const { report } = ctx;
  const cards = mindCards(report);
  const wrap = h('div', { class: 'table-view home' });
  wrap.append(h('h2', { class: 'view-title' }, 'Minds'));
  if (!cards.length) wrap.append(h('p', { class: 'muted' }, 'The report holds no mind.'));
  const grid = h('div', { class: 'cards-grid' });
  for (const c of cards) {
    const a = h(
      'a',
      {
        class: 'mind-card',
        href: ctx.hrefOf(c.name),
        onclick: (e: Event) => {
          if (!ctx.open || (e as MouseEvent).metaKey || (e as MouseEvent).ctrlKey || (e as MouseEvent).shiftKey) return;
          e.preventDefault();
          ctx.open(c.name);
        },
      },
      h('div', { class: 'mind-card-head' }, h('span', { class: 'mind-name' }, c.name), c.source ? h('span', { class: `badge ${c.source}` }, c.source) : null),
      h('div', { class: 'mind-card-line' }, h('span', { class: 'k' }, 'design'), h('span', {}, `v${c.version}`, c.pending !== null ? h('span', { class: 'chip chip-pending', title: 'committed, in effect from the next wake' }, `pending v${c.pending}`) : null)),
      h('div', { class: 'mind-card-line' }, h('span', { class: 'k' }, 'members'), h('span', {}, `${c.members}${c.absent ? ` (${c.absent} planned, absent)` : ''}`)),
      h('div', { class: 'mind-card-line' }, h('span', { class: 'k' }, 'codec'), h('span', {}, c.codec)),
      c.reason ? h('div', { class: 'mind-card-line' }, h('span', { class: 'k' }, 'reason'), h('span', { class: 'ellipsis-2', title: c.reason }, c.reason)) : null,
      c.seq !== null ? h('div', { class: 'mind-card-line muted small' }, h('span', { class: 'k' }, 'last change'), h('span', {}, `report #${c.seq}`)) : null,
    );
    grid.append(a);
  }
  wrap.append(grid);
  // packages
  wrap.append(h('h3', {}, `Packages (${report.packages.length})`));
  if (!report.packages.length) wrap.append(h('p', { class: 'muted small' }, 'No module packages are installed: every functor is built in.'));
  else {
    const table = h('table', { class: 'grid' }, h('thead', {}, h('tr', {}, ...['id', 'version', 'kind', 'origin', 'capabilities', 'status'].map((c) => h('th', {}, c)))));
    const body = h('tbody');
    for (const p of [...report.packages].sort((a, b) => (a.id < b.id ? -1 : 1))) {
      const over = p.capabilities.filter((c) => !p.allowed.includes(c));
      body.append(
        h('tr', { class: over.length ? 'warn' : '' },
          h('td', {}, h('code', {}, p.id)), h('td', {}, p.version), h('td', {}, p.kind), h('td', {}, p.origin),
          h('td', {}, ...p.capabilities.map((c) => h('span', { class: `chip${p.allowed.includes(c) ? '' : ' chip-bad'}` }, c))),
          h('td', {}, over.length ? `refused: needs ${over.join(', ')}` : p.status || 'loaded')),
      );
    }
    table.append(body);
    wrap.append(table);
  }
  // catalog
  const cs = catalogSummary(report);
  wrap.append(h('h3', {}, `Catalog (${cs.total} functors)`));
  wrap.append(
    h('div', { class: 'summary-row' }, h('span', { class: 'k' }, 'by kind'), ...cs.byKind.map(([k, n]) => h('span', { class: 'chip' }, `${k} `, h('strong', {}, String(n))))),
    h('div', { class: 'summary-row' }, h('span', { class: 'k' }, 'by origin'), ...cs.byOrigin.map(([k, n]) => h('span', { class: 'chip' }, `${k} `, h('strong', {}, String(n))))),
  );
  if (report.services.length) wrap.append(h('div', { class: 'summary-row' }, h('span', { class: 'k' }, 'services'), ...report.services.map((s) => h('code', { class: 'sp' }, s))));
  // sources
  const lines = sourceLines(report);
  wrap.append(h('h3', {}, 'Sources'));
  if (!lines.length) wrap.append(h('p', { class: 'muted small' }, report.seq === null ? 'A report loaded as a file: no live source.' : 'No source information.'));
  else {
    const table = h('table', { class: 'grid sources' }, h('thead', {}, h('tr', {}, h('th', {}, 'source'), h('th', {}, 'where'), h('th', {}, 'state'))));
    const body = h('tbody');
    for (const l of lines) body.append(h('tr', {}, h('td', {}, h('span', { class: `badge ${l.name}` }, l.name)), h('td', {}, h('code', {}, l.where)), h('td', { class: l.ok ? 'ok' : 'bad' }, h('span', { class: `dot-state ${l.ok ? 'ok' : 'bad'}` }), ' ', l.note)));
    table.append(body);
    wrap.append(table);
  }
  if (ctx.docsHref) wrap.append(h('p', { class: 'muted small' }, 'For agents: ', h('a', { class: 'ref', href: ctx.docsHref }, '/api/docs'), ' describes the JSON and the check endpoint; the report itself is ', h('a', { class: 'ref', href: '/modules.json' }, '/modules.json'), '.'));
  return wrap;
}
