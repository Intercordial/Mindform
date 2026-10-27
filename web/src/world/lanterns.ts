import * as THREE from 'three';
import { Kit, mergeStatic } from './kit';
import { toonRamp } from './materials';
import { QUALITY } from './quality';
import { glowTexture } from './textures';

/**
 * Stone lanterns (tōrō): tall kasuga-dōrō pillars, a snow-viewing yukimi-dōrō
 * by the pond and a little oki-dōrō. Lit, their paper windows glow, a warm
 * pool of light spreads on the ground and (for the big ones) a real point
 * light touches the characters. The light is strongest at dusk and night.
 */

export type LanternKind = 'kasuga' | 'yukimi' | 'oki';

export interface LanternSpec {
  kind: LanternKind;
  x: number;
  z: number;
  y: number;
  yaw: number;
  scale: number;
  /** Kasuga only: how much shorter the pillar is (metres). */
  drop?: number;
}

interface LanternParts {
  light: THREE.PointLight | null;
  lightBase: number;
  glow: THREE.Sprite;
  glowSize: number;
  phase: number;
}

export interface Lanterns {
  group: THREE.Group;
  /** World points of the fire boxes (look-at targets, reflections). */
  fires: THREE.Vector3[];
  /** World bounds of each lantern's stone (XR pointing). */
  bounds: THREE.Box3[];
  setLit(lit: boolean, instant?: boolean): void;
  readonly lit: boolean;
  setDaylight(d: number): void;
  /** A few seconds of guttering flames (the `lantern_flicker` ambient effect). */
  flicker(): void;
  /** Seen from afar (a neighbour plot): the fires glow but light nothing. */
  setLowDetail(low: boolean): void;
  update(dt: number): void;
}

let stoneTex: THREE.CanvasTexture | null = null;
function stoneTexture(): THREE.CanvasTexture {
  if (stoneTex) return stoneTex;
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d')!;
  g.fillStyle = '#b4afa5';
  g.fillRect(0, 0, 128, 128);
  for (let i = 0; i < 900; i++) {
    const v = Math.random();
    g.fillStyle = v > 0.6 ? 'rgba(80,78,72,0.25)' : v > 0.3 ? 'rgba(230,226,215,0.25)' : 'rgba(110,130,90,0.18)';
    g.fillRect(Math.random() * 128, Math.random() * 128, 1 + Math.random() * 2, 1 + Math.random() * 2);
  }
  stoneTex = new THREE.CanvasTexture(c);
  stoneTex.colorSpace = THREE.SRGBColorSpace;
  stoneTex.wrapS = stoneTex.wrapT = THREE.RepeatWrapping;
  return stoneTex;
}

let poolTex: THREE.CanvasTexture | null = null;
function poolTexture(): THREE.CanvasTexture {
  if (poolTex) return poolTex;
  const c = document.createElement('canvas');
  c.width = c.height = 128;
  const g = c.getContext('2d')!;
  const grad = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  grad.addColorStop(0, 'rgba(255,200,130,0.9)');
  grad.addColorStop(0.35, 'rgba(255,170,100,0.38)');
  grad.addColorStop(0.7, 'rgba(255,150,90,0.1)');
  grad.addColorStop(1, 'rgba(255,140,80,0)');
  g.fillStyle = grad;
  g.fillRect(0, 0, 128, 128);
  poolTex = new THREE.CanvasTexture(c);
  poolTex.colorSpace = THREE.SRGBColorSpace;
  return poolTex;
}

/** Hexagonal roof with a concave sweep and upturned corners. */
function kasaGeometry(r: number, h: number, thick: number): THREE.BufferGeometry {
  const pts: THREE.Vector2[] = [];
  pts.push(new THREE.Vector2(0.001, h));
  for (let i = 0; i <= 8; i++) {
    const t = i / 8;
    // concave curve from the top down to the eave
    pts.push(new THREE.Vector2(r * (0.18 + 0.82 * t), h * (1 - Math.pow(t, 0.55)) + thick));
  }
  pts.push(new THREE.Vector2(r * 1.02, thick * 0.4));
  pts.push(new THREE.Vector2(r * 0.95, 0));
  pts.push(new THREE.Vector2(r * 0.35, 0));
  pts.push(new THREE.Vector2(0.001, 0));
  return new THREE.LatheGeometry(pts, 6);
}

export function buildLanterns(specs: LanternSpec[]): Lanterns {
  const group = new THREE.Group();
  group.name = 'lanterns';
  const k = new Kit();
  const stone = new THREE.MeshToonMaterial({ map: stoneTexture(), gradientMap: toonRamp() });
  stone.name = 'lantern-stone';
  const mossy = new THREE.MeshToonMaterial({ map: stoneTexture(), color: '#a9b88f', gradientMap: toonRamp() });
  mossy.name = 'lantern-moss';
  // the paper windows: one shared material, its emissive follows the lit state
  const paper = new THREE.MeshToonMaterial({ color: '#4a4038', emissive: new THREE.Color('#ffb860'), emissiveIntensity: 0, gradientMap: toonRamp() });
  paper.name = 'lantern-paper';
  const parts: LanternParts[] = [];
  const fires: THREE.Vector3[] = [];
  const bounds: THREE.Box3[] = [];
  const pools: THREE.Mesh[] = [];
  const poolMat = new THREE.MeshBasicMaterial({ map: poolTexture(), transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0, toneMapped: false });
  const glowMats: THREE.SpriteMaterial[] = [];
  // real lights are the expensive part: the snow-viewing lantern by the pond first, then the tall ones
  const lightOrder = specs
    .map((sp, i) => ({ i, rank: sp.kind === 'yukimi' ? 0 : sp.kind === 'kasuga' ? 1 + i * 0.01 : 9 }))
    .filter((x) => x.rank < 9)
    .sort((a, b) => a.rank - b.rank)
    .slice(0, QUALITY.lanternLights)
    .map((x) => x.i);

  for (const [i, s] of specs.entries()) {
    const lk = new Kit();
    const sc = s.scale;
    let fireY = 0;
    let fireR = 0;
    if (s.kind === 'kasuga') {
      const dr = s.drop ?? 0;
      lk.cyl(0.3, 0.34, 0.1, stone, 0, 0, 0, { seg: 6 });
      lk.cyl(0.22, 0.3, 0.1, stone, 0, 0.1, 0, { seg: 6 });
      lk.cyl(0.085, 0.1, 0.92 - dr, stone, 0, 0.2, 0, { seg: 12 });
      lk.cyl(0.11, 0.11, 0.05, stone, 0, 0.6 - dr / 2, 0, { seg: 12 }); // the knot (fushi)
      lk.cyl(0.27, 0.12, 0.1, stone, 0, 1.12 - dr, 0, { seg: 6 }); // middle platform
      lk.cyl(0.27, 0.27, 0.05, stone, 0, 1.22 - dr, 0, { seg: 6 });
      // fire box: hexagonal with two paper windows and moon/sun openings
      lk.cyl(0.2, 0.2, 0.05, stone, 0, 1.27 - dr, 0, { seg: 6 });
      for (let f = 0; f < 6; f++) {
        const a = (f / 6) * Math.PI * 2 + Math.PI / 6;
        const px = Math.sin(a) * 0.165;
        const pz = Math.cos(a) * 0.165;
        if (f % 3 === 0) {
          lk.box(0.15, 0.24, 0.02, paper, px, 1.32 - dr, pz, { ry: a, cast: false });
        } else {
          lk.box(0.17, 0.26, 0.04, stone, px * 1.05, 1.31 - dr, pz * 1.05, { ry: a });
          const hole = f % 3 === 1 ? 0.045 : 0.035;
          lk.cyl(hole, hole, 0.02, paper, px * 1.15, 1.44 - dr, pz * 1.15, { rx: Math.PI / 2, ry: a, seg: 10, cast: false });
        }
      }
      for (let f = 0; f < 6; f++) {
        const a = (f / 6) * Math.PI * 2;
        lk.box(0.035, 0.27, 0.035, stone, Math.sin(a) * 0.19, 1.31 - dr, Math.cos(a) * 0.19);
      }
      lk.add(new THREE.Mesh(kasaGeometry(0.42, 0.24, 0.05), mossy), 0, 1.58 - dr, 0);
      for (let f = 0; f < 6; f++) {
        const a = (f / 6) * Math.PI * 2;
        lk.cyl(0.0, 0.04, 0.09, mossy, Math.sin(a) * 0.42, 1.6 - dr, Math.cos(a) * 0.42, { seg: 5, rz: Math.sin(a) * 0.5, rx: -Math.cos(a) * 0.5 });
      }
      lk.cyl(0.1, 0.12, 0.06, stone, 0, 1.86 - dr, 0, { seg: 8 });
      lk.sphere(0.085, stone, 0, 1.98 - dr, 0, { detail: 1, sy: 1.05 });
      lk.cyl(0.0, 0.05, 0.08, stone, 0, 2.04 - dr, 0, { seg: 8 });
      fireY = 1.38 - dr;
      fireR = 0.16;
    } else if (s.kind === 'yukimi') {
      // three curved legs, a ring, a small fire box and a very wide roof
      for (let f = 0; f < 3; f++) {
        const a = (f / 3) * Math.PI * 2 + 0.3;
        const curve = new THREE.QuadraticBezierCurve3(
          new THREE.Vector3(Math.sin(a) * 0.5, -0.12, Math.cos(a) * 0.5),
          new THREE.Vector3(Math.sin(a) * 0.48, 0.32, Math.cos(a) * 0.48),
          new THREE.Vector3(Math.sin(a) * 0.24, 0.42, Math.cos(a) * 0.24),
        );
        lk.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 8, 0.045, 6), stone), 0, 0, 0);
      }
      lk.cyl(0.3, 0.3, 0.07, stone, 0, 0.4, 0, { seg: 6 });
      lk.cyl(0.18, 0.18, 0.04, stone, 0, 0.47, 0, { seg: 6 });
      for (let f = 0; f < 6; f++) {
        const a = (f / 6) * Math.PI * 2 + Math.PI / 6;
        if (f % 2 === 0) lk.box(0.15, 0.2, 0.02, paper, Math.sin(a) * 0.145, 0.51, Math.cos(a) * 0.145, { ry: a, cast: false });
        lk.box(0.03, 0.22, 0.03, stone, Math.sin(a + Math.PI / 6) * 0.17, 0.51, Math.cos(a + Math.PI / 6) * 0.17);
      }
      lk.add(new THREE.Mesh(kasaGeometry(0.62, 0.22, 0.06), mossy), 0, 0.73, 0);
      for (let f = 0; f < 6; f++) {
        const a = (f / 6) * Math.PI * 2;
        lk.cyl(0.0, 0.045, 0.1, mossy, Math.sin(a) * 0.62, 0.76, Math.cos(a) * 0.62, { seg: 5, rz: Math.sin(a) * 0.5, rx: -Math.cos(a) * 0.5 });
      }
      lk.sphere(0.08, stone, 0, 1.02, 0, { detail: 1 });
      fireY = 0.58;
      fireR = 0.14;
    } else {
      // oki-dōrō: a small lantern set on a stone
      lk.cyl(0.14, 0.16, 0.06, stone, 0, 0, 0, { seg: 6 });
      for (let f = 0; f < 4; f++) {
        const a = (f / 4) * Math.PI * 2 + Math.PI / 4;
        if (f % 2 === 0) lk.box(0.13, 0.15, 0.02, paper, Math.sin(a) * 0.1, 0.07, Math.cos(a) * 0.1, { ry: a, cast: false });
        else lk.box(0.15, 0.17, 0.04, stone, Math.sin(a) * 0.11, 0.06, Math.cos(a) * 0.11, { ry: a });
      }
      lk.add(new THREE.Mesh(kasaGeometry(0.24, 0.12, 0.035), mossy), 0, 0.23, 0);
      lk.sphere(0.05, stone, 0, 0.38, 0, { detail: 1 });
      fireY = 0.14;
      fireR = 0.09;
    }
    const g = lk.group;
    g.position.set(s.x, s.y, s.z);
    g.rotation.y = s.yaw;
    g.scale.setScalar(sc);
    g.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.isMesh && m.material !== paper) m.castShadow = m.receiveShadow = true;
    });
    k.group.add(g);
    g.updateMatrixWorld(true);
    bounds.push(new THREE.Box3().setFromObject(g));
    const fire = new THREE.Vector3(s.x, s.y + fireY * sc, s.z);
    fires.push(fire);
    // glow and light
    const gm = new THREE.SpriteMaterial({ map: glowTexture(), transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0, color: '#ffc488' });
    glowMats.push(gm);
    const glow = new THREE.Sprite(gm);
    glow.position.copy(fire);
    const glowSize = (s.kind === 'oki' ? 0.7 : s.kind === 'yukimi' ? 1.2 : 1.35) * sc;
    glow.scale.setScalar(glowSize);
    glow.renderOrder = 2;
    group.add(glow);
    let light: THREE.PointLight | null = null;
    const lightBase = s.kind === 'oki' ? 0 : s.kind === 'yukimi' ? 2.2 : 3.2;
    if (lightBase > 0 && lightOrder.includes(i)) {
      light = new THREE.PointLight('#ffb36b', 0, s.kind === 'yukimi' ? 4 : 5.5, 1.7);
      light.position.copy(fire).add(new THREE.Vector3(0, 0.05, 0));
      group.add(light);
    }
    const pool = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), poolMat);
    pool.rotation.x = -Math.PI / 2;
    const poolR = (s.kind === 'oki' ? 1.1 : s.kind === 'yukimi' ? 2.4 : 3.0) * sc;
    pool.scale.set(poolR, poolR, 1);
    pool.position.set(s.x, s.y + 0.03, s.z);
    pool.renderOrder = 1;
    pools.push(pool);
    group.add(pool);
    parts.push({ light, lightBase, glow, glowSize, phase: i * 1.7 });
    void fireR;
  }
  group.add(k.group);
  mergeStatic(k.group, true);

  let lit = false;
  let level = 0;
  let target = 0;
  let nightK = 0;
  let flickerT = 0;
  let t = 0;
  let igniteT = 0;
  let low = false;

  const apply = () => {
    const dusk = 0.25 + 0.75 * nightK;
    paper.emissiveIntensity = level * (0.9 + 2.2 * nightK);
    paper.color.set(level > 0.02 ? '#e9d6b5' : '#4a4038');
    for (const [i, p] of parts.entries()) {
      const fl = 1 + 0.05 * Math.sin(t * 11 + p.phase) + 0.04 * Math.sin(t * 6.3 + p.phase * 2) + (flickerT > 0 ? 0.35 * Math.sin(t * 23 + i) * Math.sin(t * 3.1 + i) : 0);
      const v = level * fl;
      glowMats[i].opacity = v * 0.85 * dusk;
      p.glow.scale.setScalar(p.glowSize * (0.9 + 0.1 * fl));
      if (p.light) {
        p.light.intensity = p.lightBase * v * nightK;
        // by day, unlit or from afar the light costs nothing (toggling recompiles shaders, but only at dusk, dawn or lighting)
        p.light.visible = !low && p.light.intensity > 0.01;
      }
    }
    poolMat.opacity = level * nightK * 0.75;
  };

  return {
    group,
    fires,
    bounds,
    get lit() {
      return lit;
    },
    setLit(on, instant = false) {
      if (on && !lit) igniteT = 1;
      lit = on;
      target = on ? 1 : 0;
      if (instant) level = target;
      apply();
    },
    setDaylight(d) {
      nightK = 1 - THREE.MathUtils.smoothstep(d, 0.1, 0.6);
      apply();
    },
    flicker() {
      flickerT = 3.5;
    },
    setLowDetail(on) {
      low = on;
      apply();
    },
    update(dt) {
      t += dt;
      const wasFlickering = flickerT > 0;
      if (flickerT > 0) flickerT -= dt;
      const before = level;
      if (level !== target) {
        // lighting: a quick sputter, then settling; dousing fades out
        const rate = target > level ? 1.6 : 2.4;
        level = target > level ? Math.min(target, level + dt * rate) : Math.max(target, level - dt * rate);
        if (igniteT > 0) {
          igniteT -= dt;
          level = Math.min(level, 0.55 + 0.45 * Math.abs(Math.sin(t * 17)));
        }
      }
      // apply on every change, including the last step down to zero, and once after a flicker ends
      if (level !== before || level > 0.001 || flickerT > 0 || wasFlickering) apply();
    },
  };
}
