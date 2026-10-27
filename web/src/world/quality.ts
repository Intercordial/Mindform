/**
 * Rendering quality. Phones and weak GPUs get a low-power profile: a lower
 * pixel ratio, a smaller shadow map, a half-resolution pond reflection, fewer
 * petals, fireflies, lantern lights and blossoms. `?quality=high|low` forces a
 * profile; otherwise it is chosen from the device and may step down once or
 * twice if frames turn out slow (see `FrameBudget`).
 *
 * Build-time settings (blossom density, number of lights) are read when the
 * stage is built; runtime settings can change at any time (`Stage.setQuality`).
 */

export type QualityLevel = 'high' | 'low' | 'minimal';

export interface RuntimeQuality {
  /** Upper bound for the renderer's pixel ratio. */
  dprCap: number;
  shadowSize: number;
  /** Pond reflection resolution as a fraction of the drawing buffer (0 = no reflection pass). */
  reflectScale: number;
  /** MSAA samples for the reflection. */
  reflectSamples: number;
  petals: number;
  fireflies: number;
  /** Whether the cherry trees cast shadows (their dappled shade on the lawn; alpha-tested, so costly). */
  treeShadows: boolean;
}

export interface Quality extends RuntimeQuality {
  level: QualityLevel;
  /** Forced by the URL (no automatic stepping). */
  forced: boolean;
  /** Point lights in the stone lanterns. */
  lanternLights: number;
  /** The fairy lights' three fill lights in the studio. */
  fairyFills: boolean;
  /** Blossom count scale for the cherry trees. */
  blossomDensity: number;
}

const PROFILES: Record<QualityLevel, Omit<Quality, 'level' | 'forced'>> = {
  high: { dprCap: 2, shadowSize: 2048, reflectScale: 0.4, reflectSamples: 2, petals: 1500, fireflies: 46, treeShadows: true, lanternLights: 3, fairyFills: true, blossomDensity: 1 },
  low: { dprCap: 1.5, shadowSize: 1024, reflectScale: 0.22, reflectSamples: 0, petals: 600, fireflies: 24, treeShadows: true, lanternLights: 1, fairyFills: false, blossomDensity: 0.72 },
  // only reached by stepping down at run time (build-time parts stay as built)
  minimal: { dprCap: 1, shadowSize: 512, reflectScale: 0, reflectSamples: 0, petals: 300, fireflies: 12, treeShadows: true, lanternLights: 1, fairyFills: false, blossomDensity: 0.72 },
};

/** Phones, tablets and small screens: a coarse pointer or a small screen. */
export function isLowPowerDevice(): boolean {
  const coarse = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
  const small = typeof screen !== 'undefined' && Math.min(screen.width, screen.height) <= 600;
  const fewCores = typeof navigator !== 'undefined' && (navigator.hardwareConcurrency ?? 8) <= 2;
  return coarse || small || fewCores;
}

export function profile(level: QualityLevel, forced: boolean): Quality {
  return { level, forced, ...PROFILES[level] };
}

/** The profile for this page: `?quality=high|low` wins, else the device decides. */
export function chooseQuality(param: string | null): Quality {
  if (param === 'high' || param === 'low') return profile(param, true);
  return profile(isLowPowerDevice() ? 'low' : 'high', false);
}

/** The current profile (set once before the stage is built, then possibly stepped down). */
export const QUALITY: Quality = profile('high', false);

export function setQuality(q: Quality): void {
  Object.assign(QUALITY, q);
}

/**
 * Watches frame times: if frames are slow for a few seconds (median above
 * ~30 ms), asks to step the quality down one level. It starts measuring a
 * little after load, ignores hidden tabs, and gives up after reaching the
 * lowest level.
 */
export class FrameBudget {
  private samples: number[] = [];
  private last = 0;
  private waitUntil: number;

  private readonly onSlow: () => boolean;

  constructor(onSlow: () => boolean, startDelayMs = 4000) {
    this.onSlow = onSlow;
    this.waitUntil = performance.now() + startDelayMs;
  }

  /** Call once per frame with the rAF timestamp. */
  frame(now: number): void {
    const dt = now - this.last;
    this.last = now;
    if (document.visibilityState !== 'visible' || now < this.waitUntil || dt <= 0 || dt > 250) return;
    this.samples.push(dt);
    if (this.samples.length < 150) return;
    const sorted = this.samples.slice().sort((a, b) => a - b);
    const median = sorted[sorted.length >> 1];
    this.samples.length = 0;
    // let a new level settle (shaders, shadow maps) before judging it
    this.waitUntil = now + 3000;
    if (median > 30 && !this.onSlow()) this.waitUntil = Infinity;
  }
}

// ---- immersive (XR) ---------------------------------------------------------------------

/** XR framebuffer scale (below 1 saves fill rate; above 1 has no effect on visionOS). Set before the session starts. */
export const XR_FRAMEBUFFER_SCALE = 0.85;

/** The framebuffer scale for a session: `?xrscale=` (clamped to 0.5..1) or the default. */
export function xrFramebufferScale(param: string | null): number {
  const v = param === null ? NaN : Number(param);
  return Number.isFinite(v) && v > 0 ? Math.min(1, Math.max(0.5, v)) : XR_FRAMEBUFFER_SCALE;
}

/** The immersive runtime quality: the world's settings plus how the characters are drawn (applied by the XR mode). */
export interface XRQuality extends RuntimeQuality {
  /** The characters' toon outlines: MToon draws a second hull of every mesh, in both eyes and in the shadow map. */
  outlines: boolean;
  /** Whether the characters cast real shadows (off: only the soft blob shadow under their feet). */
  characterShadows: boolean;
}

/**
 * The runtime quality while immersed, from the page's profile: both eyes are
 * rendered every frame at a high resolution, so the reflection pass is off
 * (on at 0.3 only with `?quality=high`), shadows are 1024 and there are fewer
 * particles. The pixel ratio cap does not apply (the XR layer has its own size).
 */
export function xrQuality(base: Quality): XRQuality {
  return {
    dprCap: base.dprCap,
    shadowSize: Math.min(base.shadowSize, 1024),
    reflectScale: base.forced && base.level === 'high' ? 0.3 : 0,
    reflectSamples: 0,
    petals: Math.round(base.petals * 0.5),
    fireflies: Math.round(base.fireflies * 0.6),
    treeShadows: base.treeShadows,
    outlines: true,
    characterShadows: true,
  };
}

/**
 * One step down of the XR runtime quality, the biggest saving first; null at
 * the bottom. Per frame (both eyes and the shadow map) in the garden with the
 * three characters, about 900k triangles and 280 draw calls at the start: the
 * reflection is a whole extra scene per eye; the outlines are about 240k
 * triangles and 55 calls; the characters' shadows 80k and 20 more; the trees'
 * shadows 90k (alpha-tested); a 512 shadow map saves fill rate only; the
 * particles a few thousand (docs/design/XR.md §7).
 */
export function stepDownXR(q: XRQuality): string | null {
  if (q.reflectScale > 0) {
    q.reflectScale = 0;
    return 'reflection off';
  }
  if (q.outlines) {
    q.outlines = false;
    return 'outlines off';
  }
  if (q.characterShadows) {
    q.characterShadows = false;
    return 'character shadows off';
  }
  if (q.treeShadows) {
    q.treeShadows = false;
    return 'tree shadows off';
  }
  if (q.shadowSize > 512) {
    q.shadowSize = 512;
    return 'shadows 512';
  }
  if (q.petals > 150) {
    q.petals = Math.round(q.petals / 2);
    q.fireflies = Math.round(q.fireflies / 2);
    return `particles ${q.petals} petals / ${q.fireflies} fireflies`;
  }
  return null;
}

/** The display rate taken when the session reports none: visionOS shows immersive pages at 90 Hz and has no frame-rate API. */
export const XR_ASSUMED_HZ = 90;

/**
 * A window's median frame interval above this many display intervals is slow.
 * On a display paced by vsync a missed frame doubles the interval, so any factor
 * between 1 and 2 sees the same; 1.6 also leaves alone a 60 Hz display that
 * reports no rate (taken as 90 Hz).
 */
export const XR_SLOW_FACTOR = 1.6;

/**
 * Watches XR frame intervals: after a settling time, the median of each
 * window of frames is compared with the display's frame interval (the
 * session's nominal frame rate, else `XR_ASSUMED_HZ`; lowered to the shortest
 * stable interval seen, the 10th percentile of a window, if the display turns
 * out faster). A median above `XR_SLOW_FACTOR` times that asks to step down;
 * `onSlow` returns false when there is nothing left to drop. The framebuffer
 * scale cannot change during a session, so it is not a step.
 */
export class XRFrameBudget {
  private readonly samples = new Float64Array(150);
  private readonly sorted = new Float64Array(150);
  private n = 0;
  private last = 0;
  private waitUntil = Infinity;
  private reference = Infinity;

  private readonly onSlow: (median: number, reference: number) => boolean;

  /** (A plain field, not a parameter property: Node's type stripping loads this module in web/test.) */
  constructor(onSlow: (median: number, reference: number) => boolean) {
    this.onSlow = onSlow;
  }

  /** Session start (`now` on the frame clock), with the session's nominal frame rate if it reports one: settle 5 s before judging. */
  start(now: number, nominalHz?: number): void {
    this.n = 0;
    this.last = 0;
    this.waitUntil = now + 5000;
    // not from measurement alone: a session slow from its first frame would take its own rate for the display's
    this.reference = 1000 / (nominalHz && nominalHz > 0 ? nominalHz : XR_ASSUMED_HZ);
  }

  stop(): void {
    this.waitUntil = Infinity;
  }

  /** Call once per XR frame with the frame's timestamp (ms). */
  frame(now: number): void {
    const dt = now - this.last;
    this.last = now;
    if (now < this.waitUntil || dt <= 0 || dt > 250) return;
    this.samples[this.n++] = dt;
    if (this.n < this.samples.length) return;
    this.n = 0;
    this.sorted.set(this.samples);
    this.sorted.sort();
    const median = this.sorted[this.sorted.length >> 1];
    this.reference = Math.min(this.reference, this.sorted[Math.floor(this.sorted.length * 0.1)]);
    if (median <= XR_SLOW_FACTOR * this.reference) return;
    // let a new level settle (shadow maps, shaders) before judging it
    this.waitUntil = now + 3000;
    if (!this.onSlow(median, this.reference)) this.waitUntil = Infinity;
  }
}
