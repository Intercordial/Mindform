import type { PlayMsg } from '../protocol';

/**
 * Route channels of the speech player (`SpeechPlayer.setRoute`): speech uses
 * its speaker's id, ambient sounds 'wind_chime' / 'bird', and a piece names
 * what is played and where, so XR spatial audio can place it at the instrument:
 * `play|<plot i,j or ''>|<element or ''>|<instrument>` ('|' is in no id).
 * No imports at run time: Node tests it (web/test/pick.test.ts).
 */
export function playChannel(msg: Pick<PlayMsg, 'plot' | 'element' | 'instrument'>): string {
  return `play|${msg.plot ? `${msg.plot[0]},${msg.plot[1]}` : ''}|${msg.element ?? ''}|${msg.instrument}`;
}

/** The parts of a `playChannel`, or null for other channels. */
export function parsePlayChannel(channel: string): { plot: string; element: string; instrument: string } | null {
  const parts = channel.split('|');
  return parts.length === 4 && parts[0] === 'play' ? { plot: parts[1], element: parts[2], instrument: parts[3] } : null;
}
