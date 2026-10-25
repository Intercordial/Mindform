import * as THREE from 'three';
import type { Bone } from './rig';

/**
 * Motion-capture clips retargeted offline onto the VRM normalized humanoid
 * (scripts/motions/bake.mjs -> web/motions/*.json). Each clip holds local
 * rotations for the canonical humanoid hierarchy (hips, spine, chest,
 * upperChest, neck, head, shoulders, arms, hands, legs, feet) and hips
 * offsets in standing hip heights, so one file fits every model.
 *
 * When no clips were baked the library is empty and the avatar keeps its
 * procedural animation.
 */

export interface MotionClipFile {
  name: string;
  role: string | null;
  fps: number;
  frames: number;
  loop: boolean;
  bones: string[];
  /** base64 Int16, frames x bones x (x, y, z, w), scaled by 32767 */
  q: string;
  /** base64 Int16, frames x (x, y, z), scaled by 8192, in standing hip heights */
  hips: string;
  /** walk cycles: distance covered by one cycle, in standing hip heights */
  stride?: number;
  /** playback rate multiplier */
  speed?: number;
  source?: string;
  license?: string | null;
}

/** Canonical parent of each humanoid bone a clip can drive. */
export const CANONICAL_PARENT: Partial<Record<Bone, Bone | null>> = {
  hips: null,
  spine: 'hips',
  chest: 'spine',
  upperChest: 'chest',
  neck: 'upperChest',
  head: 'neck',
  leftShoulder: 'upperChest',
  leftUpperArm: 'leftShoulder',
  leftLowerArm: 'leftUpperArm',
  leftHand: 'leftLowerArm',
  rightShoulder: 'upperChest',
  rightUpperArm: 'rightShoulder',
  rightLowerArm: 'rightUpperArm',
  rightHand: 'rightLowerArm',
  leftUpperLeg: 'hips',
  leftLowerLeg: 'leftUpperLeg',
  leftFoot: 'leftLowerLeg',
  rightUpperLeg: 'hips',
  rightLowerLeg: 'rightUpperLeg',
  rightFoot: 'rightLowerLeg',
};
export const MOTION_BONES = Object.keys(CANONICAL_PARENT) as Bone[];

/** Name of the proxy node a track animates (one flat group of proxies per layer). */
export const proxyName = (b: Bone): string => `mf_${b}`;
export const HIPS_PROXY = 'mf_hipsPos';

export interface MotionClip {
  name: string;
  role: string | null;
  loop: boolean;
  duration: number;
  /** cycle length in hip heights (walk) */
  stride?: number;
  speed: number;
  /** which arms the clip really moves (a passive arm may stay on a desk or an instrument) */
  arms: { left: boolean; right: boolean };
  clip: THREE.AnimationClip;
}

/** Upper + lower arm swing (radians) above which a clip counts as using that arm. */
const ARM_ACTIVE = 1.3;

function decodeInt16(b64: string): Int16Array {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer, 0, bytes.length >> 1);
}

/** Build a three.js clip: one quaternion track per canonical bone (identity when the file omits it) plus hips offsets. */
export function buildClip(f: MotionClipFile): MotionClip {
  const n = f.frames;
  const times = new Float32Array(n);
  for (let i = 0; i < n; i++) times[i] = i / f.fps;
  const q = decodeInt16(f.q);
  const nb = f.bones.length;
  const tracks: THREE.KeyframeTrack[] = [];
  const swing: Partial<Record<Bone, number>> = {};
  for (const bone of MOTION_BONES) {
    const k = f.bones.indexOf(bone);
    const values = new Float32Array(n * 4);
    for (let i = 0; i < n; i++) {
      if (k < 0) {
        values[i * 4 + 3] = 1;
        continue;
      }
      const o = (i * nb + k) * 4;
      let x = q[o] / 32767;
      let y = q[o + 1] / 32767;
      let z = q[o + 2] / 32767;
      let w = q[o + 3] / 32767;
      const len = Math.hypot(x, y, z, w) || 1;
      x /= len;
      y /= len;
      z /= len;
      w /= len;
      values.set([x, y, z, w], i * 4);
    }
    // largest rotation away from the first frame
    let maxAngle = 0;
    for (let i = 1; i < n; i++) {
      const d = Math.abs(values[0] * values[i * 4] + values[1] * values[i * 4 + 1] + values[2] * values[i * 4 + 2] + values[3] * values[i * 4 + 3]);
      maxAngle = Math.max(maxAngle, 2 * Math.acos(Math.min(1, d)));
    }
    swing[bone] = maxAngle;
    tracks.push(new THREE.QuaternionKeyframeTrack(`${proxyName(bone)}.quaternion`, times, values));
  }
  const moves = (side: 'left' | 'right') =>
    (swing[`${side}UpperArm` as Bone] ?? 0) + (swing[`${side}LowerArm` as Bone] ?? 0) > ARM_ACTIVE;
  const h = decodeInt16(f.hips);
  const hv = new Float32Array(n * 3);
  for (let i = 0; i < n * 3; i++) hv[i] = h[i] / 8192;
  tracks.push(new THREE.VectorKeyframeTrack(`${HIPS_PROXY}.position`, times, hv));
  const duration = (n - 1) / f.fps;
  return {
    name: f.name,
    role: f.role,
    loop: f.loop,
    duration,
    stride: f.stride,
    speed: f.speed ?? 1,
    arms: { left: moves('left'), right: moves('right') },
    clip: new THREE.AnimationClip(f.name, duration, tracks),
  };
}

export class MotionLibrary {
  readonly clips = new Map<string, MotionClip>();

  constructor(files: MotionClipFile[]) {
    for (const f of files) {
      try {
        this.clips.set(f.name, buildClip(f));
      } catch (err) {
        console.warn(`[motion] bad clip ${f.name}:`, err);
      }
    }
  }

  get size(): number {
    return this.clips.size;
  }

  /** Clips with this role ("idle", "walk", "gesture:wave", "activity:piano", ...). */
  byRole(role: string): MotionClip[] {
    return [...this.clips.values()].filter((c) => c.role === role);
  }

  first(role: string): MotionClip | null {
    return this.byRole(role)[0] ?? null;
  }
}

// Clip files baked into web/motions/ are bundled as plain asset URLs.
const BUNDLED = import.meta.glob('../../motions/*.json', { query: '?url', import: 'default', eager: true }) as Record<
  string,
  string
>;

let shared: Promise<MotionLibrary> | null = null;
let override: string[] | null = null;

/** Use these clip URLs instead of the bundled set (the motion lab previews candidates this way). */
export function setMotionSources(urls: string[]): void {
  override = urls;
  shared = null;
}

async function fetchClip(url: string): Promise<MotionClipFile | null> {
  try {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = (await res.json()) as MotionClipFile;
    if (!data || typeof data.q !== 'string' || !Array.isArray(data.bones)) throw new Error('not a motion clip');
    return data;
  } catch (err) {
    console.warn(`[motion] could not load ${url}:`, err);
    return null;
  }
}

/** The shared clip library (loaded once; empty when no clips are available). */
export function loadMotionLibrary(): Promise<MotionLibrary> {
  shared ??= (async () => {
    const urls = override ?? Object.values(BUNDLED);
    const files = (await Promise.all(urls.map(fetchClip))).filter((f): f is MotionClipFile => f !== null);
    return new MotionLibrary(files);
  })();
  return shared;
}
