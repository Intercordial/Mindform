// Unit tests for the XR pick shapes (src/world/pick.ts): ray intersections, boxes from an element's bounds and
// moving shapes between frames. Run with: cd web && npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { parsePlayChannel, playChannel } from '../src/media/channels.ts';
import { placedBox, rayBox, rayCapsule, rayCylinder, rayShape, raySphere, shiftShape, type PickShape, type V3 } from '../src/world/pick.ts';

const v = (x: number, y: number, z: number): V3 => ({ x, y, z });
const dir = (x: number, y: number, z: number): V3 => {
  const l = Math.hypot(x, y, z);
  return v(x / l, y / l, z / l);
};
const near = (a: number, b: number, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} != ${b}`);

test('sphere: the near side, misses, and a ray from inside', () => {
  near(raySphere(v(0, 0, 0), v(0, 0, 1), v(0, 0, 5), 1), 4);
  assert.equal(raySphere(v(0, 0, 0), v(0, 0, 1), v(3, 0, 5), 1), Infinity);
  assert.equal(raySphere(v(0, 0, 0), v(0, 0, -1), v(0, 0, 5), 1), Infinity); // behind
  assert.equal(raySphere(v(0, 0, 5), v(0, 0, 1), v(0, 0, 5), 1), Infinity); // inside
});

test('box: axis aligned and turned', () => {
  near(rayBox(v(0, 0, 0), v(0, 0, 1), v(0, 0, 5), v(1, 1, 1), 0), 4);
  // a long box turned 90 degrees: its long side now runs along x
  const long = v(0.2, 0.5, 2);
  assert.equal(rayBox(v(1.5, 0, 0), v(0, 0, 1), v(0, 0, 5), long, 0), Infinity);
  near(rayBox(v(1.5, 0, 0), v(0, 0, 1), v(0, 0, 5), long, Math.PI / 2), 4.8);
  assert.equal(rayBox(v(0, 0, 5), v(0, 0, 1), v(0, 0, 5), v(1, 1, 1), 0), Infinity); // inside
});

test('cylinder: side, cap, and inside', () => {
  near(rayCylinder(v(0, 1, -5), v(0, 0, 1), v(0, 0, 0), 0.5, 2), 4.5);
  near(rayCylinder(v(0, 5, 0), v(0, -1, 0), v(0, 0, 0), 0.5, 2), 3);
  assert.equal(rayCylinder(v(0, 3, -5), v(0, 0, 1), v(0, 0, 0), 0.5, 2), Infinity); // above it
  assert.equal(rayCylinder(v(0, 1, 0), v(0, 0, 1), v(0, 0, 0), 0.5, 2), Infinity); // inside
});

test('capsule: the body between the ends, the caps, and a ray from inside', () => {
  const a = v(0, 0.22, 0);
  const b = v(0, 1.3, 0);
  near(rayCapsule(v(0, 0.8, -3), v(0, 0, 1), a, b, 0.22), 3 - 0.22);
  near(rayCapsule(v(0, 3, 0), v(0, -1, 0), a, b, 0.22), 3 - 1.52);
  assert.equal(rayCapsule(v(1, 0.8, -3), v(0, 0, 1), a, b, 0.22), Infinity);
  assert.equal(rayCapsule(v(0, 0.8, 0), v(0, 0, 1), a, b, 0.22), Infinity);
});

test('surface: where `inside` holds, from above only', () => {
  const pond: PickShape = { type: 'surface', y: -0.58, inside: (x, z) => Math.hypot(x, z + 8) < 2 };
  const o = v(0, 1.0, -4);
  const t = rayShape(o, dir(0, -1.58, -4), pond);
  near(t, Math.hypot(1.58, 4));
  assert.equal(rayShape(o, dir(0, -1.58, 4), pond), Infinity); // lands outside the water
  assert.equal(rayShape(o, dir(0, 1, -1), pond), Infinity); // looking up
});

test('a box from an element bounds follows its position and yaw', () => {
  // a 2 x 1 x 0.5 piece standing on its origin, shifted 0.5 m forward in its own frame
  const box = placedBox(v(-1, 0, 0.25), v(1, 1, 0.75), v(10, 0, 20), Math.PI / 2);
  assert.ok(box && box.type === 'box');
  near(box.centre.x, 10.5); // its own +z turned by 90 degrees is +x
  near(box.centre.y, 0.5);
  near(box.centre.z, 20);
  assert.deepEqual([box.half.x, box.half.y, box.half.z], [1, 0.5, 0.25]);
  // a ray along -x at the box's height hits its near face, 0.25 m in front of the centre
  near(rayShape(v(20, 0.5, 20), v(-1, 0, 0), box), 20 - 10.75);
  // capped below a ceiling, and nothing for empty bounds
  const capped = placedBox(v(-1, 0, -1), v(1, 4, 1), v(0, 0, 0), 0, 2.8);
  assert.ok(capped && capped.type === 'box');
  near(capped.half.y, 1.4);
  assert.equal(placedBox(v(0, 0, 0), v(0, 1, 1), v(0, 0, 0), 0), null);
});

test('shapes move between frames (site -> plot -> render), surfaces ask in their own frame', () => {
  const s = shiftShape({ type: 'sphere', centre: v(1, 2, 3), r: 0.5 }, 128, 0, -128);
  assert.deepEqual(s, { type: 'sphere', centre: v(129, 2, -125), r: 0.5 });
  const c = shiftShape({ type: 'cylinder', base: v(0, -0.5, 0), r: 0.3, h: 2 }, 1, 1, 1);
  assert.ok(c.type === 'cylinder');
  assert.deepEqual([c.base.x, c.base.y, c.base.z], [1, 0.5, 1]);
  const pond = shiftShape({ type: 'surface', y: -0.58, inside: (x, z) => Math.hypot(x, z) < 1 }, 128, 0, 0);
  assert.ok(pond.type === 'surface');
  assert.equal(pond.inside(128.5, 0), true);
  assert.equal(pond.inside(0.5, 0), false);
  // the original stays where it was
  const orig: PickShape = { type: 'box', centre: v(0, 0, 0), half: v(1, 1, 1), yaw: 0.3 };
  const moved = shiftShape(orig, 5, 0, 0);
  assert.ok(orig.type === 'box' && moved.type === 'box');
  assert.equal(orig.centre.x, 0);
  assert.equal(moved.centre.x, 5);
  assert.equal(moved.yaw, 0.3);
});

test('a piece is routed (XR spatial audio) by what is played and where', () => {
  const ch = playChannel({ plot: [1, -2], element: 'koto', instrument: 'koto' });
  assert.equal(ch, 'play|1,-2|koto|koto');
  assert.deepEqual(parsePlayChannel(ch), { plot: '1,-2', element: 'koto', instrument: 'koto' });
  assert.deepEqual(parsePlayChannel(playChannel({ instrument: 'piano' })), { plot: '', element: '', instrument: 'piano' });
  assert.equal(parsePlayChannel('sora'), null);
  assert.equal(parsePlayChannel('wind_chime'), null);
});
