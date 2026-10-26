import * as THREE from 'three';
import { XRHandModelFactory } from 'three/addons/webxr/XRHandModelFactory.js';
import type { XRContext, XRModule } from './types';

/** A wave: the wrist above head height minus this, swinging sideways. */
const RAISED_BELOW_HEAD = 0.25;
/** Direction reversals needed, within this window, each swing at least this wide. */
const REVERSALS = 3;
const WINDOW_MS = 1500;
const AMPLITUDE = 0.08;
/** Movement smaller than this does not count as turning back (tracking jitter). */
const DEADBAND = 0.025;
const COOLDOWN_MS = 4000;

/** Lateral swing tracker for one hand (positions along the head's right axis, metres). */
export class WaveTracker {
  private dir = 0;
  /** The furthest point of the current swing, and the turning point before it. */
  private extreme = 0;
  private lastTurn = 0;
  private readonly turns: number[] = [];
  private started = false;

  reset(): void {
    this.started = false;
    this.dir = 0;
    this.turns.length = 0;
  }

  /** Feed one lateral position; true when the last swings make a wave. */
  push(x: number, t: number): boolean {
    if (!this.started) {
      this.started = true;
      this.extreme = this.lastTurn = x;
      return false;
    }
    const d = x - this.extreme;
    if (this.dir === 0) {
      if (Math.abs(d) > DEADBAND) {
        this.dir = Math.sign(d);
        this.extreme = x;
      }
    } else if (d * this.dir > 0) {
      this.extreme = x; // still going the same way
    } else if (-d * this.dir > DEADBAND) {
      // turned back: count it if the swing that just ended was wide enough
      if (Math.abs(this.extreme - this.lastTurn) > AMPLITUDE) this.turns.push(t);
      this.lastTurn = this.extreme;
      this.extreme = x;
      this.dir = -this.dir;
    }
    while (this.turns.length && t - this.turns[0] > WINDOW_MS) this.turns.shift();
    return this.turns.length >= REVERSALS;
  }
}

/**
 * `?hands=1` (experimental): with the 'hand-tracking' feature the system no
 * longer shows the real hands, so the page draws simple ones (spheres per
 * joint, no downloads), and a raised hand swinging sideways is a wave
 * (`presence.gesture('wave')`, at most every 4 s).
 */
export class XRHands implements XRModule {
  private readonly enabled: boolean;
  private readonly hands: THREE.XRHandSpace[] = [];
  private readonly trackers = [new WaveTracker(), new WaveTracker()];
  private readonly styled = new WeakSet<THREE.Object3D>();
  private readonly models: THREE.Object3D[] = [];
  private lastWave = -Infinity;
  private readonly head = new THREE.Vector3();
  private readonly fwd = new THREE.Vector3();
  private readonly wrist = new THREE.Vector3();
  private readonly material = new THREE.MeshStandardMaterial({ color: '#f3d9c9', roughness: 0.7, transparent: true, opacity: 0.85 });

  constructor(private readonly ctx: XRContext) {
    this.enabled = ctx.params.get('hands') === '1';
    if (!this.enabled) return;
    // created before any session, so the hands' 'connected' events are not missed
    const factory = new XRHandModelFactory();
    for (let i = 0; i < 2; i++) {
      const hand = ctx.renderer.xr.getHand(i);
      // the factory builds a new primitive model on every connect and only clears it on disconnect:
      // free its sphere and instance buffers first (listeners run in order: this one before the factory's)
      hand.addEventListener('disconnected', () => this.release(this.models[i]));
      const model = factory.createHandModel(hand, 'spheres');
      hand.add(model);
      this.hands.push(hand);
      this.models.push(model);
    }
  }

  start(): void {
    if (!this.enabled) return;
    // joints are in the reference space: the hands ride on the rig like the camera
    for (const h of this.hands) this.ctx.rig.group.add(h);
    for (const t of this.trackers) t.reset();
  }

  end(): void {
    for (const h of this.hands) h.removeFromParent();
  }

  update(): void {
    if (!this.enabled) return;
    this.style();
    const t = performance.now();
    const { rig } = this.ctx;
    const head = rig.headPosition(this.head);
    const fwd = rig.headForward(this.fwd);
    // the head's right axis on the floor plane
    const rx = -fwd.z;
    const rz = fwd.x;
    const rl = Math.hypot(rx, rz) || 1;
    for (let i = 0; i < this.hands.length; i++) {
      const joint = this.hands[i].joints.wrist;
      const tracker = this.trackers[i];
      if (!joint?.visible) {
        tracker.reset();
        continue;
      }
      // joint poses are relative to the rig (one frame old matrices are fine for a gesture)
      this.wrist.copy(joint.position).applyMatrix4(rig.group.matrixWorld);
      if (this.wrist.y < head.y - RAISED_BELOW_HEAD) {
        tracker.reset();
        continue;
      }
      const lateral = ((this.wrist.x - head.x) * rx + (this.wrist.z - head.z) * rz) / rl;
      if (tracker.push(lateral, t) && t - this.lastWave > COOLDOWN_MS) {
        this.lastWave = t;
        tracker.reset();
        this.ctx.presence.gesture('wave');
      }
    }
  }

  /** GPU resources of a hand's primitive model (its shared material stays). */
  private release(model: THREE.Object3D | undefined): void {
    for (const child of model?.children ?? []) {
      const mesh = child as THREE.InstancedMesh;
      if (!mesh.isInstancedMesh) continue;
      mesh.geometry.dispose();
      if (mesh.material !== this.material) (mesh.material as THREE.Material).dispose();
      mesh.dispose();
    }
  }

  /** Soft skin-coloured joints without shadows (the primitive model is created on connect). */
  private style(): void {
    for (const model of this.models) {
      for (const child of model.children) {
        if (this.styled.has(child)) continue;
        const mesh = child as THREE.Mesh;
        if (!mesh.isMesh) continue;
        (mesh.material as THREE.Material).dispose();
        mesh.material = this.material;
        mesh.castShadow = false;
        mesh.receiveShadow = false;
        this.styled.add(child);
      }
    }
  }
}
