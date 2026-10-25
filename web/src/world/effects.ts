import * as THREE from 'three';
import { CHERRY, ENGAWA, GROUND_Y, POND_BOX, pondSdf } from './plan';
import { groundHeight } from './terrain';
import { glowTexture, rng } from './textures';
import { petalTexture } from './water';
import { WIND } from './wind';

// ---- falling petals (all motion on the GPU) ---------------------------------------------

const PETAL_VERT = /* glsl */ `
attribute vec4 aSeed;    // 4 random numbers per petal
attribute vec2 aCorner;
uniform float uTime;
uniform vec2 uWind;
uniform float uGust;
uniform vec3 uOrigin;    // tree base
uniform vec2 uSpread;    // canopy radius, canopy height
uniform float uGround;
varying vec2 vUv;
varying float vAlpha;
varying float vShade;

mat3 rotAxis(vec3 a, float ang) {
  float s = sin(ang), c = cos(ang), oc = 1.0 - c;
  return mat3(oc * a.x * a.x + c, oc * a.x * a.y + a.z * s, oc * a.z * a.x - a.y * s,
              oc * a.x * a.y - a.z * s, oc * a.y * a.y + c, oc * a.y * a.z + a.x * s,
              oc * a.z * a.x + a.y * s, oc * a.y * a.z - a.x * s, oc * a.z * a.z + c);
}

void main() {
  float r = uSpread.x * sqrt(aSeed.x);
  float ang = aSeed.y * 6.2831;
  float startY = uOrigin.y + 1.2 + aSeed.z * uSpread.y;
  float speed = 0.28 + aSeed.w * 0.22;
  float life = (startY - uGround) / speed;
  float t = mod(uTime * (1.0 + uGust * 0.6) + aSeed.x * 97.0 + aSeed.w * 31.0, life);
  vec3 p = uOrigin + vec3(cos(ang) * r, 0.0, sin(ang) * r);
  p.y = startY - speed * t;
  p.xz += uWind * t * (1.4 + uGust * 4.5);
  p.x += sin(t * 1.3 + aSeed.y * 20.0) * 0.28;
  p.z += cos(t * 1.1 + aSeed.x * 20.0) * 0.24;
  // gust petals only show while the wind is up
  float gustOnly = step(0.62, aSeed.z * aSeed.w * 2.0);
  float far = length(p.xz - uOrigin.xz);
  vAlpha = smoothstep(0.0, 0.6, t) * smoothstep(uGround - 0.02, uGround + 0.12, p.y) * mix(1.0, smoothstep(0.05, 0.4, uGust), gustOnly)
    * (1.0 - smoothstep(6.0, 8.0, far));
  vec3 axis = normalize(vec3(aSeed.y - 0.5, 0.6, aSeed.x - 0.5));
  mat3 R = rotAxis(axis, t * (2.0 + aSeed.w * 3.0) + aSeed.z * 6.0);
  vec3 corner = R * vec3(aCorner * 0.035, 0.0);
  vShade = 0.75 + 0.25 * abs((R * vec3(0.0, 0.0, 1.0)).y);
  vUv = aCorner * 0.5 + 0.5;
  vec4 mv = modelViewMatrix * vec4(p + corner, 1.0);
  gl_Position = projectionMatrix * mv;
}
`;

const PETAL_FRAG = /* glsl */ `
uniform sampler2D map;
uniform vec3 uColor;
uniform vec3 uLight;
varying vec2 vUv;
varying float vAlpha;
varying float vShade;
void main() {
  vec4 t = texture2D(map, vUv);
  if (t.a * vAlpha < 0.35) discard;
  gl_FragColor = vec4(t.rgb * uColor * uLight * vShade, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}
`;

export interface FallingPetals {
  mesh: THREE.Mesh;
  setLight(c: THREE.Color): void;
}

export function buildFallingPetals(count: number): FallingPetals {
  const r = rng(99);
  const corners = [
    [-1, -1],
    [1, -1],
    [1, 1],
    [-1, 1],
  ];
  const seed = new Float32Array(count * 4 * 4);
  const corner = new Float32Array(count * 4 * 2);
  const pos = new Float32Array(count * 4 * 3);
  const idx: number[] = [];
  for (let i = 0; i < count; i++) {
    const s = [r(), r(), r(), r()];
    for (let k = 0; k < 4; k++) {
      seed.set(s, (i * 4 + k) * 4);
      corner.set(corners[k], (i * 4 + k) * 2);
    }
    const b = i * 4;
    idx.push(b, b + 1, b + 2, b, b + 2, b + 3);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(seed, 4));
  geo.setAttribute('aCorner', new THREE.BufferAttribute(corner, 2));
  geo.setIndex(idx);
  geo.boundingSphere = new THREE.Sphere(new THREE.Vector3(CHERRY.x, 1.5, CHERRY.z), 9);
  const light = new THREE.Color(1, 1, 1);
  const mat = new THREE.ShaderMaterial({
    uniforms: {
      uTime: WIND.uTime,
      uWind: WIND.uWind,
      uGust: WIND.uGust,
      uOrigin: { value: new THREE.Vector3(CHERRY.x, GROUND_Y, CHERRY.z) },
      uSpread: { value: new THREE.Vector2(CHERRY.radius * 1.05, CHERRY.height * 0.7) },
      uGround: { value: GROUND_Y + 0.02 },
      map: { value: petalTexture() },
      uColor: { value: new THREE.Color('#ffd6e2') },
      uLight: { value: light },
    },
    vertexShader: PETAL_VERT,
    fragmentShader: PETAL_FRAG,
    side: THREE.DoubleSide,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.name = 'falling-petals';
  return { mesh, setLight: (c) => light.copy(c) };
}

// ---- petals lying on the ground and the engawa ----------------------------------------------

export function buildFallenPetals(): THREE.Mesh {
  const r = rng(2024);
  const pos: number[] = [];
  const uv: number[] = [];
  const col: number[] = [];
  const c = new THREE.Color();
  const add = (x: number, y: number, z: number, s: number) => {
    const a = r() * Math.PI * 2;
    const ca = Math.cos(a) * s;
    const sa = Math.sin(a) * s;
    const tilt = (r() - 0.5) * 0.4 * s;
    const corners = [
      [-1, -1, 0, 0],
      [1, -1, 1, 0],
      [1, 1, 1, 1],
      [-1, 1, 0, 1],
    ];
    c.set(r() > 0.5 ? '#fbd5e0' : '#f4bcd0').multiplyScalar(0.88 + r() * 0.14);
    for (const o of [0, 1, 2, 0, 2, 3]) {
      const [sx, sz, u, v] = corners[o];
      pos.push(x + sx * ca - sz * sa, y + sx * tilt, z + sx * sa + sz * ca);
      uv.push(u, v);
      col.push(c.r, c.g, c.b);
    }
  };
  // a carpet under the cherry, thinning outward
  for (let i = 0; i < 5200; i++) {
    const rad = CHERRY.radius * 1.35 * Math.pow(r(), 0.7);
    const a = r() * Math.PI * 2;
    const x = CHERRY.x + Math.cos(a) * rad;
    const z = CHERRY.z + Math.sin(a) * rad;
    if (pondSdf(x, z) < 0.05 || z > ENGAWA.z0 - 0.02) continue;
    if (r() > 1.1 - rad / (CHERRY.radius * 1.35)) {
      add(x, groundHeight(x, z) + 0.008, z, 0.03 + r() * 0.015);
    }
  }
  // drifts blown onto the engawa and scattered over the garden
  for (let i = 0; i < 260; i++) {
    const x = ENGAWA.x0 + r() * (ENGAWA.x1 - ENGAWA.x0);
    const z = ENGAWA.z0 + r() * 0.9;
    add(x, 0.004, z, 0.028 + r() * 0.012);
  }
  for (let i = 0; i < 900; i++) {
    const x = POND_BOX.x0 - 1 + r() * 9;
    const z = -12.2 + r() * 8;
    if (pondSdf(x, z) < 0.05) continue;
    add(x, groundHeight(x, z) + 0.008, z, 0.028 + r() * 0.012);
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  geo.computeVertexNormals();
  const mat = new THREE.MeshLambertMaterial({ map: petalTexture(), vertexColors: true, alphaTest: 0.4, side: THREE.DoubleSide });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.name = 'fallen-petals';
  mesh.receiveShadow = true;
  return mesh;
}

// ---- fireflies / light motes at night --------------------------------------------------------

export interface Fireflies {
  points: THREE.Points;
  setNight(k: number): void;
  /** Half the drawing-buffer height in pixels (point size scale). */
  setScale(px: number): void;
}

export function buildFireflies(count: number): Fireflies {
  const r = rng(73);
  const pos = new Float32Array(count * 3);
  const seed = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    // around the pond and under the tree
    const a = r() * Math.PI * 2;
    const near = r() < 0.6;
    const cx = near ? -0.9 : CHERRY.x;
    const cz = near ? -9.1 : CHERRY.z;
    const rad = (near ? 3.2 : 2.6) * Math.sqrt(r());
    pos[i * 3] = cx + Math.cos(a) * rad;
    pos[i * 3 + 1] = GROUND_Y + 0.25 + r() * 1.4;
    pos[i * 3 + 2] = cz + Math.sin(a) * rad * 0.7;
    seed[i] = r() * 100;
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  geo.setAttribute('aSeed', new THREE.BufferAttribute(seed, 1));
  const uNight = { value: 0 };
  const uScale = { value: 500 };
  const mat = new THREE.ShaderMaterial({
    uniforms: { uTime: WIND.uTime, uNight, map: { value: glowTexture() }, uScale },
    vertexShader: /* glsl */ `
      attribute float aSeed;
      uniform float uTime;
      uniform float uScale;
      varying float vBlink;
      void main() {
        vec3 p = position;
        float s = aSeed;
        p.x += sin(uTime * 0.31 + s) * 0.45 + sin(uTime * 0.83 + s * 2.0) * 0.12;
        p.y += sin(uTime * 0.47 + s * 1.3) * 0.25;
        p.z += cos(uTime * 0.27 + s * 0.7) * 0.4;
        vBlink = pow(0.5 + 0.5 * sin(uTime * (0.9 + fract(s) * 0.8) + s * 7.0), 3.0);
        vec4 mv = modelViewMatrix * vec4(p, 1.0);
        gl_Position = projectionMatrix * mv;
        gl_PointSize = (0.2 / -mv.z) * projectionMatrix[1][1] * uScale;
      }`,
    fragmentShader: /* glsl */ `
      uniform sampler2D map;
      uniform float uNight;
      varying float vBlink;
      void main() {
        vec4 t = texture2D(map, gl_PointCoord);
        float a = t.a * vBlink * uNight;
        gl_FragColor = vec4(vec3(0.85, 1.0, 0.55) * a * 1.6, a);
      }`,
    transparent: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
  });
  const points = new THREE.Points(geo, mat);
  points.name = 'fireflies';
  points.frustumCulled = false;
  return {
    points,
    setNight(k) {
      uNight.value = k;
      points.visible = k > 0.02;
    },
    setScale(px) {
      uScale.value = px;
    },
  };
}

// ---- a white-eye (mejiro) that visits the cherry ----------------------------------------------

export interface Bird {
  group: THREE.Group;
  /** Fly in, perch on a branch for a moment, fly off. */
  visit(perch: THREE.Vector3): void;
  update(dt: number): void;
}

export function buildBird(): Bird {
  const group = new THREE.Group();
  group.name = 'mejiro';
  const body = new THREE.Group();
  const green = new THREE.MeshToonMaterial({ color: '#8fae3a' });
  const belly = new THREE.MeshToonMaterial({ color: '#e9e2b8' });
  const white = new THREE.MeshToonMaterial({ color: '#ffffff' });
  const dark = new THREE.MeshToonMaterial({ color: '#2a2622' });
  const torso = new THREE.Mesh(new THREE.SphereGeometry(0.05, 10, 8), green);
  torso.scale.set(0.85, 0.8, 1.25);
  body.add(torso);
  const chest = new THREE.Mesh(new THREE.SphereGeometry(0.042, 8, 6), belly);
  chest.position.set(0, -0.012, 0.018);
  body.add(chest);
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.034, 10, 8), green);
  head.position.set(0, 0.03, 0.05);
  body.add(head);
  for (const s of [-1, 1]) {
    const ring = new THREE.Mesh(new THREE.TorusGeometry(0.011, 0.004, 4, 10), white);
    ring.position.set(s * 0.027, 0.036, 0.062);
    ring.rotation.y = s * 1.2;
    body.add(ring);
    const eye = new THREE.Mesh(new THREE.SphereGeometry(0.006, 6, 4), dark);
    eye.position.set(s * 0.029, 0.036, 0.064);
    body.add(eye);
  }
  const beak = new THREE.Mesh(new THREE.ConeGeometry(0.008, 0.03, 5), dark);
  beak.rotation.x = Math.PI / 2;
  beak.position.set(0, 0.025, 0.09);
  body.add(beak);
  const tail = new THREE.Mesh(new THREE.BoxGeometry(0.035, 0.008, 0.06), green);
  tail.position.set(0, 0.0, -0.075);
  tail.rotation.x = 0.3;
  body.add(tail);
  const wings: THREE.Mesh[] = [];
  for (const s of [-1, 1]) {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute([0, 0, 0.03, s * 0.11, 0, -0.01, 0, 0, -0.05], 3));
    g.computeVertexNormals();
    const w = new THREE.Mesh(g, new THREE.MeshToonMaterial({ color: '#7a9a30', side: THREE.DoubleSide }));
    w.position.set(s * 0.03, 0.02, 0);
    body.add(w);
    wings.push(w);
  }
  group.add(body);
  group.visible = false;

  let t = -1;
  const dur = 9;
  const from = new THREE.Vector3();
  const to = new THREE.Vector3();
  const away = new THREE.Vector3();
  const p = new THREE.Vector3();
  const prev = new THREE.Vector3();
  return {
    group,
    visit(perch) {
      if (t >= 0) return;
      t = 0;
      to.copy(perch).add(new THREE.Vector3(0, 0.06, 0));
      from.set(perch.x - 7, perch.y + 1.5, perch.z - 5);
      away.set(perch.x + 6, perch.y + 2.2, perch.z + 4);
      group.visible = true;
      group.position.copy(from);
    },
    update(dt) {
      if (t < 0) return;
      t += dt;
      prev.copy(group.position);
      let flying = true;
      if (t < 2.5) {
        const k = t / 2.5;
        const e = 1 - (1 - k) * (1 - k);
        p.lerpVectors(from, to, e);
        p.y += Math.sin(k * Math.PI) * 0.6;
      } else if (t < 6.5) {
        flying = false;
        p.copy(to);
        // hop and peck
        p.y += Math.abs(Math.sin((t - 2.5) * 3.2)) * 0.03 * (Math.sin(t * 1.3) > 0.3 ? 1 : 0);
        body.rotation.y = Math.sin(t * 1.7) * 0.8;
      } else {
        const k = (t - 6.5) / 2.5;
        p.lerpVectors(to, away, k * k);
        p.y += Math.sin(k * Math.PI) * 0.4;
      }
      group.position.copy(p);
      if (flying) {
        const d = p.clone().sub(prev);
        if (d.lengthSq() > 1e-8) group.rotation.y = Math.atan2(d.x, d.z);
        body.rotation.y = 0;
        const flap = Math.sin(t * 38) * 0.9;
        wings[0].rotation.z = flap;
        wings[1].rotation.z = -flap;
      } else {
        wings[0].rotation.z = 0.15;
        wings[1].rotation.z = -0.15;
      }
      if (t > dur) {
        t = -1;
        group.visible = false;
      }
    },
  };
}

// ---- wind chime (fūyui) under the eave ---------------------------------------------------

export interface WindChime {
  group: THREE.Group;
  ring(): void;
  update(dt: number): void;
}

export function buildWindChime(at: THREE.Vector3): WindChime {
  const group = new THREE.Group();
  group.name = 'furin';
  group.position.copy(at);
  const pivot = new THREE.Group();
  group.add(pivot);
  const glass = new THREE.MeshToonMaterial({ color: '#cfe8f2', transparent: true, opacity: 0.75 });
  const bell = new THREE.Mesh(new THREE.SphereGeometry(0.055, 14, 8, 0, Math.PI * 2, 0, Math.PI * 0.55), glass);
  bell.position.y = -0.08;
  pivot.add(bell);
  const band = new THREE.Mesh(new THREE.TorusGeometry(0.045, 0.006, 4, 16), new THREE.MeshToonMaterial({ color: '#d9534a' }));
  band.rotation.x = Math.PI / 2;
  band.position.y = -0.1;
  pivot.add(band);
  const string = new THREE.Mesh(new THREE.CylinderGeometry(0.002, 0.002, 0.3, 4), new THREE.MeshToonMaterial({ color: '#c94a3f' }));
  string.position.y = -0.2;
  pivot.add(string);
  const strip = new THREE.Mesh(new THREE.PlaneGeometry(0.06, 0.18), new THREE.MeshToonMaterial({ color: '#f5e7b6', side: THREE.DoubleSide }));
  strip.position.y = -0.4;
  pivot.add(strip);
  let excite = 0;
  let t = 0;
  return {
    group,
    ring() {
      excite = 1;
    },
    update(dt) {
      t += dt;
      excite = Math.max(0, excite - dt * 0.25);
      const w = WIND.uWind.value;
      const base = 0.08 + w.length() * 0.6 + WIND.uGust.value * 0.4;
      const amp = base + excite * 0.5;
      pivot.rotation.x = Math.sin(t * 2.3) * amp * 0.5 + w.y * 0.6;
      pivot.rotation.z = Math.sin(t * 1.7 + 1) * amp * 0.35 - w.x * 0.6;
      strip.rotation.y = Math.sin(t * 3.1) * (0.4 + amp);
    },
  };
}
