import * as THREE from 'three';
import { HIPS_PROXY, MOTION_BONES, proxyName, type MotionClip, type MotionLibrary } from './motion-library';
import type { Bone } from './rig';

const TAU = Math.PI * 2;
const smooth = (x: number) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));
const damp = (cur: number, target: number, rate: number, dt: number) => cur + (target - cur) * (1 - Math.exp(-rate * dt));
/** Shared "nothing busy" set for action lookups on the per-frame path (never mutated). */
const NONE_BUSY: ReadonlySet<THREE.AnimationAction> = new Set();

/** One AnimationMixer driving a flat group of proxy nodes (one per humanoid bone, plus the hips offset). */
class ProxyMixer {
  readonly root = new THREE.Group();
  readonly nodes = new Map<Bone, THREE.Object3D>();
  readonly hips = new THREE.Object3D();
  readonly mixer: THREE.AnimationMixer;
  /** actions per clip; a second copy lets a clip cross-fade into itself */
  private pool = new Map<string, THREE.AnimationAction[]>();

  constructor() {
    for (const b of MOTION_BONES) {
      const o = new THREE.Object3D();
      o.name = proxyName(b);
      this.root.add(o);
      this.nodes.set(b, o);
    }
    this.hips.name = HIPS_PROXY;
    this.root.add(this.hips);
    this.mixer = new THREE.AnimationMixer(this.root);
  }

  /** An action for `c` that is not in `busy`. */
  action(c: MotionClip, busy: ReadonlySet<THREE.AnimationAction> = NONE_BUSY): THREE.AnimationAction {
    let list = this.pool.get(c.name);
    if (!list) this.pool.set(c.name, (list = []));
    let a = list.find((x) => !busy.has(x));
    if (!a) {
      a = this.mixer.clipAction(list.length ? c.clip.clone() : c.clip);
      a.clampWhenFinished = true;
      list.push(a);
    }
    return a;
  }

  dispose(): void {
    this.mixer.stopAllAction();
    this.mixer.uncacheRoot(this.root);
  }
}

interface Playing {
  clip: MotionClip;
  action: THREE.AnimationAction;
  t: number;
  /** linear fade amount 0..1 (weight = smoothstep of it) */
  raw: number;
  fadeIn: number;
  fadeOut: number;
  loop: boolean;
  out: boolean;
}

/**
 * Motion-capture layer of an avatar: a base mixer (idle variations and a walk
 * cycle phase-locked to the avatar's stride) and an overlay mixer (one-shot
 * gestures and held activity loops, cross-faded). The avatar blends the
 * proxies' rotations over its procedural pose with per-body-part weights and
 * adds the procedural look, face and breathing on top.
 */
export class MotionLayer {
  private readonly base = new ProxyMixer();
  private readonly over = new ProxyMixer();
  private readonly idles: MotionClip[];
  private readonly walk: MotionClip | null;
  private idleW: number[];
  private idleTarget = 0;
  private nextSwitch: number;
  private clock = 0;
  private playing: Playing[] = [];
  private overW = 0;
  private armW = { left: 0, right: 0 };
  /** Scratch weights for the overlay layer (reused every frame). */
  private weights: number[] = [];

  constructor(readonly lib: MotionLibrary) {
    this.idles = lib.byRole('idle');
    this.walk = lib.first('walk');
    this.idleTarget = this.idles.length ? Math.floor(Math.random() * this.idles.length) : 0;
    this.idleW = this.idles.map((_, i) => (i === this.idleTarget ? 1 : 0));
    this.nextSwitch = 8 + Math.random() * 12;
    this.idles.forEach((c) => {
      const a = this.base.action(c);
      a.setLoop(THREE.LoopRepeat, Infinity);
      a.time = Math.random() * c.duration;
      a.timeScale = c.speed;
      a.setEffectiveWeight(0);
      a.play();
    });
    if (this.walk) {
      const a = this.base.action(this.walk);
      a.setLoop(THREE.LoopRepeat, Infinity);
      a.timeScale = 0; // time comes from the avatar's gait phase
      a.setEffectiveWeight(0);
      a.play();
    }
  }

  /** Idle clips exist: the standing body is driven by motion capture. */
  get hasBase(): boolean {
    return this.idles.length > 0;
  }

  get hasWalk(): boolean {
    return this.walk !== null && this.idles.length > 0;
  }

  /** Gait cycle length (two steps) in standing hip heights, when there is a walk clip. */
  get stride(): number | null {
    return this.hasWalk ? (this.walk?.stride ?? null) : null;
  }

  has(role: string): boolean {
    return this.lib.first(role) !== null;
  }

  /** Start a one-shot clip with this role ("gesture:wave"); false when there is none. */
  play(role: string, fade = 0.3): boolean {
    const clip = this.pick(role);
    if (!clip) return false;
    this.start(clip, fade, false);
    return true;
  }

  /** Hold a looping clip ("activity:feed") until `stop()`; false when there is none. */
  hold(role: string, fade = 0.35): boolean {
    const live = this.playing.find((p) => !p.out && p.loop && p.clip.role === role);
    if (live) return true;
    const clip = this.pick(role);
    if (!clip) return false;
    this.start(clip, fade, true);
    return true;
  }

  /** Fade out whatever the overlay plays. */
  stop(fade = 0.35): void {
    for (const p of this.playing) {
      if (!p.out) {
        p.out = true;
        p.fadeOut = fade;
      }
    }
  }

  /** Overlay weight (0..1) this frame. */
  get overlayWeight(): number {
    return this.overW;
  }

  /** Overlay weight of the clips that actually move this arm. */
  overlayArmWeight(side: 'left' | 'right'): number {
    return this.armW[side];
  }

  /** Role of the newest clip in the overlay (null when none is fading in or holding). */
  get overlayRole(): string | null {
    const p = this.playing[this.playing.length - 1];
    return p && !p.out ? p.clip.role : null;
  }

  private pick(role: string): MotionClip | null {
    const list = this.lib.byRole(role);
    if (!list.length) return null;
    return list[Math.floor(Math.random() * list.length)];
  }

  private start(clip: MotionClip, fade: number, loop: boolean): void {
    for (const p of this.playing) {
      if (!p.out) {
        p.out = true;
        p.fadeOut = fade;
      }
    }
    const action = this.over.action(clip, new Set(this.playing.map((p) => p.action)));
    action.reset();
    action.timeScale = clip.speed;
    action.setLoop(loop ? THREE.LoopRepeat : THREE.LoopOnce, Infinity);
    action.setEffectiveWeight(0);
    action.play();
    const dur = clip.duration / clip.speed;
    this.playing.push({ clip, action, t: 0, raw: 0, fadeIn: fade, fadeOut: Math.min(0.45, dur * 0.3), loop, out: false });
  }

  /**
   * Advance. `walkW` blends idle -> walk; `phase` is the gait phase in radians
   * (one full cycle = two steps).
   */
  update(dt: number, walkW: number, phase: number): void {
    this.clock += dt;
    // idle variations: switch now and then, cross-fading over ~1.5 s
    if (this.idles.length > 1 && this.clock > this.nextSwitch) {
      this.nextSwitch = this.clock + 12 + Math.random() * 14;
      let next = Math.floor(Math.random() * (this.idles.length - 1));
      if (next >= this.idleTarget) next++;
      this.idleTarget = next;
    }
    let sum = 0;
    const idleW = this.idleW;
    for (let i = 0; i < idleW.length; i++) {
      idleW[i] = damp(idleW[i], i === this.idleTarget ? 1 : 0, 2, dt);
      sum += idleW[i];
    }
    const walking = this.walk ? walkW : 0;
    for (let i = 0; i < this.idles.length; i++) {
      this.base.action(this.idles[i]).setEffectiveWeight((sum > 0 ? idleW[i] / sum : 0) * (1 - walking));
    }
    if (this.walk) {
      const a = this.base.action(this.walk);
      const u = (((phase / TAU) % 1) + 1) % 1;
      a.time = u * this.walk.duration;
      a.setEffectiveWeight(this.idles.length ? walking : 0);
    }
    this.base.mixer.update(dt);

    // overlay: envelopes, then normalised action weights (partial weights would blend toward identity)
    let total = 0;
    for (const p of this.playing) {
      p.t += dt;
      const dur = p.clip.duration / p.clip.speed;
      if (!p.loop && !p.out && p.t >= dur - p.fadeOut) p.out = true;
      p.raw = p.out ? p.raw - dt / Math.max(0.05, p.fadeOut) : Math.min(1, p.raw + dt / Math.max(0.05, p.fadeIn));
    }
    // drop finished clips in place (no new array per frame)
    let k = 0;
    for (const p of this.playing) {
      if (p.out && p.raw <= 0) p.action.stop();
      else this.playing[k++] = p;
    }
    this.playing.length = k;
    const weights = this.weights;
    weights.length = k;
    for (let i = 0; i < k; i++) {
      weights[i] = smooth(this.playing[i].raw);
      total += weights[i];
    }
    this.overW = Math.min(1, total);
    this.armW.left = 0;
    this.armW.right = 0;
    for (let i = 0; i < k; i++) {
      const p = this.playing[i];
      p.action.setEffectiveWeight(total > 0 ? weights[i] / total : 0);
      if (p.clip.arms.left) this.armW.left += weights[i];
      if (p.clip.arms.right) this.armW.right += weights[i];
    }
    this.armW.left = Math.min(1, this.armW.left);
    this.armW.right = Math.min(1, this.armW.right);
    this.over.mixer.update(dt);
  }

  baseRotation(b: Bone): THREE.Quaternion {
    return this.base.nodes.get(b)!.quaternion;
  }

  overlayRotation(b: Bone): THREE.Quaternion {
    return this.over.nodes.get(b)!.quaternion;
  }

  /** Hips offset of the base layer, in standing hip heights. */
  baseHips(): THREE.Vector3 {
    return this.base.hips.position;
  }

  overlayHips(): THREE.Vector3 {
    return this.over.hips.position;
  }

  dispose(): void {
    this.base.dispose();
    this.over.dispose();
  }
}
