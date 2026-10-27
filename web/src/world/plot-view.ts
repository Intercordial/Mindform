import * as THREE from 'three';
import {
  PLOT_EDGE,
  elementLabel,
  plotKey,
  type Activity,
  type JsonObject,
  type PlotElement,
  type PlotId,
  type PlotInfo,
  type PlotMsg,
  type PlotStatus,
  type Vec3,
  type Zone,
} from '../protocol';
import type { AssetLoader } from './assets';
import type { NightLight } from './furniture';
import { renderElement, type ElementInstance, type KindContext } from './kinds';
import { ownBoundsPick } from './kinds/pickbox';
import { mergeStatic } from './kit';
import { disposeLabel, makeLabel } from './labels';
import { toon } from './materials';
import { NavGrid } from './nav';
import { shiftShape, type Pickable } from './pick';
import { BOARD, HOUSE, WATER_Y as GARDEN_WATER_Y } from './plan';
import { detailedElements, inPolygon, plotAt as plotAtXZ, plotCentre, polygonBox, rasterizeFloors } from './plot-math';
import { QUALITY } from './quality';
import { buildHouseSite, type HouseSite, type PlacedFootprint, type ViewSpec } from './site';

export { inPolygon } from './plot-math';

/**
 * One plot of the 3x3 window ([X-5], design §9): a group at the plot's place
 * in the render frame, whose origin is the home plot (render = local - 64 +
 * 128 (plot - home)), so Sora's house at (0, 0) sits exactly where the M6
 * house did. Inside, coordinates are the "plot frame": local - 64.
 *
 * It draws the plot's elements by kind (world/kinds), Sora's house as a site
 * when the plot has a `std/spring_garden` element, the floors of open land,
 * and in wide views a board with the plot's coordinates. Neighbours are drawn
 * at low detail (no point lights or effects); ruins are greyed; free and
 * unreachable plots without information are a bare board.
 */

const HALF = PLOT_EDGE / 2;
/** Generic labels are drawn within this distance of the camera, and exist only in the focus plot. */
const LABEL_RANGE = 45;
const MAX_LABELS = 128;
/** Walking grid of open land (metres per cell). */
const FLOOR_CELL = 0.5;

interface AreaBatch {
  /** Merged static meshes, and the objects that keep their own (animated, swapped for an asset). */
  group: THREE.Group;
  loose: THREE.Group;
  sig: string;
  ids: string[];
}

interface Label {
  sprite: THREE.Sprite;
  element: string;
}

const smoothstep = (a: number, b: number, x: number) => {
  const t = THREE.MathUtils.clamp((x - a) / (b - a), 0, 1);
  return t * t * (3 - 2 * t);
};

/** Render-frame offset of a plot's centre, for a home plot at the origin. */
export function plotOffset(plot: PlotId, home: PlotId): THREE.Vector3 {
  const [x, z] = plotCentre(plot, home);
  return new THREE.Vector3(x, 0, z);
}

/** The plot whose column contains a render-frame point. */
export const plotAt = plotAtXZ;

/** The kinds Sora's house is made of (the site), by exact id. */
const GARDEN_KIND = 'std/spring_garden@1';
const ROOM_KIND = 'std/room@1';
const WINDOW_KIND = 'std/window@1';

const elementSig = (el: PlotElement) =>
  JSON.stringify([el.kind, el.pos, el.yaw, el.params, el.area, el.zone ?? '', el.asset ?? null, el.attributed, el.author_name ?? '']);

const GROUND_COLOURS: Record<string, string> = { outdoor: '#a9cf86', garden: '#a9cf86', room: '#d9b68c' };

export interface PlotViewOptions {
  home: PlotId;
  renderer: THREE.WebGLRenderer | null;
  /** Null: vocabulary-only mode ([X-31]); asset packages are not loaded. */
  assets: AssetLoader | null;
}

export class PlotView {
  readonly id: PlotId;
  readonly key: string;
  readonly group = new THREE.Group();
  /** The plot centre in the render frame. */
  readonly offset: THREE.Vector3;
  status: PlotStatus = 'free';
  readonly = true;
  holder: { key: string; name?: string } | null = null;
  info: PlotInfo | null = null;
  version: number | null = null;
  site: HouseSite | null = null;
  /** The site's origin in the plot frame. */
  readonly siteOrigin = new THREE.Vector3();
  readonly instances = new Map<string, ElementInstance>();
  /** Elements drawn by their kind's renderer (the plot's detail budget); the rest are generic shapes. */
  private detailed = new Set<string>();
  /** Elements whose asset has replaced their kind's look. */
  private readonly replaced = new Set<string>();
  private siteSig = '';
  private siteAreas = new Set<string>();
  private readonly areas = new Map<string, AreaBatch>();
  private readonly elements = new Map<string, PlotElement>();
  private readonly states = new Map<string, JsonObject>();
  private zones = new Map<string, Zone>();
  /** Bounding rectangles of the floors (local coordinates), to skip most polygon tests. */
  private floorBoxes: [number, number, number, number][] = [];
  private readonly ground = new THREE.Group();
  /** Floors outside a site (the house's grounds): drawn only in wide views. */
  private readonly grounds = new THREE.Group();
  private readonly board = new THREE.Group();
  private labels: Label[] = [];
  private raster: NavGrid | null = null;
  private night: NightLight[] = [];
  private readonly playing = new Map<string, number>();
  private focus = false;
  private wide = 0;
  private map = 0;
  private low = true;
  private greyed = false;
  private disposed = false;
  private sky: [number, THREE.Color, THREE.Color, THREE.Vector3, THREE.Color] | null = null;
  private readonly greyMats = new Map<string, THREE.Material>();
  private readonly tmp = new THREE.Vector3();
  private readonly tmp2 = new THREE.Vector3();
  /** The areas of the site's studio and garden (areaAt). */
  private roomArea: string | null = null;
  private gardenArea: string | null = null;
  /** What pointing rays can hit (XR), render frame; null: build on the next ask. */
  private picks: Pickable[] | null = null;
  /** Element id -> its area, for the pick list (only areas being drawn take part). */
  private readonly elementArea = new Map<string, string>();
  private roofOverride: number | null = null;
  private readonly sound = new THREE.Vector3();

  constructor(
    id: PlotId,
    private readonly opts: PlotViewOptions,
  ) {
    this.id = [id[0], id[1]];
    this.key = plotKey(id);
    this.offset = plotOffset(id, opts.home);
    this.group.name = `plot:${this.key}`;
    this.group.position.copy(this.offset);
    this.ground.name = 'ground';
    this.grounds.name = 'grounds';
    this.board.name = 'board';
    this.group.add(this.ground, this.grounds, this.board);
    this.renderBoard();
  }

  // ---- coordinates ----------------------------------------------------------------

  /** Local plot coordinates -> plot frame. */
  toPlot(v: readonly [number, number, number]): THREE.Vector3 {
    return new THREE.Vector3(v[0] - HALF, v[1], v[2] - HALF);
  }

  /** Local plot coordinates -> render frame. */
  toRender(v: readonly [number, number, number]): THREE.Vector3 {
    return this.toPlot(v).add(this.offset);
  }

  /** Whether a render-frame point lies in this plot's column. */
  contains(p: THREE.Vector3): boolean {
    return this.containsXZ(p.x, p.z);
  }

  containsXZ(x: number, z: number): boolean {
    return Math.abs(x - this.offset.x) <= HALF && Math.abs(z - this.offset.z) <= HALF;
  }

  /** Render frame -> local plot coordinates (into `out`). */
  toLocal(p: THREE.Vector3, out: THREE.Vector3): THREE.Vector3 {
    return out.set(p.x - this.offset.x + HALF, p.y - this.offset.y, p.z - this.offset.z + HALF);
  }

  get isDisposed(): boolean {
    return this.disposed;
  }

  // ---- information ------------------------------------------------------------------

  /** A `plot` message. Returns true when the geometry (areas, zones, elements) changed. */
  apply(msg: PlotMsg): boolean {
    const wasRuin = this.status === 'ruin';
    const groundStale = (msg.status === 'unreachable') !== (this.status === 'unreachable');
    this.status = msg.status;
    this.readonly = msg.readonly;
    this.holder = msg.holder ?? null;
    if (msg.version !== undefined) this.version = msg.version;
    if ((msg.status === 'ruin') !== wasRuin) {
      // greying is baked into the materials: draw everything again
      this.siteSig = '\u0000';
      for (const b of this.areas.values()) b.sig = '\u0000';
    }
    let changed = false;
    if (msg.info) changed = this.setInfo(msg.info);
    else if (msg.status === 'free' && this.info) changed = this.setInfo(null);
    else if ((msg.status === 'ruin') !== wasRuin && this.info) changed = this.setInfo(this.info);
    // the ground's colour follows the status (muted while unreachable)
    if (groundStale && !changed) this.buildGround();
    if (msg.states) this.setStates(msg.states);
    this.renderBoard();
    return changed;
  }

  private context(info: PlotInfo): KindContext {
    return {
      info,
      site: this.site,
      siteOrigin: this.siteOrigin,
      toPlot: (v) => this.toPlot(v),
      label: (el) => elementLabel(el, info.kinds),
      detailed: this.detailed,
    };
  }

  /** New information: rebuild what changed (the site, then each area whose elements changed). */
  setInfo(info: PlotInfo | null): boolean {
    const old = this.info;
    this.info = info;
    this.zones = new Map((info?.zones ?? []).map((z) => [z.id, z]));
    this.elements.clear();
    for (const el of info?.elements ?? []) this.elements.set(el.id, el);
    for (const id of [...this.states.keys()]) if (!this.elements.has(id)) this.states.delete(id);
    this.floorBoxes = (info?.floors ?? []).map((f) => polygonBox(f.polygon));
    this.greyed = this.status === 'ruin';
    const els = info?.elements ?? [];
    // which elements get their kind's look: a plot's detail is bounded (a neighbour may hold 4096 elements)
    this.detailed = detailedElements(els);

    // the house site: the garden element, the studio's room and its window (whose x is the door's)
    const gardenEl = els.find((e) => e.kind === GARDEN_KIND);
    const roomEl = gardenEl ? els.find((e) => e.kind === ROOM_KIND) : undefined;
    const windowEl = roomEl ? els.find((e) => e.kind === WINDOW_KIND && e.area === roomEl.area) : undefined;
    const siteSig = JSON.stringify([gardenEl ? elementSig(gardenEl) : null, roomEl ? elementSig(roomEl) : null, windowEl?.pos ?? null]);
    let siteChanged = false;
    if (siteSig !== this.siteSig) {
      this.siteSig = siteSig;
      siteChanged = true;
      this.site?.dispose();
      this.site = null;
      this.siteAreas = new Set();
      if (gardenEl) {
        this.siteOrigin.copy(this.toPlot(gardenEl.pos));
        const roomCentre = roomEl ? this.toPlot(roomEl.pos).sub(this.siteOrigin) : null;
        const size = roomEl?.params.size;
        const site = buildHouseSite({
          room: roomCentre
            ? { size: Array.isArray(size) && size.length === 3 && size.every((v) => typeof v === 'number' && v > 0.5 && v < 50) ? (size as Vec3) : [6.4, 2.8, 5.2], centre: roomCentre }
            : null,
          doorX: windowEl ? this.toPlot(windowEl.pos).x - this.siteOrigin.x : null,
          renderer: this.opts.renderer,
        });
        site.group.position.copy(this.siteOrigin);
        site.setOrigin(this.offset.x + this.siteOrigin.x, this.offset.z + this.siteOrigin.z);
        site.setQuality(QUALITY);
        site.setLowDetail(this.low);
        site.setRoofOverride(this.roofOverride);
        if (this.sky) site.setSky(...this.sky);
        if (this.greyed) this.greyOut(site.group);
        this.group.add(site.group);
        this.site = site;
        this.siteAreas = new Set([gardenEl.area, ...(roomEl ? [roomEl.area] : [])]);
        this.gardenArea = gardenEl.area;
        this.roomArea = roomEl?.area ?? null;
      } else {
        this.siteOrigin.set(0, 0, 0);
        this.gardenArea = this.roomArea = null;
      }
    }

    // elements, by area
    const byArea = new Map<string, PlotElement[]>();
    for (const el of els) {
      let list = byArea.get(el.area);
      if (!list) byArea.set(el.area, (list = []));
      list.push(el);
    }
    let changed = siteChanged || !old !== !info || JSON.stringify(old?.zones) !== JSON.stringify(info?.zones) || JSON.stringify(old?.areas) !== JSON.stringify(info?.areas);
    for (const [area, batch] of this.areas) {
      if (!byArea.has(area)) {
        this.disposeBatch(batch);
        this.areas.delete(area);
        changed = true;
      }
    }
    const rebuilt: string[] = [];
    for (const [area, list] of byArea) {
      const sig = this.siteSig + '|' + list.map((e) => `${e.id}:${this.detailed.has(e.id) ? 'd' : 'g'}:${elementSig(e)}`).join('|');
      const batch = this.areas.get(area);
      if (batch && batch.sig === sig && !siteChanged) continue;
      if (batch) this.disposeBatch(batch);
      this.areas.set(area, this.buildBatch(area, list, sig, info!));
      rebuilt.push(...list.map((e) => e.id));
      changed = true;
    }
    if (changed) {
      this.picks = null;
      this.night = [...this.instances.values()].flatMap((i) => i.night ?? []);
      this.rebuildNav();
      this.buildGround();
      // what we know of the rebuilt elements' state comes back at once
      for (const id of rebuilt) {
        const st = this.states.get(id);
        if (st) this.instances.get(id)?.setState?.(st, { instant: true });
      }
      if (this.sky) this.setSky(...this.sky);
      this.applyMode();
    }
    return changed;
  }

  private buildBatch(area: string, list: PlotElement[], sig: string, info: PlotInfo): AreaBatch {
    const group = new THREE.Group();
    group.name = `area:${area}`;
    const merged = new THREE.Group();
    const loose = new THREE.Group();
    const ctx = this.context(info);
    for (const el of list) {
      const inst = renderElement(el, ctx);
      // pointing (XR): a kind without shapes of its own is boxed by its bounds, measured before the merge
      if (inst.pick === undefined && inst.object) inst.pick = ownBoundsPick(inst.object, inst.object.position, inst.object.rotation.y);
      this.instances.set(el.id, inst);
      this.elementArea.set(el.id, area);
      inst.setLowDetail?.(this.low);
      if (inst.object) (inst.merge === false || el.asset ? loose : merged).add(inst.object);
      if (el.asset && this.opts.assets) this.loadAsset(el, inst, loose);
    }
    group.add(merged, loose);
    this.group.add(group);
    mergeStatic(merged);
    if (this.greyed) this.greyOut(group);
    const batch = { group, loose, sig, ids: list.map((e) => e.id) };
    if (this.focus) this.addLabels(batch);
    return batch;
  }

  private disposeBatch(b: AreaBatch): void {
    for (const id of b.ids) {
      this.instances.get(id)?.dispose?.();
      this.instances.delete(id);
      this.elementArea.delete(id);
      this.playing.delete(id);
      this.replaced.delete(id);
    }
    this.dropLabels(new Set(b.ids));
    b.group.traverse((o) => {
      const m = o as THREE.Mesh;
      if (m.isMesh) m.geometry.dispose();
    });
    b.group.removeFromParent();
  }

  /**
   * Name labels of the generic shapes in an area ([X-3]). They exist only
   * while the plot is the focus (each is a canvas texture, and a plot may hold
   * thousands of elements), at most MAX_LABELS of them.
   */
  private addLabels(b: AreaBatch): void {
    for (const id of b.ids) {
      if (this.labels.length >= MAX_LABELS) return;
      const inst = this.instances.get(id);
      if (!inst?.label || this.replaced.has(id) || this.labels.some((l) => l.element === id)) continue;
      const sprite = makeLabel(inst.label.text, 0.32);
      sprite.position.copy(inst.label.at);
      sprite.visible = false;
      b.loose.add(sprite);
      this.labels.push({ sprite, element: id });
    }
  }

  /** Remove the labels of some elements (all of them: no argument). */
  private dropLabels(ids?: Set<string>): void {
    this.labels = this.labels.filter((l) => {
      if (ids && !ids.has(l.element)) return true;
      disposeLabel(l.sprite);
      return false;
    });
  }

  /**
   * An element's asset replaces its kind's look once it has loaded
   * ([X-30][X-31]). Only a glb listed in one of the plot's package manifests
   * is fetched (its size and SHA-256 come from there); anything else keeps
   * the kind's look.
   */
  private loadAsset(el: PlotElement, inst: ElementInstance, into: THREE.Group): void {
    const ref = el.asset!;
    const info = this.info;
    if (!info || !this.opts.assets) return;
    // manifests carry their package id when the house adds it; without ids, match by the file's path
    const manifest = info.assets.find((m) => m.package === ref.package) ?? (info.assets.every((m) => !m.package) ? info.assets.find((m) => m.files.some((f) => f.path === ref.path)) : undefined);
    const file = manifest?.files.find((f) => f.path === ref.path);
    if (!file || file.type !== 'model/gltf-binary') return; // not in the plot's packages, or not a model
    this.opts.assets
      .load(this.id, ref, file)
      .then((obj) => {
        if (!obj || this.disposed || this.instances.get(el.id) !== inst) return;
        obj.position.copy(this.toPlot(el.pos));
        obj.rotation.y = THREE.MathUtils.degToRad(el.yaw);
        obj.name = `asset:${el.id}`;
        if (inst.object) inst.object.visible = false;
        into.add(obj);
        // no longer a generic shape: its name label goes too
        this.replaced.add(el.id);
        this.dropLabels(new Set([el.id]));
        if (this.greyed) this.greyOut(obj);
      })
      .catch((err) => console.warn(`[assets] ${el.id}: keeping the kind's look:`, err));
  }

  /** Ruins are shown in grey ([design §9]): materials are swapped for desaturated copies. */
  private greyOut(root: THREE.Object3D): void {
    root.traverse((o) => {
      const m = o as THREE.Mesh;
      if (!m.isMesh || Array.isArray(m.material)) return;
      const src = m.material as THREE.Material & { color?: THREE.Color };
      let g = this.greyMats.get(src.uuid);
      if (!g) {
        g = src.clone();
        const c = (g as THREE.MeshToonMaterial).color;
        if (c) {
          const l = c.r * 0.3 + c.g * 0.59 + c.b * 0.11;
          c.setRGB(l * 0.85 + 0.05, l * 0.85 + 0.05, l * 0.85 + 0.07);
        }
        this.greyMats.set(src.uuid, g);
      }
      m.material = g;
    });
  }

  /** States of a snapshot (complete for the elements it names; states of elements the plot does not show are ignored). */
  setStates(states: Record<string, JsonObject>): void {
    for (const [id, st] of Object.entries(states)) {
      if (!this.elements.has(id)) continue;
      this.states.set(id, st);
      this.instances.get(id)?.setState?.(st, { instant: true });
    }
  }

  /** One element's state changed (and maybe an event fired). Returns what its actor is seen doing. */
  elementChanged(id: string, state: JsonObject, event: string | undefined, actorAt: THREE.Vector3 | null): [Activity, number] | null {
    const inst = this.instances.get(id);
    let activity: [Activity, number] | null = null;
    if (!this.elements.has(id)) return null; // not an element of this plot (as far as the window knows)
    if (Object.keys(state).length) {
      const merged = { ...(this.states.get(id) ?? {}), ...state };
      this.states.set(id, merged);
      inst?.setState?.(merged, { instant: false });
      activity = inst?.activityFor?.(state) ?? null;
    }
    if (event && inst?.event) activity = inst.event(event, actorAt ? actorAt.clone().sub(this.offset) : null) ?? activity;
    return activity;
  }

  stateOf(id: string): JsonObject | undefined {
    return this.states.get(id);
  }

  element(id: string): PlotElement | undefined {
    return this.elements.get(id);
  }

  /** The element playing `instrument` (named, or the first one with that instrument). */
  instrumentElement(id: string | undefined, instrument: string): string | null {
    if (id && this.instances.get(id)?.setPlaying) return id;
    for (const [eid, inst] of this.instances) if (inst.instrument === instrument && inst.setPlaying) return eid;
    return null;
  }

  /** Sound an instrument for `seconds` (notes rise from it). */
  play(id: string, seconds: number, now: number): void {
    const inst = this.instances.get(id);
    if (!inst?.setPlaying) return;
    inst.setPlaying(true);
    this.playing.set(id, now + seconds);
  }

  /** Stop all playing (a fresh connection). */
  stopPlaying(): void {
    for (const id of this.playing.keys()) this.instances.get(id)?.setPlaying?.(false);
    this.playing.clear();
  }

  /** Elements whose state says they are being played (agents at their zone keep their hands busy). */
  busyZones(): Set<string> {
    const out = new Set<string>();
    for (const [id, st] of this.states) if (st.playing === true) {
      const z = this.elements.get(id)?.zone;
      if (z) out.add(z);
    }
    return out;
  }

  // ---- zones, floors and paths ----------------------------------------------------------

  zone(id: string): Zone | undefined {
    return this.zones.get(id);
  }

  get zoneList(): Zone[] {
    return [...this.zones.values()];
  }

  area(id: string) {
    return this.info?.areas.find((a) => a.id === id);
  }

  /** The area at a render-frame point (by geometry): in the house its studio or garden, elsewhere the highest floor's. */
  areaAt(x: number, z: number): string | null {
    const px = x - this.offset.x;
    const pz = z - this.offset.z;
    if (this.site) {
      const sx = px - this.siteOrigin.x;
      const sz = pz - this.siteOrigin.z;
      if (this.site.inNav(sx, sz)) return (this.site.inRoom(sx, sz) ? this.roomArea : null) ?? this.gardenArea;
    }
    const lx = px + HALF;
    const lz = pz + HALF;
    let best = -Infinity;
    let area: string | null = null;
    const floors = this.info?.floors ?? [];
    for (let i = 0; i < floors.length; i++) {
      const f = floors[i];
      const b = this.floorBoxes[i];
      if (f.y <= best || !b || lx < b[0] || lx > b[2] || lz < b[1] || lz > b[3]) continue;
      if (inPolygon(f.polygon, lx, lz)) {
        best = f.y;
        area = f.area;
      }
    }
    return area;
  }

  /**
   * Whether the owner (immersed) can stand at a render-frame point: in the
   * house, a free cell of its navigation (the grounds around it are not drawn
   * in close views); elsewhere a free cell of the floors' raster.
   */
  walkable(x: number, z: number): boolean {
    if (!this.containsXZ(x, z)) return false;
    const px = x - this.offset.x;
    const pz = z - this.offset.z;
    if (this.site) {
      const sx = px - this.siteOrigin.x;
      const sz = pz - this.siteOrigin.z;
      const nav = this.site.nav;
      return this.site.inNav(sx, sz) && nav.contains(sx, sz) && nav.isFree(sx, sz);
    }
    if (!this.info?.floors.length) return false;
    const r = this.floorRaster();
    return r.contains(px, pz) && r.isFree(px, pz);
  }

  /** The walkable point nearest to a render-frame point (y = 0), or null. */
  nearestFree(x: number, z: number, out: THREE.Vector3): THREE.Vector3 | null {
    let ox = this.offset.x;
    let oz = this.offset.z;
    let nav: NavGrid;
    if (this.site) {
      ox += this.siteOrigin.x;
      oz += this.siteOrigin.z;
      nav = this.site.nav;
    } else if (this.info?.floors.length) nav = this.floorRaster();
    else return null;
    const p = nav.nearestFreePoint(x - ox, z - oz, out);
    return p ? p.set(p.x + ox, 0, p.z + oz) : null;
  }

  /**
   * Whether a render-frame point is on a walking surface at all (the floor
   * height there is real): the house's navigation box off its water, else a
   * floor polygon. The owner's floor following keeps the last height elsewhere.
   */
  onFloor(x: number, z: number): boolean {
    if (!this.containsXZ(x, z)) return false;
    if (this.site) {
      const sx = x - this.offset.x - this.siteOrigin.x;
      const sz = z - this.offset.z - this.siteOrigin.z;
      return this.site.inNav(sx, sz) && !this.site.overWater(sx, sz);
    }
    return this.areaAt(x, z) !== null;
  }

  /** Over the house pond's open water (render frame). */
  overWater(x: number, z: number): boolean {
    if (!this.site) return false;
    return this.site.overWater(x - this.offset.x - this.siteOrigin.x, z - this.offset.z - this.siteOrigin.z);
  }

  /** The house pond's water surface height (render frame). */
  get waterY(): number {
    return GARDEN_WATER_Y + this.siteOrigin.y + this.offset.y;
  }

  /** A standing person's head would be in the house cherries' hanging blossom (render frame). */
  underBlossom(x: number, z: number): boolean {
    if (!this.site) return false;
    return this.site.underBlossom(x - this.offset.x - this.siteOrigin.x, z - this.offset.z - this.siteOrigin.z);
  }

  /** Where an ambient effect's sound comes from (render frame; the same vector each call), null if nowhere. */
  soundAt(effect: string): THREE.Vector3 | null {
    const at = this.site?.soundAt(effect);
    return at ? this.sound.copy(at).add(this.siteOrigin).add(this.offset) : null;
  }

  /**
   * What a pointing ray can hit (XR), render frame: the shapes of the
   * elements of the areas drawn now, and the house's walls as occluders.
   * Cached until the plot or the view mode changes.
   */
  pickables(): Pickable[] {
    if (this.picks) return this.picks;
    const out: Pickable[] = [];
    const { x: ox, y: oy, z: oz } = this.offset;
    for (const [id, inst] of this.instances) {
      const area = this.elementArea.get(id);
      const batch = area === undefined ? undefined : this.areas.get(area);
      if (!inst.pick?.length || (batch && !batch.group.visible)) continue;
      for (const shape of inst.pick) out.push({ plot: this.id, element: id, shape: shiftShape(shape, ox, oy, oz), active: inst.pickActive });
    }
    if (this.site) {
      const o = this.siteOrigin;
      for (const shape of this.site.occluders) out.push({ plot: this.id, element: null, shape: shiftShape(shape, ox + o.x, oy + o.y, oz + o.z) });
    }
    this.picks = out;
    return out;
  }

  /** Fix the house roof (a ceiling while immersed); null: it follows the view blend. */
  setRoofOverride(k: number | null): void {
    this.roofOverride = k;
    this.site?.setRoofOverride(k);
  }

  /** Walking surface height at a render-frame point. */
  floorY(x: number, z: number): number {
    const px = x - this.offset.x;
    const pz = z - this.offset.z;
    if (this.site) {
      const sx = px - this.siteOrigin.x;
      const sz = pz - this.siteOrigin.z;
      if (this.site.inNav(sx, sz)) return this.site.floorY(sx, sz) + this.siteOrigin.y;
    }
    const lx = px + HALF;
    const lz = pz + HALF;
    let best = -Infinity;
    const floors = this.info?.floors ?? [];
    for (let i = 0; i < floors.length; i++) {
      const f = floors[i];
      const b = this.floorBoxes[i];
      if (f.y <= best || !b || lx < b[0] || lx > b[2] || lz < b[1] || lz > b[3]) continue;
      if (inPolygon(f.polygon, lx, lz)) best = f.y;
    }
    return best === -Infinity ? 0 : best;
  }

  private inSiteNav(p: THREE.Vector3): boolean {
    return !!this.site && this.site.inNav(p.x - this.offset.x - this.siteOrigin.x, p.z - this.offset.z - this.siteOrigin.z);
  }

  /** Site navigation between render-frame points (both inside it). */
  private sitePath(a: THREE.Vector3, b: THREE.Vector3): THREE.Vector3[] {
    const o = this.tmp.copy(this.offset).add(this.siteOrigin);
    return this.site!.nav.findPath(a.clone().sub(o), b.clone().sub(o)).map((p) => p.add(o).setY(0));
  }

  /** Zones from `from` to `to` along the links (breadth first), or null. */
  linkRoute(from: string, to: string): string[] | null {
    if (!this.zones.has(from) || !this.zones.has(to)) return null;
    const prev = new Map<string, string | null>([[from, null]]);
    const queue = [from];
    while (queue.length) {
      const cur = queue.shift()!;
      if (cur === to) break;
      for (const n of this.zones.get(cur)!.links) {
        if (!prev.has(n) && this.zones.has(n)) {
          prev.set(n, cur);
          queue.push(n);
        }
      }
    }
    if (!prev.has(to)) return null;
    const route: string[] = [];
    for (let z: string | null = to; z !== null; z = prev.get(z) ?? null) route.push(z);
    return route.reverse();
  }

  /**
   * A walk from `from` (render frame) to `goal` (the arrival point in zone
   * `toZone`): inside Sora's house the hand-made navigation, as in M6;
   * elsewhere along the zones' links, the legs inside the house by its
   * navigation and the others straight; with no route, over the floors.
   */
  path(from: THREE.Vector3, fromZone: string | null, toZone: string, goal: THREE.Vector3): THREE.Vector3[] {
    if (this.inSiteNav(from) && this.inSiteNav(goal)) return this.sitePath(from, goal);
    const route = fromZone ? this.linkRoute(fromZone, toZone) : null;
    if (route && route.length > 1) {
      const out: THREE.Vector3[] = [];
      let at = from.clone().setY(0);
      for (let i = 1; i < route.length; i++) {
        const last = i === route.length - 1;
        const z = this.zones.get(route[i])!;
        const next = last ? goal.clone().setY(0) : this.toRender(z.pos).setY(0);
        if (this.inSiteNav(at) && this.inSiteNav(next)) out.push(...this.sitePath(at, next));
        else out.push(next);
        at = next;
      }
      return out;
    }
    if (!this.site && this.info?.floors.length) return this.floorPath(from, goal);
    return [goal.clone().setY(0)];
  }

  /** The floors rasterized at 0.5 m (plot frame), built on first use. */
  private floorRaster(): NavGrid {
    if (!this.raster) {
      const nav = new NavGrid(-HALF, -HALF, PLOT_EDGE, PLOT_EDGE, FLOOR_CELL, 0.25);
      const cells = rasterizeFloors(this.info?.floors ?? [], FLOOR_CELL);
      const n = Math.ceil(PLOT_EDGE / FLOOR_CELL);
      nav.paint((x, z) => cells[Math.floor((z + HALF) / FLOOR_CELL) * n + Math.floor((x + HALF) / FLOOR_CELL)] === 1);
      nav.build();
      this.raster = nav;
    }
    return this.raster;
  }

  /** A* over the floors' raster. */
  private floorPath(from: THREE.Vector3, goal: THREE.Vector3): THREE.Vector3[] {
    const o = this.offset;
    return this.floorRaster().findPath(from.clone().sub(o), goal.clone().sub(o)).map((p) => p.add(o).setY(0));
  }

  private rebuildNav(): void {
    this.raster = null;
    if (!this.site) return;
    const fps: PlacedFootprint[] = [];
    for (const [id, inst] of this.instances) {
      const el = this.elements.get(id);
      if (!el || !inst.footprint || !inst.object) continue;
      const p = this.toPlot(el.pos).sub(this.siteOrigin);
      if (this.site.inNav(p.x, p.z)) fps.push({ fp: inst.footprint, x: p.x, z: p.z, yaw: THREE.MathUtils.degToRad(el.yaw) });
    }
    this.site.rebuildNav(fps);
  }

  /** Look-at point of an element, render frame. */
  anchor(id: string): THREE.Vector3 | null {
    const a = this.instances.get(id)?.anchor;
    return a ? a.clone().add(this.offset) : null;
  }

  // ---- ground and board -------------------------------------------------------------------

  private buildGround(): void {
    for (const g of [this.ground, this.grounds]) {
      g.traverse((o) => ((o as THREE.Mesh).isMesh ? (o as THREE.Mesh).geometry.dispose() : undefined));
      g.clear();
    }
    const info = this.info;
    if (!info) return;
    // the site's own areas are its scene; the rest of a site plot is open land around it
    // (the garden board and the studio's slab, a little larger; shape coordinates are x and -z)
    const o = this.siteOrigin;
    const m = 0.05;
    const hole = this.site
      ? new THREE.Path(
          [
            [BOARD.x0 - m, BOARD.z0 - m],
            [BOARD.x1 + m, BOARD.z0 - m],
            [BOARD.x1 + m, HOUSE.z0],
            [HOUSE.x1 + m, HOUSE.z0],
            [HOUSE.x1 + m, HOUSE.z1 + m],
            [HOUSE.x0 - m, HOUSE.z1 + m],
            [HOUSE.x0 - m, HOUSE.z0],
            [BOARD.x0 - m, HOUSE.z0],
          ].map(([x, z]) => new THREE.Vector2(o.x + x, -(o.z + z))),
        )
      : null;
    for (const f of info.floors) {
      if (this.siteAreas.has(f.area)) continue;
      // a shape in x and -z, laid flat by turning it about x
      const shape = new THREE.Shape(f.polygon.map(([x, z]) => new THREE.Vector2(x - HALF, -(z - HALF))));
      if (hole) shape.holes.push(hole);
      const kind = info.areas.find((a) => a.id === f.area)?.kind ?? '';
      // a plot seen only in an old snapshot (unreachable) is drawn muted
      const colour = this.status === 'unreachable' ? '#c6cbb5' : (GROUND_COLOURS[kind] ?? '#cfcabb');
      const mesh = new THREE.Mesh(new THREE.ShapeGeometry(shape), toon(colour));
      mesh.rotation.x = -Math.PI / 2;
      mesh.position.y = f.y - 0.005;
      mesh.receiveShadow = true;
      mesh.name = `floor:${f.area}`;
      (this.site ? this.grounds : this.ground).add(mesh);
    }
    if (this.greyed) {
      this.greyOut(this.ground);
      this.greyOut(this.grounds);
    }
  }

  /** The map view's board: the plot's edge, a slab where nothing is drawn, and its name. */
  private renderBoard(): void {
    this.board.traverse((o) => {
      if ((o as THREE.Mesh).isMesh || (o as THREE.Line).isLine) (o as THREE.Mesh).geometry.dispose();
    });
    for (const c of [...this.board.children]) if ((c as THREE.Sprite).isSprite) disposeLabel(c as THREE.Sprite);
    this.board.clear();
    const e = HALF - 0.2;
    const edge = new THREE.LineLoop(
      new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-e, 0.06, -e), new THREE.Vector3(e, 0.06, -e), new THREE.Vector3(e, 0.06, e), new THREE.Vector3(-e, 0.06, e)]),
      new THREE.LineBasicMaterial({ color: '#2b2a4c', transparent: true, opacity: 0.45 }),
    );
    this.board.add(edge);
    const hasFloors = !!this.info?.floors.some((f) => !this.siteAreas.has(f.area)) || !!this.site;
    if (!hasFloors) {
      const colour = this.status === 'free' ? '#ece7da' : this.status === 'unreachable' ? '#c3c0ba' : this.status === 'ruin' ? '#b9b7b2' : '#dfe8d0';
      const slab = new THREE.Mesh(new THREE.BoxGeometry(PLOT_EDGE - 0.6, 0.3, PLOT_EDGE - 0.6).translate(0, -0.16, 0), toon(colour));
      slab.receiveShadow = true;
      this.board.add(slab);
    }
    const what = { free: '空地', unreachable: '连不上', ruin: '废墟', live: '' }[this.status];
    const title = this.info?.title ?? '';
    const text = [`(${this.key})`, title, what].filter(Boolean).join(' · ');
    const label = makeLabel(text, 14, { px: 44 });
    // readable from the map's height, never hidden by what stands on the plot
    (label.material as THREE.SpriteMaterial).depthTest = false;
    label.position.set(0, this.site ? 45 : 10, 0); // above the house and its characters' name tags
    this.board.add(label);
    this.applyMode();
  }

  // ---- presentation -------------------------------------------------------------------------

  /**
   * Focus plot or neighbour; how wide the view is (0: a close view of the
   * focus plot, 1: neighbours shown); the house's studio..garden blend; the map
   * (plot boards).
   */
  setMode(focus: boolean, wide: number, blend: number, map = 0): void {
    const lowChanged = this.low !== !focus;
    const focusChanged = this.focus !== focus;
    this.focus = focus;
    this.wide = wide;
    this.map = map;
    this.low = !focus;
    if (lowChanged) {
      this.site?.setLowDetail(this.low);
      for (const inst of this.instances.values()) inst.setLowDetail?.(this.low);
      if (this.sky) this.applyNight(this.sky[0]);
    }
    if (focusChanged) {
      // name labels exist in the focus plot only
      if (focus) for (const b of this.areas.values()) this.addLabels(b);
      else this.dropLabels();
    }
    this.site?.setViewBlend(focus ? blend : 0);
    this.applyMode();
  }

  private applyMode(): void {
    const wide = this.wide > 0.02;
    this.group.visible = this.focus || wide;
    this.board.visible = this.map > 0.02;
    this.grounds.visible = wide;
    for (const [area, b] of this.areas) {
      const shown = !this.site || wide || this.siteAreas.has(area);
      // the pick list holds the areas drawn: built again only when that changes (not every frame of an ease)
      if (b.group.visible !== shown) this.picks = null;
      b.group.visible = shown;
    }
    if (!this.focus) for (const l of this.labels) l.sprite.visible = false;
  }

  get visible(): boolean {
    return this.group.visible;
  }

  /** Whether an area is part of the house site (shown even in its close views). */
  isSiteArea(area: string): boolean {
    return this.siteAreas.has(area);
  }

  setSky(d: number, skyTop: THREE.Color, skyLow: THREE.Color, sunDir: THREE.Vector3, sunColor: THREE.Color): void {
    this.sky = [d, skyTop, skyLow, sunDir, sunColor];
    this.site?.setSky(d, skyTop, skyLow, sunDir, sunColor);
    for (const inst of this.instances.values()) inst.setSky?.(d, skyTop, skyLow, sunDir, sunColor);
    this.applyNight(d);
  }

  /** Lamps after dark (the M6 studio's rule); neighbours keep their glow but light nothing. */
  private applyNight(dRaw: number): void {
    const d = THREE.MathUtils.clamp(dRaw, 0, 1);
    const nightK = 1 - smoothstep(0.08, 0.5, d);
    for (const n of this.night) {
      if (n.light) {
        n.light.intensity = (n.lightBase ?? 1) * nightK;
        // unlit lamps cost nothing (toggling recompiles shaders, but only at dusk/dawn)
        n.light.visible = !this.low && n.light.intensity > 0.01;
      }
      if (n.mat) {
        const v = (n.matDay ?? 0) + ((n.matNight ?? 1) - (n.matDay ?? 0)) * nightK;
        if ('emissiveIntensity' in n.mat) n.mat.emissiveIntensity = v;
        else n.mat.opacity = v;
      }
    }
  }

  setPixelScale(px: number): void {
    this.site?.setPixelScale(px);
  }

  /** `walkers`: where characters are walking now (render frame), to open doors as they pass. */
  update(dt: number, now: number, camera: THREE.Camera, walkers: THREE.Vector3[]): void {
    if (!this.group.visible) return;
    for (const [id, until] of this.playing) {
      if (now > until) {
        this.playing.delete(id);
        this.instances.get(id)?.setPlaying?.(false);
      }
    }
    for (const inst of this.instances.values()) {
      if (inst.door && inst.setPassing) {
        const d = inst.door;
        const ox = this.offset.x;
        const oz = this.offset.z;
        inst.setPassing(walkers.some((p) => Math.abs(p.x - ox - d.x) < 1.3 && Math.abs(p.z - oz - d.z) < 1.4));
      }
      inst.update?.(dt);
    }
    this.site?.update(dt);
    if (this.focus && this.labels.length) {
      const cam = camera.getWorldPosition(this.tmp);
      for (const l of this.labels) l.sprite.visible = l.sprite.getWorldPosition(this.tmp2).distanceTo(cam) < LABEL_RANGE;
    }
  }

  /** Viewpoints of this plot's areas (render frame): the house's own, or framed around the area's zones and elements. */
  views(): Record<string, ViewSpec> {
    const out = Object.create(null) as Record<string, ViewSpec>;
    const info = this.info;
    if (!info) return out;
    const o = this.tmp.copy(this.offset).add(this.siteOrigin).clone();
    const shift = (v: ViewSpec, id: string): ViewSpec => ({ ...v, id, focus: v.focus.clone().add(o), bounds: v.bounds.map((b) => b.clone().add(o)) });
    const roomArea = info.elements.find((e) => e.kind === ROOM_KIND)?.area;
    const gardenArea = info.elements.find((e) => e.kind === GARDEN_KIND)?.area;
    for (const a of info.areas) {
      if (this.site && a.id === roomArea && this.site.views.room) out[a.id] = shift(this.site.views.room, a.id);
      else if (this.site && a.id === gardenArea) out[a.id] = shift(this.site.views.garden, a.id);
      else {
        const v = this.areaView(a.id);
        if (v) out[a.id] = v;
      }
    }
    return out;
  }

  /** A view that frames an area's zones and elements (floors when it has none), with the neighbours around. */
  private areaView(area: string): ViewSpec | null {
    const info = this.info!;
    const box = new THREE.Box3();
    for (const z of info.zones) if (z.area === area) box.expandByPoint(this.toRender(z.pos));
    for (const el of info.elements) {
      if (el.area !== area) continue;
      const p = this.toRender(el.pos);
      box.expandByPoint(p);
      box.expandByPoint(p.clone().add(new THREE.Vector3(0, 2, 0)));
    }
    if (box.isEmpty()) for (const f of info.floors) if (f.area === area) for (const [x, z] of f.polygon) box.expandByPoint(this.toRender([x, f.y, z]));
    if (box.isEmpty()) return null;
    box.expandByScalar(1.5);
    const c = box.getCenter(new THREE.Vector3());
    const bounds: THREE.Vector3[] = [];
    for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) bounds.push(new THREE.Vector3(x, y, z));
    return {
      id: area,
      az: THREE.MathUtils.degToRad(36),
      el: THREE.MathUtils.degToRad(32),
      focus: c.setY(Math.max(0.5, box.min.y + 1)),
      bounds,
      blend: 1,
      wide: 1,
      near: 0.3,
      far: 1600,
      maxDist: 600,
    };
  }

  dispose(): void {
    this.disposed = true;
    this.picks = null;
    for (const b of this.areas.values()) this.disposeBatch(b);
    this.areas.clear();
    this.opts.assets?.release(this.id);
    this.site?.dispose();
    this.site = null;
    for (const g of [this.ground, this.grounds, this.board]) {
      g.traverse((o) => ((o as THREE.Mesh).isMesh || (o as THREE.Line).isLine ? (o as THREE.Mesh).geometry.dispose() : undefined));
    }
    for (const c of [...this.board.children]) if ((c as THREE.Sprite).isSprite) disposeLabel(c as THREE.Sprite);
    for (const m of this.greyMats.values()) m.dispose();
    this.group.removeFromParent();
  }
}

