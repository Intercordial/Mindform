// Types and validation for the viewer protocol v2 (docs/design/M7.md §8.1).
// The house's Gateway owns the world; this client only renders. The browser
// trusts its house ([X-8]): signatures were checked there, and denylisted
// content was filtered out before it got here ([X-31][X-39]). Everything is
// still validated (shapes, enums, finite numbers, sizes) and rebuilt from the
// fields this client uses, because a renderer must never trust a plot.
//
// This module has no imports, so `node --test` can load it directly (web/test).

export type Vec3 = [number, number, number];
/** A plot index `(i, j)` ([X-5]). */
export type PlotId = [number, number];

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
/** Instruments this client can sound; a kind may name others (they are played as a piano). */
export type Instrument = 'piano' | 'koto';
/** Sustained activity of a character while playing or using something. */
export type Activity = Instrument | 'feed' | 'light';
export const STATUSES: readonly AgentStatus[] = ['idle', 'thinking', 'speaking', 'sleeping', 'working'];
export type PlotStatus = 'live' | 'ruin' | 'free' | 'unreachable';

/** How a character holds itself once it arrives in a zone (presentation hint). */
export type Posture = 'stand' | 'sit';
export type Hands = 'rest' | 'lap' | 'desk' | 'keys';
export type Gate = 'east' | 'west' | 'south' | 'north';

/** A JSON object value (parameters, element state) as a fresh, bounded copy. */
export type JsonObject = { [key: string]: unknown };

// ---- plot information (design §4.1) ---------------------------------------------------

export interface Area {
  id: string;
  label: string;
  /** `room`, `garden`, `outdoor`, ... (a hint). */
  kind?: string;
  note?: string;
}

export interface Floor {
  area: string;
  /** [x, z] in local coordinates. */
  polygon: [number, number][];
  y: number;
}

export interface Zone {
  id: string;
  area: string;
  label: string;
  /** Local coordinates; y is ignored (the floor decides). */
  pos: Vec3;
  /** Point the character faces and looks at by default (local; default: ahead, +z). */
  face: Vec3;
  posture?: Posture;
  hands?: Hands;
  /** Hip anchor when seated: x/z on the floor plane, y = seat surface height (local). */
  seat?: Vec3;
  /** How many characters fit side by side (default 2) and their spacing in metres. */
  slots?: number;
  slot_spacing?: number;
  links: string[];
  gate?: Gate;
}

export interface AssetRef {
  package: string;
  path: string;
}

export interface PlotElement {
  id: string;
  kind: string;
  /** Local coordinates; for most kinds the bottom centre. */
  pos: Vec3;
  /** Degrees around +Y; at 0 the element's front faces +Z. */
  yaw: number;
  params: JsonObject;
  area: string;
  zone?: string;
  /** Who placed it ([X-28]). */
  by?: string;
  /** The definition's author ([X-27]). */
  author?: string;
  author_name?: string;
  /** The Gateway verified the author's signature ([X-27]); unattributed elements are shown as such. */
  attributed: boolean;
  asset?: AssetRef;
}

/** Bounding box: fixed, or read from a parameter. */
export type BBox = Vec3 | { param: string; default: Vec3 };

/** What this client reads of a kind definition (plot kinds, `plot/<name>`). */
export interface KindDef {
  id: string;
  label: string;
  bbox?: BBox;
  uses: { id: string; label: string }[];
  instrument?: string;
}

export interface AssetFile {
  path: string;
  type: string;
  size: number;
  sha256: string;
}

export interface AssetManifest {
  /** Package id (hash of the manifest), when the house adds it. */
  package?: string;
  files: AssetFile[];
  author?: string;
  licence?: string;
}

export interface PlotInfo {
  plot?: PlotId;
  holder?: string;
  version?: number;
  /** Minutes east of UTC. */
  utc_offset: number;
  title?: string;
  spawn?: string;
  areas: Area[];
  floors: Floor[];
  zones: Zone[];
  elements: PlotElement[];
  kinds: KindDef[];
  assets: AssetManifest[];
}

// ---- presences ---------------------------------------------------------------------

/** A presence as the Gateway shows it (design §8.1 `Agent`). */
export interface AgentInfo {
  /** fingerprint16(key): how the browser names a character. */
  id: string;
  key: string;
  name: string;
  /** `char/sora`, ... resolved locally ([X-31]); null: a generic figure. */
  avatar: string | null;
  /** The owner's window: present, never drawn. */
  window: boolean;
  /** One of this house's minds (identified by key). */
  mine: boolean;
  /** Present only when the agent certificate verified ([X-7]). */
  agent: { operator: string; operator_name?: string } | null;
  zone: string | null;
  area: string | null;
  expression: Expression;
  status: AgentStatus;
}

export interface WorldTime {
  iso: string;
  daylight: number;
}

// ---- server -> client ------------------------------------------------------

/** One recent talk item, so a reloaded page keeps the conversation (`ts`: Unix seconds). */
export type TranscriptItem =
  | { type: 'say'; agent: string; name?: string; avatar?: string; text: string; ts?: number; plot?: PlotId }
  | { type: 'user_said'; text: string; from?: string; ts?: number; plot?: PlotId }
  | { type: 'heard'; text: string; from?: string; ts?: number; plot?: PlotId; to?: string[] };

/** First message after connecting, and again whenever the focus changes. */
export interface WorldMsg {
  type: 'world';
  you: { key: string; name: string };
  home: PlotId;
  focus: PlotId;
  time?: WorldTime;
  transcript?: TranscriptItem[];
  watching?: boolean;
}
/** One plot of the 3x3 window: on subscribe, on a new snapshot, on a status change. */
export interface PlotMsg {
  type: 'plot';
  plot: PlotId;
  status: PlotStatus;
  holder?: { key: string; name?: string };
  readonly: boolean;
  info?: PlotInfo;
  states?: Record<string, JsonObject>;
  presences?: AgentInfo[];
  version?: number;
}
/** A plot left the 3x3 window. */
export interface UnplotMsg { type: 'unplot'; plot: PlotId }
export interface JoinedMsg { type: 'joined'; plot: PlotId; agent: AgentInfo }
export interface LeftMsg { type: 'left'; plot: PlotId; agent: string }
export interface MoveMsg { type: 'move'; plot: PlotId; agent: string; to: string }
export interface LookMsg { type: 'look'; plot: PlotId; agent: string; target: string | null }
export interface SayMsg {
  type: 'say';
  plot: PlotId;
  /** null: the owner's window, heard in the whole plot. */
  area: string | null;
  agent: string;
  text: string;
  id?: string;
  /** Synthesized speech, e.g. "/audio/<id>.mp3" (only when some viewer has audio on). */
  audio?: string;
  duration_ms?: number;
  tone?: Tone;
}
export interface EmoteMsg { type: 'emote'; plot: PlotId; agent: string; expression?: Expression; gesture?: Gesture }
export interface StatusMsg { type: 'status'; plot: PlotId; agent: string; status: AgentStatus }
/** An element changed state, or fired an event (`effect` is a hint for renderers). */
export interface ElementMsg {
  type: 'element';
  plot: PlotId;
  id: string;
  state: JsonObject;
  agent?: string;
  event?: { text?: string; effect?: string };
}
/** One note or chord: start `t` and length `d` in beats, MIDI pitches, optional velocity 0..1. */
export interface PlayNote { t: number; d: number; midi: number[]; v?: number }
/** A character plays an instrument (synthesized by the viewer). */
export interface PlayMsg {
  type: 'play';
  plot?: PlotId;
  area?: string | null;
  agent: string;
  element?: string;
  instrument: string;
  bpm: number;
  notes: PlayNote[];
  duration_ms: number;
  title?: string;
  id?: string;
}
export interface UserSaidMsg { type: 'user_said'; text: string; from?: string; plot?: PlotId }
export interface TimeMsg { type: 'time'; iso: string; daylight: number }
/** The owner's recognized speech, as it was passed to the minds. */
export interface HeardMsg {
  type: 'heard';
  text: string;
  from?: string;
  plot?: PlotId;
  /** The characters it was addressed to (the server's choice: a name, a pinch, facing, nearest, host), by browser id. */
  to?: string[];
}
/** Continuous observation on/off, so every viewer can show it. */
export interface WatchingMsg { type: 'watching'; enabled: boolean }
/** Something this viewer sent could not be handled (a glance that was not delivered, a refused focus). */
export interface ErrorMsg { type: 'error'; error: string }
/** The owner talked over this character's line (barge-in, R1): stop its speech audio. */
export interface SpeechCutMsg { type: 'speech_cut'; agent: string; plot?: PlotId }
/** A newer build of the page is on the server (sent only to viewers that sent `xr_debug` hello). */
export interface ReloadMsg { type: 'reload' }

export type ServerMsg =
  | WorldMsg
  | PlotMsg
  | UnplotMsg
  | JoinedMsg
  | LeftMsg
  | MoveMsg
  | LookMsg
  | SayMsg
  | EmoteMsg
  | StatusMsg
  | ElementMsg
  | PlayMsg
  | UserSaidMsg
  | TimeMsg
  | HeardMsg
  | WatchingMsg
  | ErrorMsg
  | SpeechCutMsg
  | ReloadMsg;

// ---- client -> server ------------------------------------------------------

/** Ignored by v2 servers; kept so an older server still learns the viewer's name. */
export interface HelloMsg { type: 'hello'; role: 'viewer'; name: string }
export interface UserSayMsg { type: 'user_say'; text: string }

export type VisionSource = 'camera' | 'screen';

/** How the client chose the addressee of a line while immersed (docs/design/XR.md §6). */
export type AddressedBy = 'pinch' | 'facing';

/**
 * One final recognized segment from the owner's microphone (interim results are never sent). `mode` (R1):
 * hands-free speech that names nobody wakes nobody unless a conversation is going on; default push-to-talk.
 * While immersed, `to` is the character the line is for (a pinch-and-hold on her, or the one the owner
 * faced while saying it: `by`), by browser id (AgentInfo.id).
 */
export interface VoiceMsg {
  type: 'voice';
  text: string;
  final: true;
  lang?: string;
  offset_ms?: number;
  mode?: 'ptt' | 'handsfree';
  to?: string;
  by?: AddressedBy;
}
/**
 * Hands-free with headphones: the owner started talking while speech audio was playing (R1). `agent` is the
 * character this viewer was playing, so its line is cut even if the server's floor window has already moved on.
 */
export interface BargeInMsg { type: 'barge_in'; agent?: string }
export interface AudioOnMsg { type: 'audio_on'; enabled: boolean }
export interface GlanceMsg { type: 'glance'; source: VisionSource; image: string }
export interface WatchMsg { type: 'watch'; enabled: boolean }
export interface WatchFrameMsg { type: 'watch_frame'; image: string; source?: VisionSource }
/** Move the owner's window to another plot (refused: an `error`, and the focus stays). */
export interface FocusMsg { type: 'focus'; plot: PlotId }

/**
 * The owner's body while immersed (docs/design/XR.md §5): the head in the focus plot, `pos` in that plot's
 * local metres (cm-rounded), heading `yaw` = atan2(fx, fz) of the head's forward (radians, the same in the
 * render and the local frame), and the character the head faces (browser id). `xr: false` on leaving.
 */
export type XRPoseMsg =
  | { type: 'xr_pose'; plot: PlotId; xr: true; pos: Vec3; yaw: number; facing: string | null }
  | { type: 'xr_pose'; xr: false };
/** A deliberate pinch on an element of a plot, or on a character (`target` = her browser id): deixis for the next line. */
export interface PointMsg { type: 'point'; plot: PlotId; target: string }
/** A recognised hand gesture (only with hand tracking, `?hands=1`), to the character faced. */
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
  | FocusMsg
  | BargeInMsg
  | XRPoseMsg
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

// ---- helpers -------------------------------------------------------------------------

/** Plot edge in metres ([X-5]). */
export const PLOT_EDGE = 128;

export const plotKey = (p: PlotId): string => `${p[0]},${p[1]}`;
export const samePlot = (a: PlotId | undefined, b: PlotId | undefined): boolean => !!a && !!b && a[0] === b[0] && a[1] === b[1];

/** `std/computer@1` -> `std/computer`; plot kinds stay as they are. */
export function kindBase(kind: string): string {
  const at = kind.indexOf('@');
  return at < 0 ? kind : kind.slice(0, at);
}

/** An element's display name ([design §4.1]: `params.label`, else the kind's label). */
export function elementLabel(el: PlotElement, kinds?: KindDef[]): string {
  const own = el.params.label;
  if (typeof own === 'string' && own) return own;
  const k = kinds?.find((d) => d.id === el.kind);
  return k?.label ?? kindBase(el.kind).replace(/^(std|plot)\//, '').replace(/_/g, ' ');
}

// ---- runtime validation ------------------------------------------------------------
// A message that fails is dropped on its own; optional parts that fail (one bad
// presence, an unknown tone, one malformed element) are left out.

/** Limits shared with the Gateway (design §3.2 genesis params, §6.1). */
export const LIMITS = {
  /**
   * Raw message size: the WebSocket frame limit of the house (design §4.2, 8 MiB). A plot message
   * carries up to 1 MiB of canonical info plus 1 MiB of states, which may grow severalfold once
   * escaped as JSON text (`\uXXXX`) and annotated by the Gateway; a smaller cap would hide valid plots.
   */
  rawChars: 8 * 1024 * 1024,
  sayText: 2000,
  title: 80,
  label: 200,
  note: 400,
  /** Note tokens per piece (a chord is one token). */
  notes: 64,
  /** MIDI pitches over all tokens. */
  pitches: 200,
  durationMs: 30_000,
  name: 80,
  areas: 64,
  floors: 256,
  polygon: 64,
  zones: 512,
  links: 32,
  elements: 4096,
  kinds: 64,
  uses: 16,
  assets: 64,
  assetFiles: 64,
  presences: 320,
  transcript: 100,
  /**
   * JSON nodes in one element's parameters / one state. Generous enough for anything the plot
   * server accepts (params live in the 1 MiB info; a state is at most 4096 bytes, so at most
   * ~2048 values), so a valid element is never dropped here.
   */
  paramNodes: 8192,
  stateNodes: 2048,
  /** Characters of one string inside parameters or state. */
  jsonString: 4000,
  /** |coordinate| in local space (a little beyond the plot, for faces and seats). */
  coord: 1024,
  /** |plot index| < 2^31 ([design §3.1]). */
  plotIndex: 2 ** 31 - 1,
} as const;

const TONES: readonly Tone[] = ['neutral', 'cheerful', 'excited', 'gentle', 'sad', 'serious', 'shy', 'angry', 'fearful'];
const STATUS_OF_PLOT: readonly PlotStatus[] = ['live', 'ruin', 'free', 'unreachable'];
const GATES: readonly Gate[] = ['east', 'west', 'south', 'north'];

const ID_RE = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;
const KIND_RE = /^(std\/[a-z0-9_]{1,40}@[0-9]{1,4}|plot\/[a-z0-9_]{1,40})$/;
const KEY_RE = /^[A-Za-z0-9+/]{43}=$/;
const HASH_RE = /^[0-9a-f]{64}$/;
const AVATAR_RE = /^[a-z0-9]+\/[a-z0-9_]{1,40}$/;
const PATH_RE = /^[a-z0-9][a-z0-9_.-]{0,63}(\/[a-z0-9][a-z0-9_.-]{0,63}){0,3}$/;
/** Speech the house synthesized: `/audio/<id>.mp3` (the mock also serves .wav); nothing else is fetched. */
const AUDIO_RE = /^\/audio\/[A-Za-z0-9_-]{1,64}\.(mp3|wav)$/;

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === 'object' && v !== null && !Array.isArray(v);
const isStr = (v: unknown, max = Infinity): v is string => typeof v === 'string' && v.length <= max;
/** Identifier strings (element, zone, area, presence ids): design §4.1 `ID`. */
export const isId = (v: unknown): v is string => typeof v === 'string' && ID_RE.test(v);
export const isKindId = (v: unknown): v is string => typeof v === 'string' && KIND_RE.test(v);
export const isKey = (v: unknown): v is string => typeof v === 'string' && KEY_RE.test(v);
export const isHash = (v: unknown): v is string => typeof v === 'string' && HASH_RE.test(v);
export const isAssetPath = (v: unknown): v is string => typeof v === 'string' && PATH_RE.test(v) && !v.includes('..');
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v);
const isCoord = (v: unknown): v is number => isNum(v) && Math.abs(v) <= LIMITS.coord;
const isVec3 = (v: unknown): v is Vec3 => Array.isArray(v) && v.length === 3 && v.every(isCoord);
const oneOf = <T extends string>(v: unknown, all: readonly T[]): v is T => typeof v === 'string' && (all as readonly string[]).includes(v);
const optStr = (v: unknown, max: number): string | undefined => (isStr(v, max) ? v : undefined);
/** Trimmed text for labels and names, with control characters removed. */
function text(v: unknown, max: number): string | undefined {
  if (typeof v !== 'string') return undefined;
  const t = v.replace(/[\u0000-\u001f\u007f]/g, ' ').trim();
  return t ? t.slice(0, max) : undefined;
}

export function isPlotId(v: unknown): v is PlotId {
  return Array.isArray(v) && v.length === 2 && v.every((x) => Number.isSafeInteger(x) && Math.abs(x as number) <= LIMITS.plotIndex);
}

/**
 * A bounded deep copy of a JSON value: finite numbers, strings, booleans,
 * null, arrays and plain objects (no `__proto__` keys), at most `depth` levels
 * and `budget.nodes` values in all. Returns undefined when anything is off.
 */
export function jsonValue(v: unknown, budget: { nodes: number }, depth = 8): unknown {
  if (--budget.nodes < 0 || depth < 0) return undefined;
  if (v === null || typeof v === 'boolean') return v;
  if (typeof v === 'number') return Number.isFinite(v) ? v : undefined;
  if (typeof v === 'string') return v.length <= LIMITS.jsonString ? v : undefined;
  if (Array.isArray(v)) {
    // (the node budget is the real bound; these only cut off absurd containers early)
    if (v.length > 4096) return undefined;
    const out: unknown[] = [];
    for (const x of v) {
      const c = jsonValue(x, budget, depth - 1);
      if (c === undefined) return undefined;
      out.push(c);
    }
    return out;
  }
  if (isObj(v)) {
    const out: JsonObject = {};
    const keys = Object.keys(v);
    if (keys.length > 4096) return undefined;
    for (const k of keys) {
      if (k === '__proto__' || k.length > 256) return undefined;
      const c = jsonValue(v[k], budget, depth - 1);
      if (c === undefined) return undefined;
      out[k] = c;
    }
    return out;
  }
  return undefined;
}

/** A bounded JSON object, or null. */
export function jsonObject(v: unknown, nodes: number): JsonObject | null {
  if (!isObj(v)) return null;
  const c = jsonValue(v, { nodes });
  return isObj(c) ? (c as JsonObject) : null;
}

function area(v: unknown): Area | null {
  if (!isObj(v) || !isId(v.id)) return null;
  const a: Area = { id: v.id, label: text(v.label, LIMITS.label) ?? v.id };
  const kind = optStr(v.kind, 32);
  if (kind) a.kind = kind;
  const note = text(v.note, LIMITS.note);
  if (note) a.note = note;
  return a;
}

function floor(v: unknown): Floor | null {
  if (!isObj(v) || !isId(v.area) || !isCoord(v.y) || !Array.isArray(v.polygon)) return null;
  const pts = v.polygon;
  if (pts.length < 3 || pts.length > LIMITS.polygon) return null;
  if (!pts.every((p) => Array.isArray(p) && p.length === 2 && isCoord(p[0]) && isCoord(p[1]))) return null;
  return { area: v.area, polygon: (pts as [number, number][]).map(([x, z]) => [x, z]), y: v.y };
}

function zone(v: unknown, fallbackArea: string): Zone | null {
  if (!isObj(v) || !isId(v.id) || !isVec3(v.pos)) return null;
  const pos: Vec3 = [v.pos[0], v.pos[1], v.pos[2]];
  const z: Zone = {
    id: v.id,
    area: isId(v.area) ? v.area : fallbackArea,
    label: text(v.label, LIMITS.label) ?? v.id,
    pos,
    // no facing given: look ahead (+z), at head height
    face: isVec3(v.face) ? [v.face[0], v.face[1], v.face[2]] : [pos[0], pos[1] + 1.2, pos[2] + 1],
    links: Array.isArray(v.links) ? v.links.slice(0, LIMITS.links).filter(isId) : [],
  };
  if (v.posture === 'stand' || v.posture === 'sit') z.posture = v.posture;
  if (oneOf(v.hands, ['rest', 'lap', 'desk', 'keys'] as const)) z.hands = v.hands;
  if (isVec3(v.seat)) z.seat = [v.seat[0], v.seat[1], v.seat[2]];
  if (isNum(v.slots)) z.slots = Math.max(1, Math.min(8, Math.round(v.slots)));
  if (isNum(v.slot_spacing)) z.slot_spacing = Math.max(0.1, Math.min(2, v.slot_spacing));
  if (oneOf(v.gate, GATES)) z.gate = v.gate;
  return z;
}

function element(v: unknown, fallbackArea: string, template: boolean): PlotElement | null {
  if (!isObj(v) || !isId(v.id) || !isKindId(v.kind) || !isVec3(v.pos)) return null;
  const params = v.params === undefined ? {} : jsonObject(v.params, LIMITS.paramNodes);
  if (!params) return null;
  const el: PlotElement = {
    id: v.id,
    kind: v.kind,
    pos: [v.pos[0], v.pos[1], v.pos[2]],
    yaw: isNum(v.yaw) ? Math.max(-360, Math.min(360, v.yaw)) : 0,
    params,
    area: isId(v.area) ? v.area : fallbackArea,
    // a template from the repo is ours; anything else must say so explicitly
    attributed: v.attributed === true || (template && v.attributed === undefined),
  };
  if (typeof params.label === 'string') params.label = text(params.label, LIMITS.title) ?? '';
  if (isId(v.zone)) el.zone = v.zone;
  if (isKey(v.by)) el.by = v.by;
  if (isKey(v.author)) el.author = v.author;
  const authorName = text(v.author_name, LIMITS.name);
  if (authorName) el.author_name = authorName;
  if (isObj(v.asset) && isHash(v.asset.package) && isAssetPath(v.asset.path)) el.asset = { package: v.asset.package, path: v.asset.path };
  return el;
}

function bbox(v: unknown): BBox | undefined {
  const positive = (b: unknown): b is Vec3 => isVec3(b) && b.every((x) => x > 0 && x <= 256);
  if (positive(v)) return [v[0], v[1], v[2]];
  if (isObj(v) && isStr(v.param, 64) && positive(v.default)) return { param: v.param, default: [v.default[0], v.default[1], v.default[2]] };
  return undefined;
}

function kindDef(v: unknown): KindDef | null {
  if (!isObj(v) || !isKindId(v.id)) return null;
  const k: KindDef = {
    id: v.id,
    label: text(v.label, LIMITS.title) ?? v.id,
    uses: Array.isArray(v.uses)
      ? v.uses.slice(0, LIMITS.uses).flatMap((u) => (isObj(u) && isId(u.id) ? [{ id: u.id, label: text(u.label, 120) ?? u.id }] : []))
      : [],
  };
  const b = bbox(v.bbox);
  if (b) k.bbox = b;
  if (isStr(v.instrument, 32) && /^[a-z0-9_]+$/.test(v.instrument)) k.instrument = v.instrument;
  return k;
}

function manifest(v: unknown): AssetManifest | null {
  if (!isObj(v) || !Array.isArray(v.files) || v.files.length < 1 || v.files.length > LIMITS.assetFiles) return null;
  const files: AssetFile[] = [];
  for (const f of v.files) {
    if (!isObj(f) || !isAssetPath(f.path) || !isStr(f.type, 40) || !Number.isSafeInteger(f.size) || (f.size as number) < 0 || !isHash(f.sha256)) return null;
    files.push({ path: f.path, type: f.type, size: f.size as number, sha256: f.sha256 });
  }
  const m: AssetManifest = { files };
  if (isHash(v.package)) m.package = v.package;
  if (isKey(v.author)) m.author = v.author;
  const lic = text(v.licence, 64);
  if (lic) m.licence = lic;
  return m;
}

/** Keep items that validate, up to `max`; report how many were dropped. */
function items<T>(v: unknown, max: number, parse: (x: unknown) => T | null, what: string): T[] {
  if (!Array.isArray(v)) return [];
  const out: T[] = [];
  let bad = 0;
  for (const x of v.slice(0, max)) {
    const p = parse(x);
    if (p) out.push(p);
    else bad++;
  }
  if (bad || v.length > max) console.debug(`[plot] dropped ${bad + Math.max(0, v.length - max)} malformed ${what}`);
  return out;
}

/** Unique by id (the first one wins). */
function uniq<T extends { id: string }>(list: T[]): T[] {
  const seen = new Set<string>();
  return list.filter((x) => (seen.has(x.id) ? false : (seen.add(x.id), true)));
}

/**
 * Plot information the client can draw, or null when it is unusable. Bad
 * elements, zones or floors are left out one by one. `template`: a plot
 * template from the repo (world/plots/*.json), which carries no plot, holder
 * or signatures.
 */
export function parsePlotInfo(v: unknown, opts: { template?: boolean } = {}): PlotInfo | null {
  if (!isObj(v) || !Array.isArray(v.areas) || !Array.isArray(v.zones)) return null;
  const areas = uniq(items(v.areas, LIMITS.areas, area, 'areas'));
  if (!areas.length) return null;
  const first = areas[0].id;
  const info: PlotInfo = {
    utc_offset: Number.isSafeInteger(v.utc_offset) && Math.abs(v.utc_offset as number) <= 900 ? (v.utc_offset as number) : 0,
    areas,
    floors: items(v.floors, LIMITS.floors, floor, 'floors'),
    zones: uniq(items(v.zones, LIMITS.zones, (z) => zone(z, first), 'zones')),
    elements: uniq(items(v.elements, LIMITS.elements, (e) => element(e, first, !!opts.template), 'elements')),
    kinds: uniq(items(v.kinds, LIMITS.kinds, kindDef, 'kinds')),
    assets: items(v.assets, LIMITS.assets, manifest, 'asset manifests'),
  };
  if (isPlotId(v.plot)) info.plot = [v.plot[0], v.plot[1]];
  if (isKey(v.holder)) info.holder = v.holder;
  if (Number.isSafeInteger(v.version) && (v.version as number) >= 0) info.version = v.version as number;
  const title = text(v.title, LIMITS.title);
  if (title) info.title = title;
  if (isId(v.spawn)) info.spawn = v.spawn;
  return info;
}

/** A presence, or null. */
export function agentInfo(v: unknown): AgentInfo | null {
  if (!isObj(v) || !isId(v.id)) return null;
  const a: AgentInfo = {
    id: v.id,
    key: isKey(v.key) ? v.key : '',
    name: text(v.name, LIMITS.name) ?? v.id,
    avatar: isStr(v.avatar, 82) && AVATAR_RE.test(v.avatar) ? v.avatar : null,
    window: v.window === true,
    mine: v.mine === true,
    agent: null,
    zone: isId(v.zone) ? v.zone : null,
    area: isId(v.area) ? v.area : null,
    expression: oneOf(v.expression, EXPRESSIONS) ? v.expression : 'neutral',
    status: oneOf(v.status, STATUSES) ? v.status : 'idle',
  };
  if (isObj(v.agent) && isKey(v.agent.operator)) {
    a.agent = { operator: v.agent.operator };
    const on = text(v.agent.operator_name, LIMITS.name);
    if (on) a.agent.operator_name = on;
  }
  return a;
}

function transcriptItem(v: unknown): TranscriptItem | null {
  if (!isObj(v) || !isStr(v.text, LIMITS.sayText)) return null;
  const ts = isNum(v.ts) ? v.ts : undefined;
  const plot = isPlotId(v.plot) ? ([v.plot[0], v.plot[1]] as PlotId) : undefined;
  if (v.type === 'say') {
    if (!isId(v.agent)) return null;
    const avatar = typeof v.avatar === 'string' && AVATAR_RE.test(v.avatar) ? v.avatar : undefined;
    return { type: 'say', agent: v.agent, name: text(v.name, LIMITS.name), ...(avatar ? { avatar } : {}), text: v.text, ts, plot };
  }
  if (v.type === 'user_said') return { type: 'user_said', text: v.text, from: text(v.from, LIMITS.name), ts, plot };
  if (v.type === 'heard') {
    const item: TranscriptItem = { type: 'heard', text: v.text, from: text(v.from, LIMITS.name), ts, plot };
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
  for (const x of v.slice(0, LIMITS.presences)) if (isId(x) && !out.includes(x)) out.push(x);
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

function worldTime(v: unknown): WorldTime | undefined {
  return isObj(v) && isStr(v.iso, 64) && isNum(v.daylight) ? { iso: v.iso, daylight: Math.max(0, Math.min(1, v.daylight)) } : undefined;
}

const pid = (v: PlotId): PlotId => [v[0], v[1]];

/** Validate one decoded message; null when it is unusable. */
export function validateServerMsg(data: unknown): ServerMsg | null {
  if (!isObj(data) || typeof data.type !== 'string') return null;
  const d = data;
  switch (d.type) {
    case 'world': {
      if (!isObj(d.you) || !isPlotId(d.home) || !isPlotId(d.focus)) return null;
      const msg: WorldMsg = {
        type: 'world',
        you: { key: isKey(d.you.key) ? d.you.key : '', name: text(d.you.name, LIMITS.name) ?? '' },
        home: pid(d.home),
        focus: pid(d.focus),
      };
      const t = worldTime(d.time);
      if (t) msg.time = t;
      if (typeof d.watching === 'boolean') msg.watching = d.watching;
      if (Array.isArray(d.transcript)) msg.transcript = d.transcript.slice(-LIMITS.transcript).map(transcriptItem).filter((x): x is TranscriptItem => !!x);
      return msg;
    }
    case 'plot': {
      if (!isPlotId(d.plot) || !oneOf(d.status, STATUS_OF_PLOT)) return null;
      const msg: PlotMsg = { type: 'plot', plot: pid(d.plot), status: d.status, readonly: d.readonly === true };
      if (isObj(d.holder) && isKey(d.holder.key)) msg.holder = { key: d.holder.key, name: text(d.holder.name, LIMITS.name) };
      if (d.info !== undefined && d.info !== null) {
        const info = parsePlotInfo(d.info);
        if (info) msg.info = info;
        else console.warn('[world] ignoring malformed plot info for', d.plot);
      }
      if (isObj(d.states)) {
        const states: Record<string, JsonObject> = {};
        let n = 0;
        for (const [k, s] of Object.entries(d.states)) {
          if (++n > LIMITS.elements) break;
          const st = isId(k) ? jsonObject(s, LIMITS.stateNodes) : null;
          if (st) states[k] = st;
        }
        msg.states = states;
      }
      if (Array.isArray(d.presences)) msg.presences = items(d.presences, LIMITS.presences, agentInfo, 'presences');
      if (Number.isSafeInteger(d.version)) msg.version = d.version as number;
      return msg;
    }
    case 'unplot':
      return isPlotId(d.plot) ? { type: 'unplot', plot: pid(d.plot) } : null;
    case 'joined': {
      const a = agentInfo(d.agent);
      return isPlotId(d.plot) && a ? { type: 'joined', plot: pid(d.plot), agent: a } : null;
    }
    case 'left':
      return isPlotId(d.plot) && isId(d.agent) ? { type: 'left', plot: pid(d.plot), agent: d.agent } : null;
    case 'move':
      return isPlotId(d.plot) && isId(d.agent) && isId(d.to) ? { type: 'move', plot: pid(d.plot), agent: d.agent, to: d.to } : null;
    case 'look':
      return isPlotId(d.plot) && isId(d.agent) && (d.target === null || d.target === undefined || isId(d.target))
        ? { type: 'look', plot: pid(d.plot), agent: d.agent, target: (d.target as string | undefined) ?? null }
        : null;
    case 'say': {
      if (!isPlotId(d.plot) || !isId(d.agent) || !isStr(d.text, LIMITS.sayText)) return null;
      const msg: SayMsg = { type: 'say', plot: pid(d.plot), area: isId(d.area) ? d.area : null, agent: d.agent, text: d.text };
      if (isStr(d.id, 64)) msg.id = d.id;
      if (isStr(d.audio, 300) && AUDIO_RE.test(d.audio)) msg.audio = d.audio;
      if (isNum(d.duration_ms) && d.duration_ms > 0) msg.duration_ms = Math.min(120_000, d.duration_ms);
      if (oneOf(d.tone, TONES)) msg.tone = d.tone;
      return msg;
    }
    case 'emote': {
      if (!isPlotId(d.plot) || !isId(d.agent)) return null;
      const msg: EmoteMsg = { type: 'emote', plot: pid(d.plot), agent: d.agent };
      if (oneOf(d.expression, EXPRESSIONS)) msg.expression = d.expression;
      // gestures are open-ended: the avatar ignores names it has no motion for
      if (isId(d.gesture)) msg.gesture = d.gesture as Gesture;
      return msg;
    }
    case 'status':
      return isPlotId(d.plot) && isId(d.agent) && oneOf(d.status, STATUSES) ? { type: 'status', plot: pid(d.plot), agent: d.agent, status: d.status } : null;
    case 'element': {
      const st = d.state === undefined || d.state === null ? {} : jsonObject(d.state, LIMITS.stateNodes);
      if (!isPlotId(d.plot) || !isId(d.id) || !st) return null;
      const msg: ElementMsg = { type: 'element', plot: pid(d.plot), id: d.id, state: st };
      if (isId(d.agent)) msg.agent = d.agent;
      if (isObj(d.event)) {
        const ev: { text?: string; effect?: string } = {};
        if (isStr(d.event.text)) ev.text = d.event.text.slice(0, 500);
        if (isStr(d.event.effect, 32) && /^[a-z0-9_]+$/.test(d.event.effect)) ev.effect = d.event.effect;
        if (ev.text || ev.effect) msg.event = ev;
      }
      return msg;
    }
    case 'speech_cut': {
      if (!isId(d.agent)) return null;
      return isPlotId(d.plot) ? { type: 'speech_cut', agent: d.agent, plot: pid(d.plot) } : { type: 'speech_cut', agent: d.agent };
    }
    case 'play': {
      const notes = playNotes(d.notes);
      if (!isId(d.agent) || !isStr(d.instrument, 32) || !/^[a-z0-9_]+$/.test(d.instrument) || !notes || !isNum(d.duration_ms) || d.duration_ms < 0) return null;
      const msg: PlayMsg = {
        type: 'play',
        agent: d.agent,
        instrument: d.instrument,
        bpm: isNum(d.bpm) ? Math.min(240, Math.max(30, d.bpm)) : 96,
        notes,
        // a piece is at most 30 s; a longer claim is clamped rather than trusted
        duration_ms: Math.min(LIMITS.durationMs, d.duration_ms),
      };
      if (isPlotId(d.plot)) msg.plot = pid(d.plot);
      if (d.area === null || isId(d.area)) msg.area = d.area as string | null;
      if (isId(d.element)) msg.element = d.element;
      const title = text(d.title, LIMITS.title);
      if (title) msg.title = title;
      if (isStr(d.id, 64)) msg.id = d.id;
      return msg;
    }
    case 'user_said':
    case 'heard': {
      if (!isStr(d.text, LIMITS.sayText)) return null;
      const msg: UserSaidMsg | HeardMsg = { type: d.type, text: d.text, from: text(d.from, LIMITS.name) };
      if (isPlotId(d.plot)) msg.plot = pid(d.plot);
      if (msg.type === 'heard') {
        const to = idList(d.to);
        if (to) msg.to = to;
      }
      return msg;
    }
    case 'time': {
      const t = worldTime(d);
      return t ? { type: 'time', ...t } : null;
    }
    case 'watching':
      return typeof d.enabled === 'boolean' ? { type: 'watching', enabled: d.enabled } : null;
    case 'error':
      return isStr(d.error, 2000) ? { type: 'error', error: d.error } : null;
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
