import * as THREE from 'three';
import { VRMUtils } from '@pixiv/three-vrm';
import { Avatar, type Arrival } from '../character/avatar';
import { loadVRM, tintHair } from '../character/loader';
import { AvatarOverlay, OverlayLayer } from '../character/overlay';
import { avatarCharacter, characterStyle, resolveModelUrls, type CharacterStyle } from '../characters';
import { presentSay } from '../media/present';
import type { SpeechPlayer } from '../media/speech-player';
import {
  PLOT_EDGE,
  plotKey,
  samePlot,
  type Activity,
  type AgentInfo,
  type AgentStatus,
  type ElementMsg,
  type Expression,
  type PlayMsg,
  type PlotId,
  type PlotMsg,
  type ServerMsg,
  type TranscriptItem,
} from '../protocol';
import type { AssetLoader } from './assets';
import { Lighting, outdoorRig, type LightRig } from './lighting';
import { PlotView, plotAt, plotOffset } from './plot-view';
import type { RuntimeQuality } from './quality';
import type { ViewSpec } from './site';
import { REFLECT_LAYER } from './water';

export interface TranscriptEntry {
  /** `note`: a quiet system line (observation started, ...). */
  kind: 'agent' | 'user' | 'note';
  who: string;
  name: string;
  color?: string;
  text: string;
  /** The owner said it into the microphone. */
  voice?: boolean;
  /** Thumbnail (data URL) of a frame shown to the minds. */
  image?: string;
  /** Identity of a server talk item (live or from history), to merge history without duplicates. */
  key?: string;
  /** When it was said (Unix seconds), if known. */
  ts?: number;
  /** For the owner's heard lines: the characters it was addressed to (`heard.to`, browser ids). */
  to?: string[];
}

/** An element's event that the page may want to sound or note (the view renders its effect). */
export interface ElementEffect {
  plot: PlotId;
  element: string;
  area: string | null;
  /** The area's kind (`garden`, `room`, ...), if known. */
  areaKind: string | null;
  effect: string | null;
  text: string | null;
  /** The event happened in the plot being shown. */
  inFocus: boolean;
}

export interface WorldViewOptions {
  scene: THREE.Scene;
  camera: THREE.Camera;
  overlays: OverlayLayer;
  onTranscript?: (e: TranscriptEntry) => void;
  /** Recent talk on (re)connect (oldest first): for the transcript only, no bubbles or audio. */
  onHistory?: (entries: TranscriptEntry[]) => void;
  onDaylight?: (d: number, iso?: string) => void;
  /** The focus plot's areas or views changed (or the focus moved): rebuild the buttons and viewpoints. */
  onLayout?: () => void;
  /** A `play` message: synthesize it (the view only animates). */
  onPlay?: (msg: PlayMsg) => void;
  /** An element event (sounds and transcript notes belong to the page). */
  onEffect?: (e: ElementEffect) => void;
  /** Who is in which area of the focus plot changed (presence ids per area). */
  onAreas?: (members: Record<string, string[]>) => void;
  /** One of this house's minds walked from the focus plot into another one. */
  onFollow?: (plot: PlotId) => void;
  /** Renderer, for the pond's reflection pass. */
  renderer?: THREE.WebGLRenderer | null;
  /** A fresh world (connect, focus change): stop transient playback (music). */
  onReset?: () => void;
  /** Model loading progress: still loading, standing in with the placeholder, failed entirely. */
  onModels?: (state: { loading: string[]; placeholders: string[]; failed: string[] }) => void;
  /** Fixed daylight (testing); ignores server time. */
  daylightOverride?: number | null;
  /** Plays `say` audio with lip sync (when the viewer turned audio on). */
  speech?: SpeechPlayer | null;
  /** Absolute URL for a server path such as "/audio/<id>.mp3". */
  resolveUrl?: (path: string) => string;
  /** Asset packages ([X-31]); null: vocabulary only. */
  assets?: AssetLoader | null;
}

interface AgentView {
  id: string;
  style: CharacterStyle;
  info: AgentInfo;
  /** Key of the plot the character is in. */
  plot: string;
  avatar: Avatar | null;
  /** Moves the avatar up and down with the floor (engawa, garden, bridge). */
  carrier: THREE.Group;
  overlay: AvatarOverlay;
  zone: string | null;
  /**
   * Instrument or object use in progress. Its clock starts when the character
   * arrives (the avatar defers the activity until the walk ends), so a long
   * walk does not eat a short piece.
   */
  activity: { name: Activity; seconds: number; until: number } | null;
  slot: number;
  /** server-requested look persists until the next move */
  serverLook: boolean;
  /** temporary glance (at a speaker) and when it ends */
  glanceUntil: number;
  disposed: boolean;
  model: 'loading' | 'ready' | 'failed';
  /** No avatar: a generic figure (not a missing model). */
  generic: boolean;
  /** Stood somewhere yet (a presence whose plot has not arrived stays hidden). */
  placed: boolean;
}

/** View id of the map (area ids cannot contain '@'). */
export const MAP_VIEW = '@map';
/** A character this close to her arrival point in a newly entered plot walks there; farther away she appears. */
const WALK_IN_RANGE = 14;
/** The 3x3 window around the focus plot. */
const WINDOW = 1;
/**
 * Characters drawn besides this house's own minds. Each is a VRM of its own
 * (several MB, a skeleton and morphs), and anyone may walk into a plot next
 * door; presences past this are known by name (transcript) but not drawn.
 */
const MAX_FIGURES = 12;
/** Presences remembered at all (nine plots of up to 320). */
const MAX_PRESENCES = 9 * 320;

/** Renders the world: the plots of the 3x3 window around the focus, and every presence in them. */
export class WorldView {
  home: PlotId = [0, 0];
  focus: PlotId = [0, 0];
  you: { key: string; name: string } | null = null;
  readonly plots = new Map<string, PlotView>();
  readonly lighting = new Lighting();
  private readonly agents = new Map<string, AgentView>();
  /** Every presence by id, windows included (names for the transcript). */
  private readonly presences = new Map<string, { info: AgentInfo; plot: string }>();
  private daylight = 1;
  private blend = 0;
  private wide = 0;
  private map = 0;
  private viewId = '';
  private areaKey = '';
  private pixelScale = 0;
  private pendingHistory: TranscriptItem[] | null = null;
  /**
   * The mind the window watches: the first of this house's minds the Gateway
   * lists in the focus plot (the house's primary mind, design §7.5). When she
   * walks on into another plot, the window follows.
   */
  private primary: string | null = null;
  /** The primary mind's `left` from the focus plot came before her `joined` elsewhere (a server that sends them in
   * that order): the `joined` that follows still moves the window. */
  private primaryLeftFocus = false;
  /**
   * Presences whose plot this connection has seen (a `joined`, or a snapshot
   * that listed them). For these, only `joined` moves them between plots; a
   * presence not seen since a reconnect may be moved by any snapshot, since
   * it may have travelled while the window was disconnected.
   */
  private readonly seen = new Set<string>();
  /** Bumped when a character is drawn or removed (cheap change detection for per-frame users, XR). */
  private version = 0;
  /** The focus plot's view, cached for per-ray queries (no string keys per step). */
  private focusCache: PlotView | null = null;
  private roofOverride: number | null = null;

  constructor(private readonly opts: WorldViewOptions) {
    opts.scene.add(this.lighting.group);
    this.lighting.onSky((...sky) => {
      for (const p of this.plots.values()) p.setSky(...sky);
    });
  }

  /**
   * One monotonic clock (seconds) for everything timed by the server's music
   * and uses: the same clock as the audio scheduling, and it keeps running when
   * the tab is hidden and frames stop (the audio does too).
   */
  private now(): number {
    return performance.now() / 1000;
  }

  get focusKey(): string {
    return plotKey(this.focus);
  }

  get focusPlot(): PlotView | undefined {
    return this.plots.get(this.focusKey);
  }

  get agentIds(): string[] {
    return [...this.agents.keys()];
  }

  /** Changes whenever a character is added or removed. */
  get agentsVersion(): number {
    return this.version;
  }

  /** The DOM overlay of a drawn character (its name tag, status and bubble), if she exists. */
  overlayOf(id: string): AvatarOverlay | null {
    return this.agents.get(id)?.overlay ?? null;
  }

  /** The area a drawn character is in or heading to (by her zone), null when unknown. */
  agentArea(id: string): string | null {
    const a = this.agents.get(id);
    return a ? this.areaOf(a) : null;
  }

  /** The key of the plot a drawn character is in, null when not drawn. */
  agentPlot(id: string): string | null {
    return this.agents.get(id)?.plot ?? null;
  }

  /** Whether a character is drawn now (placed in a plot being shown). */
  agentShown(id: string): boolean {
    const a = this.agents.get(id);
    return !!a && a.carrier.visible && !!a.avatar;
  }

  /**
   * The character looks at the viewer (the camera: the owner's head while
   * immersed) for a few seconds, unless the server set her gaze or she is
   * walking, asleep or at the computer. Returns whether she does.
   */
  glanceAtViewer(id: string, seconds: number): boolean {
    const a = this.agents.get(id);
    const av = a?.avatar;
    if (!a || !av || a.serverLook || av.isWalking || av.currentStatus === 'sleeping' || av.currentStatus === 'working') return false;
    av.look(this.opts.camera);
    a.glanceUntil = this.now() + seconds;
    return true;
  }

  /** The focus plot's view, like `focusPlot` but cached (cheap enough for every step of a ray march). */
  focusView(): PlotView | null {
    const c = this.focusCache;
    if (c && !c.isDisposed && samePlot(c.id, this.focus)) return c;
    return (this.focusCache = this.focusPlot ?? null);
  }

  /** The plot view whose column holds a render-frame point (the focus plot first). */
  private plotViewAt(x: number, z: number): PlotView | null {
    const f = this.focusView();
    if (f?.containsXZ(x, z)) return f;
    for (const p of this.plots.values()) if (p.containsXZ(x, z)) return p;
    return null;
  }

  /** Walking surface height at a render-frame point (0 off every plot). */
  floorY(x: number, z: number): number {
    return this.plotViewAt(x, z)?.floorY(x, z) ?? 0;
  }

  /** The area at a render-frame point, by geometry, in whichever plot holds it. */
  areaAt(x: number, z: number): string | null {
    return this.plotViewAt(x, z)?.areaAt(x, z) ?? null;
  }

  /** Fix the house roof in every plot (a ceiling while immersed); null: it follows the view again. */
  setRoofOverride(k: number | null): void {
    this.roofOverride = k;
    for (const p of this.plots.values()) p.setRoofOverride(k);
  }

  avatarOf(id: string): Avatar | null {
    return this.agents.get(id)?.avatar ?? this.findByName(id)?.avatar ?? null;
  }

  /** A drawn character by id or (for debugging, ?focus=sora) by name or avatar. */
  private findByName(name: string): AgentView | undefined {
    for (const a of this.agents.values()) if (a.info.name === name || avatarCharacter(a.info.avatar) === name) return a;
    return undefined;
  }

  presence(id: string): AgentInfo | undefined {
    return this.agents.get(id)?.info ?? this.presences.get(id)?.info;
  }

  /** Name and accent colour of a presence (area buttons, transcript). */
  memberStyle(id: string): { name: string; color: string } {
    const a = this.agents.get(id);
    if (a) return { name: a.info.name, color: a.style.color };
    const info = this.presences.get(id)?.info;
    return { name: info?.name ?? id, color: characterStyle(avatarCharacter(info?.avatar) ?? id).color };
  }

  /** A new connection to the house: what was known of presences may be out of date. */
  newConnection(): void {
    this.seen.clear();
  }

  /** Forget every plot and presence (the placeholder world gives way to the server's). */
  reset(): void {
    this.seen.clear();
    for (const key of [...this.plots.keys()]) this.dropPlot(key);
    for (const a of [...this.agents.values()]) this.removeAgent(a);
    this.presences.clear();
    this.areaKey = '';
  }

  setDaylight(d: number, iso?: string): void {
    const v = this.opts.daylightOverride ?? d;
    this.daylight = v;
    this.lighting.setDaylight(v);
    this.opts.onDaylight?.(v, iso);
  }

  setQuality(q: RuntimeQuality): void {
    this.lighting.setQuality(q);
    for (const p of this.plots.values()) p.site?.setQuality(q);
  }

  setPixelScale(px: number): void {
    this.pixelScale = px;
    for (const p of this.plots.values()) p.setPixelScale(px);
  }

  // ---- messages ------------------------------------------------------------------

  handle(msg: ServerMsg): void {
    switch (msg.type) {
      case 'world':
        this.world(msg.home, msg.focus, msg.you);
        if (msg.time) this.setDaylight(msg.time.daylight, msg.time.iso);
        // the talk comes before the plots: name its speakers once the focus plot's presences are known
        if (Array.isArray(msg.transcript)) this.pendingHistory = msg.transcript;
        if (this.focusPlot?.info) this.flushHistory();
        break;
      case 'plot':
        this.plotMsg(msg);
        break;
      case 'unplot':
        this.dropPlot(plotKey(msg.plot));
        break;
      case 'joined': {
        const p = this.plots.get(plotKey(msg.plot));
        // a window with none of the house's minds watches the first one to come in
        if (p?.key === this.focusKey && !this.primary && msg.agent.mine && !msg.agent.window) this.primary = msg.agent.id;
        if (p) this.upsertAgent(p, msg.agent, true);
        this.reportAreas();
        break;
      }
      case 'left': {
        const a = this.agents.get(msg.agent);
        // entering the new plot comes first ([X-19]): a late `left` from the old one is old news
        if (a && a.plot === plotKey(msg.plot)) {
          if (a.id === this.primary && a.plot === this.focusKey) this.primaryLeftFocus = true;
          this.removeAgent(a);
        } else if (!a && this.presences.get(msg.agent)?.plot === plotKey(msg.plot)) this.presences.delete(msg.agent);
        this.reportAreas();
        break;
      }
      case 'move':
        this.move(msg.agent, plotKey(msg.plot), msg.to);
        break;
      case 'look':
        this.look(msg.agent, msg.target);
        break;
      case 'say':
        this.say(msg.agent, msg.plot, msg.text, msg.audio, msg.tone);
        break;
      case 'emote': {
        const a = this.agents.get(msg.agent);
        if (!a) break;
        if (msg.expression) a.info.expression = msg.expression;
        a.avatar?.emote(msg.expression, msg.gesture);
        break;
      }
      case 'status':
        this.setStatus(msg.agent, msg.status);
        break;
      case 'element':
        this.element(msg);
        break;
      case 'play':
        this.play(msg);
        break;
      case 'user_said':
      case 'heard':
        this.opts.onTranscript?.(this.historyEntry(msg));
        this.glanceAll(this.opts.camera, 2.5);
        break;
      case 'time':
        this.setDaylight(msg.daylight, msg.iso);
        break;
    }
  }

  /** Where the house is and which plot the window shows. A new home moves the render frame: start over. */
  private world(home: PlotId, focus: PlotId, you: { key: string; name: string }): void {
    this.you = you;
    if (!samePlot(home, this.home)) {
      for (const key of [...this.plots.keys()]) this.dropPlot(key);
      this.home = [home[0], home[1]];
    }
    const moved = !samePlot(focus, this.focus);
    this.focus = [focus[0], focus[1]];
    if (moved) this.primaryLeftFocus = false;
    // plots outside the new window go (the server sends `unplot` too)
    for (const [key, p] of [...this.plots]) if (!this.inWindow(p.id)) this.dropPlot(key);
    this.resetTransient();
    if (moved) console.info(`[world] focus: (${this.focusKey})`);
    this.applyModes();
    this.updateRigs();
    this.opts.onLayout?.();
    this.reportAreas();
  }

  /** Whether a plot is in the 3x3 window around the focus. */
  private inWindow(plot: PlotId): boolean {
    return Math.abs(plot[0] - this.focus[0]) <= WINDOW && Math.abs(plot[1] - this.focus[1]) <= WINDOW;
  }

  private plotMsg(msg: PlotMsg): void {
    // a plot outside the window (a late message from before the focus moved) would never get its `unplot`
    if (!this.inWindow(msg.plot)) return;
    const key = plotKey(msg.plot);
    let p = this.plots.get(key);
    if (!p) {
      p = new PlotView(msg.plot, { home: this.home, renderer: this.opts.renderer ?? null, assets: this.opts.assets ?? null });
      this.plots.set(key, p);
      this.opts.scene.add(p.group);
      p.setMode(key === this.focusKey, this.wide, this.blend, this.map);
      if (this.roofOverride !== null) p.setRoofOverride(this.roofOverride);
      if (this.pixelScale) p.setPixelScale(this.pixelScale);
      this.lighting.apply(); // gives the new plot the sky
    }
    const changed = p.apply(msg);
    if (msg.presences) this.reconcilePlot(p, msg.presences);
    if (key === this.focusKey) this.flushHistory();
    if (changed) {
      // characters who had nowhere to stand (their plot had no information yet) appear now
      for (const a of this.agents.values()) if (a.plot === key && a.avatar && !a.placed) this.placeAt(a);
      if (key === this.focusKey) {
        this.updateRigs();
        this.opts.onLayout?.();
      }
    }
    this.reportAreas();
  }

  private flushHistory(): void {
    const items = this.pendingHistory;
    if (!items) return;
    this.pendingHistory = null;
    this.opts.onHistory?.(items.map((t) => this.historyEntry(t)));
  }

  private dropPlot(key: string): void {
    const p = this.plots.get(key);
    if (!p) return;
    for (const a of [...this.agents.values()]) if (a.plot === key) this.removeAgent(a);
    for (const [id, pr] of this.presences) if (pr.plot === key) this.presences.delete(id);
    p.dispose();
    this.plots.delete(key);
  }

  /** Forget activities, gaze overrides and playback that a fresh world makes stale. */
  private resetTransient(): void {
    for (const a of this.agents.values()) {
      a.activity = null;
      a.serverLook = false;
      a.glanceUntil = 0;
      a.avatar?.setActivity(null);
      a.avatar?.look(null);
    }
    for (const p of this.plots.values()) p.stopPlaying();
    this.updateHandsBusy();
    this.opts.onReset?.();
  }

  // ---- views -------------------------------------------------------------------------

  /** Viewpoints: the focus plot's areas, and the map of the 3x3 window. */
  views(): Record<string, ViewSpec> {
    const out = this.focusPlot?.views() ?? (Object.create(null) as Record<string, ViewSpec>);
    out[MAP_VIEW] = this.mapView();
    return out;
  }

  private mapView(): ViewSpec {
    const c = plotOffset(this.focus, this.home);
    const r = PLOT_EDGE * (WINDOW + 0.5);
    const bounds: THREE.Vector3[] = [];
    for (const x of [-r, r]) for (const z of [-r, r]) for (const y of [0, 12]) bounds.push(new THREE.Vector3(c.x + x, y, c.z + z));
    return {
      id: MAP_VIEW,
      az: THREE.MathUtils.degToRad(30),
      el: THREE.MathUtils.degToRad(52),
      focus: c.clone(),
      bounds,
      blend: 1,
      wide: 1,
      map: 1,
      near: 2,
      far: 6000,
      maxDist: 3000,
    };
  }

  /** The plot under a render-frame point on the ground (map clicks). */
  plotAt(x: number, z: number): PlotId {
    return plotAt(x, z, this.home);
  }

  /** The camera moved between views: blend 0..1 (studio .. garden), wide 0..1 (neighbours), map 0..1 (plot boards). */
  setViewBlend(blend: number, wide: number, map = 0): void {
    this.blend = blend;
    this.wide = wide;
    this.map = map;
    this.lighting.setBlend(blend);
    this.applyModes();
  }

  /** Which view the camera shows (an area id, or the map): characters elsewhere get a faded tag. */
  setView(id: string): void {
    this.viewId = id;
    this.updateRigs();
    this.markAway();
  }

  private applyModes(): void {
    for (const [key, p] of this.plots) p.setMode(key === this.focusKey, this.wide, this.blend, this.map);
  }

  /** Light rigs: the house's own when the focus plot has it, else open air around the view. */
  private updateRigs(): void {
    const p = this.focusPlot;
    const site = p?.site;
    if (p && site) {
      const o = p.offset.clone().add(p.siteOrigin);
      const shift = (r: LightRig): LightRig => ({ ...r, shadowCentre: r.shadowCentre.clone().add(o) });
      this.lighting.setRigs(shift(site.rigs.studio), shift(site.rigs.garden));
      return;
    }
    const v = this.views()[this.viewId];
    const centre = v && this.viewId !== MAP_VIEW ? v.focus : plotOffset(this.focus, this.home);
    this.lighting.setRigs(outdoorRig(centre));
  }

  /** The house's minds (drawn) on the plot the window shows. */
  mindsHere(): number {
    let n = 0;
    for (const a of this.agents.values()) if (a.plot === this.focusKey && a.info.mine && !a.info.window) n++;
    return n;
  }

  /** Characters per area of the focus plot, by the zone they are in or heading to (for the area buttons). */
  areaMembers(): Record<string, string[]> {
    // server-chosen keys: no prototype to collide with (an area called "__proto__" is just an area)
    const members = Object.create(null) as Record<string, string[]>;
    const p = this.focusPlot;
    for (const area of p?.info?.areas ?? []) members[area.id] = [];
    for (const a of [...this.agents.values()].sort((x, y) => x.id.localeCompare(y.id))) {
      if (a.plot !== this.focusKey) continue;
      const id = this.areaOf(a);
      if (id) (members[id] ??= []).push(a.id);
    }
    return members;
  }

  private areaOf(a: AgentView): string | null {
    const z = a.zone ? this.plots.get(a.plot)?.zone(a.zone) : undefined;
    return z?.area ?? a.info.area ?? null;
  }

  private markAway(): void {
    for (const a of this.agents.values()) {
      const area = this.areaOf(a);
      a.overlay.setAway(a.plot !== this.focusKey || (this.viewId !== MAP_VIEW && !!this.viewId && area !== this.viewId));
      // only characters out in the house's garden can show in its pond
      const p = this.plots.get(a.plot);
      const reflect = !!p?.site && !!area && p.area(area)?.kind !== 'room';
      if (a.avatar && a.avatar.root.userData.reflect !== reflect) {
        a.avatar.root.userData.reflect = reflect;
        a.avatar.root.traverse((o) => (reflect ? o.layers.enable(REFLECT_LAYER) : o.layers.disable(REFLECT_LAYER)));
      }
    }
  }

  private reportAreas(): void {
    this.markAway();
    const members = this.areaMembers();
    const key = JSON.stringify(members);
    if (key === this.areaKey) return;
    this.areaKey = key;
    this.opts.onAreas?.(members);
  }

  // ---- agents ------------------------------------------------------------------------------

  /** The presences of a plot as its snapshot lists them. */
  private reconcilePlot(p: PlotView, list: AgentInfo[]): void {
    if (p.key === this.focusKey) this.primary = list.find((a) => a.mine && !a.window)?.id ?? this.primary;
    const keep = new Set(list.map((a) => a.id));
    for (const a of [...this.agents.values()]) if (a.plot === p.key && !keep.has(a.id)) this.removeAgent(a);
    for (const [id, pr] of this.presences) if (pr.plot === p.key && !keep.has(id)) this.presences.delete(id);
    for (const info of list) this.upsertAgent(p, info, false);
    this.reportModels();
  }

  private upsertAgent(p: PlotView, info: AgentInfo, joined: boolean): void {
    const existing = this.agents.get(info.id);
    // only `joined` moves a presence between plots: a snapshot of her old plot taken before she left
    // (enter first, leave after, [X-19]) must not pull her back
    const known = existing?.plot ?? this.presences.get(info.id)?.plot;
    if (!joined && known && known !== p.key && this.seen.has(info.id)) return;
    if (!known && this.presences.size >= MAX_PRESENCES) return; // a flood of strangers: not even remembered
    this.seen.add(info.id);
    if (info.window && existing) this.removeAgent(existing);
    this.presences.set(info.id, { info, plot: p.key });
    if (info.window) return; // the owner's window: present, never drawn
    if (!existing && !info.mine && this.figures() >= MAX_FIGURES) return; // known by name, not drawn
    if (!existing) {
      const a = this.createAgent(info, p.key);
      a.zone = info.zone ?? p.info?.spawn ?? p.zoneList[0]?.id ?? null;
      a.slot = this.takeSlot(a.id, p.key, a.zone);
      this.setStatus(a.id, info.status);
      if (joined && this.primaryLeftFocus && info.id === this.primary && p.key !== this.focusKey) {
        this.primaryLeftFocus = false;
        this.opts.onFollow?.(p.id);
      }
      return;
    }
    const wasFocus = existing.plot === this.focusKey;
    const fresh = { ...existing.info, ...info };
    existing.info = fresh;
    existing.overlay.setName(fresh.name);
    existing.overlay.setAgent(fresh.agent);
    if (existing.plot !== p.key) {
      // walked (or travelled) into another plot: in at its gate, or appearing at its spawn
      existing.plot = p.key;
      existing.zone = info.zone ?? p.info?.spawn ?? null;
      existing.slot = this.takeSlot(existing.id, p.key, existing.zone);
      existing.activity = null;
      existing.serverLook = false;
      const target = existing.zone ? this.arrivalFor(p, existing.zone, existing.slot) : null;
      if (target && existing.avatar && existing.placed && existing.avatar.position.distanceTo(target.pos) < WALK_IN_RANGE) {
        existing.avatar.walkTo([target.pos], target.arrival);
      } else this.placeAt(existing);
      if (joined && wasFocus && existing.id === this.primary) this.opts.onFollow?.(p.id);
    } else if (info.zone && info.zone !== existing.zone) {
      this.move(existing.id, p.key, info.zone);
    }
    existing.avatar?.emote(fresh.expression);
    this.setStatus(existing.id, fresh.status);
  }

  /** Drawn characters that are not this house's minds. */
  private figures(): number {
    let n = 0;
    for (const a of this.agents.values()) if (!a.info.mine) n++;
    return n;
  }

  private createAgent(info: AgentInfo, plot: string): AgentView {
    const character = avatarCharacter(info.avatar);
    const style = characterStyle(character ?? info.id, info.name);
    const overlay = new AvatarOverlay(this.opts.overlays.root, { name: info.name, color: style.color });
    overlay.setAgent(info.agent);
    this.opts.overlays.overlays.add(overlay);
    const carrier = new THREE.Group();
    carrier.name = `carrier:${info.id}`;
    this.opts.scene.add(carrier);
    const view: AgentView = {
      id: info.id,
      style,
      info,
      plot,
      avatar: null,
      carrier,
      overlay,
      zone: info.zone,
      activity: null,
      slot: 0,
      serverLook: false,
      glanceUntil: 0,
      disposed: false,
      model: 'loading',
      generic: !character,
      placed: false,
    };
    this.agents.set(info.id, view);
    this.version++;
    // a declared character is drawn with its local model; no avatar: the generic figure
    const model = character ?? 'placeholder';
    resolveModelUrls(model, model)
      .then((urls) => loadVRM(urls))
      .then((loaded) => {
        if (view.disposed) {
          // removed while loading: free the model instead of abandoning it
          VRMUtils.deepDispose(loaded.vrm.scene);
          return;
        }
        if (loaded.isFallback || /placeholder/.test(loaded.url)) tintHair(loaded.vrm, view.generic ? '#9aa3b5' : style.hair);
        const avatar = new Avatar(loaded, { groundShadow: true });
        avatar.root.name = `agent:${info.id}`;
        view.avatar = avatar;
        this.version++; // she can be picked, faced and labelled now
        overlay.attach(avatar);
        carrier.add(avatar.root);
        this.placeAt(view);
        this.markAway();
        avatar.emote(view.info.expression ?? 'neutral');
        avatar.setStatus(view.info.status ?? 'idle');
        view.model = 'ready';
        this.updateHandsBusy();
        this.reportModels();
      })
      .catch((err) => {
        view.model = 'failed';
        console.error(`[world] could not load a model for ${info.name}:`, err);
        this.reportModels();
      });
    this.reportModels();
    return view;
  }

  private removeAgent(a: AgentView): void {
    a.disposed = true;
    a.avatar?.dispose();
    a.carrier.removeFromParent();
    this.opts.overlays.overlays.delete(a.overlay);
    a.overlay.dispose();
    this.agents.delete(a.id);
    this.presences.delete(a.id);
    this.version++;
    this.reportModels();
  }

  private reportModels(): void {
    const all = [...this.agents.values()];
    this.opts.onModels?.({
      loading: all.filter((a) => a.model === 'loading').map((a) => a.info.name),
      placeholders: all.filter((a) => a.avatar?.isPlaceholder && !a.generic).map((a) => avatarCharacter(a.info.avatar) ?? a.info.name),
      failed: all.filter((a) => a.model === 'failed').map((a) => a.info.name),
    });
  }

  /** Slot preference: centre first, then alternating sides. */
  private slotOffset(spacing: number, slot: number): number {
    if (slot === 0) return 0;
    const k = Math.ceil(slot / 2);
    return (slot % 2 ? 1 : -1) * k * spacing;
  }

  private takeSlot(agentId: string, plot: string, zoneId: string | null): number {
    const zone = zoneId ? this.plots.get(plot)?.zone(zoneId) : undefined;
    const max = zone?.slots ?? 2;
    const used = new Set([...this.agents.values()].filter((a) => a.id !== agentId && a.plot === plot && a.zone === zoneId).map((a) => a.slot));
    for (let s = 0; s < Math.max(max, used.size + 1); s++) if (!used.has(s)) return s;
    return used.size;
  }

  /** Where an agent should stand / sit in a zone, given its slot (render frame). */
  private arrivalFor(p: PlotView, zoneId: string, slot: number): { pos: THREE.Vector3; arrival: Arrival } | null {
    const zone = p.zone(zoneId);
    if (!zone) return null;
    const pos = p.toRender(zone.pos).setY(0);
    const face = p.toRender(zone.face);
    const dir = new THREE.Vector3(face.x - pos.x, 0, face.z - pos.z).normalize();
    const right = new THREE.Vector3(-dir.z, 0, dir.x);
    const off = right.multiplyScalar(this.slotOffset(zone.slot_spacing ?? 0.55, slot));
    pos.add(off);
    face.add(off);
    const arrival: Arrival = { face, hands: zone.hands };
    if (zone.posture === 'sit' && zone.seat) arrival.seat = p.toRender(zone.seat).add(off);
    return { pos, arrival };
  }

  private placeAt(a: AgentView): void {
    const p = this.plots.get(a.plot);
    const target = p && a.zone ? this.arrivalFor(p, a.zone, a.slot) : null;
    if (!target || !a.avatar || !p) return;
    a.placed = true;
    a.avatar.teleport(target.pos, target.arrival);
    const pos = a.avatar.position;
    a.carrier.position.y = p.floorY(pos.x, pos.z);
  }

  private move(agentId: string, plot: string, zoneId: string): void {
    const a = this.agents.get(agentId);
    const p = this.plots.get(plot);
    if (!a || !p) return;
    if (!p.zone(zoneId)) {
      console.warn('[world] move to unknown zone', zoneId);
      return;
    }
    if (a.plot !== plot) {
      // a move in a plot we did not see her enter: she is there now
      a.plot = plot;
      a.zone = zoneId;
      a.slot = this.takeSlot(agentId, plot, zoneId);
      this.placeAt(a);
      this.reportAreas();
      return;
    }
    if (a.zone === zoneId && a.avatar && !a.avatar.isWalking) return; // already there
    const from = a.zone;
    a.zone = zoneId;
    a.info.zone = zoneId;
    a.slot = this.takeSlot(agentId, plot, zoneId);
    a.activity = null; // a new walk ends whatever she was doing (the avatar stops it too)
    a.serverLook = false;
    a.glanceUntil = 0;
    const target = this.arrivalFor(p, zoneId, a.slot);
    if (!target || !a.avatar) return;
    if (!a.placed) return this.placeAt(a); // nowhere to walk from yet
    a.avatar.walkTo(p.path(a.avatar.position, from, zoneId, target.pos), target.arrival);
    this.updateHandsBusy();
    this.reportAreas();
  }

  private resolveTarget(target: string, self: AgentView): THREE.Vector3 | THREE.Object3D | (() => THREE.Vector3 | null) | null {
    if (target === 'viewer') return this.opts.camera;
    const other = this.agents.get(target);
    if (other && other !== self) {
      const v = new THREE.Vector3();
      return () => (other.avatar ? other.avatar.getHeadAnchor(v, -0.08) : null);
    }
    const p = this.plots.get(self.plot);
    if (!p) return null;
    const anchor = p.anchor(target);
    if (anchor) return anchor;
    const zone = p.zone(target);
    if (zone) {
      const el = p.info?.elements.find((e) => e.zone === zone.id);
      return (el && p.anchor(el.id)) ?? p.toRender(zone.face);
    }
    return null;
  }

  private look(agentId: string, target: string | null): void {
    const a = this.agents.get(agentId);
    if (!a?.avatar) return;
    if (!target) {
      a.serverLook = false;
      a.avatar.look(null);
      return;
    }
    const t = this.resolveTarget(target, a);
    if (!t) return;
    a.serverLook = true;
    a.glanceUntil = 0;
    a.avatar.look(t);
    // turn the body when the target is well off to the side
    const p = t instanceof THREE.Vector3 ? t : t instanceof THREE.Object3D ? t.getWorldPosition(new THREE.Vector3()) : t();
    if (p) {
      const pos = a.avatar.position;
      const yawTo = Math.atan2(p.x - pos.x, p.z - pos.z);
      const fwd = a.avatar.root.rotation.y;
      if (Math.abs(Math.atan2(Math.sin(yawTo - fwd), Math.cos(yawTo - fwd))) > 1.1) a.avatar.turnToward(p);
    }
  }

  /** Transcript line for a talk item (live message or history). Lines from other plots name their plot. */
  private historyEntry(t: TranscriptItem): TranscriptEntry {
    const where = t.plot && !samePlot(t.plot, this.focus) ? ` · (${plotKey(t.plot)})` : '';
    if (t.type === 'say') {
      const info = this.presence(t.agent);
      const a = this.agents.get(t.agent);
      if (info?.window) return { kind: 'user', who: 'user', name: (info.name || '你') + where, text: t.text, key: talkKey(t), ts: t.ts };
      const name = info?.name ?? t.name ?? t.agent;
      // her own colour even before her plot arrived: the Gateway names a house mind's avatar with her line
      const avatar = info?.avatar ?? (t.type === 'say' ? t.avatar : undefined);
      const color = (a?.style ?? characterStyle(avatarCharacter(avatar) ?? t.agent, name)).color;
      return { kind: 'agent', who: t.agent, name: name + where, color, text: t.text, key: talkKey(t), ts: t.ts };
    }
    const e: TranscriptEntry = { kind: 'user', who: 'user', name: (t.from || '你') + where, text: t.text, voice: t.type === 'heard', key: talkKey(t), ts: t.ts };
    if (t.type === 'heard' && t.to?.length) e.to = [...t.to];
    return e;
  }

  private say(agentId: string, plot: PlotId, text: string, audio?: string, tone?: string): void {
    const a = this.agents.get(agentId);
    this.opts.onTranscript?.(this.historyEntry({ type: 'say', agent: agentId, text, plot }));
    if (!a) return;
    // the bubble's look follows the tone (styled in ui/tones.css; mirrored by the XR labels)
    a.overlay.setTone(tone);
    const url = audio ? (this.opts.resolveUrl?.(audio) ?? audio) : null;
    // one queue for all speech: lines from different areas play one after another
    presentSay(
      a,
      text,
      url,
      this.opts.speech ?? null,
      (timing) => {
        // the others in her plot glance at whoever is talking
        const speaker = a.avatar;
        if (!speaker) return;
        const v = new THREE.Vector3();
        for (const o of this.agents.values()) {
          if (o === a || o.plot !== a.plot || !o.avatar || o.serverLook || o.avatar.isWalking || o.avatar.currentStatus === 'sleeping' || o.avatar.currentStatus === 'working') continue;
          o.avatar.look(() => speaker.getHeadAnchor(v, -0.08));
          o.glanceUntil = this.now() + Math.min(6, timing.revealMs / 1000 + 1.5);
        }
      },
      'speech',
    );
  }

  private glanceAll(target: THREE.Object3D, seconds: number): void {
    for (const o of this.agents.values()) {
      if (o.plot !== this.focusKey || !o.avatar || o.serverLook || o.avatar.isWalking || o.avatar.currentStatus === 'sleeping') continue;
      o.avatar.look(target);
      o.glanceUntil = this.now() + seconds;
    }
  }

  private setStatus(agentId: string, status: AgentStatus): void {
    const a = this.agents.get(agentId);
    if (!a) return;
    a.info.status = status;
    a.overlay.setStatus(status);
    a.avatar?.setStatus(status);
  }

  private element(msg: ElementMsg): void {
    const key = plotKey(msg.plot);
    const p = this.plots.get(key);
    if (!p) return;
    const el = p.element(msg.id);
    // who did it: the actor, else whoever stands at the element (a timer's event has no actor)
    const who = (msg.agent && this.agents.get(msg.agent)) || (el?.zone ? [...this.agents.values()].find((a) => a.plot === key && a.zone === el.zone) : undefined);
    const effect = msg.event?.effect;
    const activity = p.elementChanged(msg.id, msg.state, effect && effect !== 'none' ? effect : undefined, who?.avatar ? who.avatar.position.clone() : null);
    if (activity && who && (msg.agent || effect)) this.briefActivity(who.id, activity[0], activity[1]);
    this.updateHandsBusy();
    if (msg.event) {
      const area = el?.area ?? null;
      this.opts.onEffect?.({
        plot: msg.plot,
        element: msg.id,
        area,
        areaKind: (area && p.area(area)?.kind) || null,
        effect: effect ?? null,
        text: msg.event.text ?? null,
        inFocus: key === this.focusKey,
      });
    }
  }

  /** Show an activity (feeding, lighting) for a few seconds. */
  private briefActivity(agentId: string, name: Activity, seconds: number): void {
    const a = this.agents.get(agentId);
    if (!a) return;
    a.activity = { name, seconds, until: Infinity };
    a.avatar?.setActivity(name);
    this.updateHandsBusy();
  }

  /** A character plays: notes rise from the instrument and the character plays along (audio is the page's). */
  private play(msg: PlayMsg): void {
    const seconds = Math.max(0.5, (msg.duration_ms ?? 0) / 1000);
    const a = this.agents.get(msg.agent);
    const key = msg.plot ? plotKey(msg.plot) : a?.plot;
    const p = key ? this.plots.get(key) : undefined;
    const el = p?.instrumentElement(msg.element, msg.instrument);
    if (p && el) p.play(el, seconds, this.now());
    if (a) {
      const name: Activity = msg.instrument === 'koto' ? 'koto' : 'piano';
      a.activity = { name, seconds, until: Infinity };
      a.avatar?.setActivity(name);
      this.updateHandsBusy();
    }
    this.opts.onPlay?.(msg);
  }

  /** Whoever stands at an instrument plays when it says it's playing. */
  private updateHandsBusy(): void {
    const busy = new Map<string, Set<string>>();
    for (const [key, p] of this.plots) busy.set(key, p.busyZones());
    for (const a of this.agents.values()) {
      const playing = a.activity?.name === 'piano' || a.activity?.name === 'koto';
      a.avatar?.setHandsBusy((!!a.zone && !!busy.get(a.plot)?.has(a.zone)) || playing);
    }
  }

  // ---- frame ----------------------------------------------------------------------------------

  update(dt: number): void {
    const now = this.now();
    const walkers: THREE.Vector3[] = [];
    for (const a of this.agents.values()) {
      const p = this.plots.get(a.plot);
      const shown = !!p?.visible && a.placed;
      a.carrier.visible = shown;
      a.overlay.hidden = !shown;
      if (a.glanceUntil && now > a.glanceUntil) {
        a.glanceUntil = 0;
        if (!a.serverLook) a.avatar?.look(null);
      }
      const av = a.avatar;
      if (a.activity && a.activity.until === Infinity && !av?.isWalking) a.activity.until = now + a.activity.seconds;
      if (a.activity && now > a.activity.until) {
        a.activity = null;
        av?.setActivity(null);
        this.updateHandsBusy();
      }
      if (av && p) {
        av.update(dt);
        const pos = av.position;
        const y = p.floorY(pos.x, pos.z);
        const c = a.carrier.position;
        c.y += (y - c.y) * (1 - Math.exp(-14 * dt));
        if (av.isWalking) walkers.push(pos);
      }
    }
    for (const p of this.plots.values()) p.update(dt, now, this.opts.camera, walkers);
  }

  /** Expression currently shown for an agent (for tests/debug). */
  expressionOf(id: string): Expression | undefined {
    return this.agents.get(id)?.info.expression;
  }

  /** Daylight now (after any override). */
  get currentDaylight(): number {
    return this.daylight;
  }
}

/** Identity of a talk item for de-duplicating history against lines already shown. */
export function talkKey(t: TranscriptItem): string {
  return t.type === 'say' ? `say|${t.agent}|${t.text}` : `${t.type}|${t.from ?? ''}|${t.text}`;
}
