import * as THREE from 'three';
import { backdropFor } from '../daylight';
import { QUALITY, type RuntimeQuality } from './quality';
import { REFLECT_LAYER } from './water';

/**
 * The scene's sun, sky and fill light. They belong to no plot: the focus plot
 * chooses the light rigs (Sora's house has one for the studio and one for the
 * garden, blended by the view), every plot is lit by them. The sun's shadow
 * box follows the rig, so only the focus plot casts shadows.
 */

/** Per-view light rig: sun direction (toward the sun), shadow box, fill direction, ground bounce. */
export interface LightRig {
  sunDir: THREE.Vector3;
  shadowCentre: THREE.Vector3;
  shadowHalf: number;
  fillDir: THREE.Vector3;
  hemiGround: THREE.Color;
  moon: number;
}

/** Sky colours and the sun, for shaders that need them (the pond, the cherry trees). */
export type SkyListener = (d: number, skyTop: THREE.Color, skyLow: THREE.Color, sunDir: THREE.Vector3, sunColor: THREE.Color) => void;

/** `rgb(r g b)` / `rgb(r, g, b)` (sRGB 0..255) into a colour. */
function cssRgb(css: string, out: THREE.Color): THREE.Color {
  const m = css.match(/[\d.]+/g);
  if (!m || m.length < 3) return out;
  return out.setRGB(Number(m[0]) / 255, Number(m[1]) / 255, Number(m[2]) / 255, THREE.SRGBColorSpace);
}

const smooth = (a: number, b: number, x: number) => {
  const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

/** An open-air rig around a point: side light from the east, like the garden's. */
export function outdoorRig(centre: THREE.Vector3, half = 14): LightRig {
  return {
    sunDir: new THREE.Vector3(0.72, 0.66, -0.2).normalize(),
    shadowCentre: centre.clone(),
    shadowHalf: half,
    fillDir: new THREE.Vector3(-0.55, 0.55, -0.75).normalize(),
    hemiGround: new THREE.Color('#a9b77f'),
    moon: 0.55,
  };
}

export class Lighting {
  readonly group = new THREE.Group();
  private readonly hemi = new THREE.HemisphereLight('#e6eefa', '#d2b08c', 1);
  private readonly sun = new THREE.DirectionalLight('#fff3e0', 2.5);
  private readonly fill = new THREE.DirectionalLight('#ffffff', 1);
  private rigA: LightRig;
  private rigB: LightRig;
  private daylight = 1;
  private blend = 0;
  private readonly listeners = new Set<SkyListener>();

  private readonly hemiDaySky = new THREE.Color('#e9f0fb');
  private readonly hemiNightSky = new THREE.Color('#6d72b5');
  private readonly hemiNightGround = new THREE.Color('#4a3442');
  private readonly sunDay = new THREE.Color('#fff4e2');
  private readonly sunGold = new THREE.Color('#ffae70');
  private readonly moonColor = new THREE.Color('#8fa4e8');
  private readonly fillDay = new THREE.Color('#ffffff');
  private readonly fillNight = new THREE.Color('#ffc996');
  private readonly sunDir = new THREE.Vector3();
  private readonly centre = new THREE.Vector3();
  private readonly tmpColor = new THREE.Color();
  private readonly skyTop = new THREE.Color();
  private readonly skyLow = new THREE.Color();

  constructor() {
    this.group.name = 'lighting';
    const sun = this.sun;
    sun.castShadow = true;
    sun.shadow.mapSize.set(QUALITY.shadowSize, QUALITY.shadowSize);
    sun.shadow.bias = -0.0005;
    sun.shadow.normalBias = 0.025;
    sun.shadow.radius = 3;
    sun.shadow.camera.near = 0.5;
    sun.shadow.camera.far = 40;
    this.group.add(this.hemi, sun, sun.target, this.fill, this.fill.target);
    // the pond's reflection camera only sees the reflect layer: lights must be on it too
    for (const l of [this.hemi, sun, this.fill]) l.layers.enable(REFLECT_LAYER);
    this.rigA = this.rigB = outdoorRig(new THREE.Vector3());
  }

  /** Light rigs at blend 0 and 1. */
  setRigs(a: LightRig, b: LightRig = a): void {
    this.rigA = a;
    this.rigB = b;
    this.apply();
  }

  /** Called with the sky after every change (and once now). */
  onSky(fn: SkyListener): () => void {
    this.listeners.add(fn);
    this.apply();
    return () => this.listeners.delete(fn);
  }

  setDaylight(d: number): void {
    this.daylight = THREE.MathUtils.clamp(d, 0, 1);
    this.apply();
  }

  get currentDaylight(): number {
    return this.daylight;
  }

  /** 0 = the first rig (the studio) .. 1 = the second (the garden). */
  setBlend(k: number): void {
    this.blend = THREE.MathUtils.clamp(k, 0, 1);
    this.apply();
  }

  setQuality(q: RuntimeQuality): void {
    const sun = this.sun;
    if (sun.shadow.mapSize.x !== q.shadowSize) {
      sun.shadow.mapSize.set(q.shadowSize, q.shadowSize);
      sun.shadow.map?.dispose();
      sun.shadow.map = null; // re-created at the new size on the next frame
    }
  }

  /** Recompute everything from daylight, blend and rigs (the M6 studio/garden light, unchanged). */
  apply(): void {
    const { hemi, sun, fill, rigA: studioRig, rigB: gardenRig, sunDir, centre, tmpColor } = this;
    const d = this.daylight;
    const k = smooth(0, 1, this.blend);
    const golden = smooth(0.05, 0.35, d) * (1 - smooth(0.45, 0.85, d));
    const dayK = smooth(0.08, 0.55, d);
    hemi.intensity = THREE.MathUtils.lerp(1.05 + 0.85 * d, 0.85 + 0.55 * d, k);
    hemi.color.lerpColors(this.hemiNightSky, this.hemiDaySky, smooth(0.1, 0.7, d));
    tmpColor.lerpColors(studioRig.hemiGround, gardenRig.hemiGround, k);
    hemi.groundColor.lerpColors(this.hemiNightGround, tmpColor, smooth(0.1, 0.7, d));
    // the sun (the moon at night: same light, cool and dim)
    const moon = THREE.MathUtils.lerp(studioRig.moon, gardenRig.moon, k);
    sun.intensity = (THREE.MathUtils.lerp(3.4, 4.1, k) + golden * 1.4 * k) * dayK + moon * (1 - dayK);
    sun.color.lerpColors(this.sunGold, this.sunDay, 1 - golden).lerp(this.moonColor, 1 - dayK);
    sunDir.copy(studioRig.sunDir).lerp(gardenRig.sunDir, k).normalize();
    // a low sun at golden hour
    const lift = 0.55 + 0.45 * smooth(0.3, 0.9, d);
    sunDir.y *= lift;
    sunDir.normalize();
    centre.lerpVectors(studioRig.shadowCentre, gardenRig.shadowCentre, k);
    const half = THREE.MathUtils.lerp(studioRig.shadowHalf, gardenRig.shadowHalf, k);
    sun.target.position.copy(centre);
    sun.position.copy(centre).addScaledVector(sunDir, 16);
    const sc = sun.shadow.camera;
    if (sc.right !== half) {
      sc.left = -half;
      sc.right = half;
      sc.top = half;
      sc.bottom = -half;
      sc.updateProjectionMatrix();
    }
    fill.intensity = THREE.MathUtils.lerp(0.75 + 0.55 * d, 0.45 + 0.35 * d, k);
    fill.color.lerpColors(this.fillNight, this.fillDay, smooth(0.1, 0.6, d));
    const fd = new THREE.Vector3().copy(studioRig.fillDir).lerp(gardenRig.fillDir, k).normalize();
    fill.target.position.copy(centre).setY(0.8);
    fill.position.copy(fill.target.position).addScaledVector(fd, 10);
    // sky colours for the water, from the page backdrop
    const b = backdropFor(d);
    cssRgb(b.top, this.skyTop);
    cssRgb(b.bottom, this.skyLow);
    for (const fn of this.listeners) fn(d, this.skyTop, this.skyLow, sunDir, sun.color);
  }
}
