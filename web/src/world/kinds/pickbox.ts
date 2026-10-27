import * as THREE from 'three';
import { placedBox, type PickShape } from '../pick';

const box = new THREE.Box3();
const pos0 = new THREE.Vector3();
const at = new THREE.Vector3();
const quat0 = new THREE.Quaternion();

/**
 * A pick box (XR pointing) from an object's own bounds: measured with the
 * object at the origin and unturned (whatever its transform now), then placed
 * at `pos` with `yaw`, the element's transform in the plot frame. Called
 * before the area's static meshes are merged (their geometry goes then).
 */
export function ownBoundsPick(obj: THREE.Object3D, pos: THREE.Vector3, yaw: number, maxY = Infinity): PickShape[] {
  at.copy(pos); // (`pos` may be the object's own position, zeroed below)
  pos0.copy(obj.position);
  quat0.copy(obj.quaternion);
  obj.position.set(0, 0, 0);
  obj.quaternion.identity();
  obj.updateMatrixWorld(true);
  box.setFromObject(obj);
  obj.position.copy(pos0);
  obj.quaternion.copy(quat0);
  obj.updateMatrixWorld(true);
  if (box.isEmpty()) return [];
  const shape = placedBox(box.min, box.max, at, yaw, maxY);
  return shape ? [shape] : [];
}
