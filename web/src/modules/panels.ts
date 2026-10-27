// The chrome around the board: the top bar (title, tabs, modes, selection chips, mind selector, source
// controls), the panel frames, the legend (folds to a chip) and the bottom-right controls (zoom, fit, ⋯ menu:
// theme, edges, export). The left panel's contents live in left.ts, the right panel's in detail.ts.
import { h, clear, replace } from './dom.ts';
import type { LegendItem } from './export.ts';
import { connLabel } from './live.ts';
import { MODES, VIEWS, type Actions, type AppState } from './state.ts';

export interface Chrome {
  root: HTMLElement;
  top: HTMLElement;
  tabs: HTMLElement;
  modes: HTMLElement;
  chips: HTMLElement;
  minds: HTMLSelectElement;
  status: HTMLElement;
  conn: HTMLButtonElement; // the connection dot (served pages)
  house: HTMLElement; // the house source badge
  left: HTMLElement;
  right: HTMLElement;
  stage: HTMLElement; // holds the board, the cards and the table views
  boardHost: HTMLElement;
  tableHost: HTMLElement;
  legend: HTMLElement;
  controls: HTMLElement;
  menu: HTMLElement;
  sheetBar: HTMLElement;
  notice: HTMLElement;
  paste: HTMLTextAreaElement;
  src: HTMLInputElement;
  load: HTMLButtonElement;
  file: HTMLInputElement;
  fileBtn: HTMLElement;
  pasteBtn: HTMLButtonElement;
}

export function buildChrome(root: HTMLElement, actions: Actions): Chrome {
  const src = h('input', { type: 'text', class: 'src', placeholder: '/modules.json', title: 'same-origin JSON url (?src=)', 'aria-label': 'report url' });
  src.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') actions.loadUrl(src.value || '/modules.json');
  });
  const file = h('input', { type: 'file', accept: '.json,application/json', class: 'hidden' });
  file.addEventListener('change', () => {
    const f = file.files?.[0];
    if (f) actions.loadFile(f);
    file.value = '';
  });
  const paste = h('textarea', { class: 'paste hidden', placeholder: 'paste the JSON of `mindform modules --json` here', 'aria-label': 'paste a report' });
  paste.addEventListener('input', () => {
    try {
      JSON.parse(paste.value);
    } catch {
      return; // still typing
    }
    actions.loadText(paste.value, 'pasted text');
    paste.value = '';
    paste.classList.add('hidden');
  });
  const minds = h('select', { class: 'minds hidden', 'aria-label': 'mind' });
  minds.addEventListener('change', () => actions.setMind(minds.value));
  const tabs = h('div', { class: 'tabs', role: 'tablist' });
  const modes = h('div', { class: 'modes', role: 'group', 'aria-label': 'highlight mode' });
  const chips = h('div', { class: 'chips' });
  const status = h('span', { class: 'status' });
  const conn = h('button', { type: 'button', class: 'conn hidden', 'data-state': 'off', title: 'live updates', onclick: () => actions.toggleLive() }, h('span', { class: 'conn-dot' }), h('span', { class: 'conn-label' }));
  const house = h('span', { class: 'badge house hidden' });
  const load = h('button', { type: 'button', class: 'btn', onclick: () => actions.loadUrl(src.value || '/modules.json') }, 'Load');
  const fileBtn = h('label', { class: 'btn' }, 'File', file);
  const pasteBtn = h('button', { type: 'button', class: 'btn', onclick: () => paste.classList.toggle('hidden') }, 'Paste');
  const top = h(
    'header',
    { class: 'top' },
    h('h1', { class: 'title' }, 'Mindform Modules'),
    conn,
    house,
    tabs,
    modes,
    chips,
    h('span', { class: 'spacer' }),
    status,
    minds,
    h('div', { class: 'source' },
      src,
      load,
      fileBtn,
      pasteBtn,
      h('button', { type: 'button', class: 'btn copy', title: 'copy a link to this view', onclick: () => actions.copyLink() }, 'Copy link'),
    ),
  );
  const left = h('aside', { class: 'panel left', 'aria-label': 'minds and scenario' });
  const right = h('aside', { class: 'panel right', 'aria-label': 'details' });
  const boardHost = h('div', { class: 'board-host' });
  const tableHost = h('div', { class: 'table-host hidden' });
  const notice = h('div', { class: 'notice hidden', role: 'status' });
  const legend = h('div', { class: 'legend' });
  const menu = h('div', { class: 'menu hidden', role: 'menu' });
  const controls = h(
    'div',
    { class: 'controls' },
    menu,
    h('button', { type: 'button', class: 'ctl', title: 'zoom in (+)', 'aria-label': 'zoom in', onclick: () => actions.zoom(1.25) }, '+'),
    h('button', { type: 'button', class: 'ctl', title: 'zoom out (−)', 'aria-label': 'zoom out', onclick: () => actions.zoom(0.8) }, '−'),
    h('button', { type: 'button', class: 'ctl', title: 'fit (f)', 'aria-label': 'fit to view', onclick: () => actions.fit() }, 'fit'),
    h('button', { type: 'button', class: 'ctl', title: 'more', 'aria-label': 'more', 'aria-haspopup': 'menu', onclick: () => menu.classList.toggle('hidden') }, '⋯'),
  );
  const sheetBar = h(
    'nav',
    { class: 'sheet-bar' },
    h('button', { type: 'button', class: 'btn', onclick: () => actions.setSheet('left') }, 'Mind'),
    h('button', { type: 'button', class: 'btn', onclick: () => actions.setSheet('right') }, 'Detail'),
    h('button', { type: 'button', class: 'btn', onclick: () => actions.setSheet('none') }, 'Board'),
  );
  const stage = h('main', { class: 'stage' }, boardHost, tableHost, notice, legend, controls, paste);
  replace(root, top, h('div', { class: 'body' }, left, stage, right), sheetBar);
  document.addEventListener('click', (e) => {
    if (!menu.classList.contains('hidden') && !controls.contains(e.target as Node)) menu.classList.add('hidden');
  });
  return { root, top, tabs, modes, chips, minds, status, conn, house, left, right, stage, boardHost, tableHost, legend, controls, menu, sheetBar, notice, paste, src, load, file, fileBtn, pasteBtn };
}

export function renderTop(c: Chrome, st: AppState, actions: Actions): void {
  replace(
    c.tabs,
    ...VIEWS.map((v) => h('button', { type: 'button', role: 'tab', class: 'tab', 'aria-selected': String(st.view === v.id), onclick: () => actions.setView(v.id) }, v.label)),
  );
  const modesOn = st.view === 'instances' || st.view === 'types' || st.view === 'diff';
  c.chips.classList.toggle('hidden', st.view === 'home');
  c.modes.classList.toggle('hidden', !modesOn);
  replace(
    c.modes,
    ...MODES.map((m) => h('button', { type: 'button', class: 'mode', title: m.title, 'aria-pressed': String(st.mode === m.id), onclick: () => actions.setMode(m.id) }, m.label)),
  );
  replace(
    c.chips,
    ...st.selected.map((id) =>
      h('span', { class: 'chip sel' }, h('code', {}, id.replace(/^(functor|iface|service):/, '')), h('button', { type: 'button', class: 'x', 'aria-label': `deselect ${id}`, onclick: () => actions.deselect(id) }, '×')),
    ),
    st.selected.length > 1 ? h('button', { type: 'button', class: 'chip clear', onclick: () => actions.clearSelection() }, 'clear') : null,
  );
  const names = st.report ? Object.keys(st.report.minds).sort() : [];
  c.minds.classList.toggle('hidden', names.length < 2);
  if (c.minds.options.length !== names.length || [...c.minds.options].some((o, i) => o.value !== names[i])) {
    clear(c.minds);
    for (const n of names) c.minds.append(h('option', { value: n }, n));
  }
  if (st.mind) c.minds.value = st.mind;
  if (st.report && st.view === 'home') {
    c.status.textContent = `${names.length} mind${names.length === 1 ? '' : 's'} · ${st.report.catalog.length} functors${st.report.packages.length ? ` · ${st.report.packages.length} packages` : ''}${st.report.seq !== null ? ` · report #${st.report.seq}` : ''}`;
  } else if (st.report && st.mind) {
    const m = st.report.minds[st.mind];
    c.status.textContent = `${m.instances.length} instances · ${st.report.catalog.length} functors · design v${m.definition.version}${st.report.packages.length ? ` · ${st.report.packages.length} packages` : ''}`;
  } else c.status.textContent = '';
  // the connection dot and the house badge: only a served page has them
  const served = st.routing === 'path';
  c.conn.classList.toggle('hidden', !served);
  c.conn.dataset.state = st.conn;
  c.conn.title = st.conn === 'paused' ? 'live updates paused (a report was loaded by hand): click to resume' : st.conn === 'offline' ? 'the site is not answering; retrying' : st.conn === 'reconnecting' ? 'the connection dropped; reconnecting' : st.conn === 'connected' ? 'live: the page follows the site (click to pause)' : 'connecting';
  c.conn.querySelector('.conn-label')!.textContent = connLabel(st.conn);
  const house = st.report?.sources?.house ?? null;
  c.house.classList.toggle('hidden', !served || !house);
  if (house) {
    c.house.classList.toggle('down', !house.ok);
    c.house.textContent = house.ok ? 'house' : 'house down';
    c.house.title = house.ok ? `running house at ${house.url}` : `${house.url}: ${house.error ?? 'unreachable'}`;
  }
  // served: the report comes from the site; loading another by hand lives in the ⋯ menu
  c.src.classList.toggle('hidden', served);
  c.load.classList.toggle('hidden', served);
  c.fileBtn.classList.toggle('hidden', served);
  c.pasteBtn.classList.toggle('hidden', served);
  c.src.value = st.source;
  c.notice.classList.toggle('hidden', !st.error);
  c.notice.textContent = st.error ?? '';
  c.root.classList.toggle('sheet-left', st.sheet === 'left');
  c.root.classList.toggle('sheet-right', st.sheet === 'right');
  for (const b of c.sheetBar.querySelectorAll('button')) b.setAttribute('aria-pressed', String((b.textContent === 'Mind' && st.sheet === 'left') || (b.textContent === 'Detail' && st.sheet === 'right') || (b.textContent === 'Board' && st.sheet === 'none')));
}

export function renderLegend(c: Chrome, items: LegendItem[], st: AppState, actions: Actions): void {
  c.legend.classList.toggle('folded', !st.legendOpen);
  if (!st.legendOpen) {
    replace(c.legend, h('button', { type: 'button', class: 'chip', onclick: () => actions.toggleLegend() }, 'legend'));
    return;
  }
  replace(
    c.legend,
    h('div', { class: 'legend-head' }, h('span', {}, 'Legend'), h('button', { type: 'button', class: 'x', 'aria-label': 'fold the legend', onclick: () => actions.toggleLegend() }, '×')),
    ...items.map((it) => h('div', { class: `legend-item${it.label.length > 22 ? ' wide' : ''}` }, h('span', { class: `sw${it.dashed ? ' dashed' : ''}`, style: `--c:${it.color}` }), it.label)),
    h('div', { class: 'legend-item wide' }, h('span', { class: 'sw edge' }), 'edge: user (orange) → used (blue); thick with a count: a `many` bus'),
  );
}

export function renderMenu(c: Chrome, st: AppState, actions: Actions): void {
  const item = (label: string, on: boolean | null, fn: () => void): HTMLElement =>
    h('button', { type: 'button', role: 'menuitemcheckbox', class: 'menu-item', 'aria-checked': on === null ? null : String(on), onclick: () => { fn(); c.menu.classList.add('hidden'); } }, on === null ? '' : on ? '● ' : '○ ', label);
  replace(
    c.menu,
    h('div', { class: 'menu-title' }, 'theme'),
    item('light', st.theme === 'light', () => actions.setTheme('light')),
    item('dark', st.theme === 'dark', () => actions.setTheme('dark')),
    item('system', st.theme === 'system', () => actions.setTheme('system')),
    h('div', { class: 'menu-title' }, 'board'),
    item('edges', st.showEdges, () => actions.toggleEdges()),
    h('div', { class: 'menu-title' }, 'export'),
    item('download SVG', null, () => actions.exportSvg()),
    item('download PNG', null, () => actions.exportPng()),
    item('show SVG text', null, () => actions.showSvgText()),
    ...(st.routing === 'path'
      ? [h('div', { class: 'menu-title' }, 'another report'), item('open a file…', null, () => c.file.click()), item('paste JSON…', null, () => c.paste.classList.remove('hidden'))]
      : []),
  );
}

/** A modal box with copyable text (the export fallback when downloads are blocked). */
export function showTextBox(root: HTMLElement, title: string, text: string): void {
  const ta = h('textarea', { class: 'textbox', readonly: true, 'aria-label': title }, text);
  const box = h(
    'div',
    { class: 'modal', role: 'dialog', 'aria-label': title },
    h('div', { class: 'modal-card' },
      h('div', { class: 'modal-head' }, h('strong', {}, title), h('span', { class: 'spacer' }),
        h('button', { type: 'button', class: 'btn', onclick: () => { ta.select(); void navigator.clipboard?.writeText(text).catch(() => undefined); } }, 'copy'),
        h('button', { type: 'button', class: 'btn', onclick: () => box.remove() }, 'close')),
      ta,
    ),
  );
  box.addEventListener('click', (e) => {
    if (e.target === box) box.remove();
  });
  root.append(box);
  ta.focus();
}
