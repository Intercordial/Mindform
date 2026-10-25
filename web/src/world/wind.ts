import * as THREE from 'three';

/**
 * One wind for the whole garden: weeping branches, bamboo, grass, falling
 * petals and the wind chime all read these uniforms, so a gust moves
 * everything together.
 */
export const WIND = {
  uTime: { value: 0 },
  /** Horizontal wind direction scaled by its strength. */
  uWind: { value: new THREE.Vector2(0.2, 0.12) },
  /** 0 = calm .. 1 = strong gust (petal_gust raises it for a few seconds). */
  uGust: { value: 0 },
};

let gustTarget = 0;
let gustHold = 0;

/** Start a gust (decays by itself). */
export function gust(strength = 1, seconds = 5): void {
  gustTarget = Math.max(gustTarget, strength);
  gustHold = Math.max(gustHold, seconds);
}

export function updateWind(dt: number): void {
  WIND.uTime.value += dt;
  const t = WIND.uTime.value;
  // a slowly wandering breeze
  const a = 0.55 + 0.35 * Math.sin(t * 0.031) + 0.15 * Math.sin(t * 0.17);
  const s = 0.2 + 0.06 * Math.sin(t * 0.11 + 1.3) + 0.04 * Math.sin(t * 0.47);
  WIND.uWind.value.set(Math.cos(a) * s, Math.sin(a) * s);
  if (gustHold > 0) gustHold -= dt;
  else gustTarget = 0;
  const g = WIND.uGust.value;
  WIND.uGust.value = g + (gustTarget - g) * (1 - Math.exp(-(gustTarget > g ? 2.5 : 0.6) * dt));
}

/** GLSL: displacement of a swaying vertex (weight w grows toward a branch tip). */
export const SWAY_GLSL = /* glsl */ `
uniform float uTime;
uniform vec2 uWind;
uniform float uGust;
vec3 swayOffset(vec3 p, float w, float phase) {
  float t = uTime;
  float s = sin(t * 0.83 + phase + p.x * 0.31) * 0.55 + sin(t * 1.87 + phase * 1.7 + p.z * 0.47) * 0.22;
  float g = uGust * (0.75 + 0.35 * sin(t * 2.9 + phase * 0.7));
  vec2 perp = vec2(-uWind.y, uWind.x);
  vec2 off = uWind * (s + 0.4 + g * 3.0) + perp * sin(t * 1.27 + phase * 2.3) * 0.4;
  return vec3(off.x, -0.18 * length(off), off.y) * w;
}
`;

/**
 * Patch a built-in material so vertices sway with the wind. The geometry needs
 * an `aSway` attribute (x = weight in metres per unit wind, y = phase).
 */
export function addSway(mat: THREE.Material, key: string, extra?: (shader: THREE.WebGLProgramParametersWithUniforms) => void): void {
  mat.onBeforeCompile = (shader) => {
    shader.uniforms.uTime = WIND.uTime;
    shader.uniforms.uWind = WIND.uWind;
    shader.uniforms.uGust = WIND.uGust;
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', `#include <common>\nattribute vec2 aSway;\n${SWAY_GLSL}`)
      .replace('#include <begin_vertex>', '#include <begin_vertex>\ntransformed += swayOffset(position, aSway.x, aSway.y);');
    extra?.(shader);
  };
  mat.customProgramCacheKey = () => `sway:${key}`;
}

/** Depth material (for shadows) that sways like its mesh and respects the alpha map. */
export function swayDepthMaterial(key: string, map?: THREE.Texture, alphaTest = 0): THREE.MeshDepthMaterial {
  const m = new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking, map: map ?? null, alphaTest });
  addSway(m, `depth:${key}`);
  return m;
}
