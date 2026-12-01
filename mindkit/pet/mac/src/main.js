// The Mindform desktop pet: a face of the pet module (mindkit/pet/module/README.md in the Mindform repository).
// It receives `state`, `say`, `express`, `skin` and `letters`, and sends `text`, `touch` and `read`.

import { Link } from './patchbay.js';
import { buildSkin, loadCached, storeCached, placeholderSkin } from './skin.js';
import { Player } from './sprite.js';
import { Bubble, History } from './bubble.js';
import { Letters, setupLetters, keyOf } from './letters.js';
import { watchPet } from './gesture.js';
import { createHost } from './host.js';
import { loadSettings, saveSettings, endpoint } from './settings.js';
import { setupAsk, setupMenu, setupSettings, setupHistory } from './ui.js';

const AREA = 260; // room above the pet, in CSS pixels: for the bubble, the line to type in, the menu and the panels
const MIN_WIDTH = 300; // of the window: a bubble narrower than this reads badly
const STATUS = { idle: '空闲', awake: '醒着', dreaming: '在做梦', birth: '正在诞生', offline: '离线' };

const $ = (id) => document.getElementById(id);
const query = new URLSearchParams(location.search);
const frame = $('win');
const canvas = $('pet');

const settings = loadSettings();
const host = createHost(frame);
const player = new Player(canvas);
const history = new History();
const letters = new Letters();

let skin = null;
let state = null; // the last `state` signal on this connection; null while there is none
let skinTurn = 0;
let asked = new Set(); // the letters whose `read` went out on this connection

// Development: with ?log the page's warnings and errors also go to the dev server (POST /log), which prints them.
// For looking at the page where no console can be opened.
if (query.has('log')) {
  const tell = (line) => fetch('/log', { method: 'POST', body: line }).catch(() => {});
  for (const level of ['warn', 'error']) {
    const real = console[level];
    console[level] = (...args) => (real.apply(console, args), tell(`${level}: ${args.map(String).join(' ')}`));
  }
  window.addEventListener('error', (event) => tell(`error: ${event.message}`));
  let told = '';
  setInterval(() => {
    const report = JSON.stringify({ window: [innerWidth, innerHeight], ...window.pet.debug(), bubble: !$('bubble').hidden, asking: !$('ask').hidden });
    if (report !== told) tell(`report: ${(told = report)}`);
  }, 1000);
}

if (!host.tauri) {
  document.documentElement.classList.add('browser');
  if (query.has('bg')) document.documentElement.style.setProperty('--backdrop', query.get('bg'));
}

// ----------------------------------------------------------------------------------------------- connection

// Development only: ?quiet=…&probe=…&backoff=… (milliseconds) shorten the waits of the connection.
const timing = {};
for (const [name, option] of [['quiet', 'quiet'], ['probe', 'probeWait'], ['nudge', 'nudgeWait'], ['backoff', 'backoffMax']])
  if (Number(query.get(name)) > 0) timing[option] = Number(query.get(name));

const link = new Link({
  id: 'pet-face',
  inputs: { state: 'application/json', say: 'text/plain', express: 'text/plain', skin: 'application/json', letters: 'application/json' },
  outputs: { text: 'text/plain', touch: 'application/json', read: 'application/json' },
  timing,
  onStatus(online) {
    state = null;
    asked = new Set();
    if (online && !settings.worked) {
      settings.worked = true; // this address and key have worked once: failures from now on are not the owner's typing
      if (!settings.transient) saveSettings(settings);
    }
    refresh();
  },
  onFail(attempts) {
    refresh();
    // Three failures in a row with an address that has never worked: most likely the address or the key is wrong.
    if (attempts === 3 && !settings.worked && !panelOpen()) settingsPanel.open();
  },
  onSignal(input, { data }) {
    if (input === 'state') {
      if (!data || typeof data !== 'object' || typeof data.status !== 'string') return;
      state = data;
      refresh();
    } else if (input === 'say') {
      if (!data.trim()) return;
      history.add('pet', data, state?.name);
      if (historyPanel.isOpen) historyPanel.refresh();
      bubble.say(data);
      if (player.reaction?.name !== 'petted') player.react('talk', Math.min(3, 0.8 + data.length * 0.04)); // petting goes on
    } else if (input === 'express') {
      if (!player.express(data.trim())) console.warn('pet: the skin has no expression', JSON.stringify(data.slice(0, 64)));
    } else if (input === 'skin') {
      receiveSkin(data);
    } else if (input === 'letters') {
      receiveLetters(data);
    }
  },
});

/** What the pet shows: the Mindform's state, or `offline` while there is no connection or no state yet. */
function status() {
  return link.online && state ? state.status : 'offline';
}

/** One line about the connection, for the owner. */
function describe() {
  if (!endpoint(settings)) return settings.url ? '这个地址用不了，应是 ws://主机:端口/' : '还没有填地址';
  if (link.online) return state ? `已连接 ${state.name || link.peerId} · ${STATUS[state.status] || state.status}` : '已连接';
  if (link.attempts >= 3) return `连不上（试了 ${link.attempts} 次）：请检查地址和密钥，以及对面是否在运行`;
  return '正在连接…';
}

function refresh() {
  player.setStatus(status());
  const name = (link.online && state?.name) || 'Mindform';
  const title = `${name} · ${link.online ? STATUS[status()] || status() : '未连接'}`;
  if (title !== canvas.title) {
    canvas.title = title;
    host.setTitle(title);
  }
  if (settingsPanel.isOpen) settingsPanel.refresh();
}

function connect() {
  state = null;
  link.connect(endpoint(settings));
  refresh();
}

// ------------------------------------------------------------------------------------------------- the skin

/** Use a skin: draw with it, and make the window fit it. */
async function applySkin(next) {
  skin = next;
  player.setSkin(skin, settings.scale || skin.scale);
  const [pw, ph] = player.size;
  const width = Math.max(MIN_WIDTH, Math.ceil(pw));
  const height = Math.ceil(ph) + AREA;
  const left = Math.round((width - pw) / 2);
  frame.style.width = `${width}px`;
  frame.style.height = `${height}px`;
  frame.style.setProperty('--pet-left', `${left}px`);
  frame.style.setProperty('--pet-width', `${pw}px`);
  frame.style.setProperty('--anchor-x', `${left + skin.bubble[0] * player.scale}px`);
  frame.style.setProperty('--anchor-y', `${ph - skin.bubble[1] * player.scale}px`);
  await host.place(width, height);
}

/** A `skin` signal. A skin that cannot be read changes nothing: the pet keeps the one it has. */
async function receiveSkin(payload) {
  if (payload && payload.hash && payload.hash === skin?.hash) return;
  const turn = ++skinTurn;
  try {
    const next = await buildSkin(payload);
    if (turn !== skinTurn) return; // a newer skin arrived meanwhile
    await applySkin(next);
    storeCached(payload);
  } catch (error) {
    console.warn('pet: skin not used:', error.message);
  }
}

// ---------------------------------------------------------------------------------------------- the letters

/** A `letters` signal: the letters the module keeps. A new one that is not read shows the envelope, and goes into
 *  the conversation record; nothing interrupts the owner. */
function receiveLetters(data) {
  const fresh = letters.receive(data);
  if (!fresh) return console.warn('pet: not letters:', JSON.stringify(data)?.slice(0, 64));
  let recorded = false;
  for (const letter of fresh) {
    if (letters.isRead(letter)) continue;
    history.add('pet', letter.title, state?.name, { letter: letter.id, time: letter.time * 1000 });
    recorded = true;
  }
  if (recorded && historyPanel.isOpen) historyPanel.refresh();
  letterPanels.refresh(fresh);
  sendReads();
}

/** Tell the module which letters the owner has opened here: once on each connection, until the module says it
 *  knows (in the next `letters`). */
function sendReads() {
  if (!link.online) return;
  for (const letter of letters.pending)
    if (!asked.has(keyOf(letter)) && link.send('read', 'application/json', { id: letter.id })) asked.add(keyOf(letter));
}

// --------------------------------------------------------------------------------------- what the owner does

const bubble = new Bubble($('bubble'));

const ask = setupAsk($('ask'), {
  send(text) {
    // The module drops what arrives while the Mindform is not connected to it: better to keep the text here.
    if (status() === 'offline') return link.online ? '它现在不在线，先留在这里' : '还没连上，先留在这里';
    if (!link.send('text', 'text/plain', text)) return '发不出去，稍后再试';
    history.add('me', text);
    return true;
  },
  onOpen() {
    closePanels();
    frame.classList.add('asking');
    host.focus();
  },
  onClose: () => frame.classList.remove('asking'),
});

const settingsPanel = setupSettings($('settings'), {
  settings,
  host,
  describe,
  onSave(changes) {
    const moved = changes.url !== settings.url || changes.key !== settings.key;
    const resized = changes.scale !== settings.scale;
    Object.assign(settings, changes);
    if (moved) settings.worked = false;
    saveSettings(settings);
    if (resized && skin) applySkin(skin);
    if (moved || !link.online) connect();
  },
});
const mindName = () => (link.online && state?.name) || 'Mindform';
const historyPanel = setupHistory($('history'), history, {
  name: mindName,
  openLetter(id) {
    const letter = letters.find(id);
    if (letter) letterPanels.read(letter);
    return Boolean(letter);
  },
});
const letterPanels = setupLetters({ envelope: $('envelope'), list: $('letters'), reader: $('letter') }, letters, {
  name: mindName,
  beforeOpen() {
    settingsPanel.close();
    historyPanel.close();
    menu.close();
    ask.close();
  },
  onOpen: sendReads,
});

const panelOpen = () => settingsPanel.isOpen || historyPanel.isOpen || letterPanels.isOpen;
function closePanels() {
  settingsPanel.close();
  historyPanel.close();
  letterPanels.close();
  menu.close();
}
const actions = {
  settings() {
    closePanels();
    ask.close();
    settingsPanel.open();
  },
  history() {
    closePanels();
    ask.close();
    historyPanel.open();
  },
  letters: () => letterPanels.openList(),
  reconnect: connect,
};
if (host.quit) actions.quit = host.quit;

const menu = setupMenu($('menu'), frame, {
  actions,
  describe: () => ({ name: mindName(), status: link.online ? STATUS[status()] || status() : '未连接' }),
});
host.onMenu((id) => actions[id]?.());

const gesture = watchPet(canvas, {
  inTouch(x, y) {
    const [tx, ty, tw, th] = skin.touch;
    const [ix, iy] = [x / player.scale, y / player.scale];
    return ix >= tx && iy >= ty && ix < tx + tw && iy < ty + th;
  },
  click: () => ask.toggle(),
  petStart: () => player.react('petted'), // at once, without asking anyone
  petEnd(seconds) {
    player.stopReaction('petted');
    if (status() !== 'offline') link.send('touch', 'application/json', { kind: 'pet', seconds });
  },
  dragStart: (event) => host.dragStart(event),
  dragMove: (event) => host.dragMove(event),
  dragEnd: (event) => host.dragEnd(event),
  menu(event) {
    ask.close();
    menu.openAt(event.clientX, event.clientY);
  },
});

// No menu of the browser's own anywhere in the window.
document.addEventListener('contextmenu', (event) => !event.target.closest('input') && event.preventDefault());

host.watchCursor({
  // Not while a panel, the menu or the line to type in is open: then the whole window takes the pointer, so that
  // the settings can always be reached (from the menu-bar item) to turn this off, should it ever misjudge.
  enabled: () => settings.clickThrough && !panelOpen() && !menu.isOpen && !ask.isOpen,
  busy: () => gesture.busy,
  solidAt(x, y) {
    const el = document.elementFromPoint(x, y);
    if (!el || el === frame || el === document.body || el === document.documentElement) return false;
    if (el !== canvas) return true;
    const box = canvas.getBoundingClientRect();
    return player.opaqueAt(x - box.left, y - box.top);
  },
});

// The network came back, or the window is looked at again: make sure the connection is alive.
window.addEventListener('online', () => link.nudge());
document.addEventListener('visibilitychange', () => document.visibilityState === 'visible' && link.nudge());

// ---------------------------------------------------------------------------------------------------- start

// For the browser console and for dev/test.mjs. Nothing here shows the key.
window.pet = {
  player,
  link: { get online() { return link.online; }, get attempts() { return link.attempts; }, nudge: () => link.nudge() },
  debug: () => ({
    online: link.online,
    status: status(),
    name: state?.name ?? null,
    skin: skin ? { hash: skin.hash, name: skin.name, cell: skin.cell, scale: player.scale } : null,
    letters: { count: letters.items.length, unread: letters.unread.length, pending: letters.pending.map((letter) => letter.id), reading: letterPanels.reading?.id ?? null },
    shown: player.shown && { layer: player.shown.layer, name: player.shown.name, frame: player.shown.frame },
    describe: describe(),
    host: host.debug(),
  }),
};

(async function start() {
  let cached = null;
  try {
    const payload = await loadCached();
    if (payload) cached = await buildSkin(payload);
  } catch (error) {
    console.warn('pet: the kept skin cannot be used:', error.message);
  }
  await applySkin(cached || placeholderSkin());
  await letters.load();
  letterPanels.refresh();
  refresh();
  if (endpoint(settings)) connect();
  else settingsPanel.open();
  window.pet.ready = true;
})();
