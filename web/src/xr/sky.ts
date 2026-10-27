import * as THREE from 'three';
import { backdropFor } from '../daylight';
import type { XRContext, XRModule } from './types';

/**
 * Equirect canvas size (2:1) when stars show: they stay small at about 5.7
 * texels per degree. A plain gradient (by day) is painted at half, which looks
 * the same: three turns the background into a cube map with faces as tall as
 * the canvas (colour and depth), about 56 MB of GPU memory at full size and
 * 14 MB at half, made afresh on each repaint.
 */
const W = 2048;
const H = 1024;
/** Repaint when the daylight moved this much, at most this often (ms). */
const REPAINT_DELTA = 0.02;
const REPAINT_EVERY = 4000;
/** The distant ground: a disc under the whole board, fading into the sky at its rim. */
const GROUND_Y = -1.32;
const GROUND_R = 70;
const ZERO = new THREE.Vector3();

/**
 * The sky while immersed: the 2D page draws its sky with CSS behind a
 * transparent canvas, which XR does not show. Here it is the scene background:
 * an equirect canvas with the same gradient as the page backdrop (zenith =
 * the backdrop's top colour, horizon = its bottom colour, darker below), with
 * stars at night, repainted only when the daylight changes noticeably. A dim
 * ground disc below the board gives the horizon some depth, so the diorama's
 * edge is not a void.
 */
export class XRSky implements XRModule {
  private readonly canvas = document.createElement('canvas');
  private texture: THREE.CanvasTexture | null = null;
  private painted = -1;
  private paintedAt = -Infinity;
  private repaints = 0;
  private readonly ground: THREE.Mesh;
  private readonly groundColor = new THREE.Color();
  private active = false;

  constructor(private readonly ctx: XRContext) {
    this.canvas.width = W;
    this.canvas.height = H;
    const geo = new THREE.CircleGeometry(GROUND_R, 64).rotateX(-Math.PI / 2);
    // opaque in the middle, fading out toward the rim (RGBA vertex colours: white, the material tints)
    const pos = geo.attributes.position;
    const col = new Float32Array(pos.count * 4);
    for (let i = 0; i < pos.count; i++) {
      const r = Math.hypot(pos.getX(i), pos.getZ(i)) / GROUND_R;
      col.set([1, 1, 1, 1 - THREE.MathUtils.smoothstep(r, 0.35, 1)], i * 4);
    }
    geo.setAttribute('color', new THREE.BufferAttribute(col, 4));
    // not tone mapped, like the sRGB background it fades into
    this.ground = new THREE.Mesh(geo, new THREE.MeshBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false, fog: false, toneMapped: false }));
    this.ground.name = 'xr-distant-ground';
    this.ground.position.set(0, GROUND_Y, -5);
    this.ground.renderOrder = -1;
  }

  /** How many times the sky was painted (a debug check: visionOS once failed to update canvas textures). */
  get version(): number {
    return this.repaints;
  }

  start(): void {
    this.active = true;
    this.paint(this.ctx.view.currentDaylight, performance.now());
    this.placeGround();
    this.ctx.scene.add(this.ground);
  }

  layoutChanged(): void {
    if (this.active) this.placeGround();
  }

  /** Under the focus plot (for the house, under its garden board). */
  private placeGround(): void {
    const plot = this.ctx.view.focusView();
    const g = this.ground.position.set(0, GROUND_Y, plot?.site ? -5 : 0);
    if (plot) g.add(plot.offset).add(plot.site ? plot.siteOrigin : ZERO);
  }

  end(): void {
    this.active = false;
    this.ctx.scene.background = null;
    this.ground.removeFromParent();
    // free the texture and its cube map (painted afresh next time)
    this.texture?.dispose();
    this.texture = null;
    this.painted = -1;
  }

  update(_dt: number, now: number): void {
    if (!this.active) return;
    const d = this.ctx.view.currentDaylight;
    if (Math.abs(d - this.painted) > REPAINT_DELTA && now - this.paintedAt > REPAINT_EVERY) this.paint(d, now);
  }

  private paint(d: number, now: number): void {
    // sRGB 0..255 throughout, interpolated like the page's CSS gradient
    const b = backdropFor(d);
    const top = rgb(b.top);
    const low = rgb(b.bottom);
    const below = mix(low, [0, 0, 0], 0.38);
    const night = 1 - THREE.MathUtils.smoothstep(d, 0.06, 0.32);
    const stars = night > 0.01;
    const w = stars ? W : W / 2;
    const h = stars ? H : H / 2;
    if (this.canvas.width !== w) {
      this.canvas.width = w;
      this.canvas.height = h;
    }
    const g = this.canvas.getContext('2d')!;
    // rows: zenith (0) .. horizon (h/2) .. nadir (h)
    const grad = g.createLinearGradient(0, 0, 0, h);
    grad.addColorStop(0, css(top));
    grad.addColorStop(0.2, css(mix(top, low, 0.3)));
    grad.addColorStop(0.4, css(mix(top, low, 0.75)));
    grad.addColorStop(0.5, css(low));
    grad.addColorStop(0.56, css(mix(low, below, 0.5)));
    grad.addColorStop(1, css(below));
    g.fillStyle = grad;
    g.fillRect(0, 0, w, h);
    if (stars) this.stars(g, night);
    // the background's cube map is converted once per texture: a new texture per repaint (disposing the old one frees its cube map)
    const old = this.texture;
    const tex = new THREE.CanvasTexture(this.canvas);
    tex.mapping = THREE.EquirectangularReflectionMapping;
    tex.colorSpace = THREE.SRGBColorSpace;
    tex.generateMipmaps = false;
    tex.minFilter = THREE.LinearFilter;
    this.texture = tex;
    this.ctx.scene.background = tex;
    old?.dispose();
    // the ground disc matches the sky just below the horizon
    const gc = mix(low, below, 0.6);
    (this.ground.material as THREE.MeshBasicMaterial).color.copy(this.groundColor.setRGB(gc[0] / 255, gc[1] / 255, gc[2] / 255, THREE.SRGBColorSpace));
    this.painted = d;
    this.paintedAt = now;
    this.repaints++;
    if (this.ctx.debug) console.info(`[xr] sky painted (#${this.repaints}, daylight ${d.toFixed(2)})`);
  }

  /** A fixed field of stars over the upper half (of the full-size canvas), widened toward the zenith (equirect stretch), faint near the horizon. */
  private stars(g: CanvasRenderingContext2D, night: number): void {
    let seed = 11;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (let i = 0; i < 1100; i++) {
      const u = rnd();
      // uniform on the hemisphere: sin(elevation) uniform
      const el = Math.asin(rnd());
      const r = rnd() < 0.92 ? 0.7 + rnd() * 0.5 : 1.3 + rnd() * 0.6;
      const a = (0.3 + rnd() * 0.65) * night * THREE.MathUtils.smoothstep(el, 0.02, 0.25);
      const warm = rnd();
      if (a < 0.02 || u < 0.003 || u > 0.997) continue;
      const x = u * W;
      const y = (0.5 - el / Math.PI) * H;
      g.fillStyle = `rgba(255, ${235 + warm * 20}, ${210 + warm * 45}, ${a.toFixed(3)})`;
      g.beginPath();
      g.ellipse(x, y, Math.min(r / Math.max(Math.cos(el), 0.05), 40), r, 0, 0, Math.PI * 2);
      g.fill();
    }
  }
}

type RGB = [number, number, number];

/** `rgb(r g b)` / `rgb(r, g, b)` into numbers. */
function rgb(c: string): RGB {
  const m = c.match(/[\d.]+/g) ?? [];
  return [Number(m[0] ?? 0), Number(m[1] ?? 0), Number(m[2] ?? 0)];
}

function mix(a: RGB, b: RGB, k: number): RGB {
  return [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];
}

function css(c: RGB): string {
  return `rgb(${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])})`;
}
