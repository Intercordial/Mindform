import * as THREE from 'three';
import type { Footprint } from './furniture';
import { buildGarden, type AmbientEffect, type Garden } from './garden';
import type { LightRig } from './lighting';
import { NavGrid } from './nav';
import type { PickShape } from './pick';
import { CHERRY, DOOR, GROUND_Y, HOUSE, NAV_BOX, floorY, overWater, underBlossom } from './plan';
import type { RuntimeQuality } from './quality';
import { buildRoomShell, type RoomShell } from './room';

/**
 * Sora's house as a site: the scene of `std/spring_garden@1` (terrain, pond,
 * architecture, cherry trees, lanterns, koto, effects) with the studio shell
 * of `std/room@1`, one navigation grid over both, the floor heights (engawa,
 * steps, the arched bridge) and the two camera viewpoints with their light
 * rigs. Everything is in the site's frame: the garden element's position,
 * which for Sora's house is the plot centre (the house frame of M6, so plan.ts
 * is unchanged). Furniture and the other elements are drawn by their kinds.
 */

export interface ViewSpec {
  id: string;
  /** Camera direction from the focus: azimuth (radians, atan2(x, z)) and elevation. */
  az: number;
  el: number;
  focus: THREE.Vector3;
  /** Points that must fit on screen. */
  bounds: THREE.Vector3[];
  /** The house's studio (0) .. garden (1) blend: light rig, roof fade, pond reflection. */
  blend?: number;
  /** 1: a wide view that shows the neighbouring plots (open land, the map). */
  wide?: number;
  /** 1: the map: plot boards with their names and edges. */
  map?: number;
  /** Camera clipping and the farthest the solver may place the camera. */
  near?: number;
  far?: number;
  maxDist?: number;
}

/** A footprint placed in the site's frame. */
export interface PlacedFootprint {
  fp: Footprint;
  x: number;
  z: number;
  yaw: number;
}

export interface HouseSite {
  group: THREE.Group;
  room: RoomShell | null;
  garden: Garden;
  nav: NavGrid;
  /** Whether a site-frame point is inside the hand-made navigation (the board and the studio). */
  inNav(x: number, z: number): boolean;
  /** Rebuild the navigation with the footprints of the elements standing on the site. */
  rebuildNav(footprints: PlacedFootprint[]): void;
  /** Walking surface height (studio and engawa 0, garden lower, bridge arched), site frame. */
  floorY(x: number, z: number): number;
  /** Whether a site-frame point is inside the studio (else, inside the navigation, the garden). */
  inRoom(x: number, z: number): boolean;
  /** Over open water (the pond, not its bridge), site frame. */
  overWater(x: number, z: number): boolean;
  /** Whether a standing person's head would be in the cherries' hanging blossom (no teleporting there), site frame. */
  underBlossom(x: number, z: number): boolean;
  /** Look-at points of the garden's parts (site frame). */
  anchors: Garden['anchors'];
  /** Pick shapes (XR) of the garden's parts, site frame. */
  shapes: Garden['shapes'];
  /** The studio's walls as ray occluders (no pointing or teleporting through them), site frame. */
  occluders: PickShape[];
  /** Where an ambient effect's sound comes from (site frame), null if nowhere. */
  soundAt(effect: string): THREE.Vector3 | null;
  /** The studio view (when the room is there) and the garden view, site frame. */
  views: { room: ViewSpec | null; garden: ViewSpec };
  rigs: { studio: LightRig; garden: LightRig };
  /** The sky changed (from the lighting). */
  setSky(d: number, skyTop: THREE.Color, skyLow: THREE.Color, sunDir: THREE.Vector3, sunColor: THREE.Color): void;
  /** 0 = studio view .. 1 = garden view: roof and pond reflection. */
  setViewBlend(k: number): void;
  /** Fix the roof (0 hidden .. 1 on) whatever the view blend, e.g. a ceiling while immersed; null follows the blend again. */
  setRoofOverride(k: number | null): void;
  setLanterns(lit: boolean, instant?: boolean): void;
  setKotoPlaying(on: boolean): void;
  /** The koi gather near a point (site frame). */
  feed(at?: THREE.Vector3): void;
  ambient(effect: string): void;
  setPixelScale(px: number): void;
  setQuality(q: RuntimeQuality): void;
  setLowDetail(on: boolean): void;
  /** World position (x, z) of the site's origin. */
  setOrigin(x: number, z: number): void;
  update(dt: number): void;
  dispose(): void;
}

const AMBIENT_EFFECTS = new Set<AmbientEffect>(['petal_gust', 'koi_splash', 'bird', 'wind_chime', 'lantern_flicker']);

export interface SiteOptions {
  /** The studio: size and centre (site frame), or null for a garden alone. */
  room: { size: [number, number, number]; centre: THREE.Vector3 } | null;
  /** x of the garden door (the studio's window element), site frame. */
  doorX: number | null;
  renderer: THREE.WebGLRenderer | null;
}

export function buildHouseSite(opts: SiteOptions): HouseSite {
  const group = new THREE.Group();
  group.name = 'site:house';
  const roomC = opts.room?.centre ?? new THREE.Vector3();
  const [W, H, D] = opts.room?.size ?? [6.4, 2.8, 5.2];
  const hw = W / 2;
  const hd = D / 2;
  const winX = opts.doorX ?? DOOR.x;

  const garden = buildGarden(opts.renderer);
  // the garden's architecture and paths meet the studio at its door: there is always one
  const room = opts.room ? buildRoomShell(opts.room.size, winX - roomC.x) : null;
  if (room) {
    room.group.position.copy(roomC);
    group.add(room.group);
  }
  group.add(garden.group);

  // ---- navigation over both areas -------------------------------------------------
  let nav = new NavGrid(NAV_BOX.x0, NAV_BOX.z0, NAV_BOX.x1 - NAV_BOX.x0, NAV_BOX.z1 - NAV_BOX.z0, 0.1, 0.2);
  const rebuildNav = (footprints: PlacedFootprint[]) => {
    nav = new NavGrid(NAV_BOX.x0, NAV_BOX.z0, NAV_BOX.x1 - NAV_BOX.x0, NAV_BOX.z1 - NAV_BOX.z0, 0.1, 0.2);
    if (room) nav.paint((x, z) => (x > roomC.x - hw && x < roomC.x + hw && z > roomC.z - hd && z < roomC.z + hd ? true : null));
    garden.paintNav(nav);
    nav.build();
    for (const f of footprints) nav.addFootprint(f.fp, f.x, f.z, f.yaw);
    for (const f of garden.footprints) nav.addFootprint(f.hx ? { hx: f.hx, hz: f.hz ?? f.hx } : { r: f.r }, f.x, f.z, 0);
    site.nav = nav;
  };

  // ---- light rigs ---------------------------------------------------------------------
  // studio: the same light as before the garden existed (low sun through the window, fill from the viewer)
  const studioRig: LightRig = {
    sunDir: new THREE.Vector3(2.4, 5.6, -6.6).normalize(),
    shadowCentre: new THREE.Vector3(winX - 0.7, 0, -0.2),
    shadowHalf: 5,
    fillDir: new THREE.Vector3(4.5, 4.2, 7.5).normalize(),
    hemiGround: new THREE.Color('#d8b48f'),
    moon: 0.12,
  };
  // garden: side light from the east (camera right), shadows falling across the lawn
  const gardenRig: LightRig = {
    sunDir: new THREE.Vector3(0.72, 0.66, -0.2).normalize(),
    shadowCentre: new THREE.Vector3(-0.2, GROUND_Y, -7.3),
    shadowHalf: 8.6,
    fillDir: new THREE.Vector3(-0.55, 0.55, -0.75).normalize(),
    hemiGround: new THREE.Color('#a9b77f'),
    moon: 0.55,
  };

  // ---- views ----------------------------------------------------------------------------
  const corners = (x0: number, x1: number, y0: number, y1: number, z0: number, z1: number) => {
    const out: THREE.Vector3[] = [];
    for (const x of [x0, x1]) for (const y of [y0, y1]) for (const z of [z0, z1]) out.push(new THREE.Vector3(x, y, z));
    return out;
  };
  const T = 0.14;
  const roomView: ViewSpec | null = room
    ? {
        id: 'studio',
        az: THREE.MathUtils.degToRad(36),
        el: THREE.MathUtils.degToRad(27),
        focus: room.focus.clone().add(roomC),
        bounds: corners(-hw - T, hw, -0.18, H, -hd - T, hd).map((p) => p.add(roomC)),
        blend: 0,
      }
    : null;
  const gardenView: ViewSpec = {
    id: 'garden',
    az: THREE.MathUtils.degToRad(-144),
    el: THREE.MathUtils.degToRad(27),
    focus: new THREE.Vector3(-0.1, 0.4, -7.0),
    bounds: [
      ...corners(-6.0, 5.7, GROUND_Y - 0.3, GROUND_Y, -12.4, -3.4),
      new THREE.Vector3(CHERRY.x, GROUND_Y + CHERRY.height + 0.35, CHERRY.z),
      new THREE.Vector3(-1.2, HOUSE.wallH + 1.0, HOUSE.z0),
    ],
    blend: 1,
  };

  const smooth = (a: number, b: number, x: number) => {
    const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
    return t * t * (3 - 2 * t);
  };
  // the last sky, so lighting a lantern can re-tint the blossoms at once
  let sky: Parameters<HouseSite['setSky']> | null = null;
  let blend = 0;
  let roofOverride: number | null = null;
  const applyRoof = () => garden.setRoof(roofOverride ?? smooth(0.2, 0.8, blend));

  // ---- pick occluders (XR): the studio's back wall around the garden door, and its left wall --------------
  const wallBox = (x0: number, x1: number, y0: number, y1: number, z0: number, z1: number): PickShape => ({
    type: 'box',
    centre: new THREE.Vector3((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2).add(roomC),
    half: new THREE.Vector3((x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2),
    yaw: 0,
  });
  const occluders: PickShape[] = [];
  if (room) {
    const dx = winX - roomC.x;
    const dl = dx - DOOR.w / 2;
    const dr = dx + DOOR.w / 2;
    occluders.push(
      wallBox(-hw - T, dl, 0, H, -hd - T, -hd),
      wallBox(dr, hw, 0, H, -hd - T, -hd),
      wallBox(dl, dr, DOOR.h, H, -hd - T, -hd),
      wallBox(-hw - T, -hw, 0, H, -hd - T, hd),
    );
  }

  const site: HouseSite = {
    group,
    room,
    garden,
    nav,
    inNav: (x, z) => x >= NAV_BOX.x0 && x <= NAV_BOX.x1 && z >= NAV_BOX.z0 && z <= NAV_BOX.z1,
    rebuildNav,
    floorY,
    inRoom: (x, z) => !!room && x > roomC.x - hw - T && x < roomC.x + hw && z > roomC.z - hd - 0.02 && z < roomC.z + hd,
    overWater,
    underBlossom,
    anchors: garden.anchors,
    shapes: garden.shapes,
    occluders,
    soundAt: (effect) => garden.soundAt(effect),
    views: { room: roomView, garden: gardenView },
    rigs: { studio: studioRig, garden: gardenRig },
    setSky(...args) {
      sky = args;
      garden.setDaylight(...args);
    },
    setViewBlend(k) {
      blend = THREE.MathUtils.clamp(k, 0, 1);
      applyRoof();
      garden.setReflect(smooth(0.25, 0.75, blend));
    },
    setRoofOverride(k) {
      roofOverride = k === null ? null : THREE.MathUtils.clamp(k, 0, 1);
      applyRoof();
    },
    setLanterns(lit, instant) {
      garden.setLanterns(lit, instant);
      if (sky) garden.setDaylight(...sky);
    },
    setKotoPlaying: (on) => garden.setKotoPlaying(on),
    feed: (at) => garden.feed(at),
    ambient(effect) {
      if (AMBIENT_EFFECTS.has(effect as AmbientEffect)) garden.ambient(effect as AmbientEffect);
    },
    setPixelScale: (px) => garden.setPixelScale(px),
    setQuality: (q) => garden.setQuality(q),
    setLowDetail: (on) => garden.setLowDetail(on),
    setOrigin: (x, z) => garden.setOrigin(x, z),
    update(dt) {
      garden.update(dt);
    },
    dispose() {
      garden.dispose();
      room?.dispose();
      group.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) m.geometry.dispose();
      });
      group.removeFromParent();
    },
  };
  rebuildNav([]);
  return site;
}
