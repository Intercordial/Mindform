import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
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
  type MusicNotes,
  type NightLight,
} from './furniture';
import { Kit } from './kit';
import { PALETTE as P, flatToon, toon, toonRamp } from './materials';
import { NavGrid } from './nav';
import type { ComputerScreen } from './screen';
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
  window: [0, 0.75, 0],
  bookshelf: [0, 1.15, 0.1],
  keyboard_instrument: [0, 0.92, 0],
  sofa: [0, 0.55, 0.1],
};

export interface Room {
  group: THREE.Group;
  size: THREE.Vector3;
  nav: NavGrid;
  screen: ComputerScreen | null;
  keyboard: THREE.Group | null;
  setKeyboardPlaying(playing: boolean): void;
  /** World-space look targets for object ids. */
  anchors: Map<string, THREE.Vector3>;
  /** Point the camera orbits around. */
  focus: THREE.Vector3;
  setDaylight(d: number): void;
  update(dt: number): void;
  dispose(): void;
}

const smoothstep = (a: number, b: number, x: number) => {
  const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

export function buildRoom(layout: Layout): Room {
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

  // window opening in the back wall
  const win = layout.objects.find((o) => o.kind === 'window');
  const winX = win?.pos?.[0] ?? 0;
  const winY0 = win?.pos?.[1] ?? 0.85;
  const winW = 1.5;
  const winY1 = winY0 + 1.35;
  const backZ = -hd - T / 2;
  const backPiece = (x0: number, x1: number, y0: number, y1: number) => {
    if (x1 - x0 < 1e-3 || y1 - y0 < 1e-3) return;
    shell.box(x1 - x0, y1 - y0, T, wallpaper, (x0 + x1) / 2, y0, backZ);
  };
  backPiece(-hw - T, winX - winW / 2, wainH, H);
  backPiece(winX + winW / 2, hw, wainH, H);
  backPiece(winX - winW / 2, winX + winW / 2, winY1, H);
  backPiece(winX - winW / 2, winX + winW / 2, wainH, winY0);
  // wainscot (lower panelling) for the back wall
  shell.box(W + T, wainH, T, lower, -T / 2, 0, backZ);
  // left wall
  const leftX = -hw - T / 2;
  shell.box(T, H - wainH, D + T, wallpaper, leftX, wainH, -T / 2);
  shell.box(T, wainH, D + T, lower, leftX, 0, -T / 2);
  // wall caps (the cut-away tops read as a diorama)
  shell.box(W + T, 0.02, T + 0.004, top, -T / 2, H, backZ, { cast: false });
  shell.box(T + 0.004, 0.02, D + T, top, leftX, H, -T / 2, { cast: false });
  // rails and skirting
  shell.box(W, 0.03, 0.03, rail, 0, wainH - 0.015, -hd + 0.015);
  shell.box(0.03, 0.03, D, rail, -hw + 0.015, wainH - 0.015, 0);
  shell.box(W, 0.09, 0.02, trim, 0, 0, -hd + 0.01);
  shell.box(0.02, 0.09, D, trim, -hw + 0.01, 0, 0);
  // panel grooves on the wainscot
  for (let x = -hw + 0.4; x < hw; x += 0.4) shell.box(0.012, wainH - 0.12, 0.006, trim, x, 0.08, -hd + 0.003, { cast: false });
  for (let z = -hd + 0.4; z < hd; z += 0.4) shell.box(0.006, wainH - 0.12, 0.012, trim, -hw + 0.003, 0.08, z, { cast: false });
  root.add(shell.group);

  // ---- furniture --------------------------------------------------------------
  const nav = new NavGrid(-hw, -hd, W, D, 0.1, 0.2);
  const night: NightLight[] = [];
  const anchors = new Map<string, THREE.Vector3>();
  let screen: ComputerScreen | null = null;
  let keyboard: THREE.Group | null = null;
  let sky: THREE.ShaderMaterial | null = null;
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
    sky ??= built.sky ?? null;
    clock ??= built.clock ?? null;
    notes ??= built.notes ?? null;
  };

  for (const obj of layout.objects) {
    const builder = OBJECT_BUILDERS[obj.kind];
    if (!builder || !obj.pos) continue;
    const built = builder();
    place(built, obj.pos, obj.yaw ?? 0);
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

  // ---- lighting ---------------------------------------------------------------
  const hemi = new THREE.HemisphereLight('#e6eefa', '#d2b08c', 1);
  root.add(hemi);
  const sun = new THREE.DirectionalLight('#fff3e0', 2.5);
  sun.position.set(winX + 1.7, 5.2, -hd - 4.2);
  sun.target.position.set(winX - 0.7, 0, -0.2);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  const sc = sun.shadow.camera;
  sc.left = -5;
  sc.right = 5;
  sc.top = 5;
  sc.bottom = -5;
  sc.near = 1;
  sc.far = 18;
  sun.shadow.bias = -0.0005;
  sun.shadow.normalBias = 0.025;
  sun.shadow.radius = 3;
  root.add(sun, sun.target);
  // soft key/fill from the viewer's side so faces read well
  const fill = new THREE.DirectionalLight('#ffffff', 1);
  fill.position.set(4, 5, 7);
  fill.target.position.set(-0.5, 0.8, -0.5);
  root.add(fill, fill.target);

  const hemiDaySky = new THREE.Color('#e9f0fb');
  const hemiNightSky = new THREE.Color('#6d72b5');
  const hemiDayGround = new THREE.Color('#d8b48f');
  const hemiNightGround = new THREE.Color('#4a3442');
  const sunDay = new THREE.Color('#fff4e2');
  const sunGold = new THREE.Color('#ffae70');
  const fillDay = new THREE.Color('#ffffff');
  const fillNight = new THREE.Color('#ffc996');

  const setDaylight = (dRaw: number) => {
    const d = THREE.MathUtils.clamp(dRaw, 0, 1);
    const nightK = 1 - smoothstep(0.08, 0.5, d);
    const golden = smoothstep(0.05, 0.35, d) * (1 - smoothstep(0.45, 0.85, d));
    hemi.intensity = 1.05 + 0.85 * d;
    hemi.color.lerpColors(hemiNightSky, hemiDaySky, smoothstep(0.1, 0.7, d));
    hemi.groundColor.lerpColors(hemiNightGround, hemiDayGround, smoothstep(0.1, 0.7, d));
    sun.intensity = 3.4 * smoothstep(0.08, 0.55, d);
    sun.color.lerpColors(sunGold, sunDay, 1 - golden);
    // a low sun at golden hour reaches further into the room
    sun.position.y = 3.2 + 2.4 * smoothstep(0.3, 0.9, d);
    fill.intensity = 0.75 + 0.55 * d;
    fill.color.lerpColors(fillNight, fillDay, smoothstep(0.1, 0.6, d));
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
    if (sky) sky.uniforms.uDaylight.value = d;
  };
  setDaylight(1);

  // ---- merge static geometry by material (keeps draw calls low) ----------------
  mergeStatic(root);

  let clockAcc = 0;
  let t = 0;
  return {
    group: root,
    size,
    nav,
    screen,
    keyboard,
    anchors,
    focus: new THREE.Vector3(-0.35, 0.85, -0.35),
    setDaylight,
    setKeyboardPlaying(playing) {
      if (notes) notes.playing = playing;
    },
    update(dt) {
      t += dt;
      notes?.update(dt);
      if (sky) sky.uniforms.uTime.value = t;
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

function mergeStatic(root: THREE.Group): void {
  root.updateMatrixWorld(true);
  const inv = new THREE.Matrix4().copy(root.matrixWorld).invert();
  type Bucket = { mat: THREE.Material; cast: boolean; receive: boolean; geos: THREE.BufferGeometry[]; meshes: THREE.Mesh[] };
  const groups = new Map<string, Bucket>();
  const color = new THREE.Color();
  root.traverse((o) => {
    const m = o as THREE.Mesh;
    if (!m.isMesh || (m as unknown as THREE.InstancedMesh).isInstancedMesh || Array.isArray(m.material)) return;
    let dyn = false;
    for (let p: THREE.Object3D | null = m; p; p = p.parent) if (p.userData.dynamic) dyn = true;
    if (dyn) return;
    const src = m.material;
    const flat = !!src.userData.flat;
    const key = `${flat ? 'flat' : src.uuid}|${m.castShadow}|${m.receiveShadow}`;
    let g = groups.get(key);
    if (!g) {
      g = { mat: flat ? flatToon() : src, cast: m.castShadow, receive: m.receiveShadow, geos: [], meshes: [] };
      groups.set(key, g);
    }
    let geo = m.geometry.index ? m.geometry.toNonIndexed() : m.geometry.clone();
    for (const name of Object.keys(geo.attributes)) if (!['position', 'normal', 'uv'].includes(name)) geo.deleteAttribute(name);
    const n = geo.attributes.position.count;
    if (!geo.attributes.uv) geo.setAttribute('uv', new THREE.BufferAttribute(new Float32Array(n * 2), 2));
    if (!geo.attributes.normal) geo.computeVertexNormals();
    geo = geo.applyMatrix4(new THREE.Matrix4().multiplyMatrices(inv, m.matrixWorld));
    const tile = src.userData.worldUV as number | undefined;
    if (tile) worldUVs(geo, tile);
    if (flat) {
      color.copy((src as THREE.MeshToonMaterial).color);
      const cols = new Float32Array(n * 3);
      for (let i = 0; i < n; i++) cols.set([color.r, color.g, color.b], i * 3);
      geo.setAttribute('color', new THREE.BufferAttribute(cols, 3));
    }
    g.geos.push(geo);
    g.meshes.push(m);
  });
  for (const g of groups.values()) {
    const merged = mergeGeometries(g.geos, false);
    if (!merged) {
      console.warn('[room] could not merge', g.mat.name);
      continue;
    }
    for (const m of g.meshes) {
      m.removeFromParent();
      m.geometry.dispose();
    }
    const mesh = new THREE.Mesh(merged, g.mat);
    mesh.castShadow = g.cast;
    mesh.receiveShadow = g.receive;
    mesh.name = `static:${g.mat.name || 'flat'}`;
    root.add(mesh);
  }
}

/** Planar UVs from world position, picked per face by its dominant normal axis. */
function worldUVs(geo: THREE.BufferGeometry, tile: number): void {
  const pos = geo.attributes.position;
  const nor = geo.attributes.normal;
  const uv = geo.attributes.uv as THREE.BufferAttribute;
  for (let i = 0; i < pos.count; i++) {
    const ax = Math.abs(nor.getX(i));
    const az = Math.abs(nor.getZ(i));
    const ay = Math.abs(nor.getY(i));
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    if (az >= ax && az >= ay) uv.setXY(i, x / tile, y / tile);
    else if (ax >= ay) uv.setXY(i, z / tile, y / tile);
    else uv.setXY(i, x / tile, z / tile);
  }
  uv.needsUpdate = true;
}
