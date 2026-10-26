import * as THREE from 'three';
import type { Layout, Vec3 } from '../protocol';
import {
  buildBookshelf,
  buildCoffeeTable,
  buildComputer,
  buildFairyLights,
  buildFloorCushion,
  buildFloorLamp,
  buildMicStand,
  buildKeyboardInstrument,
  buildPlantTall,
  buildPoster,
  buildRug,
  buildSofa,
  buildWallClock,
  buildWallShelf,
  buildWindow,
  type Built,
  type GardenDoor,
  type MusicNotes,
  type NightLight,
} from './furniture';
import { Kit, mergeStatic } from './kit';
import { PALETTE as P, toon, toonRamp } from './materials';
import type { NavGrid } from './nav';
import { DOOR } from './plan';
import type { ComputerScreen } from './screen';
import type { Pickable } from './stage';
import { floorTexture, wallpaperTexture } from './textures';

const OBJECT_BUILDERS: Record<string, () => Built> = {
  computer: buildComputer,
  window: buildWindow,
  bookshelf: buildBookshelf,
  keyboard_instrument: buildKeyboardInstrument,
  sofa: buildSofa,
};

/** Look-at anchor per object kind, in the object's local frame. */
const OBJECT_ANCHORS: Record<string, Vec3> = {
  computer: [0, 0.95, -0.15],
  window: [0, 1.35, -0.3],
  bookshelf: [0, 1.15, 0.1],
  keyboard_instrument: [0, 0.92, 0],
  sofa: [0, 0.55, 0.1],
};

export interface Room {
  group: THREE.Group;
  size: THREE.Vector3;
  screen: ComputerScreen | null;
  keyboard: THREE.Group | null;
  setKeyboardPlaying(playing: boolean): void;
  /** World-space look targets for object ids. */
  anchors: Map<string, THREE.Vector3>;
  /** Pick boxes of the layout's furniture (XR pointing), from each piece's own bounds. */
  pickables: Pickable[];
  /** Point the camera orbits around. */
  focus: THREE.Vector3;
  /** Garden door: the layout state (`open`) and whether someone is passing through. */
  setDoor(open: boolean, passing: boolean): void;
  /** Night lamps and fairy lights (the global sun/sky live in the stage). */
  setDaylight(d: number): void;
  update(dt: number): void;
  dispose(): void;
}

const smoothstep = (a: number, b: number, x: number) => {
  const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

/** The studio: shell, furniture and its lamps. Its floor and furniture go into the shared `nav`. */
export function buildRoom(layout: Layout, nav: NavGrid): Room {
  const root = new THREE.Group();
  root.name = `room:${layout.id}`;
  const [W, H, D] = layout.room?.size ?? [6.4, 2.8, 5.2];
  const size = new THREE.Vector3(W, H, D);
  const T = 0.14; // wall thickness
  const hw = W / 2;
  const hd = D / 2;

  // ---- shell ----------------------------------------------------------------
  const shell = new Kit();
  const slab = toon(P.slab);
  shell.box(W + T, 0.18, D + T, slab, -T / 2, -0.18, -T / 2, { cast: false });
  const floorMat = new THREE.MeshToonMaterial({ map: floorTexture(), gradientMap: toonRamp() });
  shell.plane(W, D, floorMat, 0, 0.001, 0, { rx: -Math.PI / 2, receive: true });

  // one wallpaper material for every wall piece: UVs are generated in world space at merge time
  const wallTex = wallpaperTexture(P.wallUpper);
  wallTex.repeat.set(1, 1);
  const wallpaper = new THREE.MeshToonMaterial({ map: wallTex, gradientMap: toonRamp() });
  wallpaper.userData.worldUV = 0.75;
  const lower = toon(P.wallLower);
  const trim = toon(P.trim);
  const rail = toon(P.rail);
  const top = toon(P.wallTop);
  const wainH = 0.75;

  // the garden door (the old window, now floor-length sliding glass) in the back wall
  const win = layout.objects.find((o) => o.kind === 'window');
  const winX = win?.pos?.[0] ?? DOOR.x;
  const winW = DOOR.w;
  const winY1 = DOOR.h;
  const dl = winX - winW / 2;
  const dr = winX + winW / 2;
  const backZ = -hd - T / 2;
  const backPiece = (x0: number, x1: number, y0: number, y1: number, mat: THREE.Material) => {
    if (x1 - x0 < 1e-3 || y1 - y0 < 1e-3) return;
    shell.box(x1 - x0, y1 - y0, T, mat, (x0 + x1) / 2, y0, backZ);
  };
  backPiece(-hw - T, dl, wainH, H, wallpaper);
  backPiece(dr, hw, wainH, H, wallpaper);
  backPiece(dl, dr, winY1, H, wallpaper);
  // wainscot (lower panelling) for the back wall, either side of the door
  backPiece(-hw - T, dl, 0, wainH, lower);
  backPiece(dr, hw, 0, wainH, lower);
  // left wall
  const leftX = -hw - T / 2;
  shell.box(T, H - wainH, D + T, wallpaper, leftX, wainH, -T / 2);
  shell.box(T, wainH, D + T, lower, leftX, 0, -T / 2);
  // wall caps (the cut-away tops read as a diorama)
  shell.box(W + T, 0.02, T + 0.004, top, -T / 2, H, backZ, { cast: false });
  shell.box(T + 0.004, 0.02, D + T, top, leftX, H, -T / 2, { cast: false });
  // rails and skirting (interrupted by the door)
  for (const [x0, x1] of [[-hw, dl - 0.06], [dr + 0.06, hw]] as const) {
    shell.box(x1 - x0, 0.03, 0.03, rail, (x0 + x1) / 2, wainH - 0.015, -hd + 0.015);
    shell.box(x1 - x0, 0.09, 0.02, trim, (x0 + x1) / 2, 0, -hd + 0.01);
  }
  shell.box(0.03, 0.03, D, rail, -hw + 0.015, wainH - 0.015, 0);
  shell.box(0.02, 0.09, D, trim, -hw + 0.01, 0, 0);
  // panel grooves on the wainscot
  for (let x = -hw + 0.4; x < hw; x += 0.4) {
    if (x > dl - 0.1 && x < dr + 0.1) continue;
    shell.box(0.012, wainH - 0.12, 0.006, trim, x, 0.08, -hd + 0.003, { cast: false });
  }
  for (let z = -hd + 0.4; z < hd; z += 0.4) shell.box(0.006, wainH - 0.12, 0.012, trim, -hw + 0.003, 0.08, z, { cast: false });
  root.add(shell.group);

  // ---- furniture --------------------------------------------------------------
  const night: NightLight[] = [];
  const anchors = new Map<string, THREE.Vector3>();
  let screen: ComputerScreen | null = null;
  let keyboard: THREE.Group | null = null;
  let door: GardenDoor | null = null;
  let clock: { draw(d: Date): void } | null = null;
  let notes: MusicNotes | null = null;

  const place = (built: Built, pos: Vec3, yawDeg = 0) => {
    built.group.position.set(pos[0], pos[1], pos[2]);
    built.group.rotation.y = THREE.MathUtils.degToRad(yawDeg);
    root.add(built.group);
    if (built.footprint) nav.addFootprint(built.footprint, pos[0], pos[2], built.group.rotation.y);
    if (built.night) night.push(...built.night);
    screen ??= built.screen ?? null;
    keyboard ??= built.keyboard ?? null;
    door ??= built.door ?? null;
    clock ??= built.clock ?? null;
    notes ??= built.notes ?? null;
  };

  const pickables: Pickable[] = [];
  let doorK = 0;
  let doorTarget = 0;
  for (const obj of layout.objects) {
    const builder = OBJECT_BUILDERS[obj.kind];
    if (!builder || !obj.pos) continue;
    const built = builder();
    // the piece's bounds in its own frame (before it is placed and turned), capped at the ceiling
    const local = new THREE.Box3().setFromObject(built.group);
    local.max.y = Math.min(local.max.y, H);
    place(built, obj.pos, obj.yaw ?? 0);
    const yaw = built.group.rotation.y;
    const centre = local.getCenter(new THREE.Vector3()).applyAxisAngle(new THREE.Vector3(0, 1, 0), yaw).add(built.group.position);
    const half = local.getSize(new THREE.Vector3()).multiplyScalar(0.5);
    pickables.push({
      id: obj.id,
      shape: { type: 'box', centre, half, yaw },
      // the garden door's glass stops rays only while it is shut
      active: obj.kind === 'window' ? () => doorK < 0.5 : undefined,
    });
    const a = OBJECT_ANCHORS[obj.kind] ?? [0, 1, 0];
    built.group.updateMatrixWorld(true);
    anchors.set(obj.id, built.group.localToWorld(new THREE.Vector3(...a)));
  }
  let plantSeed = 0;
  for (const d of layout.decor ?? []) {
    let built: Built | null = null;
    switch (d.kind) {
      case 'rug': built = buildRug(); break;
      case 'coffee_table': built = buildCoffeeTable(); break;
      case 'floor_lamp': built = buildFloorLamp(); break;
      case 'plant_tall': built = buildPlantTall(++plantSeed); break;
      case 'wall_clock': built = buildWallClock(); break;
      case 'poster': built = buildPoster(d.variant ?? 0); break;
      case 'wall_shelf': built = buildWallShelf(); break;
      case 'fairy_lights': built = buildFairyLights(size); break;
      case 'floor_cushion': built = buildFloorCushion(); break;
      case 'mic_stand': built = buildMicStand(); break;
      default: console.warn('[room] unknown decor kind', d.kind);
    }
    // fairy lights span the walls, so only their height comes from the layout
    if (built) place(built, d.kind === 'fairy_lights' ? [0, d.pos[1], 0] : d.pos, d.yaw ?? 0);
  }

  const setDaylight = (dRaw: number) => {
    const d = THREE.MathUtils.clamp(dRaw, 0, 1);
    const nightK = 1 - smoothstep(0.08, 0.5, d);
    for (const n of night) {
      if (n.light) {
        n.light.intensity = (n.lightBase ?? 1) * nightK;
        // unlit lamps cost nothing (toggling recompiles shaders, but only at dusk/dawn)
        n.light.visible = n.light.intensity > 0.01;
      }
      if (n.mat) {
        const v = (n.matDay ?? 0) + ((n.matNight ?? 1) - (n.matDay ?? 0)) * nightK;
        if ('emissiveIntensity' in n.mat) n.mat.emissiveIntensity = v;
        else n.mat.opacity = v;
      }
    }
  };
  setDaylight(1);

  // ---- merge static geometry by material (keeps draw calls low) ----------------
  mergeStatic(root);

  let clockAcc = 0;
  return {
    group: root,
    size,
    screen,
    keyboard,
    anchors,
    pickables,
    focus: new THREE.Vector3(-0.35, 0.85, -0.35),
    setDaylight,
    setDoor(open, passing) {
      doorTarget = open || passing ? 1 : 0;
    },
    setKeyboardPlaying(playing) {
      if (notes) notes.playing = playing;
    },
    update(dt) {
      notes?.update(dt);
      if (door && doorK !== doorTarget) {
        doorK = doorTarget > doorK ? Math.min(doorTarget, doorK + dt * 1.6) : Math.max(doorTarget, doorK - dt * 1.1);
        const e = doorK * doorK * (3 - 2 * doorK);
        (door as GardenDoor).setOpen(e);
      }
      screen?.update(dt);
      clockAcc += dt;
      if (clock && clockAcc > 10) {
        clockAcc = 0;
        clock.draw(new Date());
      }
    },
    dispose() {
      root.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) m.geometry.dispose();
      });
      root.removeFromParent();
    },
  };
}
