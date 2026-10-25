// Retarget a Motion onto the VRM normalized humanoid.
//
// In the VRM normalized rig every bone's rest rotation is the identity and the
// rest pose is a T-pose facing +Z with the character's left at +X. For each
// VRM bone we pick the mocap joint that drives it and compute its world
// rotation relative to that T-pose:
//
//   G(f) = A · W(f) · C,   C = W(ref)⁻¹ · A_ref⁻¹ · S⁻¹
//
// W = the joint's world rotation, A = yaw that turns the actor to face +Z,
// S = the swing that takes the bone's direction in a neutral reference pose to
// its T-pose direction (so an A-pose/arms-down reference maps onto the T-pose
// with the actor's own twist conventions). Local rotations follow from the
// canonical VRM hierarchy: q = G(parent)⁻¹ · G.
import THREE from './three.mjs';

const { Quaternion, Vector3 } = THREE;

export const VRM_PARENT = {
  hips: null,
  spine: 'hips',
  chest: 'spine',
  upperChest: 'chest',
  neck: 'upperChest',
  head: 'neck',
  leftShoulder: 'upperChest',
  leftUpperArm: 'leftShoulder',
  leftLowerArm: 'leftUpperArm',
  leftHand: 'leftLowerArm',
  rightShoulder: 'upperChest',
  rightUpperArm: 'rightShoulder',
  rightLowerArm: 'rightUpperArm',
  rightHand: 'rightLowerArm',
  leftUpperLeg: 'hips',
  leftLowerLeg: 'leftUpperLeg',
  leftFoot: 'leftLowerLeg',
  leftToes: 'leftFoot',
  rightUpperLeg: 'hips',
  rightLowerLeg: 'rightUpperLeg',
  rightFoot: 'rightLowerLeg',
  rightToes: 'rightFoot',
};
export const VRM_BONES = Object.keys(VRM_PARENT);

const UP = new Vector3(0, 1, 0);
const LEFT = new Vector3(1, 0, 0);
const RIGHT = new Vector3(-1, 0, 0);
const DOWN = new Vector3(0, -1, 0);

/** T-pose direction of each bone (VRM normalized space); 'foot' keeps the pitch and only fixes the heading. */
const TPOSE = {
  hips: UP,
  spine: UP,
  chest: UP,
  upperChest: UP,
  neck: UP,
  head: 'upright',
  leftShoulder: LEFT,
  leftUpperArm: LEFT,
  leftLowerArm: LEFT,
  leftHand: LEFT,
  rightShoulder: RIGHT,
  rightUpperArm: RIGHT,
  rightLowerArm: RIGHT,
  rightHand: RIGHT,
  leftUpperLeg: DOWN,
  leftLowerLeg: DOWN,
  leftFoot: 'foot',
  rightUpperLeg: DOWN,
  rightLowerLeg: DOWN,
  rightFoot: 'foot',
};

/**
 * Skeleton maps: VRM bone -> [driving joint, direction from joint A to joint B].
 * `hips` lists the left/right hip joints (for the facing) and the leg chain (for the hip height).
 */
export const SKELETONS = {
  bandai: {
    bones: {
      hips: ['Hips', 'Hips', 'Neck'],
      spine: ['Spine', 'Spine', 'Chest'],
      chest: ['Chest', 'Chest', 'Neck'],
      neck: ['Neck', 'Neck', 'Head'],
      head: ['Head', 'Neck', 'Head'],
      leftShoulder: ['Shoulder_L', 'Shoulder_L', 'UpperArm_L'],
      leftUpperArm: ['UpperArm_L', 'UpperArm_L', 'LowerArm_L'],
      leftLowerArm: ['LowerArm_L', 'LowerArm_L', 'Hand_L'],
      leftHand: ['Hand_L', 'LowerArm_L', 'Hand_L'],
      rightShoulder: ['Shoulder_R', 'Shoulder_R', 'UpperArm_R'],
      rightUpperArm: ['UpperArm_R', 'UpperArm_R', 'LowerArm_R'],
      rightLowerArm: ['LowerArm_R', 'LowerArm_R', 'Hand_R'],
      rightHand: ['Hand_R', 'LowerArm_R', 'Hand_R'],
      leftUpperLeg: ['UpperLeg_L', 'UpperLeg_L', 'LowerLeg_L'],
      leftLowerLeg: ['LowerLeg_L', 'LowerLeg_L', 'Foot_L'],
      leftFoot: ['Foot_L', 'Foot_L', 'Toes_L'],
      rightUpperLeg: ['UpperLeg_R', 'UpperLeg_R', 'LowerLeg_R'],
      rightLowerLeg: ['LowerLeg_R', 'LowerLeg_R', 'Foot_R'],
      rightFoot: ['Foot_R', 'Foot_R', 'Toes_R'],
    },
    hipL: 'UpperLeg_L',
    hipR: 'UpperLeg_R',
    pelvis: 'Hips',
    leg: ['UpperLeg_L', 'LowerLeg_L', 'Foot_L'],
    feet: ['Foot_L', 'Foot_R', 'Toes_L', 'Toes_R'],
  },
  cmu: {
    bones: {
      hips: ['root', 'root', 'lowerneck'],
      spine: ['lowerback', 'lowerback', 'upperback'],
      chest: ['upperback', 'upperback', 'thorax'],
      upperChest: ['thorax', 'thorax', 'lowerneck'],
      neck: ['lowerneck', 'lowerneck', 'head'],
      head: ['head', 'lowerneck', 'head'],
      leftShoulder: ['lclavicle', 'lclavicle', 'lhumerus'],
      leftUpperArm: ['lhumerus', 'lhumerus', 'lradius'],
      leftLowerArm: ['lradius', 'lradius', 'lwrist'],
      leftHand: ['lhand', 'lradius', 'lwrist'],
      rightShoulder: ['rclavicle', 'rclavicle', 'rhumerus'],
      rightUpperArm: ['rhumerus', 'rhumerus', 'rradius'],
      rightLowerArm: ['rradius', 'rradius', 'rwrist'],
      rightHand: ['rhand', 'rradius', 'rwrist'],
      leftUpperLeg: ['lfemur', 'lfemur', 'ltibia'],
      leftLowerLeg: ['ltibia', 'ltibia', 'lfoot'],
      leftFoot: ['lfoot', 'lfoot', 'ltoes'],
      rightUpperLeg: ['rfemur', 'rfemur', 'rtibia'],
      rightLowerLeg: ['rtibia', 'rtibia', 'rfoot'],
      rightFoot: ['rfoot', 'rfoot', 'rtoes'],
    },
    hipL: 'lfemur',
    hipR: 'rfemur',
    pelvis: 'root',
    leg: ['lfemur', 'ltibia', 'lfoot'],
    feet: ['lfoot', 'rfoot', 'ltoes', 'rtoes'],
  },
};

const yawOf = (v) => Math.atan2(v.x, v.z);
const yawQuat = (a) => new Quaternion().setFromAxisAngle(UP, a);

/** Facing yaw of the actor at a frame (forward = left x up). */
export function facing(world, m, sk) {
  const left = world.p[m.idx(sk.hipL)].clone().sub(world.p[m.idx(sk.hipR)]).setY(0).normalize();
  const fwd = new Vector3().crossVectors(left, UP);
  return yawOf(fwd);
}

/** Thigh + shin length, and the ankle height above the floor at a (standing) frame. */
export function legMeasure(m, sk, frame) {
  const w = m.world(frame);
  const [a, b, c] = sk.leg.map((n) => w.p[m.idx(n)]);
  const ankle = Math.min(...sk.feet.slice(0, 2).map((n) => w.p[m.idx(n)].y));
  const floor = Math.min(...sk.feet.map((n) => w.p[m.idx(n)].y)) - 0.02;
  return { limb: a.distanceTo(b) + b.distanceTo(c), ankle: Math.max(0.04, ankle - floor) };
}

/**
 * Per-joint constants C from a neutral standing reference frame (same skeleton
 * conventions as the clips it is applied to).
 */
export function calibrate(m, skName, refFrame) {
  const sk = SKELETONS[skName];
  const w = m.world(refFrame);
  const aRef = yawQuat(-facing(w, m, sk));
  const aRefInv = aRef.clone().invert();
  const C = {};
  for (const [bone, [joint, ja, jb]] of Object.entries(sk.bones)) {
    if (!m.has(joint)) continue;
    const e = w.p[m.idx(jb)].clone().sub(w.p[m.idx(ja)]).applyQuaternion(aRef).normalize();
    const t = TPOSE[bone];
    let s;
    if (t === 'upright') s = new Quaternion();
    else if (t === 'foot') {
      const target = new Vector3(0, e.y, Math.hypot(e.x, e.z)).normalize();
      s = new Quaternion().setFromUnitVectors(e, target);
    } else s = new Quaternion().setFromUnitVectors(e, t);
    // C = W(ref)^-1 * A_ref^-1 * S^-1
    C[bone] = w.q[m.idx(joint)].clone().invert().multiply(aRefInv).multiply(s.invert());
  }
  const { limb, ankle } = legMeasure(m, sk, refFrame);
  return { skeleton: skName, C, limb, ankle, hipHeight: limb + ankle };
}

/** Split forearm roll: move half of the hand's twist (about the forearm axis) into the lower arm. */
function splitTwist(G, side) {
  const la = `${side}LowerArm`;
  const hd = `${side}Hand`;
  if (!G[la] || !G[hd]) return;
  const local = G[la].clone().invert().multiply(G[hd]);
  const axis = side === 'left' ? LEFT : RIGHT;
  const d = local.x * axis.x + local.y * axis.y + local.z * axis.z;
  const twist = new Quaternion(axis.x * d, axis.y * d, axis.z * d, local.w);
  if (twist.lengthSq() < 1e-9) return;
  twist.normalize();
  const half = new Quaternion().slerp(twist, 0.5);
  G[la].multiply(half);
}

/**
 * Retarget frames of `m` with a calibration. Returns per-frame local rotations
 * for the canonical VRM hierarchy and hips positions (in hip heights) relative
 * to a neutral stance under the clip origin.
 *
 * opts.face: 'first' | 'mean' | number (yaw in radians to subtract)
 * opts.root: 'first' | 'mean' | 'strip' (horizontal hips handling)
 */
export function retarget(m, cal, opts = {}) {
  const sk = SKELETONS[cal.skeleton];
  const n = m.frames;
  const worlds = [];
  for (let f = 0; f < n; f++) worlds.push(m.world(f));

  // clip yaw: subtract the facing so the clip faces +Z
  let yaw;
  if (typeof opts.face === 'number') yaw = opts.face;
  else if (opts.face === 'mean') {
    let sx = 0;
    let sz = 0;
    for (const w of worlds) {
      const a = facing(w, m, sk);
      sx += Math.sin(a);
      sz += Math.cos(a);
    }
    yaw = Math.atan2(sx, sz);
  } else yaw = facing(worlds[0], m, sk);
  const A = yawQuat(-yaw);

  // Hips height: relative to this clip's standing height (90th percentile of the pelvis height,
  // or opts.stand), in units of the standing pelvis height (legs + ankle + pelvis above the hip joints).
  const P = m.idx(sk.pelvis);
  const w0 = worlds[0];
  const pelvisAbove = w0.p[P].y - (w0.p[m.idx(sk.hipL)].y + w0.p[m.idx(sk.hipR)].y) / 2;
  const { limb } = legMeasure(m, sk, 0);
  const hipH = limb * 1.08 + Math.max(0, pelvisAbove);
  const heights = worlds.map((w) => w.p[P].y).sort((a, b) => a - b);
  const stand = opts.stand ?? heights[Math.min(heights.length - 1, Math.floor(heights.length * 0.9))];

  const frames = [];
  const hips = [];
  for (let f = 0; f < n; f++) {
    const w = worlds[f];
    const G = {};
    for (const [bone, [joint]] of Object.entries(sk.bones)) {
      if (!cal.C[bone] || !m.has(joint)) continue;
      G[bone] = A.clone().multiply(w.q[m.idx(joint)]).multiply(cal.C[bone]);
    }
    splitTwist(G, 'left');
    splitTwist(G, 'right');
    // unmapped bones follow their parent (identity local)
    for (const b of VRM_BONES) {
      if (!G[b]) {
        const p = VRM_PARENT[b];
        G[b] = p ? G[p].clone() : new Quaternion();
      }
    }
    const local = {};
    for (const b of VRM_BONES) {
      const p = VRM_PARENT[b];
      local[b] = p ? G[p].clone().invert().multiply(G[b]) : G[b].clone();
    }
    frames.push(local);
    const hp = w.p[m.idx(sk.pelvis)].clone().applyQuaternion(A);
    hips.push(new Vector3(hp.x / hipH, (w.p[P].y - stand) / hipH, hp.z / hipH));
  }

  // horizontal hips: relative to the first frame, the mean, or with the travel removed
  const root = opts.root ?? 'first';
  if (root === 'first') {
    const o = hips[0].clone();
    for (const h of hips) {
      h.x -= o.x;
      h.z -= o.z;
    }
  } else {
    // least-squares line through x(t), z(t); 'mean' keeps the slope
    let st = 0;
    let stt = 0;
    let sx = 0;
    let sz = 0;
    let stx = 0;
    let stz = 0;
    hips.forEach((h, t) => {
      st += t;
      stt += t * t;
      sx += h.x;
      sz += h.z;
      stx += t * h.x;
      stz += t * h.z;
    });
    const den = n * stt - st * st || 1;
    const bx = root === 'strip' ? (n * stx - st * sx) / den : 0;
    const bz = root === 'strip' ? (n * stz - st * sz) / den : 0;
    const ax = (sx - bx * st) / n;
    const az = (sz - bz * st) / n;
    hips.forEach((h, t) => {
      h.x -= ax + bx * t;
      h.z -= az + bz * t;
    });
  }
  return { frames, hips, yaw, hipH };
}

/** Distribute the end-to-start mismatch over the clip so it loops seamlessly (appends the closing frame). */
export function makeLoop(clip) {
  const { frames, hips } = clip;
  const n = frames.length;
  const first = frames[0];
  const last = frames[n - 1];
  for (const b of VRM_BONES) {
    // delta such that delta * last = first
    const delta = first[b].clone().multiply(last[b].clone().invert());
    for (let f = 0; f < n; f++) {
      const k = f / (n - 1);
      const d = new Quaternion().slerp(delta, k);
      frames[f][b] = d.multiply(frames[f][b]).normalize();
    }
  }
  const dh = hips[0].clone().sub(hips[n - 1]);
  hips.forEach((h, f) => h.addScaledVector(dh, f / (n - 1)));
  return clip;
}

/** Box-filter rotations over 2*radius+1 frames (removes capture jitter). */
export function smooth(clip, radius = 1) {
  if (radius <= 0) return clip;
  const { frames, hips } = clip;
  const n = frames.length;
  const out = frames.map((fr) => ({ ...fr }));
  for (let f = 0; f < n; f++) {
    for (const b of VRM_BONES) {
      const acc = new Quaternion(0, 0, 0, 0);
      const ref = frames[f][b];
      for (let k = -radius; k <= radius; k++) {
        const q = frames[Math.min(n - 1, Math.max(0, f + k))][b];
        const s = q.x * ref.x + q.y * ref.y + q.z * ref.z + q.w * ref.w < 0 ? -1 : 1;
        acc.x += s * q.x;
        acc.y += s * q.y;
        acc.z += s * q.z;
        acc.w += s * q.w;
      }
      out[f][b] = acc.normalize();
    }
  }
  clip.frames = out;
  clip.hips = hips;
  return clip;
}
