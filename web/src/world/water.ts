import * as THREE from 'three';
import { POND_BOX, WATER_Y, pondSdf } from './plan';
import { rng } from './textures';

/**
 * The koi pond: a water surface with a real planar reflection (only objects on
 * the REFLECT layer are drawn into it, at reduced resolution), wind ripples,
 * event ripple rings, a shore mask baked from the pond shape, koi that wander
 * and gather when fed, and petals floating on the surface.
 */

/** Layer of everything the pond reflects (not 1 or 2: three uses those for the XR eyes). */
export const REFLECT_LAYER = 4;
const MAX_RIPPLES = 10;

/** Pond mask: R = distance to the shore (0 at the shore .. 1 at >= 1 m inside). */
function pondMask(): THREE.DataTexture {
  const N = 192;
  const data = new Uint8Array(N * N * 4);
  for (let j = 0; j < N; j++) {
    for (let i = 0; i < N; i++) {
      const x = POND_BOX.x0 + ((i + 0.5) / N) * (POND_BOX.x1 - POND_BOX.x0);
      const z = POND_BOX.z0 + ((j + 0.5) / N) * (POND_BOX.z1 - POND_BOX.z0);
      const sd = pondSdf(x, z);
      const v = THREE.MathUtils.clamp(-sd, 0, 1);
      const k = (j * N + i) * 4;
      data[k] = Math.round(v * 255);
      data[k + 1] = sd < 0.05 ? 255 : 0;
      data[k + 2] = 0;
      data[k + 3] = 255;
    }
  }
  const t = new THREE.DataTexture(data, N, N, THREE.RGBAFormat);
  t.magFilter = THREE.LinearFilter;
  t.minFilter = THREE.LinearFilter;
  t.needsUpdate = true;
  return t;
}

const WATER_VERT = /* glsl */ `
uniform mat4 textureMatrix;
varying vec4 vReflUv;
varying vec3 vWorld;
#include <fog_pars_vertex>
void main() {
  vec4 world = modelMatrix * vec4(position, 1.0);
  vWorld = world.xyz;
  vReflUv = textureMatrix * vec4(position, 1.0);
  vec4 mvPosition = viewMatrix * world;
  gl_Position = projectionMatrix * mvPosition;
  #include <fog_vertex>
}
`;

const WATER_FRAG = /* glsl */ `
uniform sampler2D tReflect;
uniform sampler2D tMask;
uniform vec4 uBox;          // x0, z0, 1/w, 1/d (site frame)
uniform vec2 uOrigin;       // the site's origin in world space (x, z)
uniform float uTime;
uniform vec2 uWind;
uniform vec3 uSkyTop;
uniform vec3 uSkyLow;
uniform vec3 uShallow;
uniform vec3 uDeep;
uniform vec3 uSunDir;
uniform vec3 uSunColor;
uniform float uDay;
uniform vec4 uRipples[${MAX_RIPPLES}]; // x, z, start time, strength
uniform float uReflect;
varying vec4 vReflUv;
varying vec3 vWorld;
#include <fog_pars_fragment>

float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float vnoise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
}
float waves(vec2 p) {
  vec2 w = uWind * 3.0;
  float h = vnoise(p * 1.6 + w * uTime * 0.3) * 0.65;
  h += vnoise(p * 3.7 - vec2(uTime * 0.17, uTime * 0.11)) * 0.35;
  return h;
}

void main() {
  // the mask, waves and ripples live in the site's frame (the plot may sit anywhere in the world)
  vec2 p = vWorld.xz - uOrigin;
  vec2 muv = (p - uBox.xy) * uBox.zw;
  vec4 mask = texture2D(tMask, muv);
  float inside = mask.r;
  // surface normal from noise waves plus ripple rings
  float e = 0.05;
  float h0 = waves(p);
  vec2 grad = vec2(waves(p + vec2(e, 0.0)) - h0, waves(p + vec2(0.0, e)) - h0) / e;
  grad *= 0.022 + length(uWind) * 0.05;
  float ring = 0.0;
  for (int i = 0; i < ${MAX_RIPPLES}; i++) {
    vec4 r = uRipples[i];
    float age = uTime - r.z;
    if (r.w <= 0.0 || age < 0.0 || age > 3.5) continue;
    vec2 d = p - r.xy;
    float dist = length(d);
    float radius = age * 0.42;
    float band = exp(-pow((dist - radius) * 9.0, 2.0));
    float amp = r.w * (1.0 - age / 3.5) * band;
    grad += normalize(d + 1e-4) * sin((dist - radius) * 40.0) * amp * 0.9;
    ring += amp;
  }
  vec3 n = normalize(vec3(-grad.x, 1.0, -grad.y));
  vec3 viewDir = normalize(cameraPosition - vWorld);
  float ndv = clamp(dot(n, viewDir), 0.0, 1.0);
  float fres = 0.32 + 0.68 * pow(1.0 - ndv, 2.2);

  // reflection (scene on the reflect layer; sky where nothing was drawn)
  vec2 ruv = vReflUv.xy / vReflUv.w + n.xz * 0.03;
  vec2 px = 1.2 / vec2(textureSize(tReflect, 0));
  vec4 refl = texture(tReflect, ruv, 1.0) * 0.4
    + texture(tReflect, ruv + vec2(px.x, 0.0), 1.0) * 0.15
    + texture(tReflect, ruv - vec2(px.x, 0.0), 1.0) * 0.15
    + texture(tReflect, ruv + vec2(0.0, px.y), 1.0) * 0.15
    + texture(tReflect, ruv - vec2(0.0, px.y), 1.0) * 0.15;
  vec3 r = reflect(-viewDir, n);
  vec3 sky = mix(uSkyLow, uSkyTop, smoothstep(0.0, 0.7, r.y));
  vec3 reflCol = mix(sky, refl.rgb, refl.a * uReflect);

  // body colour: shallow at the edges, deep in the middle
  vec3 body = mix(uShallow, uDeep, smoothstep(0.0, 0.85, inside));
  vec3 col = mix(body, reflCol, fres);
  // sun glint
  float spec = pow(max(dot(r, normalize(uSunDir)), 0.0), 220.0) * uDay;
  col += uSunColor * spec * 2.5;
  // soft light rim along the shore and on the rings
  col += vec3(0.9, 0.95, 1.0) * (smoothstep(0.08, 0.0, inside) * 0.12 + ring * 0.25) * (0.3 + 0.7 * uDay);
  float alpha = mix(0.7, 0.97, fres) * smoothstep(0.0, 0.05, inside + 0.02);
  gl_FragColor = vec4(col, alpha);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
  #include <fog_fragment>
}
`;

// ---- koi -----------------------------------------------------------------------------

const KOI_PATTERNS = [
  { base: '#f7f2ea', spots: '#e04a2a', dark: false }, // kohaku
  { base: '#f4a235', spots: '#f7d070', dark: false }, // yamabuki-ish orange
  { base: '#f7f2ea', spots: '#e04a2a', dark: true }, // showa / sanke
  { base: '#e8e4dc', spots: '#d84a32', dark: false },
  { base: '#e2702e', spots: '#f6efe2', dark: false },
  { base: '#f2efe8', spots: '#202020', dark: false }, // shiro utsuri
  { base: '#f3c64f', spots: '#f7f2ea', dark: false },
  { base: '#f7f2ea', spots: '#e85a35', dark: true },
  { base: '#d9532c', spots: '#f6efe2', dark: true },
];

function koiAtlas(): THREE.CanvasTexture {
  // 3x3 tiles, each a top-down skin (head at +v)
  const T = 96;
  const c = document.createElement('canvas');
  c.width = c.height = T * 3;
  const g = c.getContext('2d')!;
  const r = rng(55);
  KOI_PATTERNS.forEach((p, i) => {
    const ox = (i % 3) * T;
    const oy = Math.floor(i / 3) * T;
    g.fillStyle = p.base;
    g.fillRect(ox, oy, T, T);
    g.fillStyle = p.spots;
    for (let k = 0; k < 4; k++) {
      g.beginPath();
      g.ellipse(ox + T * (0.3 + r() * 0.4), oy + T * (0.15 + r() * 0.7), T * (0.12 + r() * 0.16), T * (0.08 + r() * 0.12), r() * 3, 0, Math.PI * 2);
      g.fill();
    }
    if (p.dark) {
      g.fillStyle = '#1f1f22';
      for (let k = 0; k < 4; k++) {
        g.beginPath();
        g.ellipse(ox + T * (0.25 + r() * 0.5), oy + T * (0.2 + r() * 0.6), T * (0.05 + r() * 0.08), T * (0.04 + r() * 0.07), r() * 3, 0, Math.PI * 2);
        g.fill();
      }
    }
  });
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

/** Koi body: a spindle along +z (head) with a tail fan and two pectoral fins. */
function koiGeometry(): THREE.BufferGeometry {
  const pos: number[] = [];
  const uv: number[] = [];
  const bend: number[] = [];
  const idx: number[] = [];
  const L = 0.42;
  const ring = 8;
  const rows = 10;
  for (let i = 0; i <= rows; i++) {
    const t = i / rows; // 0 = tail end of the body, 1 = nose
    const z = (t - 0.62) * L;
    const w = Math.sin(Math.PI * Math.pow(t, 0.75)) * 0.055 + 0.006;
    const h = w * 0.8;
    for (let k = 0; k < ring; k++) {
      const a = (k / ring) * Math.PI * 2;
      pos.push(Math.cos(a) * w, Math.sin(a) * h, z);
      uv.push(0.5 + Math.cos(a) * 0.45 * (Math.sin(a) > 0 ? 1 : 0.4), t * 0.9 + 0.05);
      bend.push(1 - t);
    }
  }
  for (let i = 0; i < rows; i++) {
    for (let k = 0; k < ring; k++) {
      const a = i * ring + k;
      const b = i * ring + ((k + 1) % ring);
      idx.push(a, b, a + ring, b, b + ring, a + ring);
    }
  }
  const tail = pos.length / 3;
  const tz = -0.62 * L;
  // tail fan (two triangles, a little forked)
  const fan = [
    [0, 0, tz + 0.01],
    [-0.07, 0.0, tz - 0.12],
    [0, 0.0, tz - 0.07],
    [0.07, 0.0, tz - 0.12],
  ];
  for (const [x, y, z] of fan) {
    pos.push(x, y, z);
    uv.push(0.5, 0.02);
    bend.push(1.25);
  }
  idx.push(tail, tail + 1, tail + 2, tail, tail + 2, tail + 3, tail, tail + 2, tail + 1, tail, tail + 3, tail + 2);
  // pectoral fins
  const fin = pos.length / 3;
  for (const s of [-1, 1]) {
    pos.push(s * 0.04, -0.01, 0.06, s * 0.1, -0.02, 0.02, s * 0.045, -0.01, 0.0);
    uv.push(0.5, 0.7, 0.5, 0.7, 0.5, 0.7);
    bend.push(0.3, 0.3, 0.3);
  }
  idx.push(fin, fin + 1, fin + 2, fin, fin + 2, fin + 1, fin + 3, fin + 4, fin + 5, fin + 3, fin + 5, fin + 4);
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  g.setAttribute('aBend', new THREE.Float32BufferAttribute(bend, 1));
  g.setIndex(idx);
  g.computeVertexNormals();
  return g;
}

interface Koi {
  pos: THREE.Vector3;
  heading: number;
  speed: number;
  target: THREE.Vector2;
  depth: number;
  phase: number;
  size: number;
  /** Jump animation (koi_splash): time since the jump started, or -1. */
  jump: number;
}

export interface Pond {
  group: THREE.Group;
  water: THREE.Mesh;
  setSky(top: THREE.Color, low: THREE.Color, day: number, sunDir: THREE.Vector3, sunColor: THREE.Color): void;
  /** Koi gather near a point (the feeder's side) for a while. */
  feed(at?: THREE.Vector2): void;
  /** A koi jumps somewhere. */
  splash(): void;
  /** A ring at a point (petal landing, ...). */
  ripple(x: number, z: number, strength?: number): void;
  /** Planar reflection strength (0 skips the reflection pass, e.g. in the studio view). */
  setReflect(k: number): void;
  /** Reflection resolution scale (0 = none: the water reflects only the sky) and MSAA samples. */
  setReflectQuality(scale: number, samples: number): void;
  /** World position (x, z) of the site's origin, for the shader's site-frame coordinates. */
  setOrigin(x: number, z: number): void;
  update(dt: number, time: number): void;
  dispose(): void;
}

export function buildPond(renderer: THREE.WebGLRenderer | null): Pond {
  const group = new THREE.Group();
  group.name = 'pond';
  const w = POND_BOX.x1 - POND_BOX.x0;
  const d = POND_BOX.z1 - POND_BOX.z0;
  const cx = (POND_BOX.x0 + POND_BOX.x1) / 2;
  const cz = (POND_BOX.z0 + POND_BOX.z1) / 2;

  // ---- reflection target -----------------------------------------------------------
  // mipmapped, so the dense blossoms reflect as a soft image instead of aliasing at a distance
  const makeTarget = (samples: number) =>
    new THREE.WebGLRenderTarget(512, 512, {
      type: THREE.HalfFloatType,
      samples,
      generateMipmaps: true,
      minFilter: THREE.LinearMipmapLinearFilter,
    });
  let rt = makeTarget(2);
  /** Reflection resolution (fraction of the drawing buffer; 0 = no reflection pass) and the view's own weight. */
  let reflectScale = 0.4;
  let viewReflect = 1;
  const textureMatrix = new THREE.Matrix4();
  const ripples = Array.from({ length: MAX_RIPPLES }, () => new THREE.Vector4(0, 0, -100, 0));
  let rippleNext = 0;
  const uniforms = {
    tReflect: { value: rt.texture },
    tMask: { value: pondMask() },
    uBox: { value: new THREE.Vector4(POND_BOX.x0, POND_BOX.z0, 1 / w, 1 / d) },
    uOrigin: { value: new THREE.Vector2(0, 0) },
    uTime: { value: 0 },
    uWind: { value: new THREE.Vector2(0.2, 0.1) },
    uSkyTop: { value: new THREE.Color('#9cc6ea') },
    uSkyLow: { value: new THREE.Color('#e8eef5') },
    uShallow: { value: new THREE.Color('#6f9a86') },
    uDeep: { value: new THREE.Color('#2c5257') },
    uSunDir: { value: new THREE.Vector3(0.4, 0.7, -0.4).normalize() },
    uSunColor: { value: new THREE.Color('#fff2dc') },
    uDay: { value: 1 },
    uRipples: { value: ripples },
    textureMatrix: { value: textureMatrix },
    uReflect: { value: 1 },
    ...THREE.UniformsLib.fog,
  };
  const mat = new THREE.ShaderMaterial({
    uniforms,
    vertexShader: WATER_VERT,
    fragmentShader: WATER_FRAG,
    transparent: true,
    fog: true,
  });
  mat.name = 'water';
  const water = new THREE.Mesh(new THREE.PlaneGeometry(w, d), mat);
  water.rotation.x = -Math.PI / 2;
  water.position.set(cx, WATER_Y, cz);
  water.name = 'water';
  water.renderOrder = 0;
  group.add(water);

  // reflection rendering (adapted from three's Reflector, with a layer mask and no shadow refresh).
  // While immersed it runs once per eye: `camera` is that eye (with its viewport in the stereo framebuffer).
  const reflCam = new THREE.PerspectiveCamera();
  reflCam.layers.set(REFLECT_LAYER);
  const plane = new THREE.Plane();
  const clip = new THREE.Vector4();
  const q = new THREE.Vector4();
  const normal = new THREE.Vector3(0, 1, 0);
  const mirrorPos = new THREE.Vector3();
  const camPos = new THREE.Vector3();
  const rot = new THREE.Matrix4();
  const lookAt = new THREE.Vector3();
  const view = new THREE.Vector3();
  const target = new THREE.Vector3();
  const size = new THREE.Vector2();
  water.onBeforeRender = (r, scene, camera) => {
    if (!renderer || r !== renderer || uniforms.uReflect.value < 0.01 || reflectScale <= 0) return;
    const cam = camera as THREE.PerspectiveCamera & { viewport?: THREE.Vector4 };
    mirrorPos.setFromMatrixPosition(water.matrixWorld);
    camPos.setFromMatrixPosition(cam.matrixWorld);
    view.subVectors(mirrorPos, camPos);
    if (view.dot(normal) > 0) return;
    view.reflect(normal).negate().add(mirrorPos);
    rot.extractRotation(cam.matrixWorld);
    lookAt.set(0, 0, -1).applyMatrix4(rot).add(camPos);
    target.subVectors(mirrorPos, lookAt).reflect(normal).negate().add(mirrorPos);
    reflCam.position.copy(view);
    reflCam.up.set(0, 1, 0).applyMatrix4(rot).reflect(normal);
    reflCam.lookAt(target);
    reflCam.far = cam.far;
    reflCam.updateMatrixWorld();
    reflCam.projectionMatrix.copy(cam.projectionMatrix);
    textureMatrix.set(0.5, 0, 0, 0.5, 0, 0.5, 0, 0.5, 0, 0, 0.5, 0.5, 0, 0, 0, 1);
    textureMatrix.multiply(reflCam.projectionMatrix).multiply(reflCam.matrixWorldInverse).multiply(water.matrixWorld);
    plane.setFromNormalAndCoplanarPoint(normal, mirrorPos).applyMatrix4(reflCam.matrixWorldInverse);
    clip.set(plane.normal.x, plane.normal.y, plane.normal.z, plane.constant);
    const pm = reflCam.projectionMatrix;
    q.x = (Math.sign(clip.x) + pm.elements[8]) / pm.elements[0];
    q.y = (Math.sign(clip.y) + pm.elements[9]) / pm.elements[5];
    q.z = -1;
    q.w = (1 + pm.elements[10]) / pm.elements[14];
    clip.multiplyScalar(2 / clip.dot(q));
    pm.elements[2] = clip.x;
    pm.elements[6] = clip.y;
    pm.elements[10] = clip.z + 1 - 0.003;
    pm.elements[14] = clip.w;
    // a fraction of the view's size is plenty for a rippled reflection (in XR: one eye, not the stereo buffer)
    const vp = cam.viewport;
    if (vp && r.xr.isPresenting) size.set(vp.z, vp.w);
    else r.getDrawingBufferSize(size);
    const tw = Math.max(192, Math.round(size.x * reflectScale));
    const th = Math.max(192, Math.round(size.y * reflectScale));
    if (rt.width !== tw || rt.height !== th) rt.setSize(tw, th);
    water.visible = false;
    const prevTarget = r.getRenderTarget();
    const prevShadow = r.shadowMap.autoUpdate;
    const prevClear = r.getClearAlpha();
    const prevXR = r.xr.enabled;
    // the sky is drawn by the shader where nothing was reflected (an XR background would cover it)
    const prevBackground = scene.background;
    // a nested render with XR on would swap in the XR camera and overwrite the eyes' poses and layers
    r.xr.enabled = false;
    scene.background = null;
    r.shadowMap.autoUpdate = false;
    r.setRenderTarget(rt);
    r.setClearAlpha(0);
    r.state.buffers.depth.setMask(true);
    r.clear();
    r.render(scene, reflCam);
    r.setClearAlpha(prevClear);
    r.shadowMap.autoUpdate = prevShadow;
    scene.background = prevBackground;
    r.xr.enabled = prevXR;
    r.setRenderTarget(prevTarget);
    // the eye's own part of the framebuffer (setRenderTarget reset the viewport to the whole target)
    if (vp) r.state.viewport(vp);
    water.visible = true;
  };

  // ---- koi ----------------------------------------------------------------------------
  const r = rng(808);
  const N = KOI_PATTERNS.length;
  const koiGeo = koiGeometry();
  const tile = new Float32Array(N * 2);
  const bendPhase = new Float32Array(N * 2);
  for (let i = 0; i < N; i++) {
    tile[i * 2] = (i % 3) / 3;
    tile[i * 2 + 1] = 1 - (Math.floor(i / 3) + 1) / 3;
  }
  koiGeo.setAttribute('aTile', new THREE.InstancedBufferAttribute(tile, 2));
  const bendAttr = new THREE.InstancedBufferAttribute(bendPhase, 2);
  bendAttr.setUsage(THREE.DynamicDrawUsage);
  koiGeo.setAttribute('aSwim', bendAttr);
  const koiMat = new THREE.MeshToonMaterial({ map: koiAtlas() });
  koiMat.onBeforeCompile = (shader) => {
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nattribute float aBend;\nattribute vec2 aTile;\nattribute vec2 aSwim;')
      .replace('#include <uv_vertex>', '#include <uv_vertex>\nvMapUv = vMapUv / 3.0 + aTile;')
      .replace(
        '#include <begin_vertex>',
        `#include <begin_vertex>
        float wig = sin(aSwim.x - position.z * 14.0) * aBend * aBend * (0.035 + aSwim.y * 0.03);
        transformed.x += wig;`,
      );
  };
  koiMat.customProgramCacheKey = () => 'koi';
  const koiMesh = new THREE.InstancedMesh(koiGeo, koiMat, N);
  koiMesh.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
  koiMesh.frustumCulled = false;
  koiMesh.name = 'koi';
  group.add(koiMesh);
  const koi: Koi[] = [];
  const randomPoint = (out: THREE.Vector2, margin = 0.45) => {
    for (let k = 0; k < 60; k++) {
      const x = POND_BOX.x0 + r() * w;
      const z = POND_BOX.z0 + r() * d;
      if (pondSdf(x, z) < -margin) return out.set(x, z);
    }
    return out.set(0.35, -9.25);
  };
  for (let i = 0; i < N; i++) {
    const p = randomPoint(new THREE.Vector2());
    koi.push({
      pos: new THREE.Vector3(p.x, WATER_Y - 0.12, p.y),
      heading: r() * Math.PI * 2,
      speed: 0.12,
      target: randomPoint(new THREE.Vector2()),
      depth: 0.08 + r() * 0.12,
      phase: r() * 10,
      size: 0.8 + r() * 0.45,
      jump: -1,
    });
  }
  let feedUntil = 0;
  const feedAt = new THREE.Vector2();
  let time = 0;
  const m4 = new THREE.Matrix4();
  const qk = new THREE.Quaternion();
  const sc = new THREE.Vector3();
  const euler = new THREE.Euler();

  const addRipple = (x: number, z: number, strength = 1) => {
    ripples[rippleNext].set(x, z, time, strength);
    rippleNext = (rippleNext + 1) % MAX_RIPPLES;
  };

  // ---- floating petals ---------------------------------------------------------------------
  const petals = floatingPetals(r);
  group.add(petals.mesh);

  const pond: Pond = {
    group,
    water,
    setSky(top, low, day, sunDir, sunColor) {
      uniforms.uSkyTop.value.copy(top);
      uniforms.uSkyLow.value.copy(low);
      uniforms.uDay.value = day;
      uniforms.uSunDir.value.copy(sunDir);
      uniforms.uSunColor.value.copy(sunColor);
      const night = 1 - THREE.MathUtils.smoothstep(day, 0.05, 0.6);
      uniforms.uShallow.value.set('#6f9a86').lerp(new THREE.Color('#1d2c3a'), night);
      uniforms.uDeep.value.set('#2c5257').lerp(new THREE.Color('#0b1420'), night);
    },
    feed(at) {
      feedUntil = time + 10;
      if (at) feedAt.copy(at);
      else feedAt.set(-0.55, -7.65);
      // keep the point a little inside the water
      for (let k = 0; k < 20 && pondSdf(feedAt.x, feedAt.y) > -0.35; k++) feedAt.lerp(new THREE.Vector2(0.35, -9.25), 0.12);
      for (let k = 0; k < 4; k++) addRipple(feedAt.x + (r() - 0.5) * 0.4, feedAt.y + (r() - 0.5) * 0.4, 0.8);
    },
    splash() {
      const k = koi[Math.floor(r() * koi.length)];
      if (k.jump >= 0) return;
      k.jump = 0;
    },
    ripple: addRipple,
    setReflect(k) {
      viewReflect = k;
      uniforms.uReflect.value = reflectScale > 0 ? k : 0;
    },
    setOrigin(x, z) {
      uniforms.uOrigin.value.set(x, z);
    },
    setReflectQuality(scale, samples) {
      reflectScale = scale;
      if (samples !== rt.samples) {
        rt.dispose();
        rt = makeTarget(samples);
        uniforms.tReflect.value = rt.texture;
      }
      uniforms.uReflect.value = scale > 0 ? viewReflect : 0;
    },
    update(dt, t) {
      time = t;
      uniforms.uTime.value = t;
      const feeding = time < feedUntil;
      for (let i = 0; i < koi.length; i++) {
        const k = koi[i];
        const goal = feeding ? feedAt : k.target;
        let gx = goal.x;
        let gz = goal.y;
        if (feeding) {
          // crowd around the food, not on one spot
          gx += Math.cos(i * 2.4 + time * 0.8) * 0.28;
          gz += Math.sin(i * 2.4 + time * 0.8) * 0.22;
        }
        const dx = gx - k.pos.x;
        const dz = gz - k.pos.z;
        const dist = Math.hypot(dx, dz);
        if (!feeding && dist < 0.3) randomPoint(k.target);
        const want = Math.atan2(dx, dz);
        let err = want - k.heading;
        err = Math.atan2(Math.sin(err), Math.cos(err));
        k.heading += THREE.MathUtils.clamp(err, -1.6 * dt, 1.6 * dt);
        const vMax = feeding ? (dist > 0.35 ? 0.42 : 0.08) : 0.11 + 0.05 * Math.sin(time * 0.3 + k.phase);
        k.speed += (vMax - k.speed) * Math.min(1, dt * 1.5);
        const nx = k.pos.x + Math.sin(k.heading) * k.speed * dt;
        const nz = k.pos.z + Math.cos(k.heading) * k.speed * dt;
        if (pondSdf(nx, nz) < -0.22) {
          k.pos.x = nx;
          k.pos.z = nz;
        } else {
          k.heading += dt * 2.5;
          if (!feeding) randomPoint(k.target);
        }
        // depth: rise to the surface for food
        const depth = feeding && dist < 0.6 ? 0.025 : k.depth;
        let y = THREE.MathUtils.lerp(k.pos.y, WATER_Y - depth, Math.min(1, dt * 1.2));
        let pitch = 0;
        if (k.jump >= 0) {
          k.jump += dt;
          const jt = k.jump / 0.9;
          if (jt >= 1) {
            k.jump = -1;
            addRipple(k.pos.x + Math.sin(k.heading) * 0.15, k.pos.z + Math.cos(k.heading) * 0.15, 1.4);
          } else {
            if (k.jump < dt * 1.5) addRipple(k.pos.x, k.pos.z, 1.2);
            y = WATER_Y - 0.05 + Math.sin(jt * Math.PI) * 0.32;
            pitch = (0.5 - jt) * 2.2;
          }
        }
        k.pos.y = y;
        if (feeding && dist < 0.5 && r() < dt * 0.8) addRipple(k.pos.x, k.pos.z, 0.45);
        const swim = feeding ? 9 : 5 + k.speed * 20;
        k.phase += dt * swim;
        bendPhase[i * 2] = k.phase;
        bendPhase[i * 2 + 1] = feeding ? 1 : 0;
        euler.set(-pitch, k.heading, 0, 'YXZ');
        qk.setFromEuler(euler);
        sc.setScalar(k.size);
        m4.compose(k.pos, qk, sc);
        koiMesh.setMatrixAt(i, m4);
      }
      koiMesh.instanceMatrix.needsUpdate = true;
      bendAttr.needsUpdate = true;
      petals.update(t);
    },
    dispose() {
      rt.dispose();
    },
  };
  return pond;
}

/** Petals drifting on the water (static positions with a slow shader drift). */
function floatingPetals(r: () => number): { mesh: THREE.Mesh; update(t: number): void } {
  const pos: number[] = [];
  const uv: number[] = [];
  const seed: number[] = [];
  const col: number[] = [];
  const c = new THREE.Color();
  let n = 0;
  for (let tries = 0; tries < 6000 && n < 240; tries++) {
    const x = POND_BOX.x0 + r() * (POND_BOX.x1 - POND_BOX.x0);
    const z = POND_BOX.z0 + r() * (POND_BOX.z1 - POND_BOX.z0);
    const sd = pondSdf(x, z);
    if (sd > -0.08) continue;
    // more petals under the tree's side of the pond and along the shore (drifts collect there)
    const keep = 0.25 + 0.5 * Math.exp(-((x - 1.2) ** 2 + (z + 7.8) ** 2) / 4) + 0.35 * Math.exp(-((sd + 0.15) ** 2) / 0.03);
    if (r() > keep) continue;
    const s = 0.03 + r() * 0.015;
    const a = r() * Math.PI * 2;
    const ca = Math.cos(a) * s;
    const sa = Math.sin(a) * s;
    const y = WATER_Y + 0.006;
    const corners = [
      [-1, -1, 0, 0],
      [1, -1, 1, 0],
      [1, 1, 1, 1],
      [-1, 1, 0, 1],
    ];
    const order = [0, 1, 2, 0, 2, 3];
    c.set(r() > 0.5 ? '#fbd3df' : '#f6bccd').multiplyScalar(0.92 + r() * 0.1);
    const ph = r() * 100;
    for (const o of order) {
      const [sx, sz, u, v] = corners[o];
      pos.push(x + sx * ca - sz * sa, y, z + sx * sa + sz * ca);
      uv.push(u, v);
      seed.push(ph, x, z);
      col.push(c.r, c.g, c.b);
    }
    n++;
  }
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  geo.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
  geo.setAttribute('color', new THREE.Float32BufferAttribute(col, 3));
  geo.setAttribute('aSeed', new THREE.Float32BufferAttribute(seed, 3));
  geo.computeVertexNormals();
  const uTime = { value: 0 };
  const mat = new THREE.MeshLambertMaterial({ map: petalTexture(), vertexColors: true, alphaTest: 0.4, side: THREE.DoubleSide });
  mat.onBeforeCompile = (shader) => {
    shader.uniforms.uTime = uTime;
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nattribute vec3 aSeed;\nuniform float uTime;')
      .replace(
        '#include <begin_vertex>',
        `#include <begin_vertex>
        float ph = aSeed.x;
        transformed.x += sin(uTime * 0.05 + ph) * 0.18 + sin(uTime * 0.13 + ph * 1.7) * 0.05;
        transformed.z += cos(uTime * 0.045 + ph * 1.3) * 0.16;`,
      );
  };
  mat.customProgramCacheKey = () => 'floating-petals';
  const mesh = new THREE.Mesh(geo, mat);
  mesh.name = 'floating-petals';
  mesh.receiveShadow = true;
  return {
    mesh,
    update(t) {
      uTime.value = t;
    },
  };
}

let petalTex: THREE.CanvasTexture | null = null;
/** One sakura petal with its notched tip (white; vertex colour tints it). */
export function petalTexture(): THREE.CanvasTexture {
  if (petalTex) return petalTex;
  const c = document.createElement('canvas');
  c.width = c.height = 64;
  const g = c.getContext('2d')!;
  const grad = g.createLinearGradient(32, 60, 32, 4);
  grad.addColorStop(0, '#f0a8bf');
  grad.addColorStop(0.3, '#fde9ef');
  grad.addColorStop(1, '#ffffff');
  g.fillStyle = grad;
  g.beginPath();
  g.moveTo(32, 62);
  g.bezierCurveTo(8, 48, 6, 14, 22, 4);
  g.lineTo(32, 12);
  g.lineTo(42, 4);
  g.bezierCurveTo(58, 14, 56, 48, 32, 62);
  g.fill();
  petalTex = new THREE.CanvasTexture(c);
  petalTex.colorSpace = THREE.SRGBColorSpace;
  return petalTex;
}
