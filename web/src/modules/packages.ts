// The Packages view: a table from report.packages (v2), and the catalog's origins.
import { h } from './dom.ts';
import type { Report } from './report.ts';

export function packagesView(report: Report): HTMLElement {
  const wrap = h('div', { class: 'table-view' });
  wrap.append(h('h2', { class: 'view-title' }, 'Packages'));
  if (!report.packages.length) {
    wrap.append(
      h('p', { class: 'muted' }, report.schema >= 2 ? 'No module packages are installed: every functor is built in.' : 'A v1 report carries no package information; every functor is built in.'),
    );
  } else {
    const head = ['id', 'version', 'kind', 'origin', 'entry', 'author', 'licence', 'capabilities', 'allowed', 'host', 'status'];
    const table = h('table', { class: 'grid' }, h('thead', {}, h('tr', {}, ...head.map((c) => h('th', {}, c)))));
    const body = h('tbody');
    for (const p of [...report.packages].sort((a, b) => (a.id < b.id ? -1 : 1))) {
      const over = p.capabilities.filter((c) => !p.allowed.includes(c));
      body.append(
        h(
          'tr',
          { class: over.length ? 'warn' : '' },
          h('td', {}, h('code', {}, p.id)),
          h('td', {}, p.version),
          h('td', {}, p.kind),
          h('td', {}, p.origin),
          h('td', {}, h('code', {}, p.entry)),
          h('td', { class: 'ellipsis', title: p.author }, p.author),
          h('td', {}, p.licence),
          h('td', {}, ...p.capabilities.map((c) => h('span', { class: `chip${p.allowed.includes(c) ? '' : ' chip-bad'}` }, c))),
          h('td', {}, ...p.allowed.map((c) => h('span', { class: 'chip' }, c))),
          h('td', {}, p.host.out_of_process ? 'out of process' : 'in process'),
          h('td', {}, over.length ? `refused: needs ${over.join(', ')}` : p.status || 'loaded'),
        ),
      );
      if (p.description) body.append(h('tr', { class: 'desc' }, h('td', { colspan: String(head.length) }, p.description)));
    }
    table.append(body);
    wrap.append(table);
  }
  const origins = new Map<string, string[]>();
  for (const f of report.catalog) {
    const key = f.origin === 'package' && f.package ? `package ${f.package}` : f.origin;
    origins.set(key, [...(origins.get(key) ?? []), f.id]);
  }
  wrap.append(h('h3', {}, 'Catalog origins'));
  const ol = h('table', { class: 'grid' }, h('thead', {}, h('tr', {}, h('th', {}, 'origin'), h('th', {}, 'functors'))));
  const ob = h('tbody');
  for (const [k, ids] of [...origins.entries()].sort(([a], [b]) => (a < b ? -1 : 1))) {
    ob.append(h('tr', {}, h('td', {}, k), h('td', {}, ...ids.sort().map((id) => h('code', { class: 'sp' }, id)))));
  }
  ol.append(ob);
  wrap.append(ol);
  return wrap;
}
