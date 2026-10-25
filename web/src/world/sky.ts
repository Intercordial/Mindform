import * as THREE from 'three';

/**
 * The view outside the window: sky gradient, drifting clouds, a low skyline
 * whose windows light up at night, stars and a moon. Driven by `daylight` 0..1.
 */
export function createSkyMaterial(): THREE.ShaderMaterial {
  return new THREE.ShaderMaterial({
    uniforms: {
      uDaylight: { value: 1 },
      uTime: { value: 0 },
    },
    vertexShader: /* glsl */ `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: /* glsl */ `
      uniform float uDaylight;
      uniform float uTime;
      varying vec2 vUv;

      float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
      float noise(vec2 p) {
        vec2 i = floor(p), f = fract(p);
        vec2 u = f * f * (3.0 - 2.0 * f);
        return mix(mix(hash(i), hash(i + vec2(1, 0)), u.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), u.x), u.y);
      }
      float fbm(vec2 p) {
        float v = 0.0, a = 0.5;
        for (int i = 0; i < 4; i++) { v += a * noise(p); p *= 2.03; a *= 0.5; }
        return v;
      }

      void main() {
        float d = clamp(uDaylight, 0.0, 1.0);
        float y = vUv.y;
        float golden = smoothstep(0.05, 0.35, d) * (1.0 - smoothstep(0.45, 0.85, d));

        vec3 nightTop = vec3(0.04, 0.06, 0.18), nightLow = vec3(0.16, 0.13, 0.30);
        vec3 goldTop = vec3(0.36, 0.42, 0.72),  goldLow = vec3(1.0, 0.70, 0.52);
        vec3 dayTop = vec3(0.40, 0.68, 0.93),   dayLow = vec3(0.82, 0.92, 0.98);
        vec3 top = mix(nightTop, dayTop, smoothstep(0.15, 0.75, d));
        vec3 low = mix(nightLow, dayLow, smoothstep(0.15, 0.75, d));
        top = mix(top, goldTop, golden * 0.6);
        low = mix(low, goldLow, golden);
        vec3 col = mix(low, top, smoothstep(0.25, 1.0, y));

        // stars and moon
        float night = 1.0 - smoothstep(0.08, 0.35, d);
        vec2 sp = vUv * vec2(160.0, 110.0);
        float s = hash(floor(sp));
        float twinkle = 0.6 + 0.4 * sin(uTime * 2.0 + s * 40.0);
        float star = step(0.985, s) * smoothstep(0.45, 0.0, length(fract(sp) - 0.5)) * twinkle;
        col += vec3(1.0, 0.95, 0.85) * star * night * smoothstep(0.35, 0.6, y);
        vec2 mp = (vUv - vec2(0.72, 0.78)) * vec2(1.4, 1.0);
        float moon = smoothstep(0.052, 0.046, length(mp)) - smoothstep(0.05, 0.044, length(mp - vec2(0.022, 0.012)));
        col = mix(col, vec3(1.0, 0.96, 0.82), clamp(moon, 0.0, 1.0) * night);
        col += vec3(0.5, 0.5, 0.7) * smoothstep(0.16, 0.0, length(mp)) * 0.18 * night;

        // clouds
        vec2 cp = vec2(vUv.x * 3.0 + uTime * 0.004, vUv.y * 5.0);
        float c = smoothstep(0.52, 0.78, fbm(cp)) * smoothstep(0.3, 0.6, y);
        vec3 cloudCol = mix(vec3(0.25, 0.24, 0.38), vec3(1.0), smoothstep(0.1, 0.6, d));
        cloudCol = mix(cloudCol, vec3(1.0, 0.80, 0.78), golden * 0.7);
        col = mix(col, cloudCol, c * 0.85);

        // distant skyline: two layers of blocky buildings
        float bx = floor(vUv.x * 26.0);
        float h1 = 0.14 + hash(vec2(bx, 3.0)) * 0.16;
        float b1 = step(y, h1);
        float bx2 = floor(vUv.x * 14.0 + 0.5);
        float h2 = 0.08 + hash(vec2(bx2, 9.0)) * 0.11;
        float b2 = step(y, h2);
        vec3 far = mix(vec3(0.20, 0.20, 0.36), vec3(0.62, 0.72, 0.84), smoothstep(0.1, 0.7, d));
        far = mix(far, vec3(0.78, 0.56, 0.62), golden * 0.6);
        vec3 near = far * 0.72;
        col = mix(col, far, b1);
        col = mix(col, near, b2);
        // lit windows at night
        vec2 wp = vec2(vUv.x * 120.0, y * 90.0);
        float lit = step(0.72, hash(floor(wp) + bx)) * step(0.3, fract(wp.x)) * step(0.35, fract(wp.y));
        float windows = lit * max(b1 * (1.0 - b2), b2) * step(0.03, y);
        col += vec3(1.0, 0.78, 0.45) * windows * (1.0 - smoothstep(0.15, 0.5, d)) * 0.85;

        gl_FragColor = vec4(col, 1.0);
        #include <colorspace_fragment>
      }
    `,
  });
}
