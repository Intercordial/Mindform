import * as THREE from 'three';
import { Kit, mergeStatic } from './kit';
import { toon, toonRamp } from './materials';
import { BRIDGE, CORRIDOR, CORRIDOR_GAP, DOOR, ENGAWA, GROUND_Y, HOUSE, PAVILION, bridgeDeckY } from './plan';
import { rng } from './textures';

/**
 * The Japanese parts of the house: the exterior skin of the studio, the
 * engawa with its eave, the covered corridor (回廊) and pavilion, the main
 * roof (shown only from the garden: the studio view is a cut-away), and the
 * vermilion arched bridge.
 */

export const WOOD = {
  post: '#5b3e2c',
  beam: '#4e3426',
  deck: '#b38c63',
  deckDark: '#a17c55',
  koshi: '#4a3326',
  plaster: '#f2ede3',
  base: '#9d988f',
  vermilion: '#c84a33',
  brass: '#c9a659',
};

let tileTex: THREE.CanvasTexture | null = null;
/** Kawara roof tiles: rounded channels down the slope (v) and courses across it (u = along the eave). */
function tileTexture(): THREE.CanvasTexture {
  if (tileTex) return tileTex;
  const S = 256;
  const c = document.createElement('canvas');
  c.width = c.height = S;
  const g = c.getContext('2d')!;
  const ch = S / 4; // 4 channels per metre along the eave
  for (let i = 0; i < 4; i++) {
    const grad = g.createLinearGradient(i * ch, 0, (i + 1) * ch, 0);
    grad.addColorStop(0, '#4c525d');
    grad.addColorStop(0.18, '#7d8592');
    grad.addColorStop(0.42, '#99a1ad');
    grad.addColorStop(0.7, '#6c7380');
    grad.addColorStop(1, '#474c56');
    g.fillStyle = grad;
    g.fillRect(i * ch, 0, ch, S);
  }
  // courses: a shadow under each row of tiles
  for (let j = 0; j < 4; j++) {
    const y = j * (S / 4);
    const grad = g.createLinearGradient(0, y, 0, y + 14);
    grad.addColorStop(0, 'rgba(30,32,40,0.55)');
    grad.addColorStop(1, 'rgba(30,32,40,0)');
    g.fillStyle = grad;
    g.fillRect(0, y, S, 14);
    g.fillStyle = 'rgba(255,255,255,0.12)';
    g.fillRect(0, y + S / 4 - 3, S, 2);
  }
  tileTex = new THREE.CanvasTexture(c);
  tileTex.colorSpace = THREE.SRGBColorSpace;
  tileTex.wrapS = tileTex.wrapT = THREE.RepeatWrapping;
  tileTex.anisotropy = 8;
  return tileTex;
}

let plankTex: THREE.CanvasTexture | null = null;
/** Weathered hinoki boards (u along the boards). */
function plankTexture(): THREE.CanvasTexture {
  if (plankTex) return plankTex;
  const c = document.createElement('canvas');
  c.width = 512;
  c.height = 128;
  const g = c.getContext('2d')!;
  const r = rng(12);
  const rows = 8;
  for (let i = 0; i < rows; i++) {
    const l = 47 + r() * 7;
    g.fillStyle = `hsl(${28 + r() * 5}, ${34 + r() * 8}%, ${l}%)`;
    g.fillRect(0, (i * 128) / rows, 512, 128 / rows);
    g.globalAlpha = 0.1;
    for (let k = 0; k < 6; k++) {
      g.fillStyle = r() > 0.5 ? '#5a3a22' : '#ffffff';
      g.fillRect(0, (i * 128) / rows + r() * (128 / rows), 512, 1);
    }
    g.globalAlpha = 1;
    g.fillStyle = 'rgba(50,30,20,0.45)';
    g.fillRect(0, (i * 128) / rows, 512, 1.5);
  }
  plankTex = new THREE.CanvasTexture(c);
  plankTex.colorSpace = THREE.SRGBColorSpace;
  plankTex.wrapS = plankTex.wrapT = THREE.RepeatWrapping;
  plankTex.anisotropy = 8;
  return plankTex;
}

/** Tile material; `fade` gives it its own transparent instance for the roof that fades in and out. */
function tileMaterial(fade: boolean): THREE.MeshToonMaterial {
  const m = new THREE.MeshToonMaterial({ map: tileTexture(), gradientMap: toonRamp(), color: '#ffffff' });
  m.name = fade ? 'roof-tiles-fade' : 'roof-tiles';
  if (fade) {
    m.transparent = true;
    m.userData.fade = true;
  }
  return m;
}

/** Quad roof face (p0-p1 eave, p3-p2 top) with tile UVs: u along the eave, v up the slope (1 unit = 1 m). */
function roofFace(pts: THREE.Vector3[], mat: THREE.Material): THREE.Mesh {
  const [p0, p1] = pts;
  const eave = new THREE.Vector3().subVectors(p1, p0).normalize();
  const pos: number[] = [];
  const uv: number[] = [];
  const project = (p: THREE.Vector3) => {
    const d = new THREE.Vector3().subVectors(p, p0);
    const u = d.dot(eave);
    const v = d.sub(eave.clone().multiplyScalar(u)).length();
    return [u, v];
  };
  const tris = pts.length === 4 ? [0, 1, 2, 0, 2, 3] : [0, 1, 2];
  for (const i of tris) {
    pos.push(pts[i].x, pts[i].y, pts[i].z);
    const [u, v] = project(pts[i]);
    uv.push(u, v);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.computeVertexNormals();
  // make sure the face points up
  const n = geo.attributes.normal;
  if (n.getY(0) < 0) {
    geo.index = null;
    const p = geo.attributes.position.array as Float32Array;
    const t = geo.attributes.uv.array as Float32Array;
    for (let i = 0; i < p.length; i += 9) {
      for (let k = 0; k < 3; k++) [p[i + 3 + k], p[i + 6 + k]] = [p[i + 6 + k], p[i + 3 + k]];
    }
    for (let i = 0; i < t.length; i += 6) for (let k = 0; k < 2; k++) [t[i + 2 + k], t[i + 4 + k]] = [t[i + 4 + k], t[i + 2 + k]];
    geo.computeVertexNormals();
  }
  const m = new THREE.Mesh(geo, mat);
  m.castShadow = true;
  m.receiveShadow = true;
  return m;
}

const V = (x: number, y: number, z: number) => new THREE.Vector3(x, y, z);

export interface Architecture {
  group: THREE.Group;
  /** Parts that only show from the garden (main roof and the engawa eave): fade/lift with `setRoofVisible`. */
  roof: THREE.Group;
  setRoof(k: number): void;
  /** Where the wind chime hangs (under the engawa eave). */
  chimeAnchor: THREE.Vector3;
  /** Koto stand in the pavilion (for the instrument zone). */
  kotoAt: THREE.Vector3;
}

export function buildArchitecture(): Architecture {
  const group = new THREE.Group();
  group.name = 'architecture';
  const k = new Kit();
  const post = toon(WOOD.post);
  const beam = toon(WOOD.beam);
  const plaster = toon(WOOD.plaster);
  const koshi = toon(WOOD.koshi);
  const base = toon(WOOD.base);
  const deckMat = new THREE.MeshToonMaterial({ map: plankTexture(), gradientMap: toonRamp() });
  deckMat.name = 'deck';
  deckMat.userData.worldUV = 1.2;

  // ---- house exterior skin (back and left walls) -----------------------------------
  const backZ = HOUSE.z0 - 0.012;
  const leftX = HOUSE.x0 - 0.012;
  const doorL = DOOR.x - DOOR.w / 2 - 0.07;
  const doorR = DOOR.x + DOOR.w / 2 + 0.07;
  // foundation band down to the garden
  k.box(HOUSE.x1 - HOUSE.x0 + 0.04, -0.18 - GROUND_Y + 0.02, 0.05, base, (HOUSE.x0 + HOUSE.x1) / 2, GROUND_Y - 0.02, backZ - 0.01, { cast: false });
  // sill, lower boards, plaster, beams: back wall (around the door), left wall
  const backRuns: [number, number][] = [
    [HOUSE.x0, doorL],
    [doorR, HOUSE.x1],
  ];
  for (const [x0, x1] of backRuns) {
    const cx = (x0 + x1) / 2;
    const w = x1 - x0;
    k.box(w, 0.86, 0.03, koshi, cx, -0.16, backZ, { cast: false });
    k.box(w, HOUSE.wallH - 0.7, 0.025, plaster, cx, 0.7, backZ + 0.004, { cast: false });
    for (let x = x0 + 0.17; x < x1 - 0.05; x += 0.17) k.box(0.02, 0.84, 0.012, beam, x, -0.15, backZ - 0.02, { cast: false });
  }
  k.box(doorR - doorL, HOUSE.wallH - DOOR.h - 0.08, 0.025, plaster, DOOR.x, DOOR.h + 0.08, backZ + 0.004, { cast: false });
  k.box(HOUSE.x1 - HOUSE.x0 + 0.06, 0.06, 0.05, beam, (HOUSE.x0 + HOUSE.x1) / 2, 0.68, backZ - 0.012, { cast: false });
  k.box(HOUSE.x1 - HOUSE.x0 + 0.06, 0.12, 0.06, beam, (HOUSE.x0 + HOUSE.x1) / 2, DOOR.h + 0.03, backZ - 0.016);
  k.box(HOUSE.x1 - HOUSE.x0 + 0.06, 0.13, 0.07, beam, (HOUSE.x0 + HOUSE.x1) / 2, HOUSE.wallH - 0.13, backZ - 0.018);
  for (const x of [HOUSE.x0 + 0.06, doorL - 0.02, doorR + 0.02, HOUSE.x1 - 0.06, -2.2, 1.85]) k.box(0.13, HOUSE.wallH + 0.18, 0.06, post, x, -0.18, backZ - 0.02);
  // left wall
  const lz = (HOUSE.z0 + HOUSE.z1) / 2;
  const lw = HOUSE.z1 - HOUSE.z0;
  k.box(0.03, 0.86, lw, koshi, leftX, -0.16, lz, { cast: false });
  k.box(0.025, HOUSE.wallH - 0.7, lw, plaster, leftX + 0.004, 0.7, lz, { cast: false });
  for (let z = HOUSE.z0 + 0.17; z < HOUSE.z1 - 0.05; z += 0.17) k.box(0.012, 0.84, 0.02, beam, leftX - 0.02, -0.15, z, { cast: false });
  k.box(0.05, 0.06, lw + 0.06, beam, leftX - 0.012, 0.68, lz, { cast: false });
  k.box(0.06, 0.12, lw + 0.06, beam, leftX - 0.016, DOOR.h + 0.03, lz);
  k.box(0.07, 0.13, lw + 0.06, beam, leftX - 0.018, HOUSE.wallH - 0.13, lz);
  for (const z of [HOUSE.z0 + 0.06, -0.85, 0.95, HOUSE.z1 - 0.06]) k.box(0.06, HOUSE.wallH + 0.18, 0.13, post, leftX - 0.02, -0.18, z);
  // a small barred window (renji-mado) high on the left wall, for interest
  k.box(0.04, 0.5, 0.9, beam, leftX - 0.03, 1.35, -0.05);
  k.box(0.03, 0.42, 0.82, toon('#3c2f2a'), leftX - 0.035, 1.39, -0.05, { cast: false });
  for (let i = 0; i < 7; i++) k.box(0.03, 0.42, 0.025, toon('#c9b48f'), leftX - 0.055, 1.39, -0.4 + i * 0.117, { cast: false });

  // ---- engawa ------------------------------------------------------------------------
  const eLen = ENGAWA.x1 - ENGAWA.x0;
  const ecx = (ENGAWA.x0 + ENGAWA.x1) / 2;
  const edep = ENGAWA.z1 - ENGAWA.z0;
  k.box(eLen, 0.05, edep, deckMat, ecx, -0.05, (ENGAWA.z0 + ENGAWA.z1) / 2);
  k.box(eLen, 0.12, 0.12, beam, ecx, -0.12, ENGAWA.z0 + 0.06); // edge beam (en-kamachi)
  k.box(0.12, 0.12, edep, beam, ENGAWA.x0 + 0.06, -0.12, (ENGAWA.z0 + ENGAWA.z1) / 2);
  // under-floor posts on stones, and a dark void so the gap under the deck reads as shade
  k.box(eLen - 0.1, -0.12 - GROUND_Y, edep - 0.2, toon('#2f2622'), ecx, GROUND_Y, (ENGAWA.z0 + ENGAWA.z1) / 2 + 0.08, { cast: false });
  for (let x = ENGAWA.x0 + 0.1; x <= ENGAWA.x1; x += 1.43) k.box(0.09, -0.12 - GROUND_Y - 0.05, 0.09, post, x, GROUND_Y + 0.05, ENGAWA.z0 + 0.08);
  // eave posts and beam
  const eavePostX = [ENGAWA.x0 + 0.08, -1.15, 0.65, 2.75];
  const eaveTop = 2.38;
  for (const x of eavePostX) k.box(0.11, eaveTop, 0.11, post, x, 0, ENGAWA.z0 + 0.07);
  k.box(CORRIDOR.x0 - ENGAWA.x0 + 0.2, 0.13, 0.13, beam, (ENGAWA.x0 + CORRIDOR.x0) / 2, eaveTop, ENGAWA.z0 + 0.07);
  // tie beams back to the wall
  for (const x of eavePostX) k.box(0.08, 0.1, edep, beam, x, eaveTop - 0.02, (ENGAWA.z0 + ENGAWA.z1) / 2);

  // ---- corridor (回廊) and pavilion --------------------------------------------------------
  const ccx = (CORRIDOR.x0 + CORRIDOR.x1) / 2;
  const clen = CORRIDOR.z1 - CORRIDOR.z0;
  const ccz = (CORRIDOR.z0 + CORRIDOR.z1) / 2;
  const cw = CORRIDOR.x1 - CORRIDOR.x0;
  k.box(cw, 0.05, clen + 0.02, deckMat, ccx, -0.05, ccz);
  for (const x of [CORRIDOR.x0 + 0.05, CORRIDOR.x1 - 0.05]) k.box(0.1, 0.12, clen, beam, x, -0.12, ccz);
  k.box(cw - 0.2, -0.12 - GROUND_Y, clen - 0.2, toon('#2f2622'), ccx, GROUND_Y, ccz, { cast: false });
  const postZ = [CORRIDOR.z1 - 0.08, -5.35, CORRIDOR_GAP.z1, CORRIDOR_GAP.z0, -8.65, CORRIDOR.z0 + 0.06];
  const cTop = 2.26;
  for (const z of postZ) {
    for (const x of [CORRIDOR.x0 + 0.06, CORRIDOR.x1 - 0.06]) {
      k.box(0.11, cTop - GROUND_Y - 0.05, 0.11, post, x, GROUND_Y + 0.05, z);
    }
    k.box(cw, 0.09, 0.08, beam, ccx, cTop - 0.2, z); // tie beam (nuki)
  }
  for (const x of [CORRIDOR.x0 + 0.06, CORRIDOR.x1 - 0.06]) k.box(0.13, 0.13, clen + 1.2, beam, x, cTop, ccz + 0.6);
  // railings: kasagi on top, a mid rail, short balusters
  const railMat = toon('#6a4a35');
  const rail = (x: number, z0: number, z1: number) => {
    const len = z1 - z0;
    k.box(0.07, 0.04, len, railMat, x, 0.55, (z0 + z1) / 2);
    k.box(0.04, 0.04, len, railMat, x, 0.26, (z0 + z1) / 2);
    for (let z = z0 + 0.22; z < z1 - 0.1; z += 0.44) k.box(0.035, 0.55, 0.035, railMat, x, 0, z);
  };
  rail(CORRIDOR.x1 - 0.06, CORRIDOR.z0, CORRIDOR.z1);
  rail(CORRIDOR.x0 + 0.06, CORRIDOR.z0, CORRIDOR_GAP.z0);
  rail(CORRIDOR.x0 + 0.06, CORRIDOR_GAP.z1, CORRIDOR.z1);

  // pavilion (azumaya) with a pyramid roof
  const pcx = (PAVILION.x0 + PAVILION.x1) / 2;
  const pcz = (PAVILION.z0 + PAVILION.z1) / 2;
  const pw = PAVILION.x1 - PAVILION.x0;
  const pd = PAVILION.z1 - PAVILION.z0;
  k.box(pw, 0.05, pd, deckMat, pcx, -0.05, pcz);
  k.box(pw, 0.12, 0.1, beam, pcx, -0.12, PAVILION.z0 + 0.05);
  for (const x of [PAVILION.x0 + 0.05, PAVILION.x1 - 0.05]) k.box(0.1, 0.12, pd, beam, x, -0.12, pcz);
  k.box(pw - 0.2, -0.12 - GROUND_Y, pd - 0.2, toon('#2f2622'), pcx, GROUND_Y, pcz, { cast: false });
  const pTop = 2.3;
  const corners: [number, number][] = [
    [PAVILION.x0 + 0.08, PAVILION.z0 + 0.08],
    [PAVILION.x1 - 0.08, PAVILION.z0 + 0.08],
    [PAVILION.x0 + 0.08, PAVILION.z1],
    [PAVILION.x1 - 0.08, PAVILION.z1],
  ];
  for (const [x, z] of corners) k.box(0.13, pTop - GROUND_Y - 0.05, 0.13, post, x, GROUND_Y + 0.05, z);
  k.box(pw, 0.13, 0.13, beam, pcx, pTop, PAVILION.z0 + 0.08);
  k.box(pw, 0.13, 0.13, beam, pcx, pTop, PAVILION.z1);
  k.box(0.13, 0.13, pd, beam, PAVILION.x0 + 0.08, pTop, pcz);
  k.box(0.13, 0.13, pd, beam, PAVILION.x1 - 0.08, pTop, pcz);
  // railings on three sides (open toward the corridor)
  {
    const z0 = PAVILION.z0 + 0.08;
    k.box(pw - 0.1, 0.04, 0.07, railMat, pcx, 0.55, z0);
    k.box(pw - 0.1, 0.04, 0.04, railMat, pcx, 0.26, z0);
    for (let x = PAVILION.x0 + 0.3; x < PAVILION.x1 - 0.2; x += 0.44) k.box(0.035, 0.55, 0.035, railMat, x, 0, z0);
    rail(PAVILION.x0 + 0.08, PAVILION.z0 + 0.1, PAVILION.z1 - 0.05);
    rail(PAVILION.x1 - 0.08, PAVILION.z0 + 0.1, PAVILION.z1 - 0.05);
  }
  const pavRoof = tileMaterial(false);
  {
    const o = 0.5;
    const y0 = pTop + 0.13;
    const apex = V(pcx, 3.3, pcz);
    const a = V(PAVILION.x0 - o, y0, PAVILION.z0 - o);
    const b = V(PAVILION.x1 + o, y0, PAVILION.z0 - o);
    const c = V(PAVILION.x1 + o, y0, PAVILION.z1 + o);
    const d = V(PAVILION.x0 - o, y0, PAVILION.z1 + o);
    for (const [p, q] of [[a, b], [b, c], [c, d], [d, a]] as const) k.add(roofFace([p, q, apex], pavRoof));
    for (const p of [a, b, c, d]) k.beam(p, apex, 0.11, 0.1, toon('#4b505a'));
    for (const [p, q] of [[a, b], [b, c], [c, d], [d, a]] as const) k.beam(p.clone().setY(y0 - 0.04), q.clone().setY(y0 - 0.04), 0.07, 0.1, beam);
    // finial (hōju)
    k.cyl(0.07, 0.11, 0.12, toon('#4b505a'), pcx, 3.22, pcz, { seg: 8 });
    k.sphere(0.085, toon(WOOD.brass), pcx, 3.42, pcz, { detail: 1, sy: 1.15 });
  }

  // corridor gable roof (ridge along z)
  const corRoof = tileMaterial(false);
  {
    const zA = HOUSE.z0 + 0.02;
    const zB = CORRIDOR.z0 - 0.25;
    const ridgeY = 2.92;
    const eaveY = cTop + 0.14;
    const xl = CORRIDOR.x0 - 0.42;
    const xr = CORRIDOR.x1 + 0.42;
    // faces: eave edge first so u runs along the eave (z) and v up the slope
    k.add(roofFace([V(xl, eaveY, zB), V(xl, eaveY, zA), V(ccx, ridgeY, zA), V(ccx, ridgeY, zB)], corRoof));
    k.add(roofFace([V(xr, eaveY, zA), V(xr, eaveY, zB), V(ccx, ridgeY, zB), V(ccx, ridgeY, zA)], corRoof));
    k.box(0.16, 0.12, zA - zB, toon('#4b505a'), ccx, ridgeY - 0.03, (zA + zB) / 2);
    k.box(0.07, 0.1, zA - zB, beam, xl, eaveY - 0.08, (zA + zB) / 2);
    k.box(0.07, 0.1, zA - zB, beam, xr, eaveY - 0.08, (zA + zB) / 2);
    // gable boards (hafu) at the house end
    k.beam(V(xl, eaveY - 0.02, zA + 0.01), V(ccx, ridgeY, zA + 0.01), 0.04, 0.16, beam);
    k.beam(V(xr, eaveY - 0.02, zA + 0.01), V(ccx, ridgeY, zA + 0.01), 0.04, 0.16, beam);
  }

  // ---- arched bridge ---------------------------------------------------------------------
  const bridge = new Kit();
  const red = toon(WOOD.vermilion);
  const bdeck = toon('#8c6a4c');
  const L = BRIDGE.length;
  const Wb = BRIDGE.width;
  const segs = 22;
  const local = (s: number, t: number, y: number) => V(t, y, s); // bridge-local frame, rotated below
  for (let i = 0; i < segs; i++) {
    const s0 = -L / 2 + (i / segs) * L;
    const s1 = -L / 2 + ((i + 1) / segs) * L;
    const a = local(s0, 0, bridgeDeckY(s0) - 0.03);
    const b = local(s1, 0, bridgeDeckY(s1) - 0.03);
    bridge.beam(a, b, Wb, 0.05, bdeck);
    for (const t of [-Wb / 2 - 0.02, Wb / 2 + 0.02]) {
      // girder and the top rail following the arch
      bridge.beam(local(s0, t, bridgeDeckY(s0) - 0.12), local(s1, t, bridgeDeckY(s1) - 0.12), 0.07, 0.16, red);
      bridge.beam(local(s0, t, bridgeDeckY(s0) + 0.58), local(s1, t, bridgeDeckY(s1) + 0.58), 0.07, 0.06, red);
      bridge.beam(local(s0, t, bridgeDeckY(s0) + 0.3), local(s1, t, bridgeDeckY(s1) + 0.3), 0.04, 0.035, red);
    }
  }
  for (let i = 0; i <= 6; i++) {
    const s = -L / 2 + 0.06 + (i / 6) * (L - 0.12);
    for (const t of [-Wb / 2 - 0.02, Wb / 2 + 0.02]) {
      const y = bridgeDeckY(s);
      bridge.box(0.07, 0.62, 0.07, red, t, y - 0.04, s);
      if (i === 0 || i === 6) {
        // giboshi finials on the end posts
        bridge.sphere(0.055, toon(WOOD.brass), t, y + 0.66, s, { detail: 1, sy: 0.9 });
        bridge.cyl(0.0, 0.03, 0.08, toon(WOOD.brass), t, y + 0.69, s, { seg: 8 });
      }
    }
  }
  // two stone piers in the water
  for (const s of [-L * 0.22, L * 0.22]) bridge.box(0.16, bridgeDeckY(s) - GROUND_Y + 0.3, Wb * 0.7, toon('#8e8a82'), 0, GROUND_Y - 0.35, s, { cast: false });
  const bg = bridge.group;
  bg.position.set(BRIDGE.x, 0, BRIDGE.z);
  bg.rotation.y = BRIDGE.yaw;
  k.group.add(bg);

  group.add(k.group);
  mergeStatic(k.group);

  // ---- main roof + engawa eave: only from the garden ----------------------------------------
  const roof = new THREE.Group();
  roof.name = 'house-roof';
  const rk = new Kit();
  const fadeTiles = tileMaterial(true);
  const fadeBeam = new THREE.MeshToonMaterial({ color: WOOD.beam, gradientMap: toonRamp(), transparent: true });
  fadeBeam.userData.fade = true;
  const fadeRidge = new THREE.MeshToonMaterial({ color: '#4b505a', gradientMap: toonRamp(), transparent: true });
  fadeRidge.userData.fade = true;
  // lit only by the warm bounce from below: a cool (wallpaper mint) albedo and a little emission keep it off-white
  const fadeCeiling = new THREE.MeshToonMaterial({ color: '#c8e2db', emissive: '#403e3b', gradientMap: toonRamp(), transparent: true });
  fadeCeiling.userData.fade = true;
  {
    // engawa eave (hisashi): from under the main roof down over the posts
    const x0 = ENGAWA.x0 - 0.3;
    const x1 = CORRIDOR.x0 - 0.05;
    const yWall = 2.78;
    const yEave = eaveTop + 0.12;
    const zEave = ENGAWA.z0 - 0.42;
    rk.add(roofFace([V(x0, yEave, zEave), V(x1, yEave, zEave), V(x1, yWall, HOUSE.z0 - 0.02), V(x0, yWall, HOUSE.z0 - 0.02)], fadeTiles));
    rk.box(x1 - x0, 0.1, 0.06, fadeBeam, (x0 + x1) / 2, yEave - 0.1, zEave);
    rk.box(x1 - x0, 0.05, 0.12, fadeRidge, (x0 + x1) / 2, yEave - 0.01, zEave + 0.02);
    // main hip roof
    const o = 0.55;
    const ex0 = HOUSE.x0 - o;
    const ex1 = HOUSE.x1 + o;
    const ez0 = HOUSE.z0 - o + 0.15;
    const ez1 = HOUSE.z1 + o;
    const ey = HOUSE.wallH + 0.12;
    const half = (ez1 - ez0) / 2;
    const zc = (ez0 + ez1) / 2;
    const ry = ey + half * 0.52;
    const r0 = V(ex0 + half, ry, zc);
    const r1 = V(ex1 - half, ry, zc);
    const A = V(ex0, ey, ez0);
    const B = V(ex1, ey, ez0);
    const Cc = V(ex1, ey, ez1);
    const D = V(ex0, ey, ez1);
    rk.add(roofFace([A, B, r1, r0], fadeTiles));
    rk.add(roofFace([Cc, D, r0, r1], fadeTiles));
    rk.add(roofFace([D, A, r0], fadeTiles));
    rk.add(roofFace([B, Cc, r1], fadeTiles));
    rk.beam(r0, r1, 0.2, 0.18, fadeRidge);
    for (const [p, q] of [[A, r0], [D, r0], [B, r1], [Cc, r1]] as const) rk.beam(p, q, 0.13, 0.12, fadeRidge);
    // ridge-end ornaments (onigawara)
    for (const p of [r0, r1]) rk.box(0.16, 0.3, 0.3, fadeRidge, p.x, p.y - 0.08, p.z);
    for (const [p, q] of [[A, B], [B, Cc], [Cc, D], [D, A]] as const) {
      rk.beam(p.clone().setY(ey - 0.06), q.clone().setY(ey - 0.06), 0.08, 0.12, fadeBeam);
    }
    // the plaster frieze between the wall top and the roof
    rk.box(HOUSE.x1 - HOUSE.x0, 0.14, HOUSE.z1 - HOUSE.z0, fadeBeam, (HOUSE.x0 + HOUSE.x1) / 2, HOUSE.wallH, (HOUSE.z0 + HOUSE.z1) / 2, { cast: false });
    // the studio's ceiling, facing down: only seen from inside (immersed); the 2D views look from above.
    // It takes no shadows: the toon ramp lights even a face turned from the sun, so the rafters above striped it
    rk.plane(HOUSE.x1 - HOUSE.x0, HOUSE.z1 - HOUSE.z0, fadeCeiling, (HOUSE.x0 + HOUSE.x1) / 2, HOUSE.wallH - 0.003, (HOUSE.z0 + HOUSE.z1) / 2, { rx: Math.PI / 2, receive: false });
  }
  roof.add(rk.group);
  mergeStatic(rk.group, true);
  group.add(roof);
  const fadeMats = [fadeTiles, fadeBeam, fadeRidge, fadeCeiling];
  const setRoof = (kk: number) => {
    const v = THREE.MathUtils.clamp(kk, 0, 1);
    roof.visible = v > 0.01;
    roof.position.y = (1 - v) * 1.2;
    for (const m of fadeMats) {
      m.opacity = v;
      m.depthWrite = v > 0.6;
    }
  };
  setRoof(0);

  return {
    group,
    roof,
    setRoof,
    chimeAnchor: V(-1.6, eaveTop - 0.04, ENGAWA.z0 - 0.06),
    kotoAt: V(pcx - 0.25, 0, pcz - 0.1),
  };
}
