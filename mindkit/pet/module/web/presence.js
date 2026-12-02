// Where the Mindform is not: what a face shows and plays as it comes and goes, and calling it here (呼唤).
// Nothing here touches the page, so that it can be tested by itself (dev/unit.mjs).

export const CALL_WAIT = 60000; // how long a call waits for the Mindform to come before it says that it has not
export const UNANSWERED = 4000; // how long 她没有回应 shows before the button is itself again
export const CALL_LABEL = { idle: '呼唤', calling: '呼唤中…', unanswered: '她没有回应' };

/** What to play once as the Mindform comes here or goes from here: 'arrive', 'leave', or null when nothing changed
 *  or the skin has no such state (then the face fades in or out, as before). `states` are the skin's. */
export function passage(states, wasAway, isAway) {
  if (wasAway === isAway) return null;
  const name = isAway ? 'leave' : 'arrive';
  return states && states[name] ? name : null;
}

/** Whether something of the Mindform is drawn where it is not: the skin's `away`. */
export function hasAwayLook(states) {
  return Boolean(states && states.away);
}

/** The line pinned by the figure where the Mindform is not: where it is, or that it is nowhere. */
export function awayNote(here) {
  return typeof here === 'string' && here ? `在 ${here} 那边` : '不在';
}

/** Calling the Mindform here: idle → calling (until it comes, or CALL_WAIT) → unanswered (for UNANSWERED) → idle.
 *  While calling, another call sends nothing. `send()` returns whether the call went out; `onChange(phase)` is told
 *  of every change. Timers can be given, for tests. */
export class Caller {
  constructor({ send, onChange = () => {}, wait = CALL_WAIT, linger = UNANSWERED, timers = globalThis }) {
    this.send = send;
    this.onChange = onChange;
    this.wait = wait;
    this.linger = linger;
    this.timers = timers;
    this.phase = 'idle';
    this.timer = null;
  }

  get label() {
    return CALL_LABEL[this.phase];
  }

  /** Call. False when nothing was sent: already calling, just unanswered, or the call could not go out. */
  call() {
    if (this.phase !== 'idle' || !this.send()) return false;
    this._to('calling', this.wait, () => this._to('unanswered', this.linger, () => this._to('idle')));
    return true;
  }

  /** The Mindform came here: the call is answered. */
  arrived() {
    if (this.phase !== 'idle') this._to('idle');
  }

  _to(phase, after, next) {
    this.timers.clearTimeout(this.timer);
    this.timer = after ? this.timers.setTimeout(next, after) : null;
    this.phase = phase;
    this.onChange(phase);
  }
}
