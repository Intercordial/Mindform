// The right panel: the full signature of what is selected (an instance: provides / requires -> bound to,
// bound into, actions with params, streams, tunables with their genome values, instructions; a functor; an
// interface; a service), or the mind's overview with the scenario's problems.
import { h, fmt } from './dom.ts';
import type { Analysis, BindingEntry, Bound } from './engine.ts';
import type { FunctorEntry, Instance, MindReport, Report } from './report.ts';
import { interfaces, type IfaceInfo, orphan } from './typesview.ts';

export interface DetailContext {
  report: Report;
  mind: MindReport;
  analysis: Analysis;
  /** colour of a kind, for the pills */
  color: (kind: string) => string;
  select: (id: string) => void;
}

const pill = (kind: string, color: string, text = kind): HTMLElement => h('span', { class: 'kind-pill', style: `--c:${color}` }, text);
const section = (title: string, ...body: (Node | string | null)[]): HTMLElement => h('section', { class: 'detail-section' }, h('h3', {}, title), ...body);
const row = (k: string, v: Node | string): HTMLElement => h('div', { class: 'kv' }, h('span', { class: 'k' }, k), h('span', { class: 'v' }, v));
const reqMark = (r: { name: string; version: number; many?: boolean; optional?: boolean }): string => `${r.name} v${r.version}${r.many ? ' *' : r.optional ? ' ?' : ''}`;

function boundText(to: Bound): string {
  if (to === null) return 'none';
  if (Array.isArray(to)) return to.length ? to.join(', ') : '[] (nobody)';
  return to;
}

function link(ctx: DetailContext, id: string, label = id): HTMLElement {
  return h('a', { href: '#', class: 'ref', onclick: (e: Event) => { e.preventDefault(); ctx.select(id); } }, label);
}

export function instanceDetail(ctx: DetailContext, name: string): HTMLElement {
  const m = ctx.mind;
  const inst: Instance | undefined = m.instances.find((i) => i.name === name);
  const member = ctx.analysis.members.find((x) => x.name === name);
  const functorId = member?.functor ?? inst?.functor ?? null;
  const functor = ctx.report.catalog.find((f) => f.id === functorId);
  const kind = member?.kind ?? inst?.kind ?? 'env';
  const out = h('div', { class: 'detail' });
  out.append(h('h2', { class: 'detail-title' }, h('code', {}, name), ' ', pill(kind, ctx.color(kind))));
  if (!member) {
    out.append(h('p', { class: 'muted' }, 'Planned, but not a member in this run: its functor yielded nothing (for example the Xirang environments without a deployment).'));
  }
  const order = ctx.analysis.order.indexOf(name);
  out.append(
    section(
      'identity',
      row('functor', functor ? link(ctx, `functor:${functor.id}`, functor.id) : functorId ?? '—'),
      row('class', h('code', {}, inst?.cls ?? functor?.cls ?? '—')),
      row('version', String(inst?.version ?? 1)),
      order >= 0 ? row('start order', `${order + 1} / ${ctx.analysis.order.length}`) : null,
      functor?.origin && functor.origin !== 'builtin' ? row('origin', functor.package ? `package ${functor.package}` : functor.origin) : null,
      inst && !member ? row('status', 'scenario removed it') : null,
    ),
  );
  const provides = member?.provides ?? inst?.provides ?? [];
  out.append(
    section(
      'provides',
      ...(provides.length
        ? provides.map((p) => h('div', { class: 'line' }, h('code', {}, `${p.name} v${p.version}`), p.protocol ? h('span', { class: 'muted small' }, ` ${p.protocol}`) : null))
        : [h('div', { class: 'muted' }, 'nothing')]),
    ),
  );
  const bindings = ctx.analysis.bindings.filter((b) => b.instance === name);
  const requires = member?.requires ?? inst?.requires ?? [];
  out.append(
    section(
      'requires → bound to',
      ...(requires.length
        ? requires.map((r) => {
            const b: BindingEntry | undefined = bindings.find((x) => x.interface === r.name);
            const targets = b && b.to !== null ? (Array.isArray(b.to) ? b.to : [b.to]) : [];
            return h(
              'div',
              { class: `line${b?.problem ? ' bad' : ''}` },
              h('code', {}, reqMark(r)),
              ' → ',
              ...(targets.length ? targets.flatMap((t, i) => [i ? ', ' : '', link(ctx, t)]) : [h('span', { class: b?.problem ? 'bad' : 'muted' }, b?.problem ? b.problem.message : boundText(b?.to ?? null))]),
              b && !b.problem && Array.isArray(b.to) ? h('span', { class: 'muted' }, ` (${b.to.length})`) : null,
            );
          })
        : [h('div', { class: 'muted' }, 'nothing')]),
    ),
  );
  const into = ctx.analysis.bindings.filter((b) => (Array.isArray(b.to) ? b.to.includes(name) : b.to === name));
  if (into.length) out.append(section('bound into', ...into.map((b) => h('div', { class: 'line' }, link(ctx, b.instance), h('code', {}, `.${b.interface}`)))));
  if (inst?.tunables.length) {
    const table = h('table', { class: 'grid' }, h('thead', {}, h('tr', {}, h('th', {}, 'name'), h('th', {}, 'default'), h('th', {}, 'range'), h('th', {}, 'now'))));
    const body = h('tbody');
    for (const t of inst.tunables) {
      const key = `${t.env}.${t.name}`;
      const now = m.genome.tunables[key];
      body.append(h('tr', {}, h('td', {}, h('code', {}, t.name), h('div', { class: 'small muted' }, t.description)), h('td', {}, String(t.default)), h('td', {}, `${t.minimum} – ${t.maximum}`), h('td', { class: now !== undefined ? 'strong' : 'muted' }, now !== undefined ? String(now) : 'default')));
    }
    table.append(body);
    out.append(section(`tunables (${inst.tunables.length})`, table));
  }
  if (inst?.actions.length) {
    out.append(
      section(
        `actions (${inst.actions.length})`,
        ...inst.actions.map((a) => {
          const props = a.params && typeof a.params.properties === 'object' && a.params.properties ? Object.keys(a.params.properties as object) : [];
          const req = new Set(Array.isArray(a.params.required) ? (a.params.required as string[]) : []);
          const sig = h('span', {}, h('code', {}, `${name}.${a.name}`), '(', ...props.flatMap((p, i) => [i ? ', ' : '', h('span', { class: req.has(p) ? '' : 'muted' }, req.has(p) ? p : `${p}?`)]), ')');
          return h('details', {}, h('summary', {}, sig, a.confirm ? h('span', { class: 'chip' }, 'confirm') : null), h('p', {}, a.description), h('pre', {}, JSON.stringify(a.params, null, 1)));
        }),
      ),
    );
  }
  if (inst?.streams.length) {
    const table = h('table', { class: 'grid' }, h('thead', {}, h('tr', {}, h('th', {}, 'stream'), h('th', {}, 'modality'), h('th', {}, 'overflow'), h('th', {}, 'wake'))));
    const body = h('tbody');
    for (const st of inst.streams) {
      body.append(h('tr', {}, h('td', {}, h('code', {}, st.name), st.interactive ? h('span', { class: 'chip' }, 'interactive') : null, h('div', { class: 'small muted' }, st.description)), h('td', {}, st.modality), h('td', {}, st.overflow), h('td', {}, st.wake ? 'yes' : 'no')));
    }
    table.append(body);
    out.append(section(`streams (${inst.streams.length})`, table));
  }
  if (inst?.instructions) out.append(section('instructions', h('pre', { class: 'wrap' }, inst.instructions)));
  return out;
}

export function functorDetail(ctx: DetailContext, id: string): HTMLElement {
  const f: FunctorEntry | undefined = ctx.report.catalog.find((x) => x.id === id);
  const out = h('div', { class: 'detail' });
  if (!f) return out;
  const instances = Object.values(ctx.report.minds).flatMap((m) => Object.entries(m.plan).filter(([, fid]) => fid === id).map(([n]) => `${m.name}/${n}`));
  out.append(h('h2', { class: 'detail-title' }, h('code', {}, f.id), ' ', pill(f.kind, ctx.color(f.kind), `${f.kind} functor`)));
  out.append(
    section(
      'type',
      h('div', { class: 'line type' }, '(', ...f.requires.flatMap((r, i) => [i ? ', ' : '', link(ctx, `iface:${r.name}`, reqMark(r))]), ') → (', ...f.provides.flatMap((p, i) => [i ? ', ' : '', link(ctx, `iface:${p.name}`, `${p.name} v${p.version}`)]), ')'),
      row('class', h('code', {}, f.cls)),
      row('origin', f.package ? `package ${f.package}` : f.origin),
      row('config keys', f.config.length ? h('span', {}, ...f.config.map((c) => h('code', { class: 'sp' }, c))) : h('span', { class: 'muted' }, 'none')),
      row('instances', instances.length ? h('span', {}, ...instances.map((n) => h('code', { class: 'sp' }, n))) : h('span', { class: 'muted' }, 'none')),
    ),
  );
  return out;
}

export function interfaceDetail(ctx: DetailContext, name: string): HTMLElement {
  const i: IfaceInfo | undefined = interfaces(ctx.report.catalog).get(name);
  const out = h('div', { class: 'detail' });
  if (!i) return out;
  const o = orphan(i);
  out.append(h('h2', { class: 'detail-title' }, h('code', {}, `${i.name} v${i.versions.join('/')}`), ' ', pill('interface', ctx.color('interface'))));
  out.append(
    section(
      'interface',
      row('protocol', i.protocol ? h('code', {}, i.protocol) : h('span', { class: 'muted' }, 'none (nominal: name + major version)')),
      row('provided by', i.providers.length ? h('span', {}, ...i.providers.flatMap((p, k) => [k ? ', ' : '', link(ctx, `functor:${p}`, p)])) : h('span', { class: 'bad' }, 'no functor')),
      row('required by', i.requirers.length ? h('span', {}, ...i.requirers.flatMap((p, k) => [k ? ', ' : '', link(ctx, `functor:${p}`, p)])) : h('span', { class: 'muted' }, 'no functor')),
      o ? row('note', o === 'unprovided' ? 'nothing provides it: a plan that requires it cannot compose' : o === 'unused' ? 'nothing requires it' : 'several functors provide it: a plan with more than one of them needs an explicit bind') : null,
    ),
  );
  return out;
}

export function serviceDetail(ctx: DetailContext, name: string): HTMLElement {
  return h('div', { class: 'detail' }, h('h2', { class: 'detail-title' }, h('code', {}, name), ' ', pill('service', ctx.color('service'))), h('p', {}, 'A service of the house outside any mind: a constant in the functors’ arguments, not a module (the Xirang deployment, the message relay, the owner’s chat frontends, the heartbeat override).'));
}

export function overview(ctx: DetailContext, problems: Analysis['problems']): HTMLElement {
  const m = ctx.mind;
  const g = m.genome;
  const out = h('div', { class: 'detail' });
  out.append(h('h2', { class: 'detail-title' }, m.name));
  out.append(
    section(
      'composition',
      row('members', String(ctx.analysis.members.length)),
      row('bindings', String(ctx.analysis.bindings.length)),
      row('absent', m.absent.length ? m.absent.join(', ') : 'none'),
      row('services', m.services.length ? m.services.join(', ') : 'none'),
      row('functors', String(ctx.report.catalog.length)),
    ),
  );
  out.append(
    section(
      `genome v${g.version}`,
      row('codec', g.codec),
      row('envs added', g.envs_added.length ? g.envs_added.join(', ') : 'none'),
      row('envs removed', g.envs_removed.length ? g.envs_removed.join(', ') : 'none'),
      row('tunables', Object.keys(g.tunables).length ? h('span', {}, ...Object.entries(g.tunables).map(([k, v]) => h('code', { class: 'sp' }, `${k}=${fmt(v)}`))) : h('span', { class: 'muted' }, 'defaults')),
      row('reason', g.reason || '—'),
      m.genomes.length ? row('history', `${m.genomes.length} version${m.genomes.length > 1 ? 's' : ''} (Diff tab)`) : null,
    ),
  );
  if (problems.length) out.append(section(`problems (${problems.length})`, ...problems.map((p) => h('div', { class: 'line bad' }, h('span', { class: 'chip chip-bad' }, p.kind), ' ', p.message))));
  else out.append(section('check', h('div', { class: 'line ok' }, 'the plan composes: no missing, ambiguous or wrong-version requirement, no cycle, no reserved name taken')));
  out.append(h('p', { class: 'muted small' }, 'Click an instance for its signature; shift-click adds to the selection; double-click opens this panel.'));
  return out;
}
