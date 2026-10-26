import * as THREE from 'three';
import type { PresenceApi, XRContext, XRModule } from './types';

/** Facing cone (docs/design/XR.md §9): enter under 20 degrees after a 0.4 s dwell, leave beyond 28 degrees after 0.6 s. */
const ENTER_RAD = THREE.MathUtils.degToRad(20);
const EXIT_RAD = THREE.MathUtils.degToRad(28);
const ENTER_MS = 400;
const EXIT_MS = 600;
/** Only characters in the owner's area within this distance can be faced. */
const FACE_RANGE = 6;
/** Facing history kept for `addresseeFor` (hands-free lines), and how much of a line's time decides. */
const HISTORY_MS = 15_000;
const HISTORY_MAX = 128;
const DOMINANT = 0.5;
/** `presence` messages: on change (0.25 m, 15 degrees, facing, area), at most 4/s, keepalive every 5 s. */
const MOVE_M = 0.25;
const TURN_RAD = THREE.MathUtils.degToRad(15);
const MIN_GAP_MS = 250;
const KEEPALIVE_MS = 5000;
const POINT_GAP_MS = 500;
/** Characters glance back when faced this long within this distance, at most once per cooldown each. */
const GLANCE_AFTER_MS = 1000;
const GLANCE_RANGE = 4;
const GLANCE_SECONDS = 3;
const GLANCE_COOLDOWN_MS = 8000;

/** Centimetres for positions, hundredths of a radian for the heading. */
const round2 = (x: number) => Math.round(x * 100) / 100;
const angleDiff = (a: number, b: number) => Math.abs(Math.atan2(Math.sin(a - b), Math.cos(a - b)));

/**
 * The owner's presence while immersed (docs/design/XR.md §3, §5): which
 * character the head faces (cone, dwell, hysteresis), the `presence` pump,
 * `point` / `gesture` messages, the addressee of push-to-talk (pinch) and of
 * hands-free speech (the dominant facing while the line was spoken), and the
 * characters glancing back at the owner.
 */
export class Presence implements PresenceApi, XRModule {
  facing: string | null = null;
  /** Push-to-talk by pinch in progress: to whom (for the panel). */
  talkingTo: string | null = null;

  private active = false;
  private facingSince = 0;
  private pending: string | null = null;
  private pendingSince = 0;
  private exitSince = 0;
  /** Facing changes: times (performance.now()) and ids, oldest first. */
  private readonly histT: number[] = [];
  private readonly histId: (string | null)[] = [];
  private readonly glancedAt = new Map<string, number>();
  private ids: string[] = [];
  private version = -1;

  // pump state
  private sentAt = -Infinity;
  private sentArea = '';
  private sentFacing: string | null = null;
  private sentYaw = 0;
  private readonly sentPos = new THREE.Vector3();
  private forceSend = false;
  private lastPoint = -Infinity;

  private readonly head = new THREE.Vector3();
  private readonly fwd = new THREE.Vector3();
  private readonly to = new THREE.Vector3();

  constructor(private readonly ctx: XRContext) {
    // after a reconnect the server has forgotten the body: send it again (after the client's hello)
    ctx.feed.onConnection((s) => {
      if (s.kind === 'open' && this.active) queueMicrotask(() => (this.forceSend = true));
    });
  }

  // ---- PresenceApi ---------------------------------------------------------------

  pointAt(id: string): void {
    const t = performance.now();
    if (t - this.lastPoint < POINT_GAP_MS) return;
    this.lastPoint = t;
    this.ctx.send({ type: 'point', target: id });
  }

  beginTalk(agentId: string): void {
    this.talkingTo = agentId;
    this.ctx.media.talkTo(agentId);
  }

  endTalk(): void {
    if (this.talkingTo === null) return;
    this.talkingTo = null;
    this.ctx.media.endTalk();
  }

  gesture(kind: 'wave'): void {
    this.ctx.send({ type: 'gesture', kind, to: this.facing });
  }

  /**
   * The addressee of a hands-free line spoken from `startedAt` to `endedAt`
   * (performance.now() clock): the character faced for at least half of it.
   */
  addresseeFor(startedAt: number, endedAt: number): { to: string; by: 'facing' } | null {
    const t0 = Math.min(startedAt, endedAt);
    const t1 = Math.max(startedAt, endedAt);
    const span = t1 - t0;
    if (span <= 0) {
      const id = this.facingAt(t0);
      return id ? { to: id, by: 'facing' } : null;
    }
    let best: string | null = null;
    let bestMs = 0;
    // the facing segments overlapping [t0, t1]; few changes, so a quadratic tally is fine
    for (let i = 0; i < this.histT.length; i++) {
      const id = this.histId[i];
      if (!id) continue;
      const a = Math.max(t0, this.histT[i]);
      const b = Math.min(t1, i + 1 < this.histT.length ? this.histT[i + 1] : Infinity);
      if (b <= a) continue;
      let ms = b - a;
      for (let j = i + 1; j < this.histT.length; j++) {
        if (this.histId[j] !== id) continue;
        const aj = Math.max(t0, this.histT[j]);
        const bj = Math.min(t1, j + 1 < this.histT.length ? this.histT[j + 1] : Infinity);
        if (bj > aj) ms += bj - aj;
      }
      if (ms > bestMs) {
        best = id;
        bestMs = ms;
      }
    }
    return best && bestMs >= DOMINANT * span ? { to: best, by: 'facing' } : null;
  }

  // ---- XRModule ----------------------------------------------------------------------

  start(): void {
    this.active = true;
    this.forceSend = true;
    this.sentAt = -Infinity;
    this.facing = null;
    this.pending = null;
    this.exitSince = 0;
    this.histT.length = 0;
    this.histId.length = 0;
    this.record(performance.now(), null);
    const media = this.ctx.media;
    media.enterImmersive();
    media.setAddresseeProvider((a, b) => this.addresseeFor(a, b));
  }

  end(): void {
    this.active = false;
    this.endTalk();
    const media = this.ctx.media;
    media.setAddresseeProvider(null);
    media.releaseImmersive();
    this.facing = null;
    this.ctx.send({ type: 'presence', xr: false });
  }

  update(): void {
    // no head yet: the body the minds first hear of is where the owner was placed, not the rig's origin
    if (!this.active || !this.ctx.rig.posed) return;
    const t = performance.now();
    this.track(t);
    this.glance(t);
    this.pump(t);
  }

  // ---- facing --------------------------------------------------------------------------

  private track(t: number): void {
    const { rig, view } = this.ctx;
    if (view.agentsVersion !== this.version) {
      this.version = view.agentsVersion;
      this.ids = view.agentIds;
    }
    const head = rig.headPosition(this.head);
    const fwd = rig.headForward(this.fwd);
    const area = rig.area();
    const stage = view.stage;
    let best: string | null = null;
    let bestAngle = ENTER_RAD;
    let facingAngle = Infinity;
    for (const id of this.ids) {
      const av = view.avatarOf(id);
      if (!av) continue;
      if (stage.areaAt(av.position.x, av.position.z) !== area) continue;
      av.getHeadAnchor(this.to, -0.08).sub(head);
      const d = this.to.length();
      if (d > FACE_RANGE || d < 0.05) continue;
      const angle = Math.acos(THREE.MathUtils.clamp(this.to.dot(fwd) / d, -1, 1));
      if (id === this.facing) facingAngle = angle;
      if (angle < bestAngle) {
        best = id;
        bestAngle = angle;
      }
    }
    // keep the current one until she is clearly out of the cone for a while
    if (this.facing) {
      if (facingAngle > EXIT_RAD) {
        if (!this.exitSince) this.exitSince = t;
        if (t - this.exitSince >= EXIT_MS) this.setFacing(t, null);
      } else this.exitSince = 0;
    }
    // a new one after a dwell (also replacing the current one once that is outside the entry cone)
    if (best && best !== this.facing && (this.facing === null || facingAngle > ENTER_RAD)) {
      if (this.pending !== best) {
        this.pending = best;
        this.pendingSince = t;
      } else if (t - this.pendingSince >= ENTER_MS) {
        this.setFacing(t, best);
      }
    } else this.pending = null;
  }

  private setFacing(t: number, id: string | null): void {
    if (id === this.facing) return;
    this.facing = id;
    this.facingSince = t;
    this.exitSince = 0;
    this.pending = null;
    this.record(t, id);
  }

  private record(t: number, id: string | null): void {
    this.histT.push(t);
    this.histId.push(id);
    // keep one entry from before the window: it is the state at the window's start
    let drop = 0;
    while (drop + 1 < this.histT.length && this.histT[drop + 1] <= t - HISTORY_MS) drop++;
    drop = Math.max(drop, this.histT.length - HISTORY_MAX);
    if (drop > 0) {
      this.histT.splice(0, drop);
      this.histId.splice(0, drop);
    }
  }

  private facingAt(t: number): string | null {
    let id: string | null = null;
    for (let i = 0; i < this.histT.length && this.histT[i] <= t; i++) id = this.histId[i];
    return id;
  }

  /** Being looked at for a while, she looks back (client-side only: no message, no tokens). */
  private glance(t: number): void {
    const id = this.facing;
    if (!id || t - this.facingSince < GLANCE_AFTER_MS) return;
    if (t - (this.glancedAt.get(id) ?? -Infinity) < GLANCE_COOLDOWN_MS) return;
    const av = this.ctx.view.avatarOf(id);
    if (!av || av.getHeadAnchor(this.to, -0.08).distanceTo(this.head) > GLANCE_RANGE) return;
    // a refused glance (busy, asleep) is not retried every frame
    this.glancedAt.set(id, t);
    this.ctx.view.glanceAtViewer(id, GLANCE_SECONDS);
  }

  // ---- presence pump -------------------------------------------------------------------

  private pump(t: number): void {
    const since = t - this.sentAt;
    if (since < MIN_GAP_MS) return;
    const { rig } = this.ctx;
    const area = rig.area();
    const yaw = rig.headYaw();
    const changed =
      this.forceSend ||
      since >= KEEPALIVE_MS ||
      area !== this.sentArea ||
      this.facing !== this.sentFacing ||
      this.head.distanceTo(this.sentPos) > MOVE_M ||
      angleDiff(yaw, this.sentYaw) > TURN_RAD;
    if (!changed) return;
    const h = this.head;
    const sent = this.ctx.send({
      type: 'presence',
      xr: true,
      area,
      pos: [round2(h.x), round2(h.y), round2(h.z)],
      yaw: round2(yaw),
      facing: this.facing,
    });
    // not connected: try again on the next change or keepalive (and after the reconnect)
    this.sentAt = t;
    if (!sent) return;
    this.forceSend = false;
    this.sentArea = area;
    this.sentFacing = this.facing;
    this.sentYaw = yaw;
    this.sentPos.copy(h);
  }
}
