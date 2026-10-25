// Bake motion-capture clips into compact per-clip JSON for the web client.
//
//   node scripts/motions/bake.mjs                 # every clip in assets/motions/manifest.json -> web/motions/
//   node scripts/motions/bake.mjs --only wave,bow # a subset
//   node scripts/motions/bake.mjs --preview cmu:13_14 [--from 2 --to 6] [--out file.json]
//
// Raw sources are read from var/motions-src (see scripts/fetch_motions.sh).
// Output: {name, role, fps, frames, loop, bones[], q: base64 Int16 (frames x bones x xyzw, /32767),
//          hips: base64 Int16 (frames x xyz, /8192, in standing hip heights), stride?, source, license}
import { mkdirSync, readFileSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseAMC, parseASF, parseBVH, resample } from './mocap.mjs';
import { calibrate, makeLoop, retarget, smooth, VRM_BONES } from './retarget.mjs';
import THREE from './three.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const SRC = path.join(ROOT, 'var', 'motions-src');
const MANIFEST = path.join(ROOT, 'assets', 'motions', 'manifest.json');
const OUT = path.join(ROOT, 'web', 'motions');

const asfCache = new Map();
const motionCache = new Map();

/** Load "bandai:<name>" or "cmu:<subject>_<take>". */
export function loadSource(id) {
  if (motionCache.has(id)) return motionCache.get(id);
  const [kind, name] = id.split(':');
  let m;
  if (kind === 'bandai') {
    const file = path.join(SRC, 'bandai', 'raw', `${name}.bvh`);
    m = parseBVH(readFileSync(file, 'utf8'), { scale: 0.01 });
  } else if (kind === 'cmu') {
    const subject = name.split('_')[0];
    if (!asfCache.has(subject)) asfCache.set(subject, parseASF(readFileSync(path.join(SRC, 'cmu', `${subject}.asf`), 'utf8')));
    m = parseAMC(asfCache.get(subject), readFileSync(path.join(SRC, 'cmu', `${name}.amc`), 'utf8'), 120);
  } else throw new Error(`unknown source ${id}`);
  motionCache.set(id, m);
  return m;
}

const calCache = new Map();
function calibrationFor(id, manifest) {
  const [kind, name] = id.split(':');
  const key = kind === 'cmu' ? `cmu:${name.split('_')[0]}` : kind;
  if (calCache.has(key)) return calCache.get(key);
  let cal;
  if (kind === 'bandai') {
    const ref = manifest.calibration?.bandai ?? { file: 'bandai:dataset-1_bow_normal_001', frame: 0 };
    cal = calibrate(loadSource(ref.file), 'bandai', ref.frame);
  } else {
    // CMU: the ASF rest pose (T-pose with straight limbs) is the reference
    cal = calibrate(loadSource(id), 'cmu', -1);
  }
  calCache.set(key, cal);
  return cal;
}

/** Steady gait cycle: frames between two successive maxima of (left foot - right foot) along the travel direction. */
function findCycle(m, around) {
  const world = (f) => m.world(f);
  const L = m.idx(m.has('Foot_L') ? 'Foot_L' : 'lfoot');
  const R = m.idx(m.has('Foot_R') ? 'Foot_R' : 'rfoot');
  const P = m.idx(m.has('Hips') ? 'Hips' : 'root');
  const n = m.frames;
  const pos = [];
  for (let f = 0; f < n; f++) pos.push(world(f));
  const travel = pos[n - 1].p[P].clone().sub(pos[0].p[P]).setY(0).normalize();
  const sig = pos.map((w) => w.p[L].clone().sub(w.p[R]).dot(travel));
  const peaks = [];
  for (let f = 2; f < n - 2; f++) {
    if (sig[f] > sig[f - 1] && sig[f] >= sig[f + 1] && sig[f] > 0.1) peaks.push(f);
  }
  if (peaks.length < 2) throw new Error('no gait cycle found');
  const target = around ?? n / 2;
  let best = null;
  for (let i = 0; i + 1 < peaks.length; i++) {
    const mid = (peaks[i] + peaks[i + 1]) / 2;
    if (!best || Math.abs(mid - target) < Math.abs((best[0] + best[1]) / 2 - target)) best = [peaks[i], peaks[i + 1]];
  }
  const [a, b] = best;
  const dist = pos[b].p[P].clone().sub(pos[a].p[P]).setY(0).length();
  return { a, b, dist, yaw: Math.atan2(travel.x, travel.z) };
}

const b64 = (arr) => Buffer.from(arr.buffer, arr.byteOffset, arr.byteLength).toString('base64');

function encode(spec, clip, fps, extra = {}) {
  const n = clip.frames.length;
  const bones = VRM_BONES.filter((b) => !b.endsWith('Toes') && clip.frames.some((fr) => Math.abs(fr[b].w) < 0.99995));
  const q = new Int16Array(n * bones.length * 4);
  const prev = bones.map(() => null);
  for (let f = 0; f < n; f++) {
    bones.forEach((b, i) => {
      const r = clip.frames[f][b].clone().normalize();
      // keep the sign continuous so linear interpolation never takes the long way
      if (prev[i] && prev[i].dot(r) < 0) r.set(-r.x, -r.y, -r.z, -r.w);
      prev[i] = r;
      const o = (f * bones.length + i) * 4;
      q[o] = Math.round(r.x * 32767);
      q[o + 1] = Math.round(r.y * 32767);
      q[o + 2] = Math.round(r.z * 32767);
      q[o + 3] = Math.round(r.w * 32767);
    });
  }
  const h = new Int16Array(n * 3);
  clip.hips.forEach((v, f) => {
    h[f * 3] = Math.round(Math.max(-4, Math.min(4, v.x)) * 8192);
    h[f * 3 + 1] = Math.round(Math.max(-4, Math.min(4, v.y)) * 8192);
    h[f * 3 + 2] = Math.round(Math.max(-4, Math.min(4, v.z)) * 8192);
  });
  return {
    name: spec.name,
    role: spec.role ?? null,
    fps,
    frames: n,
    loop: !!spec.loop,
    ...extra,
    bones,
    q: b64(q),
    hips: b64(h),
    source: spec.file,
    license: spec.license ?? null,
  };
}

export function bakeClip(spec, manifest) {
  const fps = manifest.fps ?? 30;
  let m = loadSource(spec.file);
  const cal = calibrationFor(spec.file, manifest);
  m = resample(m, fps);
  const extra = {};
  let opts = { face: spec.face ?? 'first', root: spec.root ?? 'first', stand: spec.stand };
  if (spec.cycle) {
    const c = findCycle(m, spec.cycle === true ? undefined : spec.cycle * fps);
    m = m.slice(c.a, c.b + 1);
    opts = { face: c.yaw, root: 'strip', stand: spec.stand };
    extra.cycleFrames = c.b - c.a;
    extra.strideRaw = c.dist;
  } else if (!spec.segments) {
    const a = Math.max(0, Math.round((spec.from ?? 0) * fps));
    const b = Math.min(m.frames, spec.to != null ? Math.round(spec.to * fps) + 1 : m.frames);
    m = m.slice(a, b);
  }
  let clip;
  if (spec.segments) {
    // several time ranges joined with short cross-fades (e.g. cut the middle of a long wave)
    const parts = spec.segments.map(([a, b]) => m.slice(Math.round(a * fps), Math.min(m.frames, Math.round(b * fps) + 1)));
    clip = retarget(parts[0], cal, opts);
    for (const part of parts.slice(1)) clip = join(clip, retarget(part, cal, { ...opts, face: clip.yaw }), Math.round(0.3 * fps));
  } else clip = retarget(m, cal, opts);
  if (extra.strideRaw != null) {
    // stride in standing pelvis heights
    extra.stride = extra.strideRaw / clip.hipH;
    delete extra.strideRaw;
  }
  if (spec.smooth) clip = smooth(clip, spec.smooth);
  if (spec.mirror) clip = mirror(clip);
  // a loop's last frame is its closing frame: make it equal the first
  if (spec.loop) clip = makeLoop(clip);
  if (spec.speed && spec.speed !== 1) extra.speed = spec.speed;
  return encode(spec, clip, fps, extra);
}

/** Append clip b to a, cross-fading over `k` overlapping frames (b's hips shifted to continue a's). */
function join(a, b, k) {
  const na = a.frames.length;
  k = Math.min(k, na - 1, b.frames.length - 1);
  const shift = a.hips[na - k].clone().sub(b.hips[0]).setY(0);
  const bh = b.hips.map((h) => h.clone().add(shift));
  const frames = a.frames.slice(0, na - k);
  const hips = a.hips.slice(0, na - k);
  for (let i = 0; i < k; i++) {
    const t = (i + 1) / (k + 1);
    const w = t * t * (3 - 2 * t);
    const fa = a.frames[na - k + i];
    const fb = b.frames[i];
    const f = {};
    for (const bone of Object.keys(fa)) f[bone] = fa[bone].clone().slerp(fb[bone], w);
    frames.push(f);
    hips.push(a.hips[na - k + i].clone().lerp(bh[i], w));
  }
  return { ...a, frames: frames.concat(b.frames.slice(k)), hips: hips.concat(bh.slice(k)) };
}

/** Mirror left/right (for clips captured with the other hand). */
function mirror(clip) {
  const swap = (b) => (b.startsWith('left') ? 'right' + b.slice(4) : b.startsWith('right') ? 'left' + b.slice(5) : b);
  clip.frames = clip.frames.map((fr) => {
    const out = {};
    for (const [b, q] of Object.entries(fr)) out[swap(b)] = new THREE.Quaternion(q.x, -q.y, -q.z, q.w);
    return out;
  });
  clip.hips = clip.hips.map((h) => new THREE.Vector3(-h.x, h.y, h.z));
  return clip;
}

// ---- CLI ---------------------------------------------------------------------------

function main() {
  const args = process.argv.slice(2);
  const opt = (k) => {
    const i = args.indexOf(k);
    return i >= 0 ? args[i + 1] : undefined;
  };
  const manifest = JSON.parse(readFileSync(MANIFEST, 'utf8'));
  if (args.includes('--preview')) {
    const file = opt('--preview');
    const spec = {
      name: path.basename(file).replace(/[:]/g, '_'),
      file,
      from: opt('--from') != null ? +opt('--from') : undefined,
      to: opt('--to') != null ? +opt('--to') : undefined,
      face: opt('--face') ?? 'first',
      root: opt('--root') ?? (args.includes('--loop') ? 'mean' : 'first'),
      cycle: args.includes('--cycle') || undefined,
      loop: args.includes('--loop') || undefined,
      mirror: args.includes('--mirror') || undefined,
      smooth: opt('--smooth') != null ? +opt('--smooth') : undefined,
    };
    const out = opt('--out') ?? path.join(ROOT, 'var', 'motions-preview', `${spec.name.replace(/[^\w.-]/g, '_')}.json`);
    mkdirSync(path.dirname(out), { recursive: true });
    const clip = bakeClip(spec, manifest);
    writeFileSync(out, JSON.stringify(clip));
    console.log(`${out}: ${clip.frames} frames, ${clip.bones.length} bones${clip.stride ? `, stride ${clip.stride.toFixed(3)}` : ''}`);
    return;
  }
  const only = opt('--only')?.split(',');
  mkdirSync(OUT, { recursive: true });
  let total = 0;
  let missing = 0;
  for (const spec of manifest.clips) {
    if (only && !only.includes(spec.name)) continue;
    const srcLicense = manifest.sources[spec.file.split(':')[0]]?.license;
    try {
      const clip = bakeClip({ license: srcLicense, ...spec }, manifest);
      const text = JSON.stringify(clip);
      writeFileSync(path.join(OUT, `${spec.name}.json`), text + '\n');
      total += text.length;
      console.log(`${spec.name.padEnd(16)} ${String(clip.frames).padStart(4)} frames ${(text.length / 1024).toFixed(0).padStart(4)} KB  ${spec.file}`);
    } catch (err) {
      if (err.code === 'ENOENT') {
        missing++;
        console.warn(`${spec.name}: source missing (${spec.file}); run scripts/fetch_motions.sh`);
      } else throw err;
    }
  }
  console.log(`total ${(total / 1024).toFixed(0)} KB${missing ? `, ${missing} missing` : ''}`);
  if (!existsSync(OUT)) process.exit(1);
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
