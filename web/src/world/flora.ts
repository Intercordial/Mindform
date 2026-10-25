import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { toonRamp } from './materials';
import { groundHeight, noise3 } from './terrain';
import { rng } from './textures';
import { addSway, swayDepthMaterial } from './wind';

/**
 * Garden planting besides the cherry: clipped azalea mounds (okarikomi), a
 * bamboo grove along the house, a cloud-pruned black pine leaning over the
 * pond and clumps of iris at the water's edge.
 */

export interface FloraSpec {
  azaleas: [number, number, number, string][]; // x, z, size, flower colour ('' = clipped green only)
  bamboo: { x0: number; x1: number; z0: number; z1: number; count: number }[];
  pine: { x: number; z: number; lean: number; yaw: number };
  irises: [number, number][];
}

export interface Flora {
  group: THREE.Group;
  footprints: { x: number; z: number; r: number }[];
}

class Acc {
  pos: number[] = [];
  col: number[] = [];
  sway: number[] = [];
  uv: number[] = [];
  push(p: THREE.Vector3, c: THREE.Color, w = 0, ph = 0, u = 0, v = 0): void {
    this.pos.push(p.x, p.y, p.z);
    this.col.push(c.r, c.g, c.b);
    this.sway.push(w, ph);
    this.uv.push(u, v);
  }
  geometry(): THREE.BufferGeometry {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(this.pos, 3));
    g.setAttribute('color', new THREE.Float32BufferAttribute(this.col, 3));
    g.setAttribute('aSway', new THREE.Float32BufferAttribute(this.sway, 2));
    g.setAttribute('uv', new THREE.Float32BufferAttribute(this.uv, 2));
    g.computeVertexNormals();
    return g;
  }
}

const LEAF_GREENS = ['#4f7d3f', '#5d8c45', '#6b9a4c', '#466f39'].map((c) => new THREE.Color(c));

/**
 * A smooth, lumpy blob (shrub mound, pine pad): an indexed sphere displaced by
 * noise, with smooth normals and a per-vertex colour from `colour(nx, ny, nz, n)`.
 */
function blob(
  cx: number,
  cy: number,
  cz: number,
  sx: number,
  sy: number,
  sz: number,
  seed: number,
  colour: (ny: number, n: number, out: THREE.Color) => THREE.Color,
  flatBottom = -0.2,
): THREE.BufferGeometry {
  const g = new THREE.SphereGeometry(1, 22, 14);
  const p = g.attributes.position;
  const col = new Float32Array(p.count * 3);
  const v = new THREE.Vector3();
  const c = new THREE.Color();
  for (let i = 0; i < p.count; i++) {
    v.fromBufferAttribute(p, i);
    const n = noise3(v.x * 2.4 + seed, v.y * 2.4, v.z * 2.4);
    const fine = noise3(v.x * 7 + seed, v.y * 7, v.z * 7);
    const ny = v.y;
    v.multiplyScalar(0.88 + n * 0.22 + fine * 0.05);
    if (v.y < flatBottom) v.y = flatBottom + (v.y - flatBottom) * 0.1;
    p.setXYZ(i, cx + v.x * sx, cy + v.y * sy, cz + v.z * sz);
    colour(ny, fine, c);
    col.set([c.r, c.g, c.b], i * 3);
  }
  g.setAttribute('color', new THREE.BufferAttribute(col, 3));
  g.deleteAttribute('uv');
  g.computeVertexNormals();
  return g;
}

/** A clipped azalea mound with optional blossom patches. */
function mound(x: number, z: number, size: number, flower: string, r: () => number): THREE.BufferGeometry {
  const y0 = groundHeight(x, z);
  const fc = flower ? new THREE.Color(flower) : null;
  const base = LEAF_GREENS[Math.floor(r() * LEAF_GREENS.length)].clone();
  const seed = r() * 50;
  const sy = size * (0.66 + r() * 0.12);
  return blob(x, y0 + sy * 0.25, z, size * (1 + (r() - 0.5) * 0.3), sy, size * (1 + (r() - 0.5) * 0.3), seed, (ny, n, out) => {
    out.copy(base).multiplyScalar(0.78 + ny * 0.25 + n * 0.18);
    if (fc && ny > -0.45) out.lerp(fc, (0.55 + 0.4 * THREE.MathUtils.smoothstep(n, 0.3, 0.55)) * THREE.MathUtils.smoothstep(ny, -0.45, -0.1));
    return out;
  });
}

function bambooLeafTexture(): THREE.CanvasTexture {
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d')!;
  const r = rng(31);
  for (let i = 0; i < 9; i++) {
    g.save();
    g.translate(64, 64);
    g.rotate(-0.5 + (i / 8) * 1.0 + Math.PI + (r() - 0.5) * 0.3);
    const len = 40 + r() * 20;
    g.fillStyle = r() > 0.5 ? '#ffffff' : '#e6eedd';
    g.beginPath();
    g.moveTo(0, 0);
    g.quadraticCurveTo(7, len * 0.4, 0, len);
    g.quadraticCurveTo(-7, len * 0.4, 0, 0);
    g.fill();
    g.restore();
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export function buildFlora(spec: FloraSpec): Flora {
  const group = new THREE.Group();
  group.name = 'flora';
  const r = rng(4242);
  const footprints: Flora['footprints'] = [];

  // ---- azaleas -----------------------------------------------------------------------
  const smoothParts: THREE.BufferGeometry[] = [];
  const shrubs = new Acc();
  for (const [x, z, sz, f] of spec.azaleas) {
    smoothParts.push(mound(x, z, sz, f, r));
    footprints.push({ x, z, r: sz * 0.9 });
  }

  // ---- black pine: twisted trunk and cloud pads -----------------------------------------
  const pine = spec.pine;
  {
    const base = new THREE.Vector3(pine.x, groundHeight(pine.x, pine.z) - 0.05, pine.z);
    const dir = new THREE.Vector3(Math.sin(pine.yaw), 0, Math.cos(pine.yaw));
    const trunkCol = new THREE.Color('#5a4636');
    const pts: THREE.Vector3[] = [];
    for (let i = 0; i <= 10; i++) {
      const t = i / 10;
      pts.push(
        base
          .clone()
          .addScaledVector(dir, Math.sin(t * 1.9) * pine.lean)
          .add(new THREE.Vector3(Math.sin(t * 5) * 0.08, t * 2.5, Math.cos(t * 4) * 0.06)),
      );
    }
    const curve = new THREE.CatmullRomCurve3(pts);
    const tg = new THREE.TubeGeometry(curve, 24, 0.1, 7);
    const tp = tg.attributes.position;
    const v = new THREE.Vector3();
    for (let i = 0; i < tp.count; i++) {
      v.fromBufferAttribute(tp, i);
      // taper toward the top
      const t = THREE.MathUtils.clamp((v.y - base.y) / 2.5, 0, 1);
      const c = curve.getPoint(t);
      v.sub(c).multiplyScalar(1.3 - 0.75 * t).add(c);
      tp.setXYZ(i, v.x, v.y, v.z);
    }
    const tcol = new Float32Array(tp.count * 3);
    for (let i = 0; i < tp.count; i++) tcol.set([trunkCol.r, trunkCol.g, trunkCol.b], i * 3);
    tg.setAttribute('color', new THREE.BufferAttribute(tcol, 3));
    tg.deleteAttribute('uv');
    tg.computeVertexNormals();
    smoothParts.push(tg);
    // pads: flattened lumpy discs at branch ends
    const pads: [number, number, number, number][] = [
      [0.95, 2.55, 0.1, 0.62],
      [0.55, 2.05, 0.75, 0.5],
      [0.35, 1.6, -0.6, 0.45],
      [1.35, 1.9, -0.25, 0.4],
      [0.75, 2.9, -0.35, 0.42],
      [-0.05, 2.35, 0.45, 0.38],
    ];
    const side = new THREE.Vector3(dir.z, 0, -dir.x);
    for (const [along, h, s, size] of pads) {
      const centre = base.clone().addScaledVector(dir, along).addScaledVector(side, s).add(new THREE.Vector3(0, h, 0));
      // branch from the trunk to the pad
      const from = curve.getPoint(THREE.MathUtils.clamp(h / 2.5 - 0.15, 0, 1));
      const bc = new THREE.TubeGeometry(new THREE.LineCurve3(from, centre), 3, 0.04, 5).toNonIndexed();
      const bp = bc.attributes.position;
      for (let i = 0; i < bp.count; i++) shrubs.push(v.fromBufferAttribute(bp, i), trunkCol);
      const needle = new THREE.Color('#3b6838');
      smoothParts.push(
        blob(centre.x, centre.y, centre.z, size, size * 0.36, size * 0.85, r() * 40, (ny, n, out) =>
          out.copy(needle).multiplyScalar(0.72 + Math.max(0, ny) * 0.45 + n * 0.2), -0.35),
      );
    }
    footprints.push({ x: pine.x, z: pine.z, r: 0.22 });
  }

  // ---- irises at the water's edge ----------------------------------------------------------
  const iris = new Acc();
  const leafC = new THREE.Color('#4f8a45');
  const flowerC = [new THREE.Color('#5b4bb0'), new THREE.Color('#6f5cc9'), new THREE.Color('#f2f0f7')];
  for (const [x, z] of spec.irises) {
    const y0 = groundHeight(x, z);
    for (let i = 0; i < 9; i++) {
      const a = r() * Math.PI * 2;
      const lean = 0.08 + r() * 0.15;
      const h = 0.45 + r() * 0.3;
      const bx = x + Math.cos(a) * 0.06;
      const bz = z + Math.sin(a) * 0.06;
      const tip = new THREE.Vector3(bx + Math.cos(a) * lean, y0 + h, bz + Math.sin(a) * lean);
      const w = 0.025;
      const px = -Math.sin(a) * w;
      const pz = Math.cos(a) * w;
      const ph = r() * 6;
      iris.push(new THREE.Vector3(bx - px, y0, bz - pz), leafC, 0, ph);
      iris.push(new THREE.Vector3(bx + px, y0, bz + pz), leafC, 0, ph);
      iris.push(tip, leafC.clone().multiplyScalar(1.15), h * 0.12, ph);
    }
    for (let f = 0; f < 3; f++) {
      const a = r() * Math.PI * 2;
      const fx = x + Math.cos(a) * 0.12;
      const fz = z + Math.sin(a) * 0.12;
      const fy = y0 + 0.5 + r() * 0.15;
      const c = flowerC[Math.floor(r() * flowerC.length)];
      for (let p = 0; p < 3; p++) {
        const b = a + (p / 3) * Math.PI * 2;
        const ox = Math.cos(b) * 0.07;
        const oz = Math.sin(b) * 0.07;
        iris.push(new THREE.Vector3(fx, fy + 0.02, fz), c, 0.06, a);
        iris.push(new THREE.Vector3(fx + ox - oz * 0.4, fy - 0.03, fz + oz + ox * 0.4), c, 0.06, a);
        iris.push(new THREE.Vector3(fx + ox + oz * 0.4, fy - 0.03, fz + oz - ox * 0.4), c, 0.06, a);
      }
    }
  }

  // ---- bamboo --------------------------------------------------------------------------
  const culms = new Acc();
  const leaves = new Acc();
  const culmC = [new THREE.Color('#7fa35a'), new THREE.Color('#8fb064'), new THREE.Color('#6f9450')];
  const nodeC = new THREE.Color('#5d7a40');
  for (const grove of spec.bamboo) {
    for (let i = 0; i < grove.count; i++) {
      const x = grove.x0 + r() * (grove.x1 - grove.x0);
      const z = grove.z0 + r() * (grove.z1 - grove.z0);
      const y0 = groundHeight(x, z) - 0.05;
      const H = 3.4 + r() * 1.8;
      const rad = 0.028 + r() * 0.018;
      const lean = new THREE.Vector3((r() - 0.5) * 0.35, 0, (r() - 0.5) * 0.35);
      const ph = r() * 6;
      const c = culmC[Math.floor(r() * culmC.length)];
      const segs = 7;
      const sides = 5;
      const ring = (t: number) => new THREE.Vector3(x, y0 + t * H, z).addScaledVector(lean, t * t);
      for (let s = 0; s < segs; s++) {
        const t0 = s / segs;
        const t1 = (s + 1) / segs;
        const p0 = ring(t0);
        const p1 = ring(t1);
        const w0 = t0 * t0 * H * 0.05;
        const w1 = t1 * t1 * H * 0.05;
        for (let k = 0; k < sides; k++) {
          const a0 = (k / sides) * Math.PI * 2;
          const a1 = ((k + 1) / sides) * Math.PI * 2;
          const q = (p: THREE.Vector3, a: number, rr: number) => new THREE.Vector3(p.x + Math.cos(a) * rr, p.y, p.z + Math.sin(a) * rr);
          const r0 = rad * (1 - t0 * 0.5);
          const r1 = rad * (1 - t1 * 0.5);
          const cc = k === 0 ? nodeC : c;
          culms.push(q(p0, a0, r0), cc, w0, ph);
          culms.push(q(p1, a0, r1), cc, w1, ph);
          culms.push(q(p0, a1, r0), cc, w0, ph);
          culms.push(q(p0, a1, r0), cc, w0, ph);
          culms.push(q(p1, a0, r1), cc, w1, ph);
          culms.push(q(p1, a1, r1), cc, w1, ph);
        }
      }
      // leaf sprays in the upper half
      const sprays = 7 + Math.floor(r() * 5);
      for (let k = 0; k < sprays; k++) {
        const t = 0.45 + r() * 0.55;
        const p = ring(t);
        const a = r() * Math.PI * 2;
        const out = 0.15 + r() * 0.3;
        const ctr = p.clone().add(new THREE.Vector3(Math.cos(a) * out, -0.05 - r() * 0.15, Math.sin(a) * out));
        const size = 0.42 + r() * 0.2;
        const lc = new THREE.Color(r() > 0.5 ? '#6c9a45' : '#5b8a3c').multiplyScalar(0.9 + r() * 0.2);
        const w = t * t * H * 0.05 + 0.05;
        const q = new THREE.Quaternion().setFromEuler(new THREE.Euler((r() - 0.5) * 0.8, a, (r() - 0.5) * 0.8));
        const ax = new THREE.Vector3(size / 2, 0, 0).applyQuaternion(q);
        const az = new THREE.Vector3(0, 0, size / 2).applyQuaternion(q);
        const v = [
          ctr.clone().sub(ax).sub(az),
          ctr.clone().add(ax).sub(az),
          ctr.clone().add(ax).add(az),
          ctr.clone().sub(ax).add(az),
        ];
        const uvs = [
          [0, 0],
          [1, 0],
          [1, 1],
          [0, 1],
        ];
        for (const o of [0, 1, 2, 0, 2, 3]) leaves.push(v[o], lc, w, ph, uvs[o][0], uvs[o][1]);
      }
      footprints.push({ x, z, r: 0.08 });
    }
  }

  const toonV = (key: string, sway: boolean) => {
    const m = new THREE.MeshToonMaterial({ vertexColors: true, gradientMap: toonRamp() });
    if (sway) addSway(m, key);
    return m;
  };
  const add = (geo: THREE.BufferGeometry, mat: THREE.Material, name: string, depth?: THREE.Material) => {
    const m = new THREE.Mesh(geo, mat);
    m.name = name;
    m.castShadow = true;
    m.receiveShadow = true;
    if (depth) m.customDepthMaterial = depth;
    group.add(m);
    return m;
  };
  add(shrubs.geometry(), toonV('shrubs', false), 'pine-branches');
  const smooth = mergeGeometries(smoothParts.map((g) => g.toNonIndexed()), false);
  if (smooth) add(smooth, toonV('shrubs-smooth', false), 'shrubs');
  if (iris.pos.length) add(iris.geometry(), Object.assign(toonV('iris', true), { side: THREE.DoubleSide }), 'iris', swayDepthMaterial('iris'));
  if (culms.pos.length) add(culms.geometry(), toonV('culms', true), 'bamboo', swayDepthMaterial('culms'));
  if (leaves.pos.length) {
    const tex = bambooLeafTexture();
    const lm = new THREE.MeshLambertMaterial({ vertexColors: true, map: tex, alphaTest: 0.45, side: THREE.DoubleSide, alphaToCoverage: true });
    addSway(lm, 'bamboo-leaves');
    add(leaves.geometry(), lm, 'bamboo-leaves', swayDepthMaterial('bamboo-leaves', tex, 0.45));
  }
  return { group, footprints };
}
