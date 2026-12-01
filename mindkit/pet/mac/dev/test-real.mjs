// The page against the real pet module (mindkit/pet/module/node.py) and the real skin, with dev/real-mindform.py
// standing in for the Mindform.   node --test dev/test-real.mjs   (needs `uv`, which fetches Python's websockets)

import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium, webkit } from 'playwright-core';
import { serve } from './server.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const KEY = 'real+key/1';
const FACE_PORT = 18816;
const LOOK = JSON.parse(fs.readFileSync(path.join(here, '..', '..', '..', '..', 'body', 'look', 'skin.json'), 'utf8')); // the look of a new body
const have = spawnSync('uv', ['--version']).status === 0 && fs.existsSync(path.join(here, '..', '..', 'module', 'node.py'));

let mind, lines = [], server, browser, page;
const tell = (line) => mind.stdin.write(`${line}\n`);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function heard(pattern, timeout = 5000) {
  for (const until = Date.now() + timeout; Date.now() < until; await sleep(50)) {
    const found = lines.find((line) => pattern.test(line));
    if (found) return found;
  }
  throw new Error(`the Mindform did not receive ${pattern}; it received: ${lines.join(' | ')}`);
}
const debug = () => page.evaluate(() => window.pet.debug());
const until = (fn, arg, timeout = 8000) => page.waitForFunction(fn, arg, { timeout, polling: 30 });

before(async () => {
  if (!have) return;
  mind = spawn('uv', ['run', '--quiet', '--with', 'websockets', path.join(here, 'real-mindform.py'), '--face-port', String(FACE_PORT), '--key', KEY], { stdio: ['pipe', 'pipe', 'inherit'] });
  readline.createInterface({ input: mind.stdout }).on('line', (line) => lines.push(line));
  await heard(/^ready/, 60000);
  server = await serve();
  browser = process.env.PET_BROWSER === 'webkit' ? await webkit.launch() : await chromium.launch({ channel: 'chrome' }).catch(() => chromium.launch());
  page = await (await browser.newContext({ viewport: { width: 420, height: 620 }, deviceScaleFactor: 2 })).newPage();
  page.on('pageerror', (error) => lines.push(`pageerror ${error}`));
  await page.goto(`http://127.0.0.1:${server.address().port}/?url=${encodeURIComponent(`ws://127.0.0.1:${FACE_PORT}/`)}&key=${encodeURIComponent(KEY)}`);
});

after(async () => {
  await browser?.close();
  server?.close();
  if (!mind) return;
  mind.stdin.end(); // it stops the module and exits
  await Promise.race([new Promise((resolve) => mind.once('exit', resolve)), sleep(3000)]);
  mind.kill();
});

test('the page with the real module and the real skin', { skip: !have && 'no uv, or no module' }, async () => {
  // the retained skin and state arrive; the Mindform's node is connected, so the state is its own
  tell('state idle');
  await until((name) => window.pet.debug().online && window.pet.debug().skin.name === name && window.pet.debug().status === 'idle', LOOK.name);
  let d = await debug();
  assert.deepEqual(d.skin.cell, [56, 56]);
  assert.equal(d.name, 'Aki', 'the module adds the name of the Mindform');
  assert.equal(d.shown.name, 'idle');
  assert.deepEqual(await page.evaluate(() => [document.getElementById('pet').clientWidth, document.getElementById('pet').clientHeight]), [224, 224]);
  await page.screenshot({ path: path.join(here, 'shots', 'real-1-idle.png') });

  tell('state awake');
  await until(() => window.pet.debug().shown.name === 'awake');
  tell('say 我在。有什么事吗？');
  await until(() => !document.getElementById('bubble').hidden);
  assert.equal(await page.locator('#bubble .lines').innerText(), '我在。有什么事吗？');
  assert.deepEqual([(await debug()).shown.layer, (await debug()).shown.name], ['reaction', 'talk'], 'talk@awake plays');
  await page.screenshot({ path: path.join(here, 'shots', 'real-2-say.png') });

  tell('express love');
  await until(() => window.pet.debug().shown.name === 'love');
  await page.screenshot({ path: path.join(here, 'shots', 'real-3-love.png') });
  tell('express none');
  await until(() => window.pet.debug().shown.name === 'awake');
  tell('express no-such-thing'); // the module does not pass it on, and reports an error to the Mindform
  await heard(/^error /);

  // petting the head: touch reaches the Mindform
  const box = await page.locator('#pet').boundingBox();
  const [tx, ty, tw, th] = LOOK.touch;
  const head = { x: box.x + (tx + tw / 2) * 4, y: box.y + (ty + th / 2) * 4 }; // the middle of the head
  await page.mouse.move(head.x, head.y);
  await page.mouse.down();
  for (let i = 0; i < 16; i++) {
    await page.mouse.move(head.x + (i % 2 ? 14 : -14), head.y);
    await sleep(50);
  }
  assert.equal((await debug()).shown.name, 'petted');
  await page.screenshot({ path: path.join(here, 'shots', 'real-4-petted.png') });
  await page.mouse.up();
  const touch = JSON.parse((await heard(/^touch /)).slice(6));
  assert.equal(touch.kind, 'pet');
  assert.ok(touch.seconds > 0.4 && touch.seconds < 1.6, `seconds ${touch.seconds}`);

  // typing: text reaches the Mindform
  await page.mouse.click(box.x + 28 * 4, box.y + 46 * 4);
  await page.locator('#ask input').fill('你好，真的模块');
  await page.locator('#ask input').press('Enter');
  assert.equal(JSON.parse((await heard(/^text /)).slice(5)), '你好，真的模块');

  // a letter: the kernel (here, real-mindform.py) keeps it, the module hands it on and the envelope shows it;
  // opening it tells the kernel, once
  tell(`letter ${JSON.stringify({ title: '一封信', body: '# 标题\n\n正文，**粗体**。' })}`);
  await page.locator('#envelope').waitFor({ state: 'visible' });
  await page.locator('#envelope').click();
  await until(() => document.querySelector('#letter .body h2')?.textContent === '标题');
  const read = JSON.parse((await heard(/^read /)).slice(5));
  assert.deepEqual([read.title, typeof read.id, typeof read.time], ['一封信', 'string', 'number']);
  await page.screenshot({ path: path.join(here, 'shots', 'real-4b-letter.png') });
  await page.keyboard.press('Escape');
  await until(() => document.getElementById('envelope').hidden && window.pet.debug().letters.pending.length === 0);
  assert.equal(lines.filter((line) => line.startsWith('read ')).length, 1);

  // the page is at its place, `browser`, the first to come: the Mindform is there, and hears so
  const places = JSON.parse((await heard(/^places .*"here": "browser"/)).slice(7));
  assert.deepEqual(places.places.map((p) => p.place), ['browser']);

  // a second page, at the phone, as a phone's browser has it: served by the module itself, it connects back to it.
  // Nothing drawn there; the kernel moves the Mindform; the first page fades
  const phone = await (await browser.newContext({ viewport: { width: 390, height: 700 }, hasTouch: true, isMobile: true })).newPage();
  phone.on('pageerror', (error) => lines.push(`pageerror ${error}`));
  await phone.goto(`http://127.0.0.1:${FACE_PORT}/?key=${encodeURIComponent(KEY)}&place=phone`);
  await phone.waitForFunction(() => window.pet?.debug().presence?.here === 'browser', null, { timeout: 8000 });
  assert.equal(await phone.evaluate(() => window.pet.debug().away), true);
  tell('say 我要去手机上');
  tell('go phone');
  await heard(/^places .*"here": "phone"/);
  await phone.waitForFunction((name) => { const d = window.pet.debug(); return !d.away && d.skin.name === name && !document.getElementById('bubble').hidden; }, LOOK.name, { timeout: 8000 });
  assert.equal(await phone.locator('#bubble .lines').innerText(), '我要去手机上', 'what it said goes along');
  await until(() => window.pet.debug().away);
  const tapped = await phone.locator('#pet').boundingBox(); // a tap on the body: the line to type in
  await phone.tap('#pet', { position: { x: tapped.width / 2, y: tapped.height * 0.9 } });
  await phone.locator('#ask input').fill('从手机');
  await phone.locator('#ask input').press('Enter');
  assert.equal(JSON.parse((await heard(/^text "从手机"/)).slice(5)), '从手机');
  await page.screenshot({ path: path.join(here, 'shots', 'real-4c-elsewhere.png') });
  await phone.screenshot({ path: path.join(here, 'shots', 'real-4d-at-the-phone.png') });
  tell('go browser');
  await until((name) => !window.pet.debug().away && window.pet.debug().skin.name === name, LOOK.name);
  await phone.close();

  // a connection that only listens stays up: the liveness probe is answered by the real module
  await page.evaluate(() => window.pet.link.nudge());
  await sleep(4000);
  assert.equal((await debug()).online, true, 'still connected 4 s after a probe with a 3 s deadline');

  // the Mindform's node leaves: the module says offline, the page shows it and keeps what is typed
  tell('leave');
  await until(() => window.pet.debug().online && window.pet.debug().status === 'offline' && window.pet.debug().shown.name === 'offline');
  await page.screenshot({ path: path.join(here, 'shots', 'real-5-offline.png') });
  assert.deepEqual(lines.filter((line) => line.startsWith('pageerror')), []);
});

test('the real module refuses a wrong key, and the page says so', { skip: !have && 'no uv, or no module' }, async () => {
  const other = await (await browser.newContext()).newPage();
  await other.goto(`http://127.0.0.1:${server.address().port}/?url=${encodeURIComponent(`ws://127.0.0.1:${FACE_PORT}/`)}&key=not-the-key`);
  await other.locator('#settings').waitFor({ state: 'visible', timeout: 8000 });
  assert.match(await other.locator('#settings .state').innerText(), /连不上/);
  assert.equal(await other.evaluate(() => window.pet.debug().online), false);
});
