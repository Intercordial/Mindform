// Desktop pet: one character on a transparent page, driven by the same world
// WebSocket as the studio (events filtered by agent), with speech audio + lip
// sync, push-to-talk and "让她看看". The Electron app in pet/ loads this page;
// it also works in a normal browser tab.
//
//   pet.html?agent=sora                 (same-origin /ws)
//   pet.html?agent=yui&ws=ws://host:8770/ws
//   pet.html?offline&bg=checker         (no server: click her for sample lines)
import 'lxgw-wenkai-webfont/lxgwwenkai-regular.css';
import 'lxgw-wenkai-webfont/lxgwwenkai-bold.css';
import './pet.css';
import './ui/tones.css';
import * as THREE from 'three';
import { Avatar, AvatarOverlay, OverlayLayer, loadVRM, tintHair } from './character';
import { characterStyle, resolveModelUrls } from './characters';
import { ICONS } from './media/icons';
import { InstrumentPlayer } from './media/instruments';
import { MediaControls, type Caption } from './media/media-controls';
import { presentSay } from './media/present';
import { WorldClient, resolveHttpBase, resolveWorldUrl, stripTokenFromAddress, type ConnectionState } from './net/world-client';
import type { Activity, AgentInfo, Gesture, ServerMsg } from './protocol';

/** Bridge exposed by pet/preload.js when running inside the Electron app. */
interface PetBridge {
  isPet: true;
  platform: string;
  showMenu(): void;
}
declare global {
  interface Window {
    mindformPet?: PetBridge;
  }
}

stripTokenFromAddress();
const params = new URLSearchParams(location.search);
const id = params.get('agent') ?? params.get('id') ?? 'sora';
const offline = params.has('offline');
const bridge = window.mindformPet;
if (params.get('bg') === 'checker') document.body.classList.add('checker');
if (bridge) document.body.classList.add('in-electron');
// a browser tab (e.g. on a phone) gets an opaque backdrop; ?bg=transparent keeps it see-through (OBS, ...)
else if (!params.has('bg')) document.body.classList.add('web');

let style = characterStyle(id);
document.title = `${style.name} | Mindform`;

// ---- three.js ------------------------------------------------------------------------
const canvas = document.getElementById('pet') as HTMLCanvasElement;
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, premultipliedAlpha: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.setClearColor(0x000000, 0);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.NeutralToneMapping;

const scene = new THREE.Scene();
scene.add(new THREE.HemisphereLight('#f4f6ff', '#d9c2b0', 1.6));
const key = new THREE.DirectionalLight('#ffffff', 1.6);
key.position.set(1.5, 2.5, 3);
scene.add(key);

const camera = new THREE.PerspectiveCamera(24, 1, 0.1, 20);
const overlays = new OverlayLayer(document.getElementById('pet-overlay')!);
const overlay = new AvatarOverlay(overlays.root, { name: style.name, color: style.color });
overlays.overlays.add(overlay);
const speaker: { id: string; avatar: Avatar | null; overlay: AvatarOverlay } = { id, avatar: null, overlay };

// the gaze follows the pointer on a plane in front of her (where the window gets pointer events)
const pointer = new THREE.Vector3(0, 1.3, 2);
const ray = new THREE.Raycaster();
const plane = new THREE.Plane(new THREE.Vector3(0, 0, 1), -1.2);
window.addEventListener('pointermove', (e) => {
  ray.setFromCamera(new THREE.Vector2((e.clientX / innerWidth) * 2 - 1, -(e.clientY / innerHeight) * 2 + 1), camera);
  ray.ray.intersectPlane(plane, pointer);
});
let lookUntil = 0;
function lookAtViewer(seconds: number): void {
  if (!speaker.avatar) return;
  speaker.avatar.look(camera);
  lookUntil = performance.now() + seconds * 1000;
}

/** Room for the bubble above and the toolbar below; the figure fills the rest. */
function resize(): void {
  const w = innerWidth;
  const h = innerHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  const height = (speaker.avatar?.rig.metrics.height ?? 1.5) * 1.03;
  const top = Math.min(130, h * 0.22);
  // room for the toolbar (taller on touch screens, above the home indicator)
  const barTop = bar?.getBoundingClientRect().top ?? h - 56;
  const bottom = Math.max(66, h - barTop + 10);
  const k = Math.max(40, h - top - bottom) / height; // pixels per metre at her distance
  const halfFov = THREE.MathUtils.degToRad(camera.fov / 2);
  const dist = h / (2 * k * Math.tan(halfFov));
  const camY = (h / 2 - bottom) / k;
  camera.position.set(0, camY, dist);
  camera.lookAt(0, camY, 0);
  camera.updateProjectionMatrix();
}

// ---- UI: connection, observation, caption, toolbar --------------------------------------
const connEl = document.querySelector('.pet-conn') as HTMLElement;
const connText = connEl.querySelector('.pet-conn-text') as HTMLElement;
const watchEl = document.querySelector('.pet-watch') as HTMLElement;
const captionEl = document.querySelector('.pet-caption') as HTMLElement;
const flashEl = document.querySelector('.pet-flash') as HTMLElement;
const bar = document.querySelector('.pet-bar') as HTMLElement;

function showConnection(s: ConnectionState): void {
  connEl.dataset.kind = s.kind;
  const text = s.kind === 'open' ? '' : s.kind === 'connecting' ? '连接中…' : '未连接';
  connText.textContent = text;
  connEl.title = s.kind === 'open' ? '已连接' : s.kind === 'connecting' ? '正在连接…' : '连接断开，稍后自动重试';
}

let liveCaption: Caption | null = null;
let echoTimer: number | undefined;
function renderCaption(c: Caption | null, echo?: string): void {
  const text = c
    ? c.kind === 'listening'
      ? '正在听…'
      : c.kind === 'sent'
        ? `已发送：${c.text}`
        : c.text
    : (echo ?? '');
  captionEl.hidden = !text;
  captionEl.dataset.kind = c?.kind ?? 'echo';
  const bdi = document.createElement('bdi');
  bdi.dir = 'ltr';
  bdi.textContent = text;
  captionEl.replaceChildren(bdi);
}
function setCaption(c: Caption | null): void {
  liveCaption = c;
  renderCaption(c);
}
/** Briefly show what the minds heard (when the mic caption isn't busy). */
function echo(text: string): void {
  if (liveCaption) return;
  window.clearTimeout(echoTimer);
  renderCaption(null, text);
  echoTimer = window.setTimeout(() => renderCaption(liveCaption), 3500);
}

let flashTimer: number | undefined;
function flashThumb(src: string): void {
  (flashEl.querySelector('img') as HTMLImageElement).src = src;
  flashEl.hidden = false;
  window.clearTimeout(flashTimer);
  flashTimer = window.setTimeout(() => (flashEl.hidden = true), 2600);
}

let client: WorldClient;
const worldUrl = resolveWorldUrl();
const httpBase = resolveHttpBase(worldUrl);
const media = new MediaControls({
  variant: 'pet',
  httpBase,
  send: (msg) => client.send(msg),
  viewerName: () => '你',
  onCaption: setCaption,
  onTranscript: (e) => {
    if (e.image) flashThumb(e.image);
    if (e.kind === 'note') echo(e.text);
  },
  onWatching: (w) => {
    watchEl.hidden = !w.on;
    watchEl.title = w.mine ? '这个窗口正在每 30 秒发一帧画面' : '正在持续观察';
  },
  // inside the Electron app autoplay is allowed, so the choice can persist
  rememberAudioKey: bridge ? 'mindform.pet.audio' : undefined,
});
bar.append(media.el);
// her music (`play`), when sound is on
const instruments = new InstrumentPlayer(media.player);
let activityTimer: number | undefined;
function setActivity(name: Activity | null): void {
  speaker.avatar?.setActivity(name);
}
if (bridge) {
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'mf-tool pet-more';
  more.title = '菜单';
  more.setAttribute('aria-label', '菜单');
  more.innerHTML = ICONS.more;
  more.addEventListener('click', () => bridge.showMenu());
  media.el.append(more);
}

// ---- the character -------------------------------------------------------------------
let modelRequested = false;
function loadModel(model?: string): void {
  if (modelRequested) return;
  modelRequested = true;
  resolveModelUrls(id, model)
    .then(loadVRM)
    .then((loaded) => {
      if (loaded.isFallback || /placeholder/.test(loaded.url)) tintHair(loaded.vrm, style.hair);
      const avatar = new Avatar(loaded);
      scene.add(avatar.root);
      avatar.teleport(new THREE.Vector3(0, 0, 0), { face: new THREE.Vector3(0, 1.3, 5) });
      avatar.look(() => pointer);
      avatar.emote(agent.expression ?? 'neutral');
      avatar.setStatus(agent.status ?? 'idle');
      speaker.avatar = avatar;
      overlay.attach(avatar);
      resize();
    })
    .catch((err) => console.error('[pet] could not load a model:', err));
}

const agent: Partial<AgentInfo> = {};
let firstSnapshot = true;

function applyInfo(info: AgentInfo): void {
  Object.assign(agent, info);
  if (info.name && info.name !== style.name) {
    style = characterStyle(id, info.name);
    overlay.el.querySelector('.mf-tag-name')!.textContent = style.name;
    document.title = `${style.name} | Mindform`;
  }
  overlay.setStatus(info.status ?? 'idle');
  speaker.avatar?.setStatus(info.status ?? 'idle');
  if (info.expression) speaker.avatar?.emote(info.expression);
  loadModel(info.model);
}

function handle(msg: ServerMsg): void {
  if ('agent' in msg && msg.agent !== id) return; // another character's event
  switch (msg.type) {
    case 'snapshot': {
      // authoritative state after a (re)connect: nothing from before keeps playing
      instruments.stop();
      window.clearTimeout(activityTimer);
      setActivity(null);
      const info = msg.agents.find((a) => a.id === id);
      if (info) applyInfo(info);
      else {
        console.warn(`[pet] no agent "${id}" in the room`);
        echo(`房间里没有 ${id}`);
        loadModel();
      }
      if (typeof msg.watching === 'boolean') media.setWatching(msg.watching);
      // after a (re)load, show what she said last (no bubble or audio replay)
      const last = firstSnapshot ? msg.transcript?.filter((t) => t.type === 'say' && t.agent === id).pop() : undefined;
      if (last) echo(`${style.name}：${last.text}`);
      firstSnapshot = false;
      break;
    }
    case 'say': {
      const url = msg.audio ? new URL(msg.audio, httpBase).href : null;
      if (msg.tone && msg.tone !== 'neutral') overlay.el.dataset.tone = msg.tone;
      else delete overlay.el.dataset.tone;
      presentSay(speaker, msg.text, url, media.player);
      break;
    }
    case 'play': {
      void instruments.play(msg);
      setActivity(msg.instrument);
      window.clearTimeout(activityTimer);
      activityTimer = window.setTimeout(() => setActivity(null), Math.max(500, msg.duration_ms || 0));
      if (msg.title) echo(`${style.name}：♪《${msg.title}》`);
      break;
    }
    case 'status':
      agent.status = msg.status;
      overlay.setStatus(msg.status);
      speaker.avatar?.setStatus(msg.status);
      break;
    case 'emote':
      if (msg.expression) agent.expression = msg.expression;
      speaker.avatar?.emote(msg.expression, msg.gesture);
      break;
    case 'look':
      // there is no room here: only "look at the viewer" translates
      if (msg.target === 'viewer') lookAtViewer(4);
      else if (!msg.target) speaker.avatar?.look(() => pointer);
      break;
    case 'heard':
    case 'user_said':
      echo(`${msg.type === 'heard' ? '她听到' : msg.from || '你'}：${msg.text}`);
      lookAtViewer(2.5);
      break;
    case 'watching':
      media.setWatching(msg.enabled);
      break;
    case 'error':
      media.serverError(msg.error);
      break;
    case 'speech_cut':
      media.speechCut(msg.agent);
      break;
    default:
      break; // the room's other news (objects, ambient events, ...) has no place on the desktop
  }
}

client = new WorldClient({
  url: worldUrl,
  name: params.get('name') || '桌宠',
  onMessage: handle,
  onState: (s) => {
    showConnection(s);
    media.setConnected(s.kind === 'open');
  },
  onOpen: () => media.onOpen(),
});

if (offline) {
  connEl.hidden = true;
  loadModel();
  const LINES: [string, Gesture][] = [
    ['你好呀！今天也一起加油吧～', 'wave'],
    ['嗯嗯，我在听。', 'nod'],
    ['让我想一想……', 'think'],
    ['好耶！', 'cheer'],
  ];
  let i = 0;
  canvas.addEventListener('click', () => {
    if (!speaker.avatar) return;
    const [text, gesture] = LINES[i++ % LINES.length];
    speaker.avatar.emote('happy', gesture);
    presentSay(speaker, text, null, null);
    window.setTimeout(() => speaker.avatar?.emote('neutral'), 4000);
  });
} else {
  client.start();
  void media.init();
  // a snapshot normally names the model; don't wait forever for one
  window.setTimeout(() => loadModel(), 2500);
}

resize();
window.addEventListener('resize', resize);

const timer = new THREE.Timer();
timer.connect(document);
renderer.setAnimationLoop((time) => {
  timer.update(time);
  const dt = Math.min(timer.getDelta(), 0.1);
  if (lookUntil && performance.now() > lookUntil) {
    lookUntil = 0;
    speaker.avatar?.look(() => pointer);
  }
  speaker.avatar?.update(dt);
  renderer.render(scene, camera);
  overlays.update(camera, innerWidth, innerHeight);
});

Object.assign(window, { __pet: { client, media, speaker, camera } });
