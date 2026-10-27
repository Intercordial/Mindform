import * as THREE from 'three';
import { copyHit, emptyHit, type Picker } from './pick';
import type { PickHit, PointerPhase, Ray, XRContext, XRModule, XRPointerEvent } from './types';

/** three's controller slots: two hands (with hand tracking) plus two transient pointers on Vision Pro. */
const SLOTS = 4;
/** Hover ray length when it points at nothing. */
const RAY_LENGTH = 5;

/** Reticle colours by what the ray points at. */
const COLOURS = {
  ui: new THREE.Color('#ffffff'),
  agent: new THREE.Color('#39c5bb'),
  object: new THREE.Color('#ffd27a'),
  walkable: new THREE.Color('#39c5bb'),
  blocked: new THREE.Color('#e0697a'),
};

/** A short summary of a pointer event (copied: safe to keep). */
export interface PointerSummary {
  phase: PointerPhase;
  pointerId: number;
  mode: XRTargetRayMode;
  handedness: XRHandedness;
  holdMs: number;
  hit: HitSummary;
  startHit: HitSummary;
}

export interface HitSummary {
  kind: PickHit['kind'];
  id: string | null;
  /** For element hits: their plot. */
  plot?: [number, number];
  point: [number, number, number] | null;
  walkable?: boolean;
}

interface Slot {
  readonly index: number;
  /** three's target-ray space for this slot (a child of the rig). */
  readonly controller: THREE.Group;
  source: XRInputSource | null;
  held: boolean;
  pointerId: number;
  startedAt: number;
  readonly ray: Ray;
  readonly hit: PickHit;
  readonly startHit: PickHit;
  readonly event: XRPointerEvent;
  /** Hover ray (tracked pointers only), in the controller's frame along -Z. */
  readonly line: THREE.Line;
  /** A ring at the hit, in world space. */
  readonly reticle: THREE.Mesh;
}

/**
 * XR input: three's controller slots 0..3 are created up front (Vision Pro's
 * transient pointers only exist during a pinch, after the tracked hands), and
 * every select becomes a stream of pointer events: `start` (the Vision Pro ray
 * is where the owner looked when pinching), `move` every frame while held,
 * `end` on release and `cancel` when the source vanishes or the session ends.
 * Controllers (tracked pointers) also get a hover ray and reticle every frame;
 * transient pointers show a reticle only while held.
 */
export class XRInput implements XRModule {
  private readonly listeners: ((e: XRPointerEvent) => void)[] = [];
  private readonly slots: Slot[] = [];
  private nextPointerId = 1;
  private presenting = false;
  /** Last event and hit, for tests and telemetry (`?debug=1`). */
  lastPointer: PointerSummary | null = null;
  lastHit: HitSummary | null = null;

  constructor(
    private readonly ctx: XRContext,
    private readonly picker: Picker,
  ) {
    const lineGeo = new THREE.BufferGeometry();
    lineGeo.setAttribute('position', new THREE.Float32BufferAttribute([0, 0, 0, 0, 0, -1], 3));
    // fades out along the ray (RGBA vertex colours)
    lineGeo.setAttribute('color', new THREE.Float32BufferAttribute([1, 1, 1, 0.7, 1, 1, 1, 0.05], 4));
    const lineMat = new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, depthWrite: false });
    const ringGeo = new THREE.RingGeometry(0.6, 1, 32);
    for (let i = 0; i < SLOTS; i++) {
      const controller = ctx.renderer.xr.getController(i);
      controller.name = `xr-pointer-${i}`;
      ctx.rig.group.add(controller);
      const line = new THREE.Line(lineGeo, lineMat);
      line.name = 'xr-hover-ray';
      line.visible = false;
      line.frustumCulled = false;
      // over the panel (renderOrder 10, drawn without depth test) and the labels
      line.renderOrder = 11;
      controller.add(line);
      const reticle = new THREE.Mesh(
        ringGeo,
        new THREE.MeshBasicMaterial({ color: '#ffffff', transparent: true, opacity: 0.9, depthTest: false, depthWrite: false, side: THREE.DoubleSide }),
      );
      reticle.name = 'xr-reticle';
      reticle.renderOrder = 999;
      reticle.visible = false;
      const hit = emptyHit();
      const startHit = emptyHit();
      const ray: Ray = { origin: new THREE.Vector3(), dir: new THREE.Vector3(0, 0, -1) };
      const slot: Slot = {
        index: i,
        controller,
        source: null,
        held: false,
        pointerId: 0,
        startedAt: 0,
        ray,
        hit,
        startHit,
        event: { phase: 'start', pointerId: 0, mode: 'tracked-pointer', handedness: 'none', ray, hit, startHit, holdMs: 0 },
        line,
        reticle,
      };
      this.slots.push(slot);
      controller.addEventListener('connected', (e) => {
        slot.source = e.data;
      });
      controller.addEventListener('disconnected', () => {
        if (slot.held) this.finish(slot, 'cancel', false);
        slot.source = null;
        this.hideVisuals(slot);
      });
      controller.addEventListener('selectstart', () => this.selectStart(slot));
      controller.addEventListener('selectend', () => {
        if (slot.held) this.finish(slot, 'end', true);
      });
    }
  }

  /**
   * Pointer events of every select. The event object (and its ray and hits) is
   * reused for the next event of the same source: copy what you keep.
   */
  onPointer(fn: (e: XRPointerEvent) => void): () => void {
    this.listeners.push(fn);
    return () => {
      const i = this.listeners.indexOf(fn);
      if (i >= 0) this.listeners.splice(i, 1);
    };
  }

  /** The session's input sources (telemetry). */
  sources(): { mode: XRTargetRayMode; handedness: XRHandedness; profiles: string[] }[] {
    const session = this.ctx.renderer.xr.getSession();
    if (!session) return [];
    return Array.from(session.inputSources, (s) => ({ mode: s.targetRayMode, handedness: s.handedness, profiles: [...s.profiles] }));
  }

  start(): void {
    this.presenting = true;
    for (const s of this.slots) this.ctx.scene.add(s.reticle);
  }

  end(): void {
    for (const s of this.slots) {
      if (s.held) this.finish(s, 'cancel', false);
      s.source = null;
      this.hideVisuals(s);
      s.reticle.removeFromParent();
    }
    this.presenting = false;
  }

  update(): void {
    if (!this.presenting) return;
    let synced = false;
    for (let i = 0; i < this.slots.length; i++) {
      const s = this.slots[i];
      const src = s.source;
      const tracked = !!src && src.targetRayMode === 'tracked-pointer' && !src.hand;
      if (!src || (!s.held && !tracked) || !s.controller.visible) {
        this.hideVisuals(s);
        continue;
      }
      if (!synced) {
        // three set the controllers' poses for this frame; the rig may have moved since
        this.ctx.rig.group.updateMatrixWorld(true);
        synced = true;
      }
      this.aim(s);
      if (s.held) this.emit(s, 'move');
      else if (s.hit.kind === 'ui' && s.hit.surface && s.hit.uv) s.hit.surface.pointer(s.hit.uv, 'hover');
      this.showVisuals(s, tracked);
    }
  }

  private selectStart(slot: Slot): void {
    if (!this.presenting || !slot.source || slot.held) return;
    // three updated the controller's pose for this event, but not its world matrix
    this.ctx.rig.group.updateMatrixWorld(true);
    this.aim(slot);
    copyHit(slot.startHit, slot.hit);
    slot.held = true;
    slot.pointerId = this.nextPointerId++;
    slot.startedAt = performance.now();
    this.emit(slot, 'start');
    this.showVisuals(slot, slot.source.targetRayMode === 'tracked-pointer' && !slot.source.hand);
  }

  /** `end` (with a fresh ray) or `cancel` (with the last one). */
  private finish(slot: Slot, phase: 'end' | 'cancel', fresh: boolean): void {
    if (fresh && slot.source) {
      this.ctx.rig.group.updateMatrixWorld(true);
      this.aim(slot);
    }
    this.emit(slot, phase);
    slot.held = false;
    if (slot.source?.targetRayMode !== 'tracked-pointer') this.hideVisuals(slot);
  }

  /** The slot's world ray (controller origin, -Z) and what it hits. */
  private aim(slot: Slot): void {
    const m = slot.controller.matrixWorld;
    slot.ray.origin.setFromMatrixPosition(m);
    slot.ray.dir.set(0, 0, -1).transformDirection(m);
    this.picker.pick(slot.ray, slot.hit);
  }

  private emit(slot: Slot, phase: PointerPhase): void {
    const e = slot.event;
    e.phase = phase;
    e.pointerId = slot.pointerId;
    e.mode = slot.source?.targetRayMode ?? e.mode;
    e.handedness = slot.source?.handedness ?? e.handedness;
    e.holdMs = performance.now() - slot.startedAt;
    if (this.ctx.debug) this.summarise(e);
    for (let i = 0; i < this.listeners.length; i++) {
      try {
        this.listeners[i](e);
      } catch (err) {
        console.error('[xr] pointer listener failed:', err);
      }
    }
  }

  private showVisuals(slot: Slot, tracked: boolean): void {
    const hit = slot.hit;
    slot.line.visible = tracked;
    if (tracked) slot.line.scale.set(1, 1, Number.isFinite(hit.distance) ? Math.max(0.05, hit.distance) : RAY_LENGTH);
    const r = slot.reticle;
    if (!hit.point || hit.kind === 'none') {
      r.visible = false;
      return;
    }
    r.visible = true;
    const colour = hit.kind === 'floor' ? (hit.walkable ? COLOURS.walkable : COLOURS.blocked) : COLOURS[hit.kind];
    (r.material as THREE.MeshBasicMaterial).color.copy(colour);
    // about the same size at any distance
    r.scale.setScalar(THREE.MathUtils.clamp(hit.distance, 0.4, 12) * 0.011);
    if (hit.kind === 'floor') {
      r.position.copy(hit.point);
      r.position.y += 0.01;
      r.rotation.set(-Math.PI / 2, 0, 0);
    } else {
      // a little in front of the surface, facing the ray
      r.position.copy(hit.point).addScaledVector(slot.ray.dir, -0.01);
      r.lookAt(slot.ray.origin);
    }
  }

  private hideVisuals(slot: Slot): void {
    slot.line.visible = false;
    slot.reticle.visible = false;
  }

  private summarise(e: XRPointerEvent): void {
    const hit = summary(e.hit);
    this.lastHit = hit;
    this.lastPointer = { phase: e.phase, pointerId: e.pointerId, mode: e.mode, handedness: e.handedness, holdMs: Math.round(e.holdMs), hit, startHit: summary(e.startHit) };
  }
}

function summary(h: PickHit): HitSummary {
  const p = h.point;
  return {
    kind: h.kind,
    id: h.id,
    ...(h.plot ? { plot: [h.plot[0], h.plot[1]] as [number, number] } : {}),
    point: p ? [Number(p.x.toFixed(3)), Number(p.y.toFixed(3)), Number(p.z.toFixed(3))] : null,
    walkable: h.walkable,
  };
}
