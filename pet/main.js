'use strict';
// Mindform desktop pet: a small transparent, frameless, always-on-top window
// showing one character from the world server's pet page (web/pet.html). The
// page speaks the same WebSocket protocol as the studio, so both show the same
// mind at the same moment.
//
//   MINDFORM_URL    world server (default http://localhost:8770, e.g. via `ssh -L 8770:localhost:8770 <server>`)
//   MINDFORM_AGENT  which character (default sora)
//   MINDFORM_TOKEN  access token, only needed when the server listens beyond localhost
//                   (it may also be given as MINDFORM_URL=http://host:8770/?token=...)

const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  desktopCapturer,
  ipcMain,
  nativeImage,
  screen,
  session,
  shell,
  systemPreferences,
} = require('electron');
const fs = require('node:fs');
const path = require('node:path');

const AGENT = process.env.MINDFORM_AGENT || 'sora';
let base;
try {
  base = new URL(process.env.MINDFORM_URL || 'http://localhost:8770');
} catch {
  console.error(`MINDFORM_URL is not a valid URL: ${process.env.MINDFORM_URL}`);
  process.exit(1);
}
// the server turns ?token= into an httponly cookie on the first page load; the page keeps working from there
const TOKEN = process.env.MINDFORM_TOKEN || base.searchParams.get('token') || '';
base.search = '';
base.hash = '';
if (!base.pathname.endsWith('/')) base.pathname += '/';
const ORIGIN = base.origin;
const BASE = base.href.replace(/\/+$/, ''); // for messages only (never contains the token)

function withToken(url) {
  if (TOKEN) url.searchParams.set('token', TOKEN);
  return url.href;
}
const petUrl = new URL('pet.html', base);
petUrl.searchParams.set('agent', AGENT);
const PET_URL = withToken(petUrl);
const STUDIO_URL = withToken(new URL('./', base));
const DEFAULT_SIZE = { width: 320, height: 480 };
const RETRY_MS = 5000;

/** @type {BrowserWindow | null} */
let win = null;
/** @type {Tray | null} */
let tray = null;
let retryTimer = null;

// ---- helpers --------------------------------------------------------------------------

function fromPetOrigin(url) {
  try {
    return new URL(url).origin === ORIGIN;
  } catch {
    return false;
  }
}

function openExternal(url) {
  if (/^https?:\/\//i.test(url)) shell.openExternal(url);
}

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

// ---- window position and size, remembered across runs -----------------------------------

const stateFile = () => path.join(app.getPath('userData'), 'window-state.json');

function loadState() {
  try {
    const s = JSON.parse(fs.readFileSync(stateFile(), 'utf8'));
    return s && typeof s === 'object' ? s : {};
  } catch {
    return {};
  }
}

function writeState() {
  if (!win || win.isDestroyed()) return;
  const state = { ...win.getBounds(), alwaysOnTop: win.isAlwaysOnTop() };
  try {
    fs.mkdirSync(path.dirname(stateFile()), { recursive: true });
    fs.writeFileSync(stateFile(), JSON.stringify(state));
  } catch (err) {
    console.warn('[pet] could not save the window position:', err.message);
  }
}

let saveTimer = null;
function saveSoon() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(writeState, 500);
}

/** A remembered position is used only if the window would still be reachable on some display. */
function initialBounds(state) {
  const width = clamp(Number(state.width) || DEFAULT_SIZE.width, 200, 1200);
  const height = clamp(Number(state.height) || DEFAULT_SIZE.height, 300, 1600);
  const x = Number(state.x);
  const y = Number(state.y);
  if (Number.isFinite(x) && Number.isFinite(y)) {
    const onScreen = screen.getAllDisplays().some(({ workArea: a }) => {
      return x + width - 60 > a.x && x + 60 < a.x + a.width && y + 30 > a.y && y + 60 < a.y + a.height;
    });
    if (onScreen) return { x, y, width, height };
  }
  // first run: bottom-right corner of the primary display
  const a = screen.getPrimaryDisplay().workArea;
  return { x: a.x + a.width - width - 24, y: a.y + a.height - height - 24, width, height };
}

// ---- menu (right click, the page's "..." button and the tray) ----------------------------

function menuTemplate() {
  return [
    {
      label: '总在最前 (Always on top)',
      type: 'checkbox',
      checked: !!win && win.isAlwaysOnTop(),
      click: (item) => {
        if (!win) return;
        win.setAlwaysOnTop(item.checked, 'floating');
        writeState();
        refreshTray();
      },
    },
    { label: '在浏览器中打开工作室 (Open the studio in the browser)', click: () => openExternal(STUDIO_URL) },
    { type: 'separator' },
    { label: '重新载入 (Reload)', click: () => load() },
    { type: 'separator' },
    { label: '退出 (Quit)', click: () => app.quit() },
  ];
}

function popupMenu() {
  if (win) Menu.buildFromTemplate(menuTemplate()).popup({ window: win });
}

/** A small ring icon drawn in code (no image files to ship). */
function trayIcon() {
  const size = 32;
  const mac = process.platform === 'darwin';
  const buf = Buffer.alloc(size * size * 4);
  const c = size / 2;
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const r = Math.hypot(x + 0.5 - c, y + 0.5 - c);
      const outer = clamp(size * 0.44 - r + 0.5, 0, 1);
      const inner = clamp(size * 0.18 - r + 0.5, 0, 1);
      // macOS: black template ring; elsewhere: teal disc with a white centre
      const [rr, gg, bb, a] = mac
        ? [0, 0, 0, outer - inner]
        : [0x39 + (0xff - 0x39) * inner, 0xc5 + (0xff - 0xc5) * inner, 0xbb + (0xff - 0xbb) * inner, outer];
      const i = (y * size + x) * 4;
      // BGRA, premultiplied
      buf[i] = Math.round(bb * a);
      buf[i + 1] = Math.round(gg * a);
      buf[i + 2] = Math.round(rr * a);
      buf[i + 3] = Math.round(255 * a);
    }
  }
  const img = nativeImage.createFromBitmap(buf, { width: size, height: size, scaleFactor: 2 });
  if (mac) img.setTemplateImage(true);
  return img;
}

function refreshTray() {
  if (tray) tray.setContextMenu(Menu.buildFromTemplate(menuTemplate()));
}

function createTray() {
  try {
    tray = new Tray(trayIcon());
    tray.setToolTip(`Mindform pet (${AGENT})`);
    refreshTray();
  } catch (err) {
    // some Linux desktops have no tray; the right-click menu still works
    console.warn('[pet] no tray icon:', err.message);
    tray = null;
  }
}

// ---- permissions: microphone, camera and screen, only for the world server's page --------

async function macMediaAccess(mediaTypes) {
  if (process.platform !== 'darwin') return true;
  const kinds = (mediaTypes && mediaTypes.length ? mediaTypes : ['audio']).map((t) =>
    t === 'video' ? 'camera' : 'microphone',
  );
  for (const kind of new Set(kinds)) {
    if (systemPreferences.getMediaAccessStatus(kind) === 'granted') continue;
    if (!(await systemPreferences.askForMediaAccess(kind))) return false;
  }
  return true;
}

function setUpPermissions() {
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((contents, permission, callback, details) => {
    const url = details.requestingUrl || contents.getURL();
    if (!fromPetOrigin(url)) return callback(false);
    if (permission === 'media') {
      macMediaAccess(details.mediaTypes).then(callback, () => callback(false));
      return;
    }
    callback(permission === 'display-capture');
  });
  ses.setPermissionCheckHandler((_contents, permission, requestingOrigin) => {
    return requestingOrigin === ORIGIN && (permission === 'media' || permission === 'display-capture');
  });
  // getDisplayMedia ("让她看看" -> 屏幕): share the display the pet is on, without a picker
  ses.setDisplayMediaRequestHandler((request, callback) => {
    const origin = request.securityOrigin || (request.frame && request.frame.url) || '';
    if (!fromPetOrigin(origin)) return callback({});
    desktopCapturer
      .getSources({ types: ['screen'], thumbnailSize: { width: 0, height: 0 } })
      .then((sources) => {
        const here = win ? screen.getDisplayMatching(win.getBounds()) : screen.getPrimaryDisplay();
        const source = sources.find((s) => s.display_id === String(here.id)) || sources[0];
        callback(source ? { video: source } : {});
      })
      .catch((err) => {
        console.warn('[pet] screen capture unavailable:', err.message);
        callback({});
      });
  });
}

// ---- the window --------------------------------------------------------------------------

function offlinePage(reason) {
  const esc = (s) => String(s).replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[ch]);
  return `<!doctype html><meta charset="utf-8"><title>Mindform</title>
<style>
  html,body{margin:0;height:100%;background:transparent;font:14px/1.5 -apple-system,'PingFang SC','Noto Sans CJK SC',sans-serif;color:#2b2a4c}
  body{display:flex;align-items:flex-end;justify-content:center;-webkit-app-region:drag;user-select:none}
  .card{margin:16px;padding:12px 16px;background:rgba(255,255,255,.94);border:2px solid #2b2a4c;border-radius:16px;box-shadow:4px 5px 0 #39c5bb}
  b{display:block;margin-bottom:4px}code{font-size:12px;word-break:break-all}small{opacity:.7}
</style>
<div class="card"><b>正在等世界服务器…</b>
<code>${esc(BASE)}</code><br><small>${esc(reason)}</small><br>
<small>SSH 隧道开着吗？ <code>ssh -L 8770:localhost:8770 &lt;server&gt;</code><br>每 ${RETRY_MS / 1000} 秒自动重试，右键有菜单。</small></div>`;
}

function load() {
  clearTimeout(retryTimer);
  if (win) win.loadURL(PET_URL).catch(() => undefined); // failures arrive via did-fail-load
}

function createWindow() {
  const state = loadState();
  win = new BrowserWindow({
    ...initialBounds(state),
    minWidth: 200,
    minHeight: 300,
    title: 'Mindform',
    transparent: true,
    frame: false,
    hasShadow: false,
    resizable: true,
    maximizable: false,
    fullscreenable: false,
    alwaysOnTop: state.alwaysOnTop !== false,
    backgroundColor: '#00000000',
    show: false,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
      backgroundThrottling: false,
      // the pet may talk without a click first (the page remembers the audio toggle)
      autoplayPolicy: 'no-user-gesture-required',
      spellcheck: false,
    },
  });
  if (win.isAlwaysOnTop()) win.setAlwaysOnTop(true, 'floating');
  win.once('ready-to-show', () => win && win.show());
  win.on('move', saveSoon);
  win.on('resize', saveSoon);
  win.on('close', writeState);
  win.on('closed', () => {
    win = null;
  });

  const contents = win.webContents;
  contents.on('context-menu', popupMenu);
  contents.on('did-fail-load', (_e, code, description, _url, isMainFrame) => {
    if (!isMainFrame || code === -3) return; // -3: aborted by a newer navigation
    console.warn(`[pet] cannot load ${BASE}: ${description} (${code})`);
    win.loadURL(`data:text/html;charset=utf-8,${encodeURIComponent(offlinePage(description))}`).catch(() => undefined);
    clearTimeout(retryTimer);
    retryTimer = setTimeout(load, RETRY_MS);
  });
  contents.on('render-process-gone', (_e, details) => {
    console.warn('[pet] page crashed:', details.reason);
    clearTimeout(retryTimer);
    retryTimer = setTimeout(load, 1000);
  });
  load();
}

// ---- app -----------------------------------------------------------------------------------

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (!win) return;
    if (win.isMinimized()) win.restore();
    win.show();
  });

  // remote content: no new windows, no navigation away from the world server
  app.on('web-contents-created', (_e, contents) => {
    contents.setWindowOpenHandler(({ url }) => {
      openExternal(url);
      return { action: 'deny' };
    });
    contents.on('will-navigate', (e, url) => {
      if (fromPetOrigin(url)) return;
      e.preventDefault();
      openExternal(url);
    });
    contents.on('will-attach-webview', (e) => e.preventDefault());
  });

  ipcMain.on('pet:menu', (e) => {
    if (win && e.sender === win.webContents && fromPetOrigin(e.senderFrame ? e.senderFrame.url : '')) popupMenu();
  });

  app.whenReady().then(() => {
    setUpPermissions();
    createWindow();
    createTray();
    app.on('activate', () => {
      if (!win) createWindow();
    });
  });

  app.on('window-all-closed', () => app.quit());
}
