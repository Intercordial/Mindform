import * as THREE from 'three';
import { WATER_Y, overWater, underBlossom } from '../world/plan';
import type { PickShape } from '../world/stage';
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
  out.distance = src.distance;
  out.point = src.point ? (out.point ?? new THREE.Vector3()).copy(src.point) : null;
  out.surface = src.surface;
  out.uv = src.uv ? (out.uv ?? new THREE.Vector2()).copy(src.uv) : undefined;
  out.walkable = src.walkable;
  return out;
}

/**
 * Ray picking: UI surfaces win whenever a ray hits them; otherwise the nearest
 * of characters (head sphere + body capsule, never the skinned meshes),
 * objects (the stage's analytic pick shapes, walls stopping rays) and the
 * floor (a march along the ray against `stage.floorY`, refined by bisection;
 * walkable where the nav grid is free, the cherries' blossom does not hang to
 * head height and no character stands close). The math is allocation-free;
 * pass `out` to reuse a hit.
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

  constructor(private readonly ctx: XRContext) {}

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

    // (b) characters
    const view = this.ctx.view;
    const stage = view.stage;
    let kind: PickHit['kind'] = 'none';
    let id: string | null = null;
    best = MAX_DIST;
    for (const agentId of view.agentIds) {
      const av = view.avatarOf(agentId);
      if (!av) continue;
      av.getHeadAnchor(this.headC, -0.06);
      av.root.getWorldPosition(this.base);
      const floor = stage.floorY(this.base.x, this.base.z);
      this.capA.set(this.base.x, floor + BODY_R, this.base.z);
      this.capB.set(this.headC.x, Math.max(this.headC.y - HEAD_R - 0.02, floor + BODY_R), this.headC.z);
      const t = Math.min(raySphere(o, d, this.headC, HEAD_R), rayCapsule(o, d, this.capA, this.capB, BODY_R));
      if (t < best) {
        best = t;
        kind = 'agent';
        id = agentId;
      }
    }

    // (c) objects (occluders: id null); a character within the margin behind an object's surface still wins (not behind a wall)
    const agentT = best;
    let objT = MAX_DIST;
    let objId: string | null = null;
    const pickables = stage.pickables;
    for (let i = 0; i < pickables.length; i++) {
      const p = pickables[i];
      if (p.active && !p.active()) continue;
      const t = rayShape(o, d, p.shape);
      if (t < objT) {
        objT = t;
        objId = p.id;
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
    return this.fill(out, kind, id, best);
  }

  /** Whether the owner may stand at a floor point: on the nav grid, free, head clear of hanging blossom, clear of characters. */
  walkable(x: number, z: number): boolean {
    const view = this.ctx.view;
    const nav = view.stage.nav;
    if (!nav.contains(x, z) || !nav.isFree(x, z) || underBlossom(x, z)) return false;
    for (const agentId of view.agentIds) {
      const av = view.avatarOf(agentId);
      if (!av) continue;
      av.root.getWorldPosition(this.base);
      if (Math.hypot(this.base.x - x, this.base.z - z) < KEEP_CLEAR) return false;
    }
    return true;
  }

  /**
   * Distance along the ray to the walking surface (`floorY`; open water counts
   * as no floor: the pond is an object), or Infinity. Rays that do not go down
   * never reach a floor below the eyes.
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
      // landing on the water is the pond's business
      return overWater(o.x + d.x * hi, o.z + d.z * hi) || hi > range ? Infinity : hi;
    }
    return Infinity;
  }

  /** Height of the ray point at `t` above the walking surface (open water: its surface). */
  private above(o: THREE.Vector3, d: THREE.Vector3, t: number): number {
    const x = o.x + d.x * t;
    const z = o.z + d.z * t;
    return o.y + d.y * t - (overWater(x, z) ? WATER_Y : this.ctx.view.stage.floorY(x, z));
  }

  private fill(out: PickHit, kind: PickHit['kind'], id: string | null, distance: number, surface?: XRSurface, walkable?: boolean): PickHit {
    out.kind = kind;
    out.id = id;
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

// ---- ray / shape intersections (distance along a normalised ray; Infinity = miss; rays starting inside a shape miss it) ----

export function rayShape(o: THREE.Vector3, d: THREE.Vector3, s: PickShape): number {
  switch (s.type) {
    case 'sphere':
      return raySphere(o, d, s.centre, s.r);
    case 'box':
      return rayBox(o, d, s.centre, s.half, s.yaw);
    case 'cylinder':
      return rayCylinder(o, d, s.base, s.r, s.h);
    case 'surface': {
      if (Math.abs(d.y) < 1e-6) return Infinity;
      const t = (s.y - o.y) / d.y;
      return t > 0 && s.inside(o.x + d.x * t, o.z + d.z * t) ? t : Infinity;
    }
  }
}

export function raySphere(o: THREE.Vector3, d: THREE.Vector3, c: THREE.Vector3, r: number): number {
  const ox = o.x - c.x;
  const oy = o.y - c.y;
  const oz = o.z - c.z;
  const b = ox * d.x + oy * d.y + oz * d.z;
  const cc = ox * ox + oy * oy + oz * oz - r * r;
  if (cc <= 0) return Infinity;
  const h = b * b - cc;
  if (h < 0) return Infinity;
  const t = -b - Math.sqrt(h);
  return t >= 0 ? t : Infinity;
}

/** Slab test state for `rayBox` (module scratch: no allocation per call). */
let slabMin = 0;
let slabMax = 0;
function slab(p: number, v: number, h: number): boolean {
  if (Math.abs(v) < 1e-9) return Math.abs(p) <= h;
  let t1 = (-h - p) / v;
  let t2 = (h - p) / v;
  if (t1 > t2) {
    const tmp = t1;
    t1 = t2;
    t2 = tmp;
  }
  if (t1 > slabMin) slabMin = t1;
  if (t2 < slabMax) slabMax = t2;
  return slabMin <= slabMax;
}

/** A box turned by `yaw` about y: the ray goes into the box's frame, then the slab test. */
export function rayBox(o: THREE.Vector3, d: THREE.Vector3, c: THREE.Vector3, half: THREE.Vector3, yaw: number): number {
  const cs = Math.cos(yaw);
  const sn = Math.sin(yaw);
  const px = o.x - c.x;
  const pz = o.z - c.z;
  slabMin = -Infinity;
  slabMax = Infinity;
  // the inverse of the y rotation by yaw (x' = x cos - z sin, z' = x sin + z cos)
  if (!slab(px * cs - pz * sn, d.x * cs - d.z * sn, half.x)) return Infinity;
  if (!slab(o.y - c.y, d.y, half.y)) return Infinity;
  if (!slab(px * sn + pz * cs, d.x * sn + d.z * cs, half.z)) return Infinity;
  return slabMin >= 0 ? slabMin : Infinity;
}

/** An upright cylinder (side and caps). */
export function rayCylinder(o: THREE.Vector3, d: THREE.Vector3, base: THREE.Vector3, r: number, h: number): number {
  const ox = o.x - base.x;
  const oy = o.y - base.y;
  const oz = o.z - base.z;
  if (ox * ox + oz * oz <= r * r && oy >= 0 && oy <= h) return Infinity;
  let best = Infinity;
  const a = d.x * d.x + d.z * d.z;
  if (a > 1e-12) {
    const b = ox * d.x + oz * d.z;
    const c = ox * ox + oz * oz - r * r;
    const disc = b * b - a * c;
    if (disc >= 0) {
      const t = (-b - Math.sqrt(disc)) / a;
      const y = oy + d.y * t;
      if (t >= 0 && y >= 0 && y <= h) best = t;
    }
  }
  if (Math.abs(d.y) > 1e-9) {
    best = Math.min(best, capHit(ox, oy, oz, d, r, 0), capHit(ox, oy, oz, d, r, h));
  }
  return best;
}

function capHit(ox: number, oy: number, oz: number, d: THREE.Vector3, r: number, capY: number): number {
  const t = (capY - oy) / d.y;
  if (t < 0) return Infinity;
  const x = ox + d.x * t;
  const z = oz + d.z * t;
  return x * x + z * z <= r * r ? t : Infinity;
}

/** A capsule around the segment a..b (after Inigo Quilez's capsule intersection). */
export function rayCapsule(o: THREE.Vector3, d: THREE.Vector3, a: THREE.Vector3, b: THREE.Vector3, r: number): number {
  const bax = b.x - a.x;
  const bay = b.y - a.y;
  const baz = b.z - a.z;
  const oax = o.x - a.x;
  const oay = o.y - a.y;
  const oaz = o.z - a.z;
  const baba = bax * bax + bay * bay + baz * baz;
  if (baba < 1e-9) return raySphere(o, d, a, r);
  const bard = bax * d.x + bay * d.y + baz * d.z;
  const baoa = bax * oax + bay * oay + baz * oaz;
  const rdoa = d.x * oax + d.y * oay + d.z * oaz;
  const oaoa = oax * oax + oay * oay + oaz * oaz;
  // inside: no hit (the owner standing in a character)
  const k = THREE.MathUtils.clamp(baoa / baba, 0, 1);
  const qx = oax - bax * k;
  const qy = oay - bay * k;
  const qz = oaz - baz * k;
  if (qx * qx + qy * qy + qz * qz <= r * r) return Infinity;
  const A = baba - bard * bard;
  if (A > 1e-9) {
    const B = baba * rdoa - baoa * bard;
    const C = baba * oaoa - baoa * baoa - r * r * baba;
    const h = B * B - A * C;
    if (h < 0) return Infinity;
    const t = (-B - Math.sqrt(h)) / A;
    const y = baoa + t * bard;
    if (y > 0 && y < baba) return t >= 0 ? t : Infinity;
  }
  // the end caps (also rays along the axis)
  return Math.min(raySphere(o, d, a, r), raySphere(o, d, b, r));
}
