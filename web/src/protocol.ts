// Types for the world protocol (docs/design/world-protocol.md).
// The Python world environment owns the world model; this client only renders.

export type Vec3 = [number, number, number];

export type Expression = 'neutral' | 'happy' | 'sad' | 'angry' | 'surprised' | 'relaxed';
export type Gesture =
  | 'none'
  | 'wave'
  | 'nod'
  | 'shake_head'
  | 'think'
  | 'bow'
  | 'cheer'
  | 'clap'
  | 'stretch'
  | 'dance'
  | 'shy'
  | 'laugh';
export type AgentStatus = 'idle' | 'thinking' | 'speaking' | 'sleeping' | 'working';

export const EXPRESSIONS: readonly Expression[] = ['neutral', 'happy', 'sad', 'angry', 'surprised', 'relaxed'];
export const GESTURES: readonly Gesture[] = [
  'none', 'wave', 'nod', 'shake_head', 'think', 'bow', 'cheer', 'clap', 'stretch', 'dance', 'shy', 'laugh',
];
/** Tone of a line of speech (M6): the bubble may be styled by it. */
export type Tone = 'neutral' | 'cheerful' | 'excited' | 'gentle' | 'sad' | 'serious' | 'shy' | 'angry' | 'fearful';
export type Instrument = 'piano' | 'koto';
/** Sustained activity of a character while playing or using something. */
export type Activity = Instrument | 'feed' | 'light';
export type AmbientEffect = 'petal_gust' | 'koi_splash' | 'bird' | 'wind_chime' | 'lantern_flicker' | 'none';
export const STATUSES: readonly AgentStatus[] = ['idle', 'thinking', 'speaking', 'sleeping', 'working'];

/** How a character holds itself once it arrives in a zone (client-side presentation hint). */
export type Posture = 'stand' | 'sit';
export type Hands = 'rest' | 'lap' | 'desk' | 'keys';

export interface Area {
  id: string;
  label: string;
  /** `room` or `garden`. */
  kind?: string;
  note?: string;
}

export interface Zone {
  id: string;
  label: string;
  /** Area the zone is in (default: the first area). */
  area?: string;
  /** Instrument played here (`world.play`). */
  instrument?: Instrument | string;
  /** Where the character stands (or approaches from, when sitting). y is ignored. */
  pos: Vec3;
  /** World-space point the character faces and looks at by default. */
  face: Vec3;
  posture?: Posture;
  hands?: Hands;
  /** Hip anchor when seated: x/z on the floor plane, y = seat surface height. */
  seat?: Vec3;
  /** How many characters fit side by side (default 2) and their spacing in metres. */
  slots?: number;
  slot_spacing?: number;
}

/** One thing a mind can do with an object (M6): patch its state and/or fire an event. */
export interface ObjectUse {
  id: string;
  label: string;
  set?: Record<string, unknown>;
  event?: string;
}

export interface LayoutObject {
  id: string;
  label: string;
  area?: string;
  zone?: string;
  kind: string;
  uses?: ObjectUse[];
  pos?: Vec3;
  /** Degrees around +Y; at 0 the object's front (user side) faces +Z. */
  yaw?: number;
  state?: Record<string, unknown>;
}

export interface Decor {
  kind: string;
  pos: Vec3;
  yaw?: number;
  variant?: number;
}

export interface Layout {
  id: string;
  title: string;
  areas?: Area[];
  room?: { size: Vec3 };
  zones: Zone[];
  objects: LayoutObject[];
  decor?: Decor[];
  spawn: Record<string, string>;
}

export interface AgentInfo {
  id: string;
  name: string;
  /** Model id ("sora") or URL ("/models/sora.vrm"). */
  model?: string;
  zone: string;
  expression?: Expression;
  status?: AgentStatus;
}

export interface WorldTime {
  iso: string;
  daylight: number;
}

// ---- server -> client ------------------------------------------------------

/** One recent talk item in a snapshot, so a reloaded page keeps the conversation (`ts`: Unix seconds). */
export type TranscriptItem =
  | { type: 'say'; agent: string; text: string; ts?: number }
  | { type: 'user_said'; text: string; from?: string; ts?: number }
  | { type: 'heard'; text: string; from?: string; ts?: number; to?: string[] };

export interface SnapshotMsg {
  type: 'snapshot';
  layout?: Layout;
  agents: AgentInfo[];
  objects?: { id: string; state: Record<string, unknown> }[];
  time?: WorldTime;
  /** Continuous observation state (M5; servers may instead send a `watching` message). */
  watching?: boolean;
  /** The last few talk items (oldest first); rendered into the transcript, never replayed as bubbles or audio. */
  transcript?: TranscriptItem[];
}
export interface MoveMsg { type: 'move'; agent: string; to: string }
export interface LookMsg { type: 'look'; agent: string; target: string | null }
export interface SayMsg {
  type: 'say';
  agent: string;
  text: string;
  id?: string;
  /** Synthesized speech, e.g. "/audio/<id>.mp3" (only when some viewer has audio on). */
  audio?: string;
  duration_ms?: number;
  tone?: Tone;
}
export interface EmoteMsg { type: 'emote'; agent: string; expression?: Expression; gesture?: Gesture }
export interface StatusMsg { type: 'status'; agent: string; status: AgentStatus }
export interface ObjectMsg {
  type: 'object';
  id: string;
  state: Record<string, unknown>;
  /** One-off event of a use (e.g. `feed`: the koi gather). */
  event?: string;
  /** The character who used the object, if any. */
  agent?: string;
}
/** One note or chord: start `t` and length `d` in beats, MIDI pitches, optional velocity 0..1. */
export interface PlayNote { t: number; d: number; midi: number[]; v?: number }
/** A character plays an instrument (synthesized by the viewer). */
export interface PlayMsg {
  type: 'play';
  agent: string;
  instrument: Instrument;
  bpm: number;
  notes: PlayNote[];
  duration_ms: number;
  title?: string;
  id?: string;
}
/** A small event in the world (petals in the wind, a koi jumping, ...). */
export interface AmbientMsg { type: 'ambient'; area?: string; effect: AmbientEffect; text?: string }
export interface UserSaidMsg { type: 'user_said'; text: string; from?: string }
export interface TimeMsg { type: 'time'; iso: string; daylight: number }
/** The owner's recognized speech, as it was passed to the minds. */
export interface HeardMsg {
  type: 'heard';
  text: string;
  from?: string;
  /** The characters it was addressed to (the server's choice: a name, a pinch, facing, nearest, host). */
  to?: string[];
}
/** Continuous observation on/off, so every viewer can show it. */
export interface WatchingMsg { type: 'watching'; enabled: boolean }
/** Something this viewer sent could not be handled (e.g. a glance that was not delivered). */
export interface ErrorMsg { type: 'error'; error: string }
/** A newer build of the page is on the server (sent only to viewers that sent `xr_debug` hello). */
export interface ReloadMsg { type: 'reload' }

export type ServerMsg =
  | SnapshotMsg
  | MoveMsg
  | LookMsg
  | SayMsg
  | EmoteMsg
  | StatusMsg
  | ObjectMsg
  | UserSaidMsg
  | TimeMsg
  | HeardMsg
  | WatchingMsg
  | ErrorMsg
  | PlayMsg
  | AmbientMsg
  | ReloadMsg;

// ---- client -> server ------------------------------------------------------

export interface HelloMsg { type: 'hello'; role: 'viewer'; name: string }
export interface UserSayMsg { type: 'user_say'; text: string }

export type VisionSource = 'camera' | 'screen';

/** How the client chose the addressee of a line it heard (docs/design/XR.md §6). */
export type AddressedBy = 'pinch' | 'facing';

/** One final recognized segment from the owner's microphone (interim results are never sent). */
export interface VoiceMsg {
  type: 'voice';
  text: string;
  final: true;
  lang?: string;
  offset_ms?: number;
  /** While immersed: the character the line is for (pinch-and-hold on her, or the one the owner faced). */
  to?: string;
  by?: AddressedBy;
}
export interface AudioOnMsg { type: 'audio_on'; enabled: boolean }
export interface GlanceMsg { type: 'glance'; source: VisionSource; image: string }
export interface WatchMsg { type: 'watch'; enabled: boolean }
export interface WatchFrameMsg { type: 'watch_frame'; image: string }

/**
 * The owner's body while immersed (docs/design/XR.md §5): head position in
 * metres (world space, cm-rounded), heading `yaw` = atan2(fx, fz), the area
 * the head is in and the character the head faces. `xr: false` when leaving.
 */
export type PresenceMsg =
  | { type: 'presence'; xr: true; area: string; pos: Vec3; yaw: number; facing: string | null }
  | { type: 'presence'; xr: false };
/** A deliberate pinch on an object or a character (deixis for the next line). */
export interface PointMsg { type: 'point'; target: string }
/** A recognised hand gesture (only with hand tracking). */
export interface GestureMsg { type: 'gesture'; kind: 'wave'; to: string | null }
/** Development telemetry (`?debug=1` only): never reaches the minds. */
export interface XRDebugMsg { type: 'xr_debug'; event: string; data: Record<string, unknown> }

export type ClientMsg =
  | HelloMsg
  | UserSayMsg
  | VoiceMsg
  | AudioOnMsg
  | GlanceMsg
  | WatchMsg
  | WatchFrameMsg
  | PresenceMsg
  | PointMsg
  | GestureMsg
  | XRDebugMsg;

/** `GET /voice/config`: a short-lived Azure Speech token (the key itself never leaves the server). */
export interface VoiceConfig {
  enabled: boolean;
  region?: string;
  token?: string;
  /** Seconds until the token expires. */
  expires_in?: number;
  lang?: string;
  /** Recognition hints (character names etc.), so names are not heard as homophones. */
  phrases?: string[];
}

// ---- runtime validation ------------------------------------------------------------
// TypeScript types give no protection against a malformed or hostile message:
// every server message is checked (shapes, enums, finite numbers, sizes) and
// rebuilt from the fields this client uses. A message that fails is dropped on
// its own; optional parts that fail (one bad agent in a snapshot, an unknown
// tone) are left out.

/** Limits shared with the world server. */
export const LIMITS = {
  /** Raw message size (the server caps WebSocket messages at 2 MB). */
  rawChars: 2_500_000,
  sayText: 2000,
  title: 80,
  /** Note tokens per piece (a chord is one token). */
  notes: 64,
  /** MIDI pitches over all tokens. */
  pitches: 200,
  durationMs: 30_000,
  id: 64,
  label: 200,
  zones: 200,
  objects: 200,
  agents: 32,
  transcript: 100,
} as const;

const TONES: readonly Tone[] = ['neutral', 'cheerful', 'excited', 'gentle', 'sad', 'serious', 'shy', 'angry', 'fearful'];
const AMBIENT_EFFECTS: readonly AmbientEffect[] = ['petal_gust', 'koi_splash', 'bird', 'wind_chime', 'lantern_flicker', 'none'];
const INSTRUMENTS: readonly Instrument[] = ['piano', 'koto'];

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);
const isStr = (v: unknown, max = Infinity): v is string => typeof v === 'string' && v.length <= max;
/** Identifier-like strings (agent, zone, object and area ids). */
const isId = (v: unknown): v is string => isStr(v, LIMITS.id) && v.length > 0;
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
const isVec3 = (v: unknown): v is Vec3 => Array.isArray(v) && v.length === 3 && v.every(isNum);
const oneOf = <T extends string>(v: unknown, all: readonly T[]): v is T => typeof v === 'string' && (all as readonly string[]).includes(v);
/** A JSON object value (object state, use patches) as a fresh null-prototype-safe copy. */
function plainState(v: unknown): Record<string, unknown> | null {
  if (!isObj(v)) return null;
  const out: Record<string, unknown> = {};
  for (const [k, x] of Object.entries(v)) if (k !== '__proto__') out[k] = x;
  return out;
}
const optStr = (v: unknown, max: number): string | undefined => (isStr(v, max) ? v : undefined);

function agentInfo(v: unknown): AgentInfo | null {
  if (!isObj(v) || !isId(v.id) || !isId(v.zone)) return null;
  return {
    id: v.id,
    name: optStr(v.name, LIMITS.label) ?? v.id,
    model: optStr(v.model, 300),
    zone: v.zone,
    expression: oneOf(v.expression, EXPRESSIONS) ? v.expression : undefined,
    status: oneOf(v.status, STATUSES) ? v.status : undefined,
  };
}

function zone(v: unknown): Zone | null {
  if (!isObj(v) || !isId(v.id) || !isVec3(v.pos) || !isVec3(v.face)) return null;
  const z: Zone = { id: v.id, label: optStr(v.label, LIMITS.label) ?? v.id, pos: v.pos, face: v.face };
  if (isId(v.area)) z.area = v.area;
  if (isId(v.instrument)) z.instrument = v.instrument;
  if (v.posture === 'stand' || v.posture === 'sit') z.posture = v.posture;
  if (oneOf(v.hands, ['rest', 'lap', 'desk', 'keys'] as const)) z.hands = v.hands;
  if (isVec3(v.seat)) z.seat = v.seat;
  if (isNum(v.slots)) z.slots = Math.max(1, Math.min(8, Math.round(v.slots)));
  if (isNum(v.slot_spacing)) z.slot_spacing = Math.max(0.1, Math.min(2, v.slot_spacing));
  return z;
}

function layoutObject(v: unknown): LayoutObject | null {
  if (!isObj(v) || !isId(v.id) || !isId(v.kind)) return null;
  const o: LayoutObject = { id: v.id, label: optStr(v.label, LIMITS.label) ?? v.id, kind: v.kind };
  if (isId(v.area)) o.area = v.area;
  if (isId(v.zone)) o.zone = v.zone;
  if (isVec3(v.pos)) o.pos = v.pos;
  if (isNum(v.yaw)) o.yaw = v.yaw;
  const st = plainState(v.state);
  if (st) o.state = st;
  if (Array.isArray(v.uses)) {
    o.uses = v.uses.slice(0, 16).flatMap((u): ObjectUse[] => {
      if (!isObj(u) || !isId(u.id)) return [];
      const use: ObjectUse = { id: u.id, label: optStr(u.label, LIMITS.label) ?? u.id };
      const set = plainState(u.set);
      if (set) use.set = set;
      if (isId(u.event)) use.event = u.event;
      return [use];
    });
  }
  return o;
}

/** A layout the client can build, or null (the client then keeps the one it has). */
export function parseLayout(v: unknown): Layout | null {
  if (!isObj(v) || !isId(v.id) || !Array.isArray(v.zones) || !Array.isArray(v.objects) || !isObj(v.spawn)) return null;
  if (v.zones.length > LIMITS.zones || v.objects.length > LIMITS.objects) return null;
  const zones = v.zones.map(zone);
  const objects = v.objects.map(layoutObject);
  if (zones.some((z) => !z) || objects.some((o) => !o)) return null;
  const spawn: Record<string, string> = {};
  for (const [k, z] of Object.entries(v.spawn)) if (isId(k) && k !== '__proto__' && isId(z)) spawn[k] = z;
  const layout: Layout = {
    id: v.id,
    title: optStr(v.title, LIMITS.label) ?? v.id,
    zones: zones as Zone[],
    objects: objects as LayoutObject[],
    spawn,
  };
  if (Array.isArray(v.areas)) {
    layout.areas = v.areas.slice(0, 16).flatMap((a): Area[] =>
      isObj(a) && isId(a.id) ? [{ id: a.id, label: optStr(a.label, LIMITS.label) ?? a.id, kind: optStr(a.kind, LIMITS.id), note: optStr(a.note, 400) }] : [],
    );
  }
  if (isObj(v.room) && isVec3(v.room.size) && v.room.size.every((x) => x > 0.5 && x < 50)) layout.room = { size: v.room.size };
  if (Array.isArray(v.decor)) {
    layout.decor = v.decor.slice(0, 200).flatMap((d): Decor[] =>
      isObj(d) && isId(d.kind) && isVec3(d.pos) ? [{ kind: d.kind, pos: d.pos, yaw: isNum(d.yaw) ? d.yaw : undefined, variant: isNum(d.variant) ? d.variant : undefined }] : [],
    );
  }
  return layout;
}

function transcriptItem(v: unknown): TranscriptItem | null {
  if (!isObj(v) || !isStr(v.text, LIMITS.sayText)) return null;
  const ts = isNum(v.ts) ? v.ts : undefined;
  if (v.type === 'say') return isId(v.agent) ? { type: 'say', agent: v.agent, text: v.text, ts } : null;
  if (v.type === 'user_said') return { type: 'user_said', text: v.text, from: optStr(v.from, LIMITS.label), ts };
  if (v.type === 'heard') {
    const item: TranscriptItem = { type: 'heard', text: v.text, from: optStr(v.from, LIMITS.label), ts };
    const to = idList(v.to);
    if (to) item.to = to;
    return item;
  }
  return null;
}

/** A bounded list of distinct ids (bad entries are left out); undefined when absent or not a list. */
function idList(v: unknown): string[] | undefined {
  if (!Array.isArray(v)) return undefined;
  const out: string[] = [];
  for (const x of v.slice(0, LIMITS.agents)) if (isId(x) && !out.includes(x)) out.push(x);
  return out;
}

function playNotes(v: unknown): PlayNote[] | null {
  if (!Array.isArray(v) || v.length > LIMITS.notes) return null;
  let pitches = 0;
  const out: PlayNote[] = [];
  for (const n of v) {
    if (!isObj(n) || !isNum(n.t) || !isNum(n.d) || !Array.isArray(n.midi) || n.t < 0 || n.d <= 0) return null;
    if (!n.midi.every((m) => isNum(m) && m >= 0 && m <= 127)) return null;
    pitches += n.midi.length;
    if (pitches > LIMITS.pitches) return null;
    const note: PlayNote = { t: n.t, d: n.d, midi: n.midi as number[] };
    if (isNum(n.v)) note.v = n.v;
    out.push(note);
  }
  return out;
}

/** Validate one decoded message; null when it is unusable. */
export function validateServerMsg(data: unknown): ServerMsg | null {
  if (!isObj(data) || typeof data.type !== 'string') return null;
  const d = data;
  switch (d.type) {
    case 'snapshot': {
      if (!Array.isArray(d.agents) || d.agents.length > LIMITS.agents) return null;
      const msg: SnapshotMsg = { type: 'snapshot', agents: d.agents.map(agentInfo).filter((a): a is AgentInfo => !!a) };
      if (d.layout !== undefined) {
        const layout = parseLayout(d.layout);
        if (layout) msg.layout = layout;
        else console.warn('[world] ignoring a malformed layout in the snapshot');
      }
      if (Array.isArray(d.objects)) {
        msg.objects = d.objects.slice(0, LIMITS.objects).flatMap((o) => {
          const st = isObj(o) ? plainState(o.state) : null;
          return isObj(o) && isId(o.id) && st ? [{ id: o.id, state: st }] : [];
        });
      }
      if (isObj(d.time) && isStr(d.time.iso, 64) && isNum(d.time.daylight)) msg.time = { iso: d.time.iso, daylight: d.time.daylight };
      if (typeof d.watching === 'boolean') msg.watching = d.watching;
      if (Array.isArray(d.transcript)) {
        msg.transcript = d.transcript.slice(-LIMITS.transcript).map(transcriptItem).filter((t): t is TranscriptItem => !!t);
      }
      return msg;
    }
    case 'move':
      return isId(d.agent) && isId(d.to) ? { type: 'move', agent: d.agent, to: d.to } : null;
    case 'look':
      return isId(d.agent) && (d.target === null || isId(d.target)) ? { type: 'look', agent: d.agent, target: d.target as string | null } : null;
    case 'say': {
      if (!isId(d.agent) || !isStr(d.text, LIMITS.sayText)) return null;
      const msg: SayMsg = { type: 'say', agent: d.agent, text: d.text };
      if (isStr(d.id, LIMITS.id)) msg.id = d.id;
      if (isStr(d.audio, 300) && /^\/audio\/[\w.-]+$/.test(d.audio)) msg.audio = d.audio;
      if (isNum(d.duration_ms) && d.duration_ms > 0) msg.duration_ms = d.duration_ms;
      if (oneOf(d.tone, TONES)) msg.tone = d.tone;
      return msg;
    }
    case 'emote': {
      if (!isId(d.agent)) return null;
      const msg: EmoteMsg = { type: 'emote', agent: d.agent };
      if (oneOf(d.expression, EXPRESSIONS)) msg.expression = d.expression;
      // gestures are open-ended: the avatar ignores names it has no motion for
      if (isId(d.gesture)) msg.gesture = d.gesture as Gesture;
      return msg;
    }
    case 'status':
      return isId(d.agent) && oneOf(d.status, STATUSES) ? { type: 'status', agent: d.agent, status: d.status } : null;
    case 'object': {
      const st = plainState(d.state ?? {});
      if (!isId(d.id) || !st) return null;
      const msg: ObjectMsg = { type: 'object', id: d.id, state: st };
      if (isId(d.event)) msg.event = d.event;
      if (isId(d.agent)) msg.agent = d.agent;
      return msg;
    }
    case 'user_said':
      return isStr(d.text, LIMITS.sayText) ? { type: 'user_said', text: d.text, from: optStr(d.from, LIMITS.label) } : null;
    case 'heard': {
      if (!isStr(d.text, LIMITS.sayText)) return null;
      const msg: HeardMsg = { type: 'heard', text: d.text, from: optStr(d.from, LIMITS.label) };
      const to = idList(d.to);
      if (to) msg.to = to;
      return msg;
    }
    case 'time':
      return isStr(d.iso, 64) && isNum(d.daylight) ? { type: 'time', iso: d.iso, daylight: d.daylight } : null;
    case 'watching':
      return typeof d.enabled === 'boolean' ? { type: 'watching', enabled: d.enabled } : null;
    case 'error':
      return isStr(d.error, 2000) ? { type: 'error', error: d.error } : null;
    case 'play': {
      const notes = playNotes(d.notes);
      if (!isId(d.agent) || !oneOf(d.instrument, INSTRUMENTS) || !notes || !isNum(d.duration_ms) || d.duration_ms < 0) return null;
      const msg: PlayMsg = {
        type: 'play',
        agent: d.agent,
        instrument: d.instrument,
        bpm: isNum(d.bpm) ? Math.min(240, Math.max(30, d.bpm)) : 96,
        notes,
        // a piece is at most 30 s; a longer claim is clamped rather than trusted
        duration_ms: Math.min(LIMITS.durationMs, d.duration_ms),
      };
      if (isStr(d.title)) msg.title = d.title.slice(0, LIMITS.title);
      if (isStr(d.id, LIMITS.id)) msg.id = d.id;
      return msg;
    }
    case 'ambient': {
      if (!oneOf(d.effect, AMBIENT_EFFECTS)) return null;
      const msg: AmbientMsg = { type: 'ambient', effect: d.effect };
      if (isId(d.area)) msg.area = d.area;
      if (isStr(d.text)) msg.text = d.text.slice(0, LIMITS.sayText);
      return msg;
    }
    case 'reload':
      return { type: 'reload' };
    default:
      return null; // unknown types are ignored (newer servers may send more)
  }
}

/** Parse and validate one server message; returns null for anything unusable. */
export function parseServerMsg(raw: string): ServerMsg | null {
  if (raw.length > LIMITS.rawChars) return null;
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  const msg = validateServerMsg(data);
  if (!msg && isObj(data) && typeof data.type === 'string') console.debug('[world] dropped a malformed or unknown message:', data.type);
  return msg;
}
