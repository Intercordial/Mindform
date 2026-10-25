import { parseServerMsg, type ClientMsg, type ServerMsg } from '../protocol';

export type ConnectionState =
  | { kind: 'connecting'; attempt: number }
  | { kind: 'open' }
  | { kind: 'waiting'; retryAt: number; attempt: number };

export interface WorldClientOptions {
  url: string;
  name: string;
  onMessage: (msg: ServerMsg) => void;
  onState?: (state: ConnectionState) => void;
  /** After every (re)connect and `hello`: resend per-viewer state such as `audio_on`. */
  onOpen?: () => void;
}

const MIN_DELAY = 500;
const MAX_DELAY = 15_000;

/** Resolve the world server URL: `?ws=` query parameter, else same-origin `/ws`. */
export function resolveWorldUrl(loc: Location = window.location): string {
  const fromQuery = new URLSearchParams(loc.search).get('ws');
  if (fromQuery) return fromQuery;
  const proto = loc.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${loc.host}/ws`;
}

/**
 * HTTP base of the world server that serves `wsUrl` (for /voice/config and
 * /audio/*): `ws://host:8770/ws` -> `http://host:8770/`. Same origin by default.
 */
export function resolveHttpBase(wsUrl: string, loc: Location = window.location): string {
  try {
    const u = new URL(wsUrl, loc.href);
    u.protocol = u.protocol === 'wss:' ? 'https:' : u.protocol === 'ws:' ? 'http:' : u.protocol;
    u.pathname = u.pathname.replace(/ws\/?$/, '');
    u.search = '';
    u.hash = '';
    return u.href;
  } catch {
    return new URL('./', loc.href).href;
  }
}

/**
 * WebSocket connection to the world environment, reconnecting with
 * exponential backoff (with jitter). Messages sent while disconnected are
 * dropped: the room is live, and replaying stale speech would be wrong.
 */
export class WorldClient {
  private ws: WebSocket | null = null;
  private attempt = 0;
  private timer: number | undefined;
  private stopped = false;
  private state: ConnectionState = { kind: 'connecting', attempt: 0 };

  constructor(private readonly opts: WorldClientOptions) {}

  start(): void {
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    window.clearTimeout(this.timer);
    this.ws?.close();
    this.ws = null;
  }

  get connection(): ConnectionState {
    return this.state;
  }

  /** Returns false when the message could not be sent (not connected). */
  send(msg: ClientMsg): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(msg));
    return true;
  }

  /** Skip the remaining backoff and try again now. */
  retryNow(): void {
    if (this.state.kind !== 'waiting') return;
    window.clearTimeout(this.timer);
    this.connect();
  }

  private setState(s: ConnectionState): void {
    this.state = s;
    this.opts.onState?.(s);
  }

  private connect(): void {
    if (this.stopped) return;
    this.setState({ kind: 'connecting', attempt: this.attempt });
    let ws: WebSocket;
    try {
      ws = new WebSocket(this.opts.url);
    } catch (err) {
      console.warn('[world] bad websocket url', this.opts.url, err);
      this.scheduleRetry();
      return;
    }
    this.ws = ws;
    ws.addEventListener('open', () => {
      this.attempt = 0;
      this.setState({ kind: 'open' });
      ws.send(JSON.stringify({ type: 'hello', role: 'viewer', name: this.opts.name } satisfies ClientMsg));
      try {
        this.opts.onOpen?.();
      } catch (err) {
        console.error('[world] onOpen failed', err);
      }
    });
    ws.addEventListener('message', (ev) => {
      if (typeof ev.data !== 'string') return; // the protocol is JSON text only
      const msg = parseServerMsg(ev.data);
      if (!msg) {
        console.warn('[world] ignoring unrecognised message', ev.data.slice(0, 200));
        return;
      }
      try {
        this.opts.onMessage(msg);
      } catch (err) {
        console.error('[world] error handling', msg.type, err);
      }
    });
    ws.addEventListener('close', () => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.scheduleRetry();
    });
    // 'error' is always followed by 'close'; nothing extra to do here.
  }

  private scheduleRetry(): void {
    if (this.stopped) return;
    const base = Math.min(MAX_DELAY, MIN_DELAY * 2 ** this.attempt);
    const delay = base * (0.75 + Math.random() * 0.5);
    this.attempt += 1;
    const retryAt = Date.now() + delay;
    this.setState({ kind: 'waiting', retryAt, attempt: this.attempt });
    this.timer = window.setTimeout(() => this.connect(), delay);
  }
}
