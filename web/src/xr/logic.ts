import type { PlotId, Vec3, XRPoseMsg } from '../protocol';

/**
 * The XR mode's decisions that need no scene: facing with dwell and
 * hysteresis, the facing history that picks a hands-free line's addressee,
 * the `xr_pose` pump, and the wave detector. No three.js runtime import, so
 * Node can test them (web/test/xr-logic.test.ts). Times are milliseconds on
 * one clock (performance.now() in the page).
 */

const DEG = Math.PI / 180;

/** Facing cone (docs/design/XR.md §9): enter under 20 degrees after a 0.4 s dwell, leave beyond 28 degrees after 0.6 s. */
export const FACING = { enterRad: 20 * DEG, exitRad: 28 * DEG, enterMs: 400, exitMs: 600 } as const;

/**
 * Which character the owner's head faces. Each frame the caller passes the
 * candidate nearest the line of sight inside the entry cone (or null) and
 * the angle to the one faced now (Infinity when she is out of reach): a new
 * one is faced after `enterMs` of dwell (replacing the current one only once
 * that is outside the entry cone), the current one is let go after `exitMs`
 * beyond the exit cone.
 */
export class FacingTracker {
  facing: string | null = null;
  /** When the current facing began. */
  since = 0;
  private pending: string | null = null;
  private pendingSince = 0;
  private exitSince = 0;

  reset(): void {
    this.facing = null;
    this.pending = null;
    this.exitSince = 0;
  }

  /** One frame; returns true when `facing` changed. */
  step(t: number, best: string | null, facingAngle: number): boolean {
    const before = this.facing;
    // keep the current one until she is clearly out of the cone for a while
    if (this.facing) {
      if (facingAngle > FACING.exitRad) {
        if (!this.exitSince) this.exitSince = t;
        if (t - this.exitSince >= FACING.exitMs) this.set(t, null);
      } else this.exitSince = 0;
    }
    // a new one after a dwell (also replacing the current one once that is outside the entry cone)
    if (best && best !== this.facing && (this.facing === null || facingAngle > FACING.enterRad)) {
      if (this.pending !== best) {
        this.pending = best;
        this.pendingSince = t;
      } else if (t - this.pendingSince >= FACING.enterMs) {
        this.set(t, best);
      }
    } else this.pending = null;
    return this.facing !== before;
  }

  private set(t: number, id: string | null): void {
    if (id === this.facing) return;
    this.facing = id;
    this.since = t;
    this.exitSince = 0;
    this.pending = null;
  }
}

/** Facing history kept for `addresseeFor`, and how much of a line's time decides. */
const HISTORY_MS = 15_000;
const HISTORY_MAX = 128;
const DOMINANT = 0.5;

/** The facing changes of the last seconds: whom a hands-free line was said to. */
export class FacingHistory {
  /** Change times and ids, oldest first. */
  private readonly ts: number[] = [];
  private readonly ids: (string | null)[] = [];

  clear(): void {
    this.ts.length = 0;
    this.ids.length = 0;
  }

  record(t: number, id: string | null): void {
    this.ts.push(t);
    this.ids.push(id);
    // keep one entry from before the window: it is the state at the window's start
    let drop = 0;
    while (drop + 1 < this.ts.length && this.ts[drop + 1] <= t - HISTORY_MS) drop++;
    drop = Math.max(drop, this.ts.length - HISTORY_MAX);
    if (drop > 0) {
      this.ts.splice(0, drop);
      this.ids.splice(0, drop);
    }
  }

  /** Whom the head faced at `t`. */
  at(t: number): string | null {
    let id: string | null = null;
    for (let i = 0; i < this.ts.length && this.ts[i] <= t; i++) id = this.ids[i];
    return id;
  }

  /** The addressee of a line spoken from `startedAt` to `endedAt`: the character faced for at least half of it. */
  addresseeFor(startedAt: number, endedAt: number): { to: string; by: 'facing' } | null {
    const t0 = Math.min(startedAt, endedAt);
    const t1 = Math.max(startedAt, endedAt);
    const span = t1 - t0;
    if (span <= 0) {
      const id = this.at(t0);
      return id ? { to: id, by: 'facing' } : null;
    }
    const total = new Map<string, number>();
    for (let i = 0; i < this.ts.length; i++) {
      const id = this.ids[i];
      if (!id) continue;
      const a = Math.max(t0, this.ts[i]);
      const b = Math.min(t1, i + 1 < this.ts.length ? this.ts[i + 1] : Infinity);
      if (b > a) total.set(id, (total.get(id) ?? 0) + (b - a));
    }
    let best: string | null = null;
    let bestMs = 0;
    for (const [id, ms] of total) {
      if (ms > bestMs) {
        best = id;
        bestMs = ms;
      }
    }
    return best && bestMs >= DOMINANT * span ? { to: best, by: 'facing' } : null;
  }
}

/**
 * Whether a hands-free phrase spoken from `startedAt` to `endedAt` overlapped
 * a pinch held from `since` until `releasedAt` (null: still held): only then
 * is it for the pinched character. A phrase begun after the release, or over
 * before the pinch began, is not (it goes to the faced one).
 */
export function overlapsHold(startedAt: number, endedAt: number, since: number, releasedAt: number | null): boolean {
  return startedAt <= (releasedAt ?? Infinity) && endedAt >= since;
}

/** A tap on the same target again within this time sends no second `point`. */
export const POINT_GAP_MS = 500;

/** Lets one `point` per tap through: a quick repeat on the same target is dropped, another target is not. */
export class PointGate {
  private target = '';
  private at = -Infinity;

  /** Whether a point at `target` (plot and id) at `t` goes out. */
  pass(t: number, target: string): boolean {
    if (target === this.target && t - this.at < POINT_GAP_MS) return false;
    this.target = target;
    this.at = t;
    return true;
  }
}

/**
 * The notebook's recent talk after a snapshot (a (re)connect), as the 2D
 * transcript merges one (Chat.mergeHistory): aligned on the last lines shown
 * (by key, up to four in a row), the snapshot's lines after them are new (said
 * while disconnected) and come after the shown ones; its unseen lines before
 * them are older and come before. With nothing keyed shown yet the snapshot is
 * all older; with nothing to align on it is all newer (a long gap). The last
 * `keep` lines stay.
 */
export function mergeRecent<T extends { key?: string }>(shown: readonly T[], snapshot: readonly T[], keep: number): T[] {
  const keys = shown.map((e) => e.key).filter((k): k is string => !!k);
  const have = new Set(keys);
  const unseen = (e: T) => !e.key || !have.has(e.key);
  let start = keys.length ? -1 : snapshot.length;
  for (let j = snapshot.length; j > 0 && start < 0; j--) {
    const need = Math.min(j, keys.length, 4);
    let n = 0;
    while (n < need && snapshot[j - 1 - n].key === keys[keys.length - 1 - n]) n++;
    if (n === need) start = j;
  }
  if (start < 0) start = 0;
  const merged = [...snapshot.slice(0, start).filter(unseen), ...shown, ...snapshot.slice(start).filter(unseen)];
  return merged.slice(Math.max(0, merged.length - keep));
}

/** `xr_pose` messages: on change (0.25 m, 15 degrees, facing, plot), at most 4/s, a keepalive every 5 s. */
export const POSE = { moveM: 0.25, turnRad: 15 * DEG, minGapMs: 250, keepaliveMs: 5000 } as const;

/** Centimetres for positions, hundredths of a radian for the heading. */
export const round2 = (x: number): number => Math.round(x * 100) / 100;
export const angleDiff = (a: number, b: number): number => Math.abs(Math.atan2(Math.sin(a - b), Math.cos(a - b)));

/** One sample of the owner's head: its plot, its position there (local metres), heading and facing. */
export interface PoseSample {
  plot: PlotId;
  pos: Vec3;
  yaw: number;
  facing: string | null;
}

/** Decides when the owner's pose goes to the server, and what it says. */
export class PosePump {
  private sentAt = -Infinity;
  private sent: PoseSample | null = null;
  /** Send at the next tick whatever changed (a session start, a reconnect). */
  force = true;

  reset(): void {
    this.sentAt = -Infinity;
    this.sent = null;
    this.force = true;
  }

  /**
   * One frame: the message sent now (null: nothing due). A message that
   * could not go out (`send` false: not connected) is tried again on the
   * next change or keepalive, and after a reconnect (`force`).
   */
  tick(t: number, s: PoseSample, send: (msg: XRPoseMsg) => boolean): XRPoseMsg | null {
    const since = t - this.sentAt;
    if (since < POSE.minGapMs) return null;
    const last = this.sent;
    const changed =
      this.force ||
      !last ||
      since >= POSE.keepaliveMs ||
      last.plot[0] !== s.plot[0] ||
      last.plot[1] !== s.plot[1] ||
      last.facing !== s.facing ||
      Math.hypot(s.pos[0] - last.pos[0], s.pos[1] - last.pos[1], s.pos[2] - last.pos[2]) > POSE.moveM ||
      angleDiff(s.yaw, last.yaw) > POSE.turnRad;
    if (!changed) return null;
    const msg: XRPoseMsg = {
      type: 'xr_pose',
      plot: [s.plot[0], s.plot[1]],
      xr: true,
      pos: [round2(s.pos[0]), round2(s.pos[1]), round2(s.pos[2])],
      yaw: round2(s.yaw),
      facing: s.facing,
    };
    this.sentAt = t;
    if (!send(msg)) return msg;
    this.force = false;
    this.sent = { plot: [s.plot[0], s.plot[1]], pos: [s.pos[0], s.pos[1], s.pos[2]], yaw: s.yaw, facing: s.facing };
    return msg;
  }
}

// ---- waving (hand tracking, `?hands=1`) ------------------------------------------------

/** Direction reversals needed, within this window, each swing at least this wide. */
const REVERSALS = 3;
const WINDOW_MS = 1500;
const AMPLITUDE = 0.08;
/** Movement smaller than this does not count as turning back (tracking jitter). */
const DEADBAND = 0.025;

/** Lateral swing tracker for one hand (positions along the head's right axis, metres). */
export class WaveTracker {
  private dir = 0;
  /** The furthest point of the current swing, and the turning point before it. */
  private extreme = 0;
  private lastTurn = 0;
  private readonly turns: number[] = [];
  private started = false;

  reset(): void {
    this.started = false;
    this.dir = 0;
    this.turns.length = 0;
  }

  /** Feed one lateral position; true when the last swings make a wave. */
  push(x: number, t: number): boolean {
    if (!this.started) {
      this.started = true;
      this.extreme = this.lastTurn = x;
      return false;
    }
    const d = x - this.extreme;
    if (this.dir === 0) {
      if (Math.abs(d) > DEADBAND) {
        this.dir = Math.sign(d);
        this.extreme = x;
      }
    } else if (d * this.dir > 0) {
      this.extreme = x; // still going the same way
    } else if (-d * this.dir > DEADBAND) {
      // turned back: count it if the swing that just ended was wide enough
      if (Math.abs(this.extreme - this.lastTurn) > AMPLITUDE) this.turns.push(t);
      this.lastTurn = this.extreme;
      this.extreme = x;
      this.dir = -this.dir;
    }
    while (this.turns.length && t - this.turns[0] > WINDOW_MS) this.turns.shift();
    return this.turns.length >= REVERSALS;
  }
}
