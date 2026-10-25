import * as THREE from 'three';
import type { ArmTarget } from './ik';
import { addRot, fingerCurl, type PoseMap, type RigMetrics } from './rig';

/**
 * Sustained activities (`Avatar.setActivity`): playing an instrument or using
 * an object. Procedural poses with arm IK so the hands land where the
 * instrument is regardless of the model's size; a motion-capture clip with the
 * role `activity:<name>` takes precedence when one is baked.
 */
export const ACTIVITY_NAMES = ['piano', 'koto', 'feed', 'light'] as const;
export type ActivityName = (typeof ACTIVITY_NAMES)[number];

export function isActivityName(s: string): s is ActivityName {
  return (ACTIVITY_NAMES as readonly string[]).includes(s);
}

export interface ActivityFrame {
  abs: PoseMap;
  add: PoseMap;
  ik: { left?: ArmTarget; right?: ArmTarget };
  /** IK targets owned by this frame, rewritten in place every frame (no allocation on the hot path). */
  pool: { left: ArmTarget & { pole: THREE.Vector3 }; right: ArmTarget & { pole: THREE.Vector3 } };
  /** hips offset in metres (kneeling) */
  hips: THREE.Vector3;
  /** how much the activity owns the legs/hips (kneeling) and the arms (0..1) */
  legs: number;
  arms: number;
}

const TAU = Math.PI * 2;

/** A fresh frame (an avatar keeps one and passes it to `resetActivityFrame` before each sample). */
export function createActivityFrame(): ActivityFrame {
  const target = () => ({ pos: new THREE.Vector3(), pole: new THREE.Vector3() });
  return { abs: {}, add: {}, ik: {}, pool: { left: target(), right: target() }, hips: new THREE.Vector3(), legs: 0, arms: 0 };
}

export function resetActivityFrame(f: ActivityFrame): void {
  f.abs = {};
  f.add = {};
  f.ik.left = undefined;
  f.ik.right = undefined;
  f.hips.set(0, 0, 0);
  f.legs = 0;
  f.arms = 0;
}

/** Set an arm target from the frame's pool: wrist (x, y, z), elbow pole, frame. */
function arm(f: ActivityFrame, side: 'left' | 'right', x: number, y: number, z: number, px: number, py: number, pz: number, frame?: 'root'): THREE.Vector3 {
  const a = f.pool[side];
  a.pos.set(x, y, z);
  a.pole.set(px, py, pz);
  a.frame = frame;
  f.ik[side] = a;
  return a.pos;
}

// feeding: where the right hand takes food, lets it go, and rests (shoulder frame)
const FEED_TAKE = new THREE.Vector3(0.03, -0.36, 0.22);
const FEED_RELEASE = new THREE.Vector3(-0.12, -0.14, 0.42);
const FEED_REST = new THREE.Vector3(-0.13, -0.4, 0.14);
/** Deterministic pseudo-random in [0, 1) for note timing. */
const hash = (n: number) => {
  const x = Math.sin(n * 127.1 + 311.7) * 43758.5453;
  return x - Math.floor(x);
};

/** Kneeling (seiza) leg pose: knees on the floor, shins flat behind, sitting on the heels. */
export function kneelPose(m: RigMetrics, out: PoseMap, hips: THREE.Vector3): void {
  const knee = Math.max(0.04, m.ankleY * 0.6);
  // thigh slopes down from the hip joint to the knee; the hip joint ends up about a shin's width above the heels
  const hipH = Math.min(m.legJointY * 0.42, knee + m.thigh * 0.55);
  const phi = Math.asin(THREE.MathUtils.clamp((hipH - knee) / m.thigh, 0.05, 0.95));
  const thigh = -(Math.PI / 2 - phi);
  const kneeAngle = Math.PI - phi - 0.05;
  out.leftUpperLeg = [thigh, 0.05, -0.04];
  out.rightUpperLeg = [thigh, -0.05, 0.04];
  out.leftLowerLeg = [kneeAngle, 0, 0];
  out.rightLowerLeg = [kneeAngle, 0, 0];
  out.leftFoot = [1.25, 0, 0];
  out.rightFoot = [1.25, 0, 0];
  hips.y += hipH - m.legJointY;
  hips.z -= 0.04;
}

/**
 * Sample an activity at time t (seconds since it started). Instrument and
 * lantern targets are in the avatar's root frame (metres above the floor, in
 * front of the feet), so they match the furniture whatever the model's size:
 * keyboard keys ~0.92 m high starting ~0.36 m ahead; koto strings ~0.25-0.3 m
 * high ~0.35 m ahead of a kneeling player; lantern light box ~1.0-1.1 m high
 * ~0.4 m ahead. The rest is relative to the shoulders.
 */
export function sampleActivity(name: ActivityName, t: number, m: RigMetrics, seated: boolean, f: ActivityFrame): void {
  switch (name) {
    case 'piano': {
      // standing at the keyboard, leaning in: both hands on the keys, drifting along them, fingers tapping
      const l = Math.sin(t * 0.83) * 0.06 + Math.sin(t * 2.1) * 0.015;
      const r = Math.sin(t * 0.71 + 1.7) * 0.07 + Math.sin(t * 1.7 + 0.4) * 0.015;
      const tapL = Math.max(0, Math.sin(t * 9.5)) * 0.01;
      const tapR = Math.max(0, Math.sin(t * 8.3 + 1)) * 0.01;
      arm(f, 'left', 0.16 + l, 0.97 - tapL, 0.34, 1, -0.4, -0.6, 'root');
      arm(f, 'right', -0.16 + r, 0.97 - tapR, 0.34, -1, -0.4, -0.6, 'root');
      f.abs.leftHand = [0, -0.1, -0.35];
      f.abs.rightHand = [0, 0.1, 0.35];
      tapFingers(f.abs, t, 9);
      addRot(f.add, 'spine', 0.2, 0.03 * Math.sin(t * 0.9), 0.02 * Math.sin(t * 1.8));
      addRot(f.add, 'chest', 0.1, 0, 0);
      addRot(f.add, 'head', 0.1 + 0.03 * Math.sin(t * 3.6), 0, 0.05 * Math.sin(t * 1.8));
      f.arms = 1;
      f.legs = 0;
      break;
    }
    case 'koto': {
      // kneeling (seiza) at a koto lying across in front: right hand plucks near the right end, left hand presses the strings
      if (!seated) kneelPose(m, f.abs, f.hips);
      const pluck = hash(Math.floor(t * 3.2));
      const ph = (t * 3.2) % 1;
      const flick = ph < 0.25 ? Math.sin((ph / 0.25) * Math.PI) : 0;
      const press = Math.max(0, Math.sin(t * 1.6)) * 0.02;
      const y = seated ? 0.62 : 0.34;
      arm(f, 'right', -0.12 + (pluck - 0.5) * 0.1, y + flick * 0.015, 0.36, -1, -0.3, -0.5, 'root');
      arm(f, 'left', 0.17, y - press, 0.35, 1, -0.3, -0.5, 'root');
      f.abs.rightHand = [0, 0.1, 0.5];
      f.abs.leftHand = [0, -0.1, -0.5];
      fingerCurl('right', 0.25 + 0.4 * flick, f.abs);
      fingerCurl('left', 0.15, f.abs);
      f.abs.rightIndexProximal = [0, 0, 0.3 - 0.5 * flick];
      f.abs.rightThumbProximal = [0, -0.3, -0.1];
      addRot(f.add, 'spine', 0.3, 0.03 * Math.sin(t * 0.7), 0);
      addRot(f.add, 'chest', 0.1, 0, 0);
      addRot(f.add, 'head', 0.12, 0.04 * Math.sin(t * 0.5), 0.04 * Math.sin(t * 0.9));
      f.arms = 1;
      f.legs = seated ? 0 : 1;
      break;
    }
    case 'feed': {
      // food in the left hand at the waist; the right hand takes a pinch and tosses it toward the water
      const cyc = (t % 2.6) / 2.6;
      const pos = arm(f, 'right', 0, 0, 0, -1, -0.6, -0.4);
      let curl: number;
      if (cyc < 0.25) {
        const k = smoothstep(cyc / 0.25);
        pos.lerpVectors(FEED_REST, FEED_TAKE, k);
        curl = 0.2 + 0.6 * k;
      } else if (cyc < 0.5) {
        const k = smoothstep((cyc - 0.25) / 0.25);
        pos.lerpVectors(FEED_TAKE, FEED_RELEASE, k);
        pos.y += Math.sin(k * Math.PI) * 0.06;
        curl = 0.8 - 0.9 * smoothstep((k - 0.75) / 0.25);
      } else {
        const k = smoothstep((cyc - 0.5) / 0.5);
        pos.lerpVectors(FEED_RELEASE, FEED_REST, k);
        curl = -0.1 + 0.3 * k;
      }
      arm(f, 'left', 0.07, -0.36, 0.2, 1, -0.8, -0.4);
      f.abs.leftHand = [0.9, -0.2, 0];
      fingerCurl('left', 0.5, f.abs);
      fingerCurl('right', curl, f.abs);
      f.abs.rightHand = [0.6, 0.1, 0.2];
      addRot(f.add, 'spine', 0.08, -0.04, 0);
      addRot(f.add, 'neck', 0.12, 0, 0);
      addRot(f.add, 'head', 0.28, 0, 0);
      f.arms = 1;
      f.legs = 0;
      break;
    }
    case 'light': {
      // lighting a stone lantern: the right hand reaches into the light box, the left hand shields the flame
      const strike = t % 5 < 1.4 ? Math.sin(t * TAU * 3.5) * 0.01 : 0;
      arm(f, 'right', -0.05 + strike, 1.02, 0.33, -1, -0.5, -0.4, 'root');
      arm(f, 'left', 0.07, 1.05, 0.29, 1, -0.6, -0.4, 'root');
      f.abs.rightHand = [0.4, 0, 0.3];
      f.abs.leftHand = [0, -0.5, -0.2];
      fingerCurl('right', 0.55, f.abs);
      fingerCurl('left', -0.05, f.abs);
      addRot(f.add, 'spine', 0.14, 0, 0);
      addRot(f.add, 'chest', 0.05, 0, 0);
      addRot(f.add, 'head', 0.18, 0, 0);
      f.arms = 1;
      f.legs = 0;
      break;
    }
  }
}

function smoothstep(x: number): number {
  return x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x);
}

function tapFingers(abs: PoseMap, t: number, rate: number): void {
  const fingers = ['Index', 'Middle', 'Ring', 'Little'] as const;
  fingers.forEach((fn, i) => {
    const l = Math.max(0, Math.sin(t * rate + i * 1.9));
    const r = Math.max(0, Math.sin(t * (rate - 1) + i * 2.3 + 1));
    abs[`left${fn}Proximal`] = [0, 0, -0.35 - 0.45 * l];
    abs[`left${fn}Intermediate`] = [0, 0, -0.4 - 0.2 * l];
    abs[`right${fn}Proximal`] = [0, 0, 0.35 + 0.45 * r];
    abs[`right${fn}Intermediate`] = [0, 0, 0.4 + 0.2 * r];
  });
}
