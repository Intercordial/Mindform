import type { Gesture } from '../protocol';
import { addRot, blendInto, fingerCurl, type PoseMap } from './rig';

/**
 * Procedural gesture clips. Each clip writes absolute targets (`abs`, blended
 * over the base pose by the clip envelope) and additive offsets (`add`,
 * premultiplied after the look layer) for time t in seconds.
 */
export interface GestureFrame {
  abs: PoseMap;
  add: PoseMap;
  /** Vertical hip offset in metres (e.g. a little hop). */
  lift: number;
}

export interface GestureClip {
  duration: number;
  fadeIn: number;
  fadeOut: number;
  sample(t: number, f: GestureFrame): void;
}

const TAU = Math.PI * 2;
const smooth = (x: number) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));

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
    // right hand to chin, left arm folded under it, head tilted up and aside
    // (for a lowered arm: y twists it; + on the right / - on the left folds the forearm inward)
    f.abs.rightUpperArm = [-0.55, 0.55, 1.2];
    f.abs.rightLowerArm = [0, 2.3, 0];
    f.abs.rightHand = [0, 0.2, -0.45];
    fingerCurl('right', 0.55, f.abs);
    f.abs.leftUpperArm = [-0.3, -0.85, -1.3];
    f.abs.leftLowerArm = [0, -1.55, 0];
    f.abs.leftHand = [0, -0.1, 0];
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
    const hold = smooth(t / 0.5) * (1 - smooth((t - 1.3) / 0.6));
    addRot(f.add, 'spine', 0.32 * hold, 0, 0);
    addRot(f.add, 'chest', 0.18 * hold, 0, 0);
    addRot(f.add, 'neck', 0.1 * hold, 0, 0);
    addRot(f.add, 'head', 0.12 * hold, 0, 0);
    // hands together in front
    f.abs.leftUpperArm = [-0.3, -0.55, -1.32];
    f.abs.rightUpperArm = [-0.3, 0.55, 1.32];
    f.abs.leftLowerArm = [0, -0.9, 0];
    f.abs.rightLowerArm = [0, 0.9, 0];
    f.abs.leftHand = [0, -0.25, 0];
    f.abs.rightHand = [0, 0.25, 0];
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

export const GESTURE_CLIPS: Record<Exclude<Gesture, 'none'>, GestureClip> = {
  wave,
  nod,
  shake_head: shakeHead,
  think,
  bow,
  cheer,
};

/** Plays one gesture at a time; a new gesture cross-fades from the old one. */
export class GesturePlayer {
  private clip: GestureClip | null = null;
  private t = 0;
  private prev: { clip: GestureClip; t: number; w: number } | null = null;

  play(name: Gesture): void {
    if (name === 'none') return;
    const clip = GESTURE_CLIPS[name];
    if (!clip) return;
    if (this.clip) {
      const w = this.weight(this.clip, this.t);
      if (w > 0.05) this.prev = { clip: this.clip, t: this.t, w };
    }
    this.clip = clip;
    this.t = 0;
  }

  get active(): boolean {
    return this.clip !== null || this.prev !== null;
  }

  private weight(c: GestureClip, t: number): number {
    return smooth(t / c.fadeIn) * (1 - smooth((t - (c.duration - c.fadeOut)) / c.fadeOut));
  }

  /**
   * Advance and blend into the frame's pose: absolute targets are blended into
   * `pose` by the clip envelope, additive offsets are accumulated into `add`.
   * Returns the vertical hip lift in metres.
   */
  update(dt: number, pose: PoseMap, add: PoseMap): number {
    let lift = 0;
    if (this.prev) {
      this.prev.t += dt;
      this.prev.w -= dt * 2.5;
      if (this.prev.w <= 0 || this.prev.t >= this.prev.clip.duration) this.prev = null;
      else lift += this.blend(this.prev.clip, this.prev.t, this.prev.w, pose, add);
    }
    if (this.clip) {
      this.t += dt;
      if (this.t >= this.clip.duration) this.clip = null;
      else lift += this.blend(this.clip, this.t, this.weight(this.clip, this.t), pose, add);
    }
    return lift;
  }

  private blend(clip: GestureClip, t: number, w: number, pose: PoseMap, add: PoseMap): number {
    const f: GestureFrame = { abs: {}, add: {}, lift: 0 };
    clip.sample(t, f);
    blendInto(pose, f.abs, w);
    for (const k in f.add) {
      const r = f.add[k as keyof PoseMap]!;
      addRot(add, k as keyof PoseMap, r[0] * w, r[1] * w, r[2] * w);
    }
    return f.lift * w;
  }
}
