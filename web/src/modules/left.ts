// The left panel: the minds, the scenario editor (toggle, add, remove, bind, change functor), the layers
// tree of the board, the scenario's diff against the base; in the Diff view, the two plan pickers and the
// list of changes.
import { h, replace } from './dom.ts';
import type { PlanChoice, PlanRef } from './diff.ts';
import type { Analysis, Plan, PlanDiff } from './engine.ts';
import type { FunctorEntry, MindReport, Report } from './report.ts';
import { isEmpty, type Scenario } from './scenario.ts';
import type { Actions, AppState } from './state.ts';

export interface LeftContext {
  st: AppState;
  actions: Actions;
  report: Report;
  mind: MindReport;
  analysis: Analysis;
  scenario: Scenario;
  diff: PlanDiff;
  absent: Plan;
  layers: { title: string; ids: string[] }[];
  color: (kind: string) => string;
  diffChoices: PlanChoice[];
  diffResult: { a: PlanRef; b: PlanRef; diff: PlanDiff } | null;
}

const section = (title: string, ...body: (Node | string | null | false)[]): HTMLElement => h('section', { class: 'left-section' }, h('h3', {}, title), ...body);

export function renderLeft(el: HTMLElement, ctx: LeftContext): void {
  const parts: HTMLElement[] = [mindsSection(ctx)];
  if (ctx.st.view === 'diff') parts.push(diffSection(ctx));
  else if (ctx.st.view === 'packages') parts.push(section('packages', h('p', { class: 'muted small' }, 'Where every functor comes from, and what each package declares against what the operator allowed.')));
  else if (ctx.st.view === 'types') parts.push(treeSection(ctx, 'layers (types)'));
  else parts.push(scenarioSection(ctx), treeSection(ctx, 'layers'));
  replace(el, ...parts);
}

function mindsSection(ctx: LeftContext): HTMLElement {
  const names = Object.keys(ctx.report.minds).sort();
  return section(
    'minds',
    h(
      'ul',
      { class: 'minds-list' },
      ...names.map((n) => {
        const m = ctx.report.minds[n];
        const sc = ctx.st.scenarios[n];
        return h(
          'li',
          { class: n === ctx.st.mind ? 'current' : '' },
          h('button', { type: 'button', class: 'linkbtn', 'aria-current': String(n === ctx.st.mind), onclick: () => ctx.actions.setMind(n) }, h('strong', {}, n)),
          h('span', { class: 'muted small' }, ` ${m.instances.length} members · design v${m.definition.version} · ${m.definition.codec}`),
          sc && !isEmpty(sc) ? h('span', { class: 'chip' }, 'scenario') : null,
        );
      }),
    ),
    ctx.report.services.length ? h('p', { class: 'muted small' }, `services: ${ctx.report.services.join(', ')}`) : null,
  );
}

function scenarioSection(ctx: LeftContext): HTMLElement {
  const { mind, scenario, actions, analysis, absent } = ctx;
  const edit = (fn: (sc: Scenario) => void): void => actions.editScenario(mind.name, fn);
  const functors = [...ctx.report.catalog].sort((a, b) => (a.kind < b.kind ? -1 : a.kind > b.kind ? 1 : a.id < b.id ? -1 : 1));
  const members = analysis.members;
  // add an instance of a functor
  const fsel = h('select', { 'aria-label': 'functor' }, ...functors.map((f) => h('option', { value: f.id }, `${f.id} (${f.kind})`)));
  const nameIn = h('input', { type: 'text', placeholder: 'instance name', 'aria-label': 'instance name', size: '14' });
  fsel.addEventListener('change', () => {
    if (!nameIn.value) nameIn.placeholder = fsel.value;
  });
  const add = (): void => {
    const name = (nameIn.value || fsel.value).trim();
    if (!name) return;
    edit((sc) => {
      sc.added[name] = fsel.value;
      sc.removed = sc.removed.filter((n) => n !== name);
    });
  };
  nameIn.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') add();
  });
  const absentNames = Object.keys(absent).filter((n) => !members.some((m) => m.name === n));
  const problems = analysis.problems;
  const d = ctx.diff;
  const empty = isEmpty(scenario);
  return section(
    'scenario (what-if)',
    h('p', { class: 'muted small' }, 'Edit the plan here; the engine re-runs the static check on every change. Unmet requirements show as red stubs on the board. Nothing is written back.'),
    h('div', { class: 'add-row' }, fsel, nameIn, h('button', { type: 'button', class: 'btn', onclick: add }, 'add')),
    absentNames.length
      ? h('div', { class: 'absent' }, h('span', { class: 'muted small' }, 'planned, absent in this run: '),
          ...absentNames.map((n) => h('label', { class: 'check', title: absent[n] ? `switch ${n} on (functor ${absent[n]})` : `the functor of ${n} is not in the catalog` },
            h('input', { type: 'checkbox', disabled: !absent[n], checked: scenario.toggled[n] === true, onchange: (e: Event) => edit((sc) => { if ((e.target as HTMLInputElement).checked) sc.toggled[n] = true; else delete sc.toggled[n]; }) }), h('code', {}, n))))
      : null,
    h(
      'div',
      { class: 'diff-list' },
      empty ? h('span', { class: 'muted small' }, 'no edits: the board shows the composition as reported') : null,
      ...d.added.map((n) => h('div', { class: 'dl added' }, '+ ', h('code', {}, n), h('span', { class: 'muted small' }, ` (${ctx.analysis.members.find((m) => m.name === n)?.functor ?? ''})`))),
      ...d.removed.map((n) => h('div', { class: 'dl removed' }, '− ', h('code', {}, n))),
      ...d.replaced.map((r) => h('div', { class: 'dl replaced' }, '↻ ', h('code', {}, r.name), h('span', { class: 'muted small' }, ` ${r.from} → ${r.to}`))),
      ...d.rebound.map((r) => h('div', { class: 'dl rebound' }, '⇄ ', h('code', {}, `${r.instance}.${r.interface}`), h('span', { class: 'muted small' }, ` ${fmtBound(r.from)} → ${fmtBound(r.to)}`))),
    ),
    problems.length
      ? h('div', { class: 'problems' }, ...problems.map((p) => h('div', { class: 'dl bad' }, h('span', { class: 'chip chip-bad' }, p.kind), ' ', p.message)))
      : h('div', { class: 'dl ok small' }, empty ? '' : 'the scenario composes'),
    empty ? null : h('button', { type: 'button', class: 'btn', onclick: () => actions.resetScenario(mind.name) }, 'reset scenario'),
  );
}

function fmtBound(b: string | string[] | null): string {
  return b === null ? 'none' : Array.isArray(b) ? `[${b.join(', ')}]` : b;
}

function treeSection(ctx: LeftContext, title: string): HTMLElement {
  const { st, actions } = ctx;
  const isInstances = st.view === 'instances';
  return section(
    title,
    h(
      'div',
      { class: 'tree' },
      ...ctx.layers.map((layer) =>
        h(
          'details',
          { open: true },
          h('summary', {}, layer.title, h('span', { class: 'muted small' }, ` ${layer.ids.length}`)),
          ...layer.ids.map((id) => (isInstances ? instanceRow(ctx, id) : plainRow(ctx, id))),
        ),
      ),
      ...(isInstances ? [] : []),
    ),
    isInstances && ctx.layers.length === 0 ? h('p', { class: 'muted small' }, 'nothing to show') : null,
    h('p', { class: 'muted small' }, actions ? 'click a name to select it on the board' : ''),
  );
}

function plainRow(ctx: LeftContext, id: string): HTMLElement {
  const selected = ctx.st.selected.includes(id);
  const label = id.replace(/^(functor|iface|service):/, '');
  const kind = id.startsWith('iface:') ? 'interface' : id.startsWith('service:') ? 'service' : ctx.report.catalog.find((f) => f.id === label)?.kind ?? 'module';
  return h(
    'div',
    { class: `row${selected ? ' selected' : ''}` },
    h('span', { class: 'dot', style: `--c:${ctx.color(kind)}` }),
    h('button', { type: 'button', class: 'linkbtn mono', onclick: (e: Event) => ctx.actions.select(id, (e as MouseEvent).shiftKey) }, label),
  );
}

function instanceRow(ctx: LeftContext, id: string): HTMLElement {
  const { scenario, actions, analysis, mind } = ctx;
  const edit = (fn: (sc: Scenario) => void): void => actions.editScenario(mind.name, fn);
  const member = analysis.members.find((m) => m.name === id);
  const selected = ctx.st.selected.includes(id);
  const isService = id.startsWith('service:');
  const ghost = !member && !isService;
  const base = mind.instances.some((i) => i.name === id);
  const addedHere = id in scenario.added;
  const kind = member ? colour(member.kind, id, member.functor) : isService ? 'service' : 'env';
  const toggle = isService
    ? null
    : h('input', {
        type: 'checkbox',
        'aria-label': `${id} in the plan`,
        checked: Boolean(member),
        disabled: ghost && !ctx.absent[id],
        onchange: (e: Event) => {
          const on = (e.target as HTMLInputElement).checked;
          edit((sc) => {
            if (addedHere && !on) delete sc.added[id];
            else if (base) {
              if (on) delete sc.toggled[id];
              else sc.toggled[id] = false;
            } else if (on) sc.toggled[id] = true;
            else delete sc.toggled[id];
          });
        },
      });
  const row = h(
    'div',
    { class: `row${selected ? ' selected' : ''}${ghost ? ' ghost' : ''}` },
    toggle,
    h('span', { class: 'dot', style: `--c:${ctx.color(kind)}` }),
    h('button', { type: 'button', class: 'linkbtn mono', onclick: (e: Event) => actions.select(id, (e as MouseEvent).shiftKey) }, id.replace(/^service:/, '')),
    member?.functor && member.functor !== id ? h('span', { class: 'muted small' }, ` ${member.functor}`) : null,
    member && member.requires.length ? h('button', { type: 'button', class: 'x small', title: 'edit bindings and functor', 'aria-expanded': 'false', onclick: (e: Event) => { const ed = row.querySelector('.editor'); ed?.classList.toggle('hidden'); (e.target as HTMLElement).setAttribute('aria-expanded', String(!ed?.classList.contains('hidden'))); } }, '⚙') : member ? h('button', { type: 'button', class: 'x small', title: 'change functor', onclick: (e: Event) => { const ed = row.querySelector('.editor'); ed?.classList.toggle('hidden'); (e.target as HTMLElement).setAttribute('aria-expanded', String(!ed?.classList.contains('hidden'))); } }, '⚙') : null,
  );
  if (member) row.append(editor(ctx, id, member.kind, member.functor, member.requires));
  return row;
}

function editor(ctx: LeftContext, id: string, kind: string, functor: string | null, requires: Analysis['members'][number]['requires']): HTMLElement {
  const { scenario, actions, analysis, mind } = ctx;
  const edit = (fn: (sc: Scenario) => void): void => actions.editScenario(mind.name, fn);
  const sameKind: FunctorEntry[] = ctx.report.catalog.filter((f) => f.kind === kind).sort((a, b) => (a.id < b.id ? -1 : 1));
  const fsel = h('select', { 'aria-label': `functor of ${id}` }, ...sameKind.map((f) => h('option', { value: f.id, selected: f.id === functor }, f.id)));
  fsel.addEventListener('change', () => edit((sc) => { if (id in sc.added) sc.added[id] = fsel.value; else sc.functors[id] = fsel.value; }));
  const rows: HTMLElement[] = [h('div', { class: 'ed-row' }, h('span', { class: 'k' }, 'functor'), fsel)];
  for (const r of requires) {
    const key = `${id}.${r.name}`;
    const providers = analysis.members.filter((m) => m.name !== id && m.provides.some((p) => p.name === r.name)).map((m) => m.name).sort();
    const explicit = scenario.binds[key] !== undefined ? scenario.binds[key] : mind.binds[key];
    const sel = h('select', { 'aria-label': `bind ${key}`, disabled: r.many === true }, h('option', { value: '' }, r.many ? 'all providers (many)' : 'auto (unique provider)'), ...providers.map((p) => h('option', { value: p, selected: p === explicit }, p)));
    sel.addEventListener('change', () => edit((sc) => { sc.binds[key] = sel.value === '' ? null : sel.value; if (sel.value === '' && mind.binds[key] === undefined) delete sc.binds[key]; }));
    rows.push(h('div', { class: 'ed-row' }, h('span', { class: 'k' }, h('code', {}, `${r.name}${r.many ? '*' : r.optional ? '?' : ''}`)), sel));
  }
  return h('div', { class: 'editor hidden' }, ...rows);
}

function colour(kind: string, name: string, functor: string | null): string {
  const inter = new Set(['world', 'voice', 'glance', 'watch', 'xirang']);
  return kind === 'env' && (inter.has(name) || (functor !== null && inter.has(functor))) ? 'interaction' : kind;
}

function diffSection(ctx: LeftContext): HTMLElement {
  const { st, actions, diffChoices, diffResult } = ctx;
  const pick = (label: string, value: string | null, on: (v: string) => void): HTMLElement => {
    const sel = h('select', { 'aria-label': label }, h('option', { value: '' }, '— pick a plan —'), ...diffChoices.map((c) => h('option', { value: c.key, selected: c.key === value }, c.label)));
    sel.addEventListener('change', () => on(sel.value));
    return h('div', { class: 'ed-row' }, h('span', { class: 'k' }, label), sel);
  };
  const d = diffResult?.diff;
  return section(
    'diff',
    h('p', { class: 'muted small' }, 'Two plans, checked by the engine: what B adds, drops, replaces (another functor) or rebinds. Minds, design versions of one mind, or a base against its scenario.'),
    pick('A (base)', st.diffA, (v) => actions.setDiff(v || null, st.diffB)),
    pick('B', st.diffB, (v) => actions.setDiff(st.diffA, v || null)),
    h('button', { type: 'button', class: 'btn', onclick: () => actions.setDiff(st.diffB, st.diffA) }, 'swap'),
    d
      ? h(
          'div',
          { class: 'diff-list' },
          !d.added.length && !d.removed.length && !d.replaced.length && !d.rebound.length ? h('div', { class: 'muted small' }, 'the two plans are the same') : null,
          ...d.added.map((n) => h('div', { class: 'dl added' }, '+ ', h('button', { type: 'button', class: 'linkbtn mono', onclick: () => actions.select(n, false) }, n))),
          ...d.removed.map((n) => h('div', { class: 'dl removed' }, '− ', h('button', { type: 'button', class: 'linkbtn mono', onclick: () => actions.select(n, false) }, n))),
          ...d.replaced.map((r) => h('div', { class: 'dl replaced' }, '↻ ', h('button', { type: 'button', class: 'linkbtn mono', onclick: () => actions.select(r.name, false) }, r.name), h('span', { class: 'muted small' }, ` ${r.from} → ${r.to}`))),
          ...d.rebound.map((r) => h('div', { class: 'dl rebound' }, '⇄ ', h('button', { type: 'button', class: 'linkbtn mono', onclick: () => actions.select(r.instance, false) }, `${r.instance}.${r.interface}`), h('span', { class: 'muted small' }, ` ${fmtBound(r.from)} → ${fmtBound(r.to)}`))),
        )
      : h('p', { class: 'muted small' }, 'pick two plans'),
  );
}
