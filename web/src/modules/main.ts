// Mindform Modules: the entry. Loads a report (the site's /modules.json, a same-origin ?src, the file picker,
// pasted text or the embedded <script id="report">), keeps the page state in step with the location
// (route.ts), follows the site's changes over SSE (live.ts), runs the engine on the current plan or scenario,
// lays the graph out, and renders the home view or the board, the cards and the panels.
import './styles.css';
import { Board, type Highlight } from './board.ts';
import { Cards, type CardContent } from './cards.ts';
import { functorDetail, instanceDetail, interfaceDetail, overview, serviceDetail, type DetailContext } from './detail.ts';
import { choices, parseRef, planOf, refLabel, type PlanRef } from './diff.ts';
import { h, replace } from './dom.ts';
import { diffPlans, restsOn, usedBy, type Analysis, type PlanDiff } from './engine.ts';
import { boardSvg, download, sandboxed, svgToPng, type LegendItem } from './export.ts';
import { diffGraph, instanceGraph, type Graph } from './graph.ts';
import { homeView } from './home.ts';
import { renderLeft } from './left.ts';
import { layout, type Layout, type Rect } from './layout.ts';
import { LiveClient, type HomeState, type HouseSource } from './live.ts';
import { packagesView } from './packages.ts';
import { buildChrome, renderLegend, renderMenu, renderTop, showTextBox, type Chrome } from './panels.ts';
import { parseReport, type MindReport } from './report.ts';
import { Router, detectWhere, refFromUrl, refToUrl, routeHref, type RouteState } from './route.ts';
import { absentPlan, basePlan, emptyScenario, isEmpty, runScenario, type Scenario, type ScenarioResult } from './scenario.ts';
import { KIND_ORDER, applyTheme, currentPalette, kindColor, storedTheme, type Palette } from './theme.ts';
import { typesGraph } from './typesview.ts';
import { type Actions, type AppState, type Mode, type Sheet, type View } from './state.ts';

const where = detectWhere(document, location.protocol);
const embeddedReport = document.getElementById('report'); // the artifact and the export carry the report in the page
const mindOnPage = where.exportPage === 'mind' ? embeddedMindName() : null;
const router = new Router(where, mindOnPage);
const route = router.read();
const params = new URLSearchParams(location.search);
const st: AppState = {
  report: null,
  source: route.extra.src ?? '',
  mind: route.mind,
  view: route.view,
  mode: route.mode,
  selected: route.select,
  hover: null,
  scenarios: {},
  showEdges: true,
  theme: route.theme ?? storedTheme(),
  diffA: null,
  diffB: null,
  sheet: 'none',
  legendOpen: window.innerWidth > 760,
  error: null,
  routing: where.routing,
  exportPage: where.exportPage,
  conn: 'off',
  themeInUrl: route.theme !== null,
};
// the diff refs of the URL are resolved once the report names the minds
let pendingDiff: { a: string | null; b: string | null } | null = route.view === 'diff' ? { a: route.a, b: route.b } : null;
let pushNext = false; // the next location write adds a history entry (a move between pages)
let live: LiveClient | null = null;

const app = document.getElementById('app')!;
let chrome: Chrome;
let board: Board;
let cards: Cards;
let currentLayout: Layout | null = null;
let currentGraph: Graph | null = null;
let currentAnalysis: Analysis | null = null;
let layoutKey = '';
let fitted = false;
let legendItems: LegendItem[] = [];

// ---- derived -------------------------------------------------------------------------------------------
function mind(): MindReport | null {
  return st.report && st.mind ? st.report.minds[st.mind] ?? null : null;
}

function scenarioOf(name: string): Scenario {
  return st.scenarios[name] ?? emptyScenario();
}

function runCurrent(m: MindReport): ScenarioResult {
  const catalog = st.report!.catalog;
  return runScenario(catalog, basePlan(m, catalog), absentPlan(m, catalog), scenarioOf(m.name));
}

const colorOf = (kind: string): string => kindColor(currentPalette(), kind);

function litSet(graph: Graph, analysis: Analysis | null): Set<string> | null {
  if (!st.selected.length) return null;
  const sel = st.selected.filter((id) => graph.nodes.some((n) => n.id === id));
  if (!sel.length) return null;
  if (analysis && st.view === 'instances' && st.mode !== 'selection') {
    return st.mode === 'rests' ? restsOn(analysis.bindings, sel) : usedBy(analysis.bindings, sel);
  }
  const deps = new Map<string, string[]>();
  const dependents = new Map<string, string[]>();
  const add = (map: Map<string, string[]>, a: string, b: string): void => {
    map.set(a, [...(map.get(a) ?? []), b]);
  };
  for (const e of graph.edges) {
    for (const t of e.to ? [e.to] : e.targets ?? []) {
      add(deps, e.from, t);
      add(dependents, t, e.from);
    }
  }
  const out = new Set(sel);
  if (st.mode === 'selection') {
    for (const id of sel) for (const n of [...(deps.get(id) ?? []), ...(dependents.get(id) ?? [])]) out.add(n);
    return out;
  }
  const next = st.mode === 'rests' ? deps : dependents;
  const stack = [...sel];
  while (stack.length) {
    const n = stack.pop()!;
    for (const d of next.get(n) ?? []) if (!out.has(d)) { out.add(d); stack.push(d); }
  }
  return out;
}

// ---- rendering -----------------------------------------------------------------------------------------
function render(): void {
  renderTop(chrome, st, actions);
  renderMenu(chrome, st, actions);
  const palette = currentPalette();
  const m = mind();
  const isTable = st.view === 'packages' || st.view === 'home';
  chrome.boardHost.classList.toggle('hidden', isTable);
  chrome.tableHost.classList.toggle('hidden', !isTable);
  chrome.legend.classList.toggle('hidden', isTable);
  chrome.controls.classList.toggle('hidden', isTable);
  chrome.root.classList.toggle('view-home', st.view === 'home');
  if (!st.report || (!m && st.view !== 'home')) {
    replace(chrome.left, h('p', { class: 'muted' }, 'Load a report: `mindform modules --json`, the house’s /modules.json, a file or pasted text.'));
    replace(chrome.right, h('p', { class: 'muted' }, 'Nothing loaded.'));
    cards.set([], palette);
    syncRoute();
    return;
  }
  if (st.view === 'home' || !m) {
    renderHome();
    syncRoute();
    return;
  }
  const res = runCurrent(m);
  currentAnalysis = res.analysis;
  let graph: Graph;
  let title: string;
  let diffResult: { a: PlanRef; b: PlanRef; diff: PlanDiff } | null = null;
  const catalog = st.report.catalog;
  const diffChoices = choices(st.report, st.scenarios, (sc) => Boolean(sc && !isEmpty(sc)));
  if (st.view === 'types') {
    const counts = new Map<string, number>();
    for (const mm of Object.values(st.report.minds)) for (const fid of Object.values(mm.plan)) counts.set(fid, (counts.get(fid) ?? 0) + 1);
    graph = typesGraph(catalog, counts);
    title = `types · ${catalog.length} functors`;
  } else if (st.view === 'diff') {
    const a = st.diffA ? parseRef(st.diffA) : null;
    const b = st.diffB ? parseRef(st.diffB) : null;
    const pa = a ? planOf(st.report, a, st.scenarios, catalog) : null;
    const pb = b ? planOf(st.report, b, st.scenarios, catalog) : null;
    if (a && b && pa && pb) {
      const d = diffPlans(catalog, pa, pb);
      diffResult = { a, b, diff: d };
      graph = diffGraph(catalog, pa, pb, d);
      title = `diff · A ${refLabel(a, st.report)} → B ${refLabel(b, st.report)}`;
    } else {
      graph = { nodes: [], edges: [] };
      title = 'diff · pick two plans';
    }
  } else {
    const absent = absentPlan(m, catalog);
    const ghosts: typeof absent = {};
    for (const [n, f] of Object.entries(absent)) if (!(n in res.plan.instances)) ghosts[n] = f;
    graph = instanceGraph(res.analysis, ghosts, m.services);
    const edited = !isEmpty(scenarioOf(m.name));
    title = `composition of ${m.name} · design v${m.definition.version} · codec ${m.definition.codec} · ${res.analysis.members.length} members${edited ? ' · scenario' : ''}${res.analysis.problems.length ? ` · ${res.analysis.problems.length} problem${res.analysis.problems.length > 1 ? 's' : ''}` : ''}`;
  }
  currentGraph = graph;
  if (isTable) {
    replace(chrome.tableHost, packagesView(st.report));
    currentLayout = null;
  } else {
    const L = layout(graph.nodes, graph.edges, st.view === 'types' ? { gapX: 64, gapY: 10 } : {});
    currentLayout = L;
    board.setLayout(L, palette, title);
    const key = `${st.view}|${st.mind}|${JSON.stringify(scenarioOf(m.name))}|${st.diffA}|${st.diffB}`;
    if (key !== layoutKey) {
      layoutKey = key;
      fitted = false;
    }
    legendItems = legendFor(graph, palette);
    renderLegend(chrome, legendItems, st, actions);
    board.insets = { top: 8, right: 0, bottom: (st.legendOpen ? chrome.legend.offsetHeight : chrome.controls.offsetHeight) + 24, left: 0 };
    if (key === layoutKey && !fitted) {
      fitted = true;
      board.fit(); // the first fit happened before the legend had a size
    }
    applyHighlight();
  }
  // left panel
  const layers = currentLayout
    ? [
        ...currentLayout.layers.map((ids, i) => ({ title: layerTitle(i, ids, graph), ids })),
        ...(graph.nodes.some((n) => n.outside) ? [{ title: 'services (outside)', ids: graph.nodes.filter((n) => n.outside).map((n) => n.id) }] : []),
      ]
    : [];
  renderLeft(chrome.left, {
    st,
    actions,
    report: st.report,
    mind: m,
    analysis: res.analysis,
    scenario: scenarioOf(m.name),
    diff: res.diff,
    absent: absentPlan(m, catalog),
    layers,
    color: colorOf,
    diffChoices,
    diffResult,
  });
  renderRight(m, res.analysis);
  renderCards(palette);
  syncRoute();
}

/** The home view: the cards, packages, catalog and sources; the left panel lists the minds, the right panel
 * shows the current mind's overview. */
function renderHome(): void {
  const report = st.report!;
  const served = st.routing === 'path';
  const mindLink = (name: string): string => routeHrefOf({ ...routeOf(), view: 'instances', mind: name, select: [], mode: 'selection' });
  replace(
    chrome.tableHost,
    homeView({
      report,
      hrefOf: mindLink,
      open: st.exportPage === 'index' ? null : (name) => actions.openMind(name),
      docsHref: served ? '/api/docs' : null,
    }),
  );
  const names = Object.keys(report.minds).sort();
  replace(
    chrome.left,
    h('section', { class: 'left-section' }, h('h3', {}, 'minds'),
      h('ul', { class: 'minds-list' }, ...names.map((n) => h('li', { class: n === st.mind ? 'current' : '' }, h('a', { class: 'linkbtn', href: mindLink(n), onclick: (e: Event) => { if (st.exportPage === 'index') return; e.preventDefault(); actions.openMind(n); } }, h('strong', {}, n)), h('span', { class: 'muted small' }, ` ${report.minds[n].instances.length} members · design v${report.minds[n].definition.version}`)))),
      report.services.length ? h('p', { class: 'muted small' }, `services: ${report.services.join(', ')}`) : null),
    h('section', { class: 'left-section' }, h('h3', {}, 'about'), h('p', { class: 'muted small' }, served ? 'This page follows the site: the cards update when a mind’s design, its configuration or the module directory changes.' : 'A report embedded in the page; open a mind to see its board.')),
  );
  const m = mind();
  if (m) {
    const res = runCurrent(m);
    currentAnalysis = res.analysis;
    renderRight(m, res.analysis);
  } else replace(chrome.right, h('p', { class: 'muted' }, 'Pick a mind.'));
  cards.set([], currentPalette());
  currentLayout = null;
  currentGraph = null;
}

// ---- the location -----------------------------------------------------------------------------------------
function routeOf(): RouteState {
  return {
    view: st.view,
    mind: st.mind,
    select: st.selected,
    mode: st.mode,
    a: refToUrl(st.diffA),
    b: refToUrl(st.diffB),
    theme: st.themeInUrl ? (st.theme === 'dark' || st.theme === 'light' ? st.theme : null) : null,
    extra: { ...(params.get('src') ? { src: params.get('src')! } : {}), ...(params.get('token') ? { token: params.get('token')! } : {}) },
  };
}

/** A link to a state, with the same rules the Router writes by (an export's pages link to each other). */
function routeHrefOf(rs: RouteState): string {
  return routeHref(rs, where, mindOnPage);
}

function syncRoute(): void {
  if (!st.report) return;
  router.write(routeOf(), pushNext);
  pushNext = false;
}

/** Back/forward: take the location's state over, then redraw. */
function applyRoute(rs: RouteState): void {
  st.view = rs.view;
  if (rs.mind && st.report && rs.mind in st.report.minds) st.mind = rs.mind;
  st.selected = rs.select;
  st.mode = rs.mode;
  if (rs.view === 'diff') {
    st.diffA = refFromUrl(rs.a, st.mind) ?? st.diffA;
    st.diffB = refFromUrl(rs.b, st.mind) ?? st.diffB;
  }
  render();
}

function layerTitle(i: number, ids: string[], graph: Graph): string {
  const kinds = [...new Set(ids.map((id) => graph.nodes.find((n) => n.id === id)?.kind ?? ''))].sort((a, b) => KIND_ORDER.indexOf(a) - KIND_ORDER.indexOf(b));
  return `layer ${i} · ${kinds.join(', ')}`;
}

function legendFor(graph: Graph, p: Palette): LegendItem[] {
  const kinds = [...new Set(graph.nodes.filter((n) => !n.status || st.view !== 'diff').map((n) => n.kind))].sort((a, b) => KIND_ORDER.indexOf(a) - KIND_ORDER.indexOf(b));
  const items: LegendItem[] = kinds.map((k) => ({ label: k, color: kindColor(p, k) }));
  if (graph.nodes.some((n) => n.ghost)) items.push({ label: 'planned, absent in this run', color: p.faint, dashed: true });
  if (st.view === 'instances') items.push({ label: 'unmet requirement (red stub)', color: p.unmet });
  if (st.view === 'diff') items.push({ label: 'added in B', color: p.diff.added }, { label: 'removed in B', color: p.diff.removed, dashed: true }, { label: 'replaced (functor changed)', color: p.diff.replaced }, { label: 'rebound', color: p.diff.rebound });
  if (st.view === 'types') items.push({ label: 'interface: no provider', color: p.diff.removed }, { label: 'interface: several providers', color: p.diff.replaced }, { label: 'interface: nothing requires it', color: p.diff.rebound });
  return items;
}

function applyHighlight(): void {
  if (!currentGraph) return;
  const hl: Highlight = { lit: litSet(currentGraph, currentAnalysis), selected: new Set(st.selected), hover: st.hover, showEdges: st.showEdges };
  board.setHighlight(hl);
}

function renderRight(m: MindReport, analysis: Analysis): void {
  const ctx: DetailContext = { report: st.report!, mind: m, analysis, color: colorOf, select: (id) => actions.select(id, false) };
  const id = st.selected[st.selected.length - 1];
  let el: HTMLElement;
  if (!id) el = overview(ctx, analysis.problems);
  else if (id.startsWith('functor:')) el = functorDetail(ctx, id.slice(8));
  else if (id.startsWith('iface:')) el = interfaceDetail(ctx, id.slice(6));
  else if (id.startsWith('service:')) el = serviceDetail(ctx, id.slice(8));
  else el = instanceDetail(ctx, id);
  replace(chrome.right, el);
}

function renderCards(palette: Palette): void {
  const m = mind();
  const a = currentAnalysis;
  const contents: CardContent[] = [];
  if (m && a && currentLayout) {
    for (const id of st.selected) {
      const placed = currentLayout.nodes.get(id);
      if (!placed) continue;
      const n = placed.node;
      const lines: CardContent['lines'] = [];
      const member = a.members.find((x) => x.name === id);
      if (member) {
        lines.push({ label: 'provides', value: member.provides.map((p) => `${p.name} v${p.version}`).join(', ') || '—' });
        for (const b of a.bindings.filter((x) => x.instance === id)) {
          const to = b.problem ? b.problem.kind : b.to === null ? 'none' : Array.isArray(b.to) ? `${b.to.length}: ${clip(b.to.join(', '), 48)}` : b.to;
          lines.push({ label: `${b.interface}${b.req.many ? '*' : b.req.optional ? '?' : ''} →`, value: to, bad: Boolean(b.problem) });
        }
        const into = a.bindings.filter((x) => (Array.isArray(x.to) ? x.to.includes(id) : x.to === id)).map((x) => x.instance);
        if (into.length) lines.push({ label: 'used by', value: [...new Set(into)].join(', ') });
      } else if (id.startsWith('functor:')) {
        const f = st.report!.catalog.find((x) => x.id === id.slice(8));
        if (f) lines.push({ label: 'type', value: `(${f.requires.map((r) => `${r.name}${r.many ? '*' : r.optional ? '?' : ''}`).join(', ')}) → (${f.provides.map((p) => p.name).join(', ')})` }, { label: 'class', value: f.cls });
      } else if (n.ghost) lines.push({ label: 'status', value: 'planned, absent in this run' });
      else if (n.outside) lines.push({ label: 'role', value: 'a house service, outside the composition' });
      if (n.status) lines.push({ label: 'diff', value: n.status });
      contents.push({ id, name: n.label, kind: n.kind, color: kindColor(palette, n.kind), functor: member?.functor ?? null, lines });
    }
  }
  cards.set(contents, palette);
  placeCards();
}

function placeCards(): void {
  const host = chrome.boardHost.getBoundingClientRect();
  const rel = (el: Element): Rect => {
    const r = el.getBoundingClientRect();
    return { x: r.left - host.left, y: r.top - host.top, w: r.width, h: r.height };
  };
  const avoid: Rect[] = [rel(chrome.legend), rel(chrome.controls)];
  if (st.sheet !== 'none') avoid.push(rel(st.sheet === 'left' ? chrome.left : chrome.right));
  cards.place((id) => board.screenRect(id), avoid);
}

// ---- loading -------------------------------------------------------------------------------------------
function sameOrigin(url: string): boolean {
  try {
    const u = new URL(url, location.href);
    return u.origin === location.origin && u.protocol === location.protocol;
  } catch {
    return false;
  }
}

/** Take a report over. `keep` (a live refresh) preserves the scenarios, the selection, the view and the diff. */
function setReport(json: unknown, label: string, keep = false): void {
  try {
    const report = parseReport(json);
    const names = Object.keys(report.minds).sort();
    st.report = report;
    if (!st.mind || !(st.mind in report.minds)) st.mind = names[0] ?? null;
    if (!keep) st.scenarios = {};
    st.error = null;
    if (pendingDiff) {
      st.diffA = refFromUrl(pendingDiff.a, st.mind) ?? st.diffA;
      st.diffB = refFromUrl(pendingDiff.b, st.mind) ?? st.diffB;
      pendingDiff = null;
    }
    const known = choices(report, st.scenarios, (sc) => Boolean(sc && !isEmpty(sc)));
    st.diffA = st.diffA && known.some((c) => c.key === st.diffA) ? st.diffA : null;
    st.diffB = st.diffB && known.some((c) => c.key === st.diffB) ? st.diffB : null;
    if (!st.diffA && names.length) st.diffA = `mind:${names[0]}`;
    if (!st.diffB && names.length > 1) st.diffB = `mind:${names[1]}`;
    if (!st.diffB && names.length && report.minds[names[0]].definitions.length) st.diffB = `design:${names[0]}:${report.minds[names[0]].definitions[0].version}`;
    if (keep) st.selected = st.selected.filter((id) => keepsSelection(id));
    else layoutKey = '';
    render();
  } catch (e) {
    fail(`${label}: ${e instanceof Error ? e.message : String(e)}`);
  }
}

/** After a live refresh a selected id survives when the report still has it (an instance of the current mind,
 * a functor, an interface or a service); the board re-lays out anyway, so the rest is harmless. */
function keepsSelection(id: string): boolean {
  const r = st.report;
  if (!r) return false;
  if (id.startsWith('functor:')) return r.catalog.some((f) => f.id === id.slice(8));
  if (id.startsWith('iface:') || id.startsWith('service:')) return true;
  const m = mind();
  return Boolean(m && (id in m.plan || m.instances.some((i) => i.name === id) || id in scenarioOf(m.name).added));
}

/** The site's report (served pages): fetched at boot and again on every `report` event. */
async function refetch(): Promise<void> {
  const token = params.get('token');
  let target = '/modules.json';
  if (token) target += '?token=' + encodeURIComponent(token);
  st.source = '/modules.json';
  try {
    const r = await fetch(target, { cache: 'no-store' });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    setReport(await r.json(), '/modules.json', st.report !== null);
  } catch (e) {
    fail(`could not load /modules.json: ${e instanceof Error ? e.message : String(e)}`);
  }
}

function setHouse(house: HouseSource | null, home?: HomeState): void {
  if (!st.report) return;
  st.report.sources = { home: home ?? st.report.sources?.home ?? null, house };
  if (st.view === 'home') render();
  else renderTop(chrome, st, actions);
}

function fail(msg: string): void {
  st.error = msg;
  renderTop(chrome, st, actions);
}

async function loadUrl(url: string): Promise<void> {
  st.source = url;
  if (!sameOrigin(url)) {
    fail(`not loading ${url}: only same-origin URLs are fetched (a path, or ${location.origin}). Use the file picker or paste the JSON.`);
    return;
  }
  const token = params.get('token');
  let target = url;
  if (token) target += (target.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(token);
  try {
    const r = await fetch(target, { cache: 'no-store' });
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    setReport(await r.json(), url);
  } catch (e) {
    fail(`could not load ${url}: ${e instanceof Error ? e.message : String(e)}. Use the file picker or paste the JSON.`);
  }
}

// ---- actions -------------------------------------------------------------------------------------------
const actions: Actions = {
  setView(v: View) {
    if (st.view === v) return;
    if (st.exportPage === 'mind' && (v === 'home' || v === 'diff')) {
      location.href = routeHrefOf({ ...routeOf(), view: v, select: [] }); // the export's index is another page
      return;
    }
    const pageChange = v === 'home' || st.view === 'home' || v === 'diff' || st.view === 'diff';
    st.view = v;
    st.selected = [];
    pushNext = pageChange;
    render();
  },
  openMind(name: string) {
    if (!st.report || !(name in st.report.minds)) return;
    st.mind = name;
    st.view = 'instances';
    st.selected = [];
    st.mode = 'selection';
    st.sheet = 'none';
    pushNext = true;
    render();
  },
  setMode(m: Mode) {
    st.mode = m;
    renderTop(chrome, st, actions);
    applyHighlight();
    syncRoute();
  },
  setMind(name: string) {
    if (!st.report || !(name in st.report.minds)) return;
    st.mind = name;
    st.selected = [];
    render();
  },
  select(id: string, additive: boolean) {
    const has = st.selected.includes(id);
    if (additive) st.selected = has ? st.selected.filter((x) => x !== id) : [...st.selected, id];
    else st.selected = has && st.selected.length === 1 ? [] : [id];
    render();
  },
  deselect(id: string) {
    st.selected = st.selected.filter((x) => x !== id);
    render();
  },
  clearSelection() {
    if (!st.selected.length) return;
    st.selected = [];
    render();
  },
  hover(id: string | null) {
    if (st.hover === id) return;
    st.hover = id;
    applyHighlight();
  },
  loadUrl(url: string) {
    live?.pause();
    void loadUrl(url);
  },
  loadFile(file: File) {
    live?.pause();
    file
      .text()
      .then((t) => {
        st.source = '';
        setReport(JSON.parse(t), file.name);
      })
      .catch((e: unknown) => fail(`${file.name}: ${e instanceof Error ? e.message : String(e)}`));
  },
  loadText(text: string, label: string) {
    live?.pause();
    try {
      st.source = '';
      setReport(JSON.parse(text), label);
    } catch (e) {
      fail(`${label}: ${e instanceof Error ? e.message : String(e)}`);
    }
  },
  zoom(f: number) {
    board.zoomBy(f);
  },
  fit() {
    board.fit();
  },
  setTheme(t) {
    st.theme = t;
    applyTheme(t);
    render();
  },
  toggleEdges() {
    st.showEdges = !st.showEdges;
    renderMenu(chrome, st, actions);
    applyHighlight();
  },
  exportSvg() {
    const svg = currentSvg();
    if (!svg) return;
    if (!download(`${exportName()}.svg`, new Blob([svg], { type: 'image/svg+xml;charset=utf-8' }))) showTextBox(app, 'SVG (downloads are blocked here: copy the text)', svg);
  },
  exportPng() {
    const svg = currentSvg();
    if (!svg) return;
    svgToPng(svg)
      .then((blob) => {
        if (!download(`${exportName()}.png`, blob)) showTextBox(app, 'PNG export needs a download; here is the SVG text instead', svg);
      })
      .catch((e: unknown) => fail(`PNG export failed: ${e instanceof Error ? e.message : String(e)}`));
  },
  showSvgText() {
    const svg = currentSvg();
    if (svg) showTextBox(app, 'SVG', svg);
  },
  setSheet(s: Sheet) {
    st.sheet = st.sheet === s ? 'none' : s;
    renderTop(chrome, st, actions);
    placeCards();
  },
  toggleLegend() {
    st.legendOpen = !st.legendOpen;
    renderLegend(chrome, legendItems, st, actions);
    placeCards();
  },
  editScenario(name: string, fn: (sc: Scenario) => void) {
    const sc = structuredClone(scenarioOf(name));
    fn(sc);
    st.scenarios[name] = isEmpty(sc) ? undefined : sc;
    render();
  },
  resetScenario(name: string) {
    st.scenarios[name] = undefined;
    render();
  },
  setDiff(a: string | null, b: string | null) {
    st.diffA = a;
    st.diffB = b;
    st.selected = [];
    render();
  },
  copyLink() {
    const rs = routeOf();
    router.write(rs, false);
    // a link to pass on never carries the access token (this page keeps it in a cookie)
    const { token: _token, ...extra } = rs.extra;
    const href = new URL(routeHrefOf({ ...rs, extra }), location.href).href;
    const fallback = (): void => showTextBox(app, 'Link to this view (copy it)', href);
    if (navigator.clipboard?.writeText) navigator.clipboard.writeText(href).then(() => flash('link copied'), fallback);
    else fallback();
  },
  toggleLive() {
    if (!live) return;
    if (live.state === 'paused' || live.state === 'off') {
      live.start();
      void refetch();
    } else live.pause();
  },
};

/** A short confirmation in the notice slot (not an error). */
function flash(msg: string): void {
  chrome.notice.classList.remove('hidden');
  chrome.notice.classList.add('flash');
  chrome.notice.textContent = msg;
  window.setTimeout(() => {
    chrome.notice.classList.remove('flash');
    chrome.notice.classList.toggle('hidden', !st.error);
    chrome.notice.textContent = st.error ?? '';
  }, 1400);
}

const clip = (s: string, n: number): string => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

function exportName(): string {
  return `mindform-modules-${st.view}-${st.mind ?? 'mind'}`.replace(/[^\w.-]+/g, '_');
}

function currentSvg(): string | null {
  if (!currentLayout || !board.bounds) {
    fail('nothing to export in this view');
    return null;
  }
  return boardSvg({ defs: board.defs, world: board.world, bounds: board.bounds }, `Mindform Modules — ${board.currentTitle}`, legendItems, currentPalette());
}

// ---- boot ---------------------------------------------------------------------------------------------
function boot(): void {
  if (params.get('theme') || !followHostTheme()) applyTheme(st.theme);
  chrome = buildChrome(app, actions);
  board = new Board(chrome.boardHost, {
    onSelect: (id, additive) => actions.select(id, additive),
    onOpen: (id) => {
      if (!st.selected.includes(id)) st.selected = [...st.selected, id];
      if (window.innerWidth <= 760) st.sheet = 'right';
      render();
      chrome.right.scrollTop = 0;
    },
    onHover: (id) => actions.hover(id),
    onClear: () => actions.clearSelection(),
    onView: () => placeCards(),
  });
  cards = new Cards(chrome.boardHost, (id) => {
    if (window.innerWidth <= 760) st.sheet = 'right';
    if (!st.selected.includes(id)) st.selected = [...st.selected, id];
    render();
  });
  let resizeTimer = 0;
  window.addEventListener('resize', () => {
    placeCards();
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(() => board.fit(), 150); // a new viewport (a rotated phone) gets a new fit
  });
  window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (st.theme === 'system') render();
  });
  document.addEventListener('keydown', (e) => {
    const t = e.target as HTMLElement | null;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return;
    if (e.key === 'f') board.fit();
    else if (e.key === '+' || e.key === '=') board.zoomBy(1.25);
    else if (e.key === '-') board.zoomBy(0.8);
    else if (e.key === 'Escape') {
      if (st.sheet !== 'none') actions.setSheet('none');
      else actions.clearSelection();
    } else return;
    e.preventDefault();
  });
  router.onChange(applyRoute);
  render();
  const src = params.get('src');
  if (src) void loadUrl(src);
  else if (embeddedReport) {
    st.source = st.exportPage ? 'exported report' : 'embedded sample';
    try {
      setReport(JSON.parse(embeddedReport.textContent ?? ''), st.source);
    } catch (e) {
      fail(`embedded report: ${e instanceof Error ? e.message : String(e)}`);
    }
  } else if (location.protocol === 'file:') fail('Opened from a file: pick a report with File, paste one, or give ?src=<url>.');
  else {
    void refetch();
    startLive();
  }
  if (sandboxed()) document.documentElement.dataset.sandboxed = '1';
}

/** Served pages follow the site over SSE (live.ts); the top bar shows the connection. */
function startLive(): void {
  if (st.routing !== 'path') return;
  const token = params.get('token');
  live = new LiveClient(token ? `/events?token=${encodeURIComponent(token)}` : '/events', {
    report: () => void refetch(),
    source: setHouse,
    state: (s) => {
      st.conn = s;
      renderTop(chrome, st, actions);
    },
  });
  live.start();
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') live?.retryNow();
  });
  window.addEventListener('online', () => live?.retryNow());
}

/** An export's mind page embeds one mind: its name (the URL does not carry it). */
function embeddedMindName(): string | null {
  try {
    const json = JSON.parse(embeddedReport?.textContent ?? '') as { minds?: Record<string, unknown>; mind?: string };
    if (json.minds && typeof json.minds === 'object') return Object.keys(json.minds).sort()[0] ?? null;
    return typeof json.mind === 'string' ? json.mind : null;
  } catch {
    return null;
  }
}

/** A host (the artifact page) may set data-theme on the root itself: follow it, now and when it changes. */
function followHostTheme(): boolean {
  const root = document.documentElement;
  const read = (): 'light' | 'dark' | null => (root.dataset.theme === 'dark' || root.dataset.theme === 'light' ? root.dataset.theme : null);
  const initial = read();
  new MutationObserver(() => {
    const t = read() ?? 'system';
    if (t === st.theme) return;
    st.theme = t;
    if (st.report) render();
  }).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
  if (initial === null) return false;
  st.theme = initial;
  return true;
}

boot();
