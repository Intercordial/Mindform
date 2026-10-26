// End-to-end run of the WebXR mode in headless Chromium (docs/design/XR.md §8).
//
//   node e2e/xr.mjs --base <url of a world started for this test> [--out ../runs/xr/shots] [--query 'k=v&...']
//
// Normally run by the Python test (MINDFORM_BROWSER=1 uv run pytest -q tests/test_xr_browser.py), which
// starts an in-process world on a free port. The script acts as the owner in person: it speaks, points and
// pinches characters, so never point it at the live world (`mindform up` / up.sh), whose minds would wake
// (paid calls) on words nobody said and remember them. There is no default --base for that reason.
//
// IWER (the Immersive Web Emulation Runtime) is injected by an init script as a
// Vision-Pro-like headset: immersive-vr only, local-floor, hand tracking, no
// controllers. A Vision Pro pinch (a transient pointer that starts between the
// eyes along the gaze) is emulated by turning IWER's right hand into a
// `transient-pointer` source for the length of one select. Voice input is on
// with a fake `/voice/config` and a fake Speech SDK (a recogniser the script
// feeds), so entering takes two clicks and pinch-to-talk records. The script
// enters VR through the page's button, teleports by a floor pinch, faces Sora
// and speaks, pinches Sora and talks, pinches Yui while Sora's recogniser is
// still stopping, goes to the garden, tries to teleport under the cherry's
// hanging blossom, points at the lanterns and says a line, leaves through the
// panel's button and enters once more; it saves screenshots to --out and prints
// one JSON line with what it saw. The Python test asserts on that and on what the
// world server and the minds received. IWER never reaches the build: it is a
// devDependency read only here.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const args = parseArgs(process.argv.slice(2));
if (typeof args.base !== 'string') {
  process.stderr.write(
    'usage: node e2e/xr.mjs --base <url of a world started for this test> [--out <dir>] [--query <k=v&...>]\n' +
      'It speaks and points as the owner: never run it against the live world. Usually:\n' +
      '  MINDFORM_BROWSER=1 uv run pytest -q tests/test_xr_browser.py\n',
  );
  process.exit(2);
}
const base = args.base;
const out = path.resolve(args.out ?? path.join(here, '../../runs/xr/shots'));
const extra = args.query ?? '';
fs.mkdirSync(out, { recursive: true });
fs.rmSync(path.join(out, 'error.png'), { force: true });

/** Console errors that are expected here: no CDN, a model file missing (the placeholder stands in), SwiftShader's notices. */
const EXPECTED_NOISE = [/cdn\.jsdelivr\.net/i, /\/models\//, /\[voice\]/, /GPU stall due to ReadPixels/, /Automatic fallback to software WebGL/];
/** Chromium reports WebGL errors as console warnings: these count like errors. */
const GL_WARNING = /WebGL|GL_INVALID|GL ERROR/;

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
  const gum = md.getUserMedia.bind(md);
  md.getUserMedia = (c) => { window.__gum++; return gum(c); };
})();`;

/** Voice input "configured" (the world under test has no speech key): the page asks for a token here. */
const VOICE_CONFIG = { enabled: true, token: 'e2e-speech-token_test_only', region: 'e2e', expires_in: 600, lang: 'zh-CN' };

const result = { ok: false, steps: {}, shots: [], eyes: {}, sent: [], errors: [], ignored: [] };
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
await context.route(/\/voice\/config(\?|$)/, (r) => r.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(VOICE_CONFIG) }));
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
// what the page sends to the world server
page.on('websocket', (ws) => {
  ws.on('framesent', (f) => {
    try {
      const msg = JSON.parse(String(f.payload));
      if (['presence', 'point', 'gesture', 'voice', 'xr_debug', 'hello'].includes(msg.type)) {
        result.sent.push(msg.type === 'xr_debug' ? { type: 'xr_debug', event: msg.event } : msg);
      }
    } catch {
      /* not JSON */
    }
  });
});
await page.addInitScript({ content: iwer + IWER_SETUP });

const sleep = (ms) => page.waitForTimeout(ms);
const dev = (action, payload) => page.evaluate(([a, p]) => window.__iwer.remote.dispatch(a, p), [action, payload]);
const xyz = (p) => ({ x: p[0], y: p[1], z: p[2] });
let framesSeen = 0;
const frames = async () => (framesSeen = await page.evaluate(() => window.__mindformXR?.frames ?? 0));
/** Wait for `n` more XR frames (SwiftShader is slow: time alone says little). */
async function waitFrames(n, timeoutMs = 30_000) {
  const start = await frames();
  await page.waitForFunction(([s, k]) => (window.__mindformXR?.frames ?? 0) >= s + k, [start, n], { timeout: timeoutMs, polling: 50 });
}
const until = (fn, arg, timeout = 30_000) => page.waitForFunction(fn, arg, { timeout, polling: 50 });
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
  return page.evaluate(async (b64) => {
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

/** Page-side helpers (after the XR mode exists): coordinates, targets, panel buttons. */
function installHelpers() {
  const m = window.__mindform;
  const xr = m.xr;
  const rig = xr.rig;
  const V = m.camera.position.constructor;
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
    p.y = m.view.stage.floorY(p.x, p.z);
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
    toLocal,
    head: () => r3(head()),
    headLocal: () => r3(m.camera.position),
    pose: () => window.__mindformXR.pose(),
    /** Height of the eyes above the floor under them. */
    headAboveFloor() {
      const h = head();
      return Number((h.y - m.view.stage.floorY(h.x, h.z)).toFixed(3));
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
     * A floor point around `centre` that the characters may walk on (nav grid free) and a ray
     * from the head reaches, but the owner may not stand on (the cherry's hanging blossom):
     * 1.2 to 3.5 m away, 2.2 m or more first (the gaze down to it still shows the canopy above),
     * then nearest the line of sight.
     */
    refusedFloorAround(centre) {
      const nav = m.view.stage.nav;
      const h = head();
      const yaw = rig.headYaw();
      const found = [];
      for (const r of [2.0, 2.4, 2.8, 1.6, 3.2]) {
        for (let a = 0; a < 360; a += 15) {
          const x = centre[0] + Math.cos((a * Math.PI) / 180) * r;
          const z = centre[2] + Math.sin((a * Math.PI) / 180) * r;
          const away = Math.hypot(x - h.x, z - h.z);
          if (away < 1.2 || away > 3.5 || !nav.contains(x, z) || !nav.isFree(x, z) || xr.picker.walkable(x, z)) continue;
          const p = new V(x, m.view.stage.floorY(x, z), z);
          const hit = pickToward(r3(p));
          if (hit.kind !== 'floor' || hit.walkable || hit.point.distanceTo(p) > 0.12) continue;
          const off = Math.abs(Math.atan2(Math.sin(Math.atan2(x - h.x, z - h.z) - yaw), Math.cos(Math.atan2(x - h.x, z - h.z) - yaw)));
          found.push({ p: r3(p), off, near: away < 2.2 });
        }
      }
      found.sort((a, b) => a.near - b.near || a.off - b.off);
      return found[0]?.p ?? null;
    },
    /** A point on one of an object's pick shapes that a ray from the head hits first. */
    objectTarget(id) {
      for (const pk of m.view.stage.pickables) {
        if (pk.id !== id) continue;
        const s = pk.shape;
        const c = s.centre ?? s.base;
        if (!c) continue;
        const hit = pickToward(r3(c));
        if (hit.kind === 'object' && hit.id === id) return r3(hit.point);
      }
      return null;
    },
    agentHead: (id, dy = -0.08) => {
      const av = m.view.avatarOf(id);
      return av ? r3(av.getHeadAnchor(new V(), dy)) : null;
    },
    anchor: (id, dy = 0) => {
      const a = m.view.stage.anchors.get(id);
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
      return { free: m.view.stage.nav.isFree(h.x, h.z), walkable: xr.picker.walkable(h.x, h.z), area: rig.area() };
    },
    labels() {
      const names = ['sora', 'yui', 'nana'];
      return Object.fromEntries(names.map((id) => [id, !!m.scene.getObjectByName(`xr-label:${id}`)?.visible]));
    },
    bubble: (id) => !!m.scene.getObjectByName(`xr-label:${id}`)?.children[1]?.visible,
    marker: () => markers().length,
    /** The colour of the teleport ring(s) shown: 'teal' (walkable), 'red' (not). */
    markerColours: () => markers().map((o) => (o.material.color.r > o.material.color.g ? 'red' : 'teal')),
    voice() {
      const media = m.media;
      const v = media.voice;
      return { talkingTo: media.talkingTo, mic: media.micState, recs: window.__recs.length, pending: v.pressPending, warmed: v.warmed };
    },
  };
}

const presenting = () => page.evaluate(() => window.__mindform.renderer.xr.isPresenting);
const ev = (fn, arg) => page.evaluate(fn, arg);
const buttonText = async () => (await page.textContent('button.hud-xr'))?.trim() ?? null;
const voiceSent = () => result.sent.filter((m) => m.type === 'voice').map((m) => ({ text: m.text, to: m.to ?? null, by: m.by ?? null }));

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
    await until(() => window.__mindform.renderer.xr.isPresenting || document.querySelector('button.hud-xr')?.dataset.state === 'ready', null, 15_000).catch(() => undefined);
    seen.push({ label: await buttonText(), gum: await ev(() => window.__gum) });
  }
  await until(() => (window.__mindformXR?.frames ?? 0) > 5, null, 60_000);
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
  const aimed = await ev((p) => window.__e2e.pickKind(p), worldPoint);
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
  // the select may have ended the session (the panel's 退出 VR): no more XR frames or input then
  if (await presenting()) {
    await waitFrames(1);
    await dev('set_connected', { device: 'hand-right', connected: false });
    await waitFrames(1);
  }
  return ev(() => window.__mindformXR.lastPointer);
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
    voice.opts.onFinal(t, { offsetMs: 0, startedAt: performance.now() - 1500, lang: 'zh-CN' });
    voice.handsFree = was;
    return picked;
  }, text);
}

const t0 = Date.now();
let exitCode = 1;
try {
  const sep = base.includes('?') ? '&' : '?';
  const query = `debug=1&hands=1&quality=low&xrscale=0.5&daylight=0.55&name=Yingte${extra ? `&${extra}` : ''}`;
  await page.goto(`${base}${sep}${query}`);
  // connected, the snapshot's characters on stage, voice input on, the button shown
  await page.waitForFunction(
    () => {
      const m = window.__mindform;
      return m?.xr?.ctx.feed.connection?.kind === 'open' && ['sora', 'yui', 'nana'].every((id) => m.view.avatarOf(id)) && m.media.voiceEnabled;
    },
    null,
    { timeout: 90_000 },
  );
  await ev(installFakeSpeech);
  await page.waitForSelector('button.hud-xr:not([hidden])', { timeout: 20_000 });
  await sleep(2000);
  await shot2d('2d-before');
  step('page', { t: Date.now() - t0, button: await buttonText(), address: await ev(() => location.search) });

  // (a) enter through the button: the first click prepares (opens the microphone), the second enters
  const entry = await enter();
  await ev(installHelpers);
  // the left hand would hang in view the whole time: only the pinching hand shows, while it pinches
  await dev('set_connected', { device: 'hand-left', connected: false });
  await dev('set_connected', { device: 'hand-right', connected: false });
  await waitFrames(3);
  const pose = await ev(() => window.__e2e.pose());
  const floor = await ev(() => {
    const p = window.__mindform.xr.rig.headPosition(window.__mindform.camera.position.clone());
    return window.__mindform.view.stage.floorY(p.x, p.z);
  });
  result.frames = await frames();
  step('session', {
    t: Date.now() - t0,
    clicks: entry.clicks,
    seen: entry.seen,
    warmed: (await ev(() => window.__e2e.voice())).warmed,
    presenting: await presenting(),
    frames: result.frames,
    bodyClass: await ev(() => document.body.className),
    pose,
    floor,
    headAboveFloor: Number((pose.position[1] - floor).toFixed(3)),
    labels: await ev(() => window.__e2e.labels()),
    panel: await ev(() => window.__e2e.panelCentre()),
  });
  await sleep(1000); // fonts and the first canvas paints
  await shot('xr-spawn');

  // (b) a floor pinch toward Sora teleports into a walkable cell (the ring shows while held)
  const soraHead = await ev(() => window.__e2e.agentHead('sora'));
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

  // (d) face Sora for a while, then a hands-free line: it is for her (by facing); she answers (a bubble)
  await look(await ev(() => window.__e2e.agentHead('sora')));
  const facingSince = Date.now();
  await until(() => window.__mindform.xr.presence.facing === 'sora', null);
  const facingAfterMs = Date.now() - facingSince;
  // the server needs 2 s of facing for attention (its ticker runs every 0.5 s)
  await sleep(3000);
  const voiceText = '这首歌真好听';
  const addressee = await sayHandsFree(voiceText);
  await ev(() => window.__e2e.panelFollow());
  await ev(() => window.__mindform.view.handle({ type: 'say', agent: 'sora', text: '谢谢！这是我最喜欢的一首，要不要一起唱？', tone: 'cheerful' }));
  await until(() => window.__e2e.bubble('sora'), null, 20_000).catch(() => undefined);
  await waitFrames(3); // a few characters revealed
  const bubble = await ev(() => window.__e2e.bubble('sora'));
  await shot('xr-bubble');
  step('facing', { t: Date.now() - t0, facing: await ev(() => window.__mindform.xr.presence.facing), facingAfterMs, addressee, voiceText, bubble });

  // (h) pinch and hold on Sora: push-to-talk to her; a line recognised during the hold is hers (by pinch)
  const talkText = '这段旋律再唱一次好吗';
  const talk = await pinch(await ev(() => window.__e2e.agentHead('sora')), {
    hold: 2.0,
    shotName: 'xr-talk',
    during: async () => {
      await until(() => window.__mindform.media.talkingTo === 'sora' && window.__mindform.media.micState === 'listening', null);
      await ev((t) => window.__recs.at(-1).final(t), talkText);
      return ev(() => window.__e2e.voice());
    },
  });
  await until(() => window.__mindform.media.micState === 'idle' && window.__mindform.media.talkingTo === null, null);
  step('talk', { t: Date.now() - t0, aimed: talk.aimed, during: talk.seen, text: talkText, sent: voiceSent().find((v) => v.text === talkText) ?? null });

  // (i) a quick second pinch-to-talk: Sora, released, then Yui while Sora's recogniser is still stopping;
  // Yui's push-to-talk starts once Sora's ends, and each line goes to the one pinched for it
  const quick = { soraText: '待会儿一起练习吧', rinText: '你也来一起唱吧' };
  await ev((t) => {
    window.__holdStops = true;
    window.__say = t;
  }, quick.soraText);
  quick.aimSora = await pinchStart(await ev(() => window.__e2e.agentHead('sora')));
  await until(() => window.__mindform.media.talkingTo === 'sora' && (window.__recs.at(-1)?.emitted ?? 0) >= 2, null);
  const firstRec = await ev(() => window.__recs.length - 1);
  await pinchEnd();
  await until((k) => window.__recs[k].stopping, firstRec); // after the 450 ms tail
  await ev(() => (window.__say = ''));
  quick.aimRin = await pinchStart(await ev(() => window.__e2e.agentHead('yui')));
  await until(() => window.__mindform.media.talkingTo === 'yui', null);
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
    return window.__mindform.view.stage.floorY(h[0], h[2]);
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
    pointer: gtp?.last ?? null,
    aimed: gtp?.aimed ?? null,
    sky: await ev(() => window.__mindformXR.sky()),
  });

  // a floor pinch into the cherry's hanging blossom: a red ring, no teleport
  const refusedAt = cherry ? await ev((c) => window.__e2e.refusedFloorAround(c), cherry) : null;
  let canopy = { target: refusedAt };
  if (refusedAt) {
    const from = await ev(() => window.__e2e.head());
    const rp = await pinch(refusedAt, { hold: 1.0, shotName: 'xr-canopy-refused', during: () => ev(() => window.__e2e.markerColours()) });
    await waitFrames(2);
    const to = await ev(() => window.__e2e.head());
    canopy = { ...canopy, aimed: rp.aimed, colours: rp.seen, moved: Number(Math.hypot(to[0] - from[0], to[2] - from[2]).toFixed(3)) };
  }
  step('canopy', { t: Date.now() - t0, ...canopy });

  // (c) a pinch on the lanterns points at them; the next line carries the reference
  let lantern = await ev(() => window.__e2e.objectTarget('lanterns'));
  if (!lantern) {
    const a = await ev(() => window.__e2e.anchor('lanterns'));
    if (a) await look(a);
    await waitFrames(2);
    lantern = await ev(() => window.__e2e.objectTarget('lanterns'));
  }
  const lp = lantern ? await pinch(lantern, { hold: 0.4 }) : null;
  const pointText = '这个是什么时候做的';
  const pointAddressee = lp ? await sayHandsFree(pointText) : null;
  step('point', { t: Date.now() - t0, lantern, pointer: lp?.last ?? null, text: pointText, addressee: pointAddressee });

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
    await until(() => !window.__mindform.renderer.xr.isPresenting, null, 15_000);
  }
  await sleep(2000);
  step('exit', {
    t: Date.now() - t0,
    exitedBy,
    button: exitBtn,
    pointer: ep?.last ?? null,
    presenting: await presenting(),
    bodyClass: await ev(() => document.body.className),
    camera: await ev(() => window.__mindform.camera.position.toArray().map((v) => Number(v.toFixed(2)))),
    rig: await ev(() => window.__mindform.xr.rig.group.position.toArray()),
    label: await buttonText(),
    warmed: (await ev(() => window.__e2e.voice())).warmed,
  });

  // (j) enter again: the microphone was closed with the session, so it is opened (warmed) again first
  const again = await enter();
  await waitFrames(3);
  const warmedAgain = (await ev(() => window.__e2e.voice())).warmed;
  await ev(() => window.__mindform.xr.ctx.exit());
  await until(() => !window.__mindform.renderer.xr.isPresenting, null, 15_000);
  await sleep(2000);
  await shot2d('2d-after');
  step('reenter', { t: Date.now() - t0, clicks: again.clicks, seen: again.seen, warmed: warmedAgain, presenting: await presenting() });
  await sleep(1200); // the last presence and telemetry messages go out
  result.ok = true;
  exitCode = 0;
} catch (err) {
  result.error = String(err?.stack ?? err).slice(0, 2000);
  await page.screenshot({ path: path.join(out, 'error.png') }).catch(() => undefined);
} finally {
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
