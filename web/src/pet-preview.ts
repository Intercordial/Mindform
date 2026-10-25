// Desktop-pet preview: one character on a transparent canvas, using only the
// character layer (no room). This is the starting point for the Electron pet:
// open with ?bg=none for a fully transparent page, ?id=yui to pick a character.
import 'lxgw-wenkai-webfont/lxgwwenkai-regular.css';
import 'lxgw-wenkai-webfont/lxgwwenkai-bold.css';
import * as THREE from 'three';
import { Avatar, AvatarOverlay, OverlayLayer, loadVRM, tintHair } from './character';
import { characterStyle, resolveModelUrls } from './characters';
import type { Gesture } from './protocol';

const params = new URLSearchParams(location.search);
if (params.get('bg') === 'none') document.body.classList.remove('checker');
const id = params.get('id') ?? 'sora';
const style = characterStyle(id);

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

let avatar: Avatar | null = null;
const overlay = new AvatarOverlay(overlays.root, { name: style.name, color: style.color });
overlays.overlays.add(overlay);

// the gaze follows the pointer on a plane in front of the character
const pointer = new THREE.Vector3(0, 1.3, 2);
window.addEventListener('pointermove', (e) => {
  const x = (e.clientX / window.innerWidth) * 2 - 1;
  const y = -(e.clientY / window.innerHeight) * 2 + 1;
  const ray = new THREE.Raycaster();
  ray.setFromCamera(new THREE.Vector2(x, y), camera);
  ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 0, 1), -1.2), pointer);
});

const LINES: [string, Gesture][] = [
  ['你好呀！今天也一起加油吧～', 'wave'],
  ['嗯嗯，我在听。', 'nod'],
  ['让我想一想……', 'think'],
  ['好耶！', 'cheer'],
];
let lineIdx = 0;
canvas.addEventListener('click', () => {
  if (!avatar) return;
  const [text, gesture] = LINES[lineIdx++ % LINES.length];
  avatar.emote('happy', gesture);
  overlay.say(text, avatar.say(text));
  window.setTimeout(() => avatar?.emote('neutral'), 4000);
});

function resize(): void {
  const w = window.innerWidth;
  const h = window.innerHeight;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
  // frame head to toe with a little room above for the bubble
  const height = avatar?.rig.metrics.height ?? 1.5;
  const dist = (height * 0.74) / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) / Math.min(1, camera.aspect * 1.4);
  camera.position.set(0, height * 0.62, dist);
  camera.lookAt(0, height * 0.62, 0);
}

resolveModelUrls(id)
  .then(loadVRM)
  .then((loaded) => {
    if (loaded.isFallback || /placeholder/.test(loaded.url)) tintHair(loaded.vrm, style.hair);
    avatar = new Avatar(loaded);
    scene.add(avatar.root);
    avatar.teleport(new THREE.Vector3(0, 0, 0), { face: new THREE.Vector3(0, 1.3, 5) });
    avatar.look(() => pointer);
    overlay.attach(avatar);
    resize();
  })
  .catch((err) => console.error('[pet] could not load a model:', err));

resize();
window.addEventListener('resize', resize);

const timer = new THREE.Timer();
timer.connect(document);
renderer.setAnimationLoop((time) => {
  timer.update(time);
  const dt = Math.min(timer.getDelta(), 0.1);
  avatar?.update(dt);
  renderer.render(scene, camera);
  overlays.update(camera, window.innerWidth, window.innerHeight);
});
