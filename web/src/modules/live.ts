// The live client (docs/design/M11.md §10.3): an EventSource on the site's `/events`. The server sends
// `report` ({seq}) when the report changed and once on connecting, `source` ({home, house}) when a source came,
// went or failed, and `ping`. The page refetches on `report` (and after a reconnect, since a change may have passed
// while the connection was down). Reconnects are ours, with exponential backoff, so the top bar can say "reconnecting" and, after
// several failures, "offline" — the state machine is pure enough to test with a fake EventSource and timers.

export type ConnState = 'off' | 'connecting' | 'connected' | 'reconnecting' | 'offline' | 'paused';

export interface HouseSource {
  url: string;
  ok: boolean;
  error: string | null;
}

export interface HomeState {
  minds_dir: string;
  ok: boolean;
}

export interface LiveHandlers {
  /** The report changed on the server (`seq` from the event), or the connection came back (`seq` null). */
  report(seq: number | null): void;
  /** `home` is absent when the event does not carry it (the page keeps what it has). */
  source(house: HouseSource | null, home?: HomeState): void;
  state(s: ConnState): void;
}

/** The slice of EventSource the client uses (a fake stands in for it in tests). */
export interface EventSourceLike {
  addEventListener(type: string, fn: (e: { data?: string }) => void): void;
  close(): void;
}

export interface LiveOptions {
  open?: (url: string) => EventSourceLike;
  setTimeout?: (fn: () => void, ms: number) => unknown;
  clearTimeout?: (id: unknown) => void;
  baseMs?: number; // first retry delay (default 1 s)
  maxMs?: number; // the longest delay (default 30 s)
  offlineAfter?: number; // failures in a row before the state says 'offline' (default 4)
}

export class LiveClient {
  readonly url: string;
  state: ConnState = 'off';
  failures = 0;
  lastSeq: number | null = null;
  private readonly handlers: LiveHandlers;
  private es: EventSourceLike | null = null;
  private timer: unknown = null;
  private everConnected = false;
  private readonly opts: Required<LiveOptions>;

  constructor(url: string, handlers: LiveHandlers, opts: LiveOptions = {}) {
    this.url = url;
    this.handlers = handlers;
    this.opts = {
      open: opts.open ?? ((u) => new EventSource(u)),
      setTimeout: opts.setTimeout ?? ((fn, ms) => setTimeout(fn, ms)),
      clearTimeout: opts.clearTimeout ?? ((id) => clearTimeout(id as number)),
      baseMs: opts.baseMs ?? 1000,
      maxMs: opts.maxMs ?? 30_000,
      offlineAfter: opts.offlineAfter ?? 4,
    };
  }

  start(): void {
    if (this.es) return;
    this.cancelTimer();
    this.set(this.everConnected ? 'reconnecting' : 'connecting');
    this.connect();
  }

  /** Stop and say so: the page loaded a report by hand and does not want it replaced. */
  pause(): void {
    this.stop();
    this.set('paused');
  }

  stop(): void {
    this.cancelTimer();
    if (this.es) {
      this.es.close();
      this.es = null;
    }
    this.failures = 0;
    this.set('off');
  }

  /** The tab came back (visibility, `online`): skip the rest of a backoff wait. */
  retryNow(): void {
    if (this.es || this.state === 'off' || this.state === 'paused') return;
    this.cancelTimer();
    this.connect();
  }

  /** The delay before the next attempt, for the n-th failure in a row. */
  backoff(failures: number): number {
    return Math.min(this.opts.maxMs, this.opts.baseMs * 2 ** Math.max(0, failures - 1));
  }

  private connect(): void {
    let es: EventSourceLike;
    try {
      es = this.opts.open(this.url);
    } catch {
      this.onError();
      return;
    }
    this.es = es;
    es.addEventListener('open', () => {
      if (this.es !== es) return;
      const reconnected = this.everConnected;
      this.everConnected = true;
      this.failures = 0;
      this.lastSeq = null; // a restarted server counts from the start again; its first `report` is fetched
      this.set('connected');
      if (reconnected) this.handlers.report(null);
    });
    es.addEventListener('error', () => {
      if (this.es !== es) return;
      this.onError();
    });
    es.addEventListener('report', (e) => {
      if (this.es !== es) return;
      const seq = seqOf(e.data);
      if (seq !== null && seq === this.lastSeq) return;
      if (seq !== null) this.lastSeq = seq;
      this.handlers.report(seq);
    });
    es.addEventListener('source', (e) => {
      if (this.es !== es) return;
      this.handlers.source(houseOf(e.data), homeOf(e.data));
    });
  }

  private onError(): void {
    if (this.es) {
      this.es.close();
      this.es = null;
    }
    this.failures += 1;
    this.set(this.failures >= this.opts.offlineAfter ? 'offline' : 'reconnecting');
    this.cancelTimer();
    this.timer = this.opts.setTimeout(() => {
      this.timer = null;
      this.connect();
    }, this.backoff(this.failures));
  }

  private cancelTimer(): void {
    if (this.timer !== null) {
      this.opts.clearTimeout(this.timer);
      this.timer = null;
    }
  }

  private set(s: ConnState): void {
    if (s === this.state) return;
    this.state = s;
    this.handlers.state(s);
  }
}

export function seqOf(data: string | undefined): number | null {
  try {
    const v = (JSON.parse(data ?? '') as { seq?: unknown }).seq;
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  } catch {
    return null;
  }
}

export function homeOf(data: string | undefined): HomeState | undefined {
  try {
    const h = (JSON.parse(data ?? '') as { home?: unknown }).home;
    if (!h || typeof h !== 'object') return undefined;
    const o = h as Record<string, unknown>;
    return { minds_dir: typeof o.minds_dir === 'string' ? o.minds_dir : '', ok: Boolean(o.ok) };
  } catch {
    return undefined;
  }
}

export function houseOf(data: string | undefined): HouseSource | null {
  try {
    const h = (JSON.parse(data ?? '') as { house?: unknown }).house;
    if (!h || typeof h !== 'object') return null;
    const o = h as Record<string, unknown>;
    return { url: typeof o.url === 'string' ? o.url : '', ok: Boolean(o.ok), error: o.error == null ? null : String(o.error) };
  } catch {
    return null;
  }
}

/** The dot's label in the top bar. */
export function connLabel(s: ConnState): string {
  return { off: '', connecting: 'connecting', connected: 'live', reconnecting: 'reconnecting', offline: 'offline', paused: 'paused' }[s];
}
