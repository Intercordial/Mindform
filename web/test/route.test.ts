// Tests of src/modules/route.ts: the location <-> state round trips when served (pathname + query), the
// hash form of an embedded page, the links between an export's pages, and the diff ref forms.
//   cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { defaultView, detectWhere, parseRoute, refFromUrl, refToUrl, routeHref, type RouteState, type Where } from '../src/modules/route.ts';

const SERVED: Where = { routing: 'path', exportPage: null };
const ARTIFACT: Where = { routing: 'hash', exportPage: null };
const INDEX: Where = { routing: 'hash', exportPage: 'index' };
const MINDPAGE: Where = { routing: 'hash', exportPage: 'mind' };

const rs = (over: Partial<RouteState>): RouteState => ({ view: 'instances', mind: 'sora', select: [], mode: 'selection', a: null, b: null, theme: null, extra: {}, ...over });

function loc(href: string): { pathname: string; search: string; hash: string } {
  const u = new URL(href, 'http://h/');
  return { pathname: u.pathname, search: u.search, hash: u.hash };
}

test('served: pathname routing parses and serializes back', () => {
  assert.deepEqual(parseRoute(loc('/'), SERVED), rs({ view: 'home', mind: null }));
  assert.deepEqual(parseRoute(loc('/m/sora'), SERVED), rs({}));
  assert.deepEqual(parseRoute(loc('/m/sora/'), SERVED), rs({}));
  assert.deepEqual(parseRoute(loc('/m/sora?view=types&select=functor:social,harness&mode=rests'), SERVED), rs({ view: 'types', select: ['functor:social', 'harness'], mode: 'rests' }));
  assert.deepEqual(parseRoute(loc('/diff?a=sora@2&b=yui'), SERVED), rs({ view: 'diff', mind: null, a: 'sora@2', b: 'yui' }));
  assert.deepEqual(parseRoute(loc('/m/a%20b?theme=dark&token=t1&src=/x.json'), SERVED), rs({ mind: 'a b', theme: 'dark', extra: { token: 't1', src: '/x.json' } }));
  // a view that needs a mind, without one, is the home
  assert.equal(parseRoute(loc('/?view=types'), SERVED).view, 'home');
  // unknown values fall back
  assert.deepEqual(parseRoute(loc('/m/sora?view=nope&mode=nope&theme=blue'), SERVED), rs({}));
  for (const href of ['/', '/m/sora', '/m/sora?view=types', '/m/sora?select=harness&mode=used', '/diff?a=sora%402&b=yui', '/m/a%20b?theme=dark', '/m/sora?view=packages', '/m/sora?select=a%2Cb&token=t1']) {
    const parsed = parseRoute(loc(href), SERVED);
    assert.equal(routeHref(parsed, SERVED), href, `round trip of ${href}`);
  }
});

test('served: the home drops the selection, the mode and the mind; the diff drops the mind', () => {
  assert.equal(routeHref(rs({ view: 'home', select: ['x'], mode: 'rests' }), SERVED), '/');
  assert.equal(routeHref(rs({ view: 'diff', a: 'sora', b: 'sora@scenario' }), SERVED), '/diff?a=sora&b=sora%40scenario');
  assert.equal(routeHref(rs({ view: 'packages', mode: 'rests' }), SERVED), '/m/sora?view=packages');
  assert.equal(routeHref(rs({ view: 'instances', mind: null }), SERVED), '/');
});

test('embedded: the state lives in the hash in query-string form; the hash wins over the query', () => {
  assert.deepEqual(parseRoute(loc('/x.html#mind=yui&view=types&select=harness'), ARTIFACT), rs({ mind: 'yui', view: 'types', select: ['harness'] }));
  assert.deepEqual(parseRoute(loc('/x.html?mind=yui&view=diff#view=types'), ARTIFACT), rs({ mind: 'yui', view: 'types' }));
  assert.deepEqual(parseRoute(loc('/x.html'), ARTIFACT), rs({ mind: null }));
  assert.equal(defaultView(ARTIFACT, null), 'instances', 'the artifact opens on the board as before');
  assert.equal(routeHref(rs({}), ARTIFACT), '#mind=sora');
  assert.equal(routeHref(rs({ view: 'home' }), ARTIFACT), '#view=home');
  assert.equal(routeHref(rs({ view: 'types', select: ['a', 'b'], mode: 'used' }), ARTIFACT), '#mind=sora&view=types&select=a%2Cb&mode=used');
  for (const hash of ['#mind=sora', '#view=home', '#view=diff&a=sora&b=sora%402', '#mind=yui&select=x&theme=light']) {
    assert.equal(routeHref(parseRoute(loc(`/x.html${hash}`), ARTIFACT), ARTIFACT), hash, `round trip of ${hash}`);
  }
  // a plain hash (an anchor) is not state
  assert.deepEqual(parseRoute(loc('/x.html#top'), ARTIFACT), rs({ mind: null }));
});

test('export: the index links to m/<mind>.html, a mind page links back with ../index.html', () => {
  assert.equal(defaultView(INDEX, null), 'home');
  assert.equal(defaultView(MINDPAGE, 'sora'), 'instances');
  assert.equal(routeHref(rs({ view: 'home' }), INDEX), '');
  assert.equal(routeHref(rs({ view: 'instances', mind: 'sora' }), INDEX), 'm/sora.html');
  assert.equal(routeHref(rs({ view: 'types', mind: 'a b', select: ['harness'] }), INDEX), 'm/a%20b.html#view=types&select=harness');
  assert.equal(routeHref(rs({ view: 'diff', a: 'sora', b: 'yui' }), INDEX), '#view=diff&a=sora&b=yui', 'the index holds every mind: a diff stays on it');
  assert.equal(routeHref(rs({ view: 'home' }), MINDPAGE, 'sora'), '../index.html');
  assert.equal(routeHref(rs({ view: 'diff', a: 'sora@1', b: 'sora' }), MINDPAGE, 'sora'), '../index.html#view=diff&a=sora%401&b=sora');
  assert.equal(routeHref(rs({ view: 'types' }), MINDPAGE, 'sora'), '#view=types', 'its own mind: on the page');
  assert.equal(routeHref(rs({ view: 'types', mind: 'yui' }), MINDPAGE, 'sora'), 'yui.html#view=types', 'another mind: its page');
  // the mind page's own mind comes from the page, not the URL
  assert.deepEqual(parseRoute(loc('/m/sora.html#view=types'), MINDPAGE, 'sora'), rs({ view: 'types' }));
  assert.deepEqual(parseRoute(loc('/m/sora.html'), MINDPAGE, 'sora'), rs({}));
});

test('diff refs: page keys <-> URL form', () => {
  assert.equal(refToUrl('mind:sora'), 'sora');
  assert.equal(refToUrl('design:sora:2'), 'sora@2');
  assert.equal(refToUrl('genome:sora:2'), 'sora@2');
  assert.equal(refToUrl('scenario:sora'), 'sora@scenario');
  assert.equal(refToUrl(null), null);
  assert.equal(refToUrl('junk'), null);
  assert.equal(refFromUrl('sora', null), 'mind:sora');
  assert.equal(refFromUrl('sora@2', null), 'design:sora:2');
  assert.equal(refFromUrl('sora@scenario', null), 'scenario:sora');
  assert.equal(refFromUrl('scenario', 'yui'), 'scenario:yui');
  assert.equal(refFromUrl('scenario', null), null);
  assert.equal(refFromUrl('sora@x', null), null);
  assert.equal(refFromUrl('@2', null), null);
  for (const k of ['mind:sora', 'design:sora:7', 'scenario:sora']) assert.equal(refFromUrl(refToUrl(k), null), k);
});

test('detectWhere: served, artifact (embedded report), export pages, file://', () => {
  const doc = (report: boolean, exp?: string): Parameters<typeof detectWhere>[0] => ({
    getElementById: (id: string) => (report && id === 'report' ? {} : null),
    documentElement: { dataset: (exp === undefined ? {} : { export: exp }) as DOMStringMap },
  });
  assert.deepEqual(detectWhere(doc(false), 'http:'), SERVED);
  assert.deepEqual(detectWhere(doc(true), 'https:'), ARTIFACT);
  assert.deepEqual(detectWhere(doc(false), 'file:'), ARTIFACT);
  assert.deepEqual(detectWhere(doc(true, ''), 'file:'), INDEX);
  assert.deepEqual(detectWhere(doc(true, 'index'), 'https:'), INDEX);
  assert.deepEqual(detectWhere(doc(true, 'mind'), 'https:'), MINDPAGE);
});
