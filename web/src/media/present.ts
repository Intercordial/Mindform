import { audioSpeechTiming, type Avatar, type AvatarOverlay, type SpeechTiming } from '../character';
import type { SpeechPlayer } from './speech-player';

/** Bubbles show at most this many characters (the transcript keeps the whole line). */
export const BUBBLE_MAX_CHARS = 280;

/** The text a bubble shows for a line: long speech is cut with an ellipsis. */
export function bubbleText(text: string): string {
  const chars = Array.from(text);
  return chars.length > BUBBLE_MAX_CHARS ? `${chars.slice(0, BUBBLE_MAX_CHARS - 1).join('')}…` : text;
}

export interface Speaker {
  id: string;
  avatar: Avatar | null;
  overlay: AvatarOverlay;
}

/**
 * Show one line of speech. With audio (and audio on) the bubble waits for the
 * audio to start, reveals over its duration and the mouth follows the signal;
 * otherwise (or if the audio fails) the bubble types out with the placeholder
 * mouth. `onTiming` fires when the bubble appears. `queue`: lines in the same
 * queue play one after another (default: per speaker). `agent`: the browser's id
 * of the character saying it (what a barge-in or `speech_cut` stops).
 */
export function presentSay(
  speaker: Speaker,
  text: string,
  audioUrl: string | null,
  player: SpeechPlayer | null,
  onTiming?: (t: SpeechTiming) => void,
  queue: string = speaker.id,
  agent: string = speaker.id,
): void {
  text = bubbleText(text);
  const silent = () => {
    if (!speaker.avatar) return;
    const t = speaker.avatar.say(text);
    speaker.overlay.say(text, t);
    onTiming?.(t);
  };
  if (!audioUrl || !player) return silent();
  const queued = player.enqueue(
    queue,
    audioUrl,
    {
      start: (durationMs, mouth) => {
        speaker.avatar?.setLipSync(mouth);
        const t = audioSpeechTiming(text, durationMs);
        speaker.overlay.say(text, t);
        onTiming?.(t);
      },
      end: () => speaker.avatar?.setLipSync(null),
      fail: silent,
    },
    agent,
  );
  if (!queued) silent();
}
