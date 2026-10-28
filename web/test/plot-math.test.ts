// Unit tests for the plot view's pure helpers (src/world/plot-math.ts): the plot grid in the render
// frame, floors, the generic shape's size and the detail budget. Run with: cd web && npm test
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { test } from 'node:test';
import { parsePlotInfo, type Floor, type PlotElement } from '../src/protocol.ts';
import {
  DRAWN_KINDS,
  KIND_LIGHTS,
  PLOT_DRAW_BUDGET,
  PLOT_LIGHTS,
  STD_BBOX,
  detailedElements,
  drawnKind,
  extent,
  inPolygon,
  localToRender,
  plotAt,
  plotCentre,
  rasterizeFloors,
} from '../src/world/plot-math.ts';

const repo = new URL('../../', import.meta.url);
const json = (path: string): unknown => JSON.parse(readFileSync(new URL(path, repo), 'utf-8'));
const el = (id: string, kind: string, params: Record<string, unknown> = {}): PlotElement => ({
  id,
  kind,
  pos: [10, 0, 10],
  yaw: 0,
  params,
  area: 'a',
  attributed: true,
});

test('render frame: home plot centred at the origin, 128 m per plot', () => {
  // X-5: plot (i, j) is x in [128i, 128i + 128), z in [128j, 128j + 128); the render frame is fixed at home
  assert.deepEqual(plotCentre([0, 0], [0, 0]), [0, 0]);
  assert.deepEqual(plotCentre([1, -1], [0, 0]), [128, -128]);
  assert.deepEqual(plotCentre([5, 7], [5, 7]), [0, 0]);
  assert.deepEqual(localToRender(64, 64, [0, 0], [0, 0]), [0, 0]);
  assert.deepEqual(localToRender(0, 0, [1, 0], [0, 0]), [64, -64]);
  // each local corner lies in its own plot, the far edge in the next one
  for (const [i, j] of [[0, 0], [1, 0], [-1, 2], [3, -4]] as [number, number][]) {
    const [x0, z0] = localToRender(0, 0, [i, j], [1, -1]);
    assert.deepEqual(plotAt(x0, z0, [1, -1]), [i, j]);
    const [x1, z1] = localToRender(127.999, 127.999, [i, j], [1, -1]);
    assert.deepEqual(plotAt(x1, z1, [1, -1]), [i, j]);
    const [x2, z2] = localToRender(128, 64, [i, j], [1, -1]);
    assert.deepEqual(plotAt(x2, z2, [1, -1]), [i + 1, j]);
  }
});

test('floors: the scanline raster agrees with the polygon test cell by cell', () => {
  const floors: Floor[] = [
    // a concave L, a triangle and a self-overlapping star (even-odd)
    { area: 'a', y: 0, polygon: [[2, 2], [40, 2], [40, 12], [12, 12], [12, 50], [2, 50]] },
    { area: 'a', y: 0, polygon: [[60, 10], [120, 30], [70, 90]] },
    { area: 'a', y: 0, polygon: [[90, 100], [100, 127.5], [80, 108], [110, 108], [85, 127.5]] },
    // touching the plot's edges
    { area: 'a', y: 0, polygon: [[0, 120], [128, 120], [128, 128], [0, 128]] },
  ];
  const cell = 0.5;
  const n = 256;
  const grid = rasterizeFloors(floors, cell);
  assert.equal(grid.length, n * n);
  let inside = 0;
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      const x = (c + 0.5) * cell;
      const z = (r + 0.5) * cell;
      const want = floors.some((f) => inPolygon(f.polygon, x, z)) ? 1 : 0;
      assert.equal(grid[r * n + c], want, `cell ${c},${r}`);
      inside += want;
    }
  }
  assert.ok(inside > 4000);
});

test('floors: many large floors rasterize quickly (a plot may have 256 floors of 64 points)', () => {
  const ring = (k: number): [number, number][] =>
    Array.from({ length: 64 }, (_, i) => {
      const a = (i / 64) * 2 * Math.PI;
      return [64 + (60 - (k % 7)) * Math.cos(a), 64 + (60 - (k % 5)) * Math.sin(a)];
    });
  const floors: Floor[] = Array.from({ length: 256 }, (_, k) => ({ area: 'a', y: k * 0.01, polygon: ring(k) }));
  const t0 = performance.now();
  const grid = rasterizeFloors(floors, 0.5);
  assert.ok(performance.now() - t0 < 1000, 'rasterizing took too long');
  assert.equal(grid[128 * 256 + 128], 1);
  assert.equal(grid[0], 0);
});

test('generic shapes: a box of the declared size ([X-3])', () => {
  const kinds = [
    { id: 'plot/kiosk', label: 'Kiosk', bbox: [2, 2.5, 1.5] as [number, number, number], uses: [] },
    { id: 'plot/crate', label: 'Crate', bbox: { param: 'size', default: [1, 1, 1] as [number, number, number] }, uses: [] },
  ];
  assert.deepEqual(extent(el('k', 'plot/kiosk'), kinds), [2, 2.5, 1.5]);
  assert.deepEqual(extent(el('c', 'plot/crate', { size: [3, 1, 2] }), kinds), [3, 1, 2]);
  assert.deepEqual(extent(el('c', 'plot/crate', { size: [3, -1, 2] }), kinds), [1, 1, 1]);
  assert.deepEqual(extent(el('b', 'std/box@1', { size: [0.5, 2, 0.5] }), []), [0.5, 2, 0.5]);
  assert.deepEqual(extent(el('w', 'std/well@1'), []), [1.4, 1.5, 1.4]);
  // a kind nobody declared (also a newer version of a standard kind): one metre
  assert.deepEqual(extent(el('u', 'plot/unknown'), kinds), [1, 1, 1]);
  assert.deepEqual(extent(el('w2', 'std/well@2'), []), [1, 1, 1]);
});

test('the standard vocabulary: every kind has a box and a renderer entry, with its exact version', () => {
  const dir = new URL('packages/xirang/src/xirang/std/', repo);
  const ids: string[] = [];
  for (const f of readdirSync(dir).filter((n) => n.endsWith('.json'))) {
    const kind = json(`packages/xirang/src/xirang/std/${f}`) as { id: string; bbox: unknown };
    ids.push(kind.id);
    assert.deepEqual(STD_BBOX[kind.id], kind.bbox, kind.id);
    assert.ok(drawnKind(kind.id), kind.id);
  }
  assert.deepEqual(Object.keys(STD_BBOX).sort(), ids.sort());
  assert.deepEqual(Object.keys(DRAWN_KINDS).sort(), ids.sort());
  // X-38: another version of a kind is another kind; this client draws it generically
  assert.ok(!drawnKind('std/computer@2'));
  assert.ok(!drawnKind('std/computer'));
  assert.ok(!drawnKind('plot/computer'));
});

test("detail budget: Sora's house and the meadow are drawn in full", () => {
  for (const name of ['house.json', 'meadow.json']) {
    const info = parsePlotInfo(json(`world/plots/${name}`), { template: true });
    assert.ok(info);
    const detailed = detailedElements(info.elements);
    assert.equal(detailed.size, info.elements.length, name);
    const cost = info.elements.reduce((sum, e) => sum + DRAWN_KINDS[e.kind], 0);
    assert.ok(cost <= PLOT_DRAW_BUDGET / 2, `${name} costs ${cost}`);
  }
});

test('detail budget: a plot full of dear elements is mostly generic shapes', () => {
  // X-16: 4096 elements is a valid plot; drawing each one in full is not affordable
  const many = Array.from({ length: 4096 }, (_, i) => el(`e${i}`, i % 2 ? 'std/weeping_cherry@1' : 'std/sign@1', { text: `sign ${i}` }));
  const detailed = detailedElements(many);
  const cost = many.filter((e) => detailed.has(e.id)).reduce((sum, e) => sum + DRAWN_KINDS[e.kind], 0);
  assert.ok(cost <= PLOT_DRAW_BUDGET);
  assert.ok(detailed.size < 300);
  // in order: the first elements get their look, a cheaper one later may still fit
  assert.ok(detailed.has('e0') && detailed.has('e1'));
  const cherries = many.filter((e) => e.kind === 'std/weeping_cherry@1' && detailed.has(e.id)).length;
  assert.ok(cherries <= PLOT_DRAW_BUDGET / DRAWN_KINDS['std/weeping_cherry@1']);
  // unknown kinds are generic anyway and cost nothing
  assert.equal(detailedElements([el('x', 'plot/x'), el('y', 'std/well@9')]).size, 0);
});

test('detail budget: a plot gets a few point lights, however cheap its lamps', () => {
  const lamps = Array.from({ length: 100 }, (_, i) => el(`l${i}`, 'std/floor_lamp@1'));
  const detailed = detailedElements([...lamps, el('w', 'std/well@1')]);
  assert.equal(detailed.size, PLOT_LIGHTS / KIND_LIGHTS['std/floor_lamp@1'] + 1);
  assert.ok(detailed.has('w'));
  // the house's lamps all fit
  const info = parsePlotInfo(json('world/plots/house.json'), { template: true });
  assert.ok(info);
  const lights = info.elements.reduce((n, e) => n + (KIND_LIGHTS[e.kind] ?? 0), 0);
  assert.ok(lights > 0 && lights <= PLOT_LIGHTS);
});
