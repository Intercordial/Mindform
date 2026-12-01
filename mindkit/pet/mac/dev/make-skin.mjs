#!/usr/bin/env node
// Writes the test skins: dev/skin (every state, two expressions, the reactions) and dev/skin-alt (only `idle`,
// another size, no touch or bubble: everything a face must fall back on). They follow the skin format of
// mindkit/pet/module/README.md. Each animation has its own body colour (COLORS), so a test can tell from one pixel
// which animation is on the canvas.

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Bitmap } from './png.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));

export const COLORS = {
  idle: [90, 169, 230],
  awake: [246, 160, 60],
  dreaming: [155, 127, 212],
  birth: [242, 233, 201],
  offline: [154, 160, 166],
  happy: [255, 127, 165],
  surprised: [245, 213, 71],
  petted: [123, 216, 143],
  'petted@dreaming': [79, 184, 168],
  talk: [226, 96, 63],
  alt: [63, 174, 90],
};
/** A pixel of the cell that is body colour in every frame of every animation of dev/skin. */
export const BODY_PIXEL = [10, 21];

const INK = [43, 39, 35];
const WHITE = [255, 255, 255];
const HEART = [232, 64, 87];

/** One frame: a round creature. `lift` raises it, `squash` flattens it. */
function creature(color, { lift = 0, squash = 0, eyes = 'open', mouth = 0, extra } = {}) {
  const f = new Bitmap(32, 32);
  const cy = 20 - lift + squash;
  const ry = 9 - squash;
  f.ellipse(9, cy - ry + 1, 3, 4, INK); // ears
  f.ellipse(23, cy - ry + 1, 3, 4, INK);
  f.ellipse(9, cy - ry + 1, 2, 3, color);
  f.ellipse(23, cy - ry + 1, 2, 3, color);
  f.ellipse(16, cy, 11, ry + 1, INK);
  f.ellipse(16, cy, 10, ry, color);
  const ey = cy - 3;
  for (const ex of [12, 19]) {
    if (eyes === 'open') f.rect(ex, ey, 2, 2, INK);
    else if (eyes === 'wide') (f.rect(ex - 1, ey - 1, 3, 3, WHITE), f.rect(ex, ey, 1, 1, INK));
    else if (eyes === 'closed') f.rect(ex, ey + 1, 2, 1, INK);
    else if (eyes === 'happy') (f.set(ex, ey + 1, INK), f.set(ex + 1, ey, INK), f.set(ex + 2, ey + 1, INK));
    else if (eyes === 'x') (f.set(ex, ey, INK), f.set(ex + 1, ey + 1, INK), f.set(ex + 1, ey, INK), f.set(ex, ey + 1, INK));
  }
  if (mouth) f.rect(15, cy + 2, 3, mouth, INK);
  f.rect(9, 30, 14, 1, [0, 0, 0, 60]); // the ground under it
  extra?.(f, cy);
  return f;
}

const heart = (x, y) => (f) => f.art(x, y, ['# #', '###', ' # '], { '#': HEART });
const zed = (x, y) => (f) => f.art(x, y, ['###', ' # ', '###'], { '#': WHITE });

function egg(tilt) {
  const f = new Bitmap(32, 32);
  f.ellipse(16 + tilt, 19, 9, 11, INK);
  f.ellipse(16 + tilt, 19, 8, 10, COLORS.birth);
  f.rect(13 + tilt, 12, 2, 2, [214, 196, 150]);
  f.rect(18 + tilt, 22, 3, 2, [214, 196, 150]);
  f.rect(9, 30, 14, 1, [0, 0, 0, 60]);
  return f;
}

function strip(frames) {
  const out = new Bitmap(frames[0].w * frames.length, frames[0].h);
  frames.forEach((frame, i) => out.blit(frame, i * frame.w, 0));
  return out.png();
}

function write(dir, manifest, images) {
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'skin.json'), `${JSON.stringify(manifest, null, 2)}\n`);
  for (const [name, frames] of Object.entries(images)) fs.writeFileSync(path.join(dir, name), strip(frames));
  console.log(`skin written to ${dir}`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) generate();

function generate() {
  const C = COLORS;
  write(
    path.join(here, 'skin'),
    {
      format: 1,
      name: 'Test',
      cell: [32, 32],
      scale: 4,
      touch: [5, 6, 22, 12],
      bubble: [16, 7],
      states: {
        idle: { file: 'idle.png', frames: 6, fps: 6 },
        awake: { file: 'awake.png', frames: 6, fps: 10 },
        dreaming: { file: 'dreaming.png', frames: 4, fps: 2 },
        birth: { file: 'birth.png', frames: 4, durations: [300, 300, 300, 900] },
        offline: { file: 'offline.png' },
      },
      expressions: {
        happy: { file: 'happy.png', frames: 4, fps: 8, seconds: 3, doc: '开心' },
        surprised: { file: 'surprised.png', frames: 3, fps: 6, seconds: 2, loop: false, doc: '吃惊' },
      },
      reactions: {
        petted: { file: 'petted.png', frames: 4, fps: 8 },
        'petted@dreaming': { file: 'petted-dreaming.png', frames: 4, fps: 4 },
        talk: { file: 'talk.png', frames: 4, fps: 8 },
      },
    },
    {
      'idle.png': [0, 0, 1, 1, 0, 0].map((squash, i) => creature(C.idle, { squash, eyes: i === 4 ? 'closed' : 'open' })),
      'awake.png': [0, 1, 2, 3, 2, 1].map((lift) => creature(C.awake, { lift, eyes: 'wide', mouth: 1 })),
      'dreaming.png': [0, 1, 2, 3].map((i) => creature(C.dreaming, { squash: i % 2, eyes: 'closed', extra: zed(24, 8 - i * 2) })),
      'birth.png': [0, -1, 0, 1].map(egg),
      'offline.png': [creature(C.offline, { squash: 1, eyes: 'x' })],
      'happy.png': [0, 2, 3, 2].map((lift) => creature(C.happy, { lift, eyes: 'happy', mouth: 2 })),
      'surprised.png': [0, 2, 3].map((lift) => creature(C.surprised, { lift, eyes: 'wide', mouth: 3 })),
      'petted.png': [1, 2, 1, 0].map((squash, i) => creature(C.petted, { squash, eyes: 'happy', extra: heart(24, 9 - i * 2) })),
      'petted-dreaming.png': [1, 2, 1, 0].map((squash, i) => creature(C['petted@dreaming'], { squash, eyes: 'closed', extra: heart(24, 9 - i * 2) })),
      'talk.png': [0, 2, 3, 1].map((mouth) => creature(C.talk, { mouth, eyes: 'open' })),
    },
  );

  // The second skin leaves out everything that is optional, and keeps its image in a subfolder.
  function small(squash) {
    const f = new Bitmap(24, 24);
    f.ellipse(12, 15 + squash, 9, 8 - squash, INK);
    f.ellipse(12, 15 + squash, 8, 7 - squash, C.alt);
    f.rect(8, 13 + squash, 2, 2, INK);
    f.rect(14, 13 + squash, 2, 2, INK);
    return f;
  }
  write(
    path.join(here, 'skin-alt'),
    { format: 1, name: 'Alt', cell: [24, 24], scale: 5, states: { idle: { file: 'art/idle.png', frames: 2, fps: 2 } } },
    {},
  );
  fs.mkdirSync(path.join(here, 'skin-alt', 'art'));
  fs.writeFileSync(path.join(here, 'skin-alt', 'art', 'idle.png'), strip([small(0), small(1)]));
}
