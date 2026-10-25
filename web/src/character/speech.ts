/** Shared timing for speech bubbles and the placeholder mouth movement. */
export interface SpeechTiming {
  /** Milliseconds per revealed character (typewriter + mouth). */
  charMs: number;
  /** Time until the full text is revealed. */
  revealMs: number;
  /** Total time the bubble stays up. */
  totalMs: number;
}

const PAUSE = /[，。！？、；：…,.!?;:~～\s]/;

export function isPause(ch: string): boolean {
  return PAUSE.test(ch);
}

/** Roughly natural Chinese speech pace (~7 chars/s), then time to finish reading. */
export function speechTiming(text: string): SpeechTiming {
  const chars = Array.from(text);
  const charMs = 135;
  let revealMs = 0;
  for (const ch of chars) revealMs += isPause(ch) ? charMs * 2.2 : charMs;
  const readMs = Math.min(9000, 1800 + chars.length * 90);
  return { charMs, revealMs, totalMs: Math.min(20000, revealMs + readMs) };
}

/** Index of the last revealed character at time `ms` (same accounting as speechTiming). */
export function revealedCount(chars: string[], charMs: number, ms: number): number {
  let acc = 0;
  for (let i = 0; i < chars.length; i++) {
    acc += isPause(chars[i]) ? charMs * 2.2 : charMs;
    if (acc > ms) return i;
  }
  return chars.length;
}

/**
 * Timing for a bubble that accompanies real speech audio: the text reveals over
 * the audio's duration and the bubble stays a little longer for reading.
 */
export function audioSpeechTiming(text: string, durationMs: number): SpeechTiming {
  const chars = Array.from(text);
  let weight = 0;
  for (const ch of chars) weight += isPause(ch) ? 2.2 : 1;
  const revealMs = Math.max(300, durationMs);
  const charMs = weight > 0 ? revealMs / weight : revealMs;
  const tailMs = Math.min(4000, 1200 + chars.length * 40);
  return { charMs, revealMs, totalMs: revealMs + tailMs };
}
