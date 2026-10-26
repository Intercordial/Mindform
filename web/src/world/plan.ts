import * as THREE from 'three';

/**
 * The house plan: where the studio, the engawa, the garden corridor, the pond
 * and the trees sit in world coordinates (metres; the studio floor is y = 0).
 * Shared by the garden builder, the navigation grid and the floor-height
 * lookup that lets characters step down from the engawa into the garden.
 *
 *            z = -12.6  (far edge of the garden board)
 *   +-------------------------------------------+
 *   |              pond (gourd)      pavilion   |
 *   |   bridge ->  )(                 [koto]    |
 *   |                 weeping cherry   corridor |
 *   |  lantern                          ||      |
 *   |=========== engawa ===================+    |
 *   |   [   studio (house)    ]  door at the back wall
 *            z = +2.6
 */

/** Garden ground level: the engawa (and the studio floor) are one step above it. */
export const GROUND_Y = -0.45;
/** Pond water surface. */
export const WATER_Y = GROUND_Y - 0.13;

/** The studio's footprint (outer faces of the back and left walls). */
export const HOUSE = { x0: -3.34, x1: 3.2, z0: -2.74, z1: 2.6, wallH: 2.8 } as const;
/** The garden door (the studio's sliding glass window-door) in the back wall. */
export const DOOR = { x: -0.25, w: 1.5, h: 2.02 } as const;

/** Raised wooden veranda along the back of the house. */
export const ENGAWA = { x0: -3.5, x1: 5.1, z0: -3.95, z1: -2.74 } as const;
/** Stone steps from the engawa down to the garden, in front of the door. */
export const STEPS = { x0: -0.95, x1: 0.45, z0: -4.75, z1: -3.95 } as const;

/** Covered corridor (回廊) from the engawa's east end into the garden, ending at a pavilion. */
export const CORRIDOR = { x0: 3.7, x1: 5.1, z0: -9.7, z1: -3.95 } as const;
/** Opening in the corridor's garden-side railing with a step down. */
export const CORRIDOR_GAP = { z0: -7.55, z1: -6.75 } as const;
export const PAVILION = { x0: 3.15, x1: 5.65, z0: -12.05, z1: -9.7 } as const;

/** The garden board (the diorama base) behind the house; the studio keeps its own slab. */
export const BOARD = { x0: -6.4, x1: 6.1, z0: -12.6, z1: HOUSE.z0 } as const;
/** Navigation covers the board and the studio. */
export const NAV_BOX = { x0: BOARD.x0, x1: BOARD.x1, z0: BOARD.z0, z1: HOUSE.z1 } as const;

export const CHERRY = { x: 1.55, z: -6.55, height: 4.9, radius: 3.0 } as const;
/** The smaller weeping cherry beside the house. */
export const CHERRY_SMALL = { x: -5.25, z: -4.35, height: 3.2, radius: 1.75 } as const;

/** Gourd-shaped pond (hyōtan-ike): two ellipse lobes joined at a waist. */
const LOBES = [
  { x: 0.35, z: -9.25, rx: 2.55, rz: 1.75, rot: -0.18 },
  { x: -3.25, z: -9.05, rx: 1.65, rz: 1.35, rot: 0.35 },
] as const;

/** Arched bridge across the pond's waist. */
export const BRIDGE = { x: -1.72, z: -9.1, yaw: 0.12, length: 3.6, width: 0.92, rise: 0.46 } as const;

/**
 * Stone lanterns. `drop` shortens a kasuga's pillar: the one by the lantern
 * zone has its light box ~1.03 m above the ground, where a character lighting
 * it reaches (the box axis is 0.45 m in front of the zone position).
 */
export const LANTERNS = [
  { kind: 'kasuga', x: -2.35, z: -5.35, yaw: 0.4, scale: 1.0, drop: 0.4 },
  { kind: 'kasuga', x: 2.85, z: -10.55, yaw: -0.3, scale: 0.95, drop: 0 },
  { kind: 'yukimi', x: 0.55, z: -7.55, yaw: 0.2, scale: 1.0, drop: 0 },
  { kind: 'oki', x: -4.85, z: -7.35, yaw: 0.9, scale: 1.0, drop: 0 },
] as const;

/** Stepping-stone paths (polylines on the ground). */
export const PATHS: [number, number][][] = [
  // from the engawa steps toward the bridge
  [[-0.25, -4.95], [-0.7, -5.9], [-1.35, -6.75], [-1.62, -7.45]],
  // from the steps toward the cherry and along the pond to the corridor step
  [[-0.05, -5.0], [0.55, -5.5], [1.0, -5.1], [2.25, -5.35], [3.05, -6.4], [3.25, -7.15]],
  // south bank: from the bridge's far end around to the second lantern
  [[-1.85, -10.95], [-1.0, -11.5], [0.4, -11.55], [1.8, -11.25], [2.45, -10.8]],
  // west: from the bridge's near end to the little lantern
  [[-1.85, -7.4], [-2.7, -6.7], [-3.7, -6.75], [-4.5, -7.15]],
];

const smin = (a: number, b: number, k: number) => {
  const h = Math.max(k - Math.abs(a - b), 0) / k;
  return Math.min(a, b) - h * h * k * 0.25;
};

function lobeSdf(l: (typeof LOBES)[number], x: number, z: number): number {
  const c = Math.cos(l.rot);
  const s = Math.sin(l.rot);
  const dx = x - l.x;
  const dz = z - l.z;
  const lx = dx * c - dz * s;
  const lz = dx * s + dz * c;
  const nx = lx / l.rx;
  const nz = lz / l.rz;
  const rho = Math.hypot(nx, nz);
  const th = Math.atan2(nz, nx);
  const wobble = 1 + 0.05 * Math.sin(3 * th + 1.3) + 0.035 * Math.sin(5 * th + 0.4);
  return (rho - wobble) * Math.min(l.rx, l.rz);
}

/** Approximate signed distance to the pond shore in metres (negative = water). */
export function pondSdf(x: number, z: number): number {
  return smin(lobeSdf(LOBES[0], x, z), lobeSdf(LOBES[1], x, z), 0.9);
}

/** Bounding box of the pond (for the water plane and the mask texture). */
export const POND_BOX = { x0: -5.3, x1: 3.1, z0: -11.3, z1: -7.1 } as const;

export function inBoard(x: number, z: number): boolean {
  return x >= BOARD.x0 && x <= BOARD.x1 && z >= BOARD.z0 && z <= BOARD.z1;
}

const inRect = (r: { x0: number; x1: number; z0: number; z1: number }, x: number, z: number) =>
  x >= r.x0 && x <= r.x1 && z >= r.z0 && z <= r.z1;

const ramp = (a: number, b: number, x: number) => THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);

const BRIDGE_COS = Math.cos(BRIDGE.yaw);
const BRIDGE_SIN = Math.sin(BRIDGE.yaw);
// the span runs along +z rotated by yaw
const bridgeS = (x: number, z: number) => (x - BRIDGE.x) * BRIDGE_SIN + (z - BRIDGE.z) * BRIDGE_COS;
const bridgeT = (x: number, z: number) => (x - BRIDGE.x) * BRIDGE_COS - (z - BRIDGE.z) * BRIDGE_SIN;

/** Bridge frame: (s along the span from -L/2..L/2, t across). */
export function bridgeLocal(x: number, z: number): { s: number; t: number } {
  return { s: bridgeS(x, z), t: bridgeT(x, z) };
}

/** Whether a floor point is on the bridge deck (where `floorY` follows the arch). */
export function onBridge(x: number, z: number): boolean {
  return Math.abs(bridgeS(x, z)) <= BRIDGE.length / 2 && Math.abs(bridgeT(x, z)) <= BRIDGE.width / 2 + 0.05;
}

/** Whether a point is over open water (in the pond and not on the bridge). */
export function overWater(x: number, z: number): boolean {
  if (x < POND_BOX.x0 || x > POND_BOX.x1 || z < POND_BOX.z0 || z > POND_BOX.z1) return false;
  return pondSdf(x, z) < 0 && !onBridge(x, z);
}

/** Deck height of the arched bridge at span position s. */
export function bridgeDeckY(s: number): number {
  const u = THREE.MathUtils.clamp((2 * s) / BRIDGE.length, -1, 1);
  return GROUND_Y + 0.04 + BRIDGE.rise * (1 - u * u);
}

/**
 * Walking surface height at (x, z): the studio, engawa and corridor are at 0,
 * the garden one step lower; the steps and the bridge are ramps. The outer
 * strip of the engawa is where characters sit with their legs over the edge,
 * so their "floor" there is the garden.
 */
export function floorY(x: number, z: number): number {
  // (allocation-free: XR picking marches rays against it)
  if (onBridge(x, z)) return bridgeDeckY(bridgeS(x, z));
  if (x >= HOUSE.x0 && x <= HOUSE.x1 && z >= HOUSE.z0) return 0;
  if (inRect(STEPS, x, z) || (x >= STEPS.x0 && x <= STEPS.x1 && z >= ENGAWA.z0 && z <= -3.4)) {
    return GROUND_Y * ramp(-3.5, -4.6, z);
  }
  if (inRect(ENGAWA, x, z)) {
    if (x > CORRIDOR.x0 - 0.05) return 0; // corner with the corridor
    // the edge where one sits: the floor drops to the garden
    return GROUND_Y * ramp(-3.45, -3.72, z);
  }
  if (inRect(CORRIDOR, x, z) || inRect(PAVILION, x, z)) return 0;
  if (z >= CORRIDOR_GAP.z0 && z <= CORRIDOR_GAP.z1 && x >= CORRIDOR.x0 - 0.55 && x < CORRIDOR.x0) {
    return GROUND_Y * ramp(CORRIDOR.x0 - 0.05, CORRIDOR.x0 - 0.5, x);
  }
  return GROUND_Y;
}

/** Point-to-polyline distance (for the paths). */
export function pathDistance(x: number, z: number): number {
  let best = Infinity;
  for (const p of PATHS) {
    for (let i = 0; i < p.length - 1; i++) {
      const [ax, az] = p[i];
      const [bx, bz] = p[i + 1];
      const vx = bx - ax;
      const vz = bz - az;
      const t = THREE.MathUtils.clamp(((x - ax) * vx + (z - az) * vz) / (vx * vx + vz * vz), 0, 1);
      best = Math.min(best, Math.hypot(x - ax - vx * t, z - az - vz * t));
    }
  }
  return best;
}

/** Garden spots one walks to under the trees (kept clear below head height). */
const CLEAR_SPOTS: [number, number][] = [
  [0.35, -5.75],
  [-0.55, -6.95],
  [(STEPS.x0 + STEPS.x1) / 2, -4.8],
];

/**
 * How low blossom may hang at (x, z): never through the engawa, its eave or
 * the corridor; above head height over the paths and the spots one stands in.
 * `margin` shrinks those clear places (where a head of that size stays clear).
 */
export function blossomClearance(x: number, z: number, margin = 0): number {
  if (z > ENGAWA.z0 - 0.35 + margin && x > ENGAWA.x0 - 0.4 + margin) return 2.9; // engawa and its eave
  if (x > CORRIDOR.x0 - 0.55 + margin && z > PAVILION.z0 - 0.4 + margin) return 3.05; // corridor and pavilion roofs
  const head = GROUND_Y + 2.0;
  if (pathDistance(x, z) < 0.6 - margin) return head;
  for (const [cx, cz] of CLEAR_SPOTS) if (Math.hypot(x - cx, z - cz) < 0.75 - margin) return head;
  return -Infinity;
}

/**
 * Where the cherries' strands hang below head height (~1.95 m): a ring under
 * the big tree (its middle stays clear: one can stand under it) and all of the
 * small one. Measured on the built trees (sakura.ts), with room for a head.
 */
const CURTAINS = [
  { x: CHERRY.x, z: CHERRY.z, r0: 1.2, r1: 3.6 },
  { x: CHERRY_SMALL.x, z: CHERRY_SMALL.z, r0: 0, r1: 2.3 },
] as const;
/** A head, the flowers' size and their sway: closer than this to hanging blossom is in it. */
const HEAD_MARGIN = 0.35;

/**
 * Whether a standing person's head would be in hanging blossom at (x, z)
 * (where the owner may not teleport while immersed; the characters' own
 * paths keep to the navigation grid).
 */
export function underBlossom(x: number, z: number): boolean {
  for (const c of CURTAINS) {
    const r = Math.hypot(x - c.x, z - c.z);
    if (r > c.r0 && r < c.r1) return blossomClearance(x, z, HEAD_MARGIN) === -Infinity;
  }
  return false;
}

/** Interface of the navigation grid used for painting walkable areas. */
export interface NavPainter {
  paint(fn: (x: number, z: number) => boolean | null): void;
}

/** Paint the garden's walkable surfaces (the studio paints its own floor). */
export function paintGardenNav(nav: NavPainter): void {
  nav.paint((x, z) => {
    // the door through the back wall
    if (x > DOOR.x - DOOR.w / 2 + 0.05 && x < DOOR.x + DOOR.w / 2 - 0.05 && z > HOUSE.z0 - 0.12 && z < -2.5) return true;
    if (z > HOUSE.z0) return x >= HOUSE.x0 && x <= HOUSE.x1 ? null : false; // the studio paints its own floor
    const b = bridgeLocal(x, z);
    if (Math.abs(b.s) <= BRIDGE.length / 2 + 0.1 && Math.abs(b.t) <= BRIDGE.width / 2) return true;
    if (inRect(ENGAWA, x, z)) {
      // the sitting edge is walkable only at the steps and the corridor corner
      if (z < -3.5 && !(x > STEPS.x0 && x < STEPS.x1) && x < CORRIDOR.x0) return false;
      return true;
    }
    if (inRect(STEPS, x, z)) return x > STEPS.x0 + 0.05 && x < STEPS.x1 - 0.05;
    if (inRect(CORRIDOR, x, z) || inRect(PAVILION, x, z)) {
      // railings along the corridor and pavilion edges
      const edge = 0.08;
      if (x > CORRIDOR.x1 - edge && z > PAVILION.z1) return false;
      if (x < CORRIDOR.x0 + edge && z > PAVILION.z1 && !(z > CORRIDOR_GAP.z0 && z < CORRIDOR_GAP.z1)) return false;
      if (inRect(PAVILION, x, z) && (x < PAVILION.x0 + edge || x > PAVILION.x1 - edge || z < PAVILION.z0 + edge)) return false;
      return true;
    }
    if (z > CORRIDOR_GAP.z0 + 0.05 && z < CORRIDOR_GAP.z1 - 0.05 && x >= CORRIDOR.x0 - 0.6 && x < CORRIDOR.x0) return true;
    if (!inBoard(x, z)) return false;
    if (x > CORRIDOR.x0 - 0.05 && z > CORRIDOR.z0 - 0.05) return false; // under/behind the corridor
    if (inRect(PAVILION, x, z) || (x > PAVILION.x0 - 0.05 && z < PAVILION.z1)) return false;
    if (x < BOARD.x0 + 0.15 || z < BOARD.z0 + 0.15 || x > BOARD.x1 - 0.15) return false;
    return pondSdf(x, z) > 0.12;
  });
}

/**
 * The koto lies on the pavilion floor (strings ~0.3 m high), across in front
 * of the player, who kneels 0.35 m east of it facing the garden.
 */
export const KOTO = { x: 4.4, z: -10.95, playerX: 4.75 } as const;
