import * as THREE from 'three';
import { Kit, mergeStatic } from './kit';
import { BOOK_COLORS, PALETTE as P, toon } from './materials';
import { ComputerScreen } from './screen';
import { DOOR } from './plan';
import { QUALITY } from './quality';
import { clockTexture, glowTexture, keysTexture, posterTexture, rng, rugTexture, vinylTexture } from './textures';

/** Floor footprint for navigation, in the item's local frame. */
export type Footprint = { hx: number; hz: number; cx?: number; cz?: number } | { r: number };

/** Things whose brightness follows the time of day. */
export interface NightLight {
  light?: THREE.PointLight | THREE.SpotLight;
  lightBase?: number;
  mat?: THREE.MeshToonMaterial | THREE.MeshBasicMaterial | THREE.PointsMaterial;
  /** emissive intensity (toon) or opacity (basic/points) at full night */
  matNight?: number;
  matDay?: number;
}

export interface Built {
  group: THREE.Group;
  footprint?: Footprint;
  night?: NightLight[];
  screen?: ComputerScreen;
  door?: GardenDoor;
  clock?: { draw(d: Date): void };
  keyboard?: THREE.Group;
  notes?: MusicNotes;
}

/** Little notes that float up from the keyboard while it is being played. */
export class MusicNotes {
  readonly group = new THREE.Group();
  playing = false;
  private readonly sprites: { s: THREE.Sprite; age: number; life: number; vx: number; phase: number }[] = [];
  private spawnAcc = 0;
  private readonly mats: THREE.SpriteMaterial[];

  constructor() {
    this.mats = [['\u266A', P.sora], ['\u266B', P.nana], ['\u266A', P.yui]].map(([glyph, color]) => {
      const c = document.createElement('canvas');
      c.width = c.height = 64;
      const g = c.getContext('2d')!;
      g.font = 'bold 50px serif';
      g.textAlign = 'center';
      g.textBaseline = 'middle';
      g.lineWidth = 6;
      g.strokeStyle = '#2b2a4c';
      g.strokeText(glyph, 32, 34);
      g.fillStyle = color;
      g.fillText(glyph, 32, 34);
      const t = new THREE.CanvasTexture(c);
      t.colorSpace = THREE.SRGBColorSpace;
      return new THREE.SpriteMaterial({ map: t, transparent: true, depthWrite: false });
    });
  }

  update(dt: number): void {
    if (this.playing) {
      this.spawnAcc += dt;
      if (this.spawnAcc > 0.55) {
        this.spawnAcc = 0;
        const mat = this.mats[Math.floor(Math.random() * this.mats.length)].clone();
        const s = new THREE.Sprite(mat);
        s.scale.setScalar(0.13);
        s.position.set((Math.random() - 0.5) * 0.7, 0, (Math.random() - 0.5) * 0.15);
        this.group.add(s);
        this.sprites.push({ s, age: 0, life: 2.2 + Math.random() * 0.6, vx: (Math.random() - 0.5) * 0.12, phase: Math.random() * 6 });
      }
    }
    for (let i = this.sprites.length - 1; i >= 0; i--) {
      const n = this.sprites[i];
      n.age += dt;
      const k = n.age / n.life;
      n.s.position.y += dt * 0.3;
      n.s.position.x += dt * n.vx + Math.sin(n.age * 3 + n.phase) * dt * 0.08;
      (n.s.material as THREE.SpriteMaterial).opacity = Math.min(1, n.age * 4) * (1 - k * k);
      if (n.age >= n.life) {
        n.s.removeFromParent();
        (n.s.material as THREE.SpriteMaterial).dispose();
        this.sprites.splice(i, 1);
      }
    }
  }
}

const LAMP_COLOR = '#ffb877';

function lampLight(kit: Kit, x: number, y: number, z: number, base: number, distance: number): NightLight {
  const light = new THREE.PointLight(LAMP_COLOR, 0, distance, 1.6);
  kit.add(light, x, y, z);
  return { light, lightBase: base };
}

function glowSprite(kit: Kit, x: number, y: number, z: number, size: number): NightLight {
  const mat = new THREE.SpriteMaterial({ map: glowTexture(), transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0 });
  const s = new THREE.Sprite(mat);
  s.scale.setScalar(size);
  kit.add(s, x, y, z, { dynamic: true });
  return { mat: mat as unknown as THREE.MeshBasicMaterial, matNight: 0.85, matDay: 0 };
}

function leaves(kit: Kit, cx: number, cy: number, cz: number, n: number, spread: number, size: number, seed: number): void {
  const r = rng(seed);
  for (let i = 0; i < n; i++) {
    const a = r() * Math.PI * 2;
    const rad = spread * (0.3 + r() * 0.7);
    const mat = toon(r() > 0.45 ? P.leaf : P.leafDark);
    kit.sphere(size * (0.7 + r() * 0.6), mat, cx + Math.cos(a) * rad, cy + r() * spread * 0.9, cz + Math.sin(a) * rad, {
      detail: 0,
      sy: 0.55,
      rx: r() * 0.6,
      rz: r() * 0.6,
    });
  }
}

// ---- protocol objects -----------------------------------------------------------

export function buildComputer(): Built {
  const k = new Kit();
  const oak = toon(P.oak);
  const white = toon(P.white);
  const dark = toon(P.charcoal);
  const H = 0.74;
  k.box(1.35, 0.04, 0.62, oak, 0, H - 0.04, 0, { round: 0.012 });
  k.box(0.035, H - 0.04, 0.56, white, -0.64, 0, 0);
  k.box(0.4, H - 0.1, 0.56, white, 0.44, 0.02, 0);
  for (const y of [0.1, 0.4]) {
    k.box(0.36, 0.26, 0.012, toon('#ece7df'), 0.44, y, 0.282);
    k.box(0.12, 0.018, 0.02, oak, 0.44, y + 0.2, 0.29);
  }
  k.box(0.6, 0.03, 0.02, white, 0, H - 0.2, -0.27); // modesty rail

  // monitor
  const screen = new ComputerScreen();
  k.box(0.24, 0.014, 0.16, dark, 0, H, -0.15);
  k.box(0.045, 0.2, 0.03, dark, 0, H, -0.19);
  k.box(0.7, 0.43, 0.035, dark, 0, H + 0.17, -0.18, { round: 0.012 });
  const screenMat = new THREE.MeshBasicMaterial({ map: screen.texture, toneMapped: false });
  k.plane(0.66, 0.39, screenMat, 0, H + 0.17 + 0.215, -0.18 + 0.019, { receive: false });
  // the screen throws a faint cool light at night
  const screenGlow = new THREE.PointLight('#8fe3dc', 0, 1.8, 2);
  k.add(screenGlow, 0, H + 0.4, 0.15);
  // keyboard, mouse, mousepad, mug
  k.box(0.44, 0.022, 0.14, white, -0.02, H, 0.16, { round: 0.006 });
  k.box(0.26, 0.004, 0.22, toon('#3e4a61'), 0.33, H, 0.14);
  k.sphere(0.032, white, 0.33, H + 0.016, 0.15, { sx: 0.8, sy: 0.45, sz: 1.2 });
  k.cyl(0.042, 0.038, 0.095, toon(P.sora), -0.42, H, 0.12);
  k.cyl(0.036, 0.036, 0.004, toon('#6b4630'), -0.42, H + 0.085, 0.12, { cast: false });
  // books
  ['#e58faa', '#6c9ac4', '#f2eee6'].forEach((c, i) => k.box(0.2, 0.028, 0.26, toon(c), -0.36, H + i * 0.028, -0.17, { ry: i * 0.12 - 0.1 }));
  // desk lamp
  const night: NightLight[] = [];
  const lampMat = toon(P.white);
  k.cyl(0.07, 0.08, 0.018, lampMat, -0.56, H, -0.18);
  k.cyl(0.012, 0.012, 0.36, lampMat, -0.56, H, -0.18, { rz: -0.22 });
  const shadeMat = new THREE.MeshToonMaterial({ color: P.lampShade, emissive: new THREE.Color(LAMP_COLOR), emissiveIntensity: 0 });
  k.cyl(0.035, 0.085, 0.11, shadeMat, -0.49, H + 0.3, -0.18, { open: true, rz: -0.5, dynamic: true });
  night.push({ mat: shadeMat, matNight: 0.9, matDay: 0.05 });
  night.push(lampLight(k, -0.46, H + 0.26, -0.12, 1.3, 2.4));
  night.push({ light: screenGlow, lightBase: 0.6 });
  // plant and speaker
  k.cyl(0.055, 0.045, 0.08, toon(P.terracotta), 0.56, H, -0.2);
  leaves(k, 0.56, H + 0.1, -0.2, 6, 0.06, 0.05, 11);
  k.box(0.13, 0.21, 0.15, dark, 0.5, H, 0.02, { round: 0.012, ry: -0.3 });

  // office chair, facing the desk (-Z)
  const chair = new Kit();
  const seatMat = toon(P.navy);
  const steel = toon(P.steel);
  for (let i = 0; i < 5; i++) {
    const a = (i / 5) * Math.PI * 2;
    chair.box(0.04, 0.03, 0.28, steel, Math.sin(a) * 0.13, 0.04, Math.cos(a) * 0.13, { ry: a });
    chair.sphere(0.025, dark, Math.sin(a) * 0.26, 0.025, Math.cos(a) * 0.26, { detail: 0 });
  }
  chair.cyl(0.025, 0.025, 0.36, steel, 0, 0.06, 0);
  chair.box(0.5, 0.08, 0.48, seatMat, 0, 0.4, 0, { round: 0.035 });
  // backrest behind the sitter (chair-local -Z; the sitter faces +Z)
  chair.box(0.46, 0.52, 0.07, seatMat, 0, 0.56, -0.24, { round: 0.035, rx: 0.1 });
  chair.box(0.04, 0.2, 0.04, steel, 0, 0.42, -0.24);
  const chairGroup = chair.place(0, 0, 0.56, 180);
  k.group.add(chairGroup);

  return { group: k.group, footprint: { hx: 0.68, hz: 0.32 }, night, screen };
}

/** The sliding glass doors' state: 0 = closed .. 1 = open (the panels slide into the wall). */
export interface GardenDoor {
  setOpen(k: number): void;
}

/**
 * The studio's garden window: floor-length sliding glass doors (hakidashi-mado)
 * onto the engawa, with a light wooden lattice and the old curtains. Local
 * origin at the bottom centre of the opening, the room-side wall face at z = 0
 * (the wall extends to z = -0.14).
 */
export function buildWindow(): Built {
  const k = new Kit();
  const W = DOOR.w;
  const H = DOOR.h;
  const frame = toon(P.trim);
  const t = 0.06;
  k.box(W + t * 2, t, 0.16, frame, 0, H, -0.07);
  k.box(t, H, 0.16, frame, -W / 2 - t / 2, 0, -0.07);
  k.box(t, H, 0.16, frame, W / 2 + t / 2, 0, -0.07);
  k.box(W, 0.02, 0.16, toon('#c9b08a'), 0, 0, -0.07, { cast: false }); // threshold rail
  // two panels in their tracks, sliding into the wall pockets
  const glass = new THREE.MeshBasicMaterial({ color: '#e8f6ff', transparent: true, opacity: 0.09, depthWrite: false, side: THREE.DoubleSide });
  const wood = toon('#d8c09a');
  const panels: THREE.Group[] = [];
  for (const side of [-1, 1]) {
    const pk = new Kit();
    const pw = W / 2 + 0.03;
    const ph = H - 0.02;
    pk.box(pw, 0.05, 0.035, wood, 0, 0.0, 0);
    pk.box(pw, 0.05, 0.035, wood, 0, ph - 0.05, 0);
    pk.box(0.045, ph, 0.035, wood, -pw / 2 + 0.022, 0, 0);
    pk.box(0.045, ph, 0.035, wood, pw / 2 - 0.022, 0, 0);
    // a low wooden kick panel and a light lattice (kumiko) in the upper glass
    pk.box(pw - 0.06, 0.32, 0.02, wood, 0, 0.05, 0);
    for (const y of [0.37, 1.2, 1.6]) pk.box(pw - 0.06, 0.018, 0.022, wood, 0, y, 0, { cast: false });
    pk.box(0.018, ph - 0.42, 0.022, wood, 0, 0.37, 0, { cast: false });
    pk.plane(pw - 0.07, ph - 0.42, glass, 0, 0.37 + (ph - 0.42) / 2, 0, { receive: false });
    mergeStatic(pk.group);
    const g = pk.group;
    g.position.set(side * (W / 4 + 0.008), 0.01, side < 0 ? -0.045 : -0.095);
    g.userData.dynamic = true;
    g.userData.side = side;
    k.group.add(g);
    panels.push(g);
  }
  // curtains: soft folds from a rod, floor length
  const rodY = H + 0.24;
  k.cyl(0.015, 0.015, W + 0.9, toon(P.brass), 0, rodY - (W + 0.9) / 2, 0.12, { rz: Math.PI / 2 });
  const cur = toon(P.curtain);
  const curH = rodY - 0.03;
  for (const side of [-1, 1]) {
    for (let i = 0; i < 5; i++) {
      const x = side * (W / 2 + 0.06 + i * 0.07);
      k.cyl(0.042, 0.05 + (i % 2) * 0.008, curH, cur, x, rodY - curH, 0.1 + (i % 2) * 0.025, { seg: 8 });
    }
    k.cyl(0.19, 0.19, 0.035, toon(P.sora), side * (W / 2 + 0.2), 0.95, 0.115, { seg: 12, open: true });
  }
  const door: GardenDoor = {
    setOpen(kk) {
      for (const g of panels) {
        const side = g.userData.side as number;
        g.position.x = side * (W / 4 + 0.008 + kk * (W / 2 - 0.02));
      }
    },
  };
  return { group: k.group, door };
}

export function buildBookshelf(): Built {
  const k = new Kit();
  const W = 1.3;
  const D = 0.34;
  const H = 1.95;
  const wood = toon(P.oakDark);
  const back = toon('#e9dccb');
  k.box(0.04, H, D, wood, -W / 2 + 0.02, 0, 0);
  k.box(0.04, H, D, wood, W / 2 - 0.02, 0, 0);
  k.box(W, 0.02, 0.02, wood, 0, 0, D / 2 - 0.01);
  k.box(W - 0.08, H - 0.04, 0.015, back, 0, 0.02, -D / 2 + 0.01);
  const shelfY = [0.03, 0.42, 0.8, 1.18, 1.56, H - 0.03];
  for (const y of shelfY) k.box(W, 0.03, D, wood, 0, y - 0.015, 0);

  // books (one instanced draw call)
  const r = rng(42);
  const items: { x: number; y: number; w: number; h: number; d: number; rz: number; color: string }[] = [];
  shelfY.slice(0, 5).forEach((y, si) => {
    let x = -W / 2 + 0.06;
    const end = W / 2 - 0.06;
    const gapAt = si === 1 ? 0.55 : si === 3 ? -0.15 : 99;
    while (x < end - 0.03) {
      if (Math.abs(x - gapAt) < 0.22) {
        x += 0.42;
        continue;
      }
      const w = 0.024 + r() * 0.028;
      const h = 0.2 + r() * 0.13;
      const lean = r() < 0.06 && x < end - 0.15;
      items.push({ x: x + w / 2, y: y + 0.015, w, h, d: 0.2 + r() * 0.06, rz: lean ? -0.28 : 0, color: BOOK_COLORS[Math.floor(r() * BOOK_COLORS.length)] });
      x += w + (lean ? 0.06 : 0.003);
    }
  });
  const bookGeo = new THREE.BoxGeometry(1, 1, 1);
  bookGeo.translate(0, 0.5, 0);
  const books = new THREE.InstancedMesh(bookGeo, toon('#ffffff', { key: 'book-white' }), items.length);
  const m = new THREE.Matrix4();
  const q = new THREE.Quaternion();
  const c = new THREE.Color();
  items.forEach((b, i) => {
    q.setFromEuler(new THREE.Euler(0, 0, b.rz));
    m.compose(new THREE.Vector3(b.x, b.y, 0.01), q, new THREE.Vector3(b.w, b.h, b.d));
    books.setMatrixAt(i, m);
    books.setColorAt(i, c.set(b.color));
  });
  books.instanceMatrix.needsUpdate = true;
  if (books.instanceColor) books.instanceColor.needsUpdate = true;
  k.add(books, 0, 0, 0, { dynamic: true });

  // decor in the gaps
  k.cyl(0.06, 0.05, 0.1, toon(P.ceramic), 0.55, 0.435, 0.02);
  leaves(k, 0.55, 0.56, 0.02, 6, 0.07, 0.055, 9);
  k.box(0.16, 0.2, 0.02, toon(P.white), -0.15, 1.195, -0.05, { rx: -0.12 });
  k.plane(0.12, 0.15, new THREE.MeshBasicMaterial({ map: posterTexture(1) }), -0.15, 1.3, -0.035, { rx: -0.12 });
  k.sphere(0.035, toon(P.sora), -0.02, 1.25, 0.04, { sy: 1.4 });
  k.sphere(0.028, toon(P.sora), -0.02, 1.32, 0.04);
  // top: trailing plant and a record
  k.cyl(0.09, 0.07, 0.12, toon(P.terracotta), -0.4, H, 0.0);
  leaves(k, -0.4, H + 0.14, 0.0, 9, 0.12, 0.07, 21);
  for (let i = 0; i < 5; i++) k.sphere(0.035, toon(P.leafDark), -0.48 - i * 0.012, H - 0.08 - i * 0.12, 0.15, { detail: 0, sy: 0.6 });
  k.box(0.3, 0.3, 0.012, new THREE.MeshToonMaterial({ map: vinylTexture('#f2c94c') }), 0.35, H, -0.06, { rx: -0.18 });
  return { group: k.group, footprint: { hx: W / 2, hz: D / 2 } };
}

export function buildKeyboardInstrument(): Built {
  const k = new Kit();
  const dark = toon(P.charcoal);
  const steel = toon(P.steel);
  const keysMat = new THREE.MeshToonMaterial({ map: keysTexture() });
  const kb = new Kit();
  kb.box(1.02, 0.075, 0.32, dark, 0, 0, 0, { round: 0.015 });
  kb.plane(0.99, 0.29, keysMat, 0, 0.0765, 0.0, { rx: -Math.PI / 2 });
  // music stand
  kb.box(0.44, 0.28, 0.012, dark, 0, 0.08, -0.14, { rx: -0.32 });
  kb.plane(0.2, 0.26, toon('#fbf7ef'), -0.1, 0.22, -0.125, { rx: -0.32 });
  kb.plane(0.2, 0.26, toon('#fbf7ef'), 0.11, 0.22, -0.125, { rx: -0.32 });
  const kbGroup = kb.place(0, 0.84, 0);
  k.group.add(kbGroup);
  // X stand
  for (const x of [-0.34, 0.34]) {
    k.box(0.035, 1.0, 0.035, steel, x, -0.08, -0.02, { rx: 0.42 });
    k.box(0.035, 1.0, 0.035, steel, x, -0.08, 0.02, { rx: -0.42 });
    k.box(0.04, 0.03, 0.46, steel, x, 0, 0);
    k.box(0.035, 0.03, 0.34, steel, x, 0.81, 0);
  }
  k.box(0.72, 0.03, 0.03, steel, 0, 0.4, 0);
  const notes = new MusicNotes();
  k.add(notes.group, 0, 0.95, 0, { dynamic: true });
  return { group: k.group, footprint: { hx: 0.52, hz: 0.22 }, keyboard: kbGroup, notes };
}

export function buildSofa(): Built {
  const k = new Kit();
  const base = toon(P.sofaDeep);
  const cushion = toon(P.sofa);
  for (const x of [-0.85, 0.85]) for (const z of [-0.32, 0.32]) k.cyl(0.03, 0.025, 0.08, toon(P.oak), x, 0, z, { seg: 8 });
  k.box(1.95, 0.22, 0.8, base, 0, 0.08, 0, { round: 0.05 });
  k.box(1.95, 0.52, 0.22, base, 0, 0.28, -0.29, { round: 0.07 });
  for (const x of [-0.89, 0.89]) k.box(0.2, 0.36, 0.8, base, x, 0.22, 0, { round: 0.08 });
  for (const x of [-0.4, 0.4]) {
    k.box(0.8, 0.14, 0.6, cushion, x, 0.29, 0.07, { round: 0.06 });
    k.box(0.78, 0.4, 0.16, cushion, x, 0.36, -0.15, { round: 0.07, rx: -0.12 });
  }
  // throw pillows in the corners (teal and pink)
  k.box(0.3, 0.28, 0.11, toon(P.sora), -0.66, 0.42, -0.06, { round: 0.05, rx: -0.3, rz: 0.18, ry: 0.3 });
  k.box(0.28, 0.27, 0.11, toon(P.nana), 0.66, 0.42, -0.06, { round: 0.05, rx: -0.3, rz: -0.15, ry: -0.3 });
  k.box(0.26, 0.24, 0.1, toon(P.yui), 0.5, 0.44, -0.12, { round: 0.05, rx: -0.35, rz: 0.1, ry: -0.15 });
  // knit blanket over the left arm
  const knit = toon(P.knit);
  k.box(0.24, 0.025, 0.62, knit, -0.89, 0.58, 0.02, { round: 0.01 });
  k.box(0.025, 0.3, 0.62, knit, -1.0, 0.29, 0.02, { round: 0.01 });
  return { group: k.group, footprint: { hx: 0.99, hz: 0.41 } };
}

// ---- decor ------------------------------------------------------------------------

export function buildRug(): Built {
  const k = new Kit();
  const mat = new THREE.MeshToonMaterial({ map: rugTexture() });
  k.cyl(1.15, 1.15, 0.012, mat, 0, 0, 0, { seg: 48, cast: false });
  return { group: k.group };
}

export function buildCoffeeTable(): Built {
  const k = new Kit();
  const oak = toon(P.oak);
  k.cyl(0.2, 0.22, 0.02, oak, 0, 0, 0, { seg: 20 });
  k.cyl(0.035, 0.035, 0.34, oak, 0, 0.02, 0, { seg: 10 });
  k.cyl(0.36, 0.35, 0.04, oak, 0, 0.36, 0, { seg: 28 });
  const cer = toon(P.ceramic);
  k.sphere(0.07, cer, -0.05, 0.46, -0.04, { sy: 0.8, detail: 1 });
  k.cyl(0.012, 0.018, 0.08, cer, 0.03, 0.43, -0.04, { rz: -0.9, seg: 6 });
  k.sphere(0.02, toon(P.sora), -0.05, 0.52, -0.04, { detail: 0 });
  for (const [x, z, c] of [[0.17, 0.08, P.yui], [-0.12, 0.17, P.nana]] as const) {
    k.cyl(0.03, 0.024, 0.05, toon(c), x, 0.4, z, { seg: 10 });
  }
  k.box(0.16, 0.025, 0.22, toon('#7d90b0'), 0.12, 0.4, -0.15, { ry: 0.5 });
  return { group: k.group, footprint: { r: 0.37 } };
}

export function buildFloorLamp(): Built {
  const k = new Kit();
  k.cyl(0.15, 0.17, 0.03, toon(P.charcoal), 0, 0, 0, { seg: 20 });
  k.cyl(0.014, 0.014, 1.42, toon(P.brass), 0, 0.03, 0, { seg: 8 });
  const shade = new THREE.MeshToonMaterial({ color: P.lampShade, emissive: new THREE.Color(LAMP_COLOR), emissiveIntensity: 0, side: THREE.DoubleSide });
  k.cyl(0.15, 0.22, 0.28, shade, 0, 1.36, 0, { open: true, seg: 20, cast: false, dynamic: true });
  return {
    group: k.group,
    footprint: { r: 0.2 },
    night: [
      { mat: shade, matNight: 1.0, matDay: 0.1 },
      lampLight(k, 0, 1.42, 0.05, 2.2, 4.5),
      glowSprite(k, 0, 1.48, 0, 0.9),
    ],
  };
}

export function buildPlantTall(seed = 1): Built {
  const k = new Kit();
  k.cyl(0.17, 0.13, 0.34, toon(P.ceramic), 0, 0, 0, { seg: 16 });
  k.cyl(0.155, 0.155, 0.01, toon('#6b4c37'), 0, 0.32, 0, { seg: 16, cast: false });
  k.cyl(0.018, 0.025, 0.7, toon('#7a5a3f'), 0, 0.32, 0, { seg: 6 });
  leaves(k, 0, 0.75, 0, 14, 0.28, 0.13, 100 + seed);
  leaves(k, 0, 1.15, 0, 8, 0.2, 0.12, 200 + seed);
  return { group: k.group, footprint: { r: 0.22 } };
}

export function buildWallClock(): Built {
  const k = new Kit();
  const clock = clockTexture();
  k.cyl(0.18, 0.18, 0.035, toon(P.white), 0, -0.0175, 0.02, { rx: Math.PI / 2, seg: 28 });
  k.plane(0.33, 0.33, new THREE.MeshBasicMaterial({ map: clock.texture, transparent: true }), 0, 0, 0.04, { dynamic: true });
  return { group: k.group, clock };
}

export function buildPoster(variant = 0): Built {
  const k = new Kit();
  k.box(0.46, 0.63, 0.02, toon(variant % 2 ? P.oak : P.white), 0, -0.315, 0.01);
  k.plane(0.4, 0.57, new THREE.MeshBasicMaterial({ map: posterTexture(variant) }), 0, 0, 0.022);
  return { group: k.group };
}

export function buildWallShelf(): Built {
  const k = new Kit();
  const oak = toon(P.oak);
  k.box(0.95, 0.03, 0.2, oak, 0, 0, 0.1);
  k.box(0.03, 0.12, 0.03, oak, -0.38, -0.12, 0.02);
  k.box(0.03, 0.12, 0.03, oak, 0.38, -0.12, 0.02);
  ['#e58faa', '#39c5bb', '#3e4a61'].forEach((col, i) => {
    k.box(0.22, 0.22, 0.012, new THREE.MeshToonMaterial({ map: vinylTexture(col) }), -0.28 + i * 0.05, 0.03, 0.06 + i * 0.02, { rx: -0.12 });
  });
  k.cyl(0.05, 0.04, 0.08, toon(P.ceramic), 0.12, 0.03, 0.1);
  leaves(k, 0.12, 0.13, 0.1, 6, 0.06, 0.05, 33);
  k.cyl(0.03, 0.03, 0.06, toon('#fff4e0'), 0.32, 0.03, 0.1, { seg: 10 });
  const flame = new THREE.MeshBasicMaterial({ color: '#ffcf7a', transparent: true, opacity: 0 });
  k.sphere(0.012, flame, 0.32, 0.105, 0.1, { sy: 1.6, cast: false, dynamic: true });
  return { group: k.group, night: [{ mat: flame, matNight: 1, matDay: 0 }] };
}

/** A string of warm bulbs with catenary sag between hooks, along the back wall and the left wall. */
export function buildFairyLights(size: THREE.Vector3): Built {
  const k = new Kit();
  const pts: THREE.Vector3[] = [];
  const hw = size.x / 2;
  const hd = size.z / 2;
  const y = 0;
  const hooks: THREE.Vector3[] = [];
  for (let i = 0; i <= 6; i++) hooks.push(new THREE.Vector3(-hw + 0.08, y, hd - 0.4 - (i / 6) * (size.z - 0.5)));
  for (let i = 1; i <= 7; i++) hooks.push(new THREE.Vector3(-hw + 0.08 + (i / 7) * (size.x - 0.3), y, -hd + 0.08 - 0.02));
  for (let i = 0; i < hooks.length - 1; i++) {
    const a = hooks[i];
    const b = hooks[i + 1];
    for (let s = 0; s < 10; s++) {
      const t = s / 10;
      const p = new THREE.Vector3().lerpVectors(a, b, t);
      p.y -= Math.sin(t * Math.PI) * 0.12;
      pts.push(p);
    }
  }
  pts.push(hooks[hooks.length - 1].clone());
  const curve = new THREE.CatmullRomCurve3(pts);
  k.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 200, 0.004, 4), toon('#5a5148')), 0, 0, 0, { cast: false });
  const n = 46;
  const bulbGeo = new THREE.SphereGeometry(0.02, 8, 6);
  const bulbMat = new THREE.MeshToonMaterial({ color: '#fff1d6', emissive: new THREE.Color('#ffc46b'), emissiveIntensity: 0.3 });
  const bulbs = new THREE.InstancedMesh(bulbGeo, bulbMat, n);
  const positions = new Float32Array(n * 3);
  const m = new THREE.Matrix4();
  for (let i = 0; i < n; i++) {
    const p = curve.getPointAt((i + 0.5) / n);
    p.y -= 0.025;
    m.makeTranslation(p.x, p.y, p.z);
    bulbs.setMatrixAt(i, m);
    positions.set([p.x, p.y, p.z], i * 3);
  }
  k.add(bulbs, 0, 0, 0, { cast: false, receive: false, dynamic: true });
  const glowGeo = new THREE.BufferGeometry();
  glowGeo.setAttribute('position', new THREE.BufferAttribute(positions, 3));
  const glowMat = new THREE.PointsMaterial({ map: glowTexture(), size: 0.22, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, opacity: 0, sizeAttenuation: true });
  k.add(new THREE.Points(glowGeo, glowMat), 0, 0, 0, { dynamic: true });
  // three soft fills from the bulbs (skipped in the low-power profile: the bulbs still glow)
  const fills: NightLight[] = QUALITY.fairyFills
    ? [
        lampLight(k, 1.6, -0.25, -hd + 0.5, 1.4, 4.2),
        lampLight(k, -0.6, -0.25, -hd + 0.5, 0.9, 3.6),
        lampLight(k, -hw + 0.5, -0.25, 0.9, 0.7, 3.4),
      ]
    : [];
  return {
    group: k.group,
    night: [{ mat: bulbMat, matNight: 1.6, matDay: 0.35 }, { mat: glowMat, matNight: 0.75, matDay: 0.0 }, ...fills],
  };
}

export function buildFloorCushion(): Built {
  const k = new Kit();
  k.box(0.52, 0.11, 0.52, toon(P.nana), 0, 0, 0, { round: 0.05, ry: 0.35 });
  k.sphere(0.025, toon('#e07b9a'), 0, 0.112, 0, { detail: 0, sy: 0.4 });
  return { group: k.group, footprint: { r: 0.26 } };
}

/** A vocal mic on a boom stand, next to the keyboard. */
export function buildMicStand(): Built {
  const k = new Kit();
  const dark = toon(P.charcoal);
  const steel = toon(P.steel);
  for (let i = 0; i < 3; i++) {
    const a = (i / 3) * Math.PI * 2;
    k.box(0.03, 0.025, 0.3, dark, Math.sin(a) * 0.12, 0, Math.cos(a) * 0.12, { ry: a });
  }
  k.cyl(0.012, 0.012, 1.25, steel, 0, 0.02, 0, { seg: 6 });
  // boom angled toward where a singer would stand
  const boom = new Kit();
  // a cylinder is centred on y + h/2; these offsets put the boom's root on the pole
  boom.cyl(0.009, 0.009, 0.42, steel, 0, 0.07 - 0.21, 0.2, { seg: 6, rx: Math.PI / 2 - 0.35 });
  boom.cyl(0.024, 0.02, 0.1, dark, 0, 0.16 - 0.05, 0.45, { rx: Math.PI / 2 - 0.35, seg: 12 });
  boom.sphere(0.03, toon('#9aa0ad'), 0, 0.19, 0.5, { detail: 1 });
  const bg = boom.place(0, 1.25, 0, 0);
  bg.rotation.y = -2.2;
  k.group.add(bg);
  return { group: k.group, footprint: { r: 0.15 } };
}
