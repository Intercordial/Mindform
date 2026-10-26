import * as THREE from 'three';
import { backdropFor } from '../daylight';
import type { Layout } from '../protocol';
import { buildGarden, type AmbientEffect, type Garden } from './garden';
import { NavGrid } from './nav';
import { CHERRY, DOOR, GROUND_Y, HOUSE, NAV_BOX, floorY } from './plan';
import { QUALITY, type RuntimeQuality } from './quality';
import { buildRoom, type Room } from './room';
import { REFLECT_LAYER } from './water';
import type { ComputerScreen } from './screen';

/**
 * Everything static in the world: the studio and the garden in one set of
 * coordinates, one navigation grid over both, the floor heights, the lights
 * (whose angle and shadow frustum follow the area being viewed) and the
 * camera viewpoints per area.
 */

export interface ViewSpec {
  id: string;
  /** Camera direction from the focus: azimuth (radians, atan2(x, z)) and elevation. */
  az: number;
  el: number;
  focus: THREE.Vector3;
  /** Points that must fit on screen. */
  bounds: THREE.Vector3[];
}

/** An analytic shape for ray picking (XR): rays never test the detailed meshes. */
export type PickShape =
  | { type: 'sphere'; centre: THREE.Vector3; r: number }
  /** A box turned by `yaw` about y (`half` = half extents in its own frame). */
  | { type: 'box'; centre: THREE.Vector3; half: THREE.Vector3; yaw: number }
  /** An upright cylinder standing on `base`. */
  | { type: 'cylinder'; base: THREE.Vector3; r: number; h: number }
  /** A horizontal surface at `y`, where `inside` holds (the pond's water). */
  | { type: 'surface'; y: number; inside(x: number, z: number): boolean };

export interface Pickable {
  /** Layout object id; null for occluders (walls) that only stop rays. */
  id: string | null;
  shape: PickShape;
  /** Whether it takes part right now (the garden door's glass only while shut). */
  active?: () => boolean;
}

export interface Stage {
  group: THREE.Group;
  nav: NavGrid;
  room: Room;
  garden: Garden;
  anchors: Map<string, THREE.Vector3>;
  screen: ComputerScreen | null;
  views: Record<string, ViewSpec>;
  /** Walking surface height (studio and engawa 0, garden lower, bridge arched). */
  floorY(x: number, z: number): number;
  /** Area of a floor point (by geometry): 'studio' inside the house, else 'garden'. */
  areaAt(x: number, z: number): string;
  doorCentre: THREE.Vector3;
  /** What a pointing ray can hit (XR): layout objects by id, plus the studio walls as occluders. */
  pickables: Pickable[];
  /** The daylight last set (0 night .. 1 day). */
  readonly daylight: number;
  setDaylight(d: number): void;
  /** 0 = studio view .. 1 = garden view: light angle, shadow frustum, roof. */
  setViewBlend(k: number): void;
  /** Fix the roof (0 hidden .. 1 on) whatever the view blend, e.g. a ceiling while immersed; null follows the blend again. */
  setRoofOverride(k: number | null): void;
  setKeyboardPlaying(on: boolean): void;
  setKotoPlaying(on: boolean): void;
  setLanterns(lit: boolean, instant?: boolean): void;
  setDoor(open: boolean, passing: boolean): void;
  feed(at?: THREE.Vector3): void;
  /** An ambient effect for an area (only the garden has effects today; others are ignored). */
  ambient(effect: AmbientEffect, area?: string): void;
  /** Where an ambient effect's sound comes from (XR spatial audio; the same vector each call), null if nowhere. */
  soundAt(effect: AmbientEffect): THREE.Vector3 | null;
  setPixelScale(px: number): void;
  /** Runtime quality (shadow map size, the trees' shadows, reflection, particles). */
  setQuality(q: RuntimeQuality): void;
  update(dt: number): void;
  dispose(): void;
}

/** `rgb(r g b)` / `rgb(r, g, b)` (sRGB 0..255) into a colour. */
function cssRgb(css: string, out: THREE.Color): THREE.Color {
  const m = css.match(/[\d.]+/g);
  if (!m || m.length < 3) return out;
  return out.setRGB(Number(m[0]) / 255, Number(m[1]) / 255, Number(m[2]) / 255, THREE.SRGBColorSpace);
}

const smooth = (a: number, b: number, x: number) => {
  const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

/** Per-view light rig: sun direction (toward the sun), shadow box, fill direction, ground bounce. */
interface LightRig {
  sunDir: THREE.Vector3;
  shadowCentre: THREE.Vector3;
  shadowHalf: number;
  fillDir: THREE.Vector3;
  hemiGround: THREE.Color;
  moon: number;
}

export function buildStage(layout: Layout, renderer: THREE.WebGLRenderer | null): Stage {
  const group = new THREE.Group();
  group.name = 'stage';
  const [W, H, D] = layout.room?.size ?? [6.4, 2.8, 5.2];
  const hw = W / 2;
  const hd = D / 2;

  // ---- navigation over both areas -------------------------------------------------
  const nav = new NavGrid(NAV_BOX.x0, NAV_BOX.z0, NAV_BOX.x1 - NAV_BOX.x0, NAV_BOX.z1 - NAV_BOX.z0, 0.1, 0.2);
  nav.paint((x, z) => (x > -hw && x < hw && z > -hd && z < hd ? true : null));
  const garden = buildGarden(renderer);
  garden.paintNav(nav);
  nav.build();
  const room = buildRoom(layout, nav);
  for (const f of garden.footprints) nav.addFootprint(f.hx ? { hx: f.hx, hz: f.hz ?? f.hx } : { r: f.r }, f.x, f.z, 0);
  group.add(room.group, garden.group);
  // the cherry trees' shadow casters (`RuntimeQuality.treeShadows`)
  const treeCasters: THREE.Object3D[] = [];
  for (const tree of garden.group.getObjectsByProperty('name', 'sakura')) {
    tree.traverse((o) => {
      if (o.castShadow) treeCasters.push(o);
    });
  }

  const anchors = new Map(room.anchors);
  for (const obj of layout.objects) {
    if (anchors.has(obj.id)) continue;
    const kind = obj.kind;
    const a =
      kind === 'weeping_cherry' ? garden.anchors.cherry
      : kind === 'koi_pond' ? garden.anchors.pond
      : kind === 'stone_lantern' ? garden.anchors.lanterns
      : kind === 'koto' ? garden.anchors.koto
      : kind === 'arched_bridge' ? garden.anchors.bridge
      : obj.pos ? new THREE.Vector3(obj.pos[0], (obj.pos[1] ?? 0) + 0.8, obj.pos[2]) : null;
    if (a) anchors.set(obj.id, a.clone());
  }

  // ---- lights -------------------------------------------------------------------------
  const hemi = new THREE.HemisphereLight('#e6eefa', '#d2b08c', 1);
  const sun = new THREE.DirectionalLight('#fff3e0', 2.5);
  sun.castShadow = true;
  sun.shadow.mapSize.set(QUALITY.shadowSize, QUALITY.shadowSize);
  sun.shadow.bias = -0.0005;
  sun.shadow.normalBias = 0.025;
  sun.shadow.radius = 3;
  sun.shadow.camera.near = 0.5;
  sun.shadow.camera.far = 40;
  const fill = new THREE.DirectionalLight('#ffffff', 1);
  group.add(hemi, sun, sun.target, fill, fill.target);

  // the pond's reflection camera only sees the reflect layer: lights must be on it too
  group.traverse((o) => {
    if ((o as THREE.Light).isLight) o.layers.enable(REFLECT_LAYER);
  });

  const winX = layout.objects.find((o) => o.kind === 'window')?.pos?.[0] ?? DOOR.x;
  // studio: the same light as before the garden existed (low sun through the window, fill from the viewer)
  const studioSunTarget = new THREE.Vector3(winX - 0.7, 0, -0.2);
  const studioRig: LightRig = {
    sunDir: new THREE.Vector3(2.4, 5.6, -6.6).normalize(),
    shadowCentre: studioSunTarget,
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

  const hemiDaySky = new THREE.Color('#e9f0fb');
  const hemiNightSky = new THREE.Color('#6d72b5');
  const hemiNightGround = new THREE.Color('#4a3442');
  const sunDay = new THREE.Color('#fff4e2');
  const sunGold = new THREE.Color('#ffae70');
  const moonColor = new THREE.Color('#8fa4e8');
  const fillDay = new THREE.Color('#ffffff');
  const fillNight = new THREE.Color('#ffc996');

  let daylight = 1;
  let blend = 0;
  const sunDir = new THREE.Vector3();
  const centre = new THREE.Vector3();
  const tmpColor = new THREE.Color();
  const skyTop = new THREE.Color();
  const skyLow = new THREE.Color();

  const applyLights = () => {
    const d = daylight;
    const k = smooth(0, 1, blend);
    const golden = smooth(0.05, 0.35, d) * (1 - smooth(0.45, 0.85, d));
    const dayK = smooth(0.08, 0.55, d);
    hemi.intensity = THREE.MathUtils.lerp(1.05 + 0.85 * d, 0.85 + 0.55 * d, k);
    hemi.color.lerpColors(hemiNightSky, hemiDaySky, smooth(0.1, 0.7, d));
    tmpColor.lerpColors(studioRig.hemiGround, gardenRig.hemiGround, k);
    hemi.groundColor.lerpColors(hemiNightGround, tmpColor, smooth(0.1, 0.7, d));
    // the sun (the moon at night: same light, cool and dim)
    const moon = THREE.MathUtils.lerp(studioRig.moon, gardenRig.moon, k);
    sun.intensity = (THREE.MathUtils.lerp(3.4, 4.1, k) + golden * 1.4 * k) * dayK + moon * (1 - dayK);
    sun.color.lerpColors(sunGold, sunDay, 1 - golden).lerp(moonColor, 1 - dayK);
    sunDir.copy(studioRig.sunDir).lerp(gardenRig.sunDir, k).normalize();
    // a low sun at golden hour
    const lift = 0.55 + 0.45 * smooth(0.3, 0.9, d);
    sunDir.y *= lift;
    sunDir.normalize();
    centre.lerpVectors(studioRig.shadowCentre, gardenRig.shadowCentre, k);
    const half = THREE.MathUtils.lerp(studioRig.shadowHalf, gardenRig.shadowHalf, k);
    sun.target.position.copy(centre);
    sun.position.copy(centre).addScaledVector(sunDir, 16);
    const sc = sun.shadow.camera;
    if (sc.right !== half) {
      sc.left = -half;
      sc.right = half;
      sc.top = half;
      sc.bottom = -half;
      sc.updateProjectionMatrix();
    }
    fill.intensity = THREE.MathUtils.lerp(0.75 + 0.55 * d, 0.45 + 0.35 * d, k);
    fill.color.lerpColors(fillNight, fillDay, smooth(0.1, 0.6, d));
    const fd = new THREE.Vector3().copy(studioRig.fillDir).lerp(gardenRig.fillDir, k).normalize();
    fill.target.position.copy(centre).setY(0.8);
    fill.position.copy(fill.target.position).addScaledVector(fd, 10);
    // sky colours for the water, from the page backdrop
    const b = backdropFor(d);
    cssRgb(b.top, skyTop);
    cssRgb(b.bottom, skyLow);
    garden.setDaylight(d, skyTop, skyLow, sunDir, sun.color);
  };

  const setDaylight = (d: number) => {
    daylight = THREE.MathUtils.clamp(d, 0, 1);
    room.setDaylight(daylight);
    applyLights();
  };
  setDaylight(1);

  // ---- views ----------------------------------------------------------------------------
  const corners = (x0: number, x1: number, y0: number, y1: number, z0: number, z1: number) => {
    const out: THREE.Vector3[] = [];
    for (const x of [x0, x1]) for (const y of [y0, y1]) for (const z of [z0, z1]) out.push(new THREE.Vector3(x, y, z));
    return out;
  };
  const T = 0.14;
  const views: Record<string, ViewSpec> = Object.assign(Object.create(null) as Record<string, ViewSpec>, {
    studio: {
      id: 'studio',
      az: THREE.MathUtils.degToRad(36),
      el: THREE.MathUtils.degToRad(27),
      focus: room.focus.clone(),
      bounds: corners(-hw - T, hw, -0.18, H, -hd - T, hd),
    },
    garden: {
      id: 'garden',
      az: THREE.MathUtils.degToRad(-144),
      el: THREE.MathUtils.degToRad(27),
      focus: new THREE.Vector3(-0.1, 0.4, -7.0),
      bounds: [
        ...corners(-6.0, 5.7, GROUND_Y - 0.3, GROUND_Y, -12.4, -3.4),
        new THREE.Vector3(CHERRY.x, GROUND_Y + CHERRY.height + 0.35, CHERRY.z),
        new THREE.Vector3(-1.2, HOUSE.wallH + 1.0, HOUSE.z0),
      ],
    },
  });

  const doorCentre = new THREE.Vector3(winX, 0, -hd - T / 2);

  // ---- pick shapes (XR) -----------------------------------------------------------------
  const pickables: Pickable[] = [...room.pickables];
  const kindShapes = garden.shapes as Record<string, typeof garden.shapes.koto | undefined>;
  for (const obj of layout.objects) {
    for (const shape of Object.hasOwn(kindShapes, obj.kind) ? (kindShapes[obj.kind] ?? []) : []) pickables.push({ id: obj.id, shape });
  }
  // the studio's back wall (around the garden door) and left wall stop rays: no pointing or teleporting through them
  const wallBox = (x0: number, x1: number, y0: number, y1: number, z0: number, z1: number): Pickable => ({
    id: null,
    shape: {
      type: 'box',
      centre: new THREE.Vector3((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2),
      half: new THREE.Vector3((x1 - x0) / 2, (y1 - y0) / 2, (z1 - z0) / 2),
      yaw: 0,
    },
  });
  const dl = winX - DOOR.w / 2;
  const dr = winX + DOOR.w / 2;
  pickables.push(
    wallBox(-hw - T, dl, 0, H, -hd - T, -hd),
    wallBox(dr, hw, 0, H, -hd - T, -hd),
    wallBox(dl, dr, DOOR.h, H, -hd - T, -hd),
    wallBox(-hw - T, -hw, 0, H, -hd - T, hd),
  );

  let roofOverride: number | null = null;
  const applyRoof = () => garden.setRoof(roofOverride ?? smooth(0.2, 0.8, blend));

  return {
    group,
    nav,
    room,
    garden,
    anchors,
    screen: room.screen,
    views,
    floorY,
    areaAt(x, z) {
      return x > -hw - T && x < hw && z > -hd - 0.02 && z < hd ? 'studio' : 'garden';
    },
    doorCentre,
    pickables,
    get daylight() {
      return daylight;
    },
    setDaylight,
    setViewBlend(k) {
      blend = THREE.MathUtils.clamp(k, 0, 1);
      applyRoof();
      garden.setReflect(smooth(0.25, 0.75, blend));
      applyLights();
    },
    setRoofOverride(k) {
      roofOverride = k === null ? null : THREE.MathUtils.clamp(k, 0, 1);
      applyRoof();
    },
    setKeyboardPlaying: (on) => room.setKeyboardPlaying(on),
    setKotoPlaying: (on) => garden.setKotoPlaying(on),
    setLanterns: (lit, instant) => {
      garden.setLanterns(lit, instant);
      applyLights();
    },
    setDoor: (open, passing) => room.setDoor(open, passing),
    feed: (at) => garden.feed(at),
    ambient: (e, area) => {
      if (area === undefined || area === 'garden') garden.ambient(e);
    },
    soundAt: (e) => garden.soundAt(e),
    setPixelScale: (px) => garden.setPixelScale(px),
    setQuality(q) {
      if (sun.shadow.mapSize.x !== q.shadowSize) {
        sun.shadow.mapSize.set(q.shadowSize, q.shadowSize);
        sun.shadow.map?.dispose();
        sun.shadow.map = null; // re-created at the new size on the next frame
      }
      for (const o of treeCasters) o.castShadow = q.treeShadows;
      garden.setQuality(q);
    },
    update(dt) {
      room.update(dt);
      garden.update(dt);
    },
    dispose() {
      garden.dispose();
      room.dispose();
      group.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) m.geometry.dispose();
      });
      group.removeFromParent();
    },
  };
}
