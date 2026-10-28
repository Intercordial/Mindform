// Tests of src/modules/live.ts: the SSE client's state machine with a fake EventSource and fake timers —
// connect, report and source events, drop and backoff, offline after repeated failures, resync on reconnect,
// pause and resume.  cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LiveClient, connLabel, homeOf, houseOf, seqOf, type ConnState, type EventSourceLike } from '../src/modules/live.ts';

class FakeSource implements EventSourceLike {
  listeners = new Map<string, ((e: { data?: string }) => void)[]>();
  closed = false;
  readonly url: string;
  constructor(url: string) {
    this.url = url;
  }
  addEventListener(type: string, fn: (e: { data?: string }) => void): void {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  close(): void {
    this.closed = true;
  }
  emit(type: string, data?: string): void {
    for (const fn of this.listeners.get(type) ?? []) fn({ data });
  }
}

function harness(opts: { offlineAfter?: number } = {}) {
  const sources: FakeSource[] = [];
  const timers: { fn: () => void; ms: number; id: number }[] = [];
  let nextId = 1;
  const states: ConnState[] = [];
  const reports: (number | null)[] = [];
  const houses: unknown[] = [];
  const homes: unknown[] = [];
  const client = new LiveClient(
    '/events',
    { report: (s) => reports.push(s), source: (h, home) => (houses.push(h), homes.push(home)), state: (s) => states.push(s) },
    {
      open: (url) => {
        const s = new FakeSource(url);
        sources.push(s);
        return s;
      },
      setTimeout: (fn, ms) => {
        const id = nextId++;
        timers.push({ fn, ms, id });
        return id;
      },
      clearTimeout: (id) => {
        const i = timers.findIndex((t) => t.id === id);
        if (i >= 0) timers.splice(i, 1);
      },
      baseMs: 1000,
      maxMs: 8000,
      offlineAfter: opts.offlineAfter ?? 3,
    },
  );
  const fire = (): number => {
    const t = timers.shift();
    if (!t) throw new Error('no timer pending');
    t.fn();
    return t.ms;
  };
  return { client, sources, timers, states, reports, houses, homes, fire, last: () => sources[sources.length - 1] };
}

test('connect, report and source events reach the page; a repeated seq is skipped', () => {
  const t = harness();
  t.client.start();
  assert.deepEqual(t.states, ['connecting']);
  assert.equal(t.sources.length, 1);
  assert.equal(t.last().url, '/events');
  t.last().emit('open');
  assert.deepEqual(t.states, ['connecting', 'connected']);
  t.last().emit('report', '{"seq": 3}');
  t.last().emit('report', '{"seq": 3}');
  t.last().emit('report', '{"seq": 4}');
  assert.deepEqual(t.reports, [3, 4]);
  t.last().emit('ping');
  t.last().emit('source', '{"house": {"url": "http://127.0.0.1:8770", "ok": false, "error": "refused"}}');
  t.last().emit('source', '{"house": null}');
  assert.deepEqual(t.houses, [{ url: 'http://127.0.0.1:8770', ok: false, error: 'refused' }, null]);
  assert.equal(t.client.lastSeq, 4);
});

test('a drop reconnects with exponential backoff, says offline after repeated failures, resyncs on reconnect', () => {
  const t = harness({ offlineAfter: 3 });
  t.client.start();
  t.last().emit('open');
  t.last().emit('error');
  assert.ok(t.sources[0].closed, 'the failed source is closed');
  assert.equal(t.client.state, 'reconnecting');
  assert.equal(t.timers.length, 1);
  assert.equal(t.fire(), 1000, 'first retry after 1 s');
  assert.equal(t.sources.length, 2);
  t.last().emit('error');
  assert.equal(t.fire(), 2000, 'then 2 s');
  t.last().emit('error');
  assert.equal(t.client.state, 'offline', 'three failures in a row: offline');
  assert.equal(t.fire(), 4000);
  t.last().emit('error');
  assert.equal(t.fire(), 8000);
  t.last().emit('error');
  assert.equal(t.fire(), 8000, 'capped');
  assert.equal(t.sources.length, 6);
  t.last().emit('open');
  assert.equal(t.client.state, 'connected');
  assert.equal(t.client.failures, 0);
  assert.deepEqual(t.reports, [null], 'a reconnect asks the page to refetch (a change may have passed)');
  assert.deepEqual(t.states, ['connecting', 'connected', 'reconnecting', 'offline', 'connected']);
});

test('events from a source that was replaced are ignored; retryNow skips the wait', () => {
  const t = harness();
  t.client.start();
  const first = t.last();
  first.emit('open');
  first.emit('error');
  first.emit('report', '{"seq": 9}');
  assert.deepEqual(t.reports, [], 'a closed source says nothing');
  t.client.retryNow();
  assert.equal(t.timers.length, 0, 'the pending backoff is cancelled');
  assert.equal(t.sources.length, 2);
  t.client.retryNow();
  assert.equal(t.sources.length, 2, 'while a source is open retryNow does nothing');
});

test('pause stops the stream and the page can resume; stop resets', () => {
  const t = harness();
  t.client.start();
  t.last().emit('open');
  t.client.pause();
  assert.ok(t.last().closed);
  assert.equal(t.client.state, 'paused');
  t.client.retryNow();
  assert.equal(t.sources.length, 1, 'paused stays paused');
  t.client.start();
  assert.equal(t.client.state, 'reconnecting', 'a resume after a connection says reconnecting until open');
  t.last().emit('open');
  assert.equal(t.client.state, 'connected');
  assert.deepEqual(t.reports, [null]);
  t.client.stop();
  assert.equal(t.client.state, 'off');
  assert.ok(t.last().closed);
});

test('a constructor that throws counts as a failure', () => {
  const states: ConnState[] = [];
  const timers: (() => void)[] = [];
  const client = new LiveClient('/events', { report: () => undefined, source: () => undefined, state: (s) => states.push(s) }, {
    open: () => {
      throw new Error('no EventSource here');
    },
    setTimeout: (fn) => {
      timers.push(fn);
      return 1;
    },
    clearTimeout: () => undefined,
    offlineAfter: 2,
  });
  client.start();
  assert.deepEqual(states, ['connecting', 'reconnecting']);
  timers.shift()!();
  assert.equal(client.state, 'offline');
});

test('parsers and labels', () => {
  assert.equal(seqOf('{"seq": 12}'), 12);
  assert.equal(seqOf('{"seq": "12"}'), null);
  assert.equal(seqOf('nope'), null);
  assert.equal(seqOf(undefined), null);
  assert.deepEqual(houseOf('{"house": {"url": "u", "ok": true}}'), { url: 'u', ok: true, error: null });
  assert.equal(houseOf('{"house": null}'), null);
  assert.equal(houseOf('{}'), null);
  assert.deepEqual(homeOf('{"home": {"minds_dir": "/m", "ok": false, "error": "x"}, "house": null}'), { minds_dir: '/m', ok: false });
  assert.equal(homeOf('{"house": null}'), undefined, 'absent: the page keeps the home it has');
  assert.equal(connLabel('connected'), 'live');
  assert.equal(connLabel('off'), '');
  assert.equal(connLabel('offline'), 'offline');
});

test('after a server restart the counter starts again: the same seq is not taken for a repeat', () => {
  const t = harness();
  t.client.start();
  t.last().emit('open');
  t.last().emit('report', '{"seq": 1}'); // the hello on connecting
  t.last().emit('report', '{"seq": 2}');
  t.last().emit('error'); // the server restarts: its seq is 1 again and grows to 2 with the first change
  t.fire();
  t.last().emit('open'); // (its hello may be lost or come from a server without one)
  t.last().emit('report', '{"seq": 2}');
  assert.deepEqual(t.reports, [1, 2, null, 2]);
});

test('a source event carries the home source too', () => {
  const t = harness();
  t.client.start();
  t.last().emit('open');
  t.last().emit('source', '{"home": {"minds_dir": "/m", "ok": false, "error": "PermissionError"}, "house": null}');
  assert.deepEqual(t.houses, [null]);
  assert.deepEqual(t.homes, [{ minds_dir: '/m', ok: false }]);
});
