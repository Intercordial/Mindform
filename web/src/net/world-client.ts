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

const LOOPBACK_HOST = /^(localhost|127(\.\d{1,3}){3}|\[::1\])$/i;

/**
 * The server turns `?token=…` into an http-only cookie on the first response;
 * after that the token has no business in the address bar (screenshots, copied
 * links). Remove it, keep every other parameter, and never store it in JS: the
 * WebSocket and fetches are same-origin and carry the cookie.
 */
export function stripTokenFromAddress(loc: Location = window.location): void {
  if (!new URLSearchParams(loc.search).has('token')) return;
  // drop only the token; the other parameters stay exactly as they were written
  const keep = loc.search
    .slice(1)
    .split('&')
    .filter((part) => {
      const key = part.split('=')[0];
      try {
        return decodeURIComponent(key.replace(/\+/g, ' ')) !== 'token';
      } catch {
        return true;
      }
    });
  history.replaceState(history.state, '', `${loc.pathname}${keep.length ? `?${keep.join('&')}` : ''}${loc.hash}`);
}

/**
 * Resolve the world server URL: same-origin `/ws`, or a `?ws=` override. The
 * override must be encrypted (wss:) unless it points at this machine (an SSH
 * tunnel) or the page's own host: speech text and camera frames travel over it.
 */
export function resolveWorldUrl(loc: Location = window.location): string {
  const proto = loc.protocol === 'https:' ? 'wss:' : 'ws:';
  const sameOrigin = `${proto}//${loc.host}/ws`;
  const fromQuery = new URLSearchParams(loc.search).get('ws');
  if (!fromQuery) return sameOrigin;
  try {
    const u = new URL(fromQuery, loc.href);
    if (u.protocol === 'wss:' || (u.protocol === 'ws:' && (LOOPBACK_HOST.test(u.hostname) || u.host === loc.host))) {
      return u.href;
    }
    console.warn('[world] ignoring ?ws=: use wss://, or ws:// to localhost (SSH tunnel)');
  } catch {
    console.warn('[world] ignoring an invalid ?ws= URL');
  }
  return sameOrigin;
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

  /** Connect (again). Idempotent: a previous socket and any pending retry are dropped first. */
  start(): void {
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.dropSocket();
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
    this.connect();
  }

  private setState(s: ConnectionState): void {
    this.state = s;
    this.opts.onState?.(s);
  }

  /** Forget the current socket: its handlers check identity and go quiet. */
  private dropSocket(): void {
    window.clearTimeout(this.timer);
    const old = this.ws;
    this.ws = null;
    if (old && old.readyState !== WebSocket.CLOSED) old.close();
  }

  private connect(): void {
    this.dropSocket();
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
      if (this.ws !== ws) return; // superseded by a newer start()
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
      if (this.ws !== ws) return;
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
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(() => this.connect(), delay);
  }
}
