// The page that redeems an invitation of the Mindform's (mindkit/pet/module/README.md, "Guests"). It is opened as
// `<address of the pet>/join#<token>`: the token is after `#`, which a browser sends to no server, so it is in no
// log; this page posts it, in a body. It shows who invites (the name, the look when it can be had, and the card:
// whose Mindform it is and what it is made of, when its gate made one), takes a name,
// and receives a key of the guest's own, which it keeps where the pet's page keeps its settings (local storage);
// then it opens the pet's page, which is a guest's face from then on.
//
// Nothing here prints the token or the key.

import { buildSkin, placeholderSkin, storeCached } from './skin.js';
import { Player } from './sprite.js';
import { saveSettings } from './settings.js';
import { fetchCard, showFacts } from './card.js';

const TIER = { friend: '朋友', acquaintance: '相识' };
const REFUSED = { expired: '这张邀请过期了。', 'used up': '这张邀请已经用完了。', revoked: '这张邀请被收回了。', unknown: '这不是这里的邀请。', 'unknown invitation': '这不是这里的邀请。' };

const $ = (selector) => document.querySelector(selector);
const form = $('form');
const field = $('#name');
const problem = $('.problem');
const token = decodeURIComponent(location.hash.slice(1));
const here = new URL('./', location.href); // where the pet is: this page is `join` beside it
let busy = false;

const say = (who, what) => {
  if (who !== null) $('.who').textContent = who;
  $('.what').textContent = what;
};
const complain = (text) => {
  problem.textContent = text || '';
  problem.hidden = !text;
};

/** POST {token, …} to `join`: {status, data}. */
async function post(body) {
  const answer = await fetch(new URL('join', here), { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ token, ...body }), cache: 'no-store', referrerPolicy: 'no-referrer' });
  let data = {};
  try {
    data = await answer.json();
  } catch {
    /* not JSON: the status says enough */
  }
  return { status: answer.status, data, retry: Number(answer.headers.get('Retry-After')) || 0 };
}

const refusal = ({ status, data, retry }) =>
  status === 429 ? `这个网络上试错的次数太多了，请过 ${retry || data.retry_after || 60} 秒再试。` : REFUSED[data.reason] || '邀请打不开，请稍后再试。';

const player = new Player($('#pet'));
function draw(skin) {
  player.setSkin(skin, Math.min(skin.scale, 4));
  player.setStatus('idle');
}

/** The look of the one who invites: with the invitation as the key. Without it the page still works. */
async function showLook() {
  try {
    const answer = await fetch(new URL('skin', here), { headers: { Authorization: `Bearer ${token}` }, cache: 'no-store', referrerPolicy: 'no-referrer' });
    if (!answer.ok) return;
    const payload = await answer.json();
    draw(await buildSkin(payload));
    storeCached(payload); // the pet's page starts with it
  } catch (error) {
    console.warn('pet: the look could not be shown:', error.message);
  }
}

async function open() {
  if (!token) return say('邀请', '这个地址里没有邀请：请打开对方给你的完整链接。');
  let answer;
  try {
    answer = await post({});
  } catch {
    return say('邀请', '连不上，请检查网络后重新打开。');
  }
  if (answer.status !== 200) return say('邀请', refusal(answer));
  const { mindform, tier, name, via } = answer.data;
  const card = await fetchCard(); // who invites, as it signed it: shown before anything is redeemed
  const who = (card && card.name) || mindform || 'Mindform';
  say(who, `想认识你（${TIER[tier] || tier}${via ? `，经 ${via} 介绍` : ''}）`);
  document.title = `${who} 的邀请`;
  if (card) showFacts($('.facts'), card);
  if (name) {
    field.value = name; // the invitation says who it is for
    field.readOnly = true;
  }
  form.hidden = false;
  if (!name) field.focus();
  showLook();
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy) return;
  const name = field.value.trim();
  if (!name) return complain('请填一个名字。');
  busy = true;
  $('button.primary').disabled = true;
  complain('');
  try {
    const answer = await post({ name });
    if (answer.status === 200 && answer.data.key) {
      const url = new URL(here);
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
      saveSettings({ url: url.href, key: answer.data.key, scale: 0, place: '', worked: false, guest: answer.data.who });
      location.replace(here.href); // the invitation leaves the address bar and the history with this page
      return;
    }
    if (answer.data.field === 'name') complain(answer.status === 409 ? '这个名字已经有人用了，换一个。' : '名字要 1 到 32 个字。');
    else complain(refusal(answer));
  } catch {
    complain('连不上，请稍后再试。');
  }
  busy = false;
  $('button.primary').disabled = false;
});

draw(placeholderSkin());
open();
