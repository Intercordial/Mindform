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
  high: { dprCap: 2, shadowSize: 2048, reflectScale: 0.4, reflectSamples: 2, petals: 1500, fireflies: 46, lanternLights: 3, fairyFills: true, blossomDensity: 1 },
  low: { dprCap: 1.5, shadowSize: 1024, reflectScale: 0.22, reflectSamples: 0, petals: 600, fireflies: 24, lanternLights: 1, fairyFills: false, blossomDensity: 0.72 },
  // only reached by stepping down at run time (build-time parts stay as built)
  minimal: { dprCap: 1, shadowSize: 512, reflectScale: 0, reflectSamples: 0, petals: 300, fireflies: 12, lanternLights: 1, fairyFills: false, blossomDensity: 0.72 },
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

  constructor(private readonly onSlow: () => boolean, startDelayMs = 4000) {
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
