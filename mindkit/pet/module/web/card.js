// The Mindform's card (mindkit/pet/module/README.md, "The card"). `card.json` beside this page is what its gate
// signed: {"profile": its kind 0, "delegation": the owner's certificate or null, "npub", "relays"}. This page shows
// it; it does not verify the signatures (the events are there for whoever wants to). join.js shows the same card
// above an invitation.

const here = new URL('./', location.href);

/** The card as the page shows it, or null: {name, about, npub, owner, harness, model, picture}. */
export async function fetchCard() {
  try {
    const answer = await fetch(new URL('card.json', here), { cache: 'no-store', referrerPolicy: 'no-referrer' });
    if (!answer.ok) return null;
    const card = await answer.json();
    const content = JSON.parse(card.profile.content);
    const made = content.mindform || {};
    return {
      name: String(content.name || ''),
      about: String(content.about || ''),
      npub: String(card.npub || ''),
      owner: card.delegation ? String(made.owner || '') : '', // whose it is, only when the certificate is there
      harness: String(made.harness || ''),
      model: String(made.model || ''),
      picture: new URL('avatar.png', here).href, // from here, whatever address the card names
    };
  } catch {
    return null;
  }
}

export const short = (npub) => (npub.length > 20 ? `${npub.slice(0, 12)}…${npub.slice(-6)}` : npub);

/** The lines under the name: [label, text, full text]. */
export function facts(card) {
  const lines = [];
  if (card.owner) lines.push(['主人', short(card.owner), card.owner]);
  const made = [card.harness, card.model].filter(Boolean).join(' · ');
  if (made) lines.push(['底层', made, made]);
  if (card.npub) lines.push(['Nostr', short(card.npub), card.npub]);
  return lines;
}

export function showFacts(list, card) {
  list.replaceChildren();
  for (const [label, text, full] of facts(card)) {
    const term = document.createElement('dt');
    const value = document.createElement('dd');
    term.textContent = label;
    value.textContent = text;
    value.title = full;
    list.append(term, value);
  }
  list.hidden = !list.children.length;
}

async function open() {
  const card = await fetchCard();
  const what = document.querySelector('.what');
  if (!card) {
    what.textContent = '这里没有名片。';
    return;
  }
  document.querySelector('.who').textContent = card.name || 'Mindform';
  document.title = `${card.name || 'Mindform'} · Mindform`;
  what.textContent = card.about || 'Mindform';
  const face = document.querySelector('#face');
  face.addEventListener('load', () => (face.hidden = false));
  face.src = card.picture;
  showFacts(document.querySelector('.facts'), card);
  document.querySelector('.fine').hidden = false;
}

if (document.querySelector('main.card')) open();
