// What a face does where the Mindform is not, without a browser: web/presence.js.   npm test
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { Caller, CALL_LABEL, passage, hasAwayLook, awayNote } from '../../module/web/presence.js';

/** Timers that run when told to. */
function clock() {
  let now = 0;
  let next = 1;
  const due = new Map();
  return {
    setTimeout(fn, ms) {
      due.set(next, { fn, at: now + ms });
      return next++;
    },
    clearTimeout(id) {
      due.delete(id);
    },
    advance(ms) {
      now += ms;
      for (const [id, { fn, at }] of [...due].sort((a, b) => a[1].at - b[1].at))
        if (at <= now && due.has(id)) {
          due.delete(id);
          fn();
        }
    },
  };
}

test('which passage plays: leave as it goes, arrive as it comes, only what the skin has', () => {
  const all = { idle: {}, away: {}, arrive: {}, leave: {} };
  assert.equal(passage(all, false, true), 'leave');
  assert.equal(passage(all, true, false), 'arrive');
  assert.equal(passage(all, true, true), null);
  assert.equal(passage(all, false, false), null);
  assert.equal(passage({ idle: {} }, false, true), null, 'a skin without it fades as before');
  assert.equal(passage({ idle: {}, arrive: {} }, false, true), null);
  assert.equal(passage(null, true, false), null);
  assert.equal(hasAwayLook(all), true);
  assert.equal(hasAwayLook({ idle: {} }), false);
  assert.equal(hasAwayLook(undefined), false);
});

test('the note says where it is, or that it is nowhere', () => {
  assert.equal(awayNote('MBP'), '在 MBP 那边');
  assert.equal(awayNote(null), '不在');
  assert.equal(awayNote(''), '不在');
  assert.equal(awayNote(undefined), '不在');
});

test('呼唤: one signal while it waits; answered when it comes; 她没有回应 after the wait, then ready again', () => {
  const timers = clock();
  const sent = [];
  const phases = [];
  let up = true;
  const caller = new Caller({ send: () => up && sent.push(1) > 0, onChange: (p) => phases.push(p), wait: 60000, linger: 4000, timers });
  assert.equal(caller.label, CALL_LABEL.idle);
  assert.equal(caller.call(), true);
  assert.equal(caller.label, '呼唤中…');
  for (let i = 0; i < 5; i++) assert.equal(caller.call(), false);
  assert.equal(sent.length, 1, 'clicks while calling send nothing');
  timers.advance(59999);
  assert.equal(caller.phase, 'calling');
  timers.advance(1);
  assert.equal(caller.label, '她没有回应');
  assert.equal(caller.call(), false, 'not while it says so');
  timers.advance(4000);
  assert.equal(caller.label, '呼唤');
  assert.deepEqual(phases, ['calling', 'unanswered', 'idle']);

  caller.call();
  timers.advance(10000);
  caller.arrived();
  assert.equal(caller.phase, 'idle');
  timers.advance(100000);
  assert.equal(caller.phase, 'idle', 'an answered call does not time out later');
  caller.arrived();
  assert.deepEqual(phases.slice(3), ['calling', 'idle'], 'arriving when not called changes nothing');

  up = false;
  assert.equal(caller.call(), false, 'a call that cannot go out is not a call');
  assert.equal(caller.phase, 'idle');
});
