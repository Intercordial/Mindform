// Screenshot motion-lab pages with headless Chrome (SwiftShader WebGL; no GPU needed).
//
//   node scripts/motions/shoot.mjs --base http://127.0.0.1:8800 --out runs/m6_motion \
//        idle "state=idle&ts=0.5,3,6" wave "state=gesture:wave&ts=0.5,1,1.5,2" ...
//
// Each pair is <name> <query>; the page is motion-lab.html?<query>, saved as <out>/<name>.png.
// Options: --page index.html --wait <s> (pages without window.__ready)  --size 1600x700  --chrome /usr/bin/google-chrome  --port 8801  --timeout 120  --log (print console output)
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync, mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const args = process.argv.slice(2);
const opt = (k, d) => {
  const i = args.indexOf(k);
  if (i < 0) return d;
  const v = args[i + 1];
  args.splice(i, 2);
  return v;
};
const base = opt('--base', 'http://127.0.0.1:8800');
const outDir = opt('--out', 'runs/m6_motion');
const [W, H] = opt('--size', '1600x700').split('x').map(Number);
const chrome = opt('--chrome', '/usr/bin/google-chrome');
const port = Number(opt('--port', '8801'));
const timeout = Number(opt('--timeout', '180')) * 1000;
const page = opt('--page', 'motion-lab.html');
const waitSecs = Number(opt('--wait', '0'));
const showLog = args.includes('--log') ? (args.splice(args.indexOf('--log'), 1), true) : false;
if (args.length % 2) {
  console.error('expected <name> <query> pairs');
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });

const profile = mkdtempSync(path.join(os.tmpdir(), 'mf-shoot-'));
const proc = spawn(
  chrome,
  [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    '--remote-debugging-address=127.0.0.1',
    `--user-data-dir=${profile}`,
    '--use-angle=swiftshader',
    '--enable-unsafe-swiftshader',
    '--ignore-gpu-blocklist',
    '--no-first-run',
    '--no-default-browser-check',
    `--window-size=${W},${H}`,
    'about:blank',
  ],
  { stdio: ['ignore', 'ignore', 'pipe'] },
);
let stderr = '';
proc.stderr.on('data', (d) => (stderr += d));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      const page = list.find((t) => t.type === 'page');
      if (page) return page.webSocketDebuggerUrl;
    } catch {
      /* not up yet */
    }
    await sleep(200);
  }
  throw new Error(`chrome did not start:\n${stderr}`);
}

function client(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let id = 0;
  const pending = new Map();
  const logs = [];
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(msg.error.message));
      else resolve(msg.result);
    } else if (msg.method === 'Runtime.consoleAPICalled') {
      logs.push(`${msg.params.type}: ${msg.params.args.map((a) => a.value ?? a.description ?? '').join(' ')}`);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      logs.push(`exception: ${msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text}`);
    }
  };
  const ready = new Promise((r) => (ws.onopen = r));
  const send = async (method, params = {}) => {
    await ready;
    const i = ++id;
    ws.send(JSON.stringify({ id: i, method, params }));
    return new Promise((resolve, reject) => pending.set(i, { resolve, reject }));
  };
  return { send, logs, close: () => ws.close() };
}

try {
  const c = client(await target());
  await c.send('Page.enable');
  await c.send('Runtime.enable');
  await c.send('Emulation.setDeviceMetricsOverride', { width: W, height: H, deviceScaleFactor: 1, mobile: false });
  for (let i = 0; i < args.length; i += 2) {
    const name = args[i];
    const url = `${base}/${page}?${args[i + 1]}`;
    c.logs.length = 0;
    const t0 = Date.now();
    await c.send('Page.navigate', { url });
    let state = null;
    while (Date.now() - t0 < timeout) {
      await sleep(500);
      const expr = waitSecs ? (Date.now() - t0 > waitSecs * 1000 ? '"ok"' : '""') : 'window.__error || (window.__ready ? "ok" : "")';
      const r = await c.send('Runtime.evaluate', { expression: expr, returnByValue: true });
      state = r.result.value;
      if (state) break;
    }
    if (state !== 'ok') {
      console.error(`${name}: ${state || 'timeout'}\n  ${c.logs.join('\n  ')}`);
      continue;
    }
    const shot = await c.send('Page.captureScreenshot', { format: 'png' });
    const file = path.join(outDir, `${name}.png`);
    writeFileSync(file, Buffer.from(shot.data, 'base64'));
    const warn = showLog ? c.logs : c.logs.filter((l) => /^(error|warning|exception)/.test(l));
    console.log(`${file} (${((Date.now() - t0) / 1000).toFixed(1)} s)${warn.length ? `\n  ${warn.join('\n  ')}` : ''}`);
  }
  c.close();
} finally {
  proc.kill('SIGTERM');
  await sleep(300);
  rmSync(profile, { recursive: true, force: true });
}
