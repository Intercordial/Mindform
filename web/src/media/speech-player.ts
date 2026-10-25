import type { MouthShape } from '../character';

/** Callbacks for one queued utterance. */
export interface SpeechHandlers {
  /** Audio starts now; `mouth` samples the live signal (call once per frame). */
  start(durationMs: number, mouth: () => MouthShape): void;
  /** Playback ended (or was stopped). Always follows `start`. */
  end(): void;
  /** The audio could not be fetched or decoded; `start` was never called. */
  fail(err: unknown): void;
}

interface Job {
  url: string;
  handlers: SpeechHandlers;
  buffer: Promise<AudioBuffer>;
  queuedAt: number;
}

interface Playing {
  job: Job;
  source: AudioBufferSourceNode;
}

/** A queued line that waited longer than this is stale; skip it instead of talking over the present. */
const STALE_MS = 45_000;

/**
 * Plays the minds' synthesized speech with Web Audio: one queue per character
 * (overlapping lines of the same character wait their turn; different
 * characters may talk at once), and an AnalyserNode per utterance that drives
 * the VRM mouth.
 *
 * Browsers only let audio start after a user gesture, so `enable()` must be
 * called from a click handler.
 */
export class SpeechPlayer {
  private ctx: AudioContext | null = null;
  private on = false;
  private readonly queues = new Map<string, Job[]>();
  private readonly playing = new Map<string, Playing>();
  /** performance.now() when the last utterance ended (for echo suppression). */
  private lastEnd = -Infinity;
  private readonly disableListeners: (() => void)[] = [];

  get enabled(): boolean {
    return this.on;
  }

  /** The AudioContext (after `enable()`), shared with the instruments. */
  get context(): AudioContext | null {
    return this.ctx;
  }

  /** Called whenever the viewer turns sound off. */
  onDisable(fn: () => void): void {
    this.disableListeners.push(fn);
  }

  /** Other audio (music) is playing for `ms`: counts as "played" for echo suppression. */
  markBusy(ms: number): void {
    this.lastEnd = Math.max(this.lastEnd, performance.now() + ms);
  }

  /** True while any character is audibly speaking. */
  get speaking(): boolean {
    return this.playing.size > 0;
  }

  /** Whether speech was playing at any time since `t` (performance.now() clock). */
  playedSince(t: number): boolean {
    return this.playing.size > 0 || this.lastEnd >= t;
  }

  /** Create/resume the AudioContext (call from a user gesture). Returns whether audio can play. */
  async enable(): Promise<boolean> {
    try {
      this.ctx ??= new AudioContext({ latencyHint: 'interactive' });
      if (this.ctx.state !== 'running') await this.ctx.resume();
    } catch (err) {
      console.warn('[audio] cannot start Web Audio', err);
      return false;
    }
    this.on = this.ctx.state === 'running';
    return this.on;
  }

  /** Stop everything; queued lines fall back to silent bubbles. */
  disable(): void {
    this.on = false;
    for (const fn of this.disableListeners) fn();
    for (const agent of [...this.playing.keys()]) this.stopAgent(agent);
    for (const q of this.queues.values()) for (const job of q.splice(0)) job.handlers.fail(new Error('audio off'));
  }

  /** Queue `url` for `agent`; returns false when audio is off (the caller falls back to a silent bubble). */
  enqueue(agent: string, url: string, handlers: SpeechHandlers): boolean {
    const ctx = this.ctx;
    if (!this.on || !ctx) return false;
    // fetch and decode right away, so the line is ready when its turn comes
    const buffer = fetch(url)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status} for ${url}`);
        return r.arrayBuffer();
      })
      .then((data) => ctx.decodeAudioData(data));
    buffer.catch(() => undefined); // reported when the job runs
    const job: Job = { url, handlers, buffer, queuedAt: performance.now() };
    let q = this.queues.get(agent);
    if (!q) this.queues.set(agent, (q = []));
    q.push(job);
    if (!this.playing.has(agent) && q.length === 1) void this.next(agent);
    return true;
  }

  private async next(agent: string): Promise<void> {
    const q = this.queues.get(agent);
    const job = q?.[0];
    if (!q || !job) return;
    const ctx = this.ctx!;
    let buf: AudioBuffer;
    try {
      buf = await job.buffer;
    } catch (err) {
      if (q[0] !== job) return;
      console.warn('[audio] could not load speech', job.url, err);
      q.shift();
      job.handlers.fail(err);
      void this.next(agent);
      return;
    }
    if (q[0] !== job) return; // dropped (and failed) by disable()
    q.shift();
    if (!this.on || performance.now() - job.queuedAt > STALE_MS) {
      job.handlers.fail(new Error(this.on ? 'stale' : 'audio off'));
      void this.next(agent);
      return;
    }
    const source = ctx.createBufferSource();
    source.buffer = buf;
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.35;
    source.connect(analyser);
    analyser.connect(ctx.destination);
    const mouth = mouthFromAnalyser(analyser);
    const playing: Playing = { job, source };
    this.playing.set(agent, playing);
    source.onended = () => {
      if (this.playing.get(agent) !== playing) return;
      this.playing.delete(agent);
      this.lastEnd = performance.now();
      source.disconnect();
      analyser.disconnect();
      job.handlers.end();
      void this.next(agent);
    };
    source.start();
    job.handlers.start(buf.duration * 1000, mouth);
  }

  private stopAgent(agent: string): void {
    const p = this.playing.get(agent);
    if (!p) return;
    this.playing.delete(agent);
    this.lastEnd = performance.now();
    p.source.onended = null;
    try {
      p.source.stop();
    } catch {
      /* already stopped */
    }
    p.source.disconnect();
    p.job.handlers.end();
  }
}

const clamp01 = (x: number) => (x < 0 ? 0 : x > 1 ? 1 : x);

/**
 * Mouth shape from the live signal: loudness opens the mouth; the balance of
 * low / mid / high spectral energy picks a vowel (rough formant heuristic:
 * energy concentrated low reads as "ou", strong highs as "ih", else "aa").
 */
export function mouthFromAnalyser(analyser: AnalyserNode): () => MouthShape {
  const time = new Float32Array(analyser.fftSize);
  const freq = new Uint8Array(analyser.frequencyBinCount);
  const hz = analyser.context.sampleRate / analyser.fftSize;
  const bin = (f: number) => Math.min(freq.length - 1, Math.max(1, Math.round(f / hz)));
  const bands = [
    [bin(250), bin(900)],
    [bin(900), bin(1800)],
    [bin(1800), bin(4000)],
  ] as const;
  const mean = (a: number, b: number) => {
    let s = 0;
    for (let i = a; i < b; i++) s += freq[i];
    return s / Math.max(1, b - a);
  };
  let open = 0;
  return () => {
    analyser.getFloatTimeDomainData(time);
    let sum = 0;
    for (let i = 0; i < time.length; i++) sum += time[i] * time[i];
    const rms = Math.sqrt(sum / time.length);
    // noise gate, then a soft curve so normal speech opens the mouth well
    const target = clamp01((rms - 0.01) / 0.16) ** 0.65;
    open += (target - open) * (target > open ? 0.6 : 0.35);
    if (open < 0.02) return { aa: 0, ih: 0, ou: 0 };
    analyser.getByteFrequencyData(freq);
    const low = mean(...bands[0]);
    const mid = mean(...bands[1]);
    const high = mean(...bands[2]);
    const total = low + mid + high + 1e-3;
    const wLow = low / total;
    const wHigh = high / total;
    const ih = clamp01((wHigh - 0.2) * 3.2);
    const ou = clamp01((wLow - 0.55) * 3.5) * (1 - ih);
    const aa = Math.max(0, 1 - ih - ou);
    return { aa: open * (0.25 + 0.75 * aa), ih: open * ih * 0.9, ou: open * ou * 0.9 };
  };
}
