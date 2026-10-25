// Debug helper: print joint world positions of a mocap file at some frames.
//   node scripts/motions/inspect.mjs <file.bvh | file.amc> [frame ...]   (frame -1 = rest pose)
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { parseAMC, parseASF, parseBVH } from './mocap.mjs';

const [file, ...frameArgs] = process.argv.slice(2);
if (!file) {
  console.error('usage: inspect.mjs <file.bvh|file.amc> [frame ...]');
  process.exit(2);
}
let m;
if (file.endsWith('.amc')) {
  const subject = path.basename(file).split('_')[0];
  const asf = parseASF(readFileSync(path.join(path.dirname(file), `${subject}.asf`), 'utf8'));
  m = parseAMC(asf, readFileSync(file, 'utf8'));
} else {
  m = parseBVH(readFileSync(file, 'utf8'), { scale: 0.01 });
}
console.log(`${m.joints.length} joints, ${m.frames} frames @ ${m.fps} fps (${(m.frames / m.fps).toFixed(1)} s)`);
const frames = frameArgs.length ? frameArgs.map(Number) : [-1, 0];
for (const f of frames) {
  const { p } = m.world(f);
  console.log(`-- frame ${f}`);
  m.joints.forEach((j, i) => {
    console.log(`${j.name.padEnd(18)} ${p[i].toArray().map((v) => v.toFixed(3).padStart(7)).join(' ')}`);
  });
}
