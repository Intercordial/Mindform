import * as THREE from 'three';
import { rayCapsule, rayShape, raySphere } from '../world/pick';
import type { PlotView } from '../world/plot-view';
import type { PickHit, Ray, XRContext, XRSurface } from './types';

/** Farthest pick for characters and objects (the garden is ~13 m deep). */
const MAX_DIST = 30;
/** Floor marching: step and range. */
const FLOOR_STEP = 0.05;
const FLOOR_RANGE = 12;
/** Character pick volumes: a head sphere and a body capsule below it. */
const HEAD_R = 0.17;
const BODY_R = 0.22;
/** The owner may not land closer than this to a character. */
const KEEP_CLEAR = 0.6;
/**
 * A character wins over an object shape this much nearer (metres): furniture
 * boxes are coarse (the desk's box holds the chair she sits in).
 */
const AGENT_MARGIN = 0.5;

/** A fresh, empty hit (for callers that keep their own and pass it to `pick`). */
export function emptyHit(): PickHit {
  return { kind: 'none', id: null, point: null, distance: Infinity };
}

/** Copy a hit into `out`, reusing `out`'s vectors. */
export function copyHit(out: PickHit, src: PickHit): PickHit {
  out.kind = src.kind;
  out.id = src.id;
  out.plot = src.plot;
  out.distance = src.distance;
  out.point = src.point ? (out.point ?? new THREE.Vector3()).copy(src.point) : null;
  out.surface = src.surface;
  out.uv = src.uv ? (out.uv ?? new THREE.Vector2()).copy(src.uv) : undefined;
  out.walkable = src.walkable;
  return out;
}

/**
 * Ray picking in the focus plot (the owner stays in it while immersed): UI
 * surfaces win whenever a ray hits them; otherwise the nearest of characters
 * drawn in the focus plot (head sphere + body capsule, never the skinned
 * meshes), elements (the plot's analytic pick shapes, the house's walls
 * stopping rays) and the floor (a march along the ray against the plot's
 * floor height, refined by bisection; walkable where its navigation is free,
 * the cherries' blossom does not hang to head height and no character stands
 * close). The math is allocation-free; pass `out` to reuse a hit.
 */
export class Picker {
  private readonly raycaster = new THREE.Raycaster();
  private readonly hits: THREE.Intersection[] = [];
  private readonly headC = new THREE.Vector3();
  private readonly base = new THREE.Vector3();
  private readonly capA = new THREE.Vector3();
  private readonly capB = new THREE.Vector3();
  private readonly at = new THREE.Vector3();
  private readonly uv = new THREE.Vector2();
  /** The plot of this pick (set at its start; the march asks it every step). */
  private plot: PlotView | null = null;

  constructor(private readonly ctx: XRContext) {}

  private ids: string[] = [];
  private version = -1;

  /** The characters drawn (refreshed when they change). */
  private agentIds(): string[] {
    const view = this.ctx.view;
    if (view.agentsVersion !== this.version) {
      this.version = view.agentsVersion;
      this.ids = view.agentIds;
    }
    return this.ids;
  }

  /** Whether a ray can hit a character, or the owner must keep clear of her: drawn now, in the focus plot. */
  private here(id: string, plot: PlotView): boolean {
    return this.ctx.view.agentPlot(id) === plot.key && this.ctx.view.agentShown(id);
  }

  pick(ray: Ray, out: PickHit = emptyHit()): PickHit {
    const o = ray.origin;
    const d = ray.dir;
    // (a) UI surfaces
    let surface: XRSurface | null = null;
    let best = Infinity;
    for (const s of this.ctx.surfaces) {
      if (!shown(s.mesh)) continue;
      this.raycaster.set(o, d);
      this.raycaster.far = MAX_DIST;
      this.hits.length = 0;
      this.raycaster.intersectObject(s.mesh, false, this.hits);
      const h = this.hits[0];
      if (h && h.distance < best && h.uv) {
        best = h.distance;
        surface = s;
        this.at.copy(h.point);
        this.uv.copy(h.uv);
      }
    }
    if (surface) return this.fill(out, 'ui', surface.id, best, surface);

    const view = this.ctx.view;
    const plot = (this.plot = view.focusView());
    if (!plot) return this.fill(out, 'none', null, Infinity);

    // (b) characters
    let kind: PickHit['kind'] = 'none';
    let id: string | null = null;
    best = MAX_DIST;
    const ids = this.agentIds();
    for (let i = 0; i < ids.length; i++) {
      const agentId = ids[i];
      const av = this.here(agentId, plot) ? view.avatarOf(agentId) : null;
      if (!av) continue;
      av.getHeadAnchor(this.headC, -0.06);
      av.root.getWorldPosition(this.base);
      const floor = plot.floorY(this.base.x, this.base.z);
      this.capA.set(this.base.x, floor + BODY_R, this.base.z);
      this.capB.set(this.headC.x, Math.max(this.headC.y - HEAD_R - 0.02, floor + BODY_R), this.headC.z);
      const t = Math.min(raySphere(o, d, this.headC, HEAD_R), rayCapsule(o, d, this.capA, this.capB, BODY_R));
      if (t < best) {
        best = t;
        kind = 'agent';
        id = agentId;
      }
    }

    // (c) elements (occluders: element null); a character within the margin behind an element's surface still wins (not behind a wall)
    const agentT = best;
    let objT = MAX_DIST;
    let objId: string | null = null;
    const pickables = plot.pickables();
    for (let i = 0; i < pickables.length; i++) {
      const p = pickables[i];
      if (p.active && !p.active()) continue;
      const t = rayShape(o, d, p.shape);
      if (t < objT) {
        objT = t;
        objId = p.element;
      }
    }
    if (objT < MAX_DIST && !(kind === 'agent' && agentT <= objT + (objId === null ? 0 : AGENT_MARGIN))) {
      best = objT;
      kind = objId === null ? 'none' : 'object';
      id = objId;
    }

    // (d) floor
    const tf = this.marchFloor(o, d, Math.min(best, FLOOR_RANGE));
    if (tf < best) {
      this.at.copy(d).multiplyScalar(tf).add(o);
      return this.fill(out, 'floor', null, tf, undefined, this.walkable(this.at.x, this.at.z));
    }
    if (kind === 'none') return this.fill(out, 'none', null, id === null && best < MAX_DIST ? best : Infinity);
    this.at.copy(d).multiplyScalar(best).add(o);
    this.fill(out, kind, id, best);
    if (kind === 'object') out.plot = plot.id;
    return out;
  }

  /**
   * Whether the owner may stand at a floor point of the focus plot: on its
   * navigation and free, head clear of hanging blossom, clear of characters.
   */
  walkable(x: number, z: number): boolean {
    const plot = this.ctx.view.focusView();
    if (!plot || !plot.walkable(x, z) || plot.underBlossom(x, z)) return false;
    const view = this.ctx.view;
    const ids = this.agentIds();
    for (let i = 0; i < ids.length; i++) {
      const av = this.here(ids[i], plot) ? view.avatarOf(ids[i]) : null;
      if (!av) continue;
      av.root.getWorldPosition(this.base);
      if (Math.hypot(this.base.x - x, this.base.z - z) < KEEP_CLEAR) return false;
    }
    return true;
  }

  /**
   * Distance along the ray to the walking surface (the plot's floor height;
   * open water counts as no floor: the pond is an element), or Infinity. Rays
   * that do not go down never reach a floor below the eyes.
   */
  private marchFloor(o: THREE.Vector3, d: THREE.Vector3, range: number): number {
    if (d.y > -1e-3) return Infinity;
    if (this.above(o, d, 0) <= 0) return Infinity;
    let prev = 0;
    for (let t = FLOOR_STEP; t <= range + FLOOR_STEP * 0.5; t += FLOOR_STEP) {
      if (this.above(o, d, t) > 0) {
        prev = t;
        continue;
      }
      let lo = prev;
      let hi = t;
      for (let i = 0; i < 10; i++) {
        const mid = (lo + hi) / 2;
        if (this.above(o, d, mid) > 0) lo = mid;
        else hi = mid;
      }
      const plot = this.plot!;
      const x = o.x + d.x * hi;
      const z = o.z + d.z * hi;
      // landing on the water is the pond's business; past the plot's edge there is nothing to stand on
      return plot.overWater(x, z) || !plot.containsXZ(x, z) || hi > range ? Infinity : hi;
    }
    return Infinity;
  }

  /** Height of the ray point at `t` above the walking surface (open water: its surface). */
  private above(o: THREE.Vector3, d: THREE.Vector3, t: number): number {
    const x = o.x + d.x * t;
    const z = o.z + d.z * t;
    const plot = this.plot!;
    return o.y + d.y * t - (plot.overWater(x, z) ? plot.waterY : plot.floorY(x, z));
  }

  private fill(out: PickHit, kind: PickHit['kind'], id: string | null, distance: number, surface?: XRSurface, walkable?: boolean): PickHit {
    out.kind = kind;
    out.id = id;
    out.plot = undefined;
    out.distance = distance;
    out.point = kind === 'none' ? null : (out.point ?? new THREE.Vector3()).copy(this.at);
    out.surface = surface;
    out.uv = surface ? (out.uv ?? new THREE.Vector2()).copy(this.uv) : undefined;
    out.walkable = kind === 'floor' ? walkable : undefined;
    return out;
  }
}

/** Whether an object and all its parents are visible. */
function shown(o: THREE.Object3D): boolean {
  for (let p: THREE.Object3D | null = o; p; p = p.parent) if (!p.visible) return false;
  return true;
}
