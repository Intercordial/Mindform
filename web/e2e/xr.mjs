// End-to-end run of the WebXR mode in headless Chromium (docs/design/XR.md §8).
//
//   node e2e/xr.mjs --base http://127.0.0.1:8770/ --out ../runs/xr/shots [--query 'k=v&...']
//
// IWER (the Immersive Web Emulation Runtime) is injected by an init script as a
// Vision-Pro-like headset: immersive-vr only, local-floor, hand tracking, no
// controllers. A Vision Pro pinch (a transient pointer that starts between the
// eyes along the gaze) is emulated by turning IWER's right hand into a
// `transient-pointer` source for the length of one select. The script enters
// VR through the page's button, teleports by a floor pinch, faces Sora and
// speaks, goes to the garden, points at the lanterns and leaves through the
// panel's button; it saves screenshots to --out and prints one JSON line with
// what it saw. The Python test (tests/test_xr_browser.py) asserts on that and
// on what the world server received. IWER never reaches the build: it is a
// devDependency read only here.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const args = parseArgs(process.argv.slice(2));
const base = args.base ?? 'http://127.0.0.1:8770/';
const out = path.resolve(args.out ?? path.join(here, '../../runs/xr/shots'));
const extra = args.query ?? '';
fs.mkdirSync(out, { recursive: true });
fs.rmSync(path.join(out, 'error.png'), { force: true });

/** Console errors that are expected here: no CDN, no voice service, a model file missing (the placeholder stands in). */
const EXPECTED_NOISE = [
  /cdn\.jsdelivr\.net/i,
  /ERR_FAILED/,
  /\/models\//,
  /Failed to load resource: the server responded with a status of 404/,
  /\[voice\]/,
  /WebGL: INVALID_|GL_INVALID|GPU stall due to ReadPixels/,
  /Automatic fallback to software WebGL/,
];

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
})();`;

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
// three's controller / hand profiles come from the CDN: never in this test (nor offline on a headset)
await context.route(/cdn\.jsdelivr\.net/, (r) => r.abort());
const page = await context.newPage();
page.on('console', (m) => {
  if (m.type() !== 'error') return;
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
  window.__e2e = {
    toLocal,
    head: () => r3(head()),
    headLocal: () => r3(m.camera.position),
    pose: () => window.__mindformXR.pose(),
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
    marker() {
      let n = 0;
      m.scene.traverse((o) => {
        if (o.name === 'xr-teleport-target' && o.visible) n++;
      });
      return n;
    },
  };
}

const presenting = () => page.evaluate(() => window.__mindform.renderer.xr.isPresenting);
const ev = (fn, arg) => page.evaluate(fn, arg);

async function look(worldPoint) {
  const local = await ev((p) => window.__e2e.toLocal(p), worldPoint);
  await dev('look_at', { device: 'headset', target: xyz(local) });
}

/**
 * A Vision Pro pinch at a world point: the owner looks there (headset), the
 * transient pointer appears between the eyes along that gaze, selects for
 * `hold` seconds and disappears. Optionally a screenshot (and a probe) while held.
 */
async function pinch(worldPoint, { hold = 1.6, shotName = null, during = null } = {}) {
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
  // what a ray from the eyes there hits now (the panel may have glided into the way)
  const aimed = await ev((p) => window.__e2e.pickKind(p), worldPoint);
  const startedAt = Date.now();
  const id = await ev(() => window.__mindformXR.lastPointer?.pointerId ?? 0);
  await dev('set_select_value', { device: 'hand-right', value: 1 });
  // the pinch has begun once the page saw selectstart (a new pointer)
  await page.waitForFunction((k) => (window.__mindformXR.lastPointer?.pointerId ?? 0) > k, id, { timeout: 30_000, polling: 50 });
  let seen = null;
  if (during) seen = await ev(during);
  if (shotName) await shot(shotName);
  const left = hold * 1000 - (Date.now() - startedAt);
  if (left > 0) await sleep(left);
  await dev('set_select_value', { device: 'hand-right', value: 0 });
  await page.waitForFunction(() => ['end', 'cancel'].includes(window.__mindformXR.lastPointer?.phase), null, { timeout: 30_000, polling: 50 });
  // the select may have ended the session (the panel's 退出 VR): no more XR frames or input then
  if (await presenting()) {
    await waitFrames(1);
    await dev('set_connected', { device: 'hand-right', connected: false });
    await waitFrames(1);
  }
  const last = await ev(() => window.__mindformXR.lastPointer);
  return { last, seen, aimed };
}

/** Until the notebook stops gliding (it follows the owner after a spawn or a teleport). */
async function panelSettled() {
  let prev = null;
  for (let i = 0; i < 40; i++) {
    await waitFrames(1);
    const now = await ev(() => window.__e2e.panelCentre());
    if (prev && now && Math.hypot(now[0] - prev[0], now[1] - prev[1], now[2] - prev[2]) < 0.005) return;
    prev = now;
  }
}

const t0 = Date.now();
let exitCode = 1;
try {
  const sep = base.includes('?') ? '&' : '?';
  const query = `debug=1&hands=1&quality=low&xrscale=0.5&daylight=0.55&name=Yingte${extra ? `&${extra}` : ''}`;
  await page.goto(`${base}${sep}${query}`);
  // connected, the snapshot's characters on stage, the button shown
  await page.waitForFunction(
    () => {
      const m = window.__mindform;
      return m?.xr?.ctx.feed.connection?.kind === 'open' && ['sora', 'yui', 'nana'].every((id) => m.view.avatarOf(id));
    },
    null,
    { timeout: 90_000 },
  );
  await page.waitForSelector('button.hud-xr:not([hidden])', { timeout: 20_000 });
  await sleep(2000);
  await page.screenshot({ path: path.join(out, '2d-before.png') });
  result.shots.push(path.join(out, '2d-before.png'));
  step('page', { t: Date.now() - t0, button: (await page.textContent('button.hud-xr'))?.trim(), address: await ev(() => location.search) });

  // (a) enter through the button (one click without voice input; a second one when the first only prepared)
  let clicks = 0;
  for (; clicks < 3; clicks++) {
    if (await presenting()) break;
    await page.click('button.hud-xr');
    await page.waitForFunction(() => window.__mindform.renderer.xr.isPresenting, null, { timeout: 8000 }).catch(() => undefined);
  }
  await page.waitForFunction(() => (window.__mindformXR?.frames ?? 0) > 5, null, { timeout: 60_000 });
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
    clicks,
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
  const tp = target ? await pinch(target, { hold: 1.2, shotName: 'xr-teleport-ring', during: () => window.__e2e.marker() }) : null;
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
    pointer: tp?.last ?? null,
    aimed: tp?.aimed ?? null,
  });

  // (d) face Sora for a while, then a hands-free line: it is for her (by facing); she answers (a bubble)
  await look(await ev(() => window.__e2e.agentHead('sora')));
  const facingSince = Date.now();
  await page.waitForFunction(() => window.__mindform.xr.presence.facing === 'sora', null, { timeout: 30_000 });
  const facingAfterMs = Date.now() - facingSince;
  // the server needs 2 s of facing for attention (its ticker runs every 0.5 s)
  await sleep(3000);
  const voiceText = '这首歌真好听';
  const addressee = await ev((text) => {
    const media = window.__mindform.media;
    const voice = media.voice;
    // voice input is not configured here: a final as the recogniser delivers it with hands-free on
    const was = voice.handsFree;
    voice.handsFree = true;
    const picked = window.__mindform.xr.presence.addresseeFor(performance.now() - 1500, performance.now());
    voice.opts.onFinal(text, { offsetMs: 0, startedAt: performance.now() - 1500, lang: 'zh-CN' });
    voice.handsFree = was;
    return picked;
  }, voiceText);
  await ev(() => window.__e2e.panelFollow());
  await ev(() => window.__mindform.view.handle({ type: 'say', agent: 'sora', text: '谢谢！这是我最喜欢的一首，要不要一起唱？', tone: 'cheerful' }));
  await page.waitForFunction(() => window.__e2e.bubble('sora'), null, { timeout: 20_000 }).catch(() => undefined);
  await waitFrames(3); // a few characters revealed
  const bubble = await ev(() => window.__e2e.bubble('sora'));
  await shot('xr-bubble');
  step('facing', { t: Date.now() - t0, facing: await ev(() => window.__mindform.xr.presence.facing), facingAfterMs, addressee, voiceText, bubble });

  // to the garden: the area's start point (on the bridge, as 回到起点 does there), then a floor pinch there
  await ev(() => window.__mindform.xr.rig.spawn('garden'));
  await panelSettled();
  const spawnAt = await ev(() => window.__e2e.head());
  const cherry = await ev(() => window.__e2e.anchor('cherry_tree'));
  const gTarget = (cherry && (await ev((g) => window.__e2e.floorToward(g, 2.6), cherry))) ?? (await ev(() => window.__e2e.floorAhead()));
  const gtp = gTarget ? await pinch(gTarget, { hold: 0.8 }) : null;
  await waitFrames(2);
  const gAfter = await ev(() => window.__e2e.head());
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
    target: gTarget,
    after: gAfter,
    offset: gTarget ? Number(Math.hypot(gAfter[0] - gTarget[0], gAfter[2] - gTarget[2]).toFixed(3)) : null,
    here: await ev(() => window.__e2e.walkableHere()),
    pointer: gtp?.last ?? null,
    aimed: gtp?.aimed ?? null,
    sky: await ev(() => window.__mindformXR.sky()),
  });

  // (c) a pinch on the lanterns points at them
  let lantern = await ev(() => window.__e2e.objectTarget('lanterns'));
  if (!lantern) {
    const a = await ev(() => window.__e2e.anchor('lanterns'));
    if (a) await look(a);
    await waitFrames(2);
    lantern = await ev(() => window.__e2e.objectTarget('lanterns'));
  }
  const lp = lantern ? await pinch(lantern, { hold: 0.4 }) : null;
  step('point', { t: Date.now() - t0, lantern, pointer: lp?.last ?? null });

  // (e) leave through the panel's 退出 VR (a pinch on the button)
  const panelNow = await ev(() => window.__e2e.panelCentre());
  if (panelNow) await look(panelNow);
  await waitFrames(3); // the panel glides back into view and repaints its buttons
  await sleep(300);
  const exitBtn = await ev(() => window.__e2e.panelButton('exit'));
  const ep = exitBtn?.hit === 'ui' ? await pinch(exitBtn.world, { hold: 0.4 }) : null;
  let exitedBy = 'panel';
  try {
    await page.waitForFunction(() => !window.__mindform.renderer.xr.isPresenting, null, { timeout: 8000 });
  } catch {
    exitedBy = 'api';
    await ev(() => window.__mindform.xr.ctx.exit());
    await page.waitForFunction(() => !window.__mindform.renderer.xr.isPresenting, null, { timeout: 15_000 });
  }
  await sleep(2000);
  await page.screenshot({ path: path.join(out, '2d-after.png') });
  result.shots.push(path.join(out, '2d-after.png'));
  step('exit', {
    t: Date.now() - t0,
    exitedBy,
    button: exitBtn,
    pointer: ep?.last ?? null,
    presenting: await presenting(),
    bodyClass: await ev(() => document.body.className),
    camera: await ev(() => window.__mindform.camera.position.toArray().map((v) => Number(v.toFixed(2)))),
    rig: await ev(() => window.__mindform.xr.rig.group.position.toArray()),
  });
  await sleep(1200); // the last presence and telemetry messages go out
  result.ok = true;
  exitCode = 0;
} catch (err) {
  result.error = String(err?.stack ?? err).slice(0, 2000);
  await page.screenshot({ path: path.join(out, 'error.png') }).catch(() => undefined);
} finally {
  result.seconds = Math.round((Date.now() - t0) / 1000);
  await browser.close().catch(() => undefined);
  process.stdout.write(`${JSON.stringify(result)}\n`);
  process.exit(exitCode);
}

function parseArgs(argv) {
  const o = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) o[a.slice(2)] = argv[i + 1]?.startsWith('--') ? true : argv[++i];
  }
  return o;
}
