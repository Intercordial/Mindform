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
  /** Who says it (the browser's id of the character): what barge-in stops. */
  agent: string;
  url: string;
  handlers: SpeechHandlers;
  buffer: Promise<AudioBuffer>;
  /** Aborts the download (and stops a pending decode from being used). */
  abort: AbortController;
  queuedAt: number;
}

interface Playing {
  job: Job;
  source: AudioBufferSourceNode;
  /** The lip-sync analyser: the last node before the output (re-connected when the route changes). */
  analyser: AnalyserNode;
}

/** Where a channel's sound goes instead of the speakers (e.g. a positional source while immersed); null: the speakers. */
export type AudioRoute = (channel: string) => AudioNode | null;

/** A queued line that waited longer than this is stale; skip it instead of talking over the present. */
const STALE_MS = 45_000;
/** Lines waiting per character, and in all; beyond that the oldest waiting line falls back to a silent bubble. */
const MAX_QUEUED_PER_AGENT = 4;
const MAX_QUEUED = 8;
/** A download that takes longer than this is abandoned (it would also block that character's queue). */
const FETCH_TIMEOUT_MS = 15_000;
/** Larger files or longer audio are not speech we asked for. */
const MAX_AUDIO_BYTES = 8 * 1024 * 1024;
const MAX_AUDIO_SECONDS = 150;

/**
 * Plays the minds' synthesized speech with Web Audio: one queue per character
 * (overlapping lines of the same character wait their turn; different
 * characters may talk at once), and an AnalyserNode per utterance that drives
 * the VRM mouth. Queues are bounded, downloads have a deadline and size limit,
 * and dropping a line aborts its download.
 *
 * Other audio (the instruments) registers with `beginExternal()` so that
 * hands-free voice input can tell when the speakers were busy.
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
  private speechLastEnd = -Infinity;
  /** Other audio playing now (instrument pieces, ambient sounds), and when the last one ended. */
  private readonly external = new Set<number>();
  private externalNext = 1;
  private externalLastEnd = -Infinity;
  private readonly disableListeners: (() => void)[] = [];
  private route: AudioRoute | null = null;
  private readonly routeListeners = new Set<() => void>();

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

  /**
   * Send each channel's sound somewhere else than the speakers (null: back to
   * the speakers). Speech uses its speaker's id as the channel (not the queue:
   * the room's lines share one); the instruments name what is played
   * (`InstrumentPlayer`), ambient sounds 'wind_chime' / 'bird'. Sounds that
   * are playing now move to the new output at once.
   */
  setRoute(route: AudioRoute | null): void {
    this.route = route;
    for (const p of this.playing.values()) {
      p.analyser.disconnect();
      const out = this.destinationFor(p.job.agent);
      if (out) p.analyser.connect(out);
    }
    for (const fn of this.routeListeners) fn();
  }

  /** The route changed: other players re-connect what they are playing (see `destinationFor`). */
  onRouteChange(fn: () => void): () => void {
    this.routeListeners.add(fn);
    return () => this.routeListeners.delete(fn);
  }

  /** The output node for a channel: the route's, else the speakers (null before `enable()`). */
  destinationFor(channel: string): AudioNode | null {
    return this.route?.(channel) ?? this.ctx?.destination ?? null;
  }

  /** Other audio starts playing now; call `endExternal` with the token when it really stops. */
  beginExternal(): number {
    const id = this.externalNext++;
    this.external.add(id);
    return id;
  }

  endExternal(id: number): void {
    if (this.external.delete(id)) this.externalLastEnd = Math.max(this.externalLastEnd, performance.now());
  }

  /** True while any character is audibly speaking. */
  get speaking(): boolean {
    return this.playing.size > 0;
  }

  /** Whether speech or other audio was playing at any time since `t` (performance.now() clock). */
  playedSince(t: number): boolean {
    return this.playing.size > 0 || this.external.size > 0 || this.speechLastEnd >= t || this.externalLastEnd >= t;
  }

  /** Create/resume the AudioContext (call from a user gesture). Returns whether audio can play. */
  async enable(): Promise<boolean> {
    try {
      // iOS 17+: play even when the ring/silent switch is set to silent (Web Audio follows it otherwise)
      const session = (navigator as Navigator & { audioSession?: { type: string } }).audioSession;
      if (session) session.type = 'playback';
    } catch {
      /* not supported */
    }
    try {
      if (!this.ctx) {
        this.ctx = new AudioContext({ latencyHint: 'interactive' });
        // phones suspend ("interrupted") the context for calls, other apps or a locked screen:
        // resume on the next touch or when the page comes back
        const wake = () => {
          if (this.on && this.ctx && this.ctx.state !== 'running') void this.ctx.resume().catch(() => undefined);
        };
        document.addEventListener('pointerdown', wake, { passive: true });
        document.addEventListener('visibilitychange', () => {
          if (document.visibilityState === 'visible') wake();
        });
      }
      if (this.ctx.state !== 'running') await this.ctx.resume();
    } catch (err) {
      console.warn('[audio] cannot start Web Audio', err);
      return false;
    }
    this.on = this.ctx.state === 'running';
    return this.on;
  }

  /** The characters audibly speaking now. */
  get speakingAgents(): string[] {
    return [...new Set([...this.playing.values()].map((p) => p.job.agent))];
  }

  /**
   * Cut speech off (barge-in): stop what `agent` is saying and drop its waiting lines, without the
   * silent-bubble fallback (the transcript still has them); a shared queue goes on with the others' lines.
   */
  stop(agent: string): void {
    for (const [queue, q] of this.queues) {
      for (let i = q.length - 1; i >= 0; i--) if (q[i].agent === agent) q.splice(i, 1)[0].abort.abort(new Error('cut off'));
      if (this.playing.get(queue)?.job.agent === agent) this.stopAgent(queue);
      if (!this.playing.has(queue) && q.length) void this.next(queue); // (a second call for the same line is a no-op)
    }
  }

  /** Stop everything; queued lines fall back to silent bubbles and their downloads are aborted. */
  disable(): void {
    this.on = false;
    for (const fn of this.disableListeners) fn();
    for (const agent of [...this.playing.keys()]) this.stopAgent(agent);
    for (const q of this.queues.values()) for (const job of q.splice(0)) this.drop(job, new Error('audio off'));
  }

  /**
   * Queue `url` in queue `agent` (by default the speaker's own), said by `speaker`; returns false when audio is
   * off (the caller falls back to a silent bubble).
   */
  enqueue(agent: string, url: string, handlers: SpeechHandlers, speaker: string = agent): boolean {
    const ctx = this.ctx;
    if (!this.on || !ctx) return false;
    let q = this.queues.get(agent);
    if (!q) this.queues.set(agent, (q = []));
    // bounded: the oldest line still waiting (not the one about to play) makes room
    if (q.length >= MAX_QUEUED_PER_AGENT) this.drop(q.splice(this.playing.has(agent) ? 0 : 1, 1)[0], new Error('queue full'));
    if (this.queuedCount() >= MAX_QUEUED) this.dropOldestWaiting();
    const abort = new AbortController();
    const queuedAt = performance.now();
    const timer = window.setTimeout(() => abort.abort(new Error('speech download timed out')), FETCH_TIMEOUT_MS);
    const buffer = fetch(url, { signal: abort.signal })
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status} for ${url}`);
        const len = Number(r.headers.get('content-length') ?? 0);
        if (len > MAX_AUDIO_BYTES) throw new Error(`speech file too large (${len} bytes)`);
        const data = await r.arrayBuffer();
        if (data.byteLength > MAX_AUDIO_BYTES) throw new Error(`speech file too large (${data.byteLength} bytes)`);
        if (abort.signal.aborted || performance.now() - queuedAt > STALE_MS) throw new Error('dropped before decoding');
        return data;
      })
      .finally(() => window.clearTimeout(timer))
      .then((data) => ctx.decodeAudioData(data))
      .then((buf) => {
        if (buf.duration > MAX_AUDIO_SECONDS) throw new Error(`speech too long (${Math.round(buf.duration)} s)`);
        return buf;
      });
    buffer.catch(() => undefined); // reported when the job runs
    const job: Job = { agent: speaker, url, handlers, buffer, abort, queuedAt };
    q.push(job);
    if (!this.playing.has(agent) && q.length === 1) void this.next(agent);
    return true;
  }

  private queuedCount(): number {
    let n = 0;
    for (const q of this.queues.values()) n += q.length;
    return n;
  }

  /** Drop the oldest waiting line of any character (never one that is about to start). */
  private dropOldestWaiting(): void {
    let oldest: { q: Job[]; i: number } | null = null;
    for (const [agent, q] of this.queues) {
      const first = this.playing.has(agent) ? 0 : 1;
      for (let i = first; i < q.length; i++) if (!oldest || q[i].queuedAt < oldest.q[oldest.i].queuedAt) oldest = { q, i };
    }
    if (oldest) this.drop(oldest.q.splice(oldest.i, 1)[0], new Error('too many lines waiting'));
  }

  private drop(job: Job | undefined, why: Error): void {
    if (!job) return;
    job.abort.abort(why);
    job.handlers.fail(why);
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
    if (q[0] !== job) return; // dropped (and failed) meanwhile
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
    // the analyser sits before the route, so the mouth follows the signal wherever it is played
    source.connect(analyser);
    analyser.connect(this.destinationFor(job.agent) ?? ctx.destination);
    const mouth = mouthFromAnalyser(analyser);
    const playing: Playing = { job, source, analyser };
    this.playing.set(agent, playing);
    source.onended = () => {
      if (this.playing.get(agent) !== playing) return;
      this.playing.delete(agent);
      this.speechLastEnd = performance.now();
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
    this.speechLastEnd = performance.now();
    p.source.onended = null;
    try {
      p.source.stop();
    } catch {
      /* already stopped */
    }
    p.source.disconnect();
    p.analyser.disconnect();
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
