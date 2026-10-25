import 'lxgw-wenkai-webfont/lxgwwenkai-regular.css';
import 'lxgw-wenkai-webfont/lxgwwenkai-bold.css';
import './ui/styles.css';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import studio from '../../world/studio.json';
import { OverlayLayer } from './character/overlay';
import { backdropFor, daylightAt } from './daylight';
import { MediaControls } from './media/media-controls';
import { WorldClient, resolveHttpBase, resolveWorldUrl } from './net/world-client';
import type { Layout } from './protocol';
import { Chat } from './ui/chat';
import { Hud } from './ui/hud';
import type { Room } from './world/room';
import { WorldView } from './world/world-view';

const params = new URLSearchParams(location.search);
const canvas = document.getElementById('world') as HTMLCanvasElement;
const overlayRoot = document.getElementById('overlay')!;
const app = document.getElementById('app')!;

// ---- renderer / scene / camera ----------------------------------------------------
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, Number(params.get('dpr')) || 2));
renderer.setClearColor(0x000000, 0);
renderer.outputColorSpace = THREE.SRGBColorSpace;
const TONE: Record<string, THREE.ToneMapping> = {
  neutral: THREE.NeutralToneMapping,
  aces: THREE.ACESFilmicToneMapping,
  agx: THREE.AgXToneMapping,
  none: THREE.NoToneMapping,
};
renderer.toneMapping = TONE[params.get('tone') ?? 'neutral'] ?? THREE.NeutralToneMapping;
renderer.toneMappingExposure = Number(params.get('exposure')) || 1.0;
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 80);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.enablePan = false;
controls.rotateSpeed = 0.45;
controls.zoomSpeed = 0.6;

const overlays = new OverlayLayer(overlayRoot);

// ---- UI ----------------------------------------------------------------------------
let client: WorldClient;
const worldUrl = resolveWorldUrl();
const httpBase = resolveHttpBase(worldUrl);
const viewerName = params.get('name') || safeStorage('mindform.viewer') || '访客';
if (params.get('name')) safeStore('mindform.viewer', viewerName);

const hud = new Hud(app, () => client.retryNow());
const chat = new Chat(app, (text) => client.send({ type: 'user_say', text }));
// microphone, speech audio, "让她看看" and continuous observation (M5)
const media = new MediaControls({
  variant: 'studio',
  httpBase,
  send: (msg) => client.send(msg),
  viewerName: () => viewerName,
  onCaption: (c) => chat.setCaption(c),
  onTranscript: (e) => chat.add(e),
  onWatching: (w) => hud.setWatching(w.on, w.source),
});
chat.mountMic(media.micButton);
chat.mountTools(media.el);

const daylightOverride = params.has('daylight') ? THREE.MathUtils.clamp(Number(params.get('daylight')), 0, 1) : null;
let lastServerTime = 0;

function applyBackdrop(d: number): void {
  const b = backdropFor(d);
  const s = document.documentElement.style;
  s.setProperty('--sky-top', b.top);
  s.setProperty('--sky-bottom', b.bottom);
  s.setProperty('--hud-ink', b.ink);
}

// ---- camera framing ----------------------------------------------------------------
// A fixed 3/4 view. The distance is solved so the whole diorama fits in the part
// of the screen not covered by the HUD and the chat column, then the projection
// window is shifted to centre it there.
const CAM = { az: THREE.MathUtils.degToRad(36), el: THREE.MathUtils.degToRad(27) };
let currentRoom: Room | null = null;

function safeArea(w: number, h: number): { x0: number; y0: number; x1: number; y1: number } {
  const chatEl = document.querySelector('.chat') as HTMLElement | null;
  const chat = chatEl?.getBoundingClientRect();
  if (w > 980) {
    // wide: the room sits to the right of the chat column (it may tuck behind its lower part)
    return { x0: (chat?.right ?? 420) - 120, y0: 44, x1: w - 24, y1: h - 58 };
  }
  // narrow: the room sits above the chat
  return { x0: 12, y0: 64, x1: w - 12, y1: (chat?.top ?? h * 0.6) - 8 };
}

function frameCamera(room: Room): void {
  currentRoom = room;
  const w = window.innerWidth;
  const h = window.innerHeight;
  const safe = safeArea(w, h);
  const t = room.focus;
  const dir = new THREE.Vector3(Math.sin(CAM.az) * Math.cos(CAM.el), Math.sin(CAM.el), Math.cos(CAM.az) * Math.cos(CAM.el));
  const s = room.size;
  const T = 0.14;
  const corners: THREE.Vector3[] = [];
  for (const x of [-s.x / 2 - T, s.x / 2]) for (const y of [-0.18, s.y]) for (const z of [-s.z / 2 - T, s.z / 2]) corners.push(new THREE.Vector3(x, y, z));
  camera.clearViewOffset();
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  const bounds = (dist: number) => {
    camera.position.copy(t).addScaledVector(dir, dist);
    camera.lookAt(t);
    camera.updateMatrixWorld(true);
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const c of corners) {
      const p = c.clone().project(camera);
      const px = (p.x * 0.5 + 0.5) * w;
      const py = (-p.y * 0.5 + 0.5) * h;
      x0 = Math.min(x0, px); x1 = Math.max(x1, px); y0 = Math.min(y0, py); y1 = Math.max(y1, py);
    }
    return { x0, y0, x1, y1 };
  };
  let lo = 4, hi = 60;
  for (let i = 0; i < 30; i++) {
    const mid = (lo + hi) / 2;
    const b = bounds(mid);
    if (b.x1 - b.x0 <= safe.x1 - safe.x0 && b.y1 - b.y0 <= safe.y1 - safe.y0) hi = mid;
    else lo = mid;
  }
  const dist = hi;
  const b = bounds(dist);
  const dx = (safe.x0 + safe.x1) / 2 - (b.x0 + b.x1) / 2;
  const dy = (safe.y0 + safe.y1) / 2 - (b.y0 + b.y1) / 2;
  camera.setViewOffset(w, h, -dx, -dy, w, h);
  camera.updateProjectionMatrix();
  controls.target.copy(t);
  controls.minDistance = dist * 0.55;
  controls.maxDistance = dist * 1.15;
  controls.minAzimuthAngle = CAM.az - 0.55;
  controls.maxAzimuthAngle = CAM.az + 0.45;
  controls.minPolarAngle = Math.PI / 2 - CAM.el - 0.3;
  controls.maxPolarAngle = Math.PI / 2 - CAM.el + 0.22;
  controls.update();
}

function resize(): void {
  renderer.setSize(window.innerWidth, window.innerHeight, false);
  if (currentRoom) frameCamera(currentRoom);
}

// ---- world -------------------------------------------------------------------------
const view = new WorldView(
  {
    scene,
    camera,
    overlays,
    daylightOverride,
    onTranscript: (e) => chat.add(e),
    onHistory: (entries) => chat.mergeHistory(entries),
    onDaylight: (d, iso) => {
      applyBackdrop(d);
      if (iso) hud.setTime(iso);
    },
    onLayout: (layout, room) => {
      hud.setTitle(layout.title);
      frameCamera(room);
    },
    onModels: (state) => hud.setModels(state),
    speech: media.player,
    resolveUrl: (path) => new URL(path, httpBase).href,
  },
  structuredClone(studio) as unknown as Layout,
);
resize();
window.addEventListener('resize', resize);
view.spawnDefaults();
view.setDaylight(daylightAt(new Date()));

// local clock keeps the window honest until (or unless) the server sends time
window.setInterval(() => {
  if (Date.now() - lastServerTime > 120_000) view.setDaylight(daylightAt(new Date()));
}, 30_000);

client = new WorldClient({
  url: worldUrl,
  name: viewerName,
  onMessage: (msg) => {
    if (msg.type === 'time' || (msg.type === 'snapshot' && msg.time)) lastServerTime = Date.now();
    if (msg.type === 'watching') media.setWatching(msg.enabled);
    else if (msg.type === 'snapshot' && typeof msg.watching === 'boolean') media.setWatching(msg.watching);
    else if (msg.type === 'error') media.serverError(msg.error);
    view.handle(msg);
  },
  onState: (s) => {
    hud.setConnection(s);
    chat.setConnected(s.kind === 'open');
    media.setConnected(s.kind === 'open');
  },
  onOpen: () => media.onOpen(),
});
if (!params.has('offline')) {
  client.start();
  void media.init();
}

function safeStorage(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeStore(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode: the name just isn't remembered */
  }
}

// ---- optional close-up on one character (?focus=sora) for checking poses ------------
const focusId = params.get('focus');
const focusDist = Number(params.get('dist')) || 2.6;
const focusAz = THREE.MathUtils.degToRad(Number(params.get('az') ?? NaN));
const focusY = Number(params.get('fy') ?? -0.4);
const focusTmp = new THREE.Vector3();

// ---- stats (?stats) ----------------------------------------------------------------
let statsEl: HTMLPreElement | null = null;
if (params.has('stats')) {
  statsEl = document.createElement('pre');
  statsEl.className = 'stats';
  app.appendChild(statsEl);
}
let frames = 0;
let statsAcc = 0;

// ---- loop --------------------------------------------------------------------------
const timer = new THREE.Timer();
timer.connect(document);
function frame(time: number): void {
  timer.update(time);
  const dt = Math.min(timer.getDelta(), 0.1);
  view.update(dt);
  if (focusId) {
    const av = view.avatarOf(focusId);
    if (av) {
      camera.clearViewOffset();
      av.getHeadAnchor(focusTmp, focusY);
      controls.target.copy(focusTmp);
      const az = Number.isFinite(focusAz) ? focusAz : CAM.az;
      const dir = new THREE.Vector3(Math.sin(az) * Math.cos(0.12), Math.sin(0.12), Math.cos(az) * Math.cos(0.12));
      camera.position.copy(controls.target).addScaledVector(dir, focusDist);
      controls.minDistance = 0.3;
      controls.minAzimuthAngle = -Infinity;
      controls.maxAzimuthAngle = Infinity;
    }
  }
  controls.update();
  renderer.render(scene, camera);
  overlays.update(camera, window.innerWidth, window.innerHeight);
  if (statsEl) {
    frames++;
    statsAcc += dt;
    if (statsAcc > 0.5) {
      const info = renderer.info.render;
      statsEl.textContent = `${(frames / statsAcc).toFixed(1)} fps\n${info.calls} draw calls\n${(info.triangles / 1000).toFixed(1)}k tris`;
      frames = 0;
      statsAcc = 0;
    }
  }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

// handy for debugging from the console / automated screenshots
Object.assign(window, { __mindform: { view, client, media, renderer, scene, camera, controls } });
