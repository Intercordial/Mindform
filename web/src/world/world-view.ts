import * as THREE from 'three';
import { VRMUtils } from '@pixiv/three-vrm';
import { Avatar, type Arrival } from '../character/avatar';
import { loadVRM, tintHair } from '../character/loader';
import { AvatarOverlay, OverlayLayer } from '../character/overlay';
import { characterStyle, resolveModelUrls, type CharacterStyle } from '../characters';
import { presentSay } from '../media/present';
import type { SpeechPlayer } from '../media/speech-player';
import type { Activity, AgentInfo, AgentStatus, AmbientMsg, Expression, Layout, PlayMsg, ServerMsg, TranscriptItem, Zone } from '../protocol';
import { buildStage, type Stage } from './stage';
import { REFLECT_LAYER } from './water';

/** Area of a zone (zones without one belong to the first area). */
export function zoneArea(layout: Layout, zoneId: string): string {
  const z = layout.zones.find((zz) => zz.id === zoneId);
  return z?.area ?? layout.areas?.[0]?.id ?? 'studio';
}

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
  /** Identity of a server talk item (live or from a snapshot), to merge snapshot history without duplicates. */
  key?: string;
  /** When it was said (Unix seconds), if known. */
  ts?: number;
  /** For the owner's heard lines: the characters it was addressed to (`heard.to`). */
  to?: string[];
}

export interface WorldViewOptions {
  scene: THREE.Scene;
  camera: THREE.Camera;
  overlays: OverlayLayer;
  onTranscript?: (e: TranscriptEntry) => void;
  /** Recent talk from a snapshot (oldest first): for the transcript only, no bubbles or audio. */
  onHistory?: (entries: TranscriptEntry[]) => void;
  onDaylight?: (d: number, iso?: string) => void;
  onLayout?: (layout: Layout, stage: Stage) => void;
  /** A `play` message: synthesize it (the view only animates). */
  onPlay?: (msg: PlayMsg) => void;
  /** An `ambient` message (the view renders the effect; sounds belong to the page). */
  onAmbient?: (msg: AmbientMsg) => void;
  /** Who is in which area changed (agent ids per area). */
  onAreas?: (members: Record<string, string[]>) => void;
  /** Renderer, for the pond's reflection pass. */
  renderer?: THREE.WebGLRenderer | null;
  /** An authoritative snapshot replaced the world state: stop transient playback (music). */
  onReset?: () => void;
  /** Model loading progress: still loading, standing in with the placeholder, failed entirely. */
  onModels?: (state: { loading: string[]; placeholders: string[]; failed: string[] }) => void;
  /** Fixed daylight (testing); ignores server time. */
  daylightOverride?: number | null;
  /** Plays `say` audio with lip sync (when the viewer turned audio on). */
  speech?: SpeechPlayer | null;
  /** Absolute URL for a server path such as "/audio/<id>.mp3". */
  resolveUrl?: (path: string) => string;
}

interface AgentView {
  id: string;
  style: CharacterStyle;
  info: AgentInfo;
  avatar: Avatar | null;
  /** Moves the avatar up and down with the floor (engawa, garden, bridge). */
  carrier: THREE.Group;
  overlay: AvatarOverlay;
  zone: string;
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
}

/** Renders the world state: studio, garden and agents, driven by protocol messages. */
export class WorldView {
  layout: Layout;
  stage: Stage;
  private agents = new Map<string, AgentView>();
  private daylight = 1;
  private keyboardPlaying = false;
  /** Instruments sounding now (from `play`), and until when (seconds on the wall clock, see `now`). */
  private playingUntil = { piano: 0, koto: 0 };
  /** Latest object states (kept apart from the layout so layouts compare cleanly). */
  private objectState = new Map<string, Record<string, unknown>>();
  private areaKey = '';
  /** The area the camera shows: characters elsewhere get a faded tag. */
  private viewArea = '';
  /** Bumped when a character is added or removed (cheap change detection for per-frame users). */
  private version = 0;

  constructor(private readonly opts: WorldViewOptions, layout: Layout) {
    this.layout = layout;
    this.stage = buildStage(layout, opts.renderer ?? null);
    opts.scene.add(this.stage.group);
    this.reconcileObjects([]);
    opts.onLayout?.(layout, this.stage);
  }

  /**
   * One monotonic clock (seconds) for everything timed by the server's music
   * and uses: the same clock as the audio scheduling, and it keeps running when
   * the tab is hidden and frames stop (the audio does too).
   */
  private now(): number {
    return performance.now() / 1000;
  }

  get agentIds(): string[] {
    return [...this.agents.keys()];
  }

  avatarOf(id: string): Avatar | null {
    return this.agents.get(id)?.avatar ?? null;
  }

  /** Changes whenever a character is added or removed. */
  get agentsVersion(): number {
    return this.version;
  }

  /** The DOM overlay of a character (its name, colour and what it shows), if she exists. */
  overlayOf(id: string): AvatarOverlay | null {
    return this.agents.get(id)?.overlay ?? null;
  }

  /** The area a character is in or heading to (by her zone), null when unknown. */
  agentArea(id: string): string | null {
    const a = this.agents.get(id);
    return a ? zoneArea(this.layout, a.zone) : null;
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

  /** Show default agents at their spawn zones (before any server snapshot). */
  spawnDefaults(): void {
    const agents: AgentInfo[] = Object.entries(this.layout.spawn).map(([id, zone]) => ({
      id,
      name: characterStyle(id).name,
      zone,
      expression: 'neutral',
      status: 'idle',
    }));
    this.applyAgents(agents);
  }

  setDaylight(d: number, iso?: string): void {
    const v = this.opts.daylightOverride ?? d;
    this.daylight = v;
    this.stage.setDaylight(v);
    this.opts.onDaylight?.(v, iso);
  }

  handle(msg: ServerMsg): void {
    switch (msg.type) {
      case 'snapshot': {
        // an authoritative state: nothing transient from before (a disconnect) survives it
        if (msg.layout && layoutKey(msg.layout) !== layoutKey(this.layout)) this.setLayout(msg.layout);
        else if (msg.layout) this.layout = msg.layout; // same geometry; object defaults may differ
        this.resetTransient();
        this.applyAgents(msg.agents ?? []);
        this.reconcileObjects(msg.objects ?? []);
        if (msg.time) this.setDaylight(msg.time.daylight, msg.time.iso);
        if (Array.isArray(msg.transcript)) this.opts.onHistory?.(msg.transcript.map((t) => this.historyEntry(t)));
        break;
      }
      case 'move':
        this.move(msg.agent, msg.to);
        break;
      case 'look':
        this.look(msg.agent, msg.target);
        break;
      case 'say':
        this.say(msg.agent, msg.text, msg.audio, msg.tone);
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
      case 'object':
        this.applyObject(msg.id, msg.state, msg.agent);
        if (msg.event) this.objectEvent(msg.id, msg.event, msg.agent);
        break;
      case 'play':
        this.play(msg);
        break;
      case 'ambient':
        this.stage.ambient(msg.effect, msg.area);
        this.opts.onAmbient?.(msg);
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

  update(dt: number): void {
    const now = this.now();
    let nearDoor = false;
    const door = this.stage.doorCentre;
    for (const a of this.agents.values()) {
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
      if (av) {
        av.update(dt);
        const p = av.position;
        const y = this.stage.floorY(p.x, p.z);
        const c = a.carrier.position;
        c.y += (y - c.y) * (1 - Math.exp(-14 * dt));
        if (av.isWalking && Math.abs(p.x - door.x) < 1.3 && Math.abs(p.z - door.z) < 1.4) nearDoor = true;
      }
    }
    this.stage.setDoor(this.objectState.get('window')?.open === true, nearDoor);
    for (const inst of ['piano', 'koto'] as const) {
      if (this.playingUntil[inst] && now > this.playingUntil[inst]) {
        this.playingUntil[inst] = 0;
        if (inst === 'piano') this.stage.setKeyboardPlaying(this.keyboardPlaying);
        else this.stage.setKotoPlaying(false);
      }
    }
    this.stage.update(dt);
  }

  // ---- layout ------------------------------------------------------------------

  private setLayout(layout: Layout): void {
    console.info('[world] the layout changed: rebuilding the stage');
    this.stage.dispose();
    this.layout = layout;
    this.stage = buildStage(layout, this.opts.renderer ?? null);
    this.opts.scene.add(this.stage.group);
    this.stage.setDaylight(this.daylight);
    // object states start again from the new layout's defaults (the snapshot then overrides them)
    this.reconcileObjects([]);
    for (const a of this.agents.values()) a.carrier.position.y = 0;
    this.opts.onLayout?.(layout, this.stage);
  }

  /**
   * Rebuild every object's state from the layout defaults plus `overrides` (a
   * snapshot's object list), drop states of objects that no longer exist, and
   * apply the complete result to the stage.
   */
  private reconcileObjects(overrides: { id: string; state: Record<string, unknown> }[]): void {
    const next = new Map<string, Record<string, unknown>>();
    for (const o of this.layout.objects) next.set(o.id, { ...(o.state ?? {}) });
    for (const o of overrides) {
      const st = next.get(o.id);
      if (st) Object.assign(st, o.state);
    }
    this.objectState = next;
    for (const [id, st] of next) this.applyObject(id, st, undefined, true);
  }

  /** Forget activities, gaze overrides and playback that a snapshot makes stale. */
  private resetTransient(): void {
    for (const a of this.agents.values()) {
      a.activity = null;
      a.serverLook = false;
      a.glanceUntil = 0;
      a.avatar?.setActivity(null);
      a.avatar?.look(null);
    }
    this.playingUntil = { piano: 0, koto: 0 };
    this.stage.setKotoPlaying(false);
    this.stage.setKeyboardPlaying(false);
    this.updateHandsBusy();
    this.opts.onReset?.();
  }

  /** Characters per area, by the zone they are in or heading to (for the area switch). */
  areaMembers(): Record<string, string[]> {
    // server-chosen keys: no prototype to collide with (an area called "__proto__" is just an area)
    const members = Object.create(null) as Record<string, string[]>;
    for (const area of this.layout.areas ?? []) members[area.id] = [];
    for (const a of [...this.agents.values()].sort((x, y) => x.id.localeCompare(y.id))) {
      const id = zoneArea(this.layout, a.zone);
      (members[id] ??= []).push(a.id);
    }
    return members;
  }

  /** Which area the camera shows. */
  setViewArea(id: string): void {
    this.viewArea = id;
    this.markAway();
  }

  private markAway(): void {
    for (const a of this.agents.values()) {
      const area = zoneArea(this.layout, a.zone);
      a.overlay.setAway(!!this.viewArea && area !== this.viewArea);
      // only characters in the garden can show in the pond
      const reflect = area !== 'studio';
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

  private zone(id: string): Zone | undefined {
    return this.layout.zones.find((z) => z.id === id);
  }

  /** Slot preference: centre first, then alternating sides. */
  private slotOffset(zone: Zone, slot: number): number {
    const spacing = zone.slot_spacing ?? 0.55;
    if (slot === 0) return 0;
    const k = Math.ceil(slot / 2);
    return (slot % 2 ? 1 : -1) * k * spacing;
  }

  private takeSlot(agentId: string, zoneId: string): number {
    const zone = this.zone(zoneId);
    const max = zone?.slots ?? 2;
    const used = new Set([...this.agents.values()].filter((a) => a.id !== agentId && a.zone === zoneId).map((a) => a.slot));
    for (let s = 0; s < Math.max(max, used.size + 1); s++) if (!used.has(s)) return s;
    return used.size;
  }

  /** Where an agent should stand / sit in a zone, given its slot. */
  private arrivalFor(zoneId: string, slot: number): { pos: THREE.Vector3; arrival: Arrival } | null {
    const zone = this.zone(zoneId);
    if (!zone) return null;
    const pos = new THREE.Vector3(zone.pos[0], 0, zone.pos[2]);
    const face = new THREE.Vector3(...zone.face);
    const dir = new THREE.Vector3(face.x - pos.x, 0, face.z - pos.z).normalize();
    const right = new THREE.Vector3(-dir.z, 0, dir.x);
    const off = right.multiplyScalar(this.slotOffset(zone, slot));
    pos.add(off);
    face.add(off);
    const arrival: Arrival = { face, hands: zone.hands };
    if (zone.posture === 'sit' && zone.seat) arrival.seat = new THREE.Vector3(...zone.seat).add(off);
    return { pos, arrival };
  }

  // ---- agents ------------------------------------------------------------------

  private applyAgents(list: AgentInfo[]): void {
    const keep = new Set(list.map((a) => a.id));
    for (const [id, a] of this.agents) {
      if (!keep.has(id)) {
        a.disposed = true;
        a.avatar?.dispose();
        a.carrier.removeFromParent();
        this.opts.overlays.overlays.delete(a.overlay);
        a.overlay.dispose();
        this.agents.delete(id);
        this.version++;
      }
    }
    this.reportModels();
    for (const info of list) {
      let a = this.agents.get(info.id);
      if (!a) {
        a = this.createAgent(info);
      } else {
        a.info = { ...a.info, ...info };
      }
      a.zone = info.zone;
      a.slot = this.takeSlot(a.id, info.zone);
      if (a.avatar) this.placeAt(a);
      if (info.expression) a.avatar?.emote(info.expression);
      this.setStatus(a.id, info.status ?? 'idle');
    }
    this.reportAreas();
  }

  private createAgent(info: AgentInfo): AgentView {
    const style = characterStyle(info.id, info.name);
    const overlay = new AvatarOverlay(this.opts.overlays.root, { name: style.name, color: style.color });
    this.opts.overlays.overlays.add(overlay);
    const carrier = new THREE.Group();
    carrier.name = `carrier:${info.id}`;
    this.opts.scene.add(carrier);
    const view: AgentView = {
      id: info.id,
      style,
      info,
      avatar: null,
      carrier,
      overlay,
      activity: null,
      zone: info.zone,
      slot: 0,
      serverLook: false,
      glanceUntil: 0,
      disposed: false,
      model: 'loading',
    };
    this.agents.set(info.id, view);
    this.version++;
    resolveModelUrls(info.id, info.model)
      .then((urls) => loadVRM(urls))
      .then((loaded) => {
        if (view.disposed) {
          // removed while loading: free the model instead of abandoning it
          VRMUtils.deepDispose(loaded.vrm.scene);
          return;
        }
        if (loaded.isFallback || /placeholder/.test(loaded.url)) tintHair(loaded.vrm, style.hair);
        const avatar = new Avatar(loaded, { groundShadow: true });
        avatar.root.name = `agent:${info.id}`;
        view.avatar = avatar;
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
        console.error(`[world] could not load model for ${info.id}:`, err);
        this.reportModels();
      });
    this.reportModels();
    return view;
  }

  private reportModels(): void {
    const all = [...this.agents.values()];
    this.opts.onModels?.({
      loading: all.filter((a) => a.model === 'loading').map((a) => a.id),
      placeholders: all.filter((a) => a.avatar?.isPlaceholder).map((a) => a.id),
      failed: all.filter((a) => a.model === 'failed').map((a) => a.id),
    });
  }

  private placeAt(a: AgentView): void {
    const target = this.arrivalFor(a.zone, a.slot);
    if (!target || !a.avatar) return;
    a.avatar.teleport(target.pos, target.arrival);
    const p = a.avatar.position;
    a.carrier.position.y = this.stage.floorY(p.x, p.z);
  }

  private move(agentId: string, zoneId: string): void {
    const a = this.agents.get(agentId);
    if (!a) return;
    if (!this.zone(zoneId)) {
      console.warn('[world] move to unknown zone', zoneId);
      return;
    }
    if (a.zone === zoneId && a.avatar && !a.avatar.isWalking) return; // already there
    a.zone = zoneId;
    a.info.zone = zoneId;
    a.slot = this.takeSlot(agentId, zoneId);
    a.activity = null; // a new walk ends whatever she was doing (the avatar stops it too)
    a.serverLook = false;
    a.glanceUntil = 0;
    const target = this.arrivalFor(zoneId, a.slot);
    if (!target || !a.avatar) return;
    const path = this.stage.nav.findPath(a.avatar.position, target.pos);
    a.avatar.walkTo(path, target.arrival);
    this.updateHandsBusy();
    this.reportAreas();
  }

  private resolveTarget(target: string, self: string): THREE.Vector3 | THREE.Object3D | (() => THREE.Vector3 | null) | null {
    if (target === 'viewer') return this.opts.camera;
    const other = this.agents.get(target);
    if (other && target !== self) {
      const v = new THREE.Vector3();
      return () => (other.avatar ? other.avatar.getHeadAnchor(v, -0.08) : null);
    }
    const anchor = this.stage.anchors.get(target);
    if (anchor) return anchor;
    const zone = this.zone(target);
    if (zone) {
      const obj = this.layout.objects.find((o) => o.zone === zone.id);
      const a = obj && this.stage.anchors.get(obj.id);
      return a ?? new THREE.Vector3(...zone.face);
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
    const t = this.resolveTarget(target, agentId);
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

  /** Transcript line for a talk item (live message or snapshot history). */
  private historyEntry(t: TranscriptItem): TranscriptEntry {
    if (t.type === 'say') {
      const style = this.agents.get(t.agent)?.style ?? characterStyle(t.agent);
      return { kind: 'agent', who: t.agent, name: style.name, color: style.color, text: t.text, key: talkKey(t), ts: t.ts };
    }
    const e: TranscriptEntry = { kind: 'user', who: 'user', name: t.from || '你', text: t.text, voice: t.type === 'heard', key: talkKey(t), ts: t.ts };
    if (t.type === 'heard' && t.to?.length) e.to = t.to;
    return e;
  }

  private say(agentId: string, text: string, audio?: string, tone?: string): void {
    const a = this.agents.get(agentId);
    this.opts.onTranscript?.(this.historyEntry({ type: 'say', agent: agentId, text }));
    if (!a) return;
    // the bubble's look follows the tone (styled in ui/tones.css)
    a.overlay.setTone(tone);
    const url = audio ? (this.opts.resolveUrl?.(audio) ?? audio) : null;
    presentSay(a, text, url, this.opts.speech ?? null, (timing) => {
      // the others glance at whoever is talking
      const speaker = a.avatar;
      if (!speaker) return;
      const v = new THREE.Vector3();
      for (const o of this.agents.values()) {
        if (o === a || !o.avatar || o.serverLook || o.avatar.isWalking || o.avatar.currentStatus === 'sleeping' || o.avatar.currentStatus === 'working') continue;
        o.avatar.look(() => speaker.getHeadAnchor(v, -0.08));
        o.glanceUntil = this.now() + Math.min(6, timing.revealMs / 1000 + 1.5);
      }
    });
  }

  private glanceAll(target: THREE.Object3D, seconds: number): void {
    for (const o of this.agents.values()) {
      if (!o.avatar || o.serverLook || o.avatar.isWalking || o.avatar.currentStatus === 'sleeping') continue;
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

  private applyObject(id: string, state: Record<string, unknown>, agent?: string, instant = false): void {
    const obj = this.layout.objects.find((o) => o.id === id);
    if (!obj) return;
    this.objectState.set(id, { ...(this.objectState.get(id) ?? obj.state ?? {}), ...state });
    switch (obj.kind) {
      case 'computer':
        this.stage.screen?.setState(state);
        break;
      case 'stone_lantern':
        if (typeof state.lit === 'boolean') {
          this.stage.setLanterns(state.lit, instant);
          if (agent && state.lit) this.briefActivity(agent, 'light', 3);
        }
        break;
      case 'window':
        if (typeof state.daylight === 'number') this.setDaylight(state.daylight);
        break;
      case 'keyboard_instrument':
        if (typeof state.playing === 'boolean') {
          this.keyboardPlaying = state.playing;
          this.stage.setKeyboardPlaying(state.playing || this.playingUntil.piano > 0);
          this.updateHandsBusy();
        }
        break;
    }
  }

  /** One-off events of object uses: feeding the koi (only a pond's declared `feed` event). */
  private objectEvent(id: string, event: string, agent?: string): void {
    const obj = this.layout.objects.find((o) => o.id === id);
    if (!obj) return;
    const declared = !obj.uses || obj.uses.some((u) => u.event === event);
    if (event === 'feed' && obj.kind === 'koi_pond' && declared) {
      const who = (agent && this.agents.get(agent)) || this.agentInZone(obj.zone);
      const at = who?.avatar ? who.avatar.position.clone() : undefined;
      this.stage.feed(at);
      if (who) this.briefActivity(who.id, 'feed', 3.5);
    }
  }

  private agentInZone(zone?: string): AgentView | undefined {
    if (!zone) return undefined;
    return [...this.agents.values()].find((a) => a.zone === zone);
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
    const inst = msg.instrument === 'koto' ? 'koto' : 'piano';
    this.playingUntil[inst] = this.now() + seconds;
    if (inst === 'piano') this.stage.setKeyboardPlaying(true);
    else this.stage.setKotoPlaying(true);
    const a = this.agents.get(msg.agent);
    if (a) {
      a.activity = { name: inst, seconds, until: Infinity };
      a.avatar?.setActivity(inst);
      this.updateHandsBusy();
    }
    this.opts.onPlay?.(msg);
  }

  /** Whoever stands at the keyboard plays when the instrument says it's playing. */
  private updateHandsBusy(): void {
    const kbZone = this.layout.objects.find((o) => o.kind === 'keyboard_instrument')?.zone;
    for (const a of this.agents.values()) {
      const playing = a.activity?.name === 'piano' || a.activity?.name === 'koto';
      a.avatar?.setHandsBusy((this.keyboardPlaying && a.zone === kbZone) || playing);
    }
  }

  /** Expression currently shown for an agent (for tests/debug). */
  expressionOf(id: string): Expression | undefined {
    return this.agents.get(id)?.info.expression;
  }
}

/** Identity of a talk item for de-duplicating snapshot history against lines already shown. */
export function talkKey(t: TranscriptItem): string {
  return t.type === 'say' ? `say|${t.agent}|${t.text}` : `${t.type}|${t.from ?? ''}|${t.text}`;
}

/** Layout identity for change detection: geometry and ids, not object state. */
function layoutKey(layout: Layout): string {
  return JSON.stringify({ ...layout, objects: layout.objects.map(({ state: _state, ...rest }) => rest) });
}
