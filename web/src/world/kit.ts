import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { flatToon } from './materials';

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

  /** Box spanning the segment a -> b (w wide, h tall), e.g. a rafter, a hip ridge or a rail. */
  beam(a: THREE.Vector3, b: THREE.Vector3, w: number, h: number, mat: THREE.Material, o: PartOpts = {}): THREE.Mesh {
    const len = a.distanceTo(b);
    const m = this.add(new THREE.Mesh(new THREE.BoxGeometry(w, h, len), mat), (a.x + b.x) / 2, (a.y + b.y) / 2, (a.z + b.z) / 2, o);
    m.lookAt(m.position.clone().add(new THREE.Vector3().subVectors(b, a)));
    return m;
  }

  /** Place the built group into the room. */
  place(x: number, y: number, z: number, yawDeg = 0): THREE.Group {
    this.group.position.set(x, y, z);
    this.group.rotation.y = THREE.MathUtils.degToRad(yawDeg);
    return this.group;
  }
}

/**
 * Merge static meshes under `root` by material (keeps draw calls low). Plain
 * colour toon materials are merged into one vertex-coloured mesh unless
 * `keepMaterials` is set (e.g. for parts that fade with their own materials).
 */
export function mergeStatic(root: THREE.Object3D, keepMaterials = false): void {
  root.updateMatrixWorld(true);
  const inv = new THREE.Matrix4().copy(root.matrixWorld).invert();
  type Bucket = { mat: THREE.Material; cast: boolean; receive: boolean; geos: THREE.BufferGeometry[]; meshes: THREE.Mesh[] };
  const groups = new Map<string, Bucket>();
  const color = new THREE.Color();
  root.traverse((o) => {
    const m = o as THREE.Mesh;
    if (!m.isMesh || (m as unknown as THREE.InstancedMesh).isInstancedMesh || Array.isArray(m.material)) return;
    let dyn = false;
    for (let p: THREE.Object3D | null = m; p; p = p.parent) if (p.userData.dynamic) dyn = true;
    if (dyn) return;
    const src = m.material;
    const flat = !keepMaterials && !!src.userData.flat;
    const key = `${flat ? 'flat' : src.uuid}|${m.castShadow}|${m.receiveShadow}`;
    let g = groups.get(key);
    if (!g) {
      g = { mat: flat ? flatToon() : src, cast: m.castShadow, receive: m.receiveShadow, geos: [], meshes: [] };
      groups.set(key, g);
    }
    let geo = m.geometry.index ? m.geometry.toNonIndexed() : m.geometry.clone();
    const keep = ['position', 'normal', 'uv'];
    if (!flat && (src as THREE.MeshToonMaterial).vertexColors) keep.push('color');
    for (const name of Object.keys(geo.attributes)) if (!keep.includes(name)) geo.deleteAttribute(name);
    const n = geo.attributes.position.count;
    if (!geo.attributes.uv) geo.setAttribute('uv', new THREE.BufferAttribute(new Float32Array(n * 2), 2));
    if (!geo.attributes.normal) geo.computeVertexNormals();
    geo = geo.applyMatrix4(new THREE.Matrix4().multiplyMatrices(inv, m.matrixWorld));
    const tile = src.userData.worldUV as number | undefined;
    if (tile) worldUVs(geo, tile);
    if (flat) {
      color.copy((src as THREE.MeshToonMaterial).color);
      const cols = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) cols.set([color.r, color.g, color.b], i * 3);
      geo.setAttribute('color', new THREE.BufferAttribute(cols, 3));
    }
    g.geos.push(geo);
    g.meshes.push(m);
  });
  for (const g of groups.values()) {
    const merged = mergeGeometries(g.geos, false);
    if (!merged) {
      console.warn('[room] could not merge', g.mat.name);
      continue;
    }
    for (const m of g.meshes) {
      m.removeFromParent();
      m.geometry.dispose();
    }
    const mesh = new THREE.Mesh(merged, g.mat);
    mesh.castShadow = g.cast;
    mesh.receiveShadow = g.receive;
    mesh.name = `static:${g.mat.name || 'flat'}`;
    root.add(mesh);
  }
}

/** Planar UVs from world position, picked per face by its dominant normal axis. */
function worldUVs(geo: THREE.BufferGeometry, tile: number): void {
  const pos = geo.attributes.position;
  const nor = geo.attributes.normal;
  const uv = geo.attributes.uv as THREE.BufferAttribute;
  for (let i = 0; i < pos.count; i++) {
    const ax = Math.abs(nor.getX(i));
    const az = Math.abs(nor.getZ(i));
    const ay = Math.abs(nor.getY(i));
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    if (az >= ax && az >= ay) uv.setXY(i, x / tile, y / tile);
    else if (ax >= ay) uv.setXY(i, z / tile, y / tile);
    else uv.setXY(i, x / tile, z / tile);
  }
  uv.needsUpdate = true;
}
