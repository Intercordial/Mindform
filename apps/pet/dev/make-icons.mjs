#!/usr/bin/env node
// Writes the placeholder icons of the app into src-tauri/icons/: the PNG sizes Tauri asks for, an .icns for the
// macOS bundle, and a black template image for the menu bar. Replace them with real art whenever there is some
// (`npm run tauri icon path/to/1024.png` regenerates the bundle icons from one image).

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { Bitmap } from './png.mjs';

const out = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src-tauri', 'icons');
fs.mkdirSync(out, { recursive: true });

const FACE = [
  '                ',
  '   ##      ##   ',
  '  #oo#    #oo#  ',
  '  #oo######oo#  ',
  '  #oooooooooo#  ',
  ' #oooooooooooo# ',
  ' #oo#oooooo#oo# ',
  ' #oo#oooooo#oo# ',
  ' #oooooooooooo# ',
  ' #opoo#oo#oopo# ',
  ' #ooooo##ooooo# ',
  '  #oooooooooo#  ',
  '   #oooooooo#   ',
  '    ########    ',
  '                ',
  '                ',
];

/** The app icon: a 16×16 face on a rounded tile, enlarged to `size` pixels. */
function appIcon(size) {
  const tile = new Bitmap(16, 16);
  tile.rect(1, 0, 14, 16, [255, 236, 200]);
  tile.rect(0, 1, 16, 14, [255, 236, 200]);
  tile.art(0, 1, FACE, { '#': [70, 50, 60], o: [255, 170, 90], p: [255, 120, 130] });
  return fit(tile, size);
}

/** The menu-bar icon: the same face in black on transparent (a macOS template image). */
function trayIcon(size) {
  const tile = new Bitmap(16, 16);
  tile.art(0, 1, FACE, { '#': [0, 0, 0], o: [0, 0, 0, 70], p: [0, 0, 0, 70] });
  return fit(tile, size);
}

function fit(tile, size) {
  const n = Math.max(1, Math.floor(size / tile.w));
  const big = tile.scaled(n);
  const icon = new Bitmap(size, size);
  icon.blit(big, Math.floor((size - big.w) / 2), Math.floor((size - big.h) / 2));
  return icon;
}

const write = (name, data) => fs.writeFileSync(path.join(out, name), data);

write('32x32.png', appIcon(32).png());
write('128x128.png', appIcon(128).png());
write('128x128@2x.png', appIcon(256).png());
write('icon.png', appIcon(512).png());
write('tray.png', trayIcon(48).png());

// .icns: a header, then one PNG for each size (type, length, data).
const entries = [
  ['ic11', 32], ['ic12', 64], ['ic07', 128], ['ic13', 256], ['ic08', 256], ['ic14', 512], ['ic09', 512], ['ic10', 1024],
].map(([type, size]) => {
  const png = appIcon(size).png();
  const head = Buffer.alloc(8);
  head.write(type, 0, 'latin1');
  head.writeUInt32BE(png.length + 8, 4);
  return Buffer.concat([head, png]);
});
const body = Buffer.concat(entries);
const head = Buffer.alloc(8);
head.write('icns', 0, 'latin1');
head.writeUInt32BE(body.length + 8, 4);
write('icon.icns', Buffer.concat([head, body]));

console.log(`icons written to ${out}`);
