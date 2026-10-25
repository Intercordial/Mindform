import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';

export interface PartOpts {
  rx?: number;
  ry?: number;
  rz?: number;
  /** Corner radius for boxes (uses RoundedBoxGeometry). */
  round?: number;
  cast?: boolean;
  receive?: boolean;
  /** Excluded from static merging (animated or swapped later). */
  dynamic?: boolean;
  name?: string;
}

/** Tiny helper for building low-poly furniture out of primitives in a local frame. */
export class Kit {
  readonly group = new THREE.Group();

  add<T extends THREE.Object3D>(obj: T, x = 0, y = 0, z = 0, o: PartOpts = {}): T {
    obj.position.set(x, y, z);
    obj.rotation.set(o.rx ?? 0, o.ry ?? 0, o.rz ?? 0);
    if ((obj as unknown as THREE.Mesh).isMesh) {
      obj.castShadow = o.cast ?? true;
      obj.receiveShadow = o.receive ?? true;
    }
    if (o.dynamic) obj.userData.dynamic = true;
    if (o.name) obj.name = o.name;
    this.group.add(obj);
    return obj;
  }

  /** Box with its base at y (not centred), so furniture stacks naturally. */
  box(w: number, h: number, d: number, mat: THREE.Material, x: number, y: number, z: number, o: PartOpts = {}): THREE.Mesh {
    const geo = o.round
      ? new RoundedBoxGeometry(w, h, d, 2, Math.min(o.round, w / 2, h / 2, d / 2))
      : new THREE.BoxGeometry(w, h, d);
    return this.add(new THREE.Mesh(geo, mat), x, y + h / 2, z, o);
  }

  cyl(rTop: number, rBot: number, h: number, mat: THREE.Material, x: number, y: number, z: number, o: PartOpts & { seg?: number; open?: boolean } = {}): THREE.Mesh {
    const geo = new THREE.CylinderGeometry(rTop, rBot, h, o.seg ?? 18, 1, o.open ?? false);
    return this.add(new THREE.Mesh(geo, mat), x, y + h / 2, z, o);
  }

  sphere(r: number, mat: THREE.Material, x: number, y: number, z: number, o: PartOpts & { detail?: number; sx?: number; sy?: number; sz?: number } = {}): THREE.Mesh {
    const geo = new THREE.IcosahedronGeometry(r, o.detail ?? 1);
    const m = this.add(new THREE.Mesh(geo, mat), x, y, z, o);
    m.scale.set(o.sx ?? 1, o.sy ?? 1, o.sz ?? 1);
    return m;
  }

  plane(w: number, h: number, mat: THREE.Material, x: number, y: number, z: number, o: PartOpts = {}): THREE.Mesh {
    return this.add(new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat), x, y, z, { cast: false, ...o });
  }

  /** Place the built group into the room. */
  place(x: number, y: number, z: number, yawDeg = 0): THREE.Group {
    this.group.position.set(x, y, z);
    this.group.rotation.y = THREE.MathUtils.degToRad(yawDeg);
    return this.group;
  }
}
