import type { Floor, KindDef, PlotElement, PlotId, Vec3 } from '../protocol';

/**
 * Pure helpers of the plot view, with no three.js and no runtime imports, so
 * Node can test them (web/test): the plot grid of [X-5] in the render frame,
 * floor polygons, and how much of a plot is drawn in detail.
 */

/** Plot edge in metres ([X-5]); the same as protocol PLOT_EDGE. */
const EDGE = 128;
const HALF = EDGE / 2;

/**
 * Render-frame (x, z) of a plot's centre: the render frame has its origin at
 * the home plot's centre (render = local - 64 + 128 (plot - home), design §9).
 */
export function plotCentre(plot: PlotId, home: PlotId): [number, number] {
  return [EDGE * (plot[0] - home[0]), EDGE * (plot[1] - home[1])];
}

/** The plot whose column ([128i, 128i + 128) x [128j, 128j + 128)) contains a render-frame point. */
export function plotAt(x: number, z: number, home: PlotId): PlotId {
  return [home[0] + Math.floor((x + HALF) / EDGE), home[1] + Math.floor((z + HALF) / EDGE)];
}

/** Local plot coordinates (x, z in [0, 128)) -> render frame. */
export function localToRender(x: number, z: number, plot: PlotId, home: PlotId): [number, number] {
  const [cx, cz] = plotCentre(plot, home);
  return [x - HALF + cx, z - HALF + cz];
}

/** Whether (x, z) lies inside a polygon (even-odd rule). */
export function inPolygon(poly: readonly (readonly [number, number])[], x: number, z: number): boolean {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, zi] = poly[i];
    const [xj, zj] = poly[j];
    if (zi > z !== zj > z && x < ((xj - xi) * (z - zi)) / (zj - zi) + xi) inside = !inside;
  }
  return inside;
}

/** Bounding rectangle [x0, z0, x1, z1] of a polygon. */
export function polygonBox(poly: readonly (readonly [number, number])[]): [number, number, number, number] {
  let x0 = Infinity;
  let z0 = Infinity;
  let x1 = -Infinity;
  let z1 = -Infinity;
  for (const [x, z] of poly) {
    x0 = Math.min(x0, x);
    z0 = Math.min(z0, z);
    x1 = Math.max(x1, x);
    z1 = Math.max(z1, z);
  }
  return [x0, z0, x1, z1];
}

/**
 * The walkable cells of a plot (local coordinates, `cell` metres, row-major
 * over z then x): a cell is walkable when its centre lies inside any floor
 * polygon (even-odd per polygon, as `inPolygon`). Scanline per polygon, so the
 * cost is floors x rows x points, not cells x floors x points (a plot may have
 * 256 floors of 64 points).
 */
export function rasterizeFloors(floors: readonly Floor[], cell: number): Uint8Array {
  const n = Math.ceil(EDGE / cell);
  const grid = new Uint8Array(n * n);
  const xs: number[] = [];
  for (const f of floors) {
    const poly = f.polygon;
    const [, pz0, , pz1] = polygonBox(poly);
    const r0 = Math.max(0, Math.floor(pz0 / cell - 0.5));
    const r1 = Math.min(n - 1, Math.ceil(pz1 / cell - 0.5));
    for (let r = r0; r <= r1; r++) {
      const z = (r + 0.5) * cell;
      xs.length = 0;
      for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
        const [xi, zi] = poly[i];
        const [xj, zj] = poly[j];
        if (zi > z !== zj > z) xs.push(((xj - xi) * (z - zi)) / (zj - zi) + xi);
      }
      xs.sort((a, b) => a - b);
      // a centre x is inside when an odd number of crossings lie to its right (x < crossing)
      for (let k = 0; k + 1 < xs.length; k += 2) {
        const c0 = Math.max(0, Math.ceil(xs[k] / cell - 0.5));
        const c1 = Math.min(n - 1, Math.ceil(xs[k + 1] / cell - 0.5) - 1);
        for (let c = c0; c <= c1; c++) grid[r * n + c] = 1;
      }
    }
  }
  return grid;
}

/**
 * The standard kinds this client draws itself, by exact id (a new version of
 * a kind may mean something else, [X-38]: it is drawn generically until a
 * renderer knows it), with what drawing one costs. A plot may hold 4096
 * elements ([X-16]) and anyone may claim the land next to the house, so the
 * detail of a plot is bounded: elements past its budget are drawn as the
 * generic shape (boxes merged into one draw call). A cost is about a thousand
 * vertices, more for canvas textures the page keeps redrawing (the computer's
 * screen, the clock); the weeping cherry alone is some 74 000 vertices.
 */
export const DRAWN_KINDS: Readonly<Record<string, number>> = {
  'std/ambient@1': 0,
  'std/bench@1': 6,
  'std/bookshelf@1': 6,
  'std/box@1': 1,
  'std/coffee_table@1': 1,
  'std/computer@1': 128,
  'std/fairy_lights@1': 16,
  'std/floor_cushion@1': 1,
  'std/floor_lamp@1': 2,
  'std/keyboard_instrument@1': 8,
  'std/koi_pond@1': 2,
  'std/koto@1': 8,
  'std/mic_stand@1': 1,
  'std/path@1': 1,
  'std/plant_tall@1': 2,
  'std/poster@1': 2,
  'std/room@1': 16,
  'std/rug@1': 1,
  'std/sign@1': 4,
  'std/sofa@1': 12,
  'std/spring_garden@1': 0,
  'std/stone_lantern@1': 8,
  'std/tree@1': 2,
  'std/wall_clock@1': 8,
  'std/wall_shelf@1': 2,
  'std/weeping_cherry@1': 128,
  'std/well@1': 2,
  'std/window@1': 8,
};

/**
 * Point lights of a kind. Every visible point light enters the shader of
 * every lit material (and WebGL has a uniform limit), so a plot gets a few.
 */
export const KIND_LIGHTS: Readonly<Record<string, number>> = {
  'std/computer@1': 2,
  'std/fairy_lights@1': 3,
  'std/floor_lamp@1': 1,
  'std/stone_lantern@1': 1,
};

/** Detail budget of one plot (Sora's house needs about a third of it), and its point lights. */
export const PLOT_DRAW_BUDGET = 1024;
export const PLOT_LIGHTS = 12;

/** Whether this client has a renderer for exactly this kind id. */
export function drawnKind(kind: string): boolean {
  return Object.hasOwn(DRAWN_KINDS, kind);
}

/**
 * The elements of a plot that are drawn by their kind's renderer: in the
 * order of the plot's information, while the budget and the lights last (an
 * element that does not fit is skipped, a cheaper one after it may still
 * fit). The rest, and every kind this client does not know, are generic
 * shapes ([X-3]).
 */
export function detailedElements(elements: readonly PlotElement[], budget = PLOT_DRAW_BUDGET, lights = PLOT_LIGHTS): Set<string> {
  const out = new Set<string>();
  let left = budget;
  let lightsLeft = lights;
  for (const el of elements) {
    if (!drawnKind(el.kind)) continue;
    const cost = DRAWN_KINDS[el.kind];
    const lit = Object.hasOwn(KIND_LIGHTS, el.kind) ? KIND_LIGHTS[el.kind] : 0;
    if (cost > left || lit > lightsLeft) continue;
    left -= cost;
    lightsLeft -= lit;
    out.add(el.id);
  }
  return out;
}

/**
 * Bounding boxes of the standard kinds (packages/xirang/src/xirang/std; the browser is not
 * sent the vocabulary), for the generic shape. A plot's own kinds declare
 * theirs in its information.
 */
export const STD_BBOX: Readonly<Record<string, Vec3 | { param: string; default: Vec3 }>> = {
  'std/ambient@1': [0.2, 0.2, 0.2],
  'std/bench@1': [1.6, 0.9, 0.6],
  'std/bookshelf@1': [1.3, 1.95, 0.34],
  'std/box@1': { param: 'size', default: [1, 1, 1] },
  'std/coffee_table@1': [0.72, 0.45, 0.72],
  'std/computer@1': [1.4, 1.25, 0.7],
  'std/fairy_lights@1': [6.4, 0.3, 0.2],
  'std/floor_cushion@1': [0.6, 0.12, 0.6],
  'std/floor_lamp@1': [0.44, 1.65, 0.44],
  'std/keyboard_instrument@1': [1.05, 1.0, 0.5],
  'std/koi_pond@1': [6, 1, 4.5],
  'std/koto@1': [1.9, 0.3, 0.45],
  'std/mic_stand@1': [0.6, 1.6, 0.6],
  'std/path@1': [1, 0.1, 1],
  'std/plant_tall@1': [0.5, 1.4, 0.5],
  'std/poster@1': [0.46, 0.63, 0.03],
  'std/room@1': { param: 'size', default: [6.4, 2.8, 5.2] },
  'std/rug@1': [2.3, 0.02, 2.3],
  'std/sign@1': [0.8, 1.6, 0.15],
  'std/sofa@1': [2.0, 0.9, 0.85],
  'std/spring_garden@1': [13.2, 7, 31.6],
  'std/stone_lantern@1': [3, 1.3, 3],
  'std/tree@1': [12, 12, 12],
  'std/wall_clock@1': [0.36, 0.36, 0.06],
  'std/wall_shelf@1': [0.95, 0.3, 0.25],
  'std/weeping_cherry@1': [10, 8, 10],
  'std/well@1': [1.4, 1.5, 1.4],
  'std/window@1': [2.4, 2.4, 0.3],
};

const positiveVec3 = (v: unknown): v is Vec3 =>
  Array.isArray(v) && v.length === 3 && v.every((x) => typeof x === 'number' && Number.isFinite(x) && x > 0 && x <= 256);

/**
 * An element's box (x, y, z sizes) for the generic shape ([X-3]): from the
 * plot's kind definition, else the standard table, else 1 m; a box given by a
 * parameter is read from the element's parameters.
 */
export function extent(el: PlotElement, kinds: readonly KindDef[]): Vec3 {
  const bbox = kinds.find((k) => k.id === el.kind)?.bbox ?? (Object.hasOwn(STD_BBOX, el.kind) ? STD_BBOX[el.kind] : undefined);
  if (!bbox) return [1, 1, 1];
  if (Array.isArray(bbox)) return [bbox[0], bbox[1], bbox[2]];
  const p = el.params[bbox.param];
  return positiveVec3(p) ? [p[0], p[1], p[2]] : [bbox.default[0], bbox.default[1], bbox.default[2]];
}
