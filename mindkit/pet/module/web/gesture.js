// What the pointer does to the pet:
//
//   press and release without moving          a click
//   press on the head and rub                 petting; it ends on release, or after a pause without movement
//   press elsewhere on the pet and move       dragging the window
//   the secondary button                      the menu
//
// `on` holds the callbacks: inTouch(x, y) -> bool (canvas CSS pixels), click(), petStart(), petEnd(seconds),
// dragStart(event), dragMove(event), dragEnd(event), menu(event).

const MOVE = 5; // CSS pixels the pointer must travel before a press becomes a rub or a drag
const PAUSE = 800; // milliseconds without movement that end a petting gesture

export function watchPet(canvas, on) {
  let press = null; // {id, x, y, mode: 'pressed' | 'petting' | 'rested' | 'dragging', zone, start, last}
  let pause = null;

  const place = (event) => {
    const box = canvas.getBoundingClientRect();
    return [event.clientX - box.left, event.clientY - box.top];
  };

  function endPetting(until) {
    clearTimeout(pause);
    const seconds = Math.max(0.1, Math.round((until - press.start) / 100) / 10);
    on.petEnd(seconds);
  }

  canvas.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    if (press) release(event, true, true); // the release of the last press never arrived
    const [x, y] = place(event);
    press = { id: event.pointerId, x: event.clientX, y: event.clientY, mode: 'pressed', zone: on.inTouch(x, y) ? 'head' : 'body' };
    try {
      canvas.setPointerCapture(event.pointerId);
    } catch {
      /* the pointer is already gone */
    }
  });

  canvas.addEventListener('pointermove', (event) => {
    if (!press || event.pointerId !== press.id) return;
    if (event.buttons === 0) return release(event, true); // released where the page could not see it
    const now = performance.now();
    if (press.mode === 'dragging') return on.dragMove(event);
    if (press.mode === 'petting') {
      press.last = now;
      clearTimeout(pause);
      pause = setTimeout(rest, PAUSE);
      return;
    }
    if (Math.hypot(event.clientX - press.x, event.clientY - press.y) <= MOVE) return;
    if (press.zone === 'head') {
      Object.assign(press, { mode: 'petting', start: now, last: now });
      pause = setTimeout(rest, PAUSE);
      on.petStart();
    } else {
      press.mode = 'dragging';
      on.dragStart(event);
    }

    // The hand stopped while still pressing: the gesture is over. Rubbing again from here starts a new one.
    function rest() {
      if (!press || press.mode !== 'petting') return;
      endPetting(press.last);
      Object.assign(press, { mode: 'rested', x: event.clientX, y: event.clientY });
    }
  });

  function release(event, cancelled, any = false) {
    if (!press || (!any && event.pointerId !== press.id)) return;
    const { mode } = press;
    if (mode === 'petting') endPetting(performance.now());
    press = null;
    clearTimeout(pause);
    if (mode === 'dragging') on.dragEnd(event);
    if (mode === 'pressed' && !cancelled) on.click(event);
  }
  canvas.addEventListener('pointerup', (event) => release(event, false));
  canvas.addEventListener('pointercancel', (event) => release(event, true));

  canvas.addEventListener('contextmenu', (event) => {
    event.preventDefault();
    on.menu(event);
  });

  return {
    /** Whether a press is in progress. */
    get busy() {
      return press !== null;
    },
  };
}
