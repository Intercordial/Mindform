import type { PlayMsg, PlayNote } from '../protocol';
import type { SpeechPlayer } from './speech-player';

/**
 * Music for `play` messages, synthesized in the browser: a soft piano
 * (additive partials with inharmonicity and a two-stage decay, a hammer
 * thump) and a koto (Karplus-Strong plucked strings with a wooden body).
 * Each piece is rendered offline into one buffer with a little room reverb,
 * then played through the speech player's AudioContext, so it is only
 * audible when the viewer's sound toggle is on. Also a wind chime and a bird
 * call for ambient effects.
 */

const SR = 44100;
const TAIL = 2.6;

const midiHz = (m: number) => 440 * 2 ** ((m - 69) / 12);
const clamp = (x: number, a: number, b: number) => Math.min(b, Math.max(a, x));

/** Velocity 0..1 from the protocol (accepts 0..127 too). */
function velocity(n: PlayNote): number {
  const v = n.v ?? 0.72;
  return clamp(v > 1 ? v / 127 : v, 0.05, 1);
}

function impulse(ctx: BaseAudioContext, seconds: number, decay: number): AudioBuffer {
  const len = Math.round(ctx.sampleRate * seconds);
  const buf = ctx.createBuffer(2, len, ctx.sampleRate);
  for (let c = 0; c < 2; c++) {
    const d = buf.getChannelData(c);
    let seed = 1234 + c * 999;
    for (let i = 0; i < len; i++) {
      seed = (seed * 16807) % 2147483647;
      const r = seed / 2147483647 - 0.5;
      const t = i / len;
      d[i] = r * Math.pow(1 - t, decay) * (i < 200 ? i / 200 : 1);
    }
  }
  return buf;
}

/** Room: dry + a short reverb, into `dest`. */
function room(ctx: BaseAudioContext, dest: AudioNode, wet: number): AudioNode {
  const input = ctx.createGain();
  const conv = ctx.createConvolver();
  conv.buffer = impulse(ctx, 1.8, 2.6);
  const wg = ctx.createGain();
  wg.gain.value = wet;
  input.connect(dest);
  input.connect(conv);
  conv.connect(wg);
  wg.connect(dest);
  return input;
}

function pianoNote(ctx: OfflineAudioContext, out: AudioNode, m: number, t0: number, dur: number, vel: number, noise: AudioBuffer): void {
  const f0 = midiHz(m);
  const parts = f0 < 180 ? 11 : f0 < 420 ? 9 : f0 < 900 ? 7 : 5;
  const tau1 = clamp(2.6 * 2 ** (-(m - 60) / 17), 0.35, 6);
  const tOff = t0 + Math.max(0.08, dur);
  const B = 0.00032;
  for (let n = 1; n <= parts; n++) {
    const fn = n * f0 * Math.sqrt(1 + B * n * n);
    if (fn > 11000) break;
    const amp = (0.2 * Math.pow(vel, 1.5)) / Math.pow(n, 1.35 - 0.45 * vel);
    const tau = tau1 / (1 + 0.5 * (n - 1));
    const unison = n <= 3 ? [0.9994, 1.0006] : [1];
    for (const det of unison) {
      const osc = ctx.createOscillator();
      osc.frequency.value = fn * det;
      const g = ctx.createGain();
      const a = amp / unison.length;
      g.gain.setValueAtTime(0, t0);
      g.gain.linearRampToValueAtTime(a, t0 + 0.004);
      // prompt sound, then the long aftersound
      g.gain.setTargetAtTime(a * 0.32, t0 + 0.004, tau * 0.16);
      g.gain.setTargetAtTime(0, t0 + 0.004 + tau * 0.5, tau);
      // damper
      g.gain.setTargetAtTime(0, tOff, 0.07);
      osc.connect(g);
      g.connect(out);
      osc.start(t0);
      osc.stop(Math.min(tOff + 0.7, t0 + tau1 * 4 + 0.2));
    }
  }
  // hammer thump
  const src = ctx.createBufferSource();
  src.buffer = noise;
  const bp = ctx.createBiquadFilter();
  bp.type = 'bandpass';
  bp.frequency.value = Math.min(3500, f0 * 3);
  bp.Q.value = 0.9;
  const hg = ctx.createGain();
  hg.gain.setValueAtTime(0.05 * vel, t0);
  hg.gain.exponentialRampToValueAtTime(0.0005, t0 + 0.05);
  src.connect(bp);
  bp.connect(hg);
  hg.connect(out);
  src.start(t0);
  src.stop(t0 + 0.06);
}

const kotoCache = new Map<string, AudioBuffer>();

/** Karplus-Strong pluck with a pick-position comb and a slight upward bend at the attack. */
function kotoBuffer(ctx: BaseAudioContext, m: number, vel: number): AudioBuffer {
  const key = `${m}|${Math.round(vel * 4)}`;
  const hit = kotoCache.get(key);
  if (hit) return hit;
  const f0 = midiHz(m);
  const seconds = clamp(3.2 - (m - 50) * 0.04, 1.2, 3.4);
  const len = Math.round(SR * seconds);
  const buf = ctx.createBuffer(1, len, SR);
  const out = buf.getChannelData(0);
  const N = Math.max(2, Math.round(SR / f0));
  const ring = new Float32Array(N);
  let seed = m * 7919 + 17;
  const rnd = () => {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647 - 0.5;
  };
  // excitation: bright noise, combed by the plucking point near the bridge
  const pick = Math.max(1, Math.round(N * 0.12));
  const ex = new Float32Array(N);
  for (let i = 0; i < N; i++) ex[i] = rnd();
  for (let i = 0; i < N; i++) ring[i] = (ex[i] - ex[(i + N - pick) % N]) * (0.6 + 0.4 * vel);
  // loss per period sets the ring time: lower strings ring longer
  const t60 = clamp(2.4 - (m - 55) * 0.035, 0.7, 2.8);
  const loss = Math.pow(0.001, 1 / (t60 * f0));
  const bright = 0.5 + 0.18 * vel;
  let idx = 0;
  let prev = 0;
  for (let i = 0; i < len; i++) {
    const cur = ring[idx];
    const nxt = ring[(idx + 1) % N];
    const y = loss * (bright * cur + (1 - bright) * nxt);
    // gentle one-pole smoothing keeps the high strings from sounding harsh
    const sm = y * 0.85 + prev * 0.15;
    prev = sm;
    ring[idx] = sm;
    out[i] = cur;
    idx = (idx + 1) % N;
  }
  // soft attack edge
  for (let i = 0; i < 64; i++) out[i] *= i / 64;
  kotoCache.set(key, buf);
  return buf;
}

function kotoNote(ctx: OfflineAudioContext, out: AudioNode, m: number, t0: number, dur: number, vel: number): void {
  const src = ctx.createBufferSource();
  src.buffer = kotoBuffer(ctx, m, vel);
  // the player presses the string behind the bridge right after plucking: a tiny upward bend on long notes
  if (dur > 0.6) {
    src.detune.setValueAtTime(0, t0);
    src.detune.setValueAtTime(0, t0 + 0.12);
    src.detune.linearRampToValueAtTime(18, t0 + 0.32);
    src.detune.linearRampToValueAtTime(8, t0 + 0.6);
  }
  const g = ctx.createGain();
  g.gain.setValueAtTime(0.55 * vel, t0);
  // strings ring past the written length, then fade
  g.gain.setTargetAtTime(0, t0 + dur + 0.8, 0.35);
  src.connect(g);
  g.connect(out);
  src.start(t0);
  src.stop(t0 + dur + 2.2);
}

/** Render a whole piece to a buffer (seconds of audio = duration + tail). */
export async function renderPiece(msg: Pick<PlayMsg, 'instrument' | 'bpm' | 'notes' | 'duration_ms'>): Promise<AudioBuffer> {
  const spb = 60 / clamp(msg.bpm || 96, 30, 240);
  let end = 0;
  for (const n of msg.notes) end = Math.max(end, (n.t + n.d) * spb);
  end = Math.min(Math.max(end, (msg.duration_ms || 0) / 1000), 40);
  const ctx = new OfflineAudioContext(2, Math.ceil((end + TAIL) * SR), SR);
  const master = ctx.createGain();
  master.connect(ctx.destination);
  const koto = msg.instrument === 'koto';
  let bus: AudioNode;
  if (koto) {
    // wooden body: a low resonance and some presence
    const body = ctx.createBiquadFilter();
    body.type = 'peaking';
    body.frequency.value = 260;
    body.gain.value = 5;
    body.Q.value = 1.1;
    const air = ctx.createBiquadFilter();
    air.type = 'peaking';
    air.frequency.value = 2600;
    air.gain.value = 3;
    air.Q.value = 0.8;
    const lp = ctx.createBiquadFilter();
    lp.type = 'lowpass';
    lp.frequency.value = 7000;
    body.connect(air);
    air.connect(lp);
    lp.connect(room(ctx, master, 0.28));
    bus = body;
  } else {
    const lp = ctx.createBiquadFilter();
    lp.type = 'lowpass';
    lp.frequency.value = 6500;
    lp.connect(room(ctx, master, 0.22));
    bus = lp;
  }
  const noise = ctx.createBuffer(1, Math.round(SR * 0.06), SR);
  const nd = noise.getChannelData(0);
  for (let i = 0; i < nd.length; i++) nd[i] = Math.random() * 2 - 1;
  for (const n of msg.notes) {
    const t0 = 0.05 + Math.max(0, n.t) * spb;
    const dur = Math.max(0.05, n.d) * spb;
    if (t0 > end + 0.1) continue;
    const vel = velocity(n);
    const chord = n.midi.filter((m) => Number.isFinite(m) && m >= 21 && m <= 108).slice(0, 6);
    const scale = 1 / Math.sqrt(Math.max(1, chord.length));
    for (const m of chord) {
      if (koto) kotoNote(ctx, bus, m, t0 + (chord.length > 1 ? (m % 3) * 0.018 : 0), dur, vel * scale);
      else pianoNote(ctx, bus, m, t0, dur, vel * scale, noise);
    }
  }
  const buf = await ctx.startRendering();
  // normalize to a comfortable peak
  let peak = 0;
  for (let c = 0; c < buf.numberOfChannels; c++) {
    const d = buf.getChannelData(c);
    for (let i = 0; i < d.length; i++) peak = Math.max(peak, Math.abs(d[i]));
  }
  if (peak > 0) {
    const k = Math.min(4, 0.7 / peak);
    for (let c = 0; c < buf.numberOfChannels; c++) {
      const d = buf.getChannelData(c);
      for (let i = 0; i < d.length; i++) d[i] *= k;
    }
  }
  return buf;
}

async function renderChime(): Promise<AudioBuffer> {
  const ctx = new OfflineAudioContext(2, SR * 4, SR);
  const out = room(ctx, ctx.destination, 0.35);
  const strikes = [0, 0.42, 1.1];
  for (const [i, t] of strikes.entries()) {
    const f = 2093 * (i === 1 ? 1.122 : i === 2 ? 0.94 : 1);
    for (const [k, a] of [
      [1, 0.25],
      [2.76, 0.1],
      [5.4, 0.05],
      [8.93, 0.025],
    ] as const) {
      const o = ctx.createOscillator();
      o.frequency.value = f * k;
      const g = ctx.createGain();
      g.gain.setValueAtTime(0, t);
      g.gain.linearRampToValueAtTime(a * (1 - i * 0.25), t + 0.003);
      g.gain.setTargetAtTime(0, t + 0.003, 0.9 / k);
      o.connect(g);
      g.connect(out);
      o.start(t);
      o.stop(t + 3.5);
    }
  }
  return ctx.startRendering();
}

async function renderChirp(): Promise<AudioBuffer> {
  const ctx = new OfflineAudioContext(1, SR * 2, SR);
  const out = ctx.destination;
  // a white-eye's little "chii-chuu" phrase
  const calls: [number, number, number, number][] = [
    [0.0, 0.09, 3800, 5200],
    [0.13, 0.08, 5000, 3600],
    [0.3, 0.07, 4200, 5600],
    [0.42, 0.12, 5400, 4000],
    [0.9, 0.08, 4600, 5800],
    [1.02, 0.1, 5600, 4300],
  ];
  for (const [t, d, f0, f1] of calls) {
    const o = ctx.createOscillator();
    o.frequency.setValueAtTime(f0, t);
    o.frequency.exponentialRampToValueAtTime(f1, t + d);
    const fm = ctx.createOscillator();
    fm.frequency.value = 55;
    const fmg = ctx.createGain();
    fmg.gain.value = 180;
    fm.connect(fmg);
    fmg.connect(o.frequency);
    const g = ctx.createGain();
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(0.18, t + 0.012);
    g.gain.setTargetAtTime(0, t + d * 0.6, d * 0.25);
    o.connect(g);
    g.connect(out);
    o.start(t);
    fm.start(t);
    o.stop(t + d + 0.1);
    fm.stop(t + d + 0.1);
  }
  return ctx.startRendering();
}

/** Plays rendered music and ambient sounds through the speech player's AudioContext. */
export class InstrumentPlayer {
  private current: { src: AudioBufferSourceNode; id: string } | null = null;
  private chime: Promise<AudioBuffer> | null = null;
  private chirp: Promise<AudioBuffer> | null = null;
  private generation = 0;

  constructor(private readonly speech: SpeechPlayer) {
    speech.onDisable(() => this.stop());
  }

  /** Synthesize and play a piece (only when sound is on). A newer piece replaces an older one. */
  async play(msg: PlayMsg): Promise<void> {
    const ctx = this.speech.context;
    if (!this.speech.enabled || !ctx || !Array.isArray(msg.notes) || !msg.notes.length) return;
    const gen = ++this.generation;
    let buf: AudioBuffer;
    try {
      buf = await renderPiece(msg);
    } catch (err) {
      console.warn('[music] could not render', err);
      return;
    }
    if (gen !== this.generation || !this.speech.enabled) return;
    this.stop();
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const g = ctx.createGain();
    g.gain.value = 0.9;
    src.connect(g);
    g.connect(ctx.destination);
    src.start();
    this.speech.markBusy(buf.duration * 1000);
    const cur = { src, id: msg.id ?? '' };
    this.current = cur;
    src.onended = () => {
      if (this.current === cur) this.current = null;
      src.disconnect();
      g.disconnect();
    };
  }

  stop(): void {
    const c = this.current;
    this.current = null;
    if (!c) return;
    try {
      c.src.stop();
    } catch {
      /* already stopped */
    }
  }

  /** The wind chime under the eave. */
  async windChime(): Promise<void> {
    this.chime ??= renderChime();
    await this.ambient(this.chime, 0.35);
  }

  /** A white-eye calling from the cherry. */
  async birdCall(): Promise<void> {
    this.chirp ??= renderChirp();
    await this.ambient(this.chirp, 0.25);
  }

  private async ambient(p: Promise<AudioBuffer>, volume: number): Promise<void> {
    const ctx = this.speech.context;
    if (!this.speech.enabled || !ctx) return;
    let buf: AudioBuffer;
    try {
      buf = await p;
    } catch {
      return;
    }
    if (!this.speech.enabled) return;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const g = ctx.createGain();
    g.gain.value = volume;
    src.connect(g);
    g.connect(ctx.destination);
    src.start();
    src.onended = () => {
      src.disconnect();
      g.disconnect();
    };
  }
}
