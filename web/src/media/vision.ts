import type { VisionSource } from '../protocol';

export interface Frame {
  /** data:image/jpeg;base64,... (at most MAX_DATA_URL characters) */
  image: string;
  /** Small JPEG for the transcript. */
  thumb: string;
  width: number;
  height: number;
}

/** Longest side of a sent frame. */
const MAX_SIDE = 1280;
/** The protocol allows 1.5 MB per image; keep the whole data URL under it. */
export const MAX_DATA_URL = 1_500_000;
const THUMB_W = 200;
/** Continuous observation: one frame this often. */
export const WATCH_INTERVAL_MS = 30_000;
/** The server accepts one watch frame per 3 s; frames closer together are not sent. */
export const WATCH_MIN_GAP_MS = 3100;
/** A source that has not produced a frame by then is given up on. */
const READY_TIMEOUT_MS = 8000;

export function visionSupport(): { camera: boolean; screen: boolean } {
  const md = typeof navigator !== 'undefined' ? navigator.mediaDevices : undefined;
  return { camera: !!md?.getUserMedia, screen: !!md?.getDisplayMedia };
}

/** Whether a capture is still wanted after an await (page visible, not cancelled, not superseded). */
export type Wanted = () => boolean;

/** Thrown when a capture was cancelled while waiting for permission or the picker. */
export class CaptureCancelled extends Error {
  constructor() {
    super('capture cancelled');
    this.name = 'CaptureCancelled';
  }
}

export function stopTracks(stream: MediaStream): void {
  stream.getTracks().forEach((t) => t.stop());
}

interface CaptureControllerLike {
  setFocusBehavior(behavior: 'focus-capturing-application' | 'no-focus-change'): void;
}

export async function openSource(source: VisionSource): Promise<MediaStream> {
  const md = navigator.mediaDevices;
  if (source === 'camera') {
    return md.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user' }, audio: false });
  }
  // Chrome would switch to a shared tab, which hides this page (and hiding stops capture): keep focus here
  const Controller = (window as unknown as { CaptureController?: new () => CaptureControllerLike }).CaptureController;
  const controller = Controller ? new Controller() : undefined;
  const options = { video: { frameRate: { ideal: 5, max: 15 } }, audio: false, controller } as DisplayMediaStreamOptions;
  const stream = await md.getDisplayMedia(options);
  try {
    controller?.setFocusBehavior('no-focus-change');
  } catch {
    /* only allowed for tab/window captures, right after the promise resolves */
  }
  return stream;
}

/** Open a source; if it is no longer wanted once permission/picker returns, release it at once. */
async function openWanted(source: VisionSource, wanted: Wanted): Promise<MediaStream> {
  const stream = await openSource(source);
  if (!wanted()) {
    stopTracks(stream);
    throw new CaptureCancelled();
  }
  return stream;
}

/** A hidden <video> playing a stream, from which frames can be grabbed. `stop()` releases it at once. */
export class FrameGrabber {
  private readonly video = document.createElement('video');
  private ready: Promise<void>;
  private readonly started = performance.now();
  private stopped = false;
  private cancel: (err: Error) => void = () => undefined;
  /** Rejects when stopped, so waits in `grab()` end immediately. */
  private readonly cancelled: Promise<never>;

  constructor(readonly stream: MediaStream, readonly source: VisionSource) {
    this.cancelled = new Promise<never>((_, reject) => (this.cancel = reject));
    this.cancelled.catch(() => undefined);
    this.video.muted = true;
    this.video.playsInline = true;
    this.video.srcObject = stream;
    // some browsers only decode frames for videos that are in the document
    this.video.setAttribute('aria-hidden', 'true');
    this.video.style.cssText = 'position:fixed;left:-10px;top:-10px;width:2px;height:2px;opacity:0;pointer-events:none';
    document.body.appendChild(this.video);
    // bounded: play() may never settle for a stalled device
    this.ready = Promise.race([
      this.video.play().then(() => waitForFrame(this.video)),
      new Promise<never>((_, reject) => window.setTimeout(() => reject(new Error('the video source did not start')), READY_TIMEOUT_MS)),
    ]);
    this.ready.catch(() => undefined); // stopped before playing: reported by grab() if anyone asks
  }

  get live(): boolean {
    return this.stream.getVideoTracks().some((t) => t.readyState === 'live');
  }

  async grab(): Promise<Frame> {
    await Promise.race([this.ready, this.cancelled]);
    // cameras adjust exposure during the first moments; don't send a dark first frame
    const warmup = this.source === 'camera' ? 700 - (performance.now() - this.started) : 0;
    if (warmup > 0) await Promise.race([sleep(warmup), this.cancelled]);
    if (this.stopped) throw new CaptureCancelled();
    return encodeFrame(this.video);
  }

  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    this.cancel(new CaptureCancelled());
    stopTracks(this.stream);
    this.video.srcObject = null;
    this.video.remove();
  }
}

/** One-shot captures in progress ("让她看看"), so leaving the page can release them at once. */
const oneShots = new Set<FrameGrabber>();

/** Stop every one-shot capture still open (their `captureOnce` rejects with CaptureCancelled). */
export function cancelOneShotCaptures(): void {
  for (const g of oneShots) g.stop();
  oneShots.clear();
}

/**
 * Open the source, take one frame, release the device. Throws CaptureCancelled
 * when `wanted()` turns false while waiting (the page was hidden, ...).
 */
export async function captureOnce(source: VisionSource, wanted: Wanted): Promise<Frame> {
  const grabber = new FrameGrabber(await openWanted(source, wanted), source);
  oneShots.add(grabber);
  try {
    const frame = await grabber.grab();
    if (!wanted()) throw new CaptureCancelled();
    return frame;
  } finally {
    oneShots.delete(grabber);
    grabber.stop();
  }
}

function encodeFrame(video: HTMLVideoElement): Frame {
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!vw || !vh) throw new Error('no video frame');
  let scale = Math.min(1, MAX_SIDE / Math.max(vw, vh));
  let image = '';
  let w = 0;
  let h = 0;
  // quality first, then size, until it fits the protocol limit
  for (let attempt = 0; attempt < 6; attempt++) {
    w = Math.max(1, Math.round(vw * scale));
    h = Math.max(1, Math.round(vh * scale));
    const quality = [0.8, 0.7, 0.6][Math.min(attempt, 2)];
    image = draw(video, w, h).toDataURL('image/jpeg', quality);
    if (image.length <= MAX_DATA_URL) break;
    if (attempt >= 2) scale *= 0.75;
  }
  if (image.length > MAX_DATA_URL) throw new Error('frame too large');
  const tw = Math.min(THUMB_W, w);
  const thumb = draw(video, tw, Math.max(1, Math.round((h * tw) / w))).toDataURL('image/jpeg', 0.7);
  return { image, thumb, width: w, height: h };
}

function draw(video: HTMLVideoElement, w: number, h: number): HTMLCanvasElement {
  const c = document.createElement('canvas');
  c.width = w;
  c.height = h;
  const ctx = c.getContext('2d')!;
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(video, 0, 0, w, h);
  return c;
}

function waitForFrame(video: HTMLVideoElement): Promise<void> {
  return new Promise((resolve) => {
    const done = () => resolve();
    // some sources only produce frames on change: don't wait forever
    window.setTimeout(done, 1500);
    const rvfc = (video as Partial<HTMLVideoElement>).requestVideoFrameCallback;
    if (typeof rvfc === 'function') rvfc.call(video, done);
    else if (video.readyState >= 2) window.setTimeout(done, 100);
    else video.addEventListener('loadeddata', done, { once: true });
  });
}

const sleep = (ms: number) => new Promise((r) => window.setTimeout(r, ms));

export interface WatcherOptions {
  /** Send one frame; false when it could not be sent. */
  sendFrame(image: string): boolean;
  /** The source ended by itself (user stopped sharing, camera unplugged). */
  onEnded(): void;
  /** A frame could not be sent (disconnected): the caller should stop observing. */
  onSendFailed(): void;
}

/**
 * Continuous observation: keeps the chosen source open and sends one frame
 * every WATCH_INTERVAL_MS (the first one right away). Stop it when the page
 * is hidden or the server says observation is off; pause it while
 * disconnected.
 *
 * Every start() and stop() bumps a generation, so a start still waiting for
 * permission or the screen picker is cancelled by a later stop()/start(): its
 * stream is released as soon as it arrives instead of being used or leaked.
 */
export class Watcher {
  private grabber: FrameGrabber | null = null;
  private timer: number | undefined;
  private generation = 0;
  /** Identifies the current tick chain; pause()/resume()/start() end older chains. */
  private loop = 0;
  private paused = false;
  private pending = false;
  /** performance.now() of the last frame sent (periodic or fresh). */
  private lastSent = -Infinity;
  /** Capture-and-send runs one at a time, so the 3 s gap holds between the two kinds of frames. */
  private op: Promise<unknown> = Promise.resolve();

  constructor(private readonly opts: WatcherOptions) {}

  private serial<T>(fn: () => Promise<T>): Promise<T> {
    const run = this.op.then(fn, fn);
    this.op = run.catch(() => undefined);
    return run;
  }

  private gapOk(): boolean {
    return performance.now() - this.lastSent >= WATCH_MIN_GAP_MS;
  }

  /**
   * Send a fresh frame right before something the owner says (M6). Resolves
   * to whether one was sent: not when observation is off or paused, or when a
   * frame went out less than 3 s ago.
   */
  sendFresh(): Promise<boolean> {
    return this.serial(async () => {
      const g = this.grabber;
      if (!g?.live || this.paused || !this.gapOk()) return false;
      const frame = await g.grab();
      // checked again at dispatch: still the same source, still allowed
      if (this.grabber !== g || this.paused || !this.gapOk()) return false;
      if (!this.opts.sendFrame(frame.image)) return false;
      this.lastSent = performance.now();
      return true;
    });
  }

  get source(): VisionSource | null {
    return this.grabber?.source ?? null;
  }

  get running(): boolean {
    return this.grabber !== null;
  }

  /** A start() is waiting for permission or the picker. */
  get starting(): boolean {
    return this.pending;
  }

  /**
   * Open `source` and start sending. Resolves to false when cancelled meanwhile
   * (stop(), a newer start(), or `wanted()` turned false); the stream is then
   * already stopped. Rejects with the capture error otherwise.
   */
  async start(source: VisionSource, wanted: Wanted): Promise<boolean> {
    const gen = ++this.generation;
    this.release();
    this.pending = true;
    let stream: MediaStream;
    try {
      stream = await openWanted(source, () => gen === this.generation && wanted());
    } catch (err) {
      if (gen === this.generation) this.pending = false;
      if (err instanceof CaptureCancelled) return false;
      throw err;
    }
    this.pending = false;
    const grabber = new FrameGrabber(stream, source);
    this.grabber = grabber;
    this.paused = false;
    for (const t of stream.getVideoTracks()) {
      t.addEventListener('ended', () => {
        if (this.grabber !== grabber) return;
        this.stop();
        this.opts.onEnded();
      });
    }
    void this.tick(grabber, ++this.loop);
    return true;
  }

  /** One frame from the open source (used by "让她看看" while watching the same source). */
  async grab(): Promise<Frame | null> {
    return this.grabber?.live && !this.paused ? this.grabber.grab() : null;
  }

  /** Stop sending and release the source; also cancels a start() still waiting. */
  stop(): void {
    this.generation++;
    this.pending = false;
    this.release();
  }

  /** Keep the source but send nothing (while disconnected). */
  pause(): void {
    this.paused = true;
    this.loop++;
    window.clearTimeout(this.timer);
  }

  /** Continue after pause(), with a frame right away. */
  resume(): void {
    if (!this.paused || !this.grabber) return;
    this.paused = false;
    void this.tick(this.grabber, ++this.loop);
  }

  private release(): void {
    window.clearTimeout(this.timer);
    this.loop++;
    this.grabber?.stop();
    this.grabber = null;
    this.paused = false;
  }

  private async tick(grabber: FrameGrabber, loop: number): Promise<void> {
    const current = () => this.grabber === grabber && this.loop === loop && !this.paused;
    if (!current()) return;
    let sent = true;
    try {
      await this.serial(async () => {
        // a fresh frame just went out with something the owner said: this one would be dropped
        if (!current() || !this.gapOk()) return;
        const frame = await grabber.grab();
        if (!current() || !this.gapOk()) return;
        sent = this.opts.sendFrame(frame.image);
        if (sent) this.lastSent = performance.now();
      });
    } catch (err) {
      if (current()) console.warn('[watch] frame failed', err); // not when stopped mid-capture
    }
    if (!current()) return;
    if (!sent) {
      this.opts.onSendFailed();
      return;
    }
    this.timer = window.setTimeout(() => void this.tick(grabber, loop), WATCH_INTERVAL_MS);
  }
}
