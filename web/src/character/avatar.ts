import * as THREE from 'three';
import { VRMUtils, type VRM } from '@pixiv/three-vrm';
import type { AgentStatus, Expression, Gesture, Hands } from '../protocol';
import { GesturePlayer } from './gestures';
import type { LoadedVRM } from './loader';
import { Rig, addRot, blendInto, clonePose, restPose, type Bone, type PoseMap, type Rot } from './rig';
import { isPause, revealedCount, speechTiming, type SpeechTiming } from './speech';

/** Something to look at: a world point, an object (its world position), or a callback. */
export type LookTarget = THREE.Vector3 | THREE.Object3D | (() => THREE.Vector3 | null);

/** What the character does once a walk ends. */
export interface Arrival {
  /** World point to face (y ignored for body yaw, used for the default gaze). */
  face?: THREE.Vector3;
  /** Sit down: x/z is where the hips go, y the seat surface height. */
  seat?: THREE.Vector3;
  hands?: Hands;
}

/** Mouth shape from real audio (0..1 per VRM viseme), sampled once per frame. */
export interface MouthShape {
  aa: number;
  ih: number;
  ou: number;
}

export interface AvatarOptions {
  /** Add a soft blob shadow under the feet (useful in rooms; off for the desktop pet). */
  groundShadow?: boolean;
  walkSpeed?: number;
}

interface Action {
  /** Return true when finished. */
  update(dt: number): boolean;
}

const EXPRESSIONS: Expression[] = ['happy', 'angry', 'sad', 'relaxed', 'surprised'];
const VISEMES = ['aa', 'ih', 'ou', 'ee', 'oh'] as const;
const REST = restPose();
const TAU = Math.PI * 2;

const tmpV = new THREE.Vector3();
const tmpV2 = new THREE.Vector3();

const damp = (cur: number, target: number, rate: number, dt: number) =>
  cur + (target - cur) * (1 - Math.exp(-rate * dt));
const wrapAngle = (a: number) => Math.atan2(Math.sin(a), Math.cos(a));
const clamp = (x: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, x));
const smoothstep = (x: number) => (x <= 0 ? 0 : x >= 1 ? 1 : x * x * (3 - 2 * x));
const mirror = (r: Rot): Rot => [r[0], -r[1], -r[2]];

function sym(p: PoseMap, part: string, left: Rot): void {
  p[`left${part}` as Bone] = left;
  p[`right${part}` as Bone] = mirror(left);
}

/** Arm poses for each hands mode (absolute, normalized rig). */
const HAND_POSES: Record<Exclude<Hands, 'rest'>, PoseMap> = (() => {
  // For a lowered arm, x swings it forward (-) / back (+), y twists it (which
  // aims the elbow hinge: negative on the left brings the forearm inward), z lowers it.
  const lap: PoseMap = {};
  sym(lap, 'UpperArm', [-0.28, -0.4, -1.32]);
  sym(lap, 'LowerArm', [0, -0.8, 0]);
  sym(lap, 'Hand', [0, -0.1, -0.3]);
  const desk: PoseMap = {};
  sym(desk, 'UpperArm', [-0.55, -0.18, -1.22]);
  sym(desk, 'LowerArm', [0, -1.05, 0]);
  sym(desk, 'Hand', [0, 0.05, -0.3]);
  const keys: PoseMap = {};
  sym(keys, 'UpperArm', [-0.5, -0.45, -1.22]);
  sym(keys, 'LowerArm', [0, -1.3, 0]);
  sym(keys, 'Hand', [0, 0, -0.35]);
  return { lap, desk, keys };
})();

/**
 * One VRM character with procedural animation. Independent of any room: it
 * only needs a parent object and per-frame `update(dt)`. Movement happens in
 * the parent's space (the room floor is y = 0).
 */
export class Avatar {
  readonly root = new THREE.Group();
  readonly vrm: VRM;
  readonly rig: Rig;
  readonly isPlaceholder: boolean;

  private yaw = 0;
  private t = Math.random() * 100;
  private actions: Action[] = [];

  // locomotion
  private speed = 0;
  private walkW = 0;
  private stepPhase = 0;
  private stepping = 0;
  private sitW = 0;
  private seatPos = new THREE.Vector3();
  private standPos = new THREE.Vector3();
  private handsMode: Hands = 'rest';
  private handW: Record<Exclude<Hands, 'rest'>, number> = { lap: 0, desk: 0, keys: 0 };
  private handsBusy = false;

  // attention
  private explicitLook: LookTarget | null = null;
  private defaultLook: THREE.Vector3 | null = null;
  private lookPoint = new THREE.Vector3();
  private hasLookPoint = false;
  private headYaw = 0;
  private headPitch = 0;
  private saccade = new THREE.Vector3();
  private saccadeTimer = 1;
  private readonly eyeTarget = new THREE.Object3D();

  // face
  private expression: Expression = 'neutral';
  private exprW: Record<string, number> = {};
  private blinkTimer = 2;
  private blinkT = -1;
  private doubleBlink = false;
  private speech: { chars: string[]; timing: SpeechTiming; start: number } | null = null;
  private visemeW: Record<string, number> = {};
  private visemeTarget: Record<string, number> = {};
  private lipSync: (() => MouthShape) | null = null;

  private status: AgentStatus = 'idle';
  private gestures = new GesturePlayer();
  private readonly walkSpeed: number;
  private readonly cycleLength: number;

  constructor(loaded: LoadedVRM, opts: AvatarOptions = {}) {
    this.vrm = loaded.vrm;
    this.isPlaceholder = loaded.isFallback || /placeholder/.test(loaded.url);
    this.rig = new Rig(this.vrm);
    this.root.add(this.vrm.scene);
    this.root.name = 'avatar';
    this.walkSpeed = opts.walkSpeed ?? 1.05;
    // one full gait cycle (two steps) ~ 1.6 leg lengths
    this.cycleLength = Math.max(0.8, this.rig.metrics.legJointY * 1.65);
    this.eyeTarget.name = 'eye-target';
    this.root.add(this.eyeTarget);
    if (this.vrm.lookAt) {
      this.vrm.lookAt.target = this.eyeTarget;
      this.vrm.lookAt.autoUpdate = true;
    }
    if (opts.groundShadow) this.root.add(makeBlobShadow());
    for (const e of EXPRESSIONS) this.exprW[e] = 0;
    for (const v of VISEMES) {
      this.visemeW[v] = 0;
      this.visemeTarget[v] = 0;
    }
    this.apply(0);
  }

  // ---- public API -------------------------------------------------------------

  get position(): THREE.Vector3 {
    return this.root.position;
  }

  get currentStatus(): AgentStatus {
    return this.status;
  }

  get isWalking(): boolean {
    return this.actions.length > 0;
  }

  /** Place instantly, optionally already seated / in a hands pose. */
  teleport(pos: THREE.Vector3, arrival: Arrival = {}): void {
    this.actions = [];
    this.speed = 0;
    this.walkW = 0;
    this.standPos.set(pos.x, 0, pos.z);
    this.root.position.copy(this.standPos);
    if (arrival.face) this.yaw = Math.atan2(arrival.face.x - pos.x, arrival.face.z - pos.z);
    this.root.rotation.y = this.yaw;
    this.defaultLook = arrival.face?.clone() ?? null;
    this.handsMode = arrival.hands ?? 'rest';
    for (const k of Object.keys(this.handW) as (keyof typeof this.handW)[]) {
      this.handW[k] = k === this.handsMode ? 1 : 0;
    }
    if (arrival.seat) {
      this.seatPos.copy(arrival.seat);
      this.sitW = 1;
      this.root.position.set(arrival.seat.x, 0, arrival.seat.z);
    } else {
      this.sitW = 0;
    }
    this.hasLookPoint = false;
    this.apply(0);
    this.vrm.scene.updateMatrixWorld(true);
    this.vrm.springBoneManager?.reset();
  }

  /** Walk along `path` (points on the floor, in the parent's space), then settle per `arrival`. */
  walkTo(path: THREE.Vector3[], arrival: Arrival = {}): void {
    this.actions = [];
    this.explicitLook = null;
    this.defaultLook = null;
    if (this.sitW > 0.01) this.actions.push(this.sitAction(false));
    this.setHands('rest');
    if (path.length) this.actions.push(this.walkAction(path.map((p) => new THREE.Vector3(p.x, 0, p.z))));
    const end = path.length ? path[path.length - 1] : this.root.position;
    if (arrival.face) {
      const face = arrival.face.clone();
      this.actions.push(this.turnAction(() => Math.atan2(face.x - end.x, face.z - end.z)));
    }
    this.actions.push(this.instant(() => {
      this.defaultLook = arrival.face?.clone() ?? null;
      this.standPos.set(end.x, 0, end.z);
    }));
    if (arrival.seat) {
      const seat = arrival.seat.clone();
      this.actions.push(this.instant(() => this.seatPos.copy(seat)));
      this.actions.push(this.sitAction(true));
    }
    if (arrival.hands && arrival.hands !== 'rest') {
      const h = arrival.hands;
      this.actions.push(this.instant(() => this.setHands(h)));
    }
  }

  /** Look at something until told otherwise (null returns to the default gaze). */
  look(target: LookTarget | null): void {
    this.explicitLook = target;
  }

  /** Turn the body toward a point (only when standing and not walking). */
  turnToward(point: THREE.Vector3): void {
    if (this.actions.length || this.sitW > 0.01) return;
    const p = point.clone();
    this.actions.push(this.turnAction(() => Math.atan2(p.x - this.root.position.x, p.z - this.root.position.z)));
  }

  emote(expression?: Expression, gesture?: Gesture): void {
    if (expression) this.expression = expression;
    if (gesture && gesture !== 'none') this.gestures.play(gesture);
  }

  /** Start mouth movement for `text`; returns the timing so a bubble can match it. */
  say(text: string): SpeechTiming {
    const timing = speechTiming(text);
    this.speech = { chars: Array.from(text), timing, start: this.t };
    return timing;
  }

  /**
   * Drive the mouth from audio (e.g. an AnalyserNode) instead of the text-paced
   * placeholder movement; `null` returns to normal. Replaces any `say` mouth.
   */
  setLipSync(source: (() => MouthShape) | null): void {
    this.lipSync = source;
    if (source) this.speech = null;
  }

  get lipSyncing(): boolean {
    return this.lipSync !== null;
  }

  setStatus(status: AgentStatus): void {
    this.status = status;
  }

  /** Busy hands: typing at the desk or playing the keyboard (only visible in those hand modes). */
  setHandsBusy(busy: boolean): void {
    this.handsBusy = busy;
  }

  /** World position slightly above the head, for anchoring bubbles and tags. */
  getHeadAnchor(out: THREE.Vector3, above = 0.22): THREE.Vector3 {
    const head = this.rig.nodes.get('head');
    if (head) head.getWorldPosition(out);
    else this.root.getWorldPosition(out).y += this.rig.metrics.headY;
    out.y += above;
    return out;
  }

  update(dt: number): void {
    dt = Math.min(dt, 0.1);
    this.t += dt;
    while (this.actions.length && this.actions[0].update(dt)) this.actions.shift();
    if (!this.actions.length) {
      this.speed = damp(this.speed, 0, 8, dt);
      this.stepping = damp(this.stepping, 0, 6, dt);
    }
    this.walkW = damp(this.walkW, clamp(this.speed / (this.walkSpeed * 0.6), 0, 1), 10, dt);
    for (const k of Object.keys(this.handW) as (keyof typeof this.handW)[]) {
      this.handW[k] = damp(this.handW[k], k === this.handsMode ? 1 : 0, 4, dt);
    }
    this.apply(dt);
    this.updateFace(dt);
    this.updateEyes(dt);
    this.vrm.update(dt);
  }

  dispose(): void {
    this.root.removeFromParent();
    VRMUtils.deepDispose(this.vrm.scene);
  }

  // ---- actions --------------------------------------------------------------

  private instant(fn: () => void): Action {
    return { update: () => (fn(), true) };
  }

  private setHands(h: Hands): void {
    this.handsMode = h;
  }

  private walkAction(path: THREE.Vector3[]): Action {
    let idx = 0;
    const accel = 2.2;
    const decel = 1.6;
    return {
      update: (dt) => {
        // skip waypoints we are already standing on
        while (idx < path.length && tmpV.subVectors(path[idx], this.root.position).setY(0).length() < 0.03) idx++;
        if (idx >= path.length) return true;
        const target = path[idx];
        const d = tmpV.subVectors(target, this.root.position).setY(0);
        const dist = d.length();
        let remaining = dist;
        for (let i = idx + 1; i < path.length; i++) remaining += path[i].distanceTo(path[i - 1]);
        const desired = Math.atan2(d.x, d.z);
        const err = wrapAngle(desired - this.yaw);
        // turn faster when nearly stopped; slow down for sharp turns
        const turnRate = this.speed < 0.2 ? 5.5 : 4;
        this.yaw += clamp(err, -turnRate * dt, turnRate * dt);
        this.root.rotation.y = this.yaw;
        const turnPenalty = Math.abs(err) > 1.0 ? 0.05 : Math.abs(err) > 0.5 ? 0.5 : 1;
        const vMax = Math.min(this.walkSpeed, Math.sqrt(2 * decel * remaining) + 0.12) * turnPenalty;
        this.speed = this.speed < vMax ? Math.min(vMax, this.speed + accel * dt) : Math.max(vMax, this.speed - decel * 2 * dt);
        const step = Math.min(dist, this.speed * dt);
        // move along our heading (not straight at the target) so curves look natural
        tmpV2.set(Math.sin(this.yaw), 0, Math.cos(this.yaw));
        const along = Math.abs(err) < 0.35 ? d.normalize() : tmpV2;
        this.root.position.addScaledVector(along, step);
        this.stepPhase += (TAU * step) / this.cycleLength;
        if (Math.abs(err) > 0.5 && this.speed < 0.25) this.stepInPlace(dt);
        else this.stepping = damp(this.stepping, 0, 6, dt);
        if (dist - step < 0.02) idx++;
        return idx >= path.length && remaining < 0.03;
      },
    };
  }

  private stepInPlace(dt: number): void {
    this.stepping = damp(this.stepping, 0.55, 8, dt);
    this.stepPhase += dt * TAU * 1.6;
  }

  private turnAction(targetYaw: () => number): Action {
    let goal: number | null = null;
    return {
      update: (dt) => {
        goal ??= targetYaw();
        const err = wrapAngle(goal - this.yaw);
        if (Math.abs(err) < 0.02) {
          this.stepping = damp(this.stepping, 0, 8, dt);
          return true;
        }
        const rate = 3.2;
        this.yaw += clamp(err, -rate * dt, rate * dt) * (Math.abs(err) < 0.3 ? 0.6 : 1);
        this.root.rotation.y = this.yaw;
        if (Math.abs(err) > 0.25) this.stepInPlace(dt);
        return false;
      },
    };
  }

  private sitAction(down: boolean): Action {
    const dur = 0.85;
    let t = 0;
    const from = new THREE.Vector3();
    const to = new THREE.Vector3();
    let started = false;
    return {
      update: (dt) => {
        if (!started) {
          started = true;
          if (down) {
            from.copy(this.root.position);
            to.set(this.seatPos.x, 0, this.seatPos.z);
          } else {
            this.handsMode = 'rest';
            from.copy(this.root.position);
            to.copy(this.standPos);
          }
        }
        t += dt;
        const k = smoothstep(t / dur);
        this.sitW = down ? k : 1 - k;
        this.root.position.lerpVectors(from, to, k);
        return t >= dur;
      },
    };
  }

  // ---- pose -------------------------------------------------------------------

  private apply(dt: number): void {
    const pose = clonePose(REST);
    const add: PoseMap = {};
    const hips = new THREE.Vector3();
    const t = this.t;
    const m = this.rig.metrics;
    const asleep = this.status === 'sleeping';

    // idle: breathing, weight shift, small sway
    const breathRate = asleep ? 0.18 : 0.27;
    const breath = Math.sin(t * TAU * breathRate);
    const still = 1 - this.walkW;
    addRot(add, 'chest', -0.018 * breath, 0, 0);
    addRot(add, 'upperChest', -0.012 * breath, 0, 0);
    addRot(add, 'leftShoulder', 0, 0, 0.02 * breath);
    addRot(add, 'rightShoulder', 0, 0, -0.02 * breath);
    if (this.sitW < 0.5) {
      const sway = Math.sin(t * 0.55) * still * (1 - this.sitW);
      addRot(add, 'hips', 0, 0.02 * Math.sin(t * 0.31), 0.018 * sway);
      addRot(add, 'spine', 0, 0, -0.02 * sway);
      addRot(add, 'leftUpperLeg', 0, 0, -0.018 * sway);
      addRot(add, 'rightUpperLeg', 0, 0, -0.018 * sway);
      hips.x += 0.012 * sway;
    }
    addRot(add, 'leftUpperArm', 0.025 * Math.sin(t * 0.7), 0, 0.01 * breath);
    addRot(add, 'rightUpperArm', 0.025 * Math.sin(t * 0.7 + 1.3), 0, -0.01 * breath);

    // walk cycle
    const wk = Math.max(this.walkW, this.stepping);
    if (wk > 0.001) {
      const ph = this.stepPhase;
      const s = Math.sin(ph);
      const c = Math.cos(ph);
      const A = 0.36 * this.walkW + 0.16 * this.stepping;
      const kneeL = 0.75 * Math.max(0, c) + 0.08;
      const kneeR = 0.75 * Math.max(0, -c) + 0.08;
      addRot(pose, 'leftUpperLeg', -A * s, 0, 0);
      addRot(pose, 'rightUpperLeg', A * s, 0, 0);
      addRot(pose, 'leftLowerLeg', kneeL * wk, 0, 0);
      addRot(pose, 'rightLowerLeg', kneeR * wk, 0, 0);
      addRot(pose, 'leftFoot', (A * s * 0.3 - kneeL * 0.35) * wk, 0, 0);
      addRot(pose, 'rightFoot', (-A * s * 0.3 - kneeR * 0.35) * wk, 0, 0);
      const armA = 0.32 * this.walkW;
      addRot(add, 'leftUpperArm', armA * s, 0, 0);
      addRot(add, 'rightUpperArm', -armA * s, 0, 0);
      addRot(pose, 'leftLowerArm', 0, -0.18 * this.walkW * Math.max(0, -s), 0);
      addRot(pose, 'rightLowerArm', 0, 0.18 * this.walkW * Math.max(0, s), 0);
      addRot(add, 'hips', 0, -0.09 * s * this.walkW, 0.025 * c * this.walkW);
      addRot(add, 'spine', 0.04 * this.walkW, 0.06 * s * this.walkW, -0.02 * c * this.walkW);
      addRot(add, 'chest', 0, 0.04 * s * this.walkW, 0);
      addRot(add, 'head', 0, 0.03 * s * this.walkW, 0);
      hips.y += (0.018 * Math.cos(2 * ph) - 0.012) * wk;
    }

    // sitting
    if (this.sitW > 0.001) {
      const w = this.sitW;
      const seatJoint = this.seatPos.y + 0.07;
      const drop = Math.min(0, seatJoint - m.legJointY);
      hips.y += drop * w;
      // shins reach for the floor: knee angle from the remaining height
      const kneeY = seatJoint;
      const reach = clamp((kneeY - m.ankleY) / Math.max(0.1, m.shin), -1, 1);
      const shinFwd = Math.acos(reach); // 0 = vertical shin
      const thigh = -Math.PI / 2 + 0.06;
      const knee = Math.PI / 2 - shinFwd * 0.85;
      blendInto(pose, {
        leftUpperLeg: [thigh, 0.06, 0.03],
        rightUpperLeg: [thigh, -0.06, -0.03],
        leftLowerLeg: [knee, 0, 0],
        rightLowerLeg: [knee, 0, 0],
        leftFoot: [-(thigh + knee), 0, 0],
        rightFoot: [-(thigh + knee), 0, 0],
      }, w);
      addRot(add, 'spine', -0.05 * w, 0, 0);
    }

    // hands modes
    for (const k of Object.keys(this.handW) as (keyof typeof this.handW)[]) {
      if (this.handW[k] > 0.001) blendInto(pose, HAND_POSES[k], smoothstep(this.handW[k]));
    }
    const busyW = this.handsBusy || (this.status === 'working' && this.handsMode === 'desk') ? 1 : 0;
    const typing = (this.handW.desk + this.handW.keys) * busyW;
    if (typing > 0.01) {
      const keys = this.handW.keys > this.handW.desk;
      const fingers = ['Index', 'Middle', 'Ring', 'Little'];
      fingers.forEach((f, i) => {
        const tap = Math.max(0, Math.sin(t * (keys ? 9 : 15) + i * 1.9));
        addRot(add, `left${f}Proximal` as Bone, 0, 0, -0.35 * tap * typing);
        const tap2 = Math.max(0, Math.sin(t * (keys ? 8 : 14) + i * 2.3 + 1));
        addRot(add, `right${f}Proximal` as Bone, 0, 0, 0.35 * tap2 * typing);
      });
      addRot(add, 'leftHand', 0.06 * Math.sin(t * 7) * typing, 0, 0);
      addRot(add, 'rightHand', 0.06 * Math.sin(t * 7.7 + 1) * typing, 0, 0);
      if (keys) {
        const slide = Math.sin(t * 0.9) * 0.12 * typing;
        addRot(pose, 'leftUpperArm', 0, slide, 0);
        addRot(pose, 'rightUpperArm', 0, slide, 0);
        addRot(add, 'spine', 0, 0, 0.04 * Math.sin(t * 1.8) * typing);
        addRot(add, 'head', 0.03 * Math.sin(t * 3.6), 0, 0.05 * Math.sin(t * 1.8) * typing);
      }
    }

    // status flavour
    if (asleep) {
      addRot(add, 'neck', 0.18, 0, 0.05);
      addRot(add, 'head', 0.3, 0.05, 0.12);
      addRot(add, 'spine', 0.06, 0, 0);
    } else if (this.status === 'thinking') {
      addRot(add, 'head', -0.04, 0, -0.1 + 0.02 * Math.sin(t * 1.1));
    }

    // gestures
    const lift = this.gestures.update(dt, pose, add);
    hips.y += lift;

    // head look (additive, after gestures)
    this.applyLook(dt, add, asleep);

    this.rig.apply(pose, add, hips);
  }

  private resolveLook(): THREE.Vector3 | null {
    const e = this.explicitLook;
    if (e) {
      if (e instanceof THREE.Vector3) return e;
      if (e instanceof THREE.Object3D) return e.getWorldPosition(tmpV2);
      return e();
    }
    if (this.actions.length) return null;
    return this.defaultLook;
  }

  private applyLook(dt: number, add: PoseMap, asleep: boolean): void {
    let yaw = 0;
    let pitch = 0;
    const target = asleep ? null : this.resolveLook();
    const head = this.rig.nodes.get('head');
    if (target && head) {
      if (!this.hasLookPoint) {
        this.lookPoint.copy(target);
        this.hasLookPoint = true;
      }
      this.lookPoint.lerp(target, 1 - Math.exp(-5 * dt));
      // look direction in the avatar's own frame
      const local = this.root.worldToLocal(tmpV.copy(this.lookPoint));
      const headLocal = this.root.worldToLocal(head.getWorldPosition(tmpV2));
      local.sub(headLocal);
      yaw = Math.atan2(local.x, local.z);
      pitch = -Math.atan2(local.y, Math.hypot(local.x, local.z));
      if (Math.abs(yaw) > 2.2) yaw = 0; // behind: don't wrench the neck
      yaw = clamp(yaw, -1.05, 1.05);
      pitch = clamp(pitch, -0.45, 0.5);
    }
    this.headYaw = damp(this.headYaw, yaw, 4, dt);
    this.headPitch = damp(this.headPitch, pitch, 4, dt);
    addRot(add, 'upperChest', 0, this.headYaw * 0.15, 0);
    addRot(add, 'neck', this.headPitch * 0.35, this.headYaw * 0.3, 0);
    addRot(add, 'head', this.headPitch * 0.55, this.headYaw * 0.5, 0);
  }

  // ---- face & eyes -------------------------------------------------------------

  private updateFace(dt: number): void {
    const em = this.vrm.expressionManager;
    if (!em) return;
    for (const e of EXPRESSIONS) {
      this.exprW[e] = damp(this.exprW[e], this.expression === e ? 1 : 0, 6, dt);
      em.setValue(e, this.exprW[e]);
    }

    // blinking (sleeping keeps the eyes shut)
    let blink = 0;
    if (this.status === 'sleeping') {
      blink = 1;
    } else {
      this.blinkTimer -= dt;
      if (this.blinkT < 0 && this.blinkTimer <= 0) {
        this.blinkT = 0;
        this.doubleBlink = Math.random() < 0.18;
        this.blinkTimer = 1.8 + Math.random() * 4;
      }
      if (this.blinkT >= 0) {
        this.blinkT += dt;
        const d = 0.16;
        const x = this.blinkT / d;
        blink = x < 0.5 ? x * 2 : 2 - x * 2;
        if (this.blinkT >= d) {
          if (this.doubleBlink) {
            this.doubleBlink = false;
            this.blinkT = -1;
            this.blinkTimer = 0.12;
          } else this.blinkT = -1;
          blink = 0;
        }
      }
    }
    em.setValue('blink', clamp(blink, 0, 1));

    // mouth: from real audio when it plays, else one open/close per syllable while the bubble types out
    for (const v of VISEMES) this.visemeTarget[v] = 0;
    if (this.lipSync) {
      const m = this.lipSync();
      this.visemeTarget.aa = clamp(m.aa, 0, 1);
      this.visemeTarget.ih = clamp(m.ih, 0, 1);
      this.visemeTarget.ou = clamp(m.ou, 0, 1);
    } else if (this.speech) {
      const ms = (this.t - this.speech.start) * 1000;
      const { chars, timing } = this.speech;
      const i = revealedCount(chars, timing.charMs, ms);
      if (i >= chars.length) {
        this.speech = null;
      } else if (!isPause(chars[i])) {
        const code = chars[i].codePointAt(0) ?? 0;
        const v = VISEMES[(code * 2654435761) % 3 >>> 0] ?? 'aa';
        const v2 = VISEMES[3 + ((code >> 3) % 2)];
        const frac = (ms % timing.charMs) / timing.charMs;
        const open = Math.sin(Math.PI * clamp(frac * 1.15, 0, 1));
        const amp = 0.55 + ((code >> 5) % 5) * 0.08;
        this.visemeTarget[v] = open * amp;
        this.visemeTarget[v2] = open * amp * 0.25;
      }
    }
    for (const v of VISEMES) {
      this.visemeW[v] = damp(this.visemeW[v], this.visemeTarget[v], 22, dt);
      em.setValue(v, this.visemeW[v]);
    }
  }

  private updateEyes(dt: number): void {
    const head = this.rig.nodes.get('head');
    if (!head) return;
    // small saccades make the gaze feel alive
    this.saccadeTimer -= dt;
    if (this.saccadeTimer <= 0) {
      this.saccadeTimer = 1.2 + Math.random() * 3;
      this.saccade.set((Math.random() - 0.5) * 0.3, (Math.random() - 0.5) * 0.15, 0);
    }
    const target = this.status === 'sleeping' ? null : this.resolveLook();
    const p = tmpV;
    if (target) {
      p.copy(this.lookPoint).add(this.saccade);
    } else {
      // gaze forward from the head (or up and aside when thinking)
      head.getWorldPosition(p);
      const fwd = tmpV2.set(Math.sin(this.yaw), 0, Math.cos(this.yaw));
      p.addScaledVector(fwd, 2).add(this.saccade);
      if (this.status === 'thinking') {
        p.y += 0.9;
        p.x += Math.cos(this.yaw) * 0.6;
        p.z -= Math.sin(this.yaw) * 0.6;
      }
    }
    this.root.worldToLocal(p);
    this.eyeTarget.position.copy(p);
  }
}

function makeBlobShadow(): THREE.Mesh {
  const size = 128;
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext('2d')!;
  const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  g.addColorStop(0, 'rgba(40,24,30,0.42)');
  g.addColorStop(0.55, 'rgba(40,24,30,0.18)');
  g.addColorStop(1, 'rgba(40,24,30,0)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  const mesh = new THREE.Mesh(
    new THREE.PlaneGeometry(0.75, 0.75),
    new THREE.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false }),
  );
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.y = 0.004;
  mesh.renderOrder = 1;
  mesh.name = 'blob-shadow';
  return mesh;
}
