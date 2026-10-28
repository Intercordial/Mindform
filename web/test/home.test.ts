// Tests of src/modules/home.ts: the models (cards, catalog summary, sources) from the sample report and from
// a site report, and a smoke test of the rendered view through a minimal fake document (no jsdom here: just
// enough of createElement / append / setAttribute for dom.ts, with textContent to read the result back).
//   cd web && npm test
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { catalogSummary, homeView, mindCards, sourceLines } from '../src/modules/home.ts';
import { parseReport } from '../src/modules/report.ts';

const here = path.dirname(fileURLToPath(import.meta.url));
const sample = JSON.parse(readFileSync(path.join(here, '..', '..', 'testdata', 'modules_sample.json'), 'utf-8')) as Record<string, unknown>;

/** A site report: the sample plus what `mindform modules serve` adds (seq, sources, per-mind source). */
function siteReport(): Record<string, unknown> {
  const r = structuredClone(sample);
  const minds = r.minds as Record<string, Record<string, unknown>>;
  const sora = minds.sora;
  sora.source = 'home';
  minds.yui = { ...structuredClone(sora), source: 'house' };
  (minds.yui.definition as Record<string, unknown>).pending = 3;
  r.seq = 7;
  r.sources = { home: { minds_dir: '/v/minds', ok: true }, house: { url: 'http://127.0.0.1:8770', ok: false, error: 'connection refused' } };
  r.packages = [{ id: 'acme.echo', version: '1.2.0', kind: 'env', entry: 'acme_echo:Echo', capabilities: ['network', 'files'], allowed: ['network'], origin: 'var/modules', status: 'loaded' }];
  return r;
}

test('mindCards: name, design version and pending, members, source, seq', () => {
  const plain = mindCards(parseReport(sample));
  assert.equal(plain.length, 1);
  assert.equal(plain[0].name, 'sora');
  assert.equal(plain[0].source, null);
  assert.equal(plain[0].seq, null);
  assert.equal(plain[0].pending, null);
  assert.ok(plain[0].members > 5);
  const site = mindCards(parseReport(siteReport()));
  assert.deepEqual(site.map((c) => c.name), ['sora', 'yui'], 'sorted by name');
  assert.deepEqual(site.map((c) => c.source), ['home', 'house']);
  assert.deepEqual(site.map((c) => c.seq), [7, 7]);
  assert.equal(site[1].pending, 3);
  assert.equal(site[0].version, 0);
});

test('catalogSummary counts by kind and origin, most first', () => {
  const cs = catalogSummary(parseReport(sample));
  assert.equal(cs.total, (sample.catalog as unknown[]).length);
  assert.equal(cs.byKind.reduce((n, [, k]) => n + k, 0), cs.total);
  for (let i = 1; i < cs.byKind.length; i++) assert.ok(cs.byKind[i - 1][1] >= cs.byKind[i][1]);
  assert.deepEqual(cs.byOrigin, [['builtin', cs.total]]);
});

test('sourceLines: nothing for a CLI report; home and house with their state', () => {
  assert.deepEqual(sourceLines(parseReport(sample)), []);
  assert.deepEqual(sourceLines(parseReport(siteReport())), [
    { name: 'home', where: '/v/minds', ok: true, note: 'watched' },
    { name: 'house', where: 'http://127.0.0.1:8770', ok: false, note: 'connection refused' },
  ]);
});

// ---- a minimal document for dom.ts ---------------------------------------------------------------------
class FakeNode {
  children: FakeNode[] = [];
  attrs = new Map<string, string>();
  text = '';
  style = { cssText: '' };
  handlers = new Map<string, EventListener[]>();
  readonly tag: string;
  constructor(tag: string) {
    this.tag = tag;
  }
  append(...nodes: (FakeNode | string)[]): void {
    for (const n of nodes) this.children.push(typeof n === 'string' ? Object.assign(new FakeNode('#text'), { text: n }) : n);
  }
  setAttribute(k: string, v: string): void {
    this.attrs.set(k, v);
  }
  addEventListener(type: string, fn: EventListener): void {
    this.handlers.set(type, [...(this.handlers.get(type) ?? []), fn]);
  }
  get firstChild(): FakeNode | null {
    return this.children[0] ?? null;
  }
  removeChild(n: FakeNode): void {
    this.children = this.children.filter((c) => c !== n);
  }
  get textContent(): string {
    return this.tag === '#text' ? this.text : this.children.map((c) => c.textContent).join('');
  }
  find(pred: (n: FakeNode) => boolean): FakeNode[] {
    const out: FakeNode[] = [];
    for (const c of this.children) {
      if (pred(c)) out.push(c);
      out.push(...c.find(pred));
    }
    return out;
  }
  cls(): string {
    return this.attrs.get('class') ?? '';
  }
}
(globalThis as { Node?: unknown }).Node = FakeNode;
(globalThis as { document?: unknown }).document = { createElement: (t: string) => new FakeNode(t), createElementNS: (_ns: string, t: string) => new FakeNode(t) };

test('homeView renders the cards, the packages, the summary, the sources and the docs link', () => {
  const report = parseReport(siteReport());
  const opened: string[] = [];
  const view = homeView({ report, hrefOf: (m) => `/m/${m}`, open: (m) => opened.push(m), docsHref: '/api/docs' }) as unknown as FakeNode;
  const cards = view.find((n) => n.cls().includes('mind-card') && n.tag === 'a');
  assert.equal(cards.length, 2);
  assert.deepEqual(cards.map((c) => c.attrs.get('href')), ['/m/sora', '/m/yui']);
  assert.ok(cards[0].textContent.includes('sora') && cards[0].textContent.includes('v0') && cards[0].textContent.includes('report #7'));
  assert.ok(cards[1].textContent.includes('pending v3'));
  assert.deepEqual(cards.map((c) => c.find((n) => n.cls().startsWith('badge'))[0]?.textContent), ['home', 'house']);
  // a plain click opens in the page; a modified click lets the link work
  let prevented = 0;
  const click = (mods: Record<string, boolean>): void => {
    for (const fn of cards[1].handlers.get('click') ?? []) fn({ preventDefault: () => prevented++, ...mods } as unknown as Event);
  };
  click({});
  click({ metaKey: true });
  assert.deepEqual(opened, ['yui']);
  assert.equal(prevented, 1);
  const text = view.textContent;
  assert.ok(text.includes('Packages (1)') && text.includes('acme.echo') && text.includes('refused: needs files'), 'the package table with the capability the operator did not allow');
  assert.ok(text.includes(`Catalog (${report.catalog.length} functors)`) && text.includes('builtin'));
  assert.ok(text.includes('/v/minds') && text.includes('connection refused') && text.includes('watched'));
  assert.ok(text.includes('xirang'), 'services');
  const links = view.find((n) => n.tag === 'a' && n.attrs.get('href') === '/api/docs');
  assert.equal(links.length, 1);
});

test('homeView without a server: plain links, no docs link, no source table', () => {
  const report = parseReport(sample);
  const view = homeView({ report, hrefOf: (m) => `m/${m}.html`, open: null, docsHref: null }) as unknown as FakeNode;
  const cards = view.find((n) => n.cls().includes('mind-card') && n.tag === 'a');
  assert.deepEqual(cards.map((c) => c.attrs.get('href')), ['m/sora.html']);
  let prevented = 0;
  for (const fn of cards[0].handlers.get('click') ?? []) fn({ preventDefault: () => prevented++ } as unknown as Event);
  assert.equal(prevented, 0, 'the link navigates to the export page');
  assert.equal(view.find((n) => n.tag === 'a' && n.attrs.get('href') === '/api/docs').length, 0);
  assert.ok(view.textContent.includes('no live source'));
  assert.ok(view.textContent.includes('No module packages are installed'));
});
