// An invitation redeemed in a browser, against the real pet module (mindkit/pet/module/node.py), which serves the
// pages itself: `/join#<token>` to a guest's face.   node --test test-join.mjs
// (needs `uv`, which fetches Python's websockets; or a `python3` that has websockets)

import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium, webkit } from 'playwright-core';

const here = path.dirname(fileURLToPath(import.meta.url));
const KEY = 'real+key/2';
const FACE_PORT = 18826;
const ORIGIN = `http://127.0.0.1:${FACE_PORT}`;
const LOOK = JSON.parse(fs.readFileSync(path.join(here, '..', '..', '..', 'body', 'look', 'skin.json'), 'utf8')); // the look of a new body
const script = path.join(here, 'real-mindform.py');
const runner =
  spawnSync('uv', ['--version']).status === 0 ? ['uv', 'run', '--quiet', '--with', 'websockets', script]
  : spawnSync('python3', ['-c', 'import websockets']).status === 0 ? ['python3', script]
  : null; // prettier-ignore
const skip = !runner && 'no uv, and no python3 with websockets';

let mind, lines = [], browser;
const secrets = []; // the tokens and the keys: no page may print them
const printed = [];
const tell = (line) => mind.stdin.write(`${line}\n`);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function heard(pattern, timeout = 5000) {
  for (const until = Date.now() + timeout; Date.now() < until; await sleep(50)) {
    const found = lines.find((line) => pattern.test(line));
    if (found) return found;
  }
  throw new Error(`the Mindform did not receive ${pattern}; it received: ${lines.join(' | ')}`);
}
/** An invitation of the Mindform's: its link, as the module gives it, under the address the browser can reach. */
async function invite(spec) {
  const before = lines.length;
  tell(`emit invite ${JSON.stringify(spec)}`);
  for (const until = Date.now() + 5000; Date.now() < until; await sleep(50)) {
    const line = lines.slice(before).find((l) => l.startsWith('invite '));
    if (!line) continue;
    const made = JSON.parse(line.slice(7));
    assert.equal(made.event, 'created');
    const token = made.link.split('#')[1];
    secrets.push(token);
    assert.equal(made.link, `${ORIGIN}/join#${token}`, 'without public_url the link is under face_listen');
    return { ...made, token };
  }
  throw new Error('no invitation came');
}
async function open(options = {}) {
  const page = await (await browser.newContext({ viewport: { width: 390, height: 700 }, ...options })).newPage();
  page.on('pageerror', (error) => lines.push(`pageerror ${error}`));
  // what the page prints; not the browser's own line about a handshake that failed, which has the address it was for
  page.on('console', (message) => !message.text().startsWith('WebSocket connection to') && printed.push(message.text()));
  return page;
}

before(async () => {
  if (skip) return;
  mind = spawn(runner[0], [...runner.slice(1), '--face-port', String(FACE_PORT), '--port', '18792', '--key', KEY], { stdio: ['pipe', 'pipe', 'inherit'] });
  readline.createInterface({ input: mind.stdout }).on('line', (line) => lines.push(line));
  await heard(/^ready/, 60000);
  tell('state idle');
  browser = process.env.PET_BROWSER === 'webkit' ? await webkit.launch() : process.env.PET_BROWSER === 'chromium' ? await chromium.launch() : await chromium.launch({ channel: 'chrome' }).catch(() => chromium.launch());
});

after(async () => {
  await browser?.close();
  if (!mind) return;
  mind.stdin.end(); // it stops the module and exits
  await Promise.race([new Promise((resolve) => mind.once('exit', resolve)), sleep(3000)]);
  mind.kill();
});

test('an invitation opened on a phone: who invites, a name, and the pet as a guest sees it', { skip }, async () => {
  const { token, id } = await invite({ tier: 'friend' });
  const page = await open({ hasTouch: true, isMobile: true, deviceScaleFactor: 2 });
  const posted = [];
  page.on('request', (request) => posted.push(request.url()));
  await page.goto(`${ORIGIN}/join#${token}`);
  await page.locator('form').waitFor({ state: 'visible' });
  assert.equal(await page.locator('.who').innerText(), 'Aki');
  assert.match(await page.locator('.what').innerText(), /朋友/);
  await page.waitForFunction((width) => document.getElementById('pet').clientWidth === width, LOOK.cell[0] * Math.min(LOOK.scale, 4)); // its look, not the placeholder
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'nothing wider than the phone');
  assert.ok((await page.locator('button.primary').boundingBox()).height >= 40, 'a button a finger can press');
  await page.screenshot({ path: path.join(here, 'shots', 'join-1-invited.png') }).catch(() => {});

  await page.locator('#name').fill('owner'); // not a name a guest can have
  await page.locator('button.primary').tap();
  await page.locator('.problem').waitFor({ state: 'visible' });
  await page.locator('#name').fill('ann');
  await page.locator('#name').press('Enter');
  await page.waitForFunction(() => window.pet?.ready && window.pet.debug().online && window.pet.debug().status === 'idle', null, { timeout: 8000 });
  const joined = JSON.parse((await heard(/^joined /)).slice(7));
  assert.deepEqual(joined, { who: 'ann', tier: 'friend', invite: id, place: 'guest:ann' });
  assert.equal(new URL(page.url()).pathname + new URL(page.url()).hash, '/', 'the invitation has left the address');
  assert.ok(posted.every((url) => !url.includes(token)), 'the invitation was never part of an address that was requested');
  const key = await page.evaluate(() => JSON.parse(localStorage.getItem('pet.settings')).key);
  secrets.push(key);
  assert.match(key, /^g1\./);

  // a guest's face: the Mindform is at no place (no face of the owner's has come), and is here all the same
  let d = await page.evaluate(() => window.pet.debug());
  assert.deepEqual([d.guest, d.away, d.presence.here, d.skin.name, d.shown.name], ['ann', false, null, LOOK.name, 'idle']);
  tell('say 你好，ann');
  await page.waitForFunction(() => !document.getElementById('bubble').hidden);
  assert.equal(await page.locator('#bubble .lines').innerText(), '你好，ann');
  const box = await page.locator('#pet').boundingBox();
  await page.tap('#pet', { position: { x: box.width / 2, y: box.height * 0.9 } }); // a tap on the body: the line to type in
  await page.locator('#ask input').fill('我是 ann');
  await page.locator('#ask input').press('Enter');
  assert.deepEqual(JSON.parse((await heard(/^text /)).slice(5)), { text: '我是 ann', place: 'guest:ann', who: 'ann', tier: 'friend' });
  await page.screenshot({ path: path.join(here, 'shots', 'join-2-guest.png') }).catch(() => {});

  // the page again, later: the key is kept, the face is a guest's still
  await page.reload();
  await page.waitForFunction(() => window.pet?.ready && window.pet.debug().online && window.pet.debug().guest === 'ann', null, { timeout: 8000 });

  // on a desk, the menu: nothing to send it away with, no letters (they are the owner's)
  const desk = await open();
  await desk.addInitScript((settings) => localStorage.setItem('pet.settings', settings), await page.evaluate(() => localStorage.getItem('pet.settings')));
  await desk.goto(`${ORIGIN}/`);
  await desk.waitForFunction(() => window.pet?.ready && window.pet.debug().online && window.pet.debug().status === 'idle', null, { timeout: 8000 });
  await desk.locator('#pet').click({ button: 'right' });
  await desk.locator('#menu').waitFor({ state: 'visible' });
  const offered = await desk.evaluate(() => [...document.querySelectorAll('#menu button')].filter((b) => !b.hidden).map((b) => b.dataset.do));
  assert.deepEqual(offered, ['settings', 'history', 'reconnect']);
  await desk.close();

  // the Mindform takes the key back: the face is disconnected, and cannot come back
  tell('emit guests {"revoke": "ann"}');
  await heard(/^guests .*"revoked"/);
  await page.waitForFunction(() => !window.pet.debug().online, null, { timeout: 8000 });
  await sleep(1500);
  assert.equal(await page.evaluate(() => window.pet.debug().online), false);
  assert.deepEqual(lines.filter((line) => line.startsWith('pageerror')), []);
});

test('an invitation that invites no one says why; one with a name fixes it', { skip }, async () => {
  const used = await invite({});
  const first = await open();
  await first.goto(`${ORIGIN}/join#${used.token}`);
  await first.locator('form').waitFor({ state: 'visible' });
  assert.match(await first.locator('.what').innerText(), /相识/);
  await first.locator('#name').fill('bob');
  await first.locator('button.primary').click();
  await first.waitForFunction(() => window.pet?.ready && window.pet.debug().guest === 'bob', null, { timeout: 8000 });

  const page = await open();
  await page.goto(`${ORIGIN}/join#${used.token}`); // one use
  await page.waitForFunction(() => /用完/.test(document.querySelector('.what').textContent));
  assert.equal(await page.locator('form').isVisible(), false);
  await page.goto(`${ORIGIN}/join`); // no invitation in the address
  await page.waitForFunction(() => /完整链接/.test(document.querySelector('.what').textContent));
  await page.goto(`${ORIGIN}/join#v1.abcdefghijkl.AAAAAAAAAAAAAAAAAAAA`);
  await page.reload(); // a change of `#` alone loads nothing
  await page.waitForFunction(() => /不是这里的邀请/.test(document.querySelector('.what').textContent));

  const named = await invite({ name: 'cy', tier: 'friend' });
  await page.goto(`${ORIGIN}/join#${named.token}`);
  await page.reload();
  await page.locator('form').waitFor({ state: 'visible' });
  assert.deepEqual(await page.evaluate(() => [document.getElementById('name').value, document.getElementById('name').readOnly]), ['cy', true]);
  await page.locator('button.primary').click();
  await page.waitForFunction(() => window.pet?.ready && window.pet.debug().guest === 'cy', null, { timeout: 8000 });

  // a name that is taken: say so, and the invitation is still good
  const again = await invite({ tier: 'friend' });
  await page.goto(`${ORIGIN}/join#${again.token}`);
  await page.reload();
  await page.locator('form').waitFor({ state: 'visible' });
  await page.locator('#name').fill('Bob');
  await page.locator('button.primary').click();
  await page.waitForFunction(() => /已经有人用了/.test(document.querySelector('.problem').textContent));
  await page.locator('#name').fill('dee');
  await page.locator('button.primary').click();
  await page.waitForFunction(() => window.pet?.ready && window.pet.debug().guest === 'dee', null, { timeout: 8000 });
  assert.deepEqual(lines.filter((line) => line.startsWith('pageerror')), []);
});

test('no page printed an invitation or a key', { skip }, () => {
  assert.ok(secrets.length >= 4);
  for (const secret of secrets) for (const text of printed) assert.ok(!text.includes(secret), text.replaceAll(secret, "<SECRET>"));
});
