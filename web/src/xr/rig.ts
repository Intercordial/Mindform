import * as THREE from 'three';
import type { Stage } from '../world/stage';
import type { PlayerRig, XRModule } from './types';

/**
 * The owner's rig (owner: XR core): a group in the scene that carries the
 * camera and the input sources. Spawn, teleport, floor following, snap turn,
 * head pose in world space.
 */
export class Rig implements PlayerRig, XRModule {
  readonly group = new THREE.Group();

  constructor(
    private readonly renderer: THREE.WebGLRenderer,
    private readonly scene: THREE.Scene,
    private readonly camera: THREE.PerspectiveCamera,
    private readonly stage: () => Stage,
  ) {
    this.group.name = 'xr-rig';
  }

  headPosition(out: THREE.Vector3): THREE.Vector3 {
    return this.camera.getWorldPosition(out);
  }

  headForward(out: THREE.Vector3): THREE.Vector3 {
    return this.camera.getWorldDirection(out);
  }

  headYaw(): number {
    const f = this.headForward(new THREE.Vector3());
    return Math.atan2(f.x, f.z);
  }

  area(): string {
    const p = this.headPosition(new THREE.Vector3());
    return this.stage().areaAt(p.x, p.z);
  }

  teleport(_x: number, _z: number, _yaw?: number): void {}

  spawn(_area?: string): void {}

  /** (stub: replaced by the implementation) */
  update(): void {
    void this.renderer;
    void this.scene;
  }
}
