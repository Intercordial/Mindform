import type * as THREE from 'three';
import type { MediaControls, Caption } from '../media/media-controls';
import type { ConnectionState } from '../net/world-client';
import type { ClientMsg, PlotId } from '../protocol';
import type { TranscriptEntry, WorldView } from '../world/world-view';

/**
 * Contracts shared by the XR modules (docs/design/XR.md §4). Everything in
 * world space is in the render frame (metres, y up, the home plot's centre at
 * the origin); yaw is atan2(x, z) of a horizontal direction (the same
 * convention as the views' azimuths). While immersed the owner stays in the
 * focus plot (docs/design/XR.md, port to M7: D3).
 */

/** A ray in world space (`dir` is normalised). */
export interface Ray {
  origin: THREE.Vector3;
  dir: THREE.Vector3;
}

export type HitKind = 'ui' | 'agent' | 'object' | 'floor' | 'none';

/** What a ray points at, nearest first: UI surfaces, characters, objects, walkable floor. */
export interface PickHit {
  kind: HitKind;
  /** Agent id (browser id), element id or surface id; null for floor and none. */
  id: string | null;
  /** For `object` hits: the plot of the element. */
  plot?: PlotId;
  /** World point of the hit (floor: the target on the ground). */
  point: THREE.Vector3 | null;
  distance: number;
  /** For `ui` hits: the surface and the uv on it (0..1, v up). */
  surface?: XRSurface;
  uv?: THREE.Vector2;
  /** For `floor` hits: whether the owner may stand there (walkable and clear of characters). */
  walkable?: boolean;
}

export type PointerPhase = 'start' | 'move' | 'end' | 'cancel';

/**
 * One select gesture of one input source: a Vision Pro pinch (transient
 * pointer: the `start` ray is where the owner looked), a controller trigger,
 * or (with hand tracking) a hand's select. `move` fires every frame while held.
 */
export interface XRPointerEvent {
  phase: PointerPhase;
  /** Stable for the life of one select (start..end). */
  pointerId: number;
  mode: XRTargetRayMode;
  handedness: XRHandedness;
  ray: Ray;
  /** What the ray points at now. */
  hit: PickHit;
  /** What it pointed at when the select started. */
  startHit: PickHit;
  /** Milliseconds since `start`. */
  holdMs: number;
}

/** A flat, pickable UI surface (the panel). The picker calls `pointer` for rays that hit `mesh`. */
export interface XRSurface {
  id: string;
  mesh: THREE.Mesh;
  /** Hover / press at `uv` (0..1, v up). Returns whether the surface consumed the event. */
  pointer(uv: THREE.Vector2, phase: PointerPhase | 'hover'): boolean;
}

/** The owner's body in the world: a rig that carries the XR camera and the input sources. */
export interface PlayerRig {
  readonly group: THREE.Group;
  /** This session's first viewer pose arrived (set at the start of that frame): the head and the spawn are real. */
  readonly posed: boolean;
  /** Head position in world space (fresh for this frame). */
  headPosition(out: THREE.Vector3): THREE.Vector3;
  /** Horizontal-ish forward of the head in world space (normalised, full 3D). */
  headForward(out: THREE.Vector3): THREE.Vector3;
  /** Heading of the head, atan2(fx, fz). */
  headYaw(): number;
  /** Area of the focus plot the head is in (by geometry; '' when none). */
  area(): string;
  /** Move so the head stands above (x, z), optionally turning to face `yaw`. */
  teleport(x: number, z: number, yaw?: number): void;
  /** Place the owner at the spawn point of an area (session start, "recentre"). */
  spawn(area?: string): void;
}

/** What the interaction layer asks of the presence layer (`presence.ts`). */
export interface PresenceApi {
  /** A deliberate pinch on an element of a plot or on a character (her browser id): deixis. */
  pointAt(plot: PlotId, target: string): void;
  /** Push-to-talk to one character started (pinch-and-hold on her). */
  beginTalk(agentId: string): void;
  /** Push-to-talk released. */
  endTalk(): void;
  /** A recognised hand gesture (with `?hands=1`). */
  gesture(kind: 'wave'): void;
  /** The character the owner's head faces now (after dwell/hysteresis), if any. */
  readonly facing: string | null;
}

/** Fan-out of the page's DOM feeds (transcript, caption, connection) for in-world UI. */
export class XRFeed {
  private readonly entries = new Set<(e: TranscriptEntry) => void>();
  private readonly histories = new Set<(e: TranscriptEntry[]) => void>();
  private readonly captions = new Set<(c: Caption | null) => void>();
  private readonly states = new Set<(s: ConnectionState) => void>();
  private readonly reloads = new Set<() => void>();
  connection: ConnectionState | null = null;

  onEntry(fn: (e: TranscriptEntry) => void): () => void {
    this.entries.add(fn);
    return () => this.entries.delete(fn);
  }
  onHistory(fn: (e: TranscriptEntry[]) => void): () => void {
    this.histories.add(fn);
    return () => this.histories.delete(fn);
  }
  onCaption(fn: (c: Caption | null) => void): () => void {
    this.captions.add(fn);
    return () => this.captions.delete(fn);
  }
  onConnection(fn: (s: ConnectionState) => void): () => void {
    this.states.add(fn);
    return () => this.states.delete(fn);
  }
  /** A newer build is on the server (`reload` message, debug pages only). */
  onReload(fn: () => void): () => void {
    this.reloads.add(fn);
    return () => this.reloads.delete(fn);
  }

  entry(e: TranscriptEntry): void {
    for (const fn of this.entries) fn(e);
  }
  history(e: TranscriptEntry[]): void {
    for (const fn of this.histories) fn(e);
  }
  caption(c: Caption | null): void {
    for (const fn of this.captions) fn(c);
  }
  state(s: ConnectionState): void {
    this.connection = s;
    for (const fn of this.states) fn(s);
  }
  reload(): void {
    for (const fn of this.reloads) fn();
  }
}

/**
 * Everything an XR module may use. Built once by `XRMode`. The world view's
 * plots come and go (a reset, a rebuilt plot, a new focus): read
 * `view.focusPlot` each time and drop what was cached from it in `layoutChanged`.
 */
export interface XRContext {
  renderer: THREE.WebGLRenderer;
  scene: THREE.Scene;
  camera: THREE.PerspectiveCamera;
  rig: PlayerRig;
  view: WorldView;
  media: MediaControls;
  /** Send to the world server (false when not connected). */
  send(msg: ClientMsg): boolean;
  feed: XRFeed;
  /** UI surfaces the picker tests first. */
  surfaces: Set<XRSurface>;
  presence: PresenceApi;
  params: URLSearchParams;
  /** `?debug=1`: telemetry and the debug page of the panel. */
  debug: boolean;
  /** The owner's display name (for labels). */
  viewerName: string;
  /** End the immersive session (panel "exit"). */
  exit(): void;
}

/**
 * One part of the XR mode. `start` runs when an immersive session begins (the
 * context is complete by then), `end` when it ends; `update` runs every XR
 * frame in between, after the world view updated and before rendering.
 */
export interface XRModule {
  start?(session: XRSession): void;
  end?(): void;
  update?(dt: number, now: number, frame: XRFrame | undefined): void;
  /** The focus plot was rebuilt, replaced or reset (new layout): drop references into the old one. */
  layoutChanged?(): void;
}
