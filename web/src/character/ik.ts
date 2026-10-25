import * as THREE from 'three';
import type { Bone, Rig } from './rig';

/**
 * Analytic two-bone IK for the arms on the normalized rig. Everything is solved
 * in VRM 1.0 axes (+X = character's left, +Y up, +Z forward) before the rig
 * applies it.
 *
 * Targets are wrist positions either in the shoulder frame (default: origin
 * between the shoulder joints, turning with the chest, authored for a
 * character whose shoulders are 1.27 m high and scaled to the model) so poses
 * stay attached to the body when it bends, or in the avatar's root frame
 * (feet at the origin, metres, not scaled) for things fixed in the world such
 * as an instrument.
 */
export interface ArmTarget {
  /** wrist position (metres) */
  pos: THREE.Vector3;
  /** direction the elbow should point; default: out, down and back */
  pole?: THREE.Vector3;
  frame?: 'shoulders' | 'root';
}

/** Shoulder height the shoulder-frame targets are authored for. */
const REF_SHOULDER_Y = 1.27;

const _q = new THREE.Quaternion();
const _q2 = new THREE.Quaternion();
const _p = new THREE.Vector3();
const _s = new THREE.Vector3();
const _t = new THREE.Vector3();
const _u = new THREE.Vector3();
const _v = new THREE.Vector3();
const _e = new THREE.Vector3();
const _d1 = new THREE.Vector3();
const _d2 = new THREE.Vector3();
const _h = new THREE.Vector3();
const _m1 = new THREE.Matrix4();
const _m2 = new THREE.Matrix4();
const _x = new THREE.Vector3();

/** Rotation taking frame (d0, h0) to frame (d1, h1); d = bone direction, h = hinge axis. */
function frameRotation(d0: THREE.Vector3, h0: THREE.Vector3, d1: THREE.Vector3, h1: THREE.Vector3, out: THREE.Quaternion): void {
  const basis = (d: THREE.Vector3, h: THREE.Vector3, m: THREE.Matrix4) => {
    const dd = d.clone().normalize();
    const hh = h.clone().addScaledVector(dd, -h.dot(dd)).normalize();
    const nn = new THREE.Vector3().crossVectors(dd, hh);
    m.makeBasis(dd, hh, nn);
  };
  basis(d0, h0, _m1);
  basis(d1, h1, _m2);
  _m2.multiply(_m1.transpose());
  out.setFromRotationMatrix(_m2);
}

/** The spine bone arm targets are relative to. */
export function chestBone(rig: Rig): Bone {
  return rig.has('upperChest') ? 'upperChest' : rig.has('chest') ? 'chest' : 'spine';
}

/**
 * Solve one arm. Reads the frame's local rotations (`rot`) for the spine chain,
 * writes the upper/lower arm local rotations blended by `w`.
 */
export function solveArm(
  rig: Rig,
  side: 'left' | 'right',
  rot: Map<Bone, THREE.Quaternion>,
  hipsOffset: THREE.Vector3,
  target: ArmTarget,
  w: number,
): void {
  if (w <= 0.001) return;
  const ua = `${side}UpperArm` as Bone;
  const la = `${side}LowerArm` as Bone;
  const hd = `${side}Hand` as Bone;
  const parent = rig.parents.get(ua);
  if (!parent || !rig.has(la) || !rig.has(hd)) return;
  const sign = side === 'left' ? 1 : -1;

  // target frame -> root-local
  const frameQ = new THREE.Quaternion();
  if (target.frame === 'root') {
    _t.copy(target.pos);
  } else {
    const chestP = new THREE.Vector3();
    rig.worldOf(rig.parents.get('leftShoulder') ?? chestBone(rig), rot, hipsOffset, frameQ, chestP);
    const l = new THREE.Vector3();
    const r = new THREE.Vector3();
    rig.worldOf('leftUpperArm', rot, hipsOffset, _q, l);
    rig.worldOf('rightUpperArm', rot, hipsOffset, _q, r);
    const scale = THREE.MathUtils.clamp(rig.metrics.shoulderY / REF_SHOULDER_Y, 0.8, 1.2);
    _t.copy(target.pos).multiplyScalar(scale).applyQuaternion(frameQ).add(l.add(r).multiplyScalar(0.5));
  }
  const pole = (target.pole ? _x.copy(target.pole) : _x.set(0.35 * sign, -1, -0.45)).applyQuaternion(frameQ).normalize();

  // shoulder joint (upper arm) position and its parent's world rotation
  const parentQ = new THREE.Quaternion();
  rig.worldOf(parent, rot, hipsOffset, parentQ, _p);
  rig.restOffset(ua, _s).applyQuaternion(parentQ).add(_p);

  const a = rig.restOffset(la, new THREE.Vector3()).length();
  const b = rig.restOffset(hd, new THREE.Vector3()).length();
  _u.subVectors(_t, _s);
  let c = _u.length();
  if (c < 1e-4) return;
  _u.divideScalar(c);
  c = THREE.MathUtils.clamp(c, Math.abs(a - b) + 1e-3, (a + b) * 0.999);
  // elbow: angle at the shoulder between S->T and S->E
  const cosA = THREE.MathUtils.clamp((a * a + c * c - b * b) / (2 * a * c), -1, 1);
  const alpha = Math.acos(cosA);
  _v.copy(pole).addScaledVector(_u, -pole.dot(_u));
  if (_v.lengthSq() < 1e-8) _v.set(0, -1, 0).addScaledVector(_u, -_u.y);
  _v.normalize();
  _e.copy(_s).addScaledVector(_u, a * Math.cos(alpha)).addScaledVector(_v, a * Math.sin(alpha));
  const wrist = _p.copy(_s).addScaledVector(_u, c);

  _d1.subVectors(_e, _s).normalize();
  _d2.subVectors(wrist, _e).normalize();
  _h.crossVectors(_d1, _d2);
  if (_h.lengthSq() < 1e-8) _h.crossVectors(_d1, _v);
  _h.normalize();

  // rest (T-pose) directions and hinge: the elbow folds the forearm forward
  const d0u = rig.restOffset(la, new THREE.Vector3()).normalize();
  const d0f = rig.restOffset(hd, new THREE.Vector3()).normalize();
  const h0 = new THREE.Vector3(0, -sign, 0);
  const Qua = new THREE.Quaternion();
  const Qfa = new THREE.Quaternion();
  frameRotation(d0u, h0, _d1, _h, Qua);
  frameRotation(d0f, h0, _d2, _h, Qfa);

  // locals
  const qua = _q.copy(parentQ).invert().multiply(Qua);
  const qfa = _q2.copy(Qua).invert().multiply(Qfa);
  const cur = rot.get(ua);
  const curF = rot.get(la);
  if (cur) cur.slerp(qua, w);
  else rot.set(ua, qua.clone());
  if (curF) curF.slerp(qfa, w);
  else rot.set(la, qfa.clone());
}
