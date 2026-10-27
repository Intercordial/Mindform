import type * as THREE from 'three';
import type { Activity, JsonObject, PlotElement, PlotInfo } from '../../protocol';
import type { Footprint, NightLight } from '../furniture';
import type { PickShape } from '../pick';
import type { HouseSite } from '../site';

/**
 * How an element of a kind is drawn. A renderer gets the element (validated
 * plot information: kind, position, parameters) and returns an instance: its
 * object in the plot's frame, and hooks for state, events and playing. The
 * renderer never runs code from the plot ([X-31]); state and events only pick
 * among behaviours written here.
 */

/** What a renderer may know about the plot it draws in. */
export interface KindContext {
  info: PlotInfo;
  /** Sora's house scene, when this plot has one (a `std/spring_garden` element). */
  site: HouseSite | null;
  /** The site's origin in the plot frame. */
  siteOrigin: THREE.Vector3;
  /** Local plot coordinates -> the plot frame (centred on the plot: local - 64). */
  toPlot(v: readonly [number, number, number]): THREE.Vector3;
  /** Display name of an element ([design §4.1] `params.label`, else the kind's label). */
  label(el: PlotElement): string;
  /** Elements drawn by their kind's renderer (the plot's detail budget); the others are generic shapes. */
  detailed: ReadonlySet<string>;
}

export interface ElementInstance {
  /** Drawn object in the plot frame (null: the site draws it, or the kind has no appearance). */
  object: THREE.Object3D | null;
  /** Its static meshes may be merged with the area's (default true; not for elements whose look may be swapped). */
  merge?: boolean;
  /** Floor footprint, in the element's own frame (at its position and yaw). */
  footprint?: Footprint;
  /** Look-at point, plot frame. */
  anchor?: THREE.Vector3;
  /**
   * What a pointing ray hits (XR), plot frame. Undefined: the plot view boxes
   * the object's own bounds; an empty list: nothing (rugs, paths, the site's
   * parts it does not shape).
   */
  pick?: PickShape[];
  /** Whether the pick shapes take part right now (the garden door's glass only while shut). */
  pickActive?: () => boolean;
  /** A name shown above it (the generic shape of a kind this renderer does not know, [X-3]). */
  label?: { text: string; at: THREE.Vector3 };
  /** Lamps whose brightness follows the time of day. */
  night?: NightLight[];
  /** Daylight and the sky, for parts that shade themselves (blossoms, lantern glow). */
  setSky?(d: number, skyTop: THREE.Color, skyLow: THREE.Color, sunDir: THREE.Vector3, sunColor: THREE.Color): void;
  /** Apply the element's complete state (a snapshot) or a change. */
  setState?(state: JsonObject, opts: { instant: boolean }): void;
  /** What the actor of a state change is seen doing (lighting a lantern), if anything. */
  activityFor?(state: JsonObject): [Activity, number] | null;
  /** An event's effect hint (`feed`, `petal_gust`, ...); `at`: where the actor stands (plot frame). */
  event?(effect: string, at: THREE.Vector3 | null): [Activity, number] | null;
  /** Instrument played at this element (`play` messages; sounding notes rise from it). */
  instrument?: string;
  setPlaying?(on: boolean): void;
  /** A door people walk through: its centre (plot frame) and whether someone is passing. */
  door?: THREE.Vector3;
  setPassing?(passing: boolean): void;
  /** A neighbour seen from afar (true) or the focus plot: point lights only in the focus. */
  setLowDetail?(low: boolean): void;
  update?(dt: number): void;
  dispose?(): void;
}

export type KindRenderer = (el: PlotElement, ctx: KindContext) => ElementInstance;
