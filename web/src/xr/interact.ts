import * as THREE from 'three';
import type { PlotId } from '../protocol';
import type { PickShape } from '../world/pick';
import type { XRInput } from './input';
import type { Picker } from './pick';
import type { HitKind, XRContext, XRModule, XRPointerEvent, XRSurface } from './types';

/** A select held at least this long on a character is push-to-talk; shorter is a tap (point). */
const HOLD_MS = 300;
/** Object highlight pulse length (seconds). */
const PULSE = 1.2;

const TEAL = new THREE.Color('#39c5bb');
const RED = new THREE.Color('#e0697a');

/** What one held select is doing. */
interface Hold {
  pointerId: number;
  kind: HitKind;
  id: string | null;
  /** Object holds: the element's plot. */
  plot: PlotId | null;
  startedAt: number;
  /** UI: the pressed surface and the last uv on it. */
  surface: XRSurface | null;
  readonly uv: THREE.Vector2;
  talking: boolean;
  /** Floor: the last walkable target of this hold. */
  hasTarget: boolean;
  readonly target: THREE.Vector3;
  marker: THREE.Mesh | null;
}

interface Pulse {
  group: THREE.Group;
  mats: THREE.MeshBasicMaterial[];
  t: number;
}

/**
 * What a select means (docs/design/XR.md §3), per pointer: on UI it is passed
 * to the surface; on a character a tap points at her and a hold of 300 ms
 * while still on her is push-to-talk to her (a soft ring at her feet); on an
 * object the release points at it and its pick shape pulses; on the floor a
 * ring shows the target (teal walkable, red not) and the release teleports
 * there (or to the last walkable target of the hold). One teleport per hold;
 * a hold that overlaps another's teleport does not teleport.
 */
export class Interact implements XRModule {
  private readonly holds = new Map<number, Hold>();
  private readonly free: Hold[] = [];
  private readonly markers: THREE.Mesh[] = [];
  private readonly root = new THREE.Group();
  private readonly talkRing: THREE.Mesh;
  private talkAgent: string | null = null;
  /** The pointer whose hold is the push-to-talk now (a second hand's pinch takes it over). */
  private talkPointer: number | null = null;
  private readonly pulses = new Map<string, Pulse>();
  /** The same pulses as a list (iterated every frame). */
  private readonly pulseList: Pulse[] = [];
  private lastTeleport = -Infinity;
  private time = 0;
  private readonly tmp = new THREE.Vector3();

  constructor(
    private readonly ctx: XRContext,
    input: XRInput,
    _picker: Picker,
  ) {
    this.root.name = 'xr-interact';
    const ringMat = new THREE.MeshBasicMaterial({ color: TEAL, transparent: true, opacity: 0.55, depthWrite: false, side: THREE.DoubleSide });
    this.talkRing = new THREE.Mesh(new THREE.RingGeometry(0.34, 0.44, 48).rotateX(-Math.PI / 2), ringMat);
    this.talkRing.name = 'xr-talk-ring';
    this.talkRing.visible = false;
    this.talkRing.renderOrder = 5;
    this.root.add(this.talkRing);
    input.onPointer((e) => this.onPointer(e));
  }

  start(): void {
    this.ctx.scene.add(this.root);
  }

  end(): void {
    for (const h of [...this.holds.values()]) this.release(h);
    this.stopTalk();
    for (const p of this.pulseList) p.group.visible = false;
    this.root.removeFromParent();
  }

  layoutChanged(): void {
    // pulses are built from the old plot's shapes
    for (const p of this.pulseList) {
      p.group.removeFromParent();
      p.group.traverse((o) => (o as THREE.Mesh).geometry?.dispose());
      for (const m of p.mats) m.dispose();
    }
    this.pulses.clear();
    this.pulseList.length = 0;
  }

  update(dt: number): void {
    this.time += dt;
    // the talk ring follows her feet and breathes
    if (this.talkAgent) {
      const av = this.ctx.view.avatarOf(this.talkAgent);
      if (av) {
        av.root.getWorldPosition(this.tmp);
        this.talkRing.position.set(this.tmp.x, this.ctx.view.floorY(this.tmp.x, this.tmp.z) + 0.02, this.tmp.z);
      }
      (this.talkRing.material as THREE.MeshBasicMaterial).opacity = 0.4 + 0.2 * Math.sin(this.time * 4);
    }
    for (let i = 0; i < this.pulseList.length; i++) {
      const p = this.pulseList[i];
      if (!p.group.visible) continue;
      p.t += dt;
      const k = p.t / PULSE;
      if (k >= 1) {
        p.group.visible = false;
        continue;
      }
      const a = 0.32 * Math.sin(Math.PI * k);
      for (const m of p.mats) m.opacity = a;
    }
  }

  private onPointer(e: XRPointerEvent): void {
    switch (e.phase) {
      case 'start':
        this.begin(e);
        break;
      case 'move':
        this.move(e);
        break;
      case 'end':
        this.finish(e);
        break;
      case 'cancel': {
        const h = this.holds.get(e.pointerId);
        if (!h) return;
        if (h.surface) h.surface.pointer(h.uv, 'cancel');
        if (h.talking) this.stopTalk(h.pointerId);
        this.release(h);
        break;
      }
    }
  }

  private begin(e: XRPointerEvent): void {
    const hit = e.startHit;
    const h =
      this.free.pop() ??
      { pointerId: 0, kind: 'none', id: null, plot: null, startedAt: 0, surface: null, uv: new THREE.Vector2(), talking: false, hasTarget: false, target: new THREE.Vector3(), marker: null };
    h.pointerId = e.pointerId;
    h.kind = hit.kind;
    h.id = hit.id;
    // an element: its plot; a character: the plot she is in (the focus plot)
    h.plot = hit.plot ?? (hit.kind === 'agent' ? this.ctx.view.focus : null);
    h.startedAt = performance.now();
    h.surface = null;
    h.talking = false;
    h.hasTarget = false;
    this.holds.set(e.pointerId, h);
    if (hit.kind === 'ui' && hit.surface && hit.uv) {
      h.surface = hit.surface;
      h.uv.copy(hit.uv);
      hit.surface.pointer(hit.uv, 'start');
    } else if (hit.kind === 'floor') {
      this.aimFloor(h, e);
    }
  }

  private move(e: XRPointerEvent): void {
    const h = this.holds.get(e.pointerId);
    if (!h) return;
    const hit = e.hit;
    if (h.kind === 'ui') {
      if (h.surface && hit.surface === h.surface && hit.uv) {
        h.uv.copy(hit.uv);
        h.surface.pointer(hit.uv, 'move');
      }
    } else if (h.kind === 'agent') {
      if (!h.talking && e.holdMs >= HOLD_MS && hit.kind === 'agent' && hit.id === h.id && h.id) {
        h.talking = true;
        this.startTalk(h.id, h.pointerId);
      }
    } else if (h.kind === 'floor') {
      this.aimFloor(h, e);
    }
  }

  private finish(e: XRPointerEvent): void {
    const h = this.holds.get(e.pointerId);
    if (!h) return;
    const hit = e.hit;
    switch (h.kind) {
      case 'ui':
        if (h.surface) {
          if (hit.surface === h.surface && hit.uv) h.surface.pointer(hit.uv, 'end');
          else h.surface.pointer(h.uv, 'cancel');
        }
        break;
      case 'agent':
        if (h.talking) this.stopTalk(h.pointerId);
        else if (e.holdMs < HOLD_MS && h.id && h.plot) this.ctx.presence.pointAt(h.plot, h.id);
        break;
      case 'object':
        if (h.id && h.plot) {
          this.ctx.presence.pointAt(h.plot, h.id);
          this.pulse(h.id, e.startHit.point);
        }
        break;
      case 'floor': {
        this.aimFloor(h, e);
        // one teleport per hold, and none for a hold that overlapped another's teleport
        if (h.hasTarget && this.lastTeleport < h.startedAt) {
          this.lastTeleport = performance.now();
          this.ctx.rig.teleport(h.target.x, h.target.z);
        }
        break;
      }
      default:
        break;
    }
    this.release(h);
  }

  /** Floor holds: the marker follows the ray; remember the last walkable target. */
  private aimFloor(h: Hold, e: XRPointerEvent): void {
    const hit = e.hit;
    const m = (h.marker ??= this.marker());
    if (hit.kind !== 'floor' || !hit.point) {
      m.visible = h.hasTarget;
      if (h.hasTarget) this.paintMarker(m, h.target, true);
      return;
    }
    if (hit.walkable) {
      h.hasTarget = true;
      h.target.copy(hit.point);
    }
    m.visible = true;
    this.paintMarker(m, hit.point, !!hit.walkable);
  }

  private paintMarker(m: THREE.Mesh, at: THREE.Vector3, ok: boolean): void {
    m.position.set(at.x, at.y + 0.015, at.z);
    (m.material as THREE.MeshBasicMaterial).color.copy(ok ? TEAL : RED);
    m.scale.setScalar(1 + 0.06 * Math.sin(this.time * 6));
  }

  private marker(): THREE.Mesh {
    const m =
      this.markers.pop() ??
      new THREE.Mesh(
        new THREE.RingGeometry(0.15, 0.22, 40).rotateX(-Math.PI / 2),
        // drawn over the grass (the walking surface and the terrain mesh differ by a few cm)
        new THREE.MeshBasicMaterial({ color: TEAL, transparent: true, opacity: 0.85, depthTest: false, depthWrite: false, side: THREE.DoubleSide }),
      );
    m.name = 'xr-teleport-target';
    m.renderOrder = 998;
    m.visible = false;
    this.root.add(m);
    return m;
  }

  private release(h: Hold): void {
    if (h.marker) {
      h.marker.visible = false;
      this.markers.push(h.marker);
      h.marker = null;
    }
    h.surface = null;
    this.holds.delete(h.pointerId);
    this.free.push(h);
  }

  private startTalk(agentId: string, pointerId: number): void {
    if (this.talkAgent) this.ctx.presence.endTalk();
    this.talkAgent = agentId;
    this.talkPointer = pointerId;
    this.talkRing.visible = true;
    this.ctx.presence.beginTalk(agentId);
  }

  /** End the push-to-talk (only if `pointerId`'s hold is the one talking now; none given: whichever). */
  private stopTalk(pointerId?: number): void {
    if (!this.talkAgent || (pointerId !== undefined && pointerId !== this.talkPointer)) return;
    this.talkAgent = null;
    this.talkPointer = null;
    this.talkRing.visible = false;
    this.ctx.presence.endTalk();
  }

  /** A short translucent pulse of the object's pick shapes (the pond: a disc where it was pointed at). */
  private pulse(id: string, at: THREE.Vector3 | null): void {
    let p = this.pulses.get(id);
    if (!p) {
      const group = new THREE.Group();
      group.name = `xr-pulse:${id}`;
      const mats: THREE.MeshBasicMaterial[] = [];
      for (const pk of this.ctx.view.focusView()?.pickables() ?? []) {
        if (pk.element !== id) continue;
        const mat = new THREE.MeshBasicMaterial({ color: '#fff4d6', transparent: true, opacity: 0, depthWrite: false });
        mats.push(mat);
        group.add(shapeMesh(pk.shape, mat));
      }
      p = { group, mats, t: 0 };
      this.pulses.set(id, p);
      this.pulseList.push(p);
      this.root.add(group);
    }
    for (const c of p.group.children) {
      if (c.userData.atHit && at) c.position.set(at.x, at.y + 0.02, at.z);
    }
    p.t = 0;
    p.group.visible = true;
  }
}

/** A mesh for a pick shape (built once per object; `surface` shapes become a disc placed at the hit). */
function shapeMesh(s: PickShape, mat: THREE.Material): THREE.Mesh {
  switch (s.type) {
    case 'sphere': {
      const m = new THREE.Mesh(new THREE.SphereGeometry(s.r, 24, 16), mat);
      m.position.copy(s.centre);
      return m;
    }
    case 'box': {
      const m = new THREE.Mesh(new THREE.BoxGeometry(s.half.x * 2, s.half.y * 2, s.half.z * 2), mat);
      m.position.copy(s.centre);
      m.rotation.y = s.yaw;
      return m;
    }
    case 'cylinder': {
      const m = new THREE.Mesh(new THREE.CylinderGeometry(s.r, s.r, s.h, 24), mat);
      m.position.copy(s.base).setY(s.base.y + s.h / 2);
      return m;
    }
    case 'surface': {
      const m = new THREE.Mesh(new THREE.CircleGeometry(0.7, 40).rotateX(-Math.PI / 2), mat);
      m.position.y = s.y + 0.02;
      m.userData.atHit = true;
      return m;
    }
  }
}
