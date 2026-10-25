import * as THREE from 'three';
import type { VRM, VRMHumanBoneName } from '@pixiv/three-vrm';

export type Bone = VRMHumanBoneName;
/** Euler angles in radians, XYZ order, in the bone's parent frame (normalized rig). */
export type Rot = [number, number, number];
export type PoseMap = Partial<Record<Bone, Rot>>;

const FINGERS = ['Index', 'Middle', 'Ring', 'Little'] as const;
const SEGMENTS = ['Proximal', 'Intermediate', 'Distal'] as const;

/**
 * A natural standing rest pose for the VRM normalized rig. In the normalized
 * rig every bone's identity rotation is the T-pose with axes aligned to the
 * model (+Z forward, +X = character's left, +Y up), so these numbers are model
 * independent.
 */
export function restPose(): PoseMap {
  const p: PoseMap = {
    leftShoulder: [0, 0, -0.06],
    rightShoulder: [0, 0, 0.06],
    leftUpperArm: [0.06, -0.12, -1.24],
    rightUpperArm: [0.06, 0.12, 1.24],
    leftLowerArm: [0, -0.3, 0],
    rightLowerArm: [0, 0.3, 0],
    leftHand: [0, -0.1, -0.12],
    rightHand: [0, 0.1, 0.12],
    leftThumbProximal: [0, 0.25, 0.1],
    rightThumbProximal: [0, -0.25, -0.1],
    leftThumbDistal: [0, 0.2, 0],
    rightThumbDistal: [0, -0.2, 0],
  };
  FINGERS.forEach((f, fi) => {
    SEGMENTS.forEach((s, si) => {
      const curl = 0.18 + fi * 0.06 + si * 0.08;
      p[`left${f}${s}` as Bone] = [0, 0, -curl];
      p[`right${f}${s}` as Bone] = [0, 0, curl];
    });
  });
  return p;
}

/** Finger curl for a loose fist-ish hand (0 = rest, 1 = curled). */
export function fingerCurl(side: 'left' | 'right', amount: number, out: PoseMap): void {
  const sign = side === 'left' ? -1 : 1;
  FINGERS.forEach((f, fi) => {
    SEGMENTS.forEach((s, si) => {
      const curl = 0.18 + fi * 0.06 + si * 0.08 + amount * (0.9 + si * 0.2);
      out[`${side}${f}${s}` as Bone] = [0, 0, sign * curl];
    });
  });
}

export interface RigMetrics {
  /** Height of the hip joints (upper legs) above the soles in rest pose. */
  legJointY: number;
  thigh: number;
  shin: number;
  ankleY: number;
  headY: number;
  height: number;
  /** Rest height of the hips bone above the soles (scales motion-capture hips offsets). */
  hipsY: number;
  /** Rest height of the shoulder joints (upper arms) above the soles. */
  shoulderY: number;
}

const tmpQ = new THREE.Quaternion();
const tmpE = new THREE.Euler();
const tmpV = new THREE.Vector3();

/**
 * Thin wrapper over the VRM normalized humanoid: caches bone nodes and
 * composes a frame's pose from layers. Every frame the caller fills `pose`
 * (absolute rotations), optionally `additive` (premultiplied offsets), then
 * calls `apply()` — or computes quaternions itself and calls `applyFrame()`.
 *
 * All rotations are given in the VRM 1.0 convention (+Z forward, +X left);
 * VRM 0.x models (whose normalized rig is turned 180°) are converted here.
 */
export class Rig {
  readonly nodes = new Map<Bone, THREE.Object3D>();
  readonly metrics: RigMetrics;
  /** VRM 0.x: normalized rig faces -Z, so rotations and hips offsets are mirrored about Y. */
  readonly flip: boolean;
  /** Parent bone in this model's normalized hierarchy (null for hips). */
  readonly parents = new Map<Bone, Bone | null>();
  private readonly restHipsPos = new THREE.Vector3();

  constructor(readonly vrm: VRM) {
    const names: Bone[] = Object.keys(vrm.humanoid.humanBones) as Bone[];
    for (const n of names) {
      const node = vrm.humanoid.getNormalizedBoneNode(n);
      if (node) this.nodes.set(n, node);
    }
    this.flip = vrm.meta?.metaVersion === '0';
    const byNode = new Map<THREE.Object3D, Bone>();
    for (const [b, n] of this.nodes) byNode.set(n, b);
    for (const [b, n] of this.nodes) this.parents.set(b, (n.parent && byNode.get(n.parent)) ?? null);
    const hips = this.nodes.get('hips');
    if (hips) this.restHipsPos.copy(hips.position);
    this.metrics = this.measure();
  }

  has(b: Bone): boolean {
    return this.nodes.has(b);
  }

  /** Rest offset of a bone from its normalized parent (in VRM 1.0 axes). */
  restOffset(b: Bone, out: THREE.Vector3): THREE.Vector3 {
    const n = this.nodes.get(b);
    if (!n) return out.set(0, 0, 0);
    out.copy(b === 'hips' ? this.restHipsPos : n.position);
    if (this.flip) out.set(-out.x, out.y, -out.z);
    return out;
  }

  /**
   * Forward kinematics for a pose that is about to be applied: world (root-local)
   * rotation and position of `b`, from local rotations `rot` and the hips offset.
   */
  worldOf(b: Bone, rot: Map<Bone, THREE.Quaternion>, hipsOffset: THREE.Vector3, outQ: THREE.Quaternion, outP: THREE.Vector3): boolean {
    const chain: Bone[] = [];
    for (let c: Bone | null | undefined = b; c; c = this.parents.get(c)) chain.unshift(c);
    if (!chain.length || !this.nodes.has(b)) return false;
    outQ.identity();
    outP.set(0, 0, 0);
    const off = new THREE.Vector3();
    for (const c of chain) {
      if (c === 'hips' || !this.parents.get(c)) outP.copy(this.restOffset(c, off)).add(hipsOffset);
      else outP.add(this.restOffset(c, off).applyQuaternion(outQ));
      const q = rot.get(c);
      if (q) outQ.multiply(q);
    }
    return true;
  }

  private measure(): RigMetrics {
    this.vrm.scene.updateMatrixWorld(true);
    const wp = (b: Bone): THREE.Vector3 | null => {
      const n = this.nodes.get(b);
      return n ? n.getWorldPosition(new THREE.Vector3()) : null;
    };
    const root = this.vrm.scene.getWorldPosition(new THREE.Vector3());
    const ul = wp('leftUpperLeg');
    const ll = wp('leftLowerLeg');
    const ft = wp('leftFoot');
    const head = wp('head');
    const hp = wp('hips');
    const legJointY = (ul?.y ?? 0.8) - root.y;
    const thigh = ul && ll ? ul.distanceTo(ll) : 0.38;
    const shin = ll && ft ? ll.distanceTo(ft) : 0.36;
    const ankleY = (ft?.y ?? 0.08) - root.y;
    const headY = (head?.y ?? 1.35) - root.y;
    const hipsY = (hp?.y ?? legJointY + 0.05) - root.y;
    const ua = wp('leftUpperArm');
    const shoulderY = (ua?.y ?? headY * 0.92) - root.y;
    const box = new THREE.Box3().setFromObject(this.vrm.scene);
    return { legJointY, thigh, shin, ankleY, headY, height: box.max.y - box.min.y, hipsY, shoulderY };
  }

  /** Write absolute rotations from `pose`, then premultiply `additive` offsets. */
  apply(pose: PoseMap, additive: PoseMap, hipsOffset: THREE.Vector3): void {
    for (const [bone, node] of this.nodes) {
      const r = pose[bone];
      if (r) node.quaternion.setFromEuler(tmpE.set(r[0], r[1], r[2]));
      else node.quaternion.identity();
      const a = additive[bone];
      if (a) node.quaternion.premultiply(tmpQ.setFromEuler(tmpE.set(a[0], a[1], a[2])));
      if (this.flip) this.flipQuat(node.quaternion);
    }
    this.setHips(hipsOffset);
  }

  /** Write final local rotations (missing bones get the identity) and the hips offset in metres. */
  applyFrame(rot: Map<Bone, THREE.Quaternion>, hipsOffset: THREE.Vector3): void {
    for (const [bone, node] of this.nodes) {
      const q = rot.get(bone);
      if (q) node.quaternion.copy(q);
      else node.quaternion.identity();
      if (this.flip) this.flipQuat(node.quaternion);
    }
    this.setHips(hipsOffset);
  }

  private setHips(offset: THREE.Vector3): void {
    const hips = this.nodes.get('hips');
    if (!hips) return;
    tmpV.copy(offset);
    if (this.flip) tmpV.set(-tmpV.x, tmpV.y, -tmpV.z);
    hips.position.copy(this.restHipsPos).add(tmpV);
  }

  private flipQuat(q: THREE.Quaternion): void {
    q.set(-q.x, q.y, -q.z, q.w);
  }
}

// ---- small pose helpers ------------------------------------------------------

export function addRot(p: PoseMap, b: Bone, x: number, y: number, z: number): void {
  const r = p[b];
  if (r) {
    r[0] += x;
    r[1] += y;
    r[2] += z;
  } else p[b] = [x, y, z];
}

/** Blend `target` into `pose` by weight w (per-component lerp; fine for the small arcs we use). */
export function blendInto(pose: PoseMap, target: PoseMap, w: number): void {
  if (w <= 0) return;
  for (const k in target) {
    const b = k as Bone;
    const t = target[b]!;
    const r = pose[b] ?? [0, 0, 0];
    pose[b] = [r[0] + (t[0] - r[0]) * w, r[1] + (t[1] - r[1]) * w, r[2] + (t[2] - r[2]) * w];
  }
}

export function clonePose(p: PoseMap): PoseMap {
  const out: PoseMap = {};
  for (const k in p) {
    const r = p[k as Bone]!;
    out[k as Bone] = [r[0], r[1], r[2]];
  }
  return out;
}

/** Quaternion for an XYZ Euler triple. */
export function quatOf(r: Rot, out = new THREE.Quaternion()): THREE.Quaternion {
  return out.setFromEuler(tmpE.set(r[0], r[1], r[2]));
}
