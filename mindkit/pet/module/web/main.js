// The Mindform desktop pet: a face of the pet module (mindkit/pet/module/README.md in the Mindform repository).
// It says in its hello at which place it is; it receives `presence` (where the Mindform is) and `skin`, and where the
// Mindform is here also `state`, `say`, `express` and `letters`; it sends `text`, `touch`, `read`, `call` and
// `send_off`. Where the Mindform is at another place, the skin's `away` is drawn (its empty chair), with a note that
// says where it is and calls it here (呼唤); it plays `leave` as it goes and `arrive` as it comes. A skin without them:
// nothing of it is drawn, the window fades out and lets every click through, and the menu-bar item (in a browser, a
// line on the page) says where it is and can call it here. Where it is, the menu can send it away (送走).
//
// The page does not walk the pet or take pictures: it does not take the module's `move`, `look` and `see` (only the Mac
// app does), and the module answers the Mindform with an error that no face here can.

import { Link } from './patchbay.js';
import { buildSkin, loadCached, storeCached, placeholderSkin } from './skin.js';
import { Player } from './sprite.js';
import { Bubble, History } from './bubble.js';
import { Letters, setupLetters, keyOf } from './letters.js';
import { watchPet } from './gesture.js';
import { createHost } from './host.js';
import { loadSettings, saveSettings, endpoint, placeOf, defaultPlace } from './settings.js';
import { setupAsk, setupMenu, setupSettings, setupHistory } from './ui.js';
import { Caller, passage, hasAwayLook, awayNote } from './presence.js';

const AREA = 260; // room above the pet, in CSS pixels: for the bubble, the line to type in, the menu and the panels
const MIN_WIDTH = 300; // of the window: a bubble narrower than this reads badly
const STATUS = { idle: '空闲', awake: '醒着', dreaming: '在做梦', birth: '正在诞生', offline: '离线' };
const AWAY_KEY = 'pet.away'; // whether the Mindform was at another place when last heard: the window starts so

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
let awaited = null; // an expression that came before a skin that has it: {name, until}
let building = false; // a skin that arrived is being read
let asked = new Set(); // the letters whose `read` went out on this connection
let hostname = null; // the device's name, once the app has said it
let presence = null; // the last `presence`: {here, name}, where the Mindform is
let away = loadAway(); // the Mindform is at another place: here is what is there while it is not (or nothing)

/** The place this face is at. */
const place = () => placeOf(settings, hostname);

function loadAway() {
  try {
    return localStorage.getItem(AWAY_KEY) === '1';
  } catch {
    return false;
  }
}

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
  inputs: { presence: 'application/json', skin: 'application/json', state: 'application/json', say: 'text/plain', express: 'text/plain', letters: 'application/json' },
  outputs: { text: 'text/plain', touch: 'application/json', read: 'application/json', call: 'application/json', send_off: 'application/json' },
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
    if (input === 'presence') {
      if (!data || typeof data !== 'object' || !('here' in data)) return;
      presence = data;
      setAway(data.here !== place());
    } else if (input === 'state') {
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
      awaited = null;
      if (player.express(data.trim())) return;
      // Come to a new place, the expression it had may arrive before the skin is drawn: it waits for the skin.
      if (building || !skin?.hash) awaited = { name: data.trim(), until: Date.now() + 3000 };
      else console.warn('pet: the skin has no expression', JSON.stringify(data.slice(0, 64)));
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

/** Where the Mindform is, in a line: for the menu-bar item, and for the page when it is elsewhere. */
function whereLine() {
  const name = presence?.name || state?.name || 'Mindform';
  if (!away) return `${name} 在这里`;
  if (link.online && presence?.here) return `${name} 在 ${presence.here}`;
  return link.online ? `${name} 现在哪里都不在` : `${name} 不在这里`;
}

/** Whether the skin's `away` is drawn here now: the Mindform is elsewhere, and nothing is passing. */
const figure = () => away && hasAwayLook(skin?.states) && !player.passing;

let told = null; // what the menu-bar item was last told
function refresh() {
  player.setStatus(away && hasAwayLook(skin?.states) ? 'away' : status());
  // nothing of it here: fade out, unless the skin has something to draw (away) or it is still going (leave)
  frame.classList.toggle('gone', away && !figure() && !player.passing);
  const calling = caller.phase === 'calling';
  $('echo').hidden = !(calling && figure());
  $('note').hidden = !figure();
  $('note').querySelector('.where').textContent = awayNote(presence?.here);
  const name = (link.online && state?.name) || presence?.name || 'Mindform';
  const where = whereLine();
  const title = away ? `${where} · ${link.online ? '已连接' : '未连接'}` : `${name} · ${link.online ? STATUS[status()] || status() : '未连接'}`;
  if (title !== canvas.title) {
    canvas.title = title;
    host.setTitle(title);
  }
  const canCall = away && link.online && caller.phase === 'idle';
  const canSendOff = !away && link.online;
  const menuBar = JSON.stringify([where, canCall, caller.label, canSendOff]);
  if (told !== menuBar) {
    told = menuBar;
    host.setPresence(where, { call: canCall, callText: caller.label, sendOff: canSendOff });
  }
  for (const button of document.querySelectorAll('[data-do=call]')) {
    button.disabled = !canCall;
    button.textContent = caller.label;
    button.classList.toggle('calling', calling);
  }
  const card = $('away');
  card.querySelector('.where').textContent = where;
  card.classList.toggle('figure', hasAwayLook(skin?.states)); // the note by the figure says it and calls: the settings alone here
  card.hidden = !away || host.tauri || Boolean(player.passing);
  if (settingsPanel.isOpen) settingsPanel.refresh();
}

/** The Mindform is at another place (or here again): it plays `leave` (`arrive`) when the skin has it, then shows
 *  `away` (its state); without them it fades out (in). What is open here is put away. */
function setAway(on) {
  if (on !== away) {
    const played = skin && passage(skin.states, away, on);
    away = on;
    try {
      localStorage.setItem(AWAY_KEY, on ? '1' : '0');
    } catch {
      /* then the window starts shown */
    }
    if (on) {
      closePanels();
      ask.close();
      bubble.hide();
      player.express('none');
      player.stopReaction('petted');
      player.stopReaction('talk');
    } else {
      caller.arrived();
    }
    if (played) player.pass(played, refresh);
    frame.classList.toggle('away', on);
  }
  refresh();
}

/** Ask the Mindform to come here (呼唤). It decides; the module only passes the call on. Until it comes, or for a
 *  minute, the button says 呼唤中… and calling again sends nothing. */
const caller = new Caller({
  send: () => away && link.online && link.send('call', 'application/json', {}),
  onChange: () => refresh(),
  ...(Number(query.get('callwait')) > 0 && { wait: Number(query.get('callwait')) }), // development: a shorter wait
});
const call = () => caller.call();

/** Send the Mindform away from here (送走): it leaves this place, and is at none. Only from the menu. */
function sendOff() {
  if (away || !link.online) return;
  link.send('send_off', 'application/json', {});
}

function connect() {
  state = null;
  link.hello = { 'x-place': place() };
  link.connect(endpoint(settings));
  refresh();
}

// ------------------------------------------------------------------------------------------------- the skin

/** Use a skin: draw with it, and make the window fit it. */
async function applySkin(next) {
  skin = next;
  player.setSkin(skin, settings.scale || skin.scale);
  if (awaited && Date.now() < awaited.until && player.express(awaited.name)) awaited = null;
  const [pw, ph] = player.size;
  const width = Math.max(MIN_WIDTH, Math.ceil(pw));
  const height = Math.ceil(ph) + AREA;
  const left = Math.round((width - pw) / 2);
  frame.style.width = `${width}px`;
  frame.style.height = `${height}px`;
  frame.style.setProperty('--pet-left', `${left}px`);
  frame.style.setProperty('--pet-width', `${pw}px`);
  frame.style.setProperty('--pet-height', `${ph}px`);
  frame.style.setProperty('--note-x', `${left + skin.note[0] * player.scale}px`);
  frame.style.setProperty('--note-y', `${ph - skin.note[1] * player.scale}px`);
  frame.style.setProperty('--anchor-x', `${left + skin.bubble[0] * player.scale}px`);
  frame.style.setProperty('--anchor-y', `${ph - skin.bubble[1] * player.scale}px`);
  await host.place(width, height);
  refresh();
}

/** A `skin` signal. A skin that cannot be read changes nothing: the pet keeps the one it has. */
async function receiveSkin(payload) {
  if (payload && payload.hash && payload.hash === skin?.hash) return;
  const turn = ++skinTurn;
  building = true;
  try {
    const next = await buildSkin(payload);
    if (turn !== skinTurn) return; // a newer skin arrived meanwhile
    await applySkin(next);
    storeCached(payload);
  } catch (error) {
    console.warn('pet: skin not used:', error.message);
  } finally {
    if (turn === skinTurn) building = false;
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
  place: () => defaultPlace(hostname) || 'browser',
  onSave(changes) {
    const moved = changes.url !== settings.url || changes.key !== settings.key;
    const placed = changes.place !== settings.place;
    const resized = changes.scale !== settings.scale;
    Object.assign(settings, changes);
    if (moved) settings.worked = false;
    saveSettings(settings);
    if (resized && skin) applySkin(skin);
    if (moved || placed || !link.online) connect();
  },
});
const mindName = () => (link.online && state?.name) || 'Mindform';
const historyPanel = setupHistory($('history'), history, {
  name: mindName,
  openLetter(id) {
    const letter = !away && letters.find(id);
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
  // offered in the menus only where they make sense: calling where it is not, sending away and letters where it is
  get call() {
    return away ? call : null;
  },
  get sendOff() {
    return away ? null : sendOff;
  },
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
  get letters() {
    return away ? null : () => letterPanels.openList(); // the letters are at the Mindform's feet, where it is
  },
  reconnect: connect,
};
if (host.quit) actions.quit = host.quit;

const menu = setupMenu($('menu'), frame, {
  actions,
  describe: () => ({ name: mindName(), status: link.online ? STATUS[status()] || status() : '未连接' }),
});
host.onMenu((id) => actions[id]?.());
$('away').querySelector('[data-do=call]').addEventListener('click', call);
$('note').querySelector('[data-do=call]').addEventListener('click', call);
$('away').querySelector('[data-do=settings]').addEventListener('click', () => actions.settings());

const gesture = watchPet(canvas, {
  inTouch(x, y) {
    const [tx, ty, tw, th] = skin.touch;
    const [ix, iy] = [x / player.scale, y / player.scale];
    return ix >= tx && iy >= ty && ix < tx + tw && iy < ty + th;
  },
  click: () => !away && ask.toggle(), // where it is not, there is no one to talk to
  petStart: () => !away && player.react('petted'), // at once, without asking anyone
  petEnd(seconds) {
    player.stopReaction('petted');
    if (!away && status() !== 'offline') link.send('touch', 'application/json', { kind: 'pet', seconds });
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
  away: () => away && !figure() && !panelOpen() && !menu.isOpen, // nothing shown: every click goes through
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
    place: place(),
    away,
    presence,
    calling: caller.phase,
    note: $('note').hidden ? null : $('note').querySelector('.where').textContent,
    status: status(),
    name: state?.name ?? null,
    skin: skin ? { hash: skin.hash, name: skin.name, cell: skin.cell, scale: player.scale } : null,
    letters: { count: letters.items.length, unread: letters.unread.length, pending: letters.pending.map((letter) => letter.id), reading: letterPanels.reading?.id ?? null },
    shown: player.shown && { layer: player.shown.layer, name: player.shown.name, frame: player.shown.frame },
    gone: frame.classList.contains('gone'),
    describe: describe(),
    host: host.debug(),
  }),
};

(async function start() {
  frame.classList.toggle('away', away);
  hostname = await host.hostname();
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
