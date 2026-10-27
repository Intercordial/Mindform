// End-to-end run of the WebXR mode in headless Chromium (docs/design/XR.md §8), on the viewer protocol v2.
//
//   node e2e/xr.mjs --base <url of a world started for this test> [--out ../runs/xr/shots] [--query 'k=v&...'] [--offline [--quick]]
//
// Normally run by the Python test, which starts an in-process house (its Gateway serves web/dist) on a free
// port. The script acts as the owner in person: it speaks, points and pinches characters, so never point it at
// the live world (`mindform up` / up.sh), whose minds would wake (paid calls) on words nobody said and remember
// them. There is no default --base for that reason.
//
// `--offline` adds `?offline` (the page shows the plot templates and talks to no server: nothing is sent at
// all). Then --base only has to serve the built page and the models, and the voice steps are skipped (voice
// input needs the server's /voice/config); what the XR mode would have sent is read from the page
// (`__mindformXR.sent()`, debug pages only). `--quick` (offline only) runs a short flow: enter, whom hands-free
// lines are for around a pinch (caught in the page), leave through the panel (the 2D view comes back), then
// another plot (the meadow).
//
// IWER (the Immersive Web Emulation Runtime) is injected by an init script as a Vision-Pro-like headset:
// immersive-vr only, local-floor, hand tracking, no controllers. A Vision Pro pinch (a transient pointer that
// starts between the eyes along the gaze) is emulated by turning IWER's right hand into a `transient-pointer`
// source for the length of one select. Online, voice input is on with a fake `/voice/config` and a fake Speech
// SDK (a recogniser the script feeds), so entering takes two clicks and pinch-to-talk records. The script
// enters VR through the page's button, teleports by a floor pinch in the studio, looks at the notebook, faces
// Sora (online: speaks hands-free, pinches Sora and talks, pinches Yui while Sora's recogniser is still
// stopping), goes to the garden, tries to teleport under the cherry's hanging blossom, points at the lanterns
// (online: says a line, then asks the window for another plot, which the server refuses while the owner is
// immersed), leaves through the panel's button (online: and enters once more); it saves screenshots to --out and
// prints one JSON line with what it saw and the server's `error` and `heard` replies (also <out>/result.json).
// Characters are found by their avatar (`char/sora`): their ids are the browser's (fingerprints online, names
// offline).
// IWER never reaches the build: it is a devDependency read only here.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const args = parseArgs(process.argv.slice(2));
if (typeof args.base !== 'string') {
  process.stderr.write(
    'usage: node e2e/xr.mjs --base <url of a world started for this test> [--out <dir>] [--query <k=v&...>] [--offline [--quick]]\n' +
      'It speaks and points as the owner: never run it against the live world.\n',
  );
  process.exit(2);
}
const base = args.base;
const offline = args.offline === true;
/** The short offline flow: enter, leave through the panel, the meadow (the Python test runs it after the online one). */
const quick = offline && args.quick === true;
const out = path.resolve(args.out ?? path.join(here, '../../runs/xr/shots'));
const extra = typeof args.query === 'string' ? args.query : '';
fs.mkdirSync(out, { recursive: true });
fs.rmSync(path.join(out, 'error.png'), { force: true });

/** Console errors that are expected here: no CDN, a model file missing (the placeholder stands in), SwiftShader's notices. */
const EXPECTED_NOISE = [/cdn\.jsdelivr\.net/i, /\/models\//, /\[voice\]/, /GPU stall due to ReadPixels/, /Automatic fallback to software WebGL/];
/** Chromium reports WebGL errors as console warnings: these count like errors. */
const GL_WARNING = /WebGL|GL_INVALID|GL ERROR/;
/** Client messages worth keeping (what the Python test asserts on). */
const KEPT = ['xr_pose', 'point', 'gesture', 'voice', 'xr_debug', 'hello', 'audio_on', 'barge_in', 'focus'];
/** Server messages worth keeping: refusals, and whom the window said the owner's words were for. */
const KEPT_IN = ['error', 'heard'];
/** SwiftShader draws two or three frames a second: waits count frames and are generous. */
const T = { short: 30_000, long: 90_000, load: 180_000 };

const IWER_SETUP = `
;(() => {
  // a Vision-Pro-like headset: immersive-vr only, local-floor (plus viewer/local), hand tracking, no controllers
  const cfg = { ...IWER.metaQuest3, name: 'AVP-like', controllerConfig: undefined,
    supportedSessionModes: ['inline', 'immersive-vr'],
    supportedFeatures: ['viewer', 'local', 'local-floor', 'hand-tracking'],
    environmentBlendModes: { 'immersive-vr': 'opaque' } };
  const device = new IWER.XRDevice(cfg, { stereoEnabled: true });
  // headless Chromium has an inert native navigator.xr: replace it
  device.installRuntime({ forceInstall: true });
  device.primaryInputMode = 'hand';
  window.__iwer = device;
  // how often the page opens the microphone (warming it before each session)
  window.__gum = 0;
  const md = navigator.mediaDevices;
  if (md && md.getUserMedia) {
    const gum = md.getUserMedia.bind(md);
    md.getUserMedia = (c) => { window.__gum++; return gum(c); };
  }
})();`;

/** Voice input "configured" (the world under test has no speech key): the page asks for a token here. */
const VOICE_CONFIG = { enabled: true, token: 'e2e-speech-token_test_only', region: 'e2e', expires_in: 600, lang: 'zh-CN' };

const result = { ok: false, offline, quick, ids: {}, steps: {}, shots: [], eyes: {}, sent: [], received: [], xrSent: [], poses: [], hits: [], errors: [], ignored: [] };
const step = (name, data) => {
  data.frames = framesSeen;
  result.steps[name] = data;
  process.stderr.write(`[xr-e2e] ${name}: ${JSON.stringify(data)}\n`);
};

const iwer = fs.readFileSync(path.join(here, '../node_modules/iwer/build/iwer.min.js'), 'utf8');
const executablePath = chromium.executablePath();
const browser = await chromium.launch({
  executablePath: fs.existsSync(executablePath) ? executablePath : undefined,
  // no GPU here: SwiftShader WebGL (slow: a few frames per second)
  args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'],
});
const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
await context.grantPermissions(['microphone'], { origin: new URL(base).origin });
// three's controller / hand profiles come from the CDN: never in this test (nor offline on a headset)
await context.route(/cdn\.jsdelivr\.net/, (r) => r.abort());
if (!offline) await context.route(/\/voice\/config(\?|$)/, (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(VOICE_CONFIG) }));
const page = await context.newPage();
page.on('console', (m) => {
  const type = m.type();
  if (type !== 'error' && !(type === 'warning' && GL_WARNING.test(m.text()))) return;
  const text = `${m.text()} ${m.location()?.url ?? ''}`.trim();
  (EXPECTED_NOISE.some((re) => re.test(text)) ? result.ignored : result.errors).push(text.slice(0, 400));
});
page.on('pageerror', (e) => result.errors.push(`pageerror: ${String(e.stack ?? e).slice(0, 600)}`));
page.on('requestfailed', (r) => {
  const text = `requestfailed ${r.url()} ${r.failure()?.errorText ?? ''}`;
  (EXPECTED_NOISE.some((re) => re.test(text)) ? result.ignored : result.errors).push(text.slice(0, 300));
});
// what the page sends to the world server (the access token is never in a frame)
page.on('websocket', (ws) => {
  ws.on('framesent', (f) => {
    try {
      const msg = JSON.parse(String(f.payload));
      if (KEPT.includes(msg.type)) result.sent.push(msg.type === 'xr_debug' ? { type: 'xr_debug', event: msg.event } : msg);
    } catch {
      /* not JSON */
    }
  });
  ws.on('framereceived', (f) => {
    try {
      const msg = JSON.parse(String(f.payload));
      if (KEPT_IN.includes(msg.type)) result.received.push(msg);
    } catch {
      /* not JSON */
    }
  });
});
await page.addInitScript({ content: iwer + IWER_SETUP });

const sleep = (ms) => page.waitForTimeout(ms);
const ev = (fn, arg) => page.evaluate(fn, arg);
const dev = (action, payload) => ev(([a, p]) => window.__iwer.remote.dispatch(a, p), [action, payload]);
const xyz = (p) => ({ x: p[0], y: p[1], z: p[2] });
let framesSeen = 0;
const frames = async () => (framesSeen = await ev(() => window.__mindformXR?.frames ?? 0));
/** Wait for `n` more XR frames (SwiftShader is slow: time alone says little). */
async function waitFrames(n, timeoutMs = T.short) {
  const start = await frames();
  await page.waitForFunction(([s, k]) => (window.__mindformXR?.frames ?? 0) >= s + k, [start, n], { timeout: timeoutMs, polling: 50 });
  await frames();
}
const until = (fn, arg, timeout = T.short) => page.waitForFunction(fn, arg, { timeout, polling: 50 });
/** Every message the XR mode sent so far (online too: it logs before sending). */
const xrSent = (type) => ev((t) => window.__mindformXR.sent(t), type);
/** The head pose as the page reports it (render frame, plot-local, area, clipping), kept in the result. */
async function pose(tag) {
  const p = await ev(() => window.__mindformXR.pose());
  result.poses.push({ tag, ...p });
  return p;
}

/**
 * A screenshot of the IWER canvas: `<name>.png` is the left eye, `<name>-stereo.png`
 * both eyes side by side (kept to check that the right eye is drawn too).
 */
async function shot(name) {
  const stereo = path.join(out, `${name}-stereo.png`);
  const png = await page.screenshot({ path: stereo });
  const { left, stats } = await splitEyes(png);
  const file = path.join(out, `${name}.png`);
  fs.writeFileSync(file, Buffer.from(left, 'base64'));
  result.shots.push(file, stereo);
  result.eyes[name] = stats;
}
/** The left half of a stereo screenshot (PNG, base64), and the mean and spread of each half's luminance. */
async function splitEyes(png) {
  return ev(async (b64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${b64}`;
    await img.decode();
    const w = Math.floor(img.width / 2);
    const c = document.createElement('canvas');
    c.width = img.width;
    c.height = img.height;
    const g = c.getContext('2d');
    g.drawImage(img, 0, 0);
    const half = (x0) => {
      const d = g.getImageData(x0, 0, w, img.height).data;
      let sum = 0;
      let sq = 0;
      let n = 0;
      for (let i = 0; i < d.length; i += 4 * 7) {
        const l = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
        sum += l;
        sq += l * l;
        n++;
      }
      const mean = sum / n;
      return { mean: Math.round(mean), spread: Math.round(Math.sqrt(Math.max(0, sq / n - mean * mean))) };
    };
    const stats = { left: half(0), right: half(w) };
    const l = document.createElement('canvas');
    l.width = w;
    l.height = img.height;
    l.getContext('2d').drawImage(img, 0, 0, w, img.height, 0, 0, w, img.height);
    return { left: l.toDataURL('image/png').split(',')[1], stats };
  }, png.toString('base64'));
}
async function shot2d(name) {
  const file = path.join(out, `${name}.png`);
  await page.screenshot({ path: file });
  result.shots.push(file);
}

/**
 * A stand-in for the Speech SDK: each recogniser sends `window.__say` as interim
 * text every 120 ms while listening (a push-to-talk flushes it as a final when
 * it stops), `final(text)` delivers a recognised phrase now, and with
 * `window.__holdStops` set a stop waits until `finishStop()` is called.
 */
function installFakeSpeech() {
  const recs = (window.__recs = []);
  class Recognizer {
    constructor() {
      this.stopping = false;
      this.closed = false;
      this.emitted = 0;
      recs.push(this);
    }
    startContinuousRecognitionAsync(ok) {
      setTimeout(() => {
        this.timer = setInterval(() => {
          if (this.stopping || this.closed || !window.__say) return;
          this.emitted++;
          this.recognizing?.(this, { result: { text: window.__say } });
        }, 120);
        ok();
      }, 60);
    }
    stopContinuousRecognitionAsync(ok) {
      this.stopping = true;
      this.finishStop = () => {
        clearInterval(this.timer);
        ok();
      };
      if (!window.__holdStops) this.finishStop();
    }
    final(text) {
      this.recognized?.(this, { result: { text, reason: 3, offset: 0 } });
    }
    close() {
      this.closed = true;
      clearInterval(this.timer);
    }
  }
  window.__mindform.media.voice.sdk = Promise.resolve({
    SpeechConfig: { fromAuthorizationToken: () => ({ speechRecognitionLanguage: '' }) },
    AudioConfig: { fromStreamInput: () => ({}) },
    SpeechRecognizer: Recognizer,
    PhraseListGrammar: { fromRecognizer: () => ({ addPhrases() {} }) },
    ResultReason: { RecognizedSpeech: 3 },
    CancellationReason: { Error: 1 },
    CancellationErrorCode: { AuthenticationFailure: 1, Forbidden: 2, ConnectionFailure: 3, ServiceTimeout: 4, TooManyRequests: 5 },
  });
}

/** The house's three characters by avatar (`char/sora` -> her browser id), once all three are drawn. */
function castIds() {
  const v = window.__mindform?.view;
  if (!v) return null;
  const out = {};
  for (const id of v.agentIds) {
    const p = v.presence(id);
    const m = /^char\/([a-z0-9_]+)$/.exec(p?.avatar ?? '');
    if (m && p.mine && v.avatarOf(id)) out[m[1]] = id;
  }
  return ['sora', 'yui', 'nana'].every((k) => out[k]) ? out : null;
}

/** Page-side helpers (after the XR mode exists): coordinates, targets, panel buttons. */
function installHelpers(ids) {
  const m = window.__mindform;
  const view = m.view;
  const xr = m.xr;
  const rig = xr.rig;
  const V = m.camera.position.constructor;
  const plot = () => view.focusView();
  const r3 = (v) => [Number(v.x.toFixed(3)), Number(v.y.toFixed(3)), Number(v.z.toFixed(3))];
  const head = () => rig.headPosition(new V());
  const toLocal = (p) => r3(rig.group.worldToLocal(new V(p[0], p[1], p[2])));
  const pickToward = (p) => {
    const o = head();
    const dir = new V(p[0] - o.x, p[1] - o.y, p[2] - o.z).normalize();
    return xr.picker.pick({ origin: o, dir });
  };
  /** A walkable floor point that a ray from the head reaches unobstructed (not through the panel, a wall, a character). */
  const reachableFloor = (p) => {
    p.y = view.floorY(p.x, p.z);
    const hit = pickToward(r3(p));
    return hit.kind === 'floor' && hit.walkable && hit.point.distanceTo(p) < 0.12;
  };
  const panel = () => [...xr.ctx.surfaces].find((s) => s.id === 'panel') ?? null;
  const markers = () => {
    const out = [];
    m.scene.traverse((o) => {
      if (o.name === 'xr-teleport-target' && o.visible) out.push(o);
    });
    return out;
  };
  window.__e2e = {
    ids,
    toLocal,
    head: () => r3(head()),
    headLocal: () => r3(m.camera.position),
    /** Height of the eyes above the floor under them. */
    headAboveFloor() {
      const h = head();
      return Number((h.y - view.floorY(h.x, h.z)).toFixed(3));
    },
    pick(p) {
      const hit = pickToward(p);
      return { kind: hit.kind, id: hit.id, plot: hit.plot ? [...hit.plot] : null, point: hit.point ? r3(hit.point) : null, walkable: hit.walkable ?? null };
    },
    pickKind: (p) => {
      const hit = pickToward(p);
      return `${hit.kind}:${hit.id ?? ''}`;
    },
    /** A reachable floor point ahead of the head, right of the panel first (it floats lower left). */
    floorAhead() {
      const h = head();
      const f = rig.headForward(new V());
      f.y = 0;
      f.normalize();
      const right = new V(-f.z, 0, f.x);
      for (const d of [2.0, 1.6, 2.5, 1.3, 3.0]) {
        for (const s of [0.9, 0.5, 1.3, 0.2, -0.4]) {
          const p = h.clone().addScaledVector(f, d).addScaledVector(right, s);
          if (reachableFloor(p)) return r3(p);
        }
      }
      return null;
    },
    /** A reachable floor point between the head and `goal`, about `dist` metres short of it. */
    floorToward(goal, dist) {
      const h = head();
      const g = new V(goal[0], h.y, goal[2]);
      const back = h.clone().sub(g).setY(0).normalize();
      const side = new V(-back.z, 0, back.x);
      for (const d of [dist, dist + 0.4, dist - 0.3, dist + 0.8]) {
        for (const s of [0, 0.4, -0.4, 0.8, -0.8]) {
          const p = g.clone().addScaledVector(back, d).addScaledVector(side, s);
          if (reachableFloor(p)) return r3(p);
        }
      }
      return null;
    },
    /**
     * A floor point around `centre` that the characters may walk on (the plot's navigation is free) and a
     * ray from the head reaches, but the owner may not stand on (the cherry's hanging blossom): 1.2 to 3.5 m
     * away, 2.2 m or more first (the gaze down to it still shows the canopy above), then nearest the line of sight.
     */
    refusedFloorAround(centre) {
      const pv = plot();
      const h = head();
      const yaw = rig.headYaw();
      const found = [];
      for (const r of [2.0, 2.4, 2.8, 1.6, 3.2]) {
        for (let a = 0; a < 360; a += 15) {
          const x = centre[0] + Math.cos((a * Math.PI) / 180) * r;
          const z = centre[2] + Math.sin((a * Math.PI) / 180) * r;
          const away = Math.hypot(x - h.x, z - h.z);
          if (away < 1.2 || away > 3.5 || !pv.walkable(x, z) || xr.picker.walkable(x, z)) continue;
          const p = new V(x, view.floorY(x, z), z);
          const hit = pickToward(r3(p));
          if (hit.kind !== 'floor' || hit.walkable || hit.point.distanceTo(p) > 0.12) continue;
          const off = Math.abs(Math.atan2(Math.sin(Math.atan2(x - h.x, z - h.z) - yaw), Math.cos(Math.atan2(x - h.x, z - h.z) - yaw)));
          found.push({ p: r3(p), off, near: away < 2.2, under: pv.underBlossom(x, z) });
        }
      }
      found.sort((a, b) => a.near - b.near || a.off - b.off);
      return found[0] ?? null;
    },
    /** A point on one of an element's pick shapes that a ray from the head hits first. */
    objectTarget(id) {
      for (const pk of plot()?.pickables() ?? []) {
        if (pk.element !== id) continue;
        const s = pk.shape;
        const c = s.centre ?? s.base;
        if (!c) continue;
        const hit = pickToward([c.x, c.y, c.z]);
        if (hit.kind === 'object' && hit.id === id) return r3(hit.point);
      }
      return null;
    },
    agentHead: (id, dy = -0.08) => {
      const av = view.avatarOf(id);
      return av ? r3(av.getHeadAnchor(new V(), dy)) : null;
    },
    /** An element's look-at point in the focus plot (render frame). */
    anchor: (id, dy = 0) => {
      const a = plot()?.anchor(id);
      return a ? [a.x, a.y + dy, a.z] : null;
    },
    /** World point of a panel button's centre (the panel lays its buttons out when it paints), and what a ray there hits. */
    panelButton(id) {
      const p = panel();
      const b = p?.buttons.find((x) => x.id === id);
      if (!p || !b) return null;
      const { width, height } = p.mesh.geometry.parameters;
      const u = (b.x + b.w / 2) / p.surface.width;
      const v = 1 - (b.y + b.h / 2) / p.surface.height;
      const at = p.mesh.localToWorld(new V((u - 0.5) * width, (v - 0.5) * height, 0.001));
      const hit = pickToward(r3(at));
      return { world: r3(at), hit: hit.kind, surface: hit.id };
    },
    panelCentre() {
      const p = panel();
      return p ? r3(p.mesh.getWorldPosition(new V())) : null;
    },
    /** Where the notebook is from the eyes: distance, how far below them, degrees left of the head's yaw, size (m). */
    panelPlacement() {
      const p = panel();
      if (!p) return null;
      const c = p.mesh.getWorldPosition(new V());
      const h = head();
      const d = c.clone().sub(h);
      const bearing = Math.atan2(d.x, d.z);
      let left = rig.headYaw() - bearing;
      left = Math.atan2(Math.sin(left), Math.cos(left));
      const s = p.mesh.getWorldScale(new V());
      const { width, height } = p.mesh.geometry.parameters;
      const n = (x) => Number(x.toFixed(3));
      return { dist: n(d.length()), below: n(h.y - c.y), leftDeg: n((-left * 180) / Math.PI), size: [n(width * s.x), n(height * s.y)] };
    },
    /** Bring the notebook in front again now (it would after 2 s out of view): a shortcut for screenshots. */
    panelFollow() {
      const p = panel();
      if (p) p.placed = false;
    },
    walkableHere() {
      const h = head();
      return { free: plot()?.walkable(h.x, h.z) ?? false, walkable: xr.picker.walkable(h.x, h.z), area: rig.area() };
    },
    /** Which of the cast's 3D name tags show (by name). */
    labels() {
      return Object.fromEntries(Object.entries(ids).map(([name, id]) => [name, !!m.scene.getObjectByName(`xr-label:${id}`)?.visible]));
    },
    bubble: (id) => !!m.scene.getObjectByName(`xr-label:${id}`)?.children[1]?.visible,
    marker: () => markers().length,
    /** The colour of the teleport ring(s) shown: 'teal' (walkable), 'red' (not). */
    markerColours: () => markers().map((o) => (o.material.color.r > o.material.color.g ? 'red' : 'teal')),
    voice() {
      const media = m.media;
      const v = media.voice;
      return { talkingTo: media.talkingTo, mic: media.micState, recs: window.__recs?.length ?? 0, pending: v.pressPending, warmed: v.warmed, headphonesNow: media.headphonesNow };
    },
    /** The 2D camera: where it is, its clipping and view, the page's view id. */
    camera2d() {
      const c = m.camera;
      return { position: r3(c.position), near: c.near, far: c.far, view: m.rig.current, rig: r3(rig.group.position) };
    },
  };
}

const presenting = () => ev(() => window.__mindform.renderer.xr.isPresenting);
const buttonText = async () => (await page.textContent('button.hud-xr'))?.trim() ?? null;
const voiceSent = () => result.sent.filter((m) => m.type === 'voice').map((m) => ({ text: m.text, to: m.to ?? null, by: m.by ?? null, mode: m.mode ?? null }));

async function look(worldPoint) {
  const local = await ev((p) => window.__e2e.toLocal(p), worldPoint);
  await dev('look_at', { device: 'headset', target: xyz(local) });
}

/**
 * Enter VR through the button: with voice configured the first click prepares
 * (audio, microphone) and asks for a second one. Returns the clicks and the
 * button's labels and microphone opens after each.
 */
async function enter() {
  const seen = [];
  let clicks = 0;
  for (; clicks < 3; clicks++) {
    if (await presenting()) break;
    await page.click('button.hud-xr');
    await until(() => window.__mindform.renderer.xr.isPresenting || document.querySelector('button.hud-xr')?.dataset.state === 'ready', null, T.short).catch(() => undefined);
    seen.push({ label: await buttonText(), gum: await ev(() => window.__gum) });
  }
  await until(() => (window.__mindformXR?.frames ?? 0) > 5 && window.__mindformXR.pose().posed, null, T.long);
  return { clicks, seen };
}

/**
 * Start a Vision Pro pinch at a world point: the owner looks there (headset), the
 * transient pointer appears between the eyes along that gaze and selects.
 * Returns what a ray from the eyes there hits.
 */
async function pinchStart(worldPoint) {
  // one frame of IWER actions (its queue runs all discrete actions of a frame): gaze, the pointer's pose, connect
  await ev(async (p) => {
    const d = window.__iwer;
    const e = window.__e2e;
    const [x, y, z] = e.toLocal(p);
    const [hx, hy, hz] = e.headLocal();
    Object.defineProperty(d.hands.right.inputSource, 'targetRayMode', { value: 'transient-pointer', configurable: true });
    await Promise.all([
      d.remote.dispatch('look_at', { device: 'headset', target: { x, y, z } }),
      d.remote.dispatch('set_transform', { device: 'hand-right', position: { x: hx, y: hy, z: hz } }),
      d.remote.dispatch('look_at', { device: 'hand-right', target: { x, y, z } }),
      d.remote.dispatch('set_connected', { device: 'hand-right', connected: true }),
    ]);
  }, worldPoint);
  await waitFrames(2);
  // what a ray from the eyes there hits now (the panel may have moved into the way)
  const aimed = await ev((p) => window.__e2e.pick(p), worldPoint);
  const id = await ev(() => window.__mindformXR.lastPointer?.pointerId ?? 0);
  await dev('set_select_value', { device: 'hand-right', value: 1 });
  // the pinch has begun once the page saw selectstart (a new pointer)
  await until((k) => (window.__mindformXR.lastPointer?.pointerId ?? 0) > k, id);
  return aimed;
}

/** End the pinch (the hand opens; the transient pointer disappears). Returns the page's last pointer. */
async function pinchEnd() {
  await dev('set_select_value', { device: 'hand-right', value: 0 });
  await until(() => ['end', 'cancel'].includes(window.__mindformXR.lastPointer?.phase), null);
  const last = await ev(() => window.__mindformXR.lastPointer);
  result.hits.push(last);
  // the select may have ended the session (the panel's 退出 VR): no more XR frames or input then
  if (await presenting()) {
    await waitFrames(1);
    await dev('set_connected', { device: 'hand-right', connected: false });
    await waitFrames(1);
  }
  return last;
}

/** A pinch held `hold` seconds; optionally `during` (run while held, its result returned) and a screenshot. */
async function pinch(worldPoint, { hold = 1.6, shotName = null, during = null } = {}) {
  const aimed = await pinchStart(worldPoint);
  const startedAt = Date.now();
  const seen = during ? await during() : null;
  if (shotName) await shot(shotName);
  const left = hold * 1000 - (Date.now() - startedAt);
  if (left > 0) await sleep(left);
  const last = await pinchEnd();
  return { last, seen, aimed };
}

/** A hands-free line as the recogniser delivers it (the addressee is whoever the head faces); returns that pick. */
async function sayHandsFree(text) {
  return ev((t) => {
    const voice = window.__mindform.media.voice;
    const was = voice.handsFree;
    voice.handsFree = true; // the flag only: no recognition session starts
    const picked = window.__mindform.xr.presence.addresseeFor(performance.now() - 1500, performance.now());
    voice.opts.onFinal(t, { offsetMs: 0, startedAt: performance.now() - 1500, lang: 'zh-CN', mode: 'handsfree' });
    voice.handsFree = was;
    return picked;
  }, text);
}

const t0 = Date.now();
let exitCode = 1;
try {
  const sep = base.includes('?') ? '&' : '?';
  const query = `debug=1&hands=1&quality=low&xrscale=0.5&daylight=0.55&name=Yingte${offline ? '&offline' : ''}${extra ? `&${extra}` : ''}`;
  await page.goto(`${base}${sep}${query}`);
  // (online: connected, voice input on) the cast drawn, the button shown
  await page.waitForFunction(
    (off) => {
      const m = window.__mindform;
      return !!m?.xr && (off || (m.xr.ctx.feed.connection?.kind === 'open' && m.media.voiceEnabled));
    },
    offline,
    { timeout: T.load, polling: 250 },
  );
  await page.waitForFunction(castIds, null, { timeout: T.load, polling: 250 });
  const ids = await ev(castIds);
  result.ids = ids;
  if (!offline) await ev(installFakeSpeech);
  await page.waitForSelector('button.hud-xr:not([hidden])', { timeout: T.short });
  await sleep(2000);
  // the area flight after the server's world replaces the placeholder takes many frames at SwiftShader rates:
  // the 2D camera to compare with after the session is the settled one, not a point on the arc
  await until(() => !window.__mindform.rig.transitioning, null, T.long);
  await ev(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(null)))));
  await shot2d('2d-before');
  const cam2dBefore = await ev(() => {
    const c = window.__mindform.camera;
    const r = (v) => Number(v.toFixed(3));
    return { position: [r(c.position.x), r(c.position.y), r(c.position.z)], near: c.near, far: c.far, view: window.__mindform.rig.current };
  });
  step('page', { t: Date.now() - t0, button: await buttonText(), address: await ev(() => location.search), ids, camera: cam2dBefore });

  // (a) enter through the button (online: the first click prepares, i.e. opens the microphone; the second enters)
  const entry = await enter();
  await ev(installHelpers, ids);
  // the left hand would hang in view the whole time: only the pinching hand shows, while it pinches
  await dev('set_connected', { device: 'hand-left', connected: false });
  await dev('set_connected', { device: 'hand-right', connected: false });
  await waitFrames(3);
  const p0 = await pose('spawn');
  const floor0 = await ev(() => {
    const h = window.__e2e.head();
    return window.__mindform.view.floorY(h[0], h[2]);
  });
  step('session', {
    t: Date.now() - t0,
    clicks: entry.clicks,
    seen: entry.seen,
    voice: await ev(() => window.__e2e.voice()),
    presenting: await presenting(),
    bodyClass: await ev(() => document.body.className),
    pose: p0,
    floor: floor0,
    headAboveFloor: Number((p0.position[1] - floor0).toFixed(3)),
    labels: await ev(() => window.__e2e.labels()),
    panel: await ev(() => window.__e2e.panelPlacement()),
  });
  await sleep(1500); // fonts and the first canvas paints
  await waitFrames(2);
  await shot('xr-spawn');

  // (--quick skips the studio and the garden: entered, the owner checks whom hands-free lines are for around a
  // pinch, leaves, then goes to the meadow)
  if (!quick) {
    // (b) a floor pinch toward Sora teleports into a walkable cell (the ring shows while held)
    const soraHead = await ev((id) => window.__e2e.agentHead(id), ids.sora);
    const target = (await ev((g) => window.__e2e.floorToward(g, 1.7), soraHead)) ?? (await ev(() => window.__e2e.floorAhead()));
    const before = await ev(() => window.__e2e.head());
    const tp = target ? await pinch(target, { hold: 1.2, shotName: 'xr-teleport-ring', during: () => ev(() => window.__e2e.marker()) }) : null;
    await waitFrames(2);
    const after = await ev(() => window.__e2e.head());
    step('teleport', {
      t: Date.now() - t0,
      target,
      before,
      after,
      markerWhileHeld: tp?.seen ?? 0,
      offset: target ? Number(Math.hypot(after[0] - target[0], after[2] - target[2]).toFixed(3)) : null,
      here: await ev(() => window.__e2e.walkableHere()),
      headAboveFloor: await ev(() => window.__e2e.headAboveFloor()),
      pose: await pose('teleport'),
      // the notebook is placed again at once after a teleport
      panel: await ev(() => window.__e2e.panelPlacement()),
      pointer: tp?.last ?? null,
      aimed: tp?.aimed ?? null,
    });
    // the notebook, read with a glance down-left
    const panelAt = await ev(() => window.__e2e.panelCentre());
    if (panelAt) {
      await look(panelAt);
      await waitFrames(3);
      await sleep(600);
      await shot('xr-panel');
    }

    // (d) face Sora for a while: the head's facing settles on her (and she glances back); online a hands-free line is for her
    await look(await ev((id) => window.__e2e.agentHead(id), ids.sora));
    const facingSince = Date.now();
    await until((id) => window.__mindform.xr.presence.facing === id, ids.sora, T.long);
    const facingAfterMs = Date.now() - facingSince;
    // the server needs 2 s of facing for attention (its ticker runs every 0.5 s)
    await sleep(3000);
    const voiceText = '这首歌真好听';
    const addressee = offline
      ? await ev(() => window.__mindform.xr.presence.addresseeFor(performance.now() - 1500, performance.now()))
      : await sayHandsFree(voiceText);
    await ev(() => window.__e2e.panelFollow());
    // her answer as a bubble over her head (a v2 `say` of the focus plot)
    await ev(
      ([id, plot]) => window.__mindform.view.handle({ type: 'say', plot, area: 'studio', agent: id, text: '谢谢！这是我最喜欢的一首，要不要一起唱？', tone: 'cheerful' }),
      [ids.sora, p0.plot ?? [0, 0]],
    );
    await until((id) => window.__e2e.bubble(id), ids.sora, T.short).catch(() => undefined);
    await waitFrames(3); // a few characters revealed
    const bubble = await ev((id) => window.__e2e.bubble(id), ids.sora);
    await shot('xr-bubble');
    step('facing', { t: Date.now() - t0, facing: await ev(() => window.__mindform.xr.presence.facing), facingAfterMs, addressee, voiceText: offline ? null : voiceText, bubble, poseSent: (await xrSent('xr_pose')).at(-1) ?? null });

    if (!offline) {
      // (h) pinch and hold on Sora: push-to-talk to her; a line recognised during the hold is hers (by pinch)
      const talkText = '这段旋律再唱一次好吗';
      const talk = await pinch(await ev((id) => window.__e2e.agentHead(id), ids.sora), {
        hold: 2.0,
        shotName: 'xr-talk',
        during: async () => {
          await until((id) => window.__mindform.media.talkingTo === id && window.__mindform.media.micState === 'listening', ids.sora);
          await ev((t) => window.__recs.at(-1).final(t), talkText);
          return ev(() => window.__e2e.voice());
        },
      });
      await until(() => window.__mindform.media.micState === 'idle' && window.__mindform.media.talkingTo === null, null);
      step('talk', { t: Date.now() - t0, aimed: talk.aimed, during: talk.seen, text: talkText, sent: voiceSent().find((v) => v.text === talkText) ?? null });

      // (i) a quick second pinch-to-talk: Sora, released, then Yui while Sora's recogniser is still stopping;
      // Yui's push-to-talk starts once Sora's ends, and each line goes to the one pinched for it
      const quick = { soraText: '待会儿一起练习吧', rinText: '你也来一起唱吧' };
      result.steps.quick = quick; // filled in as it goes (what was aimed at, if a wait times out)
      await ev((t) => {
        window.__holdStops = true;
        window.__say = t;
      }, quick.soraText);
      quick.aimSora = await pinchStart(await ev((id) => window.__e2e.agentHead(id), ids.sora));
      await until((id) => window.__mindform.media.talkingTo === id && (window.__recs.at(-1)?.emitted ?? 0) >= 2, ids.sora);
      const firstRec = await ev(() => window.__recs.length - 1);
      await pinchEnd();
      await until((k) => window.__recs[k].stopping, firstRec); // after the 450 ms tail
      await ev(() => (window.__say = ''));
      quick.rinArea = await ev((id) => window.__mindform.view.agentArea(id), ids.yui);
      quick.aimRin = await pinchStart(await ev((id) => window.__e2e.agentHead(id), ids.yui));
      await until((id) => window.__mindform.media.talkingTo === id, ids.yui);
      quick.whileStopping = await ev(() => window.__e2e.voice());
      await ev((t) => (window.__say = t), quick.rinText);
      await ev((k) => window.__recs[k].finishStop(), firstRec); // Sora's ends: her last words go out, Yui's starts
      await until((k) => window.__recs.length > k + 1 && window.__recs[k + 1].emitted >= 2, firstRec);
      await ev(() => (window.__holdStops = false));
      await sleep(1000); // apart from Sora's line (the server joins segments less than 0.7 s apart)
      await pinchEnd();
      await until(() => window.__mindform.media.micState === 'idle' && window.__mindform.media.talkingTo === null, null);
      await ev(() => (window.__say = ''));
      await sleep(300);
      quick.recognisers = (await ev(() => window.__recs.length)) - firstRec;
      quick.sent = voiceSent().filter((v) => v.text === quick.soraText || v.text === quick.rinText);
      step('quick', { t: Date.now() - t0, ...quick });
    }

    // to the garden: the area's start point (on the bridge, as 回到起点 does there), then a floor pinch there
    await ev(() => window.__mindform.xr.rig.spawn('garden'));
    await waitFrames(3);
    const spawnAt = await ev(() => window.__e2e.head());
    const spawnAboveFloor = await ev(() => window.__e2e.headAboveFloor());
    const cherry = await ev(() => window.__e2e.anchor('cherry_tree'));
    const gTarget = (cherry && (await ev((g) => window.__e2e.floorToward(g, 2.6), cherry))) ?? (await ev(() => window.__e2e.floorAhead()));
    const gtp = gTarget ? await pinch(gTarget, { hold: 0.8 }) : null;
    await waitFrames(2);
    const gAfter = await ev(() => window.__e2e.head());
    const gAboveFloor = await ev(() => window.__e2e.headAboveFloor());
    const gFloor = await ev(() => {
      const h = window.__e2e.head();
      return window.__mindform.view.floorY(h[0], h[2]);
    });
    // the view across the garden, a little above eye height: sky, cherry, pond
    const pond = await ev(() => window.__e2e.anchor('pond'));
    if (pond) await look([pond[0], gAfter[1] + 0.2, pond[2]]);
    await ev(() => window.__e2e.panelFollow());
    await waitFrames(3);
    await sleep(800);
    await shot('xr-garden');
    step('garden', {
      t: Date.now() - t0,
      spawnAt,
      spawnAboveFloor,
      target: gTarget,
      after: gAfter,
      floor: gFloor,
      headAboveFloor: gAboveFloor,
      offset: gTarget ? Number(Math.hypot(gAfter[0] - gTarget[0], gAfter[2] - gTarget[2]).toFixed(3)) : null,
      here: await ev(() => window.__e2e.walkableHere()),
      pose: await pose('garden'),
      pointer: gtp?.last ?? null,
      aimed: gtp?.aimed ?? null,
      sky: await ev(() => window.__mindformXR.sky()),
    });

    // a floor pinch into the cherry's hanging blossom: a red ring, no teleport
    const refused = cherry ? await ev((c) => window.__e2e.refusedFloorAround(c), cherry) : null;
    let canopy = { target: refused?.p ?? null, under: refused?.under ?? null };
    if (refused) {
      const from = await ev(() => window.__e2e.head());
      const rp = await pinch(refused.p, { hold: 1.0, shotName: 'xr-canopy-refused', during: () => ev(() => window.__e2e.markerColours()) });
      await waitFrames(2);
      const to = await ev(() => window.__e2e.head());
      canopy = { ...canopy, aimed: rp.aimed, colours: rp.seen, moved: Number(Math.hypot(to[0] - from[0], to[2] - from[2]).toFixed(3)) };
    }
    step('canopy', { t: Date.now() - t0, ...canopy });

    // (c) a pinch on the lanterns points at them (`point {plot, target: 'lanterns'}`); online the next line carries the reference
    let lantern = await ev(() => window.__e2e.objectTarget('lanterns'));
    if (!lantern) {
      const a = await ev(() => window.__e2e.anchor('lanterns'));
      if (a) await look(a);
      await waitFrames(2);
      lantern = await ev(() => window.__e2e.objectTarget('lanterns'));
    }
    const lp = lantern ? await pinch(lantern, { hold: 0.4 }) : null;
    const pointText = '这个是什么时候做的';
    const pointAddressee = lp && !offline ? await sayHandsFree(pointText) : null;
    step('point', { t: Date.now() - t0, lantern, pointer: lp?.last ?? null, aimed: lp?.aimed ?? null, text: offline ? null : pointText, addressee: pointAddressee, sent: (await xrSent('point')).at(-1) ?? null });

    // the owner's body as sent: plot-local metres in the focus plot (render = local - 64 + 128 (plot - home))
    const lastPose = await pose('before-exit');
    const poses = await xrSent('xr_pose');
    step('poses', { t: Date.now() - t0, count: poses.length, first: poses[0] ?? null, last: poses.at(-1) ?? null, page: lastPose });

    if (!offline) {
      // asking the window for another plot while immersed is refused (the owner stands in this one): an `error`
      // (sent as the 2D page would; it is the last thing before leaving, so the notebook in the shots shows no refusal)
      const errors = () => result.received.filter((m) => m.type === 'error');
      const n = errors().length;
      await ev(() => window.__mindform.client.send({ type: 'focus', plot: [1, 0] }));
      for (const until = Date.now() + T.short; errors().length === n && Date.now() < until; ) await sleep(100);
      await sleep(500); // (a focus change would have followed at once)
      step('focus', { t: Date.now() - t0, error: errors()[n]?.error ?? null, focus: await ev(() => window.__mindform.view.focusKey), presenting: await presenting() });
    }
  } else {
    // hands-free around a pinch on Sora (what the page would send is caught here: offline nothing goes out): a
    // phrase said during the hold is hers by pinch; one begun after the release is not (it goes to the faced one)
    const handsFree = await ev(async (id) => {
      const media = window.__mindform.media;
      const voice = media.voice;
      const saved = { send: media.opts.send, connected: media.connected, handsFree: voice.handsFree };
      const sent = [];
      media.opts.send = (msg) => (sent.push(msg), true);
      media.connected = true;
      voice.handsFree = true; // the flag only: no recognition session starts
      const wait = (ms) => new Promise((r) => setTimeout(r, ms));
      const say = (text, startedAt) => voice.opts.onFinal(text, { offsetMs: 0, startedAt, endedAt: performance.now(), lang: 'zh-CN', mode: 'handsfree' });
      const to = (text) => {
        const m = sent.find((x) => x.type === 'voice' && x.text === text);
        return m ? { to: m.to ?? null, by: m.by ?? null } : null;
      };
      try {
        media.talkTo(id);
        const held = performance.now();
        await wait(300);
        say('during', held + 50);
        media.endTalk();
        await wait(300);
        const begun = performance.now();
        await wait(200);
        say('after', begun);
        return { during: to('during'), after: to('after'), talkingTo: media.talkingTo };
      } finally {
        media.connected = saved.connected;
        media.opts.send = saved.send;
        voice.handsFree = saved.handsFree;
      }
    }, ids.sora);
    step('handsfree', { t: Date.now() - t0, ...handsFree });
  }

  // (e) leave through the panel's 退出 VR (a pinch on the button)
  const panelNow = await ev(() => window.__e2e.panelCentre());
  if (panelNow) await look(panelNow);
  await waitFrames(3); // the panel comes back into view and repaints its buttons
  await sleep(300);
  const exitBtn = await ev(() => window.__e2e.panelButton('exit'));
  const ep = exitBtn?.hit === 'ui' ? await pinch(exitBtn.world, { hold: 0.4 }) : null;
  let exitedBy = 'panel';
  try {
    await until(() => !window.__mindform.renderer.xr.isPresenting, null, 8000);
  } catch {
    exitedBy = 'api';
    await ev(() => window.__mindform.xr.ctx.exit());
    await until(() => !window.__mindform.renderer.xr.isPresenting, null, T.short);
  }
  await sleep(2500);
  const cam2dAfter = await ev(() => window.__e2e.camera2d());
  step('exit', {
    t: Date.now() - t0,
    exitedBy,
    button: exitBtn,
    pointer: ep?.last ?? null,
    presenting: await presenting(),
    bodyClass: await ev(() => document.body.className),
    camera: cam2dAfter,
    cameraBefore: cam2dBefore,
    restored: cam2dAfter.near === cam2dBefore.near && cam2dAfter.far === cam2dBefore.far && cam2dAfter.view === cam2dBefore.view,
    label: await buttonText(),
    voice: await ev(() => window.__e2e.voice()),
    lastPose: (await xrSent('xr_pose')).at(-1) ?? null,
  });
  await shot2d('2d-after');

  if (offline) {
    // (k) another plot: the window moves to the meadow east of the house (offline the page does it alone);
    // immersed there the owner spawns from its views, teleports over its floors, and `xr_pose` names it
    await ev(() => window.__mindform.focusTo([1, 0]));
    await until(() => window.__mindform.view.focusKey === '1,0' && !!window.__mindform.view.focusPlot?.info, null, T.long);
    await sleep(2000);
    const again = await enter();
    await waitFrames(3);
    const spawn = await pose('meadow-spawn');
    const ahead = await ev(() => window.__e2e.floorAhead());
    const mt = ahead ? await pinch(ahead, { hold: 0.8 }) : null;
    await waitFrames(3);
    const moved = await pose('meadow-teleport');
    await shot('xr-meadow');
    const meadowPose = (await xrSent('xr_pose')).filter((m) => m.xr && m.plot[0] === 1).at(-1) ?? null;
    await ev(() => window.__mindform.xr.ctx.exit());
    await until(() => !window.__mindform.renderer.xr.isPresenting, null, T.short);
    await sleep(2000);
    step('meadow', {
      t: Date.now() - t0,
      clicks: again.clicks,
      spawn,
      target: ahead,
      after: moved,
      offset: ahead ? Number(Math.hypot(moved.position[0] - ahead[0], moved.position[2] - ahead[2]).toFixed(3)) : null,
      pointer: mt?.last ?? null,
      sent: meadowPose,
      camera: await ev(() => window.__e2e.camera2d()),
    });
  }

  if (!offline) {
    // (j) enter again: the microphone was closed with the session, so it is opened (warmed) again first
    const again = await enter();
    await waitFrames(3);
    const warmedAgain = (await ev(() => window.__e2e.voice())).warmed;
    await ev(() => window.__mindform.xr.ctx.exit());
    await until(() => !window.__mindform.renderer.xr.isPresenting, null, T.short);
    await sleep(2000);
    step('reenter', { t: Date.now() - t0, clicks: again.clicks, seen: again.seen, warmed: warmedAgain, presenting: await presenting() });
    await sleep(1200); // the last pose and telemetry messages go out
  }
  result.ok = true;
  exitCode = 0;
} catch (err) {
  result.error = String(err?.stack ?? err).slice(0, 2000);
  await page.screenshot({ path: path.join(out, 'error.png') }).catch(() => undefined);
} finally {
  result.xrSent = await ev(() => window.__mindformXR?.sent() ?? []).catch(() => []);
  result.frames = framesSeen;
  result.seconds = Math.round((Date.now() - t0) / 1000);
  await browser.close().catch(() => undefined);
  fs.writeFileSync(path.join(out, 'result.json'), `${JSON.stringify(result, null, 1)}\n`);
  process.stdout.write(`${JSON.stringify(result)}\n`);
  process.exit(exitCode);
}

function parseArgs(argv) {
  const o = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) o[a.slice(2)] = argv[i + 1] === undefined || argv[i + 1].startsWith('--') ? true : argv[++i];
  }
  return o;
}
