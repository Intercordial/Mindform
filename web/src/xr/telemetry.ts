import { QUALITY } from '../world/quality';
import { CANVAS_UPLOAD } from './labels';
import type { XRContext, XRModule } from './types';

/** What the panel's debug page shows (`Telemetry.snapshot()`). */
export interface TelemetrySnapshot {
  fps: number;
  /** Frame times over the last window, milliseconds. */
  p50: number;
  p95: number;
  max: number;
  /** Per frame (both eyes and every extra pass). */
  calls: number;
  triangles: number;
  framebuffer: [number, number] | null;
  /** Requested framebuffer scale (`?xrscale=` or the default) and the device's native one. */
  scale: string;
  nativeScale: number | null;
  features: string[];
  inputs: string[];
  audio: string;
  quality: string;
  canvas: string;
}

interface LogEntry {
  level: 'error' | 'warn';
  msg: string;
  stack?: string;
  t: number;
}

const MAX_MSG = 500;
const MAX_STACK = 1500;
const BATCH = 20;
/**
 * Encoded size of one `log` batch's entries: the server keeps an event's data
 * whole only up to 16 KB (beyond that it clips the long strings, or writes a
 * truncation marker), so batches stay well below that. One entry is at most
 * ~6 KB (2000 UTF-16 units of 3-byte text).
 */
const BATCH_BYTES = 12 * 1024;
/** Log entries waiting to be sent; beyond this they are counted, not kept. */
const MAX_QUEUED = 200;
const FRAMES_EVERY_MS = 2000;
const INPUTS_EVERY_MS = 500;
const RING = 1024;

/**
 * Never let a token, a host name or an address out: `token=...` is blanked
 * and URL origins are dropped (paths stay, they help with stacks).
 */
export function scrub(s: string): string {
  return s.replace(/token=[^&\s'"#]*/gi, 'token=…').replace(/\b(?:https?|wss?|blob):\/\/[^/\s'")]+/gi, '');
}

const utf8 = new TextEncoder();

function clip(s: string, max: number): string {
  return s.length > max ? `${s.slice(0, max - 1)}…` : s;
}

function describe(v: unknown): string {
  if (v instanceof Error) return `${v.name}: ${v.message}`;
  if (typeof v === 'string') return v;
  try {
    return JSON.stringify(v) ?? String(v);
  } catch {
    return String(v);
  }
}

function describeInput(s: XRInputSource): string {
  return `${s.targetRayMode}/${s.handedness}${s.hand ? '/hand' : ''}${s.gamepad ? '/pad' : ''}[${s.profiles.join(',')}]`;
}

/**
 * `?debug=1` telemetry: console errors and warnings, uncaught errors, the
 * session's features and layers, input sources, frame statistics and audio
 * state go to the world server as `xr_debug` (written to runs/xr/, never to
 * the minds). Also the `reload` hook: a newer build reloads the page, or
 * while immersed offers [刷新] on the panel.
 */
export class Telemetry implements XRModule {
  private readonly on: boolean;
  private session: XRSession | null = null;
  private readonly queue: LogEntry[] = [];
  private dropped = 0;
  /** Set while sending, so a warning raised by sending is not captured again. */
  private busy = false;
  private immersiveVr: boolean | null = null;

  // frame statistics (preallocated: update() runs every frame)
  private readonly ring = new Float32Array(RING);
  private readonly sorted = new Float32Array(RING);
  private n = 0;
  private windowStart = 0;
  private lastFrame = 0;
  private calls = 0;
  private triangles = 0;
  private autoReset = true;
  private stats = { fps: 0, p50: 0, p95: 0, max: 0, calls: 0, triangles: 0 };
  private inputsDirty = false;
  private inputsAt = 0;
  private audioCtx: AudioContext | null = null;
  private canvasReported = 'unchecked';
  private sessionInfo: { framebuffer: [number, number] | null; nativeScale: number | null; features: string[] } = {
    framebuffer: null,
    nativeScale: null,
    features: [],
  };

  /** A newer build is on the server and the owner is immersed: the panel offers [刷新]. */
  reloadPending = false;

  constructor(private readonly ctx: XRContext) {
    this.on = ctx.debug;
    ctx.feed.onReload(() => this.onReload());
    if (!this.on) return;
    this.captureConsole();
    window.addEventListener('error', (e) => {
      const err = e.error as unknown;
      this.capture('error', [e.message || describe(err)], err instanceof Error ? err : null);
    });
    window.addEventListener('unhandledrejection', (e) => {
      const r = e.reason as unknown;
      this.capture('error', ['unhandled rejection:', describe(r)], r instanceof Error ? r : null);
    });
    document.addEventListener('visibilitychange', () => this.send('visibility', { state: document.visibilityState }));
    // after the client's own `hello` (its open handler sends that right after announcing the state)
    ctx.feed.onConnection((s) => {
      if (s.kind === 'open') queueMicrotask(() => this.hello());
    });
    window.setInterval(() => this.flush(), 1000);
    navigator.xr
      ?.isSessionSupported('immersive-vr')
      .then((ok) => {
        this.immersiveVr = ok;
      })
      .catch(() => {
        this.immersiveVr = false;
      });
  }

  // ---- lifecycle -------------------------------------------------------------------

  start(session: XRSession): void {
    if (!this.on) return;
    this.session = session;
    const info = this.ctx.renderer.info;
    this.autoReset = info.autoReset;
    info.autoReset = false; // several renders per frame (eyes, reflection): counted together, reset in update()
    info.reset();
    this.n = 0;
    this.lastFrame = 0;
    this.windowStart = performance.now();
    this.calls = this.triangles = 0;
    session.addEventListener('inputsourceschange', this.onInputs);
    session.addEventListener('visibilitychange', this.onSessionVisibility);
    this.send('session', this.describeSession(session));
  }

  end(): void {
    if (!this.on) return;
    this.ctx.renderer.info.autoReset = this.autoReset;
    const s = this.session;
    if (s) {
      s.removeEventListener('inputsourceschange', this.onInputs);
      s.removeEventListener('visibilitychange', this.onSessionVisibility);
    }
    this.session = null;
    this.send('session_end', { frames: this.stats });
  }

  update(): void {
    if (!this.on || !this.session) return;
    const t = performance.now();
    if (this.lastFrame) {
      this.ring[this.n % RING] = t - this.lastFrame;
      this.n++;
    }
    this.lastFrame = t;
    const info = this.ctx.renderer.info;
    // the counts since the last update: the whole previous frame
    this.calls += info.render.calls;
    this.triangles += info.render.triangles;
    info.reset();
    if (!this.audioCtx && this.ctx.media.player.context) {
      this.audioCtx = this.ctx.media.player.context;
      this.audioCtx.addEventListener('statechange', this.onAudioState);
      this.onAudioState();
    }
    if (this.inputsDirty && t - this.inputsAt >= INPUTS_EVERY_MS) this.sendInputs(t);
    if (CANVAS_UPLOAD.check !== this.canvasReported) {
      this.canvasReported = CANVAS_UPLOAD.check;
      this.send('canvas', { check: CANVAS_UPLOAD.check, mode: CANVAS_UPLOAD.mode });
    }
    if (t - this.windowStart >= FRAMES_EVERY_MS) this.sendFrames(t);
  }

  /** For the panel's debug page. */
  snapshot(): TelemetrySnapshot {
    const s = this.session;
    return {
      ...this.stats,
      framebuffer: this.sessionInfo.framebuffer,
      scale: this.ctx.params.get('xrscale') ?? 'default',
      nativeScale: this.sessionInfo.nativeScale,
      features: this.sessionInfo.features,
      inputs: s ? Array.from(s.inputSources, describeInput) : [],
      audio: this.ctx.media.player.context?.state ?? 'none',
      quality: QUALITY.level,
      canvas: `${CANVAS_UPLOAD.check}/${CANVAS_UPLOAD.mode}`,
    };
  }

  /** The panel's [刷新]: leave the session, then load the new build. */
  reloadNow(): void {
    this.ctx.exit();
    window.setTimeout(() => location.reload(), 300);
  }

  // ---- events ------------------------------------------------------------------------

  private onReload(): void {
    if (this.ctx.renderer.xr.isPresenting) this.reloadPending = true;
    else location.reload();
  }

  private hello(): void {
    this.send('hello', {
      ua: navigator.userAgent,
      // the path only: the query or the full address could carry the access token
      path: location.pathname,
      screen: [screen.width, screen.height],
      dpr: window.devicePixelRatio,
      xr: !!navigator.xr,
      immersive_vr: this.immersiveVr,
      quality: QUALITY.level,
    });
  }

  private readonly onInputs = (): void => {
    this.inputsDirty = true;
  };

  private readonly onSessionVisibility = (): void => {
    this.send('xr_visibility', { state: this.session?.visibilityState ?? 'none' });
  };

  private readonly onAudioState = (): void => {
    this.send('audio', { state: this.audioCtx?.state ?? 'none' });
  };

  private sendInputs(t: number): void {
    this.inputsDirty = false;
    this.inputsAt = t;
    const s = this.session;
    this.send('inputs', { now: s ? Array.from(s.inputSources, describeInput) : [] });
  }

  private sendFrames(t: number): void {
    const n = Math.min(this.n, RING);
    const frames = Math.max(1, this.n);
    if (n > 0) {
      this.sorted.set(this.ring.subarray(0, n));
      const sorted = this.sorted.subarray(0, n).sort();
      const at = (q: number) => sorted[Math.min(n - 1, Math.floor(q * n))];
      this.stats = {
        fps: Math.round((this.n / ((t - this.windowStart) / 1000)) * 10) / 10,
        p50: round1(at(0.5)),
        p95: round1(at(0.95)),
        max: round1(sorted[n - 1]),
        calls: Math.round(this.calls / frames),
        triangles: Math.round(this.triangles / frames),
      };
    }
    this.send('frames', { n: this.n, ...this.stats });
    this.n = 0;
    this.calls = this.triangles = 0;
    this.windowStart = t;
  }

  private describeSession(session: XRSession): Record<string, unknown> {
    const { renderer } = this.ctx;
    const data: Record<string, unknown> = {};
    const s = session as XRSession & { enabledFeatures?: readonly string[]; frameRate?: number; supportedFrameRates?: Float32Array; interactionMode?: string };
    const safe = (key: string, fn: () => unknown) => {
      try {
        data[key] = fn();
      } catch (err) {
        data[key] = `error: ${describe(err)}`;
      }
    };
    safe('enabledFeatures', () => (s.enabledFeatures ? [...s.enabledFeatures] : null));
    safe('environmentBlendMode', () => s.environmentBlendMode ?? null);
    safe('interactionMode', () => s.interactionMode ?? null);
    safe('visibilityState', () => s.visibilityState);
    safe('frameRate', () => s.frameRate ?? null);
    safe('supportedFrameRates', () => (s.supportedFrameRates ? Array.from(s.supportedFrameRates) : null));
    safe('inputs', () => Array.from(s.inputSources, describeInput));
    safe('framebuffer', () => {
      const layer = renderer.xr.getBaseLayer() as (XRWebGLLayer | XRProjectionLayer | null);
      if (!layer) return null;
      return 'framebufferWidth' in layer ? [layer.framebufferWidth, layer.framebufferHeight] : [layer.textureWidth, layer.textureHeight];
    });
    safe('nativeScale', () => XRWebGLLayer.getNativeFramebufferScaleFactor?.(session) ?? null);
    safe('requestedScale', () => this.ctx.params.get('xrscale') ?? 'default');
    safe('projectionLayers', () => typeof XRWebGLBinding !== 'undefined' && 'createProjectionLayer' in XRWebGLBinding.prototype);
    const gl = renderer.getContext();
    safe('extensions', () => gl.getSupportedExtensions());
    safe('maxTextureSize', () => gl.getParameter(gl.MAX_TEXTURE_SIZE) as number);
    safe('quality', () => QUALITY.level);
    safe('canvasUpload', () => `${CANVAS_UPLOAD.check}/${CANVAS_UPLOAD.mode}`);
    this.sessionInfo = {
      framebuffer: Array.isArray(data.framebuffer) ? (data.framebuffer as [number, number]) : null,
      nativeScale: typeof data.nativeScale === 'number' ? data.nativeScale : null,
      features: Array.isArray(data.enabledFeatures) ? (data.enabledFeatures as string[]) : [],
    };
    return data;
  }

  // ---- logs ------------------------------------------------------------------------

  private captureConsole(): void {
    for (const level of ['error', 'warn'] as const) {
      const original = console[level];
      console[level] = (...args: unknown[]) => {
        original.apply(console, args);
        this.capture(level, args, args.find((a): a is Error => a instanceof Error) ?? null);
      };
    }
  }

  private capture(level: LogEntry['level'], args: unknown[], err: Error | null): void {
    if (this.busy) return;
    if (this.queue.length >= MAX_QUEUED) {
      this.dropped++;
      return;
    }
    const entry: LogEntry = { level, msg: clip(scrub(args.map(describe).join(' ')), MAX_MSG), t: Math.round(performance.now()) };
    if (err?.stack) entry.stack = clip(scrub(err.stack), MAX_STACK);
    this.queue.push(entry);
  }

  /** At most one batch per second (called by the interval); the rest waits for the next one. */
  private flush(): void {
    if (!this.queue.length && !this.dropped) return;
    const entries: LogEntry[] = [];
    let bytes = 0;
    for (const e of this.queue) {
      const n = utf8.encode(JSON.stringify(e)).length + 1;
      if (entries.length >= BATCH || (entries.length > 0 && bytes + n > BATCH_BYTES)) break;
      entries.push(e);
      bytes += n;
    }
    if (this.send('log', { entries, dropped: this.dropped })) {
      this.queue.splice(0, entries.length);
      this.dropped = 0;
    }
  }

  private send(event: string, data: Record<string, unknown>): boolean {
    if (!this.on) return false;
    this.busy = true;
    try {
      return this.ctx.send({ type: 'xr_debug', event, data });
    } catch {
      return false;
    } finally {
      this.busy = false;
    }
  }
}

function round1(x: number): number {
  return Math.round(x * 10) / 10;
}
