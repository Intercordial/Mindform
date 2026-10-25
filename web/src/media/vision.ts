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

export function visionSupport(): { camera: boolean; screen: boolean } {
  const md = typeof navigator !== 'undefined' ? navigator.mediaDevices : undefined;
  return { camera: !!md?.getUserMedia, screen: !!md?.getDisplayMedia };
}

export async function openSource(source: VisionSource): Promise<MediaStream> {
  const md = navigator.mediaDevices;
  if (source === 'camera') {
    return md.getUserMedia({ video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: 'user' }, audio: false });
  }
  return md.getDisplayMedia({ video: { frameRate: { ideal: 5, max: 15 } }, audio: false });
}

/** A hidden <video> playing a stream, from which frames can be grabbed. */
export class FrameGrabber {
  private readonly video = document.createElement('video');
  private ready: Promise<void>;
  private readonly started = performance.now();

  constructor(readonly stream: MediaStream, readonly source: VisionSource) {
    this.video.muted = true;
    this.video.playsInline = true;
    this.video.srcObject = stream;
    // some browsers only decode frames for videos that are in the document
    this.video.setAttribute('aria-hidden', 'true');
    this.video.style.cssText = 'position:fixed;left:-10px;top:-10px;width:2px;height:2px;opacity:0;pointer-events:none';
    document.body.appendChild(this.video);
    this.ready = this.video.play().then(() => waitForFrame(this.video));
  }

  get live(): boolean {
    return this.stream.getVideoTracks().some((t) => t.readyState === 'live');
  }

  async grab(): Promise<Frame> {
    await this.ready;
    // cameras adjust exposure during the first moments; don't send a dark first frame
    const warmup = this.source === 'camera' ? 700 - (performance.now() - this.started) : 0;
    if (warmup > 0) await sleep(warmup);
    return encodeFrame(this.video);
  }

  stop(): void {
    this.stream.getTracks().forEach((t) => t.stop());
    this.video.srcObject = null;
    this.video.remove();
  }
}

/** Open the source, take one frame, release the device. */
export async function captureOnce(source: VisionSource): Promise<Frame> {
  const grabber = new FrameGrabber(await openSource(source), source);
  try {
    return await grabber.grab();
  } finally {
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
}

/**
 * Continuous observation: keeps the chosen source open and sends one frame
 * every WATCH_INTERVAL_MS (the first one right away). Stop it when the page
 * is hidden or the server says observation is off.
 */
export class Watcher {
  private grabber: FrameGrabber | null = null;
  private timer: number | undefined;

  constructor(private readonly opts: WatcherOptions) {}

  get source(): VisionSource | null {
    return this.grabber?.source ?? null;
  }

  get running(): boolean {
    return this.grabber !== null;
  }

  async start(source: VisionSource): Promise<void> {
    this.stop();
    const stream = await openSource(source);
    const grabber = new FrameGrabber(stream, source);
    this.grabber = grabber;
    for (const t of stream.getVideoTracks()) {
      t.addEventListener('ended', () => {
        if (this.grabber !== grabber) return;
        this.stop();
        this.opts.onEnded();
      });
    }
    void this.tick(grabber);
  }

  /** One frame from the open source (used by "让她看看" while watching the same source). */
  async grab(): Promise<Frame | null> {
    return this.grabber?.live ? this.grabber.grab() : null;
  }

  stop(): void {
    window.clearTimeout(this.timer);
    this.grabber?.stop();
    this.grabber = null;
  }

  private async tick(grabber: FrameGrabber): Promise<void> {
    if (this.grabber !== grabber) return;
    try {
      const frame = await grabber.grab();
      if (this.grabber === grabber) this.opts.sendFrame(frame.image);
    } catch (err) {
      console.warn('[watch] frame failed', err);
    }
    if (this.grabber === grabber) this.timer = window.setTimeout(() => void this.tick(grabber), WATCH_INTERVAL_MS);
  }
}
