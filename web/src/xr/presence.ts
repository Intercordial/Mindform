import * as THREE from 'three';
import type { PlotId, Vec3 } from '../protocol';
import { FACING, FacingHistory, FacingTracker, PointGate, PosePump, type PoseSample } from './logic';
import type { PresenceApi, XRContext, XRModule } from './types';

/** Only characters in the owner's area of the focus plot within this distance can be faced. */
const FACE_RANGE = 6;
/** Characters glance back when faced this long within this distance, at most once per cooldown each. */
const GLANCE_AFTER_MS = 1000;
const GLANCE_RANGE = 4;
const GLANCE_SECONDS = 3;
const GLANCE_COOLDOWN_MS = 8000;

/**
 * The owner's presence while immersed (docs/design/XR.md §3, §5): which
 * character the head faces (cone, dwell, hysteresis; drawn, in the focus plot
 * and the owner's area), the `xr_pose` pump (the head in the focus plot's
 * local metres), `point` / `gesture` messages, the addressee of push-to-talk
 * (pinch) and of hands-free speech (the dominant facing while the line was
 * spoken), and the characters glancing back at the owner. Ids are the
 * browser's (AgentInfo.id: fingerprints online).
 */
export class Presence implements PresenceApi, XRModule {
  /** Push-to-talk by pinch in progress: to whom (for the panel). */
  talkingTo: string | null = null;

  private active = false;
  private readonly tracker = new FacingTracker();
  private readonly history = new FacingHistory();
  private readonly pump = new PosePump();
  private readonly glancedAt = new Map<string, number>();
  private ids: string[] = [];
  private version = -1;
  /** One `point` per tap: a quick repeat on the same object is dropped (a tap on another one is not). */
  private readonly points = new PointGate();

  private readonly head = new THREE.Vector3();
  private readonly fwd = new THREE.Vector3();
  private readonly to = new THREE.Vector3();
  private readonly local = new THREE.Vector3();
  private readonly sample: PoseSample = { plot: [0, 0], pos: [0, 0, 0], yaw: 0, facing: null };

  constructor(private readonly ctx: XRContext) {
    // after a reconnect the server has forgotten the body: send it again (after the client's hello)
    ctx.feed.onConnection((s) => {
      if (s.kind === 'open' && this.active) queueMicrotask(() => (this.pump.force = true));
    });
  }

  /** The character the owner's head faces now (after dwell and hysteresis), if any. */
  get facing(): string | null {
    return this.tracker.facing;
  }

  // ---- PresenceApi ---------------------------------------------------------------

  pointAt(plot: PlotId, target: string): void {
    if (!this.points.pass(performance.now(), `${plot[0]},${plot[1]}:${target}`)) return;
    this.ctx.send({ type: 'point', plot: [plot[0], plot[1]], target });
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
    return this.history.addresseeFor(startedAt, endedAt);
  }

  // ---- XRModule ----------------------------------------------------------------------

  start(): void {
    this.active = true;
    this.pump.reset();
    this.tracker.reset();
    this.history.clear();
    this.history.record(performance.now(), null);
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
    this.tracker.reset();
    this.ctx.send({ type: 'xr_pose', xr: false });
  }

  layoutChanged(): void {
    this.version = -1; // the characters are looked up afresh
  }

  update(): void {
    // no head yet: the body the minds first hear of is where the owner was placed, not the rig's origin
    if (!this.active || !this.ctx.rig.posed) return;
    const t = performance.now();
    this.track(t);
    this.glance(t);
    this.sendPose(t);
  }

  // ---- facing --------------------------------------------------------------------------

  private track(t: number): void {
    const { rig, view } = this.ctx;
    if (view.agentsVersion !== this.version) {
      this.version = view.agentsVersion;
      this.ids = view.agentIds;
    }
    const plot = view.focusView();
    const head = rig.headPosition(this.head);
    const fwd = rig.headForward(this.fwd);
    const area = rig.area();
    const current = this.tracker.facing;
    let best: string | null = null;
    let bestAngle: number = FACING.enterRad;
    let facingAngle = Infinity;
    for (const id of this.ids) {
      // drawn, in the focus plot, in the owner's area (where she is or is heading; else where she stands)
      if (!plot || view.agentPlot(id) !== plot.key || !view.agentShown(id)) continue;
      const av = view.avatarOf(id);
      if (!av) continue;
      const herArea = view.agentArea(id) ?? plot.areaAt(av.position.x, av.position.z);
      if (herArea !== area) continue;
      av.getHeadAnchor(this.to, -0.08).sub(head);
      const d = this.to.length();
      if (d > FACE_RANGE || d < 0.05) continue;
      const angle = Math.acos(THREE.MathUtils.clamp(this.to.dot(fwd) / d, -1, 1));
      if (id === current) facingAngle = angle;
      if (angle < bestAngle) {
        best = id;
        bestAngle = angle;
      }
    }
    if (this.tracker.step(t, best, facingAngle)) this.history.record(t, this.tracker.facing);
  }

  /** Being looked at for a while, she looks back (client-side only: no message, no tokens). */
  private glance(t: number): void {
    const id = this.tracker.facing;
    if (!id || t - this.tracker.since < GLANCE_AFTER_MS) return;
    if (t - (this.glancedAt.get(id) ?? -Infinity) < GLANCE_COOLDOWN_MS) return;
    const av = this.ctx.view.avatarOf(id);
    if (!av || av.getHeadAnchor(this.to, -0.08).distanceTo(this.head) > GLANCE_RANGE) return;
    // a refused glance (busy, asleep) is not retried every frame
    this.glancedAt.set(id, t);
    this.ctx.view.glanceAtViewer(id, GLANCE_SECONDS);
  }

  // ---- the pose pump -------------------------------------------------------------------

  /** `xr_pose`: the head in the focus plot (local metres, as the server's plot coordinates). */
  private sendPose(t: number): void {
    const plot = this.ctx.view.focusView();
    if (!plot) return;
    const s = this.sample;
    const p = plot.toLocal(this.head, this.local);
    s.plot = plot.id;
    (s.pos as Vec3)[0] = p.x;
    s.pos[1] = p.y;
    s.pos[2] = p.z;
    s.yaw = this.ctx.rig.headYaw();
    s.facing = this.tracker.facing;
    this.pump.tick(t, s, (msg) => this.ctx.send(msg));
  }
}
