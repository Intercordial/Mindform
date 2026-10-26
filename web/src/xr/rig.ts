import * as THREE from 'three';
import { overWater } from '../world/plan';
import type { Stage } from '../world/stage';
import type { PlayerRig, XRModule } from './types';

/** Spawn distance from an area's view focus (metres). */
const SPAWN_DIST = 2.6;
/** Snap turn step and the thumbstick thresholds (fire above, re-arm below). */
const SNAP_TURN = Math.PI / 6;
const STICK_FIRE = 0.7;
const STICK_REARM = 0.3;
/** Floor following rate (1/s): ~95 % of a step in 0.25 s. */
const FLOOR_RATE = 12;

/**
 * The owner's rig: a group in the scene that carries the camera and the input
 * sources. The XR pose is relative to the `local-floor` space, i.e. to the
 * group: the group's yaw and position put the owner somewhere in the world,
 * and its height follows the floor under the head. Outside a session the group
 * stays at identity, so the 2D page's camera (a child of it) is unaffected.
 */
export class Rig implements PlayerRig, XRModule {
  readonly group = new THREE.Group();
  private presenting = false;
  /** A viewer pose arrived in this session (before that three's XR camera holds an old or an empty pose). */
  private hasPose = false;
  private pendingSpawn: string | null = null;
  private floorTarget = 0;
  private turnArmed = true;
  private readonly head = new THREE.Vector3();
  private readonly fwd = new THREE.Vector3();
  private readonly spot = new THREE.Vector3();

  constructor(
    private readonly renderer: THREE.WebGLRenderer,
    scene: THREE.Scene,
    private readonly camera: THREE.PerspectiveCamera,
    private readonly stage: () => Stage,
  ) {
    this.group.name = 'xr-rig';
    scene.add(this.group);
    this.group.add(camera);
  }

  get posed(): boolean {
    return this.hasPose;
  }

  headPosition(out: THREE.Vector3): THREE.Vector3 {
    return this.camera.getWorldPosition(out);
  }

  headForward(out: THREE.Vector3): THREE.Vector3 {
    return this.camera.getWorldDirection(out);
  }

  headYaw(): number {
    const f = this.headForward(this.fwd);
    return Math.atan2(f.x, f.z);
  }

  area(): string {
    const p = this.headPosition(this.head);
    return this.stage().areaAt(p.x, p.z);
  }

  /** Place the owner at the next XR frame (the head pose is known only then). */
  requestSpawn(area: string): void {
    this.pendingSpawn = area;
  }

  /**
   * First thing in every XR frame: this frame's head pose into the camera (three
   * otherwise updates it only inside `render`), then a pending spawn. Nothing
   * until the session's first viewer pose: three keeps the last session's head
   * in its XR camera (or none at all) and copies that on frames without one.
   */
  beginFrame(frame: XRFrame | undefined): void {
    if (!this.presenting) return;
    if (!this.hasPose) {
      const space = this.renderer.xr.getReferenceSpace();
      if (!frame || !space || !frame.getViewerPose(space)) return;
      this.hasPose = true;
    }
    this.group.updateMatrixWorld(true);
    this.renderer.xr.updateCamera(this.camera);
    if (this.pendingSpawn !== null) {
      const area = this.pendingSpawn;
      this.pendingSpawn = null;
      this.spawn(area);
    }
  }

  /**
   * Stand `SPAWN_DIST` from the area's view focus, on the side the 2D view looks
   * from, snapped to a walkable cell, facing the focus. Without an area: the
   * spawn point of the area the owner is in (recentre).
   */
  spawn(area?: string): void {
    if (!this.presenting) return;
    const stage = this.stage();
    const want = area ?? this.area();
    const id = Object.hasOwn(stage.views, want) ? want : Object.hasOwn(stage.views, 'studio') ? 'studio' : Object.keys(stage.views)[0];
    const view = id === undefined ? undefined : stage.views[id];
    if (!view) return;
    let x = view.focus.x + Math.sin(view.az) * SPAWN_DIST;
    let z = view.focus.z + Math.cos(view.az) * SPAWN_DIST;
    const free = stage.nav.nearestFreePoint(x, z, this.spot);
    if (free) {
      x = free.x;
      z = free.z;
    }
    this.teleport(x, z, Math.atan2(view.focus.x - x, view.focus.z - z));
  }

  /**
   * Move the rig so the head (wherever it is inside the tracked space) stands
   * above (x, z), turned so the head faces `yaw` (kept when omitted). The floor
   * height snaps to the target's.
   */
  teleport(x: number, z: number, yaw?: number): void {
    if (!this.presenting) return;
    const h = this.camera.position;
    const local = this.fwd.set(0, 0, -1).applyQuaternion(this.camera.quaternion);
    const phi = yaw === undefined ? this.group.rotation.y : yaw - Math.atan2(local.x, local.z);
    const c = Math.cos(phi);
    const s = Math.sin(phi);
    // the head's offset in the rig, turned by the rig's new yaw (a y rotation: x' = x c + z s, z' = -x s + z c)
    this.group.rotation.set(0, Math.atan2(Math.sin(phi), Math.cos(phi)), 0);
    this.group.position.x = x - (h.x * c + h.z * s);
    this.group.position.z = z - (-h.x * s + h.z * c);
    if (this.validFloor(x, z)) {
      this.floorTarget = this.stage().floorY(x, z);
      this.group.position.y = this.floorTarget;
    }
    this.group.updateMatrixWorld(true);
  }

  start(): void {
    this.presenting = true;
    this.hasPose = false;
    this.pendingSpawn = null;
    this.turnArmed = true;
    this.floorTarget = 0;
    this.reset();
    // a plausible head until the first XR frame brings the real one
    this.camera.position.set(0, 1.6, 0);
    this.camera.quaternion.identity();
    this.camera.updateMatrixWorld(true);
  }

  end(): void {
    this.presenting = false;
    this.hasPose = false;
    this.pendingSpawn = null;
    this.reset();
    // the XR pose decomposed into the camera may carry a scale of 0.9999...
    this.camera.scale.set(1, 1, 1);
  }

  update(dt: number): void {
    if (!this.presenting) return;
    // floor following: ease to the floor under the head (keep the last one over water or off the board)
    const p = this.headPosition(this.head);
    if (this.validFloor(p.x, p.z)) this.floorTarget = this.stage().floorY(p.x, p.z);
    const y = this.group.position.y;
    if (Math.abs(this.floorTarget - y) > 1e-4) {
      this.group.position.y = y + (this.floorTarget - y) * (1 - Math.exp(-FLOOR_RATE * dt));
      this.group.updateMatrixWorld(true);
    }
    this.snapTurn();
  }

  /** 30° turns around the head from a controller thumbstick (Vision Pro has none: the owner turns). */
  private snapTurn(): void {
    const sources = this.renderer.xr.getSession()?.inputSources;
    if (!sources) return;
    let x = 0;
    for (let i = 0; i < sources.length; i++) {
      const src = sources[i];
      const axes = src.gamepad?.axes;
      if (!axes || src.hand || src.targetRayMode !== 'tracked-pointer') continue;
      // xr-standard: thumbstick x is axes[2]; touchpads report it in axes[0]
      const v = axes.length >= 4 ? axes[2] : axes.length ? axes[0] : 0;
      if (Math.abs(v) > Math.abs(x)) x = v;
    }
    if (Math.abs(x) < STICK_REARM) this.turnArmed = true;
    else if (this.turnArmed && Math.abs(x) > STICK_FIRE) {
      this.turnArmed = false;
      const p = this.headPosition(this.head);
      // stick right turns right: the heading (atan2(x, z)) decreases
      this.teleport(p.x, p.z, this.headYaw() - Math.sign(x) * SNAP_TURN);
    }
  }

  private validFloor(x: number, z: number): boolean {
    return this.stage().nav.contains(x, z) && !overWater(x, z);
  }

  private reset(): void {
    this.group.position.set(0, 0, 0);
    this.group.rotation.set(0, 0, 0);
    this.group.updateMatrixWorld(true);
  }
}
