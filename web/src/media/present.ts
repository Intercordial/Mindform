import { audioSpeechTiming, type Avatar, type AvatarOverlay, type SpeechTiming } from '../character';
import type { SpeechPlayer } from './speech-player';

export interface Speaker {
  id: string;
  avatar: Avatar | null;
  overlay: AvatarOverlay;
}

/**
 * Show one line of speech. With audio (and audio on) the bubble waits for the
 * audio to start, reveals over its duration and the mouth follows the signal;
 * otherwise (or if the audio fails) the bubble types out with the placeholder
 * mouth. `onTiming` fires when the bubble appears.
 */
export function presentSay(
  speaker: Speaker,
  text: string,
  audioUrl: string | null,
  player: SpeechPlayer | null,
  onTiming?: (t: SpeechTiming) => void,
): void {
  const silent = () => {
    if (!speaker.avatar) return;
    const t = speaker.avatar.say(text);
    speaker.overlay.say(text, t);
    onTiming?.(t);
  };
  if (!audioUrl || !player) return silent();
  const queued = player.enqueue(speaker.id, audioUrl, {
    start: (durationMs, mouth) => {
      speaker.avatar?.setLipSync(mouth);
      const t = audioSpeechTiming(text, durationMs);
      speaker.overlay.say(text, t);
      onTiming?.(t);
    },
    end: () => speaker.avatar?.setLipSync(null),
    fail: silent,
  });
  if (!queued) silent();
}
