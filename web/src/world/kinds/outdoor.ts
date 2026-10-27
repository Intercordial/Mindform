import * as THREE from 'three';
import type { PlotElement } from '../../protocol';
import { Kit, mergeStatic } from '../kit';
import { toon } from '../materials';
import type { PickShape } from '../pick';
import { rng } from '../textures';
import type { ElementInstance, KindContext, KindRenderer } from './types';

/** Open-land kinds: trees, benches, the well, signs, paths and the builders' box. */

const num = (v: unknown, fallback: number): number => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
const clamp = THREE.MathUtils.clamp;

function place(obj: THREE.Object3D, el: PlotElement, ctx: KindContext): THREE.Vector3 {
  const pos = ctx.toPlot(el.pos);
  obj.position.copy(pos);
  obj.rotation.y = THREE.MathUtils.degToRad(el.yaw);
  obj.name = `element:${el.id}`;
  return pos;
}

/** A broadleaf tree: a leaning trunk and a crown of low-poly leaf clumps (seeded). */
const tree: KindRenderer = (el, ctx) => {
  const h = clamp(num(el.params.height, 6), 2, 12);
  const r = rng(1000 + Math.round(num(el.params.seed, 1)));
  const k = new Kit();
  const bark = toon('#7a5a3f');
  const trunkH = h * 0.5;
  k.cyl(h * 0.03, h * 0.045, trunkH, bark, 0, 0, 0, { seg: 7 });
  // two boughs into the crown
  for (let i = 0; i < 2; i++) k.cyl(h * 0.014, h * 0.022, h * 0.22, bark, 0, trunkH * 0.85, 0, { seg: 5, rz: (i ? 1 : -1) * (0.5 + r() * 0.3), ry: r() * 3 });
  const greens = ['#5e9a4b', '#4f8a42', '#6fae56', '#46803d'].map((c) => toon(c));
  const crownR = h * 0.32;
  const n = 7 + Math.floor(r() * 4);
  for (let i = 0; i < n; i++) {
    const a = r() * Math.PI * 2;
    const d = crownR * (0.25 + r() * 0.55);
    const y = trunkH + h * 0.08 + r() * h * 0.3;
    k.sphere(crownR * (0.45 + r() * 0.3), greens[i % greens.length], Math.cos(a) * d, y, Math.sin(a) * d, { detail: 0, sy: 0.75 });
  }
  mergeStatic(k.group);
  const pos = place(k.group, el, ctx);
  // pointing (XR): the trunk and the crown, not a box over the ground under it
  const pick: PickShape[] = [
    { type: 'cylinder', base: pos.clone(), r: h * 0.045 + 0.05, h: trunkH },
    { type: 'sphere', centre: pos.clone().add(new THREE.Vector3(0, trunkH + h * 0.23, 0)), r: crownR * 1.1 },
  ];
  return { object: k.group, pick, footprint: { r: h * 0.05 + 0.15 }, anchor: pos.clone().add(new THREE.Vector3(0, h * 0.55, 0)) };
};

/** A wooden park bench; one sits facing +z, the backrest behind. */
const bench: KindRenderer = (el, ctx) => {
  const k = new Kit();
  const wood = toon('#a8743f');
  const iron = toon('#3e4148');
  for (const x of [-0.68, 0.68]) {
    k.box(0.05, 0.42, 0.5, iron, x, 0, 0);
    k.box(0.05, 0.5, 0.05, iron, x, 0.42, -0.22, { rx: -0.12 });
  }
  for (let i = 0; i < 4; i++) k.box(1.6, 0.035, 0.1, wood, 0, 0.42, -0.18 + i * 0.12, { round: 0.01 });
  for (let i = 0; i < 3; i++) k.box(1.6, 0.09, 0.03, wood, 0, 0.55 + i * 0.12, -0.26 - i * 0.015, { round: 0.01, rx: -0.12 });
  mergeStatic(k.group);
  const pos = place(k.group, el, ctx);
  return { object: k.group, footprint: { hx: 0.8, hz: 0.3 }, anchor: pos.clone().add(new THREE.Vector3(0, 0.6, 0)) };
};

/** An old stone well with a little roof and a bucket on its rope. */
const well: KindRenderer = (el, ctx) => {
  const k = new Kit();
  const stone = toon('#a7a39a');
  const dark = toon('#2d3436');
  const wood = toon('#7a5a3f');
  const roofMat = toon('#5b6170');
  k.cyl(0.62, 0.66, 0.72, stone, 0, 0, 0, { seg: 14 });
  k.cyl(0.5, 0.5, 0.02, dark, 0, 0.715, 0, { seg: 14, cast: false });
  k.cyl(0.66, 0.66, 0.06, stone, 0, 0.72, 0, { seg: 14, open: true });
  for (const x of [-0.58, 0.58]) k.box(0.08, 1.75, 0.08, wood, x, 0.7, 0);
  k.box(1.3, 0.06, 0.06, wood, 0, 2.2, 0);
  // gable roof: two tilted slabs
  for (const s of [-1, 1]) k.box(1.5, 0.04, 0.62, roofMat, 0, 2.32, s * 0.26, { rx: s * 0.55 });
  k.cyl(0.012, 0.012, 0.7, toon('#c9b08a'), 0.0, 1.5, 0, { seg: 4 });
  k.cyl(0.11, 0.09, 0.16, wood, 0.0, 1.36, 0, { seg: 10 });
  mergeStatic(k.group);
  const pos = place(k.group, el, ctx);
  return { object: k.group, footprint: { r: 0.7 }, anchor: pos.clone().add(new THREE.Vector3(0, 0.9, 0)) };
};

const SIGN_FONT = '"LXGW WenKai", "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif';
/**
 * Sign faces are 512x320 canvases (640 KB each): shared by text, and at most
 * this many different ones at a time over all plots (a neighbour may put up
 * hundreds of signs); signs past it show a blank board.
 */
const MAX_SIGN_TEXTURES = 64;
const signFaces = new Map<string, { tex: THREE.CanvasTexture; users: number }>();

/** A sign face for `text` (shared), and its release. */
function signFace(text: string): { tex: THREE.CanvasTexture; release: () => void } {
  const key = signFaces.has(text) || signFaces.size < MAX_SIGN_TEXTURES ? text : '';
  let e = signFaces.get(key);
  if (!e) signFaces.set(key, (e = { tex: signTexture(key), users: 0 }));
  e.users++;
  const entry = e;
  let released = false;
  return {
    tex: entry.tex,
    release: () => {
      if (released) return;
      released = true;
      if (--entry.users > 0) return;
      entry.tex.dispose();
      signFaces.delete(key);
    },
  };
}

/** Text on a board, wrapped to fit (drawn on a canvas: plot text never becomes markup). */
function signTexture(text: string): THREE.CanvasTexture {
  const c = document.createElement('canvas');
  c.width = 512;
  c.height = 320;
  const g = c.getContext('2d')!;
  const draw = () => {
    g.fillStyle = '#e9d8b4';
    g.fillRect(0, 0, c.width, c.height);
    g.strokeStyle = '#8a6a44';
    g.lineWidth = 10;
    g.strokeRect(5, 5, c.width - 10, c.height - 10);
    g.fillStyle = '#3b2a1a';
    g.textAlign = 'center';
    g.textBaseline = 'middle';
    let size = 54;
    let lines: string[] = [];
    for (; size >= 22; size -= 4) {
      g.font = `700 ${size}px ${SIGN_FONT}`;
      lines = wrap(g, text, c.width - 60);
      if (lines.length * size * 1.2 <= c.height - 50) break;
    }
    const lh = size * 1.2;
    lines.slice(0, 8).forEach((line, i) => g.fillText(line, c.width / 2, c.height / 2 + (i - (Math.min(lines.length, 8) - 1) / 2) * lh));
    tex.needsUpdate = true;
  };
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  draw();
  document.fonts?.ready.then(draw);
  return tex;
}

/** Greedy line breaking by characters (works for CJK and for words). */
function wrap(g: CanvasRenderingContext2D, text: string, width: number): string[] {
  const out: string[] = [];
  for (const para of text.split('\n')) {
    let line = '';
    for (const ch of Array.from(para)) {
      if (line && g.measureText(line + ch).width > width) {
        // break at the last space when there is one
        const sp = line.lastIndexOf(' ');
        if (sp > 0 && ch !== ' ') {
          out.push(line.slice(0, sp));
          line = line.slice(sp + 1) + ch;
        } else {
          out.push(line);
          line = ch === ' ' ? '' : ch;
        }
      } else line += ch;
    }
    out.push(line);
  }
  return out;
}

/** A signpost with its author's text ([X-42]: content, shown as written). */
const sign: KindRenderer = (el, ctx) => {
  const text = typeof el.params.text === 'string' ? el.params.text.slice(0, 200) : '';
  const k = new Kit();
  const wood = toon('#8a6a44');
  k.box(0.08, 1.6, 0.08, wood, 0, 0, -0.02);
  k.box(0.84, 0.54, 0.05, wood, 0, 0.95, 0);
  const faceTex = signFace(text);
  const face = new THREE.MeshToonMaterial({ map: faceTex.tex });
  k.plane(0.78, 0.48, face, 0, 0.98 + 0.24, 0.026, { dynamic: true });
  mergeStatic(k.group);
  const pos = place(k.group, el, ctx);
  return {
    object: k.group,
    footprint: { r: 0.12 },
    anchor: pos.clone().add(new THREE.Vector3(0, 1.2, 0)),
    dispose: () => {
      faceTex.release();
      face.dispose();
    },
  };
};

/** A path: a band of packed earth along its points (relative to the element), with rounded joints. */
const path: KindRenderer = (el, ctx) => {
  const pts = Array.isArray(el.params.points)
    ? el.params.points.flatMap((p) => (Array.isArray(p) && p.length === 2 && p.every((v) => typeof v === 'number' && Number.isFinite(v)) ? [p as [number, number]] : [])).slice(0, 64)
    : [];
  const width = clamp(num(el.params.width, 1.2), 0.1, 20); // the vocabulary's bounds
  const g = new THREE.Group();
  const mat = toon('#d6c39a');
  for (let i = 0; i < pts.length - 1; i++) {
    const [ax, az] = pts[i];
    const [bx, bz] = pts[i + 1];
    const len = Math.hypot(bx - ax, bz - az);
    if (len < 1e-3) continue;
    const seg = new THREE.Mesh(new THREE.PlaneGeometry(width, len), mat);
    // lay the plane flat, then turn its length along the segment
    seg.rotation.set(-Math.PI / 2, Math.atan2(bx - ax, bz - az), 0, 'YXZ');
    seg.position.set((ax + bx) / 2, 0.012, (az + bz) / 2);
    seg.receiveShadow = true;
    g.add(seg);
  }
  for (const [x, z] of pts) {
    const joint = new THREE.Mesh(new THREE.CircleGeometry(width / 2, 16), mat);
    joint.rotation.x = -Math.PI / 2;
    joint.position.set(x, 0.011, z);
    joint.receiveShadow = true;
    g.add(joint);
  }
  const pos = place(g, el, ctx);
  // a path is floor: rays go through it to the ground
  return { object: g, pick: [], anchor: pos.clone() };
};

const BOX_COLORS: Record<string, string> = {
  white: '#f2eee6',
  grey: '#a7a9ad',
  black: '#3a3b40',
  red: '#d9625b',
  orange: '#e9964c',
  yellow: '#f2c94c',
  green: '#6fae56',
  teal: '#39c5bb',
  blue: '#6c9ac4',
  purple: '#a98bc9',
  pink: '#f09ab4',
  brown: '#8a6a44',
  wood: '#c99a64',
  stone: '#b4afa5',
};

/** The builders' brick: a box of a size and a colour. */
const box: KindRenderer = (el, ctx) => {
  const size = el.params.size;
  const [sx, sy, sz] = Array.isArray(size) && size.length === 3 ? size.map((v) => clamp(num(v, 1), 0.05, 32)) : [1, 1, 1];
  const colour = typeof el.params.color === 'string' && Object.hasOwn(BOX_COLORS, el.params.color) ? BOX_COLORS[el.params.color] : BOX_COLORS.grey;
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz).translate(0, sy / 2, 0), toon(colour));
  mesh.castShadow = true; // (no receiving: flat faces under a wide shadow box catch acne)
  const g = new THREE.Group();
  g.add(mesh);
  const pos = place(g, el, ctx);
  return { object: g, footprint: { hx: sx / 2, hz: sz / 2 }, anchor: pos.clone().add(new THREE.Vector3(0, sy / 2, 0)) } satisfies ElementInstance;
};

export const OUTDOOR_KINDS: Record<string, KindRenderer> = {
  'std/tree': tree,
  'std/bench': bench,
  'std/well': well,
  'std/sign': sign,
  'std/path': path,
  'std/box': box,
};
