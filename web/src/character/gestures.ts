import * as THREE from 'three';
import type { ArmTarget } from './ik';
import { addRot, fingerCurl, type PoseMap } from './rig';

/**
 * Procedural gesture clips: the fallback when no motion-capture clip is
 * available, and the only source for small head gestures (nod, shake_head).
 * Each clip writes absolute targets (`abs`, blended over the body pose by the
 * clip envelope), additive offsets (`add`, premultiplied after the look
 * layer) and optional wrist targets for the arm IK, for time t in seconds.
 */
export interface GestureFrame {
  abs: PoseMap;
  add: PoseMap;
  /** Vertical hip offset in metres (e.g. a little hop). */
  lift: number;
  ik: { left?: ArmTarget; right?: ArmTarget };
}

export interface GestureClip {
  duration: number;
  fadeIn: number;
  fadeOut: number;
  sample(t: number, f: GestureFrame): void;
}

/** Every gesture the world protocol knows (besides "none"). */
export const GESTURE_NAMES = [
  'wave',
  'nod',
  'shake_head',
  'think',
  'bow',
  'cheer',
  'clap',
  'stretch',
  'dance',
  'shy',
  'laugh',
] as const;
export type GestureName = (typeof GESTURE_NAMES)[number];

export function isGestureName(g: string): g is GestureName {
  return (GESTURE_NAMES as readonly string[]).includes(g);
}

const TAU = Math.PI * 2;
const smooth = (x: number) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));
/** 0 -> 1 over [a, a+da], back to 0 over [b, b+db]. */
const hold = (t: number, a: number, da: number, b: number, db: number) => smooth((t - a) / da) * (1 - smooth((t - b) / db));
const v3 = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);

const wave: GestureClip = {
  duration: 2.6,
  fadeIn: 0.35,
  fadeOut: 0.45,
  sample(t, f) {
    const swing = Math.sin(t * TAU * 1.6) * 0.32;
    f.abs.rightShoulder = [0, 0, -0.12];
    f.abs.rightUpperArm = [-0.1, 0.42, -0.38];
    f.abs.rightLowerArm = [0, 0.15, -1.25 + swing];
    f.abs.rightHand = [0, 0.1, -0.1];
    fingerCurl('right', -0.15, f.abs);
    f.abs.rightThumbProximal = [0, -0.1, 0];
    addRot(f.add, 'head', 0, -0.06, 0.1);
    addRot(f.add, 'upperChest', 0, -0.04, 0.03);
  },
};

const nod: GestureClip = {
  duration: 1.3,
  fadeIn: 0.1,
  fadeOut: 0.2,
  sample(t, f) {
    // two nods, the second smaller
    const k = t < 0.6 ? Math.sin((t / 0.6) * Math.PI) : 0.6 * Math.sin(((t - 0.6) / 0.55) * Math.PI);
    const a = Math.max(0, k);
    addRot(f.add, 'head', 0.26 * a, 0, 0);
    addRot(f.add, 'neck', 0.1 * a, 0, 0);
  },
};

const shakeHead: GestureClip = {
  duration: 1.5,
  fadeIn: 0.15,
  fadeOut: 0.3,
  sample(t, f) {
    const a = Math.sin(t * TAU * 1.9) * (1 - t / 1.8);
    addRot(f.add, 'head', 0.04, 0.34 * a, 0);
    addRot(f.add, 'neck', 0, 0.12 * a, 0);
  },
};

const think: GestureClip = {
  duration: 3.2,
  fadeIn: 0.5,
  fadeOut: 0.6,
  sample(t, f) {
    // right hand to the chin, left forearm across the waist under the right elbow, head tilted up and aside
    f.ik.right = { pos: v3(-0.03, 0.0, 0.16), pole: v3(-0.3, -1, 0) };
    f.ik.left = { pos: v3(-0.09, -0.3, 0.15), pole: v3(0.6, -1, -0.2) };
    f.abs.rightHand = [0, 0.25, 0.55];
    fingerCurl('right', 0.55, f.abs);
    f.abs.leftHand = [0, -0.2, 0];
    const bob = Math.sin(t * 1.6) * 0.02;
    addRot(f.add, 'head', -0.12 + bob, 0.12, -0.14);
    addRot(f.add, 'neck', -0.04, 0.04, -0.04);
  },
};

const bow: GestureClip = {
  duration: 2.2,
  fadeIn: 0.45,
  fadeOut: 0.6,
  sample(t, f) {
    const k = hold(t, 0, 0.5, 1.3, 0.6);
    addRot(f.add, 'spine', 0.32 * k, 0, 0);
    addRot(f.add, 'chest', 0.18 * k, 0, 0);
    addRot(f.add, 'neck', 0.1 * k, 0, 0);
    addRot(f.add, 'head', 0.12 * k, 0, 0);
    // hands together in front of the hips
    f.ik.left = { pos: v3(0.03, -0.52, 0.12) };
    f.ik.right = { pos: v3(-0.03, -0.52, 0.12) };
    f.abs.leftHand = [0, -0.3, 0];
    f.abs.rightHand = [0, 0.3, 0];
  },
};

const cheer: GestureClip = {
  duration: 1.9,
  fadeIn: 0.2,
  fadeOut: 0.45,
  sample(t, f) {
    const pump = Math.sin(t * TAU * 1.5);
    f.abs.leftShoulder = [0, 0, 0.15];
    f.abs.rightShoulder = [0, 0, -0.15];
    f.abs.leftUpperArm = [0, -0.25, 0.62 + pump * 0.12];
    f.abs.rightUpperArm = [0, 0.25, -0.62 - pump * 0.12];
    f.abs.leftLowerArm = [0, -0.2, 0.45];
    f.abs.rightLowerArm = [0, 0.2, -0.45];
    fingerCurl('left', 1, f.abs);
    fingerCurl('right', 1, f.abs);
    f.lift = 0.035 * Math.max(0, pump);
    addRot(f.add, 'head', -0.1, 0, 0);
  },
};

const clap: GestureClip = {
  duration: 2.4,
  fadeIn: 0.3,
  fadeOut: 0.4,
  sample(t, f) {
    // four claps in front of the chest
    const open = 0.5 + 0.5 * Math.cos(Math.max(0, t - 0.3) * TAU * 2.4);
    const gap = 0.045 + 0.1 * open;
    f.ik.left = { pos: v3(gap, -0.2, 0.25), pole: v3(0.5, -1, -0.4) };
    f.ik.right = { pos: v3(-gap, -0.2, 0.25), pole: v3(-0.5, -1, -0.4) };
    // palms facing each other
    f.abs.leftHand = [-0.7, -0.35, 0];
    f.abs.rightHand = [-0.7, 0.35, 0];
    fingerCurl('left', -0.1, f.abs);
    fingerCurl('right', -0.1, f.abs);
    addRot(f.add, 'head', 0.05 + 0.03 * (1 - open), 0, 0);
    addRot(f.add, 'spine', 0.02 * (1 - open), 0, 0);
  },
};

const stretch: GestureClip = {
  duration: 3.4,
  fadeIn: 0.6,
  fadeOut: 0.7,
  sample(t, f) {
    const up = hold(t, 0.1, 0.8, 2.4, 0.7);
    const lean = Math.sin(Math.max(0, t - 0.9) * TAU * 0.45) * up;
    f.ik.left = { pos: v3(0.05, 0.42, 0.05), pole: v3(1, 0.2, -0.2) };
    f.ik.right = { pos: v3(-0.05, 0.42, 0.05), pole: v3(-1, 0.2, -0.2) };
    f.abs.leftHand = [0, 0, 0.4];
    f.abs.rightHand = [0, 0, -0.4];
    addRot(f.add, 'spine', -0.08 * up, 0, 0.1 * lean);
    addRot(f.add, 'chest', -0.06 * up, 0, 0.06 * lean);
    addRot(f.add, 'head', -0.12 * up, 0, 0);
    f.lift = 0.012 * up;
  },
};

const dance: GestureClip = {
  duration: 4.8,
  fadeIn: 0.35,
  fadeOut: 0.5,
  sample(t, f) {
    // a light idol step: sway on the beat, arms trade places every two beats
    const beat = t * 2.2;
    const sway = Math.sin(beat * Math.PI);
    const bounce = Math.abs(Math.sin(beat * Math.PI));
    const side = Math.floor(beat / 2) % 2 === 0 ? 1 : -1;
    addRot(f.add, 'hips', 0, 0.1 * sway, 0.07 * sway);
    addRot(f.add, 'spine', 0, -0.06 * sway, -0.08 * sway);
    addRot(f.add, 'head', 0.05 * bounce, 0.08 * sway, 0.12 * sway);
    f.abs.leftUpperLeg = [-0.12 * Math.max(0, sway), 0, -0.04];
    f.abs.rightUpperLeg = [-0.12 * Math.max(0, -sway), 0, 0.04];
    f.abs.leftLowerLeg = [0.3 * Math.max(0, sway), 0, 0];
    f.abs.rightLowerLeg = [0.3 * Math.max(0, -sway), 0, 0];
    f.lift = -0.025 * bounce;
    const upPos = v3(0.22, 0.3, 0.14);
    const hipPos = v3(0.17, -0.42, -0.02);
    const point = side > 0 ? 'left' : 'right';
    const rest = side > 0 ? 'right' : 'left';
    const s = (k: 'left' | 'right') => (k === 'left' ? 1 : -1);
    f.ik[point] = { pos: v3(upPos.x * s(point), upPos.y, upPos.z), pole: v3(s(point), -0.3, -0.4) };
    f.ik[rest] = { pos: v3(hipPos.x * s(rest), hipPos.y, hipPos.z), pole: v3(s(rest), 0, -0.6) };
    fingerCurl(rest, 0.8, f.abs);
  },
};

const shy: GestureClip = {
  duration: 3,
  fadeIn: 0.45,
  fadeOut: 0.6,
  sample(t, f) {
    const k = hold(t, 0, 0.5, 2.2, 0.6);
    const sway = Math.sin(t * TAU * 0.7) * k;
    // hands clasped low in front, shoulders up, head down and aside, one knee in
    f.ik.left = { pos: v3(0.03, -0.5, 0.15), pole: v3(0.5, -1, -0.2) };
    f.ik.right = { pos: v3(-0.03, -0.5, 0.15), pole: v3(-0.5, -1, -0.2) };
    f.abs.leftHand = [0, -0.4, 0.2];
    f.abs.rightHand = [0, 0.4, -0.2];
    addRot(f.add, 'leftShoulder', 0, 0, 0.12 * k);
    addRot(f.add, 'rightShoulder', 0, 0, -0.12 * k);
    addRot(f.add, 'neck', 0.12 * k, 0, 0);
    addRot(f.add, 'head', 0.2 * k, 0.15 * k, 0.16 * k);
    addRot(f.add, 'spine', 0.03 * k, 0.06 * sway, 0);
    addRot(f.add, 'hips', 0, 0.05 * sway, 0);
    f.abs.leftUpperLeg = [-0.1 * k, 0.12 * k, 0.04 * k];
    f.abs.leftLowerLeg = [0.25 * k, 0, 0];
    f.abs.leftFoot = [-0.1 * k, 0, 0];
  },
};

const laugh: GestureClip = {
  duration: 2.6,
  fadeIn: 0.25,
  fadeOut: 0.5,
  sample(t, f) {
    const k = hold(t, 0, 0.3, 1.9, 0.6);
    const chuckle = Math.abs(Math.sin(t * TAU * 2.6)) * k;
    // right hand near the mouth, left hand on the tummy; head back, then a bouncing chuckle
    f.ik.right = { pos: v3(-0.03, 0.0, 0.17), pole: v3(-0.4, -1, -0.1) };
    f.ik.left = { pos: v3(0.05, -0.36, 0.15), pole: v3(0.8, -1, -0.3) };
    f.abs.rightHand = [0, 0.3, 0.4];
    fingerCurl('right', 0.4, f.abs);
    addRot(f.add, 'head', -0.14 * k + 0.06 * chuckle, 0, 0.06 * k);
    addRot(f.add, 'spine', -0.04 * k + 0.05 * chuckle, 0, 0);
    addRot(f.add, 'leftShoulder', 0, 0, 0.05 * chuckle);
    addRot(f.add, 'rightShoulder', 0, 0, -0.05 * chuckle);
  },
};

export const GESTURE_CLIPS: Record<GestureName, GestureClip> = {
  wave,
  nod,
  shake_head: shakeHead,
  think,
  bow,
  cheer,
  clap,
  stretch,
  dance,
  shy,
  laugh,
};

export interface GestureSample extends GestureFrame {
  /** envelope weight */
  w: number;
}

/** Plays one procedural gesture at a time; a new gesture cross-fades from the old one. */
export class GesturePlayer {
  private clip: GestureClip | null = null;
  private t = 0;
  private prev: { clip: GestureClip; t: number; w: number } | null = null;

  play(name: string): boolean {
    if (!isGestureName(name)) return false;
    const clip = GESTURE_CLIPS[name];
    if (this.clip) {
      const w = this.weight(this.clip, this.t);
      if (w > 0.05) this.prev = { clip: this.clip, t: this.t, w };
    }
    this.clip = clip;
    this.t = 0;
    return true;
  }

  /** Fade out what is playing. */
  stop(): void {
    if (this.clip) {
      const w = this.weight(this.clip, this.t);
      if (w > 0.05) this.prev = { clip: this.clip, t: this.t, w };
      this.clip = null;
    }
  }

  get active(): boolean {
    return this.clip !== null || this.prev !== null;
  }

  private weight(c: GestureClip, t: number): number {
    return smooth(t / c.fadeIn) * (1 - smooth((t - (c.duration - c.fadeOut)) / c.fadeOut));
  }

  /** Advance and return the frames to blend (the fading-out one first). */
  update(dt: number): GestureSample[] {
    const out: GestureSample[] = [];
    if (this.prev) {
      this.prev.t += dt;
      this.prev.w -= dt * 2.5;
      if (this.prev.w <= 0 || this.prev.t >= this.prev.clip.duration) this.prev = null;
      else out.push(this.sample(this.prev.clip, this.prev.t, this.prev.w));
    }
    if (this.clip) {
      this.t += dt;
      if (this.t >= this.clip.duration) this.clip = null;
      else out.push(this.sample(this.clip, this.t, this.weight(this.clip, this.t)));
    }
    return out;
  }

  private sample(clip: GestureClip, t: number, w: number): GestureSample {
    const f: GestureSample = { abs: {}, add: {}, lift: 0, ik: {}, w };
    clip.sample(t, f);
    return f;
  }
}
