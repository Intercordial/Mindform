import type { PlotId } from '../protocol';

/**
 * Analytic pick shapes for ray picking while immersed (docs/design/XR.md §3):
 * rays never test the detailed meshes. Pure math with no three.js runtime
 * import, so Node can test it (web/test/pick.test.ts). Vectors are anything
 * with x, y, z (a THREE.Vector3 is one); distances are along a normalised ray;
 * Infinity is a miss, and a ray that starts inside a shape misses it.
 */

export interface V3 {
  x: number;
  y: number;
  z: number;
}

export type PickShape =
  | { type: 'sphere'; centre: V3; r: number }
  /** A box turned by `yaw` about y (`half` = half extents in its own frame). */
  | { type: 'box'; centre: V3; half: V3; yaw: number }
  /** An upright cylinder standing on `base`. */
  | { type: 'cylinder'; base: V3; r: number; h: number }
  /** A horizontal surface at `y`, where `inside` holds (the pond's water). */
  | { type: 'surface'; y: number; inside(x: number, z: number): boolean };

/** Something a pointing ray can hit, in the render frame. */
export interface Pickable {
  plot: PlotId;
  /** The element's id in that plot; null for occluders (walls) that only stop rays. */
  element: string | null;
  shape: PickShape;
  /** Whether it takes part right now (the garden door's glass only while shut). */
  active?: () => boolean;
}

const v = (x: number, y: number, z: number): V3 => ({ x, y, z });

/** A copy of a shape moved by (dx, dy, dz) (a surface's `inside` is asked in its own frame). */
export function shiftShape(s: PickShape, dx: number, dy: number, dz: number): PickShape {
  switch (s.type) {
    case 'sphere':
      return { type: 'sphere', centre: v(s.centre.x + dx, s.centre.y + dy, s.centre.z + dz), r: s.r };
    case 'box':
      return { type: 'box', centre: v(s.centre.x + dx, s.centre.y + dy, s.centre.z + dz), half: v(s.half.x, s.half.y, s.half.z), yaw: s.yaw };
    case 'cylinder':
      return { type: 'cylinder', base: v(s.base.x + dx, s.base.y + dy, s.base.z + dz), r: s.r, h: s.h };
    case 'surface': {
      const inside = s.inside;
      return { type: 'surface', y: s.y + dy, inside: (x, z) => inside(x - dx, z - dz) };
    }
  }
}

/**
 * A box from bounds in an element's own frame (min, max), placed at `pos` and
 * turned by `yaw` about y (the element's transform), capped below `maxY` (of
 * the own frame) when given.
 */
export function placedBox(min: V3, max: V3, pos: V3, yaw: number, maxY = Infinity): PickShape | null {
  const top = Math.min(max.y, maxY);
  if (!(max.x > min.x && top > min.y && max.z > min.z)) return null;
  const cx = (min.x + max.x) / 2;
  const cy = (min.y + top) / 2;
  const cz = (min.z + max.z) / 2;
  // the own frame's centre turned by yaw (a y rotation: x' = x cos + z sin, z' = -x sin + z cos)
  const c = Math.cos(yaw);
  const sn = Math.sin(yaw);
  return {
    type: 'box',
    centre: v(pos.x + cx * c + cz * sn, pos.y + cy, pos.z - cx * sn + cz * c),
    half: v((max.x - min.x) / 2, (top - min.y) / 2, (max.z - min.z) / 2),
    yaw,
  };
}

export function rayShape(o: V3, d: V3, s: PickShape): number {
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

export function raySphere(o: V3, d: V3, c: V3, r: number): number {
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
function slab(p: number, dv: number, h: number): boolean {
  if (Math.abs(dv) < 1e-9) return Math.abs(p) <= h;
  let t1 = (-h - p) / dv;
  let t2 = (h - p) / dv;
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
export function rayBox(o: V3, d: V3, c: V3, half: V3, yaw: number): number {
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
export function rayCylinder(o: V3, d: V3, base: V3, r: number, h: number): number {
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
  if (Math.abs(d.y) > 1e-9) best = Math.min(best, capHit(ox, oy, oz, d, r, 0), capHit(ox, oy, oz, d, r, h));
  return best;
}

function capHit(ox: number, oy: number, oz: number, d: V3, r: number, capY: number): number {
  const t = (capY - oy) / d.y;
  if (t < 0) return Infinity;
  const x = ox + d.x * t;
  const z = oz + d.z * t;
  return x * x + z * z <= r * r ? t : Infinity;
}

/** A capsule around the segment a..b (after Inigo Quilez's capsule intersection). */
export function rayCapsule(o: V3, d: V3, a: V3, b: V3, r: number): number {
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
  const k = Math.min(1, Math.max(0, baoa / baba));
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
