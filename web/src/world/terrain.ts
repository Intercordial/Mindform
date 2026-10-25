import * as THREE from 'three';
import { toonRamp } from './materials';
import {
  BOARD,
  BRIDGE,
  CHERRY,
  CORRIDOR,
  ENGAWA,
  GROUND_Y,
  HOUSE,
  LANTERNS,
  PATHS,
  PAVILION,
  POND_BOX,
  STEPS,
  WATER_Y,
  bridgeLocal,
  inBoard,
  pathDistance,
  pondSdf,
} from './plan';
import { rng } from './textures';

// ---- noise -------------------------------------------------------------------------

function hash3(x: number, y: number, z: number): number {
  let h = (x * 374761393 + y * 668265263 + z * 1274126177) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}

/** Smooth 3D value noise in [0, 1]. */
export function noise3(x: number, y: number, z: number): number {
  const xi = Math.floor(x);
  const yi = Math.floor(y);
  const zi = Math.floor(z);
  const xf = x - xi;
  const yf = y - yi;
  const zf = z - zi;
  const u = xf * xf * (3 - 2 * xf);
  const v = yf * yf * (3 - 2 * yf);
  const w = zf * zf * (3 - 2 * zf);
  const l = THREE.MathUtils.lerp;
  const a = l(hash3(xi, yi, zi), hash3(xi + 1, yi, zi), u);
  const b = l(hash3(xi, yi + 1, zi), hash3(xi + 1, yi + 1, zi), u);
  const c = l(hash3(xi, yi, zi + 1), hash3(xi + 1, yi, zi + 1), u);
  const d = l(hash3(xi, yi + 1, zi + 1), hash3(xi + 1, yi + 1, zi + 1), u);
  return l(l(a, b, v), l(c, d, v), w);
}

const smooth = (a: number, b: number, x: number) => {
  const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};
const gauss = (x: number, z: number, cx: number, cz: number, r: number) => Math.exp(-((x - cx) ** 2 + (z - cz) ** 2) / (r * r));

/** Small hills (tsukiyama) that frame the garden. */
const MOUNDS = [
  { x: -5.4, z: -11.5, r: 1.5, h: 0.42 },
  { x: -5.6, z: -3.6, r: 1.2, h: 0.22 },
  { x: 2.4, z: -12.1, r: 1.1, h: 0.2 },
];

/** Ground height (garden board surface) at (x, z). */
export function groundHeight(x: number, z: number): number {
  let h = GROUND_Y;
  for (const m of MOUNDS) h += m.h * gauss(x, z, m.x, m.z, m.r);
  h += (noise3(x * 0.9, 0, z * 0.9) - 0.5) * 0.04;
  const sd = pondSdf(x, z);
  if (sd < 0.4) {
    const bank = WATER_Y - 0.025;
    if (sd >= 0) h = THREE.MathUtils.lerp(bank, h, smooth(0, 0.4, sd));
    else h = bank - smooth(0, 1.0, -sd) * 0.42;
  }
  return h;
}

// ---- colours ------------------------------------------------------------------------

const C = {
  grass: new THREE.Color('#87a95f'),
  grassLight: new THREE.Color('#a2bc75'),
  grassDark: new THREE.Color('#68894d'),
  moss: new THREE.Color('#557f43'),
  gravel: new THREE.Color('#d9d0b8'),
  greyGravel: new THREE.Color('#b9b4a8'),
  bank: new THREE.Color('#7b8250'),
  mud: new THREE.Color('#556046'),
  bottom: new THREE.Color('#3f5648'),
  deep: new THREE.Color('#2a3f3d'),
  petals: new THREE.Color('#efc9d4'),
};

function groundColour(x: number, z: number, h: number, out: THREE.Color): THREE.Color {
  const n1 = noise3(x * 0.55, 3.1, z * 0.55);
  const n2 = noise3(x * 2.1, 7.7, z * 2.1);
  out.copy(C.grass).lerp(C.grassLight, smooth(0.55, 0.8, n1) * 0.7).lerp(C.grassDark, smooth(0.5, 0.25, n1) * 0.6);
  out.lerp(C.moss, smooth(0.62, 0.85, n2) * 0.35);
  // moss in the damp, shady places: around the tree, the house and the mounds' feet
  const dTree = Math.hypot(x - CHERRY.x, z - CHERRY.z);
  out.lerp(C.moss, smooth(1.6, 0.3, dTree) * 0.6);
  out.lerp(C.petals, smooth(CHERRY.radius * 0.95, 0.4, dTree) * 0.22);
  // gravel strip under the eaves (amadare) and the path beds
  if (z > ENGAWA.z0 - 0.45 && z < ENGAWA.z0 + 0.1) out.lerp(C.greyGravel, 0.85);
  const dp = pathDistance(x, z);
  out.lerp(C.gravel, smooth(0.42, 0.22, dp) * 0.8);
  // pond banks and bed
  const sd = pondSdf(x, z);
  if (sd < 0.5) {
    out.lerp(C.bank, smooth(0.5, 0.15, sd));
    out.lerp(C.mud, smooth(0.15, -0.05, sd));
    if (sd < 0) out.copy(C.bottom).lerp(C.deep, smooth(0, 0.9, -sd));
  }
  // slightly lighter on the hill tops
  out.offsetHSL(0, 0, (h - GROUND_Y) * 0.12);
  return out;
}

// ---- ground mesh ----------------------------------------------------------------------

function underHouse(x: number, z: number): boolean {
  return x > HOUSE.x0 + 0.02 && x < HOUSE.x1 && z > HOUSE.z0 + 0.02;
}

export interface Terrain {
  group: THREE.Group;
  /** Soil cross-section and ground share this material list for daylight tweaks. */
  groundMaterial: THREE.MeshToonMaterial;
}

export function buildTerrain(): Terrain {
  const group = new THREE.Group();
  group.name = 'terrain';
  const step = 0.1;
  const nx = Math.round((BOARD.x1 - BOARD.x0) / step) + 1;
  const nz = Math.round((BOARD.z1 - BOARD.z0) / step) + 1;
  const pos = new Float32Array(nx * nz * 3);
  const col = new Float32Array(nx * nz * 3);
  const c = new THREE.Color();
  for (let j = 0; j < nz; j++) {
    for (let i = 0; i < nx; i++) {
      const x = Math.min(BOARD.x0 + i * step, BOARD.x1);
      const z = Math.min(BOARD.z0 + j * step, BOARD.z1);
      const h = groundHeight(x, z);
      const k = (j * nx + i) * 3;
      pos[k] = x;
      pos[k + 1] = h;
      pos[k + 2] = z;
      groundColour(x, z, h, c);
      col[k] = c.r;
      col[k + 1] = c.g;
      col[k + 2] = c.b;
    }
  }
  const idx: number[] = [];
  for (let j = 0; j < nz - 1; j++) {
    for (let i = 0; i < nx - 1; i++) {
      const x = BOARD.x0 + (i + 0.5) * step;
      const z = BOARD.z0 + (j + 0.5) * step;
      if (!inBoard(x, z) || underHouse(x, z)) continue;
      const a = j * nx + i;
      const b = a + 1;
      const d = a + nx;
      const e = d + 1;
      idx.push(a, d, b, b, d, e);
    }
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3));
  // world-space UVs for the fine grass texture (one tile per 1.5 m)
  const uvs = new Float32Array(nx * nz * 2);
  for (let i = 0; i < nx * nz; i++) {
    uvs[i * 2] = pos[i * 3] / 1.5;
    uvs[i * 2 + 1] = pos[i * 3 + 2] / 1.5;
  }
  geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
  geo.setIndex(idx);
  geo.computeVertexNormals();
  const groundMaterial = new THREE.MeshToonMaterial({ vertexColors: true, gradientMap: toonRamp(), map: grassTexture() });
  groundMaterial.name = 'garden-ground';
  const ground = new THREE.Mesh(geo, groundMaterial);
  ground.receiveShadow = true;
  ground.name = 'garden-ground';
  group.add(ground);

  group.add(buildSkirt());
  group.add(buildStones());
  return { group, groundMaterial };
}

/** Fine lawn and moss detail (multiplied with the vertex colours). */
function grassTexture(): THREE.CanvasTexture {
  const S = 256;
  const c = document.createElement('canvas');
  c.width = c.height = S;
  const g = c.getContext('2d')!;
  g.fillStyle = '#e9ede4';
  g.fillRect(0, 0, S, S);
  const r = rng(61);
  for (let i = 0; i < 2600; i++) {
    const x = r() * S;
    const y = r() * S;
    const l = r();
    g.strokeStyle = l > 0.55 ? `rgba(255,255,240,${0.25 + r() * 0.3})` : `rgba(60,80,40,${0.1 + r() * 0.16})`;
    g.lineWidth = 1 + r();
    g.beginPath();
    g.moveTo(x, y);
    g.lineTo(x + (r() - 0.5) * 3, y - 2 - r() * 4);
    g.stroke();
  }
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.anisotropy = 8;
  return t;
}

/** Soil cross-section around the board (the diorama's cut edges). */
function buildSkirt(): THREE.Mesh {
  const bottom = -1.3;
  // outline, counter-clockwise seen from above (outward normals)
  const outline: [number, number][] = [
    [BOARD.x0, BOARD.z1],
    [BOARD.x1, BOARD.z1],
    [BOARD.x1, BOARD.z0],
    [BOARD.x0, BOARD.z0],
  ];
  const pos: number[] = [];
  const uv: number[] = [];
  const nor: number[] = [];
  let u = 0;
  for (let s = 0; s < outline.length; s++) {
    const [ax, az] = outline[s];
    const [bx, bz] = outline[(s + 1) % outline.length];
    const len = Math.hypot(bx - ax, bz - az);
    const n = Math.max(1, Math.round(len / 0.1));
    // outward normal of this edge
    const ex = (bx - ax) / len;
    const ez = (bz - az) / len;
    const onx = ez;
    const onz = -ex;
    for (let k = 0; k < n; k++) {
      const t0 = k / n;
      const t1 = (k + 1) / n;
      const x0 = ax + (bx - ax) * t0;
      const z0 = az + (bz - az) * t0;
      const x1 = ax + (bx - ax) * t1;
      const z1 = az + (bz - az) * t1;
      const top = (x: number, z: number) => (underHouse(x - onx * 0.05, z - onz * 0.05) || (z >= HOUSE.z0 - 0.01 && x > HOUSE.x0 - 0.01 && x < HOUSE.x1 + 0.01) ? -0.18 : groundHeight(x, z));
      const y0 = top(x0, z0);
      const y1 = top(x1, z1);
      const u0 = u + len * t0;
      const u1 = u + len * t1;
      pos.push(x0, y0, z0, x0, bottom, z0, x1, y1, z1, x1, y1, z1, x0, bottom, z0, x1, bottom, z1);
      uv.push(u0, 0, u0, bottom - y0, u1, 0, u1, 0, u0, bottom - y0, u1, bottom - y1);
      for (let q = 0; q < 6; q++) nor.push(onx, 0, onz);
    }
    u += len;
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('normal', new THREE.Float32BufferAttribute(nor, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  const mat = new THREE.MeshToonMaterial({ map: soilTexture(), gradientMap: toonRamp() });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.name = 'garden-skirt';
  mesh.receiveShadow = true;
  return mesh;
}

/** Soil strata: u = metres along the edge, v = depth below the surface (0 at the grass line). */
function soilTexture(): THREE.CanvasTexture {
  const W = 256;
  const H = 512;
  const cv = document.createElement('canvas');
  cv.width = W;
  cv.height = H;
  const g = cv.getContext('2d')!;
  const grad = g.createLinearGradient(0, 0, 0, H);
  grad.addColorStop(0, '#6f9e4c');
  grad.addColorStop(0.035, '#5c8a45');
  grad.addColorStop(0.05, '#6b4a35');
  grad.addColorStop(0.32, '#7a573e');
  grad.addColorStop(0.36, '#94704f');
  grad.addColorStop(0.62, '#8a6a4c');
  grad.addColorStop(0.66, '#a07f5d');
  grad.addColorStop(1, '#8c6d50');
  g.fillStyle = grad;
  g.fillRect(0, 0, W, H);
  const r = rng(5);
  for (let i = 0; i < 160; i++) {
    const y = H * (0.08 + r() * 0.9);
    g.fillStyle = `rgba(${r() > 0.5 ? '60,40,30' : '200,180,150'},${0.18 + r() * 0.2})`;
    g.beginPath();
    g.ellipse(r() * W, y, 2 + r() * 7, 1.5 + r() * 4, 0, 0, Math.PI * 2);
    g.fill();
  }
  const t = new THREE.CanvasTexture(cv);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = THREE.RepeatWrapping;
  t.wrapT = THREE.ClampToEdgeWrapping;
  // uv.y is the depth (0 .. -1.3): map it onto canvas rows top .. bottom (flipY: v=1 is the top row)
  t.repeat.set(0.5, 1 / 1.3);
  t.offset.set(0, 1);
  return t;
}

// ---- rocks and stepping stones ----------------------------------------------------------

const ROCK = [new THREE.Color('#9d988e'), new THREE.Color('#8a877f'), new THREE.Color('#aaa59a'), new THREE.Color('#7f7b74')];
const ROCK_MOSS = new THREE.Color('#6a8a48');

class RockBuilder {
  pos: number[] = [];
  col: number[] = [];
  private readonly base = new THREE.IcosahedronGeometry(1, 1);
  private readonly r = rng(901);

  /** A rounded, faceted rock: (x, z) on the ground, size, squash, yaw; `sink` buries its foot. */
  rock(x: number, y: number, z: number, size: number, sy: number, yaw: number, moss = 0.5, sink = 0.35): void {
    const r = this.r;
    const p = this.base.attributes.position;
    const tint = ROCK[Math.floor(r() * ROCK.length)];
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    const seed = r() * 100;
    const sx = 1 + (r() - 0.5) * 0.5;
    const sz = 1 + (r() - 0.5) * 0.5;
    const v = new THREE.Vector3();
    const tri: THREE.Vector3[] = [new THREE.Vector3(), new THREE.Vector3(), new THREE.Vector3()];
    const c = new THREE.Color();
    for (let i = 0; i < p.count; i += 3) {
      for (let k = 0; k < 3; k++) {
        v.fromBufferAttribute(p, i + k);
        const d = 0.78 + noise3(v.x * 1.6 + seed, v.y * 1.6, v.z * 1.6) * 0.42;
        v.multiplyScalar(d);
        v.y = v.y > 0 ? v.y : v.y * 0.6;
        const lx = v.x * size * sx;
        const lz = v.z * size * sz;
        tri[k].set(x + lx * cs - lz * sn, y + (v.y - sink) * size * sy, z + lx * sn + lz * cs);
      }
      // facet colour: moss on top, darker underneath
      const n = new THREE.Vector3().subVectors(tri[1], tri[0]).cross(new THREE.Vector3().subVectors(tri[2], tri[0])).normalize();
      c.copy(tint).multiplyScalar(0.92 + r() * 0.16);
      if (n.y > 0.55) c.lerp(ROCK_MOSS, moss * smooth(0.55, 0.95, n.y) * (0.6 + r() * 0.4));
      if (n.y < -0.2) c.multiplyScalar(0.7);
      for (let k = 0; k < 3; k++) {
        this.pos.push(tri[k].x, tri[k].y, tri[k].z);
        this.col.push(c.r, c.g, c.b);
      }
    }
  }

  /** A flat stepping stone. */
  slab(x: number, z: number, w: number, d: number, yaw: number, top: number): void {
    const r = this.r;
    const seg = 9;
    const tint = new THREE.Color('#b3ab9c').multiplyScalar(0.9 + r() * 0.15);
    const side = tint.clone().multiplyScalar(0.78);
    const cs = Math.cos(yaw);
    const sn = Math.sin(yaw);
    const ring: [number, number][] = [];
    for (let i = 0; i < seg; i++) {
      const a = (i / seg) * Math.PI * 2;
      const rr = 0.85 + noise3(Math.cos(a) * 2 + x, Math.sin(a) * 2 + z, 3) * 0.3;
      const lx = Math.cos(a) * w * rr;
      const lz = Math.sin(a) * d * rr;
      ring.push([x + lx * cs - lz * sn, z + lx * sn + lz * cs]);
    }
    const bottom = top - 0.1;
    for (let i = 0; i < seg; i++) {
      const [ax, az] = ring[i];
      const [bx, bz] = ring[(i + 1) % seg];
      this.pos.push(x, top + 0.008, z, bx, top, bz, ax, top, az);
      for (let k = 0; k < 3; k++) this.col.push(tint.r, tint.g, tint.b);
      this.pos.push(ax, top, az, bx, top, bz, ax, bottom, az, ax, bottom, az, bx, top, bz, bx, bottom, bz);
      for (let k = 0; k < 6; k++) this.col.push(side.r, side.g, side.b);
    }
  }

  mesh(): THREE.Mesh {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(this.pos, 3));
    geo.setAttribute('color', new THREE.Float32BufferAttribute(this.col, 3));
    geo.computeVertexNormals();
    const mat = new THREE.MeshToonMaterial({ vertexColors: true, gradientMap: toonRamp() });
    const m = new THREE.Mesh(geo, mat);
    m.castShadow = true;
    m.receiveShadow = true;
    m.name = 'garden-rocks';
    return m;
  }
}

function buildStones(): THREE.Mesh {
  const b = new RockBuilder();
  const r = rng(321);
  // shore rocks: a loose ring with gaps (beaches by the pond zone and at the bridge ends)
  const placed: [number, number][] = [];
  const clear = (x: number, z: number) => {
    const bl = bridgeLocal(x, z);
    if (Math.abs(bl.t) < BRIDGE.width / 2 + 0.35 && Math.abs(bl.s) < BRIDGE.length / 2 + 0.3) return false;
    if (Math.hypot(x - -0.55, z - -7.25) < 0.75) return false; // feeding beach
    for (const l of LANTERNS) if (Math.hypot(x - l.x, z - l.z) < 0.45) return false;
    return true;
  };
  for (let tries = 0; tries < 4000 && placed.length < 46; tries++) {
    const x = POND_BOX.x0 + r() * (POND_BOX.x1 - POND_BOX.x0);
    const z = POND_BOX.z0 + r() * (POND_BOX.z1 - POND_BOX.z0);
    const sd = pondSdf(x, z);
    if (Math.abs(sd - 0.04) > 0.07 || !clear(x, z)) continue;
    if (placed.some(([px, pz]) => Math.hypot(px - x, pz - z) < 0.42)) continue;
    placed.push([x, z]);
    const size = 0.13 + r() * 0.17;
    b.rock(x, groundHeight(x, z) + 0.02, z, size, 0.6 + r() * 0.3, r() * 6, 0.55);
  }
  // accent groups (ishigumi)
  const accents: [number, number, number, number][] = [
    [2.75, -5.65, 0.42, 0.8],
    [3.15, -5.95, 0.24, 0.7],
    [-4.95, -10.25, 0.5, 0.9],
    [-5.5, -9.65, 0.3, 0.75],
    [-4.45, -10.75, 0.26, 0.7],
    [1.85, -11.2, 0.3, 0.7],
    [-5.6, -4.75, 0.34, 0.8],
    [0.95, -7.35, 0.36, 0.55], // the flat rock under the snow-viewing lantern
    [-2.95, -5.0, 0.22, 0.7],
    [2.3, -8.2, 0.2, 0.65],
  ];
  for (const [x, z, s, sy] of accents) b.rock(x, groundHeight(x, z), z, s, sy, r() * 6, 0.75, 0.25);
  // lantern foundations
  for (const l of LANTERNS) if (l.kind !== 'yukimi') b.slab(l.x, l.z, 0.36, 0.32, l.yaw, groundHeight(l.x, l.z) + 0.05);
  // stepping stones
  for (const path of PATHS) {
    for (let i = 0; i < path.length - 1; i++) {
      const [ax, az] = path[i];
      const [bx, bz] = path[i + 1];
      const len = Math.hypot(bx - ax, bz - az);
      const n = Math.max(1, Math.round(len / 0.58));
      for (let k = i === 0 ? 0 : 1; k <= n; k++) {
        const t = k / n;
        const x = ax + (bx - ax) * t + (r() - 0.5) * 0.08;
        const z = az + (bz - az) * t + (r() - 0.5) * 0.08;
        if (pondSdf(x, z) < 0.15) continue;
        b.slab(x, z, 0.2 + r() * 0.06, 0.17 + r() * 0.05, r() * 3, groundHeight(x, z) + 0.035);
      }
    }
  }
  // the shoe stone (kutsunugi-ishi) and a step at the engawa
  const sx = (STEPS.x0 + STEPS.x1) / 2;
  b.slab(sx, -4.2, 0.55, 0.3, 0.05, -0.2);
  b.slab(sx + 0.1, -4.62, 0.36, 0.22, 0.3, GROUND_Y + 0.07);
  // a step up into the corridor
  b.slab(CORRIDOR.x0 - 0.28, -7.15, 0.22, 0.34, 0, -0.22);
  // foundation stones under the corridor and pavilion posts
  for (let z = CORRIDOR.z1 - 0.1; z >= CORRIDOR.z0; z -= 1.45) {
    for (const x of [CORRIDOR.x0 + 0.05, CORRIDOR.x1 - 0.05]) b.slab(x, z, 0.13, 0.13, 0.4, GROUND_Y + 0.05);
  }
  for (const [x, z] of [[PAVILION.x0 + 0.1, PAVILION.z0 + 0.1], [PAVILION.x1 - 0.1, PAVILION.z0 + 0.1], [PAVILION.x0 + 0.1, PAVILION.z1], [PAVILION.x1 - 0.1, PAVILION.z1]]) {
    b.slab(x, z, 0.15, 0.15, 0.3, GROUND_Y + 0.05);
  }
  return b.mesh();
}
