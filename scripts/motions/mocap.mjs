// Motion-capture readers (BVH; Acclaim ASF/AMC) into one representation:
// a joint tree whose rest pose has identity world rotations, plus per-frame
// local rotations and (optional) local translations. Forward kinematics gives
// world rotations and positions of every joint.
import THREE from './three.mjs';

const { Quaternion, Vector3, Euler, MathUtils } = THREE;
const DEG = MathUtils.DEG2RAD;

/**
 * @typedef {{ name: string, parent: number, offset: InstanceType<typeof Vector3> }} Joint
 */

export class Motion {
  /**
   * @param {Joint[]} joints
   * @param {number} fps
   * @param {Quaternion[][]} rot  rot[frame][joint] local rotation
   * @param {(Vector3|null)[][]} pos  pos[frame][joint] local translation (null: use the rest offset)
   */
  constructor(joints, fps, rot, pos) {
    this.joints = joints;
    this.fps = fps;
    this.rot = rot;
    this.pos = pos;
    this.index = new Map(joints.map((j, i) => [j.name, i]));
  }

  get frames() {
    return this.rot.length;
  }

  has(name) {
    return this.index.has(name);
  }

  idx(name) {
    const i = this.index.get(name);
    if (i === undefined) throw new Error(`no joint ${name} (have ${[...this.index.keys()].join(', ')})`);
    return i;
  }

  /** World rotations and positions of all joints at frame f (rest pose when f < 0). */
  world(f) {
    const n = this.joints.length;
    const q = new Array(n);
    const p = new Array(n);
    for (let i = 0; i < n; i++) {
      const j = this.joints[i];
      const lq = f < 0 ? new Quaternion() : this.rot[f][i];
      const lp = f < 0 ? j.offset : (this.pos[f][i] ?? j.offset);
      if (j.parent < 0) {
        q[i] = lq.clone();
        p[i] = lp.clone();
      } else {
        q[i] = q[j.parent].clone().multiply(lq);
        p[i] = lp.clone().applyQuaternion(q[j.parent]).add(p[j.parent]);
      }
    }
    return { q, p };
  }

  /** A copy restricted to frames [a, b). */
  slice(a, b) {
    return new Motion(this.joints, this.fps, this.rot.slice(a, b), this.pos.slice(a, b));
  }
}

// ---- BVH ---------------------------------------------------------------------

export function parseBVH(text, { scale = 1 } = {}) {
  const tokens = text.split(/\s+/).filter(Boolean);
  let k = 0;
  const next = () => tokens[k++];
  const expect = (t) => {
    const got = next();
    if (got !== t) throw new Error(`BVH: expected ${t}, got ${got}`);
  };
  /** @type {(Joint & {channels: string[], end?: boolean})[]} */
  const joints = [];
  const readJoint = (parent) => {
    const name = next();
    expect('{');
    expect('OFFSET');
    const offset = new Vector3(+next(), +next(), +next()).multiplyScalar(scale);
    expect('CHANNELS');
    const nc = +next();
    const channels = [];
    for (let i = 0; i < nc; i++) channels.push(next());
    const idx = joints.length;
    joints.push({ name, parent, offset, channels });
    for (;;) {
      const t = next();
      if (t === '}') break;
      if (t === 'JOINT') readJoint(idx);
      else if (t === 'End') {
        expect('Site');
        expect('{');
        expect('OFFSET');
        const off = new Vector3(+next(), +next(), +next()).multiplyScalar(scale);
        expect('}');
        joints.push({ name: `${name}_end`, parent: idx, offset: off, channels: [], end: true });
      } else throw new Error(`BVH: unexpected ${t}`);
    }
  };
  expect('HIERARCHY');
  expect('ROOT');
  readJoint(-1);
  expect('MOTION');
  expect('Frames:');
  const frames = +next();
  expect('Frame');
  expect('Time:');
  const dt = +next();

  const rot = [];
  const pos = [];
  const axes = { Xrotation: new Vector3(1, 0, 0), Yrotation: new Vector3(0, 1, 0), Zrotation: new Vector3(0, 0, 1) };
  const tmp = new Quaternion();
  // Position channels: absolute local translation, or added to the offset (decided on frame 0).
  const additive = new Map();
  for (let f = 0; f < frames; f++) {
    const fr = [];
    const fp = [];
    for (const j of joints) {
      const q = new Quaternion();
      let p = null;
      for (const c of j.channels) {
        const v = +next();
        if (c.endsWith('rotation')) q.multiply(tmp.setFromAxisAngle(axes[c], v * DEG));
        else {
          p ??= new Vector3();
          if (c === 'Xposition') p.x = v * scale;
          else if (c === 'Yposition') p.y = v * scale;
          else if (c === 'Zposition') p.z = v * scale;
        }
      }
      if (p) {
        if (!additive.has(j.name)) {
          // offset-relative when the channel values are small compared to the offset
          additive.set(j.name, j.offset.length() > 1e-6 && p.length() < 0.5 * j.offset.length());
        }
        if (additive.get(j.name)) p.add(j.offset);
      }
      fr.push(q);
      fp.push(p);
    }
    rot.push(fr);
    pos.push(fp);
  }
  return new Motion(joints.map(({ name, parent, offset }) => ({ name, parent, offset })), Math.round(1 / dt), rot, pos);
}

// ---- Acclaim ASF/AMC (CMU) -----------------------------------------------------

/** Matrix (as quaternion) for Euler angles applied X, then Y, then Z about fixed axes (Acclaim "XYZ"). */
function acclaimEuler(x, y, z) {
  return new Quaternion().setFromEuler(new Euler(x * DEG, y * DEG, z * DEG, 'ZYX'));
}

export function parseASF(text) {
  const lines = text.split(/\r?\n/);
  let lengthUnit = 1;
  const bones = new Map();
  const order = [];
  const children = new Map();
  let section = '';
  let cur = null;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    if (line.startsWith(':')) {
      const [kw, ...rest] = line.split(/\s+/);
      section = kw;
      if (kw === ':name' || kw === ':version') section = '';
      void rest;
      continue;
    }
    const parts = line.split(/\s+/);
    if (section === ':units') {
      if (parts[0] === 'length') lengthUnit = +parts[1];
      if (parts[0] === 'angle' && parts[1] !== 'deg') throw new Error('ASF: only degrees supported');
    } else if (section === ':bonedata') {
      if (parts[0] === 'begin') cur = { name: '', dir: new Vector3(), length: 0, axis: new Quaternion(), dof: [] };
      else if (parts[0] === 'end') {
        bones.set(cur.name, cur);
        order.push(cur.name);
        cur = null;
      } else if (cur) {
        if (parts[0] === 'name') cur.name = parts[1];
        else if (parts[0] === 'direction') cur.dir.set(+parts[1], +parts[2], +parts[3]);
        else if (parts[0] === 'length') cur.length = +parts[1];
        else if (parts[0] === 'axis') {
          if (parts[4] !== 'XYZ') throw new Error(`ASF: axis order ${parts[4]}`);
          cur.axis = acclaimEuler(+parts[1], +parts[2], +parts[3]);
        } else if (parts[0] === 'dof') cur.dof = parts.slice(1);
      }
    } else if (section === ':hierarchy') {
      if (parts[0] === 'begin' || parts[0] === 'end') continue;
      children.set(parts[0], parts.slice(1));
    }
  }
  // inches: 1 unit = 1/lengthUnit inch
  const scale = (1 / lengthUnit) * 0.0254;
  return { bones, order, children, scale };
}

/** Build a Motion from a parsed ASF skeleton and the text of an AMC file. */
export function parseAMC(asf, text, fps = 120) {
  const { bones, children, scale } = asf;
  // joint per bone, located at the bone's start (= end of its parent bone)
  const joints = [{ name: 'root', parent: -1, offset: new Vector3() }];
  const boneOf = [null];
  const walk = (parentName, parentIdx) => {
    for (const c of children.get(parentName) ?? []) {
      const b = bones.get(c);
      const pb = bones.get(parentName);
      const offset = pb ? pb.dir.clone().multiplyScalar(pb.length * scale) : new Vector3();
      const idx = joints.length;
      joints.push({ name: c, parent: parentIdx, offset });
      boneOf.push(b);
      walk(c, idx);
      // a tip joint for leaf bones, so every bone has a direction
      if (!(children.get(c) ?? []).length) {
        joints.push({ name: `${c}_end`, parent: idx, offset: b.dir.clone().multiplyScalar(b.length * scale) });
        boneOf.push(null);
      }
    }
  };
  walk('root', 0);
  const index = new Map(joints.map((j, i) => [j.name, i]));
  const inv = boneOf.map((b) => (b ? b.axis.clone().invert() : null));

  const rot = [];
  const pos = [];
  let fr = null;
  let fp = null;
  const flush = () => {
    if (fr) {
      rot.push(fr);
      pos.push(fp);
    }
  };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith('#') || line.startsWith(':')) continue;
    const parts = line.split(/\s+/);
    if (parts.length === 1 && /^\d+$/.test(parts[0])) {
      flush();
      fr = joints.map(() => new Quaternion());
      fp = joints.map(() => null);
      continue;
    }
    if (!fr) continue;
    const name = parts[0];
    const vals = parts.slice(1).map(Number);
    if (name === 'root') {
      fp[0] = new Vector3(vals[0], vals[1], vals[2]).multiplyScalar(scale);
      fr[0] = acclaimEuler(vals[3], vals[4], vals[5]);
      continue;
    }
    const i = index.get(name);
    if (i === undefined) continue;
    const b = boneOf[i];
    const a = { rx: 0, ry: 0, rz: 0 };
    b.dof.forEach((d, k) => {
      if (d in a) a[d] = vals[k] ?? 0;
    });
    // local = C * M * C^-1 (rest pose: identity world rotations)
    fr[i] = b.axis.clone().multiply(acclaimEuler(a.rx, a.ry, a.rz)).multiply(inv[i]);
  }
  flush();
  return new Motion(joints, fps, rot, pos);
}

/** Resample to a new frame rate (slerp between neighbouring frames). */
export function resample(m, fps) {
  if (m.fps === fps) return m;
  const n = Math.max(2, Math.floor(((m.frames - 1) * fps) / m.fps) + 1);
  const rot = [];
  const pos = [];
  for (let f = 0; f < n; f++) {
    const t = (f * m.fps) / fps;
    const a = Math.min(m.frames - 1, Math.floor(t));
    const b = Math.min(m.frames - 1, a + 1);
    const u = t - a;
    rot.push(m.rot[a].map((q, i) => q.clone().slerp(m.rot[b][i], u)));
    pos.push(m.pos[a].map((p, i) => (p ? p.clone().lerp(m.pos[b][i] ?? p, u) : null)));
  }
  return new Motion(m.joints, fps, rot, pos);
}
