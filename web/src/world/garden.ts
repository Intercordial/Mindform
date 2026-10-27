import * as THREE from 'three';
import { buildArchitecture } from './architecture';
import { buildBird, buildFallenPetals, buildFallingPetals, buildFireflies, buildWindChime } from './effects';
import { buildFlora } from './flora';
import { MusicNotes } from './furniture';
import { Kit, mergeStatic } from './kit';
import { buildLanterns } from './lanterns';
import { toon } from './materials';
import type { PickShape } from './pick';
import { CHERRY, CHERRY_SMALL, GROUND_Y, KOTO, LANTERNS, WATER_Y, blossomClearance, overWater, paintGardenNav, type NavPainter } from './plan';
import { buildSakura } from './sakura';
import { buildTerrain, groundHeight } from './terrain';
import { REFLECT_LAYER, buildPond } from './water';
import { QUALITY, type RuntimeQuality } from './quality';
import { gust, updateWind } from './wind';

/**
 * The spring garden behind the studio: terrain and pond, the weeping cherry,
 * stone lanterns, the engawa and the covered corridor with its pavilion,
 * planting, and the small living things (koi, petals, a bird, fireflies).
 */

export type AmbientEffect = 'petal_gust' | 'koi_splash' | 'bird' | 'wind_chime' | 'lantern_flicker' | 'none';

export interface GardenFootprint {
  x: number;
  z: number;
  r: number;
  /** Optional box instead of a circle (half extents along x and z). */
  hx?: number;
  hz?: number;
}

export interface Garden {
  group: THREE.Group;
  footprints: GardenFootprint[];
  /** Look-at points by object kind. */
  anchors: Record<'cherry' | 'pond' | 'lanterns' | 'koto' | 'bridge', THREE.Vector3>;
  /** Analytic pick shapes (XR pointing) of the parts the garden kinds bind to, garden frame. */
  shapes: Record<'cherry' | 'pond' | 'lanterns' | 'koto', PickShape[]>;
  paintNav(nav: NavPainter): void;
  setRoof(k: number): void;
  /** Pond reflections on (garden view) or off (studio view). */
  setReflect(k: number): void;
  /** Daylight 0..1 with the current sky colours and sun. */
  setDaylight(d: number, skyTop: THREE.Color, skyLow: THREE.Color, sunDir: THREE.Vector3, sunColor: THREE.Color): void;
  setLanterns(lit: boolean, instant?: boolean): void;
  feed(at?: THREE.Vector3): void;
  ambient(effect: AmbientEffect): void;
  /** Where an effect's sound comes from (the chime under the eave, the bird's last perch), garden frame; null for silent ones. */
  soundAt(effect: string): THREE.Vector3 | null;
  setKotoPlaying(on: boolean): void;
  /** Pixel scale for point sprites (half the drawing-buffer height). */
  setPixelScale(px: number): void;
  /** Runtime quality: reflection, petal and firefly counts, the trees' shadows. */
  setQuality(q: RuntimeQuality): void;
  /** World position (x, z) of the garden's origin (the pond shader works in the garden's frame). */
  setOrigin(x: number, z: number): void;
  /** A neighbour plot seen from afar: no point lights, no falling petals, fireflies or bird. */
  setLowDetail(on: boolean): void;
  update(dt: number): void;
  dispose(): void;
}

/** The koto on the pavilion floor (at KOTO; move the group to place it elsewhere). */
export function buildKoto(): { group: THREE.Group; notes: MusicNotes } {
  const k = new Kit();
  const wood = toon('#a8743f');
  const dark = toon('#5b3a22');
  const ivory = toon('#f3ead8');
  const L = 1.82;
  const top = 0.25; // the board's top; the strings run ~0.3 m above the floor
  // two low feet, then the long, slightly domed paulownia board lying across
  for (const z of [-L * 0.42, L * 0.38]) k.box(0.2, top - 0.05, 0.08, dark, 0, 0, z);
  k.box(0.26, 0.07, L, wood, 0, top - 0.07, 0, { round: 0.025 });
  k.box(0.27, 0.03, 0.08, dark, 0, top - 0.005, L / 2 - 0.06);
  k.box(0.27, 0.03, 0.06, dark, 0, top - 0.005, -L / 2 + 0.05);
  // 13 strings and their bridges (ji), set in a diagonal
  for (let i = 0; i < 13; i++) {
    const x = -0.11 + (i / 12) * 0.22;
    k.box(0.003, 0.003, L - 0.18, ivory, x, top + 0.045, 0, { cast: false });
    k.box(0.012, 0.04, 0.02, ivory, x, top + 0.008, -0.55 + i * 0.075, { cast: false });
  }
  // a cushion where the player kneels
  k.box(0.46, 0.05, 0.46, toon('#8e4a52'), KOTO.playerX - KOTO.x + 0.1, 0, 0, { round: 0.02 });
  const notes = new MusicNotes();
  k.add(notes.group, 0, top + 0.25, 0, { dynamic: true });
  k.group.position.set(KOTO.x, 0, KOTO.z);
  mergeStatic(k.group);
  return { group: k.group, notes };
}

export function buildGarden(renderer: THREE.WebGLRenderer | null): Garden {
  const group = new THREE.Group();
  group.name = 'garden';
  const footprints: GardenFootprint[] = [];
  const reflect = (o: THREE.Object3D) => o.traverse((c) => c.layers.enable(REFLECT_LAYER));

  const terrain = buildTerrain();
  group.add(terrain.group);
  // the rocks reflect (the ground itself is mostly under or behind the water line)
  const rocks = terrain.group.getObjectByName('garden-rocks');
  if (rocks) reflect(rocks);

  const arch = buildArchitecture();
  group.add(arch.group);
  reflect(arch.group);

  const pond = buildPond(renderer);
  group.add(pond.group);

  const tree = buildSakura({ x: CHERRY.x, z: CHERRY.z, groundY: GROUND_Y - 0.02, height: CHERRY.height, radius: CHERRY.radius, seed: 7, density: QUALITY.blossomDensity, clearance: blossomClearance });
  group.add(tree.group);
  reflect(tree.group);
  footprints.push({ x: CHERRY.x, z: CHERRY.z, r: tree.trunkRadius + 0.15 });
  // a smaller weeping cherry beside the house
  const t2 = CHERRY_SMALL;
  const tree2 = buildSakura({ x: t2.x, z: t2.z, groundY: groundHeight(t2.x, t2.z) - 0.02, height: t2.height, radius: t2.radius, seed: 19, density: 0.5 * QUALITY.blossomDensity, clearance: blossomClearance });
  group.add(tree2.group);
  reflect(tree2.group);
  footprints.push({ x: t2.x, z: t2.z, r: tree2.trunkRadius + 0.1 });
  tree2.uniforms.uNight = tree.uniforms.uNight;
  tree2.uniforms.uSunDir = tree.uniforms.uSunDir;
  tree2.uniforms.uSunColor = tree.uniforms.uSunColor;
  // the cherry trees' shadow casters (`RuntimeQuality.treeShadows`: alpha-tested blossom is dear in the shadow map)
  const treeCasters: THREE.Object3D[] = [];
  for (const t of [tree.group, tree2.group]) t.traverse((o) => (o.castShadow ? treeCasters.push(o) : undefined));

  const lanterns = buildLanterns(LANTERNS.map((l) => ({ ...l, y: groundHeight(l.x, l.z) + (l.kind === 'yukimi' ? 0.02 : 0.05) })));
  group.add(lanterns.group);
  reflect(lanterns.group);
  for (const l of LANTERNS) footprints.push({ x: l.x, z: l.z, r: l.kind === 'yukimi' ? 0.45 : l.kind === 'oki' ? 0.2 : 0.32 });

  const flora = buildFlora({
    azaleas: [
      [-3.0, -4.55, 0.42, '#e86fa0'],
      [-3.55, -4.3, 0.3, ''],
      [1.6, -4.5, 0.36, ''],
      [2.3, -4.45, 0.3, '#f4f1f4'],
      [-5.6, -6.25, 0.45, '#e86fa0'],
      [-5.95, -5.65, 0.32, ''],
      [3.05, -8.85, 0.36, ''],
      [2.55, -11.75, 0.42, '#d95f93'],
      [-2.8, -11.65, 0.38, ''],
      [-3.4, -11.95, 0.3, '#f4f1f4'],
      [-0.4, -12.05, 0.34, ''],
      [-5.95, -8.4, 0.34, ''],
      [-4.1, -3.35, 0.32, ''],
      [0.85, -12.15, 0.3, '#e86fa0'],
    ],
    bamboo: [{ x0: -6.2, x1: -5.3, z0: -3.25, z1: -2.85, count: 9 }],
    pine: { x: -5.25, z: -8.85, lean: 0.9, yaw: 1.2 },
    irises: [
      [-4.75, -9.6],
      [-4.4, -8.05],
      [1.95, -10.45],
      [2.75, -9.2],
      [-2.35, -10.55],
    ],
  });
  group.add(flora.group);
  footprints.push(...flora.footprints);
  const pine = flora.group.getObjectByName('shrubs');
  if (pine) reflect(pine);

  const koto = buildKoto();
  group.add(koto.group);
  footprints.push({ x: KOTO.x, z: KOTO.z, r: 0, hx: 0.13, hz: 0.91 });
  reflect(koto.group);

  const falling = buildFallingPetals(1500);
  group.add(falling.mesh);
  const fallen = buildFallenPetals();
  group.add(fallen);
  const fireflies = buildFireflies(46);
  group.add(fireflies.points);
  const bird = buildBird();
  group.add(bird.group);
  const chime = buildWindChime(arch.chimeAnchor);
  group.add(chime.group);
  reflect(chime.group);
  // sound sources (XR spatial audio): the bird sings from the perch it last flew to (the crown until then)
  const chimeAt = arch.chimeAnchor.clone();
  const birdAt = new THREE.Vector3(CHERRY.x, GROUND_Y + CHERRY.height * 0.7, CHERRY.z);

  let time = 0;
  let gustRipples = 0;
  let low = false;
  const night = new THREE.Color('#7d86c4');
  const day = new THREE.Color('#ffffff');
  const petalLight = new THREE.Color();

  const anchors = {
    cherry: new THREE.Vector3(CHERRY.x, GROUND_Y + 2.2, CHERRY.z),
    pond: new THREE.Vector3(-0.4, GROUND_Y - 0.1, -8.6),
    lanterns: lanterns.fires[0].clone(),
    koto: new THREE.Vector3(KOTO.x, 0.3, KOTO.z),
    bridge: new THREE.Vector3(-1.72, GROUND_Y + 0.6, -9.1),
  };

  // pick shapes: the trunk and the crown (high enough that the hanging branches do not hide the ground under them),
  // the water inside the shore, each lantern's stone, the koto lying on the pavilion floor
  const boxOf = (b: THREE.Box3): PickShape => ({ type: 'box', centre: b.getCenter(new THREE.Vector3()), half: b.getSize(new THREE.Vector3()).multiplyScalar(0.5), yaw: 0 });
  const shapes: Garden['shapes'] = {
    cherry: [
      { type: 'cylinder', base: new THREE.Vector3(CHERRY.x, GROUND_Y - 0.05, CHERRY.z), r: tree.trunkRadius + 0.06, h: 2.4 },
      { type: 'sphere', centre: new THREE.Vector3(CHERRY.x, GROUND_Y + CHERRY.height * 0.7, CHERRY.z), r: CHERRY.radius * 0.55 },
    ],
    pond: [{ type: 'surface', y: WATER_Y, inside: overWater }],
    lanterns: lanterns.bounds.map(boxOf),
    koto: [{ type: 'box', centre: new THREE.Vector3(KOTO.x, 0.16, KOTO.z), half: new THREE.Vector3(0.15, 0.16, 0.92), yaw: 0 }],
  };

  return {
    group,
    footprints,
    anchors,
    shapes,
    paintNav: paintGardenNav,
    setRoof: arch.setRoof,
    setReflect: (k) => pond.setReflect(k),
    setDaylight(d, skyTop, skyLow, sunDir, sunColor) {
      const nightK = 1 - THREE.MathUtils.smoothstep(d, 0.08, 0.5);
      tree.uniforms.uNight.value = nightK * (lanterns.lit ? 0.24 : 0.16);
      tree.uniforms.uSunDir.value.copy(sunDir);
      tree.uniforms.uSunColor.value.copy(sunColor).multiplyScalar(THREE.MathUtils.smoothstep(d, 0.05, 0.4));
      pond.setSky(skyTop, skyLow, d, sunDir, sunColor);
      lanterns.setDaylight(d);
      fireflies.setNight(nightK);
      if (low) fireflies.points.visible = false;
      petalLight.lerpColors(night, day, THREE.MathUtils.smoothstep(d, 0.05, 0.6));
      falling.setLight(petalLight);
    },
    setLanterns(lit, instant) {
      lanterns.setLit(lit, instant);
    },
    feed(at) {
      pond.feed(at ? new THREE.Vector2(at.x, at.z) : undefined);
    },
    ambient(effect) {
      switch (effect) {
        case 'petal_gust':
          gust(1, 6);
          gustRipples = 6;
          break;
        case 'koi_splash':
          pond.splash();
          break;
        case 'bird': {
          if (low) break;
          const perch = tree.perches[Math.floor(Math.random() * tree.perches.length)];
          if (perch) birdAt.copy(perch);
          bird.visit(perch);
          break;
        }
        case 'wind_chime':
          chime.ring();
          gust(0.35, 3);
          break;
        case 'lantern_flicker':
          lanterns.flicker();
          break;
        default:
          break;
      }
    },
    soundAt(effect) {
      return effect === 'wind_chime' ? chimeAt : effect === 'bird' ? birdAt : null;
    },
    setKotoPlaying(on) {
      koto.notes.playing = on;
    },
    setPixelScale(px) {
      fireflies.setScale(px);
    },
    setOrigin(x, z) {
      pond.setOrigin(x, z);
    },
    setLowDetail(on) {
      low = on;
      lanterns.setLowDetail(on);
      falling.mesh.visible = !on;
      if (on) fireflies.points.visible = false;
    },
    setQuality(q) {
      pond.setReflectQuality(q.reflectScale, q.reflectSamples);
      falling.mesh.geometry.setDrawRange(0, Math.min(1500, q.petals) * 6);
      fireflies.points.geometry.setDrawRange(0, Math.min(46, q.fireflies));
      for (const o of treeCasters) o.castShadow = q.treeShadows;
    },
    update(dt) {
      time += dt;
      updateWind(dt);
      pond.update(dt, time);
      lanterns.update(dt);
      bird.update(dt);
      chime.update(dt);
      koto.notes.update(dt);
      if (gustRipples > 0) {
        gustRipples -= dt;
        // petals landing on the water
        if (Math.random() < dt * 6) pond.ripple(-1.5 + Math.random() * 3.5, -10 + Math.random() * 2, 0.35);
      }
    },
    dispose() {
      pond.dispose();
    },
  };
}
