import 'lxgw-wenkai-webfont/lxgwwenkai-regular.css';
import 'lxgw-wenkai-webfont/lxgwwenkai-bold.css';
import './ui/styles.css';
import './ui/tones.css';
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import houseTemplate from '../../world/plots/house.json';
import meadowTemplate from '../../world/plots/meadow.json';
import { OverlayLayer } from './character/overlay';
import { CHARACTERS } from './characters';
import { backdropFor, daylightAt } from './daylight';
import { InstrumentPlayer } from './media/instruments';
import { MediaControls } from './media/media-controls';
import { WorldClient, resolveHttpBase, resolveWorldUrl, stripTokenFromAddress } from './net/world-client';
import { parsePlotInfo, parseServerMsg, plotKey, samePlot, type AgentInfo, type PlayMsg, type PlotId, type PlotInfo } from './protocol';
import { AreaSwitch } from './ui/area-switch';
import { Chat } from './ui/chat';
import { Hud } from './ui/hud';
import { AssetLoader } from './world/assets';
import { CameraRig } from './world/camera-rig';
import { FrameBudget, QUALITY, chooseQuality, profile, setQuality } from './world/quality';
import { MAP_VIEW, WorldView, type ElementEffect } from './world/world-view';
import { XRFeed, XRMode } from './xr';

stripTokenFromAddress();
const params = new URLSearchParams(location.search);
const offline = params.has('offline');
// phones: portrait (narrow) or landscape (short); the same queries as in styles.css
const phoneLayout = matchMedia('(max-width: 760px), (max-height: 500px) and (orientation: landscape)');
const phoneLandscape = matchMedia('(max-height: 500px) and (orientation: landscape)');

const canvas = document.getElementById('world') as HTMLCanvasElement;
// WebXR emulators (IWER, the Immersive Web Emulator extension) re-append the canvas after a session: put it back
const canvasNext = canvas.nextSibling;
const overlayRoot = document.getElementById('overlay')!;
const app = document.getElementById('app')!;

// ---- renderer / scene / camera ----------------------------------------------------
// quality: phones and weak GPUs get the low-power profile (`?quality=high|low` forces one)
setQuality(chooseQuality(params.get('quality')));
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
const pixelRatio = () => Math.min(window.devicePixelRatio, Number(params.get('dpr')) || QUALITY.dprCap);
renderer.setPixelRatio(pixelRatio());
// WebXR (docs/design/XR.md): frames come from setAnimationLoop; nothing changes until a session starts
renderer.xr.enabled = true;
document.documentElement.dataset.quality = QUALITY.level;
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
// clipping follows the view (camera-rig): close views as in M6, wide ones out to the neighbouring plots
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
// asset packages ([X-31]): on by default, off with ?assets=0 and in the low-power profile (?assets=1 forces them)
const assetsOn = params.get('assets') === '1' || (params.get('assets') !== '0' && QUALITY.level === 'high');

const hud = new Hud(app, () => client.retryNow());
// the DOM feeds, fanned out to the in-world UI while immersed
const feed = new XRFeed();
let xr: XRMode | null = null;
// typed lines go through the media controls: with observation on, a fresh frame goes first (M6)
const chat = new Chat(app, (text) => media.sendText(text));
// microphone, speech audio, "让她看看" and continuous observation (M5)
const media = new MediaControls({
  variant: 'studio',
  httpBase,
  send: (msg) => client.send(msg),
  viewerName: () => viewerName,
  onCaption: (c) => {
    chat.setCaption(c);
    feed.caption(c);
  },
  onTranscript: (e) => {
    chat.add(e);
    feed.entry(e);
  },
  onWatching: (w) => hud.setWatching(w.on, w.source),
  onUnsent: (text) => chat.restore(text),
});
chat.mountMic(media.micButton);
chat.mountTools(media.el);
const instruments = new InstrumentPlayer(media.player);
const areaSwitch = new AreaSwitch(app, (id) => goView(id), (id) => view.memberStyle(id));
// on phones the area switch sits in the thumb row above the composer
function placeAreaSwitch(): void {
  const parent = phoneLayout.matches ? chat.barSlot : app;
  if (areaSwitch.el.parentElement !== parent) parent.appendChild(areaSwitch.el);
}
placeAreaSwitch();
phoneLayout.addEventListener('change', placeAreaSwitch);

// the licence line is one line on phones: tap to read it all (the link still works)
const credit = document.querySelector('.credit') as HTMLElement | null;
credit?.addEventListener('click', (e) => {
  if ((e.target as HTMLElement).closest('a')) return;
  credit.classList.toggle('open');
});

// on-screen keyboard: keep the composer above it (iOS and Android overlay the page with it)
const vv = window.visualViewport;
function trackKeyboard(): void {
  if (!vv) return;
  const kb = Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop));
  document.documentElement.style.setProperty('--kb', `${kb}px`);
  document.body.classList.toggle('kb-open', kb > 80);
}
vv?.addEventListener('resize', trackKeyboard);
vv?.addEventListener('scroll', trackKeyboard);
chat.inputEl.addEventListener('blur', () => {
  // iOS may leave the page scrolled after the keyboard closes
  window.setTimeout(() => {
    trackKeyboard();
    if (window.scrollY) window.scrollTo(0, 0);
  }, 120);
});

const daylightOverride = params.has('daylight') ? THREE.MathUtils.clamp(Number(params.get('daylight')), 0, 1) : null;
let lastServerTime = 0;

function applyBackdrop(d: number): void {
  const b = backdropFor(d);
  const s = document.documentElement.style;
  s.setProperty('--sky-top', b.top);
  s.setProperty('--sky-bottom', b.bottom);
  s.setProperty('--hud-ink', b.ink);
  s.setProperty('--night', String(1 - THREE.MathUtils.smoothstep(d, 0.06, 0.32)));
}

/** A field of small stars for the night sky behind the canvas (drawn once). */
function paintStars(): void {
  const el = document.querySelector('#sky .stars') as HTMLElement | null;
  if (!el) return;
  const c = document.createElement('canvas');
  c.width = 512;
  c.height = 384;
  const g = c.getContext('2d')!;
  let seed = 7;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  for (let i = 0; i < 160; i++) {
    const r = rnd() < 0.9 ? 0.6 + rnd() * 0.6 : 1.3 + rnd() * 0.6;
    g.fillStyle = `rgba(255, ${235 + rnd() * 20}, ${210 + rnd() * 45}, ${0.35 + rnd() * 0.6})`;
    g.beginPath();
    g.arc(rnd() * 512, rnd() * 384, r, 0, Math.PI * 2);
    g.fill();
  }
  el.style.backgroundImage = `url(${c.toDataURL('image/png')})`;
}
paintStars();

// ---- camera ------------------------------------------------------------------------
// One viewpoint per area of the focus plot (and the map), each solved so the
// area fits the part of the screen not covered by the HUD and the chat column.
function safeArea(w: number, h: number): { x0: number; y0: number; x1: number; y1: number; spill?: number } {
  const chatEl = document.querySelector('.chat') as HTMLElement | null;
  const chat = chatEl?.getBoundingClientRect();
  const hud = (document.querySelector('.hud') as HTMLElement | null)?.getBoundingClientRect();
  if (w > 980) {
    // wide: the scene sits to the right of the chat column (it may tuck behind its lower part)
    return { x0: (chat?.right ?? 420) - 120, y0: 64, x1: w - 24, y1: h - 58 };
  }
  if (phoneLandscape.matches) {
    // landscape phone: the scene to the right of the notebook, under the slim HUD
    return { x0: (chat?.right ?? w * 0.45) + 6, y0: (hud?.bottom ?? 40) + 2, x1: w - 8, y1: h - 18 };
  }
  // narrow: the scene sits above the chat; on a phone it may spill over the sides a little (bigger scene)
  return { x0: 8, y0: (hud?.bottom ?? 60) + 6, x1: w - 8, y1: (chat?.top ?? h * 0.6) - 6, spill: phoneLayout.matches ? 1.15 : 1 };
}
const rig = new CameraRig(camera, controls, safeArea);
// `?view=` and the remembered view name an area of the home plot (studio, garden) or the map
const viewParam = params.get('view');
const startView = viewParam === 'map' ? MAP_VIEW : (viewParam ?? safeStorage('mindform.view') ?? 'studio');

function goView(id: string, instant = false): void {
  // immersed, the head is the camera: the view is chosen again when the session ends
  if (!Object.hasOwn(rig.views, id) || renderer.xr.isPresenting) return;
  rig.go(id, instant);
  areaSwitch.setCurrent(id);
  view.setView(id);
  safeStore('mindform.view', id);
}

function resize(): void {
  // while immersed the XR session owns the framebuffer and the camera (setSize would only warn)
  if (renderer.xr.isPresenting) return;
  renderer.setPixelRatio(pixelRatio());
  renderer.setSize(window.innerWidth, window.innerHeight, false);
  const size = renderer.getDrawingBufferSize(new THREE.Vector2());
  view.setPixelScale(size.y / 2);
  rig.reframe();
}

function note(text: string): void {
  const e = { kind: 'note', who: 'system', name: '', text } as const;
  chat.add(e);
  feed.entry(e);
}

const INSTRUMENT_NAMES: Record<string, string> = { piano: '键盘', koto: '筝' };
function onPlay(msg: PlayMsg): void {
  void instruments.play(msg);
  const who = view.memberStyle(msg.agent).name;
  const title = msg.title ? `《${msg.title}》` : '一段曲子';
  note(`♪ ${who}在${INSTRUMENT_NAMES[msg.instrument] ?? msg.instrument}上弹了${title}`);
}

function onEffect(e: ElementEffect): void {
  if (!e.inFocus) return;
  // the sounds belong to the garden's effects; other areas have none (yet)
  const garden = e.areaKind === 'garden';
  if (garden && e.effect === 'wind_chime') void instruments.windChime();
  else if (garden && e.effect === 'bird') void instruments.birdCall();
  if (e.text) note(e.text);
}

// ---- world -------------------------------------------------------------------------
/** The focus moved: the next layout picks a view of the new plot. */
let freshFocus = true;
let lastFocus = '';

const view: WorldView = new WorldView({
  scene,
  camera,
  overlays,
  renderer,
  daylightOverride,
  assets: assetsOn ? new AssetLoader((path) => new URL(path, httpBase).href) : null,
  onTranscript: (e) => {
    chat.add(e);
    feed.entry(e);
  },
  onHistory: (entries) => {
    chat.mergeHistory(entries);
    feed.history(entries);
  },
  onDaylight: (d, iso) => {
    applyBackdrop(d);
    if (iso) hud.setTime(iso);
  },
  onLayout: relayout,
  onPlay,
  onEffect,
  onReset: () => instruments.stop(),
  onAreas: (members) => {
    areaSwitch.setMembers(members);
    chat.setHearers(view.mindsHere());
  },
  onModels: (state) => hud.setModels(state),
  // a mind of this house walked on into another plot: the window goes with her (unless the map is open,
  // or the owner is immersed: then they stay in the plot they stand in)
  onFollow: (plot) => {
    if (rig.current !== MAP_VIEW && !renderer.xr.isPresenting) focusTo(plot);
  },
  speech: media.player,
  resolveUrl: (path) => new URL(path, httpBase).href,
});

/** The focus plot's views and areas changed: buttons, viewpoints, and a view to show. */
function relayout(): void {
  const plot = view.focusPlot;
  const focusKey = view.focusKey;
  if (focusKey !== lastFocus) {
    lastFocus = focusKey;
    freshFocus = true;
  }
  // nothing to show of the new focus yet: keep the camera until its plot arrives
  if (!plot || (plot.status === 'live' && !plot.info)) {
    if (renderer.xr.isPresenting) xr?.layoutChanged();
    return;
  }
  const views = view.views();
  rig.setViews(views);
  hud.setTitle(plot.info?.title ?? `(${focusKey})`);
  const areas = (plot.info?.areas ?? []).filter((a) => Object.hasOwn(views, a.id));
  areaSwitch.setAreas(areas, MAP_VIEW);
  // immersed: the head is the camera; the XR mode re-reads the plot (a view is chosen when the session ends)
  if (renderer.xr.isPresenting) {
    xr?.layoutChanged();
    return;
  }
  const has = (v: string) => Object.hasOwn(views, v);
  if (freshFocus) {
    // a new plot in the window: the remembered view at home, else its first area (or the map, if open)
    freshFocus = false;
    const home = samePlot(view.focus, view.home);
    const id = home && has(startView) ? startView : rig.current === MAP_VIEW ? MAP_VIEW : (areas[0]?.id ?? MAP_VIEW);
    goView(id, !rig.current);
  } else if (rig.current && has(rig.current)) {
    rig.reframe();
    areaSwitch.setCurrent(rig.current);
  } else goView(areas[0]?.id ?? MAP_VIEW, true);
}

/** Move the owner's window to another plot (the server may refuse: an `error`, and the focus stays). */
function focusTo(plot: PlotId): void {
  if (samePlot(plot, view.focus)) return;
  if (offline) offlineWorld(plot);
  else client.send({ type: 'focus', plot });
}

// in the map view, a click on a plot moves the focus there (a drag only turns the camera)
let downAt: { x: number; y: number } | null = null;
canvas.addEventListener('pointerdown', (e) => (downAt = { x: e.clientX, y: e.clientY }));
canvas.addEventListener('pointerup', (e) => {
  const d = downAt;
  downAt = null;
  if (!d || Math.hypot(e.clientX - d.x, e.clientY - d.y) > 6 || rig.current !== MAP_VIEW || rig.transitioning) return;
  const r = canvas.getBoundingClientRect();
  const ndc = new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1);
  const ray = new THREE.Raycaster();
  ray.setFromCamera(ndc, camera);
  const hit = ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 1, 0), 0), new THREE.Vector3());
  if (!hit) return;
  const plot = view.plotAt(hit.x, hit.z);
  if (!view.plots.has(plotKey(plot))) return;
  if (samePlot(plot, view.focus)) goView(view.focusPlot?.info?.areas.find((a) => Object.hasOwn(rig.views, a.id))?.id ?? MAP_VIEW);
  else focusTo(plot);
});

// slow frames for a few seconds: step down (high -> low -> minimal), unless the URL chose the quality
const budget = QUALITY.forced
  ? null
  : new FrameBudget(() => {
      const next = QUALITY.level === 'high' ? 'low' : QUALITY.level === 'low' ? 'minimal' : null;
      if (!next) return false;
      const p = profile(next, false);
      // build-time parts (blossoms, lights) stay as built; the runtime parts follow the new profile
      setQuality({ ...p, lanternLights: QUALITY.lanternLights, fairyFills: QUALITY.fairyFills, blossomDensity: QUALITY.blossomDensity });
      document.documentElement.dataset.quality = next;
      console.info(`[quality] frames are slow: stepping down to "${next}"`);
      view.setQuality(QUALITY);
      resize();
      return next !== 'minimal';
    });
rig.onBlend = (k, wide, map) => view.setViewBlend(k, wide, map);
resize();
window.addEventListener('resize', resize);
// the notebook grows and shrinks (transcript opened, tools wrapping, keyboard), and so does the HUD
// (the VR button appearing, the web font arriving, a second row on narrow screens): re-fit the scene when
// that moved the safe area (a re-fit puts the camera back in its solved place: an owner who orbited or
// zoomed is not snapped back for a resize that changes nothing, e.g. the HUD's model note on a wide screen)
let reframeQueued = false;
const reframeOnResize = new ResizeObserver(() => {
  if (reframeQueued || document.body.classList.contains('kb-open') || renderer.xr.isPresenting) return;
  reframeQueued = true;
  requestAnimationFrame(() => {
    reframeQueued = false;
    if (!renderer.xr.isPresenting) rig.refit();
  });
});
reframeOnResize.observe(document.querySelector('.chat')!);
reframeOnResize.observe(document.querySelector('.hud')!);

// ---- the world before (or without) a server: the plot templates ------------------------
// ?offline shows Sora's house (world/plots/house.json) as (0, 0) and the meadow east of it, with the
// default cast; online, the same stands in until the house's Gateway sends its world.
const TEMPLATES = new Map<string, PlotInfo | null>([
  ['0,0', parsePlotInfo(structuredClone(houseTemplate), { template: true })],
  ['1,0', parsePlotInfo(structuredClone(meadowTemplate), { template: true })],
]);
const DEFAULT_CAST: [string, string][] = [
  ['sora', 'desk'],
  ['yui', 'sofa'],
  ['nana', 'bookshelf'],
];
// debugging and screenshots: ?spawn=sora:engawa,yui:pond places the cast
const spawnAt = new Map((params.get('spawn') ?? '').split(',').filter(Boolean).map((p) => p.split(':') as [string, string]));
function castAgent(id: string, zone: string): AgentInfo {
  return {
    id,
    key: '',
    name: CHARACTERS[id]?.name ?? id,
    avatar: `char/${id}`,
    window: false,
    mine: true,
    agent: { operator: '', operator_name: viewerName },
    zone: spawnAt.get(id) ?? zone,
    area: null,
    expression: 'neutral',
    status: 'idle',
  };
}

function offlineWorld(focus: PlotId = [0, 0]): void {
  view.handle({ type: 'world', you: { key: '', name: viewerName }, home: [0, 0], focus });
  for (let di = -1; di <= 1; di++) {
    for (let dj = -1; dj <= 1; dj++) {
      const plot: PlotId = [focus[0] + di, focus[1] + dj];
      const info = TEMPLATES.get(plotKey(plot)) ?? null;
      if (view.plots.has(plotKey(plot))) continue;
      view.handle({
        type: 'plot',
        plot,
        status: info ? 'live' : 'free',
        readonly: true,
        ...(info ? { info: structuredClone(info) } : {}),
        presences: plotKey(plot) === '0,0' ? DEFAULT_CAST.map(([id, zone]) => castAgent(id, zone)) : [],
      });
    }
  }
}
offlineWorld();
let placeholder = true;

if (params.get('lanterns') === '1') view.handle({ type: 'element', plot: [0, 0], id: 'lanterns', state: { lit: true } });
if (params.get('door') === 'open') view.handle({ type: 'element', plot: [0, 0], id: 'window', state: { open: true } });
const camParam = params.get('cam')?.split(',').map(Number);
if (camParam?.length === 6 && camParam.every(Number.isFinite)) {
  rig.current = '';
  camera.clearViewOffset();
  camera.position.set(camParam[0], camParam[1], camParam[2]);
  controls.target.set(camParam[3], camParam[4], camParam[5]);
  controls.minDistance = 0.1;
  controls.maxDistance = 100;
  controls.minAzimuthAngle = -Infinity;
  controls.maxAzimuthAngle = Infinity;
  controls.minPolarAngle = 0;
  controls.maxPolarAngle = Math.PI;
  camera.updateProjectionMatrix();
  controls.update();
}
view.setDaylight(daylightAt(new Date()));

// local clock keeps the window honest until (or unless) the server sends time
window.setInterval(() => {
  if (Date.now() - lastServerTime > 120_000) view.setDaylight(daylightAt(new Date()));
}, 30_000);

client = new WorldClient({
  url: worldUrl,
  name: viewerName,
  onMessage: (msg) => {
    if (msg.type === 'reload') return feed.reload();
    if (msg.type === 'world' && placeholder) {
      // the house's own world replaces the stand-in
      placeholder = false;
      freshFocus = true;
      view.reset();
      xr?.layoutChanged();
    }
    if (placeholder) return;
    if (msg.type === 'time' || (msg.type === 'world' && msg.time)) lastServerTime = Date.now();
    if (msg.type === 'watching') media.setWatching(msg.enabled);
    else if (msg.type === 'world' && typeof msg.watching === 'boolean') media.setWatching(msg.watching);
    else if (msg.type === 'error') media.serverError(msg.error);
    else if (msg.type === 'speech_cut') media.speechCut(msg.agent);
    view.handle(msg);
  },
  onState: (s) => {
    hud.setConnection(s);
    feed.state(s);
    chat.setConnected(s.kind === 'open');
    media.setConnected(s.kind === 'open');
  },
  onOpen: () => {
    // after a reconnect, the next snapshots say where everyone is now
    view.newConnection();
    media.onOpen();
  },
});

// ---- XR ---------------------------------------------------------------------------
/** The area of the focus plot the 2D view shows (the owner steps in there); '' for the map or none. */
function shownArea(): string {
  const id = rig.current;
  return id && id !== MAP_VIEW && view.focusPlot?.area(id) ? id : '';
}

/** Back from VR: the page's own camera again, a view of the focus plot, the window's size. */
function restore2D(): void {
  camera.position.set(0, 0, 0);
  camera.quaternion.identity();
  if (!freshFocus && Object.hasOwn(rig.views, rig.current)) goView(rig.current, true);
  else {
    // the focus moved (or its views changed) while immersed: choose a view as for a new plot, at once
    rig.current = '';
    relayout();
  }
  resize();
  // an emulator may have re-appended the canvas: put it back in its place
  window.setTimeout(() => {
    if (canvas.nextSibling !== canvasNext && canvasNext?.parentNode === canvas.parentNode) canvas.parentNode?.insertBefore(canvas, canvasNext);
  }, 0);
}

xr = new XRMode({
  renderer,
  scene,
  camera,
  controls,
  view,
  media,
  send: (msg) => client.send(msg),
  feed,
  params,
  viewerName,
  startArea: shownArea,
  onStart: () => document.body.classList.add('xr-presenting'),
  onEnd: () => {
    document.body.classList.remove('xr-presenting');
    restore2D();
  },
});
hud.mountXR(xr.button);
// the browser end-to-end test reads XR frames, the head pose, the last pointer and what was sent (debug pages only)
let xrFrames = 0;
if (params.get('debug') === '1') Object.assign(window, { __mindformXR: xr.testHooks(() => xrFrames) });

if (!offline) {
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
function frame(time: number, xrFrame?: XRFrame): void {
  timer.update(time);
  const dt = Math.min(timer.getDelta(), 0.1);
  if (xr?.presenting) {
    // immersed: the head pose drives the camera; the XR mode does input, UI, audio and presence
    view.update(dt);
    xr.update(dt, time, xrFrame);
    renderer.render(scene, camera);
    if (xrFrame) xrFrames++;
    return;
  }
  budget?.frame(time);
  rig.update(dt);
  view.update(dt);
  if (focusId) {
    const av = view.avatarOf(focusId);
    if (av) {
      camera.clearViewOffset();
      av.getHeadAnchor(focusTmp, focusY);
      controls.target.copy(focusTmp);
      const az = Number.isFinite(focusAz) ? focusAz : (rig.views[rig.current]?.az ?? 0.6);
      const dir = new THREE.Vector3(Math.sin(az) * Math.cos(0.12), Math.sin(0.12), Math.cos(az) * Math.cos(0.12));
      camera.position.copy(controls.target).addScaledVector(dir, focusDist);
      controls.minDistance = 0.3;
      controls.minAzimuthAngle = -Infinity;
      controls.maxAzimuthAngle = Infinity;
    }
  }
  if (!rig.transitioning) controls.update();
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
}
// setAnimationLoop, not window.requestAnimationFrame: XR frames only arrive through it
renderer.setAnimationLoop(frame);

// handy for debugging from the console / automated screenshots
Object.assign(window, { __mindform: { view, client, media, renderer, scene, camera, controls, rig, instruments, goView, focusTo, parse: parseServerMsg, xr } });
