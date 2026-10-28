// Routing: the location <-> the page state (docs/design/M11.md §10.3). Served by `mindform modules serve`
// the pathname names the page (`/` home, `/m/<mind>`, `/diff`) and the query carries the rest
// (`view`, `select`, `mode`, `a`, `b`, `theme`); the state is written back with history.replaceState, and
// pushState when moving between pages. Embedded (the artifact: a `<script id="report">`; a static export; a
// file:// page) there is no server to resolve pathnames and a null origin refuses replaceState with another
// query, so the same query-string form lives in the hash (`#view=types&select=harness`) and the pages of an
// export link to each other with relative hrefs. Reading accepts both the query and the hash (the hash wins).
// Pure functions first; the browser plumbing (Router) at the end.
import { MODES, VIEWS, type Mode, type View } from './state.ts';

export type Routing = 'path' | 'hash';
export type ExportPage = 'index' | 'mind' | null;

export interface RouteState {
  view: View;
  mind: string | null;
  select: string[];
  mode: Mode;
  a: string | null; // diff refs in their URL form: `sora`, `sora@2`, `sora@scenario`
  b: string | null;
  theme: 'light' | 'dark' | null;
  extra: Record<string, string>; // `src`, `token`: carried along unchanged
}

export interface Where {
  routing: Routing;
  exportPage: ExportPage;
}

const EXTRA = ['src', 'token'];
const isView = (v: string | null): v is View => VIEWS.some((x) => x.id === v);
const isMode = (v: string | null): v is Mode => MODES.some((x) => x.id === v);

/** The default view of a page: a mind page opens on its board, the home page on its cards. */
export function defaultView(where: Where, mind: string | null): View {
  if (where.routing === 'path' || where.exportPage === 'index') return mind ? 'instances' : 'home';
  return 'instances'; // the artifact and an export's mind page open on the board
}

/** Parse a location. `mindOnPage` is the mind an export's mind page embeds (its name is not in the URL). */
export function parseRoute(loc: { pathname: string; search: string; hash: string }, where: Where, mindOnPage: string | null = null): RouteState {
  const q = new URLSearchParams(loc.search);
  const hash = loc.hash.replace(/^#/, '');
  if (hash.includes('=')) for (const [k, v] of new URLSearchParams(hash)) q.set(k, v);
  let mind: string | null = q.get('mind') || mindOnPage;
  let view: View | null = isView(q.get('view')) ? (q.get('view') as View) : null;
  if (where.routing === 'path') {
    const m = /^\/m\/([^/]+)\/?$/.exec(loc.pathname);
    if (m) mind = safeDecode(m[1]);
    else if (/^\/diff\/?$/.test(loc.pathname)) view = view ?? 'diff';
    else if (loc.pathname === '/' || loc.pathname === '') view = view ?? 'home';
    if (!m && view !== 'diff' && view !== 'home' && view !== null) view = 'home'; // `/?view=types` names no mind
  }
  if (view === null) view = defaultView(where, mind);
  const select = (q.get('select') ?? '').split(',').map((s) => s.trim()).filter(Boolean);
  const mode = isMode(q.get('mode')) ? (q.get('mode') as Mode) : 'selection';
  const theme = q.get('theme') === 'light' || q.get('theme') === 'dark' ? (q.get('theme') as 'light' | 'dark') : null;
  const extra: Record<string, string> = {};
  for (const k of EXTRA) if (q.get(k)) extra[k] = q.get(k)!;
  return { view, mind, select, mode, a: q.get('a'), b: q.get('b'), theme, extra };
}

/** The query-string form of the state (without the `?`): only what differs from the defaults. */
export function routeQuery(rs: RouteState, where: Where, withMind: boolean): string {
  const q = new URLSearchParams();
  const dflt = defaultView(where, rs.view === 'home' ? null : rs.mind);
  if (withMind && rs.mind && rs.view !== 'home' && rs.view !== 'diff') q.set('mind', rs.mind);
  if (rs.view !== dflt && !(where.routing === 'path' && (rs.view === 'home' || rs.view === 'diff'))) q.set('view', rs.view);
  if (rs.select.length && rs.view !== 'home') q.set('select', rs.select.join(','));
  if (rs.mode !== 'selection' && rs.view !== 'home' && rs.view !== 'packages') q.set('mode', rs.mode);
  if (rs.view === 'diff') {
    if (rs.a) q.set('a', rs.a);
    if (rs.b) q.set('b', rs.b);
  }
  if (rs.theme) q.set('theme', rs.theme);
  for (const k of EXTRA) if (rs.extra[k]) q.set(k, rs.extra[k]);
  return q.toString();
}

/**
 * The href of a state: `/m/sora?view=types` when served; `#view=types` on an embedded page; across the pages
 * of an export, `m/sora.html#...` from the index and `../index.html#...` / `yui.html#...` from a mind page.
 * `mindOnPage` is the export page's own mind (a link to it stays on the page).
 */
export function routeHref(rs: RouteState, where: Where, mindOnPage: string | null = null): string {
  if (!rs.mind && rs.view !== 'home' && rs.view !== 'diff' && (where.routing === 'path' || where.exportPage === 'index')) rs = { ...rs, view: 'home' }; // a board needs a mind
  if (where.routing === 'path') {
    const path = rs.view === 'home' ? '/' : rs.view === 'diff' ? '/diff' : `/m/${encodeURIComponent(rs.mind!)}`;
    const q = routeQuery(rs, where, false);
    return q ? `${path}?${q}` : path;
  }
  // which page of an export the state lives on; the page named in the href has its own defaults (a mind
  // page needs no `mind`, the index embeds every mind)
  let page = '';
  let target: Where = where;
  const onBoard = rs.view !== 'home' && rs.view !== 'diff' && rs.mind;
  if (where.exportPage === 'index' && onBoard) {
    page = `m/${encodeURIComponent(rs.mind!)}.html`;
    target = { routing: 'hash', exportPage: 'mind' };
  } else if (where.exportPage === 'mind') {
    if (!onBoard) {
      page = '../index.html';
      target = { routing: 'hash', exportPage: 'index' };
    } else if (rs.mind !== mindOnPage) page = `${encodeURIComponent(rs.mind!)}.html`;
  }
  const q = routeQuery(rs, target, target.exportPage !== 'mind');
  return q ? `${page}#${q}` : page; // '' is this page as it is (a link to it reloads; the Router writes nothing)
}

/** Diff refs: the page's keys (`mind:sora`, `design:sora:2`, `scenario:sora`) <-> the URL (`sora`, `sora@2`, `sora@scenario`). */
export function refToUrl(key: string | null): string | null {
  if (!key) return null;
  const [kind, mind, v] = key.split(':');
  if (kind === 'mind' && mind) return mind;
  if (kind === 'scenario' && mind) return `${mind}@scenario`;
  if ((kind === 'design' || kind === 'genome') && mind && v !== undefined) return `${mind}@${v}`;
  return null;
}

export function refFromUrl(s: string | null, currentMind: string | null): string | null {
  if (!s) return null;
  if (s === 'scenario') return currentMind ? `scenario:${currentMind}` : null;
  const at = s.lastIndexOf('@');
  if (at < 0) return `mind:${s}`;
  const mind = s.slice(0, at);
  const v = s.slice(at + 1);
  if (!mind) return null;
  if (v === 'scenario') return `scenario:${mind}`;
  return /^\d+$/.test(v) ? `design:${mind}:${Number(v)}` : null;
}

/** Where the page runs: served (pathname routing), or embedded (the artifact, an export, a file). */
export function detectWhere(doc: { getElementById(id: string): unknown; documentElement: { dataset: DOMStringMap } }, protocol: string): Where {
  const exp = doc.documentElement.dataset.export;
  const exportPage: ExportPage = exp === 'mind' ? 'mind' : exp !== undefined ? 'index' : null;
  const embedded = exportPage !== null || Boolean(doc.getElementById('report')) || protocol === 'file:';
  return { routing: embedded ? 'hash' : 'path', exportPage };
}

function safeDecode(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

/** The browser side: write the state into the location, read it back on back/forward. */
export class Router {
  readonly where: Where;
  private readonly mindOnPage: string | null;
  private last = '';

  constructor(where: Where, mindOnPage: string | null = null) {
    this.where = where;
    this.mindOnPage = mindOnPage;
  }

  read(): RouteState {
    return parseRoute(location, this.where, this.mindOnPage);
  }

  /** Write the state; `push` adds a history entry (a move between pages). Returns the absolute link. The
   * first write (the page's own load) leaves the location as it was given: only a change rewrites it. */
  write(rs: RouteState, push: boolean): string {
    const href = routeHref(rs, this.where, this.mindOnPage);
    const abs = new URL(href, location.href).href;
    if (this.last === '') {
      this.last = location.href;
      return abs;
    }
    if (abs !== this.last) {
      this.last = abs;
      if (abs !== location.href) {
        try {
          if (push) history.pushState(null, '', abs);
          else history.replaceState(null, '', abs);
        } catch {
          // a null origin (file://, a sandboxed frame) refuses a new URL: the hash form still works here
          if (this.where.routing === 'hash') location.replace(abs);
        }
      }
    }
    return abs;
  }

  /** Back/forward (and hash edits by hand) hand the state back to the page. */
  onChange(fn: (rs: RouteState) => void): void {
    const handler = (): void => {
      const abs = location.href;
      if (abs === this.last) return;
      this.last = abs;
      fn(this.read());
    };
    window.addEventListener('popstate', handler);
    window.addEventListener('hashchange', handler);
  }
}
