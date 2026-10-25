import * as THREE from 'three';
import { rng } from './textures';
import { addSway, swayDepthMaterial } from './wind';

/**
 * A weeping cherry (shidare-zakura): a gnarled trunk, limbs that arch up and
 * over, and hundreds of pendulous strands hanging almost to the ground, heavy
 * with blossom. Everything is one branch mesh plus one blossom mesh; both sway
 * in the shared wind (a vertex shader), so the tree costs two draw calls.
 */

export interface SakuraOptions {
  x: number;
  z: number;
  groundY: number;
  height: number;
  radius: number;
  seed: number;
  /** Strand count scale (1 = the hero tree). */
  density?: number;
  /**
   * Lowest height blossom may hang at (x, z): pruned like a real garden tree,
   * clear of roofs and walkways. -Infinity = no limit.
   */
  clearance?: (x: number, z: number) => number;
}

export interface Sakura {
  group: THREE.Group;
  blossomMaterial: THREE.MeshLambertMaterial;
  /** Night glow and backlight (0..1), sun direction (toward the sun) and colour. */
  uniforms: {
    uNight: { value: number };
    uSunDir: { value: THREE.Vector3 };
    uSunColor: { value: THREE.Color };
  };
  /** World points on the canopy where a bird can perch. */
  perches: THREE.Vector3[];
  trunkRadius: number;
}

// ---- geometry accumulation ---------------------------------------------------------

class Buffers {
  pos: number[] = [];
  nor: number[] = [];
  uv: number[] = [];
  col: number[] = [];
  sway: number[] = [];
  idx: number[] = [];
  get count(): number {
    return this.pos.length / 3;
  }
  geometry(withColor: boolean): THREE.BufferGeometry {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(this.pos, 3));
    g.setAttribute('normal', new THREE.Float32BufferAttribute(this.nor, 3));
    g.setAttribute('uv', new THREE.Float32BufferAttribute(this.uv, 2));
    if (withColor) g.setAttribute('color', new THREE.Float32BufferAttribute(this.col, 3));
    g.setAttribute('aSway', new THREE.Float32BufferAttribute(this.sway, 2));
    g.setIndex(this.idx);
    g.computeBoundingSphere();
    return g;
  }
}

const tmp = new THREE.Vector3();
const tmp2 = new THREE.Vector3();
const UP = new THREE.Vector3(0, 1, 0);

/** Tube along points with per-point radius and sway weight (parallel-transport frames). */
function tube(b: Buffers, pts: THREE.Vector3[], radii: number[], sway: number[], phase: number, sides: number): void {
  const n = pts.length;
  const base = b.count;
  const normal = new THREE.Vector3();
  const tangent = new THREE.Vector3();
  const binormal = new THREE.Vector3();
  for (let i = 0; i < n; i++) {
    tangent.subVectors(pts[Math.min(n - 1, i + 1)], pts[Math.max(0, i - 1)]).normalize();
    if (i === 0) {
      normal.copy(Math.abs(tangent.y) < 0.9 ? UP : tmp.set(1, 0, 0)).cross(tangent).normalize();
    } else {
      // transport the previous normal onto the new tangent plane
      normal.sub(tmp.copy(tangent).multiplyScalar(normal.dot(tangent))).normalize();
    }
    binormal.crossVectors(tangent, normal);
    for (let s = 0; s < sides; s++) {
      const a = (s / sides) * Math.PI * 2;
      const nx = Math.cos(a) * normal.x + Math.sin(a) * binormal.x;
      const ny = Math.cos(a) * normal.y + Math.sin(a) * binormal.y;
      const nz = Math.cos(a) * normal.z + Math.sin(a) * binormal.z;
      b.pos.push(pts[i].x + nx * radii[i], pts[i].y + ny * radii[i], pts[i].z + nz * radii[i]);
      b.nor.push(nx, ny, nz);
      b.uv.push(s / sides, i / (n - 1));
      b.sway.push(sway[i], phase);
    }
  }
  for (let i = 0; i < n - 1; i++) {
    for (let s = 0; s < sides; s++) {
      const a = base + i * sides + s;
      const bb = base + i * sides + ((s + 1) % sides);
      const c = a + sides;
      const d = bb + sides;
      b.idx.push(a, c, bb, bb, c, d);
    }
  }
}

function bezier(p0: THREE.Vector3, p1: THREE.Vector3, p2: THREE.Vector3, p3: THREE.Vector3, t: number, out = new THREE.Vector3()): THREE.Vector3 {
  const u = 1 - t;
  return out
    .copy(p0)
    .multiplyScalar(u * u * u)
    .addScaledVector(p1, 3 * u * u * t)
    .addScaledVector(p2, 3 * u * t * t)
    .addScaledVector(p3, t * t * t);
}

// ---- textures ---------------------------------------------------------------------

let atlas: THREE.CanvasTexture | null = null;

/** 2x2 atlas of little blossom clusters (white petals; vertex colour gives the pink). */
export function blossomAtlas(): THREE.CanvasTexture {
  if (atlas) return atlas;
  const S = 256;
  const c = document.createElement('canvas');
  c.width = c.height = S;
  const g = c.getContext('2d')!;
  const r = rng(77);
  const flower = (cx: number, cy: number, rad: number, rot: number, open: number) => {
    for (let k = 0; k < 5; k++) {
      g.save();
      g.translate(cx, cy);
      g.rotate(rot + (k * Math.PI * 2) / 5);
      const grad = g.createLinearGradient(0, 0, 0, -rad);
      grad.addColorStop(0, '#f2b9c9');
      grad.addColorStop(0.35, '#fbe6ec');
      grad.addColorStop(1, '#ffffff');
      g.fillStyle = grad;
      const w = rad * 0.62 * open;
      g.beginPath();
      g.moveTo(0, 0);
      g.bezierCurveTo(-w, -rad * 0.2, -w * 1.05, -rad * 0.92, -rad * 0.16, -rad);
      g.lineTo(0, -rad * 0.84);
      g.lineTo(rad * 0.16, -rad);
      g.bezierCurveTo(w * 1.05, -rad * 0.92, w, -rad * 0.2, 0, 0);
      g.fill();
      g.strokeStyle = 'rgba(214,120,150,0.35)';
      g.lineWidth = 1;
      g.stroke();
      g.restore();
    }
    // stamens
    g.fillStyle = '#c8506e';
    g.beginPath();
    g.arc(cx, cy, rad * 0.16, 0, Math.PI * 2);
    g.fill();
    g.strokeStyle = 'rgba(190,70,100,0.8)';
    g.lineWidth = 1;
    for (let k = 0; k < 7; k++) {
      const a = (k / 7) * Math.PI * 2 + rot;
      g.beginPath();
      g.moveTo(cx, cy);
      g.lineTo(cx + Math.cos(a) * rad * 0.38, cy + Math.sin(a) * rad * 0.38);
      g.stroke();
      g.fillStyle = '#f3d36b';
      g.beginPath();
      g.arc(cx + Math.cos(a) * rad * 0.4, cy + Math.sin(a) * rad * 0.4, 1.4, 0, Math.PI * 2);
      g.fill();
    }
  };
  const bud = (cx: number, cy: number, rad: number, rot: number) => {
    g.save();
    g.translate(cx, cy);
    g.rotate(rot);
    g.fillStyle = '#e98aa8';
    g.beginPath();
    g.ellipse(0, 0, rad * 0.45, rad * 0.75, 0, 0, Math.PI * 2);
    g.fill();
    g.restore();
  };
  for (let tile = 0; tile < 4; tile++) {
    const ox = (tile % 2) * 128;
    const oy = Math.floor(tile / 2) * 128;
    const n = 3 + (tile % 2) + (tile === 3 ? 1 : 0);
    for (let i = 0; i < 2; i++) bud(ox + 20 + r() * 88, oy + 20 + r() * 88, 9 + r() * 4, r() * 6);
    for (let i = 0; i < n; i++) {
      const a = (i / n) * Math.PI * 2 + r();
      const d = n === 3 ? 26 : 30;
      flower(ox + 64 + Math.cos(a) * d * (0.6 + r() * 0.4), oy + 64 + Math.sin(a) * d * (0.6 + r() * 0.4), 22 + r() * 6, r() * 6, 0.9 + r() * 0.2);
    }
    if (tile !== 1) flower(ox + 64, oy + 64, 24, r() * 6, 1);
  }
  atlas = new THREE.CanvasTexture(c);
  atlas.colorSpace = THREE.SRGBColorSpace;
  atlas.anisotropy = 4;
  return atlas;
}

const BARK = '#4f3a35';
const PINKS = ['#ffe3ec', '#fcd0de', '#f8bccf', '#f3a6c0', '#ee93b3'].map((h) => new THREE.Color(h));

// ---- the tree ------------------------------------------------------------------------

export function buildSakura(o: SakuraOptions): Sakura {
  const r = rng(o.seed);
  const group = new THREE.Group();
  group.name = 'sakura';
  const branches = new Buffers();
  const blossoms = new Buffers();
  const base = new THREE.Vector3(o.x, o.groundY, o.z);
  const H = o.height;
  const R = o.radius;
  const density = o.density ?? 1;
  const crown = base.clone().add(new THREE.Vector3(0.06, H * 0.36, -0.04));
  const canopyCentre = base.clone().add(new THREE.Vector3(0, H * 0.55, 0));
  const perches: THREE.Vector3[] = [];
  const trunkR = 0.13 + H * 0.02;

  // trunk: a little S-curve with a twist
  {
    const p0 = base.clone().add(new THREE.Vector3(0, -0.05, 0));
    const p1 = base.clone().add(new THREE.Vector3(0.14, H * 0.13, 0.05));
    const p2 = base.clone().add(new THREE.Vector3(-0.1, H * 0.25, -0.1));
    const pts: THREE.Vector3[] = [];
    const radii: number[] = [];
    const sw: number[] = [];
    for (let i = 0; i <= 10; i++) {
      const t = i / 10;
      pts.push(bezier(p0, p1, p2, crown, t));
      radii.push(trunkR * (1.25 - 0.45 * t) * (i === 0 ? 1.25 : 1));
      sw.push(0);
    }
    tube(branches, pts, radii, sw, 0, 9);
    // root flare
    for (let k = 0; k < 5; k++) {
      const a = (k / 5) * Math.PI * 2 + r() * 0.6;
      const d = new THREE.Vector3(Math.cos(a), 0, Math.sin(a));
      const rp = [
        base.clone().add(new THREE.Vector3(0, 0.32, 0)),
        base.clone().addScaledVector(d, trunkR * 1.1).add(new THREE.Vector3(0, 0.06, 0)),
        base.clone().addScaledVector(d, trunkR * 2.6).add(new THREE.Vector3(0, -0.04, 0)),
      ];
      tube(branches, rp, [trunkR * 0.55, trunkR * 0.42, trunkR * 0.12], [0, 0, 0], 0, 6);
    }
  }

  const addBlossom = (c: THREE.Vector3, size: number, sway: number, phase: number, colour: THREE.Color) => {
    // canopy-shaped normal: smooth light across the whole crown instead of per-flower speckle
    const n = tmp2.subVectors(c, canopyCentre).multiply(tmp.set(1, 0.7, 1)).normalize();
    n.y += 0.35;
    n.normalize();
    const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(r() * Math.PI, r() * Math.PI * 2, r() * Math.PI));
    const ax = new THREE.Vector3(size / 2, 0, 0).applyQuaternion(q);
    const ay = new THREE.Vector3(0, size / 2, 0).applyQuaternion(q);
    const tile = Math.floor(r() * 4);
    const u0 = (tile % 2) * 0.5;
    const v0 = Math.floor(tile / 2) * 0.5;
    const i0 = blossoms.count;
    const corners = [
      [-1, -1, u0, v0],
      [1, -1, u0 + 0.5, v0],
      [1, 1, u0 + 0.5, v0 + 0.5],
      [-1, 1, u0, v0 + 0.5],
    ];
    for (const [sx, sy, u, v] of corners) {
      blossoms.pos.push(c.x + ax.x * sx + ay.x * sy, c.y + ax.y * sx + ay.y * sy, c.z + ax.z * sx + ay.z * sy);
      blossoms.nor.push(n.x, n.y, n.z);
      blossoms.uv.push(u, v);
      blossoms.col.push(colour.r, colour.g, colour.b);
      blossoms.sway.push(sway, phase);
    }
    blossoms.idx.push(i0, i0 + 1, i0 + 2, i0, i0 + 2, i0 + 3);
  };

  const colour = new THREE.Color();
  /** Colour for a blossom: paler on top and outside, deeper and darker inside (baked occlusion). */
  const blossomColour = (p: THREE.Vector3, tip: number) => {
    const i = Math.min(PINKS.length - 1, Math.floor(r() * PINKS.length * 0.999));
    colour.copy(PINKS[i]);
    const h = (p.y - base.y) / H;
    colour.lerp(PINKS[0], THREE.MathUtils.clamp((h - 0.6) * 1.2 + tip * 0.25, 0, 0.6));
    const radial = Math.hypot(p.x - base.x, p.z - base.z) / R;
    const occl = THREE.MathUtils.clamp(0.62 + radial * 0.45 + h * 0.25, 0.55, 1);
    return colour.multiplyScalar(occl);
  };

  // limbs: arch up and over from the crown
  const limbs = Math.round(7 + r() * 2);
  const attach: { p: THREE.Vector3; out: THREE.Vector3; sway: number; reach: number }[] = [];
  for (let k = 0; k < limbs; k++) {
    const a = (k / limbs) * Math.PI * 2 + r() * 0.5;
    const out = new THREE.Vector3(Math.cos(a), 0, Math.sin(a));
    const reach = R * (0.55 + r() * 0.25);
    const top = H * (0.7 + r() * 0.16);
    const p0 = crown.clone().addScaledVector(out, 0.05).add(new THREE.Vector3(0, r() * 0.15, 0));
    const p1 = crown.clone().addScaledVector(out, reach * 0.25).add(new THREE.Vector3(0, (top - H * 0.36) * 0.75, 0));
    const p2 = crown.clone().addScaledVector(out, reach * 0.75).add(new THREE.Vector3(0, top - H * 0.36 + 0.15, 0));
    const p3 = crown.clone().addScaledVector(out, reach * 1.05).add(new THREE.Vector3(0, top - H * 0.36 - H * 0.12, 0));
    const pts: THREE.Vector3[] = [];
    const radii: number[] = [];
    const sw: number[] = [];
    for (let i = 0; i <= 12; i++) {
      const t = i / 12;
      pts.push(bezier(p0, p1, p2, p3, t));
      radii.push(THREE.MathUtils.lerp(trunkR * 0.62, 0.02, Math.pow(t, 0.8)));
      sw.push(t * t * 0.05);
    }
    tube(branches, pts, radii, sw, a, 6);
    for (let i = 4; i <= 12; i++) attach.push({ p: pts[i], out, sway: sw[i], reach: (i / 12) * reach });
    perches.push(pts[8].clone());
    // two side branches per limb
    for (let s = 0; s < 2; s++) {
      const t0 = 0.45 + r() * 0.35;
      const sp = bezier(p0, p1, p2, p3, t0);
      const side = out.clone().applyAxisAngle(UP, (s ? 1 : -1) * (0.5 + r() * 0.5));
      const len = R * (0.35 + r() * 0.25);
      const q1 = sp.clone().addScaledVector(side, len * 0.4).add(new THREE.Vector3(0, 0.25, 0));
      const q2 = sp.clone().addScaledVector(side, len * 0.85).add(new THREE.Vector3(0, 0.15, 0));
      const q3 = sp.clone().addScaledVector(side, len).add(new THREE.Vector3(0, -0.25, 0));
      const bp: THREE.Vector3[] = [];
      const br: number[] = [];
      const bs: number[] = [];
      for (let i = 0; i <= 7; i++) {
        const t = i / 7;
        bp.push(bezier(sp, q1, q2, q3, t));
        br.push(THREE.MathUtils.lerp(0.03, 0.012, t));
        bs.push(0.03 + t * 0.06);
      }
      tube(branches, bp, br, bs, a + s, 4);
      for (let i = 2; i <= 7; i++) attach.push({ p: bp[i], out: side, sway: bs[i], reach: reach * t0 + len * (i / 7) });
    }
  }

  // a leader that keeps the crown tall
  {
    const p0 = crown.clone();
    const p3 = base.clone().add(new THREE.Vector3(0.2, H * 0.98, 0.1));
    const pts: THREE.Vector3[] = [];
    const radii: number[] = [];
    const sw: number[] = [];
    for (let i = 0; i <= 8; i++) {
      const t = i / 8;
      pts.push(bezier(p0, p0.clone().add(new THREE.Vector3(-0.1, H * 0.25, 0)), p3.clone().add(new THREE.Vector3(-0.15, -0.3, 0)), p3, t));
      radii.push(THREE.MathUtils.lerp(trunkR * 0.55, 0.015, t));
      sw.push(t * 0.04);
    }
    tube(branches, pts, radii, sw, 1.7, 5);
    for (let i = 3; i <= 8; i++) {
      for (let k = 0; k < 3; k++) {
        const a = r() * Math.PI * 2;
        attach.push({ p: pts[i], out: new THREE.Vector3(Math.cos(a), 0, Math.sin(a)), sway: sw[i], reach: 0.3 });
      }
    }
  }

  // The canopy envelope: a dome on top, a curtain of strands hanging from it
  // (outer strands reach lowest: the umbrella outline of a shidare-zakura).
  const topY = (rho: number) => base.y + H * (0.97 - 0.3 * rho * rho);
  // inside the outer ring the strands stop above head height: one can stand under the tree
  const bottomY = (rho: number) => base.y + 0.28 + Math.pow(1 - rho, 0.7) * H * 0.5;
  const clear = o.clearance ?? (() => -Infinity);

  // pendulous strands, heavy with blossom
  const strands = Math.round(430 * density);
  for (let k = 0; k < strands; k++) {
    const rho = Math.pow(r(), 0.55) * 0.98;
    const ang = r() * Math.PI * 2;
    const outward = new THREE.Vector3(Math.cos(ang), 0, Math.sin(ang));
    const S = base.clone().addScaledVector(outward, rho * R * 0.86).setY(topY(rho * 0.86) - r() * 0.3);
    const endY = bottomY(rho) + (r() < 0.25 ? r() * 1.1 : r() * 0.35);
    const L = THREE.MathUtils.clamp(S.y - endY, 0.4, H * 0.85);
    const phase = r() * Math.PI * 2;
    const segs = Math.max(5, Math.round(L * 4));
    const pts: THREE.Vector3[] = [];
    const sw: number[] = [];
    const drift = R * 0.14 * (0.4 + rho) * (0.7 + r() * 0.6);
    const swBase = 0.02 + rho * 0.04;
    if (S.y < clear(S.x, S.z)) continue;
    for (let i = 0; i <= segs; i++) {
      const u = i / segs;
      const p = S.clone()
        .addScaledVector(outward, drift * (1 - (1 - u) * (1 - u)))
        .add(new THREE.Vector3(0, -L * Math.pow(u, 1.2) + L * 0.06 * Math.sin(u * Math.PI) * (1 - u), 0));
      if (i > 1 && p.y < clear(p.x, p.z)) break; // pruned here
      pts.push(p);
      sw.push(swBase + Math.pow(u * L, 1.35) * 0.075);
    }
    if (pts.length < 3) continue;
    const segsCut = pts.length - 1;
    const Lcut = L * (segsCut / segs);
    // the twig itself only shows near its top; lower down the flowers hide it
    const tubeN = Math.max(2, Math.min(segsCut, Math.round(segs * 0.45)));
    tube(
      branches,
      pts.slice(0, tubeN + 1),
      pts.slice(0, tubeN + 1).map((_, i) => THREE.MathUtils.lerp(0.009, 0.004, i / tubeN)),
      sw.slice(0, tubeN + 1),
      phase,
      3,
    );
    // blossoms along the strand: thick ropes of flowers that overlap into a curtain
    const n = Math.round(Lcut * (20 + r() * 8));
    for (let i = 0; i < n; i++) {
      const u = Math.pow(r(), 0.9) * 0.98;
      const f = u * segsCut;
      const i0 = Math.floor(f);
      const p = tmp.lerpVectors(pts[i0], pts[Math.min(segsCut, i0 + 1)], f - i0).clone();
      const spread = 0.05 + u * 0.03;
      p.x += (r() - 0.5) * spread * 2;
      p.y += (r() - 0.5) * spread;
      p.z += (r() - 0.5) * spread * 2;
      if (p.y < clear(p.x, p.z)) continue;
      const w = THREE.MathUtils.lerp(sw[i0], sw[Math.min(segsCut, i0 + 1)], f - i0);
      addBlossom(p, 0.13 + r() * 0.06 - u * 0.03, w, phase, blossomColour(p, u));
    }
  }

  // the dome: a deep, dense shell of blossom over the arching limbs
  const crownN = Math.round(7000 * density);
  for (let k = 0; k < crownN; k++) {
    const rho = Math.sqrt(r()) * 0.95;
    const ang = r() * Math.PI * 2;
    const depth = Math.pow(r(), 1.6) * 0.65;
    const p = base
      .clone()
      .add(new THREE.Vector3(Math.cos(ang) * rho * R * 0.86, 0, Math.sin(ang) * rho * R * 0.86))
      .setY(topY(rho * 0.86) - depth + (r() - 0.5) * 0.12);
    if (p.y < clear(p.x, p.z)) continue;
    addBlossom(p, 0.15 + r() * 0.06, 0.015 + rho * 0.035, ang * 3, blossomColour(p, 0));
  }
  // a few clusters along the limbs, so the structure reads through the gaps
  for (const at of attach) {
    for (let k = 0; k < 6 * density; k++) {
      const p = at.p.clone().add(new THREE.Vector3((r() - 0.5) * 0.3, (r() - 0.3) * 0.2, (r() - 0.5) * 0.3));
      if (p.y < clear(p.x, p.z)) continue;
      addBlossom(p, 0.13 + r() * 0.05, at.sway + 0.01, r() * 6, blossomColour(p, 0));
    }
  }

  // ---- materials ------------------------------------------------------------------
  const uniforms = {
    uNight: { value: 0 },
    uSunDir: { value: new THREE.Vector3(0.4, 0.8, -0.3).normalize() },
    uSunColor: { value: new THREE.Color('#fff1e0') },
  };
  const barkMat = new THREE.MeshToonMaterial({ color: BARK });
  addSway(barkMat, 'bark');
  const branchMesh = new THREE.Mesh(branches.geometry(false), barkMat);
  branchMesh.castShadow = true;
  branchMesh.receiveShadow = true;
  branchMesh.customDepthMaterial = swayDepthMaterial('bark');
  group.add(branchMesh);

  const map = blossomAtlas();
  const blossomMat = new THREE.MeshLambertMaterial({
    map,
    vertexColors: true,
    side: THREE.DoubleSide,
    alphaTest: 0.42,
    alphaToCoverage: true,
  });
  addSway(blossomMat, 'blossom', (shader) => {
    shader.uniforms.uNight = uniforms.uNight;
    shader.uniforms.uSunDir = uniforms.uSunDir;
    shader.uniforms.uSunColor = uniforms.uSunColor;
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform float uNight;\nuniform vec3 uSunDir;\nuniform vec3 uSunColor;')
      // canopy normals must not flip on back faces (both sides of a petal face the sky)
      .replace('#include <normal_fragment_begin>', 'float faceDirection = gl_FrontFacing ? 1.0 : - 1.0;\nvec3 normal = normalize( vNormal );\nvec3 nonPerturbedNormal = normal;')
      .replace(
        '#include <opaque_fragment>',
        `{
          vec3 sunV = normalize( ( viewMatrix * vec4( uSunDir, 0.0 ) ).xyz );
          float back = pow( max( dot( normalize( -vViewPosition ), sunV ), 0.0 ), 3.0 );
          outgoingLight += uSunColor * diffuseColor.rgb * back * 0.55;
          outgoingLight += diffuseColor.rgb * vec3( 1.0, 0.82, 0.9 ) * uNight;
        }
        #include <opaque_fragment>`,
      );
  });
  const blossomMesh = new THREE.Mesh(blossoms.geometry(true), blossomMat);
  blossomMesh.castShadow = true;
  blossomMesh.receiveShadow = true;
  blossomMesh.customDepthMaterial = swayDepthMaterial('blossom', map, 0.42);
  group.add(blossomMesh);

  return { group, blossomMaterial: blossomMat, uniforms, perches, trunkRadius: trunkR * 1.25 };
}
