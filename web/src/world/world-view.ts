import * as THREE from 'three';
import { Avatar, type Arrival } from '../character/avatar';
import { loadVRM, tintHair } from '../character/loader';
import { AvatarOverlay, OverlayLayer } from '../character/overlay';
import { characterStyle, resolveModelUrls, type CharacterStyle } from '../characters';
import { presentSay } from '../media/present';
import type { SpeechPlayer } from '../media/speech-player';
import type { AgentInfo, AgentStatus, Expression, Layout, ServerMsg, TranscriptItem, Zone } from '../protocol';
import { buildRoom, type Room } from './room';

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
}

export interface WorldViewOptions {
  scene: THREE.Scene;
  camera: THREE.Camera;
  overlays: OverlayLayer;
  onTranscript?: (e: TranscriptEntry) => void;
  /** Recent talk from a snapshot (oldest first): for the transcript only, no bubbles or audio. */
  onHistory?: (entries: TranscriptEntry[]) => void;
  onDaylight?: (d: number, iso?: string) => void;
  onLayout?: (layout: Layout, room: Room) => void;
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
  overlay: AvatarOverlay;
  zone: string;
  slot: number;
  /** server-requested look persists until the next move */
  serverLook: boolean;
  /** temporary glance (at a speaker) and when it ends */
  glanceUntil: number;
  disposed: boolean;
  model: 'loading' | 'ready' | 'failed';
}

/** Renders the world state: room + agents, driven by protocol messages. */
export class WorldView {
  layout: Layout;
  room: Room;
  private agents = new Map<string, AgentView>();
  private daylight = 1;
  private clock = 0;
  private keyboardPlaying = false;
  /** Latest object states (kept apart from the layout so layouts compare cleanly). */
  private objectState = new Map<string, Record<string, unknown>>();

  constructor(private readonly opts: WorldViewOptions, layout: Layout) {
    this.layout = layout;
    this.room = buildRoom(layout);
    opts.scene.add(this.room.group);
    opts.onLayout?.(layout, this.room);
  }

  get agentIds(): string[] {
    return [...this.agents.keys()];
  }

  avatarOf(id: string): Avatar | null {
    return this.agents.get(id)?.avatar ?? null;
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
    this.room.setDaylight(v);
    this.opts.onDaylight?.(v, iso);
  }

  handle(msg: ServerMsg): void {
    switch (msg.type) {
      case 'snapshot': {
        if (msg.layout && layoutKey(msg.layout) !== layoutKey(this.layout)) this.setLayout(msg.layout);
        this.applyAgents(msg.agents ?? []);
        for (const o of msg.objects ?? []) this.applyObject(o.id, o.state);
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
        this.say(msg.agent, msg.text, msg.audio);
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
        this.applyObject(msg.id, msg.state);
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
    this.clock += dt;
    for (const a of this.agents.values()) {
      if (a.glanceUntil && this.clock > a.glanceUntil) {
        a.glanceUntil = 0;
        if (!a.serverLook) a.avatar?.look(null);
      }
      a.avatar?.update(dt);
    }
    this.room.update(dt);
  }

  // ---- layout ------------------------------------------------------------------

  private setLayout(layout: Layout): void {
    this.room.dispose();
    this.layout = layout;
    this.room = buildRoom(layout);
    this.opts.scene.add(this.room.group);
    this.room.setDaylight(this.daylight);
    // re-apply known object states (screen text, keyboard) to the new room
    for (const [id, state] of this.objectState) this.applyObject(id, state);
    this.opts.onLayout?.(layout, this.room);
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
        this.opts.overlays.overlays.delete(a.overlay);
        a.overlay.dispose();
        this.agents.delete(id);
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
  }

  private createAgent(info: AgentInfo): AgentView {
    const style = characterStyle(info.id, info.name);
    const overlay = new AvatarOverlay(this.opts.overlays.root, { name: style.name, color: style.color });
    this.opts.overlays.overlays.add(overlay);
    const view: AgentView = {
      id: info.id,
      style,
      info,
      avatar: null,
      overlay,
      zone: info.zone,
      slot: 0,
      serverLook: false,
      glanceUntil: 0,
      disposed: false,
      model: 'loading',
    };
    this.agents.set(info.id, view);
    resolveModelUrls(info.id, info.model)
      .then((urls) => loadVRM(urls))
      .then((loaded) => {
        if (view.disposed) return;
        if (loaded.isFallback || /placeholder/.test(loaded.url)) tintHair(loaded.vrm, style.hair);
        const avatar = new Avatar(loaded, { groundShadow: true });
        avatar.root.name = `agent:${info.id}`;
        view.avatar = avatar;
        overlay.attach(avatar);
        this.opts.scene.add(avatar.root);
        this.placeAt(view);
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
    a.serverLook = false;
    a.glanceUntil = 0;
    const target = this.arrivalFor(zoneId, a.slot);
    if (!target || !a.avatar) return;
    const path = this.room.nav.findPath(a.avatar.position, target.pos);
    a.avatar.walkTo(path, target.arrival);
    this.updateHandsBusy();
  }

  private resolveTarget(target: string, self: string): THREE.Vector3 | THREE.Object3D | (() => THREE.Vector3 | null) | null {
    if (target === 'viewer') return this.opts.camera;
    const other = this.agents.get(target);
    if (other && target !== self) {
      const v = new THREE.Vector3();
      return () => (other.avatar ? other.avatar.getHeadAnchor(v, -0.08) : null);
    }
    const anchor = this.room.anchors.get(target);
    if (anchor) return anchor;
    const zone = this.zone(target);
    if (zone) {
      const obj = this.layout.objects.find((o) => o.zone === zone.id);
      const a = obj && this.room.anchors.get(obj.id);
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
    return { kind: 'user', who: 'user', name: t.from || '你', text: t.text, voice: t.type === 'heard', key: talkKey(t), ts: t.ts };
  }

  private say(agentId: string, text: string, audio?: string): void {
    const a = this.agents.get(agentId);
    this.opts.onTranscript?.(this.historyEntry({ type: 'say', agent: agentId, text }));
    if (!a) return;
    const url = audio ? (this.opts.resolveUrl?.(audio) ?? audio) : null;
    presentSay(a, text, url, this.opts.speech ?? null, (timing) => {
      // the others glance at whoever is talking
      const speaker = a.avatar;
      if (!speaker) return;
      const v = new THREE.Vector3();
      for (const o of this.agents.values()) {
        if (o === a || !o.avatar || o.serverLook || o.avatar.isWalking || o.avatar.currentStatus === 'sleeping' || o.avatar.currentStatus === 'working') continue;
        o.avatar.look(() => speaker.getHeadAnchor(v, -0.08));
        o.glanceUntil = this.clock + Math.min(6, timing.revealMs / 1000 + 1.5);
      }
    });
  }

  private glanceAll(target: THREE.Object3D, seconds: number): void {
    for (const o of this.agents.values()) {
      if (!o.avatar || o.serverLook || o.avatar.isWalking || o.avatar.currentStatus === 'sleeping') continue;
      o.avatar.look(target);
      o.glanceUntil = this.clock + seconds;
    }
  }

  private setStatus(agentId: string, status: AgentStatus): void {
    const a = this.agents.get(agentId);
    if (!a) return;
    a.info.status = status;
    a.overlay.setStatus(status);
    a.avatar?.setStatus(status);
  }

  private applyObject(id: string, state: Record<string, unknown>): void {
    const obj = this.layout.objects.find((o) => o.id === id);
    if (!obj) return;
    this.objectState.set(id, { ...(this.objectState.get(id) ?? obj.state ?? {}), ...state });
    switch (obj.kind) {
      case 'computer':
        this.room.screen?.setState(state);
        break;
      case 'window':
        if (typeof state.daylight === 'number') this.setDaylight(state.daylight);
        break;
      case 'keyboard_instrument':
        if (typeof state.playing === 'boolean') {
          this.keyboardPlaying = state.playing;
          this.room.setKeyboardPlaying(state.playing);
          this.updateHandsBusy();
        }
        break;
    }
  }

  /** Whoever stands at the keyboard plays when the instrument says it's playing. */
  private updateHandsBusy(): void {
    const kbZone = this.layout.objects.find((o) => o.kind === 'keyboard_instrument')?.zone;
    for (const a of this.agents.values()) a.avatar?.setHandsBusy(this.keyboardPlaying && a.zone === kbZone);
  }

  /** Expression currently shown for an agent (for tests/debug). */
  expressionOf(id: string): Expression | undefined {
    return this.agents.get(id)?.info.expression;
  }
}

/** Identity of a talk item for de-duplicating snapshot history against lines already shown. */
export function talkKey(t: TranscriptItem): string {
  return t.type === 'say' ? `say|${t.agent}|${t.text}` : `${t.type}|${t.text}`;
}

/** Layout identity for change detection: geometry and ids, not object state. */
function layoutKey(layout: Layout): string {
  return JSON.stringify({ ...layout, objects: layout.objects.map(({ state: _state, ...rest }) => rest) });
}
