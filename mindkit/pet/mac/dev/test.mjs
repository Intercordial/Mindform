// The pet's page, driven in a headless browser against the fake pet module.   npm test
//
//   PET_BROWSER=chrome|chromium|webkit   which browser (default: the installed Chrome, else Playwright's Chromium)
//   PET_SHOTS=0                          do not write screenshots to dev/shots
//
// The last test loads the page with the real `window.__TAURI__` (Tauri's own script, taken from the cargo
// registry) on top of a fake `__TAURI_INTERNALS__`, and checks what the page asks of the window.

import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium, webkit } from 'playwright-core';
import { FakePet, loadSkin } from './fakepet.mjs';
import { serve, LETTER } from './server.mjs';
import { BODY_PIXEL, COLORS } from './make-skin.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const shots = path.join(here, 'shots');
const KEY = 'k3y+with/odd&chars='; // must be percent-encoded on the way
const SKIN = loadSkin(path.join(here, 'skin'));
const ALT = loadSkin(path.join(here, 'skin-alt'));
const VIEW = { viewport: { width: 420, height: 560 }, deviceScaleFactor: 2 };

let browser, server, origin, pet, petPort, context, page;
const problems = []; // page errors and console errors, of every page
const everything = []; // every console message, to check that the key is never printed

async function launch() {
  const want = process.env.PET_BROWSER || 'chrome';
  if (want === 'webkit') return webkit.launch();
  if (want === 'chromium') return chromium.launch();
  try {
    return await chromium.launch({ channel: 'chrome' });
  } catch {
    return chromium.launch();
  }
}

async function open(query, options = VIEW, prepare = null) {
  const ctx = await browser.newContext(options);
  const pg = await ctx.newPage();
  pg.on('console', (message) => {
    everything.push(message.text());
    if (message.type() === 'error' && !/Failed to load resource|WebSocket connection|ERR_CONNECTION_REFUSED/.test(message.text())) problems.push(message.text());
  });
  pg.on('pageerror', (error) => problems.push(String(error)));
  if (prepare) await prepare(pg);
  await pg.goto(`${origin}/${query}`);
  await pg.waitForFunction(() => window.pet?.ready);
  return [ctx, pg];
}

const address = () => `?url=${encodeURIComponent(`ws://127.0.0.1:${petPort}/`)}&key=${encodeURIComponent(KEY)}`;
const debug = (pg = page) => pg.evaluate(() => window.pet.debug());
const shown = async (pg = page) => (await debug(pg)).shown;
const until = (fn, arg, pg = page, timeout = 6000) => pg.waitForFunction(fn, arg, { timeout, polling: 30 });
const shows = (name, pg = page, timeout = 6000) => until((n) => window.pet.debug().shown?.name === n, name, pg, timeout);
/** Connected, with the Mindform's state and the test skin both arrived. */
const settled = (pg = page, timeout = 6000) =>
  until(() => { const d = window.pet.debug(); return d.online && d.status === 'idle' && d.skin.name === 'Test' && d.shown?.name === 'idle'; }, null, pg, timeout);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const shot = async (name, pg = page) => process.env.PET_SHOTS !== '0' && pg.screenshot({ path: path.join(shots, `${name}.png`) });

/** The colour on the canvas at one pixel of the skin's cell. */
function pixel([ix, iy], pg = page) {
  return pg.evaluate(([x, y]) => {
    const canvas = document.getElementById('pet');
    const k = canvas.width / window.pet.debug().skin.cell[0];
    return Array.from(canvas.getContext('2d').getImageData(Math.floor((x + 0.5) * k), Math.floor((y + 0.5) * k), 1, 1).data.slice(0, 3));
  }, [ix, iy]);
}

/** A spot on the pet's body, outside its head: a click there opens the line to type in. */
const at16 = (pg) => at(16, 24, pg);

/** Where a pixel of the skin's cell is on the page. */
async function at(ix, iy, pg = page) {
  const box = await pg.locator('#pet').boundingBox();
  const { scale } = (await debug(pg)).skin;
  return { x: box.x + (ix + 0.5) * scale, y: box.y + (iy + 0.5) * scale };
}

/** The next signal the fake module receives on a port. */
function next(port, timeout = 4000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`no ${port} signal within ${timeout} ms`)), timeout);
    const hear = (item) => {
      if (item.port !== port) return;
      clearTimeout(timer);
      pet.off('signal', hear);
      resolve(item);
    };
    pet.on('signal', hear);
  });
}

async function rub(pg, from, milliseconds) {
  await pg.mouse.move(from.x, from.y);
  await pg.mouse.down();
  for (let i = 0; i * 50 < milliseconds; i++) {
    await pg.mouse.move(from.x + (i % 2 ? 12 : -12), from.y + (i % 3) - 1);
    await sleep(50);
  }
}

before(async () => {
  fs.mkdirSync(shots, { recursive: true });
  pet = new FakePet({ key: KEY, name: 'Aki', skin: SKIN });
  petPort = await pet.listen(0);
  server = await serve();
  origin = `http://127.0.0.1:${server.address().port}`;
  browser = await launch();
  [context, page] = await open(address());
});

after(async () => {
  await browser?.close();
  await pet?.close();
  server?.close();
});

test('connects, subscribes and draws the skin, sharp', async () => {
  await settled();
  const d = await debug();
  assert.equal(d.online, true);
  assert.equal(d.name, 'Aki');
  assert.equal(d.skin.name, 'Test');
  assert.equal(pet.faces, 1);
  assert.equal([...pet.conns][0].peer.id, 'pet-face');
  assert.deepEqual([...[...pet.conns][0].peer.inputs].sort(), ['express', 'letters', 'presence', 'say', 'skin', 'state']);
  assert.deepEqual([...[...pet.conns][0].mine.values()].sort(), ['call', 'read', 'send_off', 'text', 'touch'], 'the module holds subscriptions to read, text, touch, call and send_off');
  assert.equal(d.place, 'browser', 'in a browser the place is `browser`');
  assert.equal([...pet.conns][0].place, 'browser', 'said in the hello');
  assert.deepEqual([d.away, d.presence], [false, { here: 'browser', name: 'Aki' }], 'the first place to come: the Mindform is here');
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.idle);
  const canvas = await page.evaluate(() => {
    const c = document.getElementById('pet');
    const data = c.getContext('2d').getImageData(0, 0, c.width, c.height).data;
    const colours = new Set();
    for (let i = 0; i < data.length; i += 4) colours.add(`${data[i]},${data[i + 1]},${data[i + 2]},${data[i + 3]}`);
    return { css: [c.clientWidth, c.clientHeight], backing: [c.width, c.height], colours: colours.size, title: c.title };
  });
  assert.deepEqual(canvas.css, [128, 128], 'cell × scale');
  assert.deepEqual(canvas.backing, [256, 256], 'one backing pixel per device pixel');
  assert.ok(canvas.colours <= 8, `nearest-neighbour scaling mixes no colours (found ${canvas.colours})`);
  assert.match(canvas.title, /Aki/);
  await shot('01-idle');
});

test('the animation runs, and follows the state', async () => {
  const frames = new Set();
  for (let i = 0; i < 12; i++) {
    frames.add((await shown()).frame);
    await sleep(100);
  }
  assert.ok(frames.size >= 3, `idle moved through ${frames.size} frames`);
  for (const status of ['awake', 'dreaming', 'birth']) {
    pet.setState(status);
    await shows(status);
    assert.deepEqual(await pixel(BODY_PIXEL), COLORS[status]);
  }
  pet.setState('thinking'); // a state this face has never heard of
  await shows('idle');
  assert.equal((await debug()).status, 'thinking');
  pet.setState('idle');
  await until(() => window.pet.debug().status === 'idle');
});

test('say: a bubble with the text as text, and the talk reaction for a moment', async () => {
  pet.say('你好呀！');
  await shows('talk');
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.talk);
  assert.equal(await page.locator('#bubble').isVisible(), true);
  assert.equal(await page.locator('#bubble .lines').innerText(), '你好呀！');
  await shot('02-bubble');
  await shows('idle', page, 4000); // talk ends by itself

  const markup = '<img src=x onerror="window.hacked=1"><b>粗体</b> **markdown** `code`';
  pet.say(markup);
  await until((text) => document.querySelector('#bubble .lines').textContent.includes(text), markup);
  assert.equal(await page.locator('#bubble .lines *:not(p)').count(), 0, 'no element was made from the text');
  assert.equal(await page.evaluate(() => window.hacked), undefined);
  assert.equal(await page.locator('#bubble .lines p').count(), 2, 'a second line joins the bubble that is up');

  // the bubble points at the skin's bubble point
  const tail = await page.locator('#bubble .tail').boundingBox();
  const anchor = await at(15.5, 6.5); // bubble: [16, 7]
  assert.ok(Math.abs(tail.x + tail.width / 2 - anchor.x) <= 2, 'the tail is over the bubble point');
  assert.ok(tail.y + tail.height <= anchor.y + 1 && tail.y + tail.height >= anchor.y - 16, 'and just above it');

  await page.locator('#bubble .box').hover();
  await page.locator('#bubble .close').click();
  assert.equal(await page.locator('#bubble').isHidden(), true);
});

test('a long speech stays in a bubble of bounded height and scrolls; a short one fades by itself', async () => {
  const long = Array.from({ length: 30 }, (_, i) => `第 ${i + 1} 行：这是一段比较长的话，用来看看换行和滚动。`).join('\n');
  pet.say(long);
  await until(() => !document.getElementById('bubble').hidden);
  const m = await page.evaluate(() => {
    const lines = document.querySelector('#bubble .lines');
    const box = document.querySelector('#bubble .box').getBoundingClientRect();
    const win = document.getElementById('win').getBoundingClientRect();
    return { scrolls: lines.scrollHeight > lines.clientHeight + 50, inside: box.top >= win.top && box.left >= win.left && box.right <= win.right, top: lines.scrollTop };
  });
  assert.ok(m.scrolls, 'the text is longer than the bubble and scrolls');
  assert.ok(m.inside, 'the bubble stays inside the window');
  assert.equal(m.top, 0, 'it starts at the beginning of the speech');
  await shot('03-long');
  await page.locator('#bubble .box').hover();
  await page.locator('#bubble .close').click();
  await page.mouse.move(5, 5);

  pet.say('嗯。');
  await until(() => !document.getElementById('bubble').hidden);
  await sleep(2500);
  assert.equal(await page.locator('#bubble').isVisible(), true, 'still up after 2.5 s');
  await until(() => document.getElementById('bubble').hidden, null, page, 4000);
});

test('express: the expression replaces the state for its seconds, then the state returns', async () => {
  pet.express('happy');
  await shows('happy');
  assert.equal((await shown()).layer, 'expression');
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.happy);
  const began = Date.now();
  await shows('idle', page, 5000);
  const lasted = (Date.now() - began) / 1000;
  assert.ok(lasted > 2.3 && lasted < 3.8, `happy showed for its 3 seconds (${lasted.toFixed(1)})`);

  pet.express('surprised'); // loop: false, 3 frames at 6 fps, 2 seconds
  await shows('surprised');
  await sleep(1000);
  assert.deepEqual(await shown(), { layer: 'expression', name: 'surprised', frame: 2 }, 'it stays on its last frame');
  pet.express('none');
  await shows('idle', page, 1000);

  pet.express('no-such-face');
  await sleep(200);
  assert.equal((await shown()).name, 'idle');
});

test('petting: the reaction plays at once and one touch is sent when the gesture ends', async () => {
  const before = pet.received.length;
  const head = await at(16, 12);
  const began = Date.now();
  await rub(page, head, 1200);
  const playing = await shown();
  assert.deepEqual([playing.layer, playing.name], ['reaction', 'petted']);
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.petted);
  await shot('04-petted');
  assert.equal(pet.received.length, before, 'nothing is sent while the hand is still rubbing');
  const heard = next('touch');
  await page.mouse.up();
  const elapsed = (Date.now() - began) / 1000;
  const touch = await heard;
  assert.equal(touch.type, 'application/json');
  assert.deepEqual(Object.keys(touch.data).sort(), ['kind', 'seconds']);
  assert.equal(touch.data.kind, 'pet');
  assert.ok(Math.abs(touch.data.seconds - elapsed) < 0.5, `seconds ${touch.data.seconds} is about the ${elapsed.toFixed(2)} s the rub took`);
  assert.equal(touch.data.seconds, Math.round(touch.data.seconds * 10) / 10, 'one decimal');
  await shows('idle');
  await sleep(300);
  assert.equal(pet.received.length, before + 1, 'exactly one touch');
  assert.equal(await page.locator('#ask').isHidden(), true, 'a rub is not a click');
});

test('petting ends after a pause without movement, even with the button held; the variant for the state is used', async () => {
  pet.setState('dreaming');
  await shows('dreaming');
  const before = pet.received.length;
  const heard = next('touch');
  await rub(page, await at(16, 12), 600);
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS['petted@dreaming']);
  const touch = await heard; // the hand rests: 0.8 s later the gesture is over
  assert.ok(touch.data.seconds >= 0.4 && touch.data.seconds <= 1.0, `seconds ${touch.data.seconds} leaves out the pause`);
  await shows('dreaming');
  await page.mouse.up();
  await sleep(300);
  assert.equal(pet.received.length, before + 1, 'releasing after the pause sends nothing more');
  pet.setState('idle');
  await shows('idle');
});

test('a click opens the line to type in; Enter sends it, Escape closes it, a composing Enter does not send', async () => {
  const body = await at(16, 24); // outside the touch rectangle
  await page.mouse.click(body.x, body.y);
  const input = page.locator('#ask input');
  await input.waitFor({ state: 'visible' });
  assert.equal(await input.evaluate((el) => el === document.activeElement), true, 'it has the keyboard');
  await shot('05-ask');

  const before = pet.received.length;
  await input.fill('ni hao');
  // the Enter that confirms an input-method composition: once as other browsers report it, once as WebKit does
  await input.evaluate((el) => el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', isComposing: true, bubbles: true, cancelable: true })));
  await input.evaluate((el) => el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 229, bubbles: true, cancelable: true })));
  await sleep(200);
  assert.equal(pet.received.length, before, 'nothing sent');
  assert.equal(await input.isVisible(), true);

  await input.fill('  你好，Aki  ');
  const heard = next('text');
  await input.press('Enter');
  const text = await heard;
  assert.equal(text.type, 'text/plain');
  assert.equal(text.data, '你好，Aki');
  await input.waitFor({ state: 'hidden' });

  await page.mouse.click(body.x, body.y);
  await input.waitFor({ state: 'visible' });
  assert.equal(await input.inputValue(), '');
  await input.press('Escape');
  await input.waitFor({ state: 'hidden' });

  const head = await at(16, 12); // a click on the head, without rubbing, is a click too
  await page.mouse.click(head.x, head.y);
  await input.waitFor({ state: 'visible' });
  await page.mouse.click(head.x, head.y);
  await input.waitFor({ state: 'hidden' });
  assert.equal(pet.received.length, before + 1);
});

test('pressing outside the head and moving drags the window', async () => {
  const before = pet.received.length;
  const start = await page.locator('#win').boundingBox();
  const body = await at(16, 26);
  await page.mouse.move(body.x, body.y);
  await page.mouse.down();
  await page.mouse.move(body.x + 30, body.y - 20, { steps: 5 });
  await page.mouse.move(body.x + 60, body.y - 40, { steps: 5 });
  await page.mouse.up();
  const end = await page.locator('#win').boundingBox();
  assert.ok(Math.abs(end.x - start.x - 60) <= 6 && Math.abs(end.y - start.y + 40) <= 6, `moved by ${end.x - start.x}, ${end.y - start.y}`);
  await sleep(200);
  assert.equal(pet.received.length, before, 'no touch');
  assert.equal(await page.locator('#ask').isHidden(), true, 'no click');
  assert.equal((await shown()).name, 'idle', 'no petting');
});

test('the menu, the conversation record, the settings', async () => {
  const body = await at(16, 24);
  await page.mouse.click(body.x, body.y, { button: 'right' });
  const menu = page.locator('#menu');
  await menu.waitFor({ state: 'visible' });
  assert.match(await menu.locator('.head').innerText(), /Aki.*空闲/);
  assert.deepEqual(await menu.locator('button:visible').allInnerTexts(), ['设置…', '对话记录', '信件', '重新连接', '送走'], 'no "quit" in a browser; where it is, 送走');
  await shot('06-menu');

  await menu.getByText('对话记录').click();
  const history = page.locator('#history');
  await history.waitFor({ state: 'visible' });
  const rows = await history.locator('li p').allInnerTexts();
  assert.ok(rows.includes('你好呀！') && rows.includes('你好，Aki') && rows.includes('嗯。'), 'what was said and what was typed');
  const who = (said) => history.locator('li', { has: page.locator('p', { hasText: new RegExp(`^${said}$`) }) }).first().locator('div b').innerText();
  assert.equal(await who('你好呀！'), 'Aki', "the Mindform's name");
  assert.equal(await who('你好，Aki'), '我');
  assert.equal(await history.locator('li p *').count(), 0, 'what was said is text, not markup');
  await shot('07-history');
  await history.locator('[data-do=close]').click();

  await page.mouse.click(body.x, body.y, { button: 'right' });
  await menu.getByText('设置…').click();
  const settings = page.locator('#settings');
  await settings.waitFor({ state: 'visible' });
  assert.equal(await settings.locator('[name=url]').inputValue(), `ws://127.0.0.1:${petPort}/`);
  assert.equal(await settings.locator('[name=key]').getAttribute('type'), 'password');
  assert.match(await settings.locator('.state').innerText(), /已连接 Aki/);
  assert.equal(await settings.locator('.app-only:visible').count(), 0, 'what only the app can do is not offered in a browser');
  assert.deepEqual([await settings.locator('[name=place]').inputValue(), await settings.locator('[name=place]').getAttribute('placeholder')], ['', 'browser'], 'the place: none set, the default shown');
  await shot('08-settings');
  await settings.locator('[data-do=cancel]').click();
  assert.equal(await settings.isHidden(), true);
});

test('one place at a time: elsewhere nothing is drawn, the page says where it is and calls it; it comes with what it was saying', async () => {
  const [ctx, pg] = await open(`${address()}&place=phone`);
  await until(() => window.pet.debug().presence !== null, null, pg);
  let d = await debug(pg);
  assert.deepEqual([d.place, d.away, d.presence], ['phone', true, { here: 'browser', name: 'Aki' }]);
  assert.deepEqual(pet.places, ['browser', 'phone']);
  const at = (place) => [...pet.conns].find((conn) => conn.place === place);
  await sleep(200);
  assert.deepEqual([...at('phone').theirs.values()].sort(), ['presence', 'skin'], 'elsewhere the face is offered presence and the look alone');
  assert.equal(d.letters.count, 0);
  await until(() => getComputedStyle(document.getElementById('pet')).opacity === '0', null, pg);
  const away = pg.locator('#away');
  await away.waitFor({ state: 'visible' });
  assert.equal(await away.locator('.where').innerText(), 'Aki 在 browser');
  assert.match(await pg.title(), /Aki 在 browser/);
  await shot('14-elsewhere', pg);

  // the owner calls it over; the module passes it on, and only the Mindform decides
  const called = next('call');
  await away.getByText('呼唤').click();
  assert.deepEqual((await called).data, {});
  assert.equal(await away.locator('[data-do=call]').isDisabled(), true, 'not again at once');
  assert.equal(await away.locator('[data-do=call]').innerText(), '呼唤中…');
  assert.equal((await debug(pg)).calling, 'calling');

  // it goes to the phone: the first page fades, the phone's draws it, with what it was saying and its expression
  pet.say('我到手机上来了');
  pet.express('happy');
  pet.go('phone');
  await until(() => { const d = window.pet.debug(); return !d.away && d.online && d.status === 'idle' && d.skin.name === 'Test'; }, null, pg);
  await until(() => !document.getElementById('bubble').hidden, null, pg);
  assert.equal(await pg.locator('#bubble .lines').innerText(), '我到手机上来了');
  await shows('happy', pg);
  assert.equal(await away.isHidden(), true);
  await until(() => getComputedStyle(document.getElementById('pet')).opacity === '1', null, pg);
  await until(() => window.pet.debug().away, null, page);
  assert.equal(await page.locator('#away .where').innerText(), 'Aki 在 phone');
  assert.equal(await page.locator('#bubble').isHidden(), true, 'what is said goes with it');
  assert.deepEqual([...at('browser').theirs.values()].sort(), ['presence', 'skin']);
  assert.equal((await debug(pg)).calling, 'idle', 'the call is answered');
  await shot('15-came-to-the-phone', pg);

  // typed to where it is
  const body = await at16(pg);
  await pg.mouse.click(body.x, body.y);
  await pg.locator('#ask input').fill('从手机说');
  const heard = next('text');
  await pg.locator('#ask input').press('Enter');
  assert.equal((await heard).data, '从手机说');

  // and back; the phone renames itself in its settings, and reconnects as that place
  pet.go('browser');
  await until(() => !window.pet.debug().away, null, page);
  await settled(page);
  await until(() => window.pet.debug().away, null, pg);
  await away.locator('[data-do=settings]').click();
  await pg.locator('#settings [name=place]').fill('a b');
  assert.equal(await pg.locator('#settings [name=place]').evaluate((el) => el.validity.valid), false, 'not the name of a place');
  await pg.locator('#settings [name=place]').fill('tablet');
  await pg.locator('#settings button[type=submit]').click();
  await until(() => window.pet.debug().place === 'tablet' && window.pet.debug().online, null, pg);
  for (let i = 0; i < 100 && pet.places.join() !== 'browser,tablet'; i++) await sleep(50);
  assert.deepEqual(pet.places, ['browser', 'tablet']);
  assert.equal(await pg.locator('#away .where').innerText(), 'Aki 在 browser');
  await ctx.close();
});

/** The test skin with the states of presence: away, arrive and leave, made of its own pictures. */
function presentSkin() {
  const skin = structuredClone(SKIN);
  skin.manifest.name = 'Present';
  skin.manifest.note = [8, 4];
  Object.assign(skin.manifest.states, {
    away: { file: 'offline.png', frames: skin.manifest.states.offline.frames ?? 1 },
    arrive: { file: 'birth.png', frames: skin.manifest.states.birth.frames ?? 1, fps: 4, loop: false },
    leave: { file: 'birth.png', frames: skin.manifest.states.birth.frames ?? 1, fps: 4, loop: false },
  });
  skin.hash = `${skin.hash.slice(0, 50)}presence`;
  return skin;
}

test('where it is not: its away look and a note, arrive and leave, 呼唤 with feedback, and 送走', async () => {
  pet.setSkin(presentSkin());
  await until(() => window.pet.debug().skin?.name === 'Present');
  const [ctx, pg] = await open(`${address()}&place=phone&callwait=1500`);
  await until(() => window.pet.debug().away && window.pet.debug().skin?.name === 'Present', null, pg);
  let d = await debug(pg);
  assert.equal(d.shown.name, 'away', 'the skin has away: it is drawn where the Mindform is not');
  assert.equal(d.gone, false);
  assert.equal(d.note, '在 browser 那边');
  assert.equal(await pg.locator('#away .where').isHidden(), true, 'the line at the bottom keeps the settings alone');
  assert.equal(await pg.locator('#away [data-do=settings]').isVisible(), true);
  const note = pg.locator('#note');
  const box = await note.boundingBox();
  const petBox = await pg.locator('#pet').boundingBox();
  assert.ok(Math.abs(box.x + box.width / 2 - (petBox.x + 8 * d.skin.scale)) < 2, 'the note is pinned at the skin\'s note point');
  assert.ok(Math.abs(box.y + box.height + 4 - (petBox.y + 4 * d.skin.scale)) < 2, 'its bottom just above the point');
  await shot('16-away-look', pg);

  // a click on the figure opens nothing: there is no one there to talk to
  const figure = await at(16, 24, pg);
  await pg.mouse.click(figure.x, figure.y);
  assert.equal(await pg.locator('#ask').isHidden(), true);
  await pg.mouse.click(figure.x, figure.y, { button: 'right' });
  await pg.locator('#menu').waitFor({ state: 'visible' });
  assert.deepEqual(await pg.locator('#menu button:visible').allInnerTexts(), ['呼唤', '设置…', '对话记录', '重新连接'], 'elsewhere: call it, not send it away');
  await pg.keyboard.press('Escape');

  // 呼唤: once, the button says so, an echo spreads; no answer within the wait: 她没有回应, then 呼唤 again
  const calls = () => pet.received.filter((item) => item.port === 'call').length;
  const before = calls();
  await note.getByText('呼唤').click();
  await until(() => window.pet.debug().calling === 'calling', null, pg);
  assert.equal(await note.locator('button').innerText(), '呼唤中…');
  assert.equal(await note.locator('button').isDisabled(), true);
  assert.equal(await pg.locator('#echo').evaluate((el) => !el.hidden && getComputedStyle(el, '::before').animationName), 'echo', 'rings spread from the figure');
  await pg.evaluate(() => document.querySelector('#note button').click()); // even if it could be clicked
  await sleep(200);
  assert.equal(calls(), before + 1, 'calling again while calling sends nothing');
  await shot('17-calling', pg);
  await until(() => window.pet.debug().calling === 'unanswered', null, pg, 4000);
  assert.equal(await note.locator('button').innerText(), '她没有回应');
  assert.equal(await pg.locator('#echo').evaluate((el) => el.hidden), true);
  await until(() => window.pet.debug().calling === 'idle', null, pg, 8000);
  assert.equal(await note.locator('button').innerText(), '呼唤');

  // called again, and it comes: arrive plays once, then its state; the call is answered
  await note.getByText('呼唤').click();
  await until(() => window.pet.debug().calling === 'calling', null, pg);
  pet.go('phone');
  await until(() => window.pet.debug().shown?.layer === 'passage' && window.pet.debug().shown?.name === 'arrive', null, pg);
  assert.equal((await debug(pg)).calling, 'idle');
  await until(() => !window.pet.debug().away && window.pet.debug().shown?.layer === 'state' && window.pet.debug().status === 'idle', null, pg);
  assert.equal(await note.isHidden(), true);
  // and the page it left plays leave, then shows its chair
  await until(() => window.pet.debug().away, null, page);
  await until(() => window.pet.debug().shown?.name === 'away', null, page);
  assert.equal((await debug(page)).note, '在 phone 那边');

  // 送走, from the menu where it is: it leaves, and is nowhere; the phone's first face does not bring it back
  await pg.mouse.click(figure.x, figure.y, { button: 'right' });
  await pg.locator('#menu').waitFor({ state: 'visible' });
  const sent = next('send_off');
  await pg.locator('#menu').getByText('送走').click();
  assert.deepEqual((await sent).data, {});
  await until(() => window.pet.debug().shown?.name === 'leave', null, pg);
  await until(() => window.pet.debug().shown?.name === 'away', null, pg);
  assert.equal((await debug(pg)).note, '不在');
  assert.equal((await debug(page)).note, '不在');
  await ctx.close();
  const [again, pg2] = await open(`${address()}&place=phone`);
  await until(() => window.pet.debug().presence !== null && window.pet.debug().skin?.name === 'Present', null, pg2);
  await sleep(300);
  assert.equal((await debug(pg2)).away, true, 'not brought back to where it was sent away from');
  await again.close();
  pet.go('browser');
  await settled(page).catch(() => {});
  pet.setSkin(SKIN);
  await settled(page);
});

test('the record: kept across a restart, the newest 200, follows new words, cleared only on a second click', async () => {
  const [ctx, pg] = await open(address());
  await settled(pg);
  const history = pg.locator('#history');
  const openRecord = async () => {
    const body = await at(16, 24, pg);
    await pg.mouse.click(body.x, body.y, { button: 'right' });
    await pg.locator('#menu').getByText('对话记录').click();
    await history.waitFor({ state: 'visible' });
  };
  // a fresh app (its own storage): nothing yet, and nothing to clear
  await openRecord();
  assert.equal(await history.locator('.empty').isVisible(), true);
  assert.equal(await history.locator('[data-do=clear]').isVisible(), false);
  await history.locator('[data-do=close]').click();

  // a long past (with an entry from before names were kept, and broken ones), then a restart
  await pg.evaluate(() => {
    const items = Array.from({ length: 230 }, (_, i) => ({ who: i % 2 ? 'me' : 'pet', text: `第${i}句`, time: Date.now() - (230 - i) * 60000, ...(i % 2 || i === 228 ? {} : { name: 'Aki' }) }));
    localStorage.setItem('pet.history', JSON.stringify([{ who: 'pet' }, { who: 'pet', text: '没有时间' }, ...items]));
  });
  await pg.reload();
  await pg.waitForFunction(() => window.pet?.ready);
  await settled(pg);
  await openRecord();
  let rows = await history.locator('li p').allInnerTexts();
  assert.equal(rows.length, 200, 'the newest 200');
  assert.deepEqual([rows[0], rows.at(-1)], ['第30句', '第229句']);
  const last = history.locator('li').nth(198);
  assert.equal(await last.locator('div b').innerText(), 'Aki', "an entry without a name: the Mindform's name now");
  assert.match(await last.locator('time').innerText(), /\d{1,2}:\d{2}/);
  const list = history.locator('ol');
  assert.ok(await list.evaluate((el) => el.scrollHeight > el.clientHeight && el.scrollTop + el.clientHeight >= el.scrollHeight - 2), 'opens at the newest');
  await shot('07b-record', pg);

  // new words while it is open: added at the end, kept to 200
  pet.say('新的一句');
  await until(() => [...document.querySelectorAll('#history li p')].at(-1)?.textContent === '新的一句', null, pg);
  rows = await history.locator('li p').allInnerTexts();
  assert.equal(rows.length, 200);
  assert.ok(await list.evaluate((el) => el.scrollTop + el.clientHeight >= el.scrollHeight - 2), 'still at the newest');
  assert.equal(JSON.parse(await pg.evaluate(() => localStorage.getItem('pet.history'))).at(-1).name, 'Aki');

  // clearing: the first click asks, and the question goes away by itself
  const clear = history.locator('[data-do=clear]');
  await clear.click();
  assert.equal(await clear.innerText(), '确定清空？');
  assert.equal(await history.locator('li').count(), 200, 'nothing cleared yet');
  await sleep(3300);
  assert.equal(await clear.innerText(), '清空');
  await clear.click();
  await clear.click();
  assert.equal(await history.locator('li').count(), 0);
  assert.equal(await history.locator('.empty').isVisible(), true);
  assert.equal(await clear.isVisible(), false, 'nothing to clear');
  assert.equal(await pg.evaluate(() => localStorage.getItem('pet.history')), null);
  await history.locator('[data-do=close]').click();
  await ctx.close();
});

test('a letter: an envelope by the pet, nothing interrupts; opened, read once, opened again from the list and the record', async () => {
  const envelope = page.locator('#envelope');
  const reader = page.locator('#letter');
  const reads = () => pet.received.filter((item) => item.port === 'read').map((item) => item.data);
  if (await page.locator('#bubble').isVisible()) {
    await page.locator('#bubble .box').hover(); // what the last test said
    await page.locator('#bubble .close').click();
    await page.mouse.move(5, 5);
  }
  assert.equal(await envelope.isHidden(), true, 'no letters, no envelope');
  assert.deepEqual((await debug()).letters, { count: 0, unread: 0, pending: [], reading: null });

  const first = pet.letter({ title: '今天的三件事', body: LETTER });
  await envelope.waitFor({ state: 'visible' });
  assert.equal(await page.locator('#bubble').isHidden(), true, 'no bubble');
  assert.equal(await page.locator('.panel:visible, #menu:visible, #ask:visible').count(), 0, 'nothing opens by itself');
  assert.equal(await envelope.locator('.count').innerText(), '', 'one letter: no number');
  const [box, cell] = [await envelope.boundingBox(), await page.locator('#pet').boundingBox()];
  const win = await page.locator('#win').boundingBox();
  assert.ok(box.x > cell.x && box.x + box.width <= win.x + win.width && Math.abs(box.y + box.height - (cell.y + cell.height - 6)) < 2, 'by the pet, at its feet, in the window');
  await shot('08b-envelope');
  const second = pet.letter({ title: '第二封', body: '短的。' });
  await until(() => document.querySelector('#envelope .count').textContent === '2');

  await envelope.click(); // the oldest unread one
  await reader.waitFor({ state: 'visible' });
  assert.equal(await reader.locator('.title').innerText(), '今天的三件事');
  assert.match(await reader.locator('.meta').innerText(), /^Aki · \d/);
  const body = reader.locator('.body');
  assert.deepEqual(await body.locator('h2, h3').allInnerTexts(), ['备份', '那个仓库']);
  assert.deepEqual(await body.locator('ul li').allInnerTexts(), ['新的对话记录', '两张照片', '一份 notes.md']);
  assert.deepEqual(await body.locator('ol li').count(), 2);
  assert.equal(await body.locator('strong').innerText(), '1.2 GB');
  assert.equal(await body.locator('pre code').innerText(), '- timeout = 10\n+ timeout = 30');
  assert.equal(await body.locator('blockquote').innerText(), '我觉得可以合并，等你说一声。');
  assert.equal(await body.locator('hr').count(), 1);
  assert.equal(await body.locator('b, img, script').count(), 0, 'markup in a letter is text');
  assert.match(await body.innerText(), /<b>不是标记<\/b>，只是文字/);
  assert.ok(await body.evaluate((el) => el.scrollHeight > el.clientHeight + 100 && el.getBoundingClientRect().bottom <= document.getElementById('win').getBoundingClientRect().bottom), 'a long letter scrolls inside the window');
  await shot('08c-letter');
  await until((n) => window.pet.debug().letters.pending.length === 0 && window.pet.debug().letters.unread === n, 1); // the module has it read
  assert.deepEqual(reads(), [{ id: first.id }]);
  assert.equal(await envelope.locator('.count').innerText(), '');

  await reader.locator('[data-do=back]').click(); // the list, the newest first
  const list = page.locator('#letters');
  await list.waitFor({ state: 'visible' });
  assert.deepEqual(await list.locator('li b').allInnerTexts(), ['第二封', '今天的三件事']);
  assert.deepEqual(await list.locator('li button.unread b').allInnerTexts(), ['第二封']);
  await shot('08d-letters');
  await list.getByText('第二封').click();
  await until(() => document.querySelector('#letter .body').textContent === '短的。');
  await envelope.waitFor({ state: 'hidden' });
  await until(() => window.pet.debug().letters.pending.length === 0);
  await reader.locator('[data-do=close]').click();

  // from the menu, and from the record: opening again sends nothing
  const spot = await at(16, 24);
  await page.mouse.click(spot.x, spot.y, { button: 'right' });
  await page.locator('#menu').getByText('信件').click();
  await list.getByText('今天的三件事').click();
  await until(() => window.pet.debug().letters.reading !== null);
  await page.keyboard.press('Escape'); // the letter covers the pet while it is read
  await page.mouse.click(spot.x, spot.y, { button: 'right' });
  await page.locator('#menu').getByText('对话记录').click();
  const record = page.locator('#history');
  await record.waitFor({ state: 'visible' });
  assert.deepEqual(await record.locator('li p.letter').allInnerTexts(), ['信 今天的三件事', '信 第二封'], 'each letter that came is in the record');
  await record.locator('li p.letter', { hasText: '第二封' }).click();
  await until(() => window.pet.debug().letters.reading !== null && document.querySelector('#letter .title').textContent === '第二封');
  assert.equal(await record.isHidden(), true, 'one panel at a time');
  await sleep(300);
  assert.deepEqual(reads(), [{ id: first.id }, { id: second.id }], 'read once each');

  // the same id again: the letter is replaced, unread again, and the reader that shows it follows
  pet.letter({ id: second.id, title: '第二封（改）', body: '改过了。' });
  await until(() => document.querySelector('#letter .title').textContent === '第二封（改）');
  await until(() => window.pet.debug().letters.pending.length === 0 && window.pet.debug().letters.unread === 0);
  assert.equal(reads().length, 3);
  await page.keyboard.press('Escape');
  await reader.waitFor({ state: 'hidden' });
  pet.setLetters([]); // the other tests have none
  await until(() => window.pet.debug().letters.count === 0);
});

test('a letter opened while there is no connection is told when there is one; letters are kept for the next launch', async () => {
  const other = new FakePet({ key: KEY, name: 'Aki', skin: SKIN });
  const port = await other.listen(0);
  const [ctx, pg] = await open(`?url=${encodeURIComponent(`ws://127.0.0.1:${port}/`)}&key=${encodeURIComponent(KEY)}&backoff=300`);
  await settled(pg);
  const letter = other.letter({ title: '出门前', body: '回来再看。' });
  await pg.locator('#envelope').waitFor({ state: 'visible' });

  await other.close();
  await until(() => !window.pet.debug().online, null, pg);
  await pg.locator('#envelope').click();
  await until(() => window.pet.debug().letters.reading !== null, null, pg);
  assert.equal(await pg.locator('#letter .body').innerText(), '回来再看。');
  assert.deepEqual((await debug(pg)).letters.pending, [letter.id], 'remembered');
  assert.equal(await pg.locator('#envelope').isHidden(), true);
  await pg.keyboard.press('Escape');

  await pg.reload(); // the app restarts with no connection: the letter is still there, still waiting to be told
  await pg.waitForFunction(() => window.pet?.ready);
  assert.deepEqual((await debug(pg)).letters, { count: 1, unread: 0, pending: [letter.id], reading: null });
  await other.listen(port);
  await settled(pg, 8000);
  await until(() => window.pet.debug().letters.pending.length === 0, null, pg);
  assert.deepEqual(other.received.filter((item) => item.port === 'read').map((item) => item.data), [{ id: letter.id }]);

  // what is not a list of letters changes nothing; a letter that is not one is left out
  for (const data of [null, 'letters', { letters: 'none' }, { letters: [{ id: 5 }, { id: 'x', title: 't', body: 'b', time: 'now', read: null }] }])
    other.send('letters', { type: 'application/json', data });
  await sleep(300);
  assert.equal((await debug(pg)).letters.count, 0, 'the last one was a list, without a letter in it');
  other.send('letters', { type: 'application/json', data: { letters: [{ id: 'ok', title: '好', body: '好的', time: 1, read: null }, { title: '没有 id' }] } });
  await until(() => window.pet.debug().letters.count === 1 && window.pet.debug().letters.unread === 1, null, pg);
  assert.equal((await debug(pg)).online, true);
  await ctx.close();
  await other.close();
});

test('a new skin replaces the old one live; what it leaves out falls back', async () => {
  pet.setSkin(ALT);
  await until(() => window.pet.debug().skin.name === 'Alt');
  assert.deepEqual(await page.evaluate(() => [document.getElementById('pet').clientWidth, document.getElementById('pet').clientHeight]), [120, 120]);
  assert.deepEqual(await pixel([12, 16]), COLORS.alt);
  pet.setState('awake'); // the skin has no `awake`
  await until(() => window.pet.debug().status === 'awake');
  assert.equal((await shown()).name, 'idle');
  const before = pet.received.length;
  await rub(page, await at(3, 20), 300); // no `touch`: the whole cell is the head
  assert.equal(await page.locator('#pet').getAttribute('data-react'), 'petted', 'no picture for petted: the style sheet wiggles the pet');
  const heard = next('touch');
  await page.mouse.up();
  await heard;
  assert.equal(pet.received.length, before + 1);
  assert.equal(await page.locator('#pet').getAttribute('data-react'), '');
  await shot('09-alt-skin');
  pet.setState('idle');
});

test('a skin or a signal that is malformed changes nothing and breaks nothing', async () => {
  const bad = [
    null,
    'skin',
    { hash: 'a', manifest: { ...SKIN.manifest, format: 2 }, files: SKIN.files },
    { hash: 'b', manifest: { ...SKIN.manifest, cell: [0, 32] }, files: SKIN.files },
    { hash: 'c', manifest: SKIN.manifest, files: { ...SKIN.files, 'idle.png': 'bm90IGEgcG5n' } }, // idle is not an image
    { hash: 'd', manifest: SKIN.manifest, files: {} },
    { hash: 'e', manifest: { ...SKIN.manifest, states: { awake: SKIN.manifest.states.awake } }, files: SKIN.files }, // no idle
  ];
  for (const payload of bad) pet.setSkin(payload);
  pet.send('say', { type: 'text/plain', data: 42 });
  pet.send('say', { type: 'image/png', data: 'AAAA' });
  pet.send('state', { type: 'application/json', data: 'idle' });
  pet.send('state', { type: 'application/json', data: { status: 7 } });
  pet.send('express', { type: 'text/plain', data: { name: 'happy' } });
  pet.raw({ op: 'signal', sub: 'nobody', signal: { type: 'text/plain', data: 'stray' } });
  pet.raw({ op: 'x-future', anything: [1, 2, 3] });
  pet.raw({ op: 'signal' });
  await sleep(500);
  const d = await debug();
  assert.equal(d.skin.name, 'Alt', 'the skin is the one it had');
  assert.equal(d.online, true);
  assert.equal(await page.locator('#bubble').isHidden(), true);

  // a skin with one unreadable animation is used without that animation
  pet.setSkin({ hash: 'f', manifest: SKIN.manifest, files: { ...SKIN.files, 'awake.png': 'bm90IGEgcG5n' } });
  await until(() => window.pet.debug().skin.hash === 'f');
  pet.setState('awake');
  await until(() => window.pet.debug().status === 'awake');
  assert.equal((await shown()).name, 'idle');
  pet.setState('idle');

  pet.setSkin(SKIN);
  await until((hash) => window.pet.debug().skin.hash === hash, SKIN.hash);
  pet.say('还在');
  await until(() => !document.getElementById('bubble').hidden);
  await page.locator('#bubble .box').hover();
  await page.locator('#bubble .close').click();
  await page.mouse.move(5, 5);
});

test('the module says the Mindform is offline: the pet shows it and sends nothing into the void', async () => {
  pet.setState('offline');
  await shows('offline');
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.offline);
  const before = pet.received.length;
  await rub(page, await at(16, 12), 300);
  assert.equal((await shown()).name, 'petted', 'the reaction is local');
  await page.mouse.up();
  const body = await at(16, 26);
  await page.mouse.click(body.x, body.y);
  const input = page.locator('#ask input');
  await input.fill('在吗');
  await input.press('Enter');
  await sleep(300);
  assert.equal(pet.received.length, before, 'neither the touch nor the text was sent');
  assert.equal(await input.inputValue(), '在吗', 'the text is kept');
  assert.match(await page.locator('#ask .note').innerText(), /不在线/);
  await shot('10-mindform-offline');

  pet.setState('idle');
  await shows('idle');
  const heard = next('text');
  await input.press('Enter');
  assert.equal((await heard).data, '在吗');
  await input.waitFor({ state: 'hidden' });
});

test('the server goes away: offline with the skin still there; it comes back: reconnected, with backoff in between', async () => {
  await page.evaluate(() => {
    window.dials = [];
    const Real = window.WebSocket;
    window.WebSocket = class extends Real {
      constructor(...args) {
        super(...args);
        window.dials.push(Date.now());
      }
    };
  });
  const down = Date.now();
  await pet.close();
  await shows('offline');
  const d = await debug();
  assert.equal(d.online, false);
  assert.equal(d.skin.name, 'Test', 'the skin stays');
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.offline);
  assert.match(await page.locator('#pet').getAttribute('title'), /未连接/);
  await shot('11-offline');

  const body = await at(16, 26);
  await page.mouse.click(body.x, body.y);
  const input = page.locator('#ask input');
  await input.fill('听得到吗');
  await input.press('Enter');
  assert.equal(await input.inputValue(), '听得到吗');
  assert.match(await page.locator('#ask .note').innerText(), /还没连上/);
  await input.fill('');
  await input.press('Escape');

  await until(() => window.dials.length >= 3, null, page, 12000);
  const gaps = await page.evaluate((t) => window.dials.map((at, i, all) => at - (i ? all[i - 1] : t)), down);
  // 1 s, then 2 s, then 4 s (a refused connection takes a few milliseconds itself)
  assert.ok(gaps[1] > 1700 && gaps[1] < 2700 && gaps[2] > 3500 && gaps[2] < 5000, `the waits double: ${gaps.join(', ')} ms`);
  assert.ok(gaps[0] > 800 && gaps[0] < 1600, `the first retry comes after 1 s: ${gaps[0]} ms`);

  await pet.listen(petPort);
  await settled(page, 10000);
  assert.equal(pet.faces, 1);
});

test('started while the server is away, the pet appears at once with the skin it kept', async () => {
  await pet.close();
  await page.reload();
  await page.waitForFunction(() => window.pet?.ready);
  const d = await debug();
  assert.equal(d.skin.name, 'Test', 'the kept skin, not the placeholder');
  assert.equal(d.online, false);
  await shows('offline');
  assert.deepEqual(await pixel(BODY_PIXEL), COLORS.offline);
  await pet.listen(petPort);
  await page.evaluate(() => window.dispatchEvent(new Event('online'))); // the network is back: no waiting out the backoff
  await settled(page, 3000);
});

test('a connection that died without a word is noticed; a quiet healthy one is left alone', async () => {
  const others = new Set(pet.conns);
  const [ctx, pg] = await open(`${address()}&quiet=500&probe=500`);
  await settled(pg);
  const conn = [...pet.conns].find((c) => !others.has(c));
  await sleep(2500); // several probes, all answered
  assert.equal((await debug(pg)).online, true);
  assert.ok(pet.conns.has(conn), 'the same connection all along');
  pet.freeze(true);
  await until(() => window.pet.debug().online === false, null, pg, 4000);
  await shows('offline', pg);
  pet.freeze(false);
  await settled(pg);
  await ctx.close();
});

test('a wrong key: the owner is told, the key is fixed in the settings, the settings are kept', async () => {
  const wrong = `?url=${encodeURIComponent(`ws://127.0.0.1:${petPort}/`)}&key=wrong-key-123`;
  const refused = pet.refused;
  const [ctx, pg] = await open(wrong);
  const settings = pg.locator('#settings');
  await settings.waitFor({ state: 'visible', timeout: 8000 }); // opens by itself after three failures
  assert.ok(pet.refused - refused >= 3);
  assert.match(await settings.locator('.state').innerText(), /连不上.*地址和密钥/);
  assert.equal((await debug(pg)).skin.name, '', 'never connected: the placeholder is drawn');
  assert.ok((await pg.evaluate(() => { const c = document.getElementById('pet'); return c.getContext('2d').getImageData(0, 0, c.width, c.height).data.some((v) => v); })), 'and it is not empty');
  await shot('12-wrong-key', pg);
  assert.ok(!(await pg.title()).includes('wrong-key-123'));
  assert.ok(!(await pg.locator('body').innerText()).includes('wrong-key-123'), 'the key is not shown anywhere');

  // an address pasted with ?key=… in it: the key is taken out of the address
  await settings.locator('[name=url]').fill(`127.0.0.1:${petPort}/?key=${encodeURIComponent(KEY)}`);
  await settings.locator('[name=key]').fill('');
  await settings.locator('button[type=submit]').click();
  await until(() => window.pet.debug().skin.name === 'Test' && window.pet.debug().status === 'idle', null, pg);
  const stored = await pg.evaluate(() => JSON.parse(localStorage.getItem('pet.settings')));
  assert.equal(stored.url, `ws://127.0.0.1:${petPort}/`);
  assert.equal(stored.key, KEY);

  await pg.goto(`${origin}/?scale=2`); // no address in the query: the stored one is used
  await pg.waitForFunction(() => window.pet?.ready);
  await shows('idle', pg, 5000);
  assert.deepEqual(await pg.evaluate(() => [document.getElementById('pet').clientWidth, document.getElementById('pet').width]), [64, 128], 'the scale override');
  await ctx.close();
});

test('with no address the settings open', async () => {
  const [ctx, pg] = await open('');
  await pg.locator('#settings').waitFor({ state: 'visible' });
  assert.match(await pg.locator('#settings .state').innerText(), /还没有填地址/);
  await ctx.close();
});

// ------------------------------------------------------------------------------------------ the app's side

/** Tauri's own `window.__TAURI__` script, from the cargo registry (dev/cargo-check.sh or a build fills one). */
function tauriBundle() {
  for (const registry of [path.join(here, '.cache', 'cargo', 'registry', 'src'), path.join(os.homedir(), '.cargo', 'registry', 'src')]) {
    if (!fs.existsSync(registry)) continue;
    for (const index of fs.readdirSync(registry))
      for (const crate of fs.readdirSync(path.join(registry, index)).filter((name) => /^tauri-2\.\d+\.\d+$/.test(name)).sort().reverse()) {
        const file = path.join(registry, index, crate, 'scripts', 'bundle.global.js');
        if (fs.existsSync(file)) return file;
      }
  }
  return null;
}

/** Stands in for what Tauri puts under its script: records every command, answers the ones that return something. */
function fakeInternals() {
  const monitor = { name: 'm', scaleFactor: 2, position: { x: 0, y: 0 }, size: { width: 2880, height: 1800 }, workArea: { position: { x: 0, y: 50 }, size: { width: 2880, height: 1650 } } };
  const mock = (window.mock = { calls: [], callbacks: new Map(), listeners: {}, ids: 0, corner: [0, 0], cursor: null });
  window.__TAURI_EVENT_PLUGIN_INTERNALS__ = { unregisterListener() {} };
  window.__TAURI_INTERNALS__ = {
    metadata: { currentWindow: { label: 'main' }, currentWebview: { label: 'main', windowLabel: 'main' } },
    convertFileSrc: (file) => file,
    transformCallback(callback) {
      mock.ids += 1;
      mock.callbacks.set(mock.ids, callback);
      return mock.ids;
    },
    async invoke(cmd, args = {}) {
      const wire = JSON.parse(JSON.stringify(args));
      mock.calls.push({ cmd, args: wire });
      switch (cmd) {
        case 'plugin:window|outer_position': return { x: mock.corner[0] * 2, y: mock.corner[1] * 2 };
        case 'plugin:window|scale_factor': return 2;
        case 'plugin:window|available_monitors': return [monitor];
        case 'plugin:window|primary_monitor': return monitor;
        case 'plugin:window|set_position': mock.corner = [wire.value.Logical.x, wire.value.Logical.y]; return null;
        case 'plugin:event|listen': mock.listeners[wire.event] = wire.handler; return wire.handler;
        case 'plugin:autostart|is_enabled': return false;
        case 'cursor': return mock.cursor;
        case 'hostname': return 'Test-Mac.local';
        default: return null;
      }
    },
  };
  mock.emit = (event, payload) => mock.callbacks.get(mock.listeners[event])({ event, id: 1, payload });
}

test('in the app: what the page asks of the window, through the real Tauri script', async (t) => {
  const bundle = tauriBundle();
  if (!bundle) return t.skip('no tauri crate in a cargo registry yet: run dev/cargo-check.sh or build the app once');
  const [ctx, pg] = await open(address(), { viewport: { width: 300, height: 388 }, deviceScaleFactor: 2 }, async (p) => {
    await p.addInitScript(fakeInternals);
    await p.addInitScript({ path: bundle });
    await p.addInitScript((settings) => localStorage.setItem('pet.settings', settings), JSON.stringify({ url: `ws://127.0.0.1:${petPort}/`, key: KEY, clickThrough: true }));
  });
  const calls = (cmd) => pg.evaluate((c) => window.mock.calls.filter((call) => call.cmd === c).map((call) => call.args), cmd);
  const last = async (cmd) => (await calls(cmd)).at(-1);

  // the place is the Mac's name; the Mindform is at the browser's: the menu-bar item says so and can call it
  await until(() => window.pet.debug().presence !== null, null, pg);
  assert.deepEqual([(await debug(pg)).place, (await debug(pg)).away], ['test-mac', true]);
  await until(() => window.mock.calls.some((call) => call.cmd === 'set_presence' && call.args.line === 'Aki 在 browser' && call.args.call === true), null, pg);
  await until(() => window.mock.calls.filter((call) => call.cmd === 'plugin:window|set_ignore_cursor_events').at(-1)?.args.value === true, null, pg);
  const called = next('call');
  await pg.evaluate(() => window.mock.emit('pet-menu', 'call'));
  await called;
  await until(() => window.mock.calls.filter((call) => call.cmd === 'set_presence').at(-1)?.args.call === false, null, pg);
  pet.go('test-mac');
  await settled(pg);
  await until(() => window.mock.calls.filter((call) => call.cmd === 'set_presence').at(-1)?.args.line === 'Aki 在这里', null, pg);
  assert.equal((await last('set_presence')).call, false);
  assert.equal(await pg.evaluate(() => document.documentElement.classList.contains('browser')), false);

  // the window is sized from the skin (128 + room above), put in the corner of the work area, and shown
  await until(() => window.mock.calls.some((call) => call.cmd === 'plugin:window|set_size' && call.args.value.Logical?.height === 388), null, pg);
  assert.deepEqual(await last('plugin:window|set_size'), { label: 'main', value: { Logical: { width: 300, height: 388 } } });
  assert.deepEqual(await last('plugin:window|set_position'), { label: 'main', value: { Logical: { x: 1440 - 24 - 300, y: 850 - 8 - 388 } } });
  assert.equal((await calls('plugin:window|show')).length, 1);
  await until(() => window.mock.calls.some((call) => call.cmd === 'set_title' && /Aki · 空闲/.test(call.args.text)), null, pg);

  // moving the window is remembered as the place of the pet's feet
  await pg.evaluate(() => { window.mock.corner = [500, 300]; window.mock.emit('tauri://move', { x: 1000, y: 600 }); });
  await until(() => localStorage.getItem('pet.spot') === JSON.stringify([650, 688]), null, pg);

  // click-through: only where nothing is shown
  const ignoring = async (cursor, expected, why) => {
    await pg.evaluate((c) => (window.mock.cursor = c), cursor);
    await until((want) => window.mock.calls.filter((call) => call.cmd === 'plugin:window|set_ignore_cursor_events').at(-1)?.args.value === want, expected, pg, 3000).catch(() => assert.fail(why));
  };
  const box = await pg.locator('#pet').boundingBox();
  await ignoring([150, 80], true, 'over the empty room above the pet, clicks go through');
  await ignoring([box.x + 16.5 * 4, box.y + 20.5 * 4], false, 'over the pet they do not');
  await ignoring([box.x + 2, box.y + 2], true, 'over a transparent corner of the pet\'s cell they do');
  await ignoring([box.x + 16.5 * 4, box.y + 20.5 * 4], false, 'back on the pet');
  await ignoring([150, 80], true, 'empty again');
  pet.say('看得见我吗');
  await pg.locator('#bubble .box').waitFor({ state: 'visible' });
  const bubble = await pg.locator('#bubble .box').boundingBox();
  await ignoring([bubble.x + bubble.width / 2, bubble.y + bubble.height / 2], false, 'over the bubble they do not');
  await ignoring([-400, 200], false, 'the cursor is outside the window');

  // dragging: the system is asked first; when movement keeps arriving, the page moves the window itself
  await pg.evaluate(() => {
    window.mock.corner = [500, 300];
    document.addEventListener('pointermove', (event) => (window.sawScreen ||= event.screenX !== 0 || event.screenY !== 0), true);
  });
  const body = { x: box.x + 16.5 * 4, y: box.y + 26.5 * 4 };
  await pg.mouse.move(body.x, body.y);
  await pg.mouse.down();
  await pg.mouse.move(body.x + 10, body.y);
  assert.equal((await calls('plugin:window|start_dragging')).length, 1);
  const moved = (await calls('plugin:window|set_position')).length;
  await sleep(300);
  for (let i = 2; i <= 5; i++) await pg.mouse.move(body.x + 10 * i, body.y - 5 * i);
  await until((n) => window.mock.calls.filter((call) => call.cmd === 'plugin:window|set_position').length > n, moved, pg);
  await sleep(100);
  await pg.mouse.up();
  const dragged = (await last('plugin:window|set_position')).value.Logical;
  // The drag began where the press became a drag, 10 px in: from there the pointer went 40 right and 25 up.
  // (Playwright's WebKit reports no screen coordinates for the pointer; a real WebKit does.)
  const screen = await pg.evaluate(() => window.sawScreen === true);
  if (screen) assert.ok(Math.abs(dragged.x - 540) <= 2 && Math.abs(dragged.y - 275) <= 2, `the window followed the pointer to ${dragged.x}, ${dragged.y}`);
  else t.diagnostic('this browser reports no screen coordinates: where the window was dragged to is not checked');
  assert.equal(await pg.locator('#ask').isHidden(), true);

  // the menu-bar item's entries arrive as events; "quit" is offered in the pet's own menu and reaches the app
  await pg.evaluate(() => window.mock.emit('pet-menu', 'settings'));
  await pg.locator('#settings').waitFor({ state: 'visible' });
  assert.equal(await pg.locator('#settings .app-only:visible').count(), 2);
  assert.ok((await calls('plugin:window|set_focus')).length >= 1, 'the window takes the keyboard for typing');
  await shot('13-app-settings', pg);
  await pg.locator('#settings [name=autostart]').check();
  await pg.locator('#settings button[type=submit]').click();
  assert.equal((await calls('plugin:autostart|enable')).length, 1);
  await pg.evaluate(() => window.mock.emit('pet-menu', 'history'));
  await pg.locator('#history').waitFor({ state: 'visible' });
  await pg.locator('#history [data-do=close]').click();
  await pg.mouse.click(body.x, body.y, { button: 'right' });
  await pg.locator('#menu').getByText('退出').click();
  assert.equal((await calls('quit')).length, 1);

  // every command sent is one the capability file allows, and the key was in none of them
  const all = await pg.evaluate(() => window.mock.calls);
  const allowed = new Set(JSON.parse(fs.readFileSync(path.join(here, '..', 'src-tauri', 'capabilities', 'default.json'), 'utf8')).permissions);
  const own = new Set(['cursor', 'set_title', 'set_presence', 'hostname', 'quit']); // commands of src-tauri/src/main.rs need no permission
  const needed = new Set();
  for (const { cmd, args } of all) {
    assert.ok(!JSON.stringify(args).includes(KEY), `${cmd} carried the key`);
    if (own.has(cmd)) continue;
    const [, plugin, name] = /^plugin:([a-z-]+)\|([a-z_]+)$/.exec(cmd);
    const permission = `${['window', 'event'].includes(plugin) ? 'core:' : ''}${plugin}:allow-${name.replaceAll('_', '-')}`;
    needed.add(permission);
    assert.ok(allowed.has(permission), `${cmd} needs ${permission} in capabilities/default.json`);
  }
  for (const permission of allowed)
    if (!needed.has(permission)) assert.ok(['core:event:allow-unlisten', 'autostart:allow-disable'].includes(permission), `${permission} is allowed but never used`);
  const main = fs.readFileSync(path.join(here, '..', 'src-tauri', 'src', 'main.rs'), 'utf8');
  for (const name of own) assert.ok(main.includes(`fn ${name}(`) && new RegExp(`generate_handler!\\[[^\\]]*\\b${name}\\b`).test(main), `main.rs has the command ${name}`);
  await ctx.close();
  pet.go('browser');
});

test('the key is never printed, and nothing went wrong in any page', () => {
  // (the browser's own line about a failed connection shows the address; that one is not ours to change)
  for (const text of everything.filter((line) => !line.startsWith('WebSocket connection to'))) assert.ok(!text.includes(KEY) && !text.includes(encodeURIComponent(KEY)) && !text.includes('wrong-key-123'), `console: ${text}`);
  assert.deepEqual(problems, []);
});
