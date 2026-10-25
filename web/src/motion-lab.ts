// Motion lab: renders one character in a chosen state, frozen at chosen times,
// for reviewing motion clips and procedural poses (dev only; not linked from the app).
//
//   motion-lab.html?model=sora&state=gesture:wave&ts=0.6,1.2,1.8&cam=front
//
// model   sora | yui | nana | placeholder | <url>     (default sora)
// state   idle | walk | sleep | sit:desk | sit:sofa | gesture:<name> | activity:<name> | hands:keys | arrive:desk | arrive:piano
// ts      comma-separated times (s) after the state starts; one viewport per time (default 1)
// cam     front | side | three | back | close        (default three); angle=<deg> dist=<m> y=<look height>
// mocap   0 = procedural only
// clip    URL of an extra clip JSON (e.g. a candidate under /@fs/...), repeatable; role= (same order) assigns roles
// warm    seconds of idle before the state starts (default 2)
// g       gesture played on top of the state at gat=<s> (e.g. state=sit:desk&g=wave&gat=1&ts=2)
// only    comma-separated clip names: gestures/activities are limited to these (idle/walk clips stay)
import * as THREE from 'three';
import { Avatar } from './character/avatar';
import { loadVRM } from './character/loader';
import { loadMotionLibrary, setMotionSources } from './character/motion-library';

const q = new URLSearchParams(location.search);
const modelArg = q.get('model') ?? 'sora';
const state = q.get('state') ?? 'idle';
const times = (q.get('ts') ?? '1').split(',').map(Number).filter((n) => Number.isFinite(n));
const camMode = q.get('cam') ?? 'three';
const warm = Number(q.get('warm') ?? 2);
const info = document.getElementById('info')!;

declare global {
  interface Window {
    __ready?: boolean;
    __error?: string;
  }
}

const BUNDLED = import.meta.glob('../motions/*.json', { query: '?url', import: 'default', eager: true }) as Record<string, string>;

async function main(): Promise<void> {
  const extras = q.getAll('clip');
  const roles = q.getAll('role');
  if (extras.length) {
    // candidate clips: bundled clips with the same roles are dropped so the candidates win
    const urls = Object.values(BUNDLED);
    const blobs: string[] = [];
    const taken = new Set<string>();
    for (let i = 0; i < extras.length; i++) {
      const data = await (await fetch(extras[i])).json();
      if (roles[i]) data.role = roles[i];
      taken.add(data.role);
      blobs.push(URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' })));
    }
    const keep: string[] = [];
    for (const u of urls) {
      const d = await (await fetch(u)).json();
      if (!taken.has(d.role)) keep.push(u);
    }
    setMotionSources([...keep, ...blobs]);
  }
  const only = q.get('only');
  if (only && !extras.length) {
    // restrict gestures/activities to the named clips (idle and walk always stay)
    const names = new Set(only.split(','));
    const urls = Object.entries(BUNDLED)
      .filter(([path]) => {
        const name = path.split('/').pop()!.replace(/\.json$/, '');
        return names.has(name) || /^(idle|walk)/.test(name);
      })
      .map(([, u]) => u);
    setMotionSources(urls);
  }
  if (q.get('mocap') === '0') setMotionSources([]);
  const lib = await loadMotionLibrary();

  const canvas = document.getElementById('c') as HTMLCanvasElement;
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: true });
  renderer.setPixelRatio(1);
  renderer.setSize(window.innerWidth, window.innerHeight, false);
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.setScissorTest(true);
  const scene = new THREE.Scene();
  scene.background = new THREE.Color('#e9eef2');
  scene.add(new THREE.HemisphereLight('#ffffff', '#8a8f99', 2.2));
  const sun = new THREE.DirectionalLight('#ffffff', 1.6);
  sun.position.set(1.5, 3, 2);
  scene.add(sun);
  const grid = new THREE.GridHelper(6, 30, '#9aa3ad', '#c4cbd2');
  scene.add(grid);
  const floor = new THREE.Mesh(new THREE.PlaneGeometry(6, 6), new THREE.MeshLambertMaterial({ color: '#dfe5ea' }));
  floor.rotation.x = -Math.PI / 2;
  floor.position.y = -0.001;
  scene.add(floor);

  const url = /[/.]/.test(modelArg) ? modelArg : `models/${modelArg}.vrm`;
  const loaded = await loadVRM([url, 'models/placeholder.vrm']);
  const avatar = new Avatar(loaded, { groundShadow: true, motion: q.get('mocap') !== '0' });
  scene.add(avatar.root);
  // wait for the avatar to attach the shared library (same promise)
  await loadMotionLibrary();
  await new Promise((r) => setTimeout(r, 0));

  const props = new THREE.Group();
  scene.add(props);
  const mat = new THREE.MeshLambertMaterial({ color: '#b98f6a' });
  const box = (w: number, h: number, d: number, x: number, y: number, z: number, m: THREE.Material = mat) => {
    const b = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m);
    b.position.set(x, y, z);
    props.add(b);
    return b;
  };

  const step = (secs: number) => {
    const n = Math.round(secs * 30);
    for (let i = 0; i < n; i++) avatar.update(1 / 30);
  };
  const front = new THREE.Vector3(0, 1.2, 3);
  avatar.teleport(new THREE.Vector3(0, 0, 0), { face: front });

  // set up the state
  const [kind, arg] = state.split(':');
  let lookAt = new THREE.Vector3(0, Number(q.get('y') ?? 0.82), 0);
  if (kind === 'sit') {
    const seatY = arg === 'sofa' ? 0.43 : 0.48;
    box(0.5, seatY, 0.5, 0, seatY / 2, -0.02, new THREE.MeshLambertMaterial({ color: '#7d8ca3' }));
    if (arg === 'desk') box(1.2, 0.04, 0.6, 0, 0.72, 0.56);
    avatar.teleport(new THREE.Vector3(0, 0, 0.35), {
      face: new THREE.Vector3(0, 1.05, 2),
      seat: new THREE.Vector3(0, seatY, 0),
      hands: arg === 'desk' ? 'desk' : 'lap',
    });
    if (arg === 'desk') avatar.setStatus('working');
    lookAt = new THREE.Vector3(0, 0.7, 0.2);
  } else if (kind === 'hands') {
    box(1.0, 0.075, 0.32, 0, 0.88, 0.52, new THREE.MeshLambertMaterial({ color: '#333' }));
    avatar.teleport(new THREE.Vector3(0, 0, 0), { face: new THREE.Vector3(0, 0.95, 2), hands: 'keys' });
    avatar.setHandsBusy(true);
  } else if (kind === 'activity') {
    if (arg === 'piano') box(1.0, 0.075, 0.32, 0, 0.88, 0.52, new THREE.MeshLambertMaterial({ color: '#333' }));
    if (arg === 'koto') box(0.3, 0.12, 1.6, 0, 0.12, 0.45, new THREE.MeshLambertMaterial({ color: '#c8a26b' })).rotation.y = Math.PI / 2;
    if (arg === 'feed') {
      const pond = new THREE.Mesh(new THREE.CircleGeometry(1.2, 32), new THREE.MeshLambertMaterial({ color: '#6aa6c8' }));
      pond.rotation.x = -Math.PI / 2;
      pond.position.set(0, 0.002, 1.7);
      props.add(pond);
    }
    if (arg === 'light') {
      box(0.18, 0.9, 0.18, 0, 0.45, 0.55, new THREE.MeshLambertMaterial({ color: '#9a9a92' }));
      box(0.34, 0.26, 0.34, 0, 1.03, 0.55, new THREE.MeshLambertMaterial({ color: '#b0b0a6' }));
    }
    step(warm);
    avatar.setActivity(arg);
  } else if (kind === 'walk') {
    step(warm);
    avatar.walkTo([new THREE.Vector3(0, 0, 0), new THREE.Vector3(0, 0, 8)], {});
  } else if (kind === 'arrive') {
    // walk 2.5 m to a chair and sit down (arg desk) or to the keyboard and play (arg piano)
    const seatY = 0.48;
    if (arg === 'desk') {
      box(0.5, seatY, 0.5, 0, seatY / 2, -0.02, new THREE.MeshLambertMaterial({ color: '#7d8ca3' }));
      box(1.2, 0.04, 0.6, 0, 0.72, 0.56);
    } else box(1.0, 0.075, 0.32, 0, 0.88, 0.52, new THREE.MeshLambertMaterial({ color: '#333' }));
    avatar.teleport(new THREE.Vector3(-2.2, 0, -1.2), { face: new THREE.Vector3(0, 1, 0) });
    step(warm);
    const end = arg === 'desk' ? new THREE.Vector3(0, 0, 0.35) : new THREE.Vector3(0, 0, 0);
    avatar.walkTo([new THREE.Vector3(-1.2, 0, -0.4), end], {
      face: new THREE.Vector3(0, 1.0, 2),
      seat: arg === 'desk' ? new THREE.Vector3(0, seatY, 0) : undefined,
      hands: arg === 'desk' ? 'desk' : undefined,
    });
    if (arg === 'piano') avatar.setActivity('piano');
    lookAt = new THREE.Vector3(0, 0.75, 0);
  } else if (kind === 'sleep') {
    avatar.setStatus('sleeping');
  } else if (kind === 'gesture') {
    step(warm);
    avatar.emote('happy', arg);
  }
  if (!['activity', 'walk', 'gesture', 'arrive'].includes(kind)) step(warm);

  const W = window.innerWidth;
  const H = window.innerHeight;
  const cols = times.length;
  const vw = Math.floor(W / cols);
  let last = 0;
  // g=<gesture>&gat=<s>: play a gesture on top of the state, gat seconds in (ts are then measured from the state start)
  const extraGesture = q.get('g');
  if (extraGesture) {
    last = Number(q.get('gat') ?? 0.5);
    step(last);
    avatar.emote('happy', extraGesture);
  }
  const camera = new THREE.PerspectiveCamera(30, vw / H, 0.05, 50);
  renderer.clear();
  for (let i = 0; i < cols; i++) {
    step(times[i] - last);
    last = times[i];
    const p = avatar.position;
    const target = lookAt.clone().add(new THREE.Vector3(p.x, 0, p.z));
    const dist = Number(q.get('dist') ?? (camMode === 'close' ? 1.4 : 4.1));
    const yaw = kind === 'arrive' ? 0 : avatar.root.rotation.y;
    const angle = q.get('angle') ? (Number(q.get('angle')) * Math.PI) / 180 : ({ front: 0, side: Math.PI / 2, three: Math.PI / 4, back: Math.PI, close: 0.3 }[camMode] ?? Math.PI / 4);
    camera.position.set(
      target.x + Math.sin(yaw + angle) * dist,
      target.y + (camMode === 'close' ? 0.05 : 0.15),
      target.z + Math.cos(yaw + angle) * dist,
    );
    camera.lookAt(target);
    camera.aspect = vw / H;
    camera.updateProjectionMatrix();
    renderer.setViewport(i * vw, 0, vw, H);
    renderer.setScissor(i * vw, 0, vw, H);
    renderer.render(scene, camera);
  }
  if (q.get('dump')) {
    const out: Record<string, number[]> = {};
    for (const [b, n] of avatar.rig.nodes) {
      if (/Index|Middle|Ring|Little|Thumb|Eye|Toes|jaw/.test(b)) continue;
      out[b] = n.getWorldPosition(new THREE.Vector3()).toArray().map((v) => +v.toFixed(3));
    }
    console.log(JSON.stringify({ metrics: avatar.rig.metrics, bones: out }));
  }
  info.textContent = `${loaded.url}  state=${state}  t=${times.join(',')}  mocap=${avatar.usesMotionCapture ? `on (${lib.size} clips)` : 'off'}`;
  window.__ready = true;
  document.title = 'READY';
}

main().catch((err) => {
  console.error(err);
  info.textContent = String(err);
  window.__error = String(err);
  document.title = 'ERROR';
});
