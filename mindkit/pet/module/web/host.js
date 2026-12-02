// The one place that knows whether the page runs in the Tauri app or in an ordinary browser.
//
//   host.tauri                         whether this is the app
//   host.place(width, height)          make the window this size (CSS pixels), keeping the pet's feet where they are;
//                                      the first call puts the window where it was last time and shows it
//   host.dragStart/dragMove/dragEnd    the owner drags the pet: move the window
//   host.watchCursor({…})              let clicks through the empty part of the window
//   host.focus()                       take the keyboard, so the owner can type
//   host.onMenu(fn)                    fn(id) for an entry of the menu-bar item: settings, history, letters, reconnect,
//                                      call, sendOff
//   host.setTitle(text)                the Mindform's name and state, for the menu-bar item's tooltip
//   host.setPresence(line, {call, callText, sendOff})
//                                      the menu-bar item's first line ("Aki 在 phone"); whether 呼唤 can be chosen and
//                                      what it says (呼唤, 呼唤中…, 她没有回应); whether 送走 can be chosen
//   host.hostname()                    the device's name (a promise), for the default name of the place; null in a browser
//   host.quit, host.autostart          null in a browser
//   host.debug()                       what the window is doing, for dev/smoke-linux.sh
//
// In the app everything goes through `window.__TAURI__` (tauri.conf.json: withGlobalTauri) and five commands
// of src-tauri/src/main.rs. Every window command used here must be allowed in src-tauri/capabilities/default.json.
// Nothing here may break the pet: a call that fails is logged and the pet goes on without it.

const SPOT_KEY = 'pet.spot';

export function createHost(frame) {
  return window.__TAURI__ ? tauriHost(window.__TAURI__) : browserHost(frame);
}

// ---------------------------------------------------------------------------------------------- in a browser

function browserHost(frame) {
  let drag = null;
  let offset = [0, 0];
  return {
    tauri: false,
    async place() {},
    // the "window" is an element of the page: move it within the page
    dragStart(event) {
      drag = { x: event.clientX - offset[0], y: event.clientY - offset[1] };
    },
    dragMove(event) {
      if (!drag) return;
      offset = [event.clientX - drag.x, event.clientY - drag.y];
      frame.style.translate = `${offset[0]}px ${offset[1]}px`;
    },
    dragEnd() {
      drag = null;
    },
    watchCursor() {},
    focus() {},
    onMenu() {},
    setTitle(text) {
      document.title = text;
    },
    setPresence() {},
    hostname: async () => null,
    quit: null,
    autostart: null,
    debug: () => null,
  };
}

// ------------------------------------------------------------------------------------------------- in the app

function tauriHost(T) {
  const win = T.window.getCurrentWindow();
  const { LogicalSize, LogicalPosition } = T.dpi;
  const { invoke } = T.core;

  const attempt = (what, promise) =>
    Promise.resolve(promise).catch((error) => {
      console.warn(`pet: ${what}:`, error);
      return null;
    });

  let size = null; // of the window, in logical pixels
  let placing = Promise.resolve(); // one placement at a time: each starts from where the last one left the window
  let shown = false;
  let drag = null;
  const seen = { cursor: null, ignoring: false }; // for host.debug()

  /** The window's top left corner in logical screen coordinates. */
  async function origin() {
    const [position, factor] = await Promise.all([win.outerPosition(), win.scaleFactor()]);
    return [position.x / factor, position.y / factor];
  }

  /** The monitors as rectangles in logical screen coordinates: {left, top, right, bottom}, the work area of each. */
  async function screens() {
    const rect = (m) => {
      const area = m.workArea || m;
      const f = m.scaleFactor || 1;
      const [left, top] = [area.position.x / f, area.position.y / f];
      return { left, top, right: left + area.size.width / f, bottom: top + area.size.height / f };
    };
    const [all, primary] = await Promise.all([T.window.availableMonitors(), T.window.primaryMonitor()]);
    return { all: (all || []).map(rect), primary: primary ? rect(primary) : null };
  }

  /** Where the pet stands: the bottom centre of the window. The place of last time when it is still on a screen,
   *  else the bottom right corner of the primary screen. */
  async function feet(width) {
    const { all, primary } = (await attempt('monitors', screens())) || { all: [], primary: null };
    try {
      const [x, y] = JSON.parse(localStorage.getItem(SPOT_KEY));
      const on = (s) => x >= s.left + 20 && x <= s.right - 20 && y >= s.top + 60 && y <= s.bottom + 20;
      if (Number.isFinite(x) && Number.isFinite(y) && (all.some(on) || !all.length)) return [x, y];
    } catch {
      /* no place remembered */
    }
    const screen = primary || all[0];
    return screen ? [screen.right - width / 2 - 24, screen.bottom - 8] : [width / 2 + 200, 600];
  }

  let saving = null;
  function remember() {
    clearTimeout(saving);
    saving = setTimeout(async () => {
      const at = await attempt('position', origin());
      if (!at || !size) return;
      try {
        localStorage.setItem(SPOT_KEY, JSON.stringify([at[0] + size[0] / 2, at[1] + size[1]]));
      } catch {
        /* the pet then starts in the corner next time */
      }
    }, 400);
  }
  attempt('listen', win.onMoved(remember));

  return {
    tauri: true,

    place(width, height) {
      placing = placing.then(() => this._place(width, height));
      return placing;
    },
    async _place(width, height) {
      let at = null;
      if (size) {
        const corner = await attempt('position', origin());
        if (corner) at = [corner[0] + size[0] / 2, corner[1] + size[1]];
      }
      if (!at) at = await feet(width);
      size = [width, height];
      await attempt('size', win.setSize(new LogicalSize(width, height)));
      await attempt('position', win.setPosition(new LogicalPosition(Math.round(at[0] - width / 2), Math.round(at[1] - height))));
      if (!shown) {
        shown = true;
        await attempt('show', win.show());
      }
    },

    // The system moves the window (startDragging), which is smooth and takes the pointer away from the page: no
    // further movement arrives here. Should movement keep arriving, the system did not take the drag (it needs
    // the mouse event to be the current one, which is not certain when asked from a page), and the page moves
    // the window itself, following the pointer.
    dragStart(event) {
      drag = { x: event.screenX, y: event.screenY, since: performance.now(), moves: 0, manual: false, corner: null, target: null, busy: false };
      const mine = drag;
      attempt('position', origin()).then((corner) => (mine.corner = corner));
      attempt('drag', win.startDragging());
    },
    dragMove(event) {
      if (!drag) return;
      drag.moves += 1;
      if (!drag.manual && drag.moves >= 3 && performance.now() - drag.since > 250) drag.manual = true;
      if (!drag.manual || !drag.corner) return;
      drag.target = [drag.corner[0] + event.screenX - drag.x, drag.corner[1] + event.screenY - drag.y];
      if (drag.busy) return;
      const mine = drag;
      mine.busy = true;
      (async () => {
        while (mine.target) {
          const [x, y] = mine.target;
          mine.target = null;
          await attempt('position', win.setPosition(new LogicalPosition(Math.round(x), Math.round(y))));
        }
        mine.busy = false;
      })();
    },
    dragEnd() {
      drag = null;
    },

    // A transparent window still takes the clicks on its transparent parts. So: ask where the cursor is, a few
    // times a second, and while it is over a part of the window where nothing is shown, tell the window to ignore
    // the cursor. `solidAt(x, y)` says whether something is shown at a point; `busy()` whether a press is going on;
    // `enabled()` whether the owner wants this at all. Whenever in doubt the window takes the clicks, except while
    // `away()`: the Mindform is at another place and nothing of it is shown (the skin has no `away`), and every
    // click goes through.
    watchCursor({ solidAt, busy, enabled, away = () => false }) {
      let ignoring = false;
      let warned = false;
      const set = (value) => {
        if (value === ignoring) return;
        ignoring = seen.ignoring = value;
        attempt('click-through', win.setIgnoreCursorEvents(value));
      };
      const step = async () => {
        let wait = 150;
        if (away()) {
          set(true);
          seen.cursor = null;
          setTimeout(step, 250);
          return;
        }
        try {
          const at = enabled() && !busy() && size ? await invoke('cursor') : null;
          seen.cursor = at;
          if (!at) {
            set(false);
          } else {
            const [x, y] = at;
            const inside = x >= 0 && y >= 0 && x < size[0] && y < size[1];
            set(inside && !busy() && !solidAt(x, y));
            if (x > -160 && y > -160 && x < size[0] + 160 && y < size[1] + 160) wait = 40;
          }
        } catch (error) {
          set(false);
          wait = 2000;
          if (!warned) console.warn('pet: click-through:', error);
          warned = true;
        }
        setTimeout(step, wait);
      };
      step();
    },

    focus() {
      return attempt('focus', win.setFocus());
    },
    onMenu(fn) {
      attempt('listen', T.event.listen('pet-menu', (event) => fn(event.payload)));
    },
    setTitle(text) {
      attempt('title', invoke('set_title', { text }));
    },
    setPresence(line, { call, callText, sendOff }) {
      attempt('presence', invoke('set_presence', { line, call, callText, sendOff }));
    },
    async hostname() {
      return (await attempt('hostname', invoke('hostname'))) || null;
    },
    quit() {
      attempt('quit', invoke('quit'));
    },
    autostart: {
      get: () => attempt('autostart', invoke('plugin:autostart|is_enabled')),
      set: (on) => attempt('autostart', invoke(on ? 'plugin:autostart|enable' : 'plugin:autostart|disable')),
    },
    debug: () => ({ size, ...seen }),
  };
}
