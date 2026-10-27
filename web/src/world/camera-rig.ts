import * as THREE from 'three';
import type { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import type { ViewSpec } from './site';

export interface SafeArea {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  /** How much wider than the area the view may be (1 = must fit; 1.2 = the sides may be cropped a little). */
  spill?: number;
}

interface Solved {
  target: THREE.Vector3;
  az: number;
  el: number;
  dist: number;
  /** Projection shift (pixels) that centres the view in the safe area. */
  dx: number;
  dy: number;
}

const ease = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);

/** What a solved view depends on besides the view itself: the window size and the safe area, in whole pixels. */
const fitKey = (w: number, h: number, s: SafeArea) => `${w}x${h}:${[s.x0, s.y0, s.x1, s.y1].map(Math.round).join(',')}:${s.spill ?? 1}`;

const DEFAULT_NEAR = 0.1;
const DEFAULT_FAR = 80;

/**
 * Per-area camera viewpoints. Each view is solved so its bounds fit the part
 * of the screen not covered by the UI; switching flies the camera around the
 * house in an arc (a short orbit with a lift), then hands control back to the
 * orbit controls with limits around the new view. Wide views (the map, open
 * land) push the far plane out so the neighbouring plots show.
 */
export class CameraRig {
  current = '';
  /** 0 = studio .. 1 = garden, eased during transitions (the house fades the roof and turns the light with it). */
  gardenBlend = 0;
  /** 0 = a close view (only the focus plot) .. 1 = a wide one (neighbours), eased the same way. */
  wideBlend = 0;
  /** 0 .. 1 = the map (plot boards). */
  mapBlend = 0;
  onBlend?: (k: number, wide: number, map: number) => void;
  /** The viewpoints by id (set with setViews). */
  views: Record<string, ViewSpec> = {};
  private from: Solved | null = null;
  private to: Solved | null = null;
  private t = 1;
  private dur = 1.8;
  private blendFrom = 0;
  private blendTo = 0;
  private wideFrom = 0;
  private wideTo = 0;
  private mapFrom = 0;
  private mapTo = 0;
  private clipFrom: [number, number] = [DEFAULT_NEAR, DEFAULT_FAR];
  private clipTo: [number, number] = [DEFAULT_NEAR, DEFAULT_FAR];
  /** The window size and safe area (whole pixels) the last view was solved for (see `refit`). */
  private solvedFor = '';
  private readonly tmp = new THREE.Vector3();
  private readonly dir = new THREE.Vector3();

  constructor(
    private readonly camera: THREE.PerspectiveCamera,
    private readonly controls: OrbitControls,
    private readonly safeArea: (w: number, h: number) => SafeArea,
  ) {}

  setViews(views: Record<string, ViewSpec>): void {
    this.views = views;
    if (!Object.hasOwn(this.views, this.current)) this.current = '';
  }

  get transitioning(): boolean {
    return this.t < 1;
  }

  /** Go to a view (animated unless `instant`). */
  go(id: string, instant = false): void {
    if (!Object.hasOwn(this.views, id)) return;
    const view = this.views[id];
    const to = this.solve(view);
    const blendTo = view.blend ?? (id === 'garden' ? 1 : 0);
    const wideTo = view.wide ?? 0;
    const mapTo = view.map ?? 0;
    const clipTo: [number, number] = [view.near ?? DEFAULT_NEAR, view.far ?? DEFAULT_FAR];
    if (instant || !this.current) {
      this.current = id;
      this.t = 1;
      this.setClip(clipTo);
      this.apply(to);
      this.finish(to, view);
      this.setBlend(blendTo, wideTo, mapTo);
      return;
    }
    this.from = this.capture();
    // fly the short way round, but always by the west side of the house (never through the cut-away)
    let daz = to.az - this.from.az;
    daz = Math.atan2(Math.sin(daz), Math.cos(daz));
    if (Math.abs(Math.abs(daz) - Math.PI) < 0.35) daz = this.from.az > to.az ? -Math.abs(daz) : Math.abs(daz);
    to.az = this.from.az + daz;
    this.to = to;
    this.current = id;
    this.t = 0;
    this.dur = 1.4 + Math.abs(daz) * 0.25;
    this.blendFrom = this.gardenBlend;
    this.blendTo = blendTo;
    this.wideFrom = this.wideBlend;
    this.wideTo = wideTo;
    this.mapFrom = this.mapBlend;
    this.mapTo = mapTo;
    this.clipFrom = [this.camera.near, this.camera.far];
    this.clipTo = clipTo;
    // the whole flight sees as far as either end
    this.setClip([Math.min(this.clipFrom[0], clipTo[0]), Math.max(this.clipFrom[1], clipTo[1])]);
    this.controls.enabled = false;
  }

  /** Re-solve the current view (window resized, UI moved). */
  reframe(): void {
    if (!Object.hasOwn(this.views, this.current)) return;
    const view = this.views[this.current];
    const to = this.solve(view);
    if (this.transitioning && this.to) {
      this.to = { ...to, az: this.to.az };
      return;
    }
    this.apply(to);
    this.finish(to, view);
  }

  /**
   * Re-solve the current view only if the window or the safe area changed
   * since it was solved (the UI changed size): a re-solve puts the camera
   * back in its solved place, undoing the owner's orbit and zoom.
   */
  refit(): void {
    const w = window.innerWidth;
    const h = window.innerHeight;
    if (fitKey(w, h, this.safeArea(w, h)) !== this.solvedFor) this.reframe();
  }

  update(dt: number): void {
    if (!this.transitioning || !this.from || !this.to) return;
    this.t = Math.min(1, this.t + dt / this.dur);
    const k = ease(this.t);
    const a = this.from;
    const b = this.to;
    const s: Solved = {
      target: this.tmp.lerpVectors(a.target, b.target, k).clone(),
      az: THREE.MathUtils.lerp(a.az, b.az, k),
      // lift a little in the middle: a drone-like arc over the roof
      el: THREE.MathUtils.lerp(a.el, b.el, k) + Math.sin(k * Math.PI) * 0.32,
      dist: THREE.MathUtils.lerp(a.dist, b.dist, k) * (1 + Math.sin(k * Math.PI) * 0.18),
      dx: THREE.MathUtils.lerp(a.dx, b.dx, k),
      dy: THREE.MathUtils.lerp(a.dy, b.dy, k),
    };
    this.apply(s);
    this.setBlend(THREE.MathUtils.lerp(this.blendFrom, this.blendTo, k), THREE.MathUtils.lerp(this.wideFrom, this.wideTo, k), THREE.MathUtils.lerp(this.mapFrom, this.mapTo, k));
    if (this.t >= 1) {
      this.setClip(this.clipTo);
      this.apply(b);
      if (Object.hasOwn(this.views, this.current)) this.finish(b, this.views[this.current]);
      this.controls.enabled = true;
    }
  }

  private setBlend(k: number, wide: number, map: number): void {
    this.gardenBlend = k;
    this.wideBlend = wide;
    this.mapBlend = map;
    this.onBlend?.(k, wide, map);
  }

  private setClip([near, far]: [number, number]): void {
    if (this.camera.near === near && this.camera.far === far) return;
    this.camera.near = near;
    this.camera.far = far;
    this.camera.updateProjectionMatrix();
  }

  /** The camera's present state, in the same terms as a solved view. */
  private capture(): Solved {
    const target = this.controls.target.clone();
    const off = this.tmp.subVectors(this.camera.position, target);
    const dist = off.length();
    const az = Math.atan2(off.x, off.z);
    const el = Math.asin(THREE.MathUtils.clamp(off.y / dist, -1, 1));
    const v = this.camera.view;
    const dx = v?.enabled ? -v.offsetX : 0;
    const dy = v?.enabled ? -v.offsetY : 0;
    return { target, az, el, dist, dx, dy };
  }

  private apply(s: Solved): void {
    const w = window.innerWidth;
    const h = window.innerHeight;
    this.dir.set(Math.sin(s.az) * Math.cos(s.el), Math.sin(s.el), Math.cos(s.az) * Math.cos(s.el));
    this.camera.position.copy(s.target).addScaledVector(this.dir, s.dist);
    this.camera.lookAt(s.target);
    this.camera.aspect = w / h;
    this.camera.setViewOffset(w, h, -s.dx, -s.dy, w, h);
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(s.target);
  }

  private finish(s: Solved, view: ViewSpec): void {
    const c = this.controls;
    c.target.copy(s.target);
    c.minDistance = s.dist * 0.55;
    c.maxDistance = s.dist * 1.15;
    c.minAzimuthAngle = view.az - 0.55;
    c.maxAzimuthAngle = view.az + 0.45;
    c.minPolarAngle = Math.PI / 2 - view.el - 0.3;
    c.maxPolarAngle = Math.PI / 2 - view.el + 0.22;
    c.update();
  }

  /** Distance and projection shift so the view's bounds fill the safe area. */
  private solve(view: ViewSpec): Solved {
    const cam = this.camera;
    const w = window.innerWidth;
    const h = window.innerHeight;
    const safe = this.safeArea(w, h);
    this.solvedFor = fitKey(w, h, safe);
    const t = view.focus;
    const dir = new THREE.Vector3(Math.sin(view.az) * Math.cos(view.el), Math.sin(view.el), Math.cos(view.az) * Math.cos(view.el));
    cam.clearViewOffset();
    cam.aspect = w / h;
    cam.updateProjectionMatrix();
    const p = new THREE.Vector3();
    const bounds = (dist: number) => {
      cam.position.copy(t).addScaledVector(dir, dist);
      cam.lookAt(t);
      cam.updateMatrixWorld(true);
      let x0 = Infinity;
      let y0 = Infinity;
      let x1 = -Infinity;
      let y1 = -Infinity;
      for (const c of view.bounds) {
        p.copy(c).project(cam);
        const px = (p.x * 0.5 + 0.5) * w;
        const py = (-p.y * 0.5 + 0.5) * h;
        x0 = Math.min(x0, px);
        x1 = Math.max(x1, px);
        y0 = Math.min(y0, py);
        y1 = Math.max(y1, py);
      }
      return { x0, y0, x1, y1 };
    };
    let lo = 3;
    let hi = view.maxDist ?? 80;
    for (let i = 0; i < 30; i++) {
      const mid = (lo + hi) / 2;
      const b = bounds(mid);
      if (b.x1 - b.x0 <= (safe.x1 - safe.x0) * (safe.spill ?? 1) && b.y1 - b.y0 <= safe.y1 - safe.y0) hi = mid;
      else lo = mid;
    }
    const b = bounds(hi);
    return {
      target: t.clone(),
      az: view.az,
      el: view.el,
      dist: hi,
      dx: (safe.x0 + safe.x1) / 2 - (b.x0 + b.x1) / 2,
      dy: (safe.y0 + safe.y1) / 2 - (b.y0 + b.y1) / 2,
    };
  }
}
