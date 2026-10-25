// Types for the world protocol (docs/design/world-protocol.md).
// The Python world environment owns the world model; this client only renders.

export type Vec3 = [number, number, number];

export type Expression = 'neutral' | 'happy' | 'sad' | 'angry' | 'surprised' | 'relaxed';
export type Gesture = 'none' | 'wave' | 'nod' | 'shake_head' | 'think' | 'bow' | 'cheer';
export type AgentStatus = 'idle' | 'thinking' | 'speaking' | 'sleeping' | 'working';

export const EXPRESSIONS: readonly Expression[] = ['neutral', 'happy', 'sad', 'angry', 'surprised', 'relaxed'];
export const GESTURES: readonly Gesture[] = ['none', 'wave', 'nod', 'shake_head', 'think', 'bow', 'cheer'];
export const STATUSES: readonly AgentStatus[] = ['idle', 'thinking', 'speaking', 'sleeping', 'working'];

/** How a character holds itself once it arrives in a zone (client-side presentation hint). */
export type Posture = 'stand' | 'sit';
export type Hands = 'rest' | 'lap' | 'desk' | 'keys';

export interface Zone {
  id: string;
  label: string;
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

export interface LayoutObject {
  id: string;
  label: string;
  zone?: string;
  kind: string;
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
  | { type: 'heard'; text: string; from?: string; ts?: number };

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
}
export interface EmoteMsg { type: 'emote'; agent: string; expression?: Expression; gesture?: Gesture }
export interface StatusMsg { type: 'status'; agent: string; status: AgentStatus }
export interface ObjectMsg { type: 'object'; id: string; state: Record<string, unknown> }
export interface UserSaidMsg { type: 'user_said'; text: string; from?: string }
export interface TimeMsg { type: 'time'; iso: string; daylight: number }
/** The owner's recognized speech, as it was passed to the minds. */
export interface HeardMsg { type: 'heard'; text: string; from?: string }
/** Continuous observation on/off, so every viewer can show it. */
export interface WatchingMsg { type: 'watching'; enabled: boolean }
/** Something this viewer sent could not be handled (e.g. a glance that was not delivered). */
export interface ErrorMsg { type: 'error'; error: string }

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
  | ErrorMsg;

// ---- client -> server ------------------------------------------------------

export interface HelloMsg { type: 'hello'; role: 'viewer'; name: string }
export interface UserSayMsg { type: 'user_say'; text: string }

export type VisionSource = 'camera' | 'screen';

/** One final recognized segment from the owner's microphone (interim results are never sent). */
export interface VoiceMsg { type: 'voice'; text: string; final: true; lang?: string; offset_ms?: number }
export interface AudioOnMsg { type: 'audio_on'; enabled: boolean }
export interface GlanceMsg { type: 'glance'; source: VisionSource; image: string }
export interface WatchMsg { type: 'watch'; enabled: boolean }
export interface WatchFrameMsg { type: 'watch_frame'; image: string }

export type ClientMsg = HelloMsg | UserSayMsg | VoiceMsg | AudioOnMsg | GlanceMsg | WatchMsg | WatchFrameMsg;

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

const SERVER_TYPES = new Set([
  'snapshot', 'move', 'look', 'say', 'emote', 'status', 'object', 'user_said', 'time', 'heard', 'watching', 'error',
]);

/** Parse and minimally validate one server message; returns null for anything unusable. */
export function parseServerMsg(raw: string): ServerMsg | null {
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!data || typeof data !== 'object') return null;
  const type = (data as { type?: unknown }).type;
  if (typeof type !== 'string' || !SERVER_TYPES.has(type)) return null;
  return data as ServerMsg;
}
