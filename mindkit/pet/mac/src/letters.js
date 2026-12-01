// Letters: what the Mindform leaves on the desktop that is longer than a bubble.
//
// The module keeps the letters and sends them all, whenever one comes or is read, on `letters`:
// {"letters": [{id, title, body, time, read}, …]}, the oldest first; `read` is when the owner first opened it, or
// null. This face keeps the last list (IndexedDB) so the letters can be read while there is no connection, shows an
// envelope by the pet while some are unread, and sends `read` ({id}) when the owner opens one. A letter opened while
// there is no connection is remembered (local storage) and its `read` goes out once the module is back.
//
// A letter is untrusted text, like what the Mindform says: the body becomes elements made here (headings, lists,
// quotes, code, bold) and text nodes, never markup of its own.

import { keep, kept } from './store.js';

const CACHE_KEY = 'letters';
const OPENED_KEY = 'pet.letters.opened';

const show = (el, on) => {
  el.hidden = !on;
};

/** A letter's identity: a letter replaced under the same id is another letter. */
export const keyOf = (letter) => `${letter.id}@${letter.time}`;

function valid(letter) {
  return (
    letter && typeof letter === 'object' && typeof letter.id === 'string' && letter.id && typeof letter.title === 'string' &&
    typeof letter.body === 'string' && Number.isFinite(letter.time) && (letter.read === null || Number.isFinite(letter.read))
  );
}

export class Letters {
  constructor() {
    this.items = []; // as the module last sent them, the oldest first
    this.heard = false; // whether the module has sent them since the page started
    this.opened = new Set(); // keyOf the letters opened here whose `read` the module has not yet confirmed
    try {
      const stored = JSON.parse(localStorage.getItem(OPENED_KEY));
      if (Array.isArray(stored)) this.opened = new Set(stored.filter((key) => typeof key === 'string'));
    } catch {
      /* none */
    }
  }

  /** The letters kept from the last time. */
  async load() {
    try {
      const stored = await kept(CACHE_KEY);
      if (Array.isArray(stored) && !this.heard) this.items = stored.filter(valid);
    } catch (error) {
      console.warn('pet: letters cache (IndexedDB):', error?.message);
    }
  }

  /** A `letters` signal. Returns the letters that are new to this face, or null when the signal is not letters. */
  receive(data) {
    if (!data || typeof data !== 'object' || !Array.isArray(data.letters)) return null;
    const known = new Set(this.items.map(keyOf));
    this.items = data.letters.filter(valid);
    this.heard = true;
    const waiting = new Set(this.items.filter((letter) => letter.read === null).map(keyOf));
    for (const key of this.opened) if (!waiting.has(key)) this.opened.delete(key); // confirmed, or gone
    this._saveOpened();
    keep(CACHE_KEY, this.items).catch((error) => console.warn('pet: letters cache (IndexedDB):', error?.message));
    return this.items.filter((letter) => !known.has(keyOf(letter)));
  }

  find(id) {
    return this.items.find((letter) => letter.id === id) || null;
  }

  isRead(letter) {
    return letter.read !== null || this.opened.has(keyOf(letter));
  }

  get unread() {
    return this.items.filter((letter) => !this.isRead(letter));
  }

  /** The owner opened a letter here. */
  open(letter) {
    if (this.isRead(letter)) return;
    this.opened.add(keyOf(letter));
    this._saveOpened();
  }

  /** The letters opened here that the module does not yet know were read: `read` is to be sent. */
  get pending() {
    return this.items.filter((letter) => letter.read === null && this.opened.has(keyOf(letter)));
  }

  _saveOpened() {
    try {
      localStorage.setItem(OPENED_KEY, JSON.stringify([...this.opened]));
    } catch {
      /* it then lives until the app quits */
    }
  }
}

// -------------------------------------------------------------------------------------------- the letter's body

const INLINE = /(`[^`\n]+`|\*\*[^*\n]+?\*\*)/;

/** Text with `code` and **bold**, as nodes. */
function inline(text) {
  const out = document.createDocumentFragment();
  text.split(INLINE).forEach((part, i) => {
    if (i % 2 === 0) {
      if (part) out.append(part);
      return;
    }
    const el = document.createElement(part[0] === '`' ? 'code' : 'strong');
    el.textContent = part[0] === '`' ? part.slice(1, -1) : part.slice(2, -2);
    out.append(el);
  });
  return out;
}

/**
 * The body of a letter as elements: paragraphs (a single line break stays one), `#` headings, `-`/`*`/`1.` lists,
 * `>` quotes, ``` fenced code, `---` rules; `code` and **bold** within a line. Everything else is text as it is.
 */
export function renderBody(text) {
  const out = document.createDocumentFragment();
  const lines = text.replace(/\r\n?/g, '\n').split('\n');
  let block = null; // the element lines are being added to: {kind, el}
  const end = () => {
    block = null;
  };
  const element = (tag, content) => {
    const el = document.createElement(tag);
    if (content !== undefined) el.append(inline(content));
    return el;
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s*```/.test(line)) {
      const code = [];
      while (++i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i]);
      const pre = document.createElement('pre');
      pre.append(element('code'));
      pre.firstChild.textContent = code.join('\n');
      out.append(pre);
      end();
      continue;
    }
    if (!line.trim()) {
      end();
      continue;
    }
    let match;
    if ((match = /^(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line))) {
      out.append(element(`h${Math.min(match[1].length + 1, 6)}`, match[2]));
      end();
    } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
      out.append(document.createElement('hr'));
      end();
    } else if ((match = /^\s*(?:([-*+])|(\d{1,9})[.)])\s+(.*)$/.exec(line))) {
      const kind = match[1] ? 'ul' : 'ol';
      if (block?.kind !== kind) {
        block = { kind, el: document.createElement(kind) };
        if (kind === 'ol' && match[2] !== '1') block.el.start = Number(match[2]);
        out.append(block.el);
      }
      block.el.append(element('li', match[3]));
      block.item = block.el.lastChild;
    } else if ((match = /^\s*>\s?(.*)$/.exec(line))) {
      if (block?.kind !== 'quote') {
        block = { kind: 'quote', el: document.createElement('blockquote') };
        out.append(block.el);
      }
      block.el.append(block.el.childNodes.length ? '\n' : '', inline(match[1]));
    } else if (block && (block.kind === 'p' || ((block.kind === 'ul' || block.kind === 'ol') && /^\s+/.test(line)))) {
      const into = block.kind === 'p' ? block.el : block.item; // a line that goes on: the paragraph, or the item
      into.append('\n', inline(block.kind === 'p' ? line : line.trim()));
    } else {
      block = { kind: 'p', el: element('p', line) };
      out.append(block.el);
    }
  }
  return out;
}

// ------------------------------------------------------------------------------------- the envelope, the panels

const clock = new Intl.DateTimeFormat(undefined, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });

function timeElement(seconds) {
  const el = document.createElement('time');
  el.dateTime = new Date(seconds * 1000).toISOString();
  el.textContent = clock.format(seconds * 1000);
  return el;
}

/**
 * The envelope by the pet, the list of letters and the letter being read. `letters` is a Letters;
 * `onOpen(letter)` is called when the owner opens one; `name()` gives the Mindform's name.
 */
export function setupLetters({ envelope, list: listRoot, reader }, letters, { onOpen, beforeOpen, name = () => 'Mindform' }) {
  const list = listRoot.querySelector('ol');
  const body = reader.querySelector('.body');
  let reading = null; // the letter in the reader

  const api = {
    get isOpen() {
      return !listRoot.hidden || !reader.hidden;
    },
    get reading() {
      return reader.hidden ? null : reading;
    },
    /** The list of letters, the newest first. */
    openList() {
      beforeOpen?.();
      show(reader, false);
      show(listRoot, true);
      api.refresh();
      list.scrollTop = 0;
    },
    /** One letter, to read. */
    read(letter) {
      if (!letter) return;
      beforeOpen?.();
      reading = letter;
      reader.querySelector('.title').textContent = letter.title;
      reader.querySelector('.from').textContent = name();
      reader.querySelector('time').replaceWith(timeElement(letter.time));
      body.replaceChildren(renderBody(letter.body));
      show(listRoot, false);
      show(reader, true);
      body.scrollTop = 0;
      body.focus({ preventScroll: true }); // the keys scroll it
      letters.open(letter);
      onOpen?.(letter);
      api.refresh();
    },
    close() {
      show(listRoot, false);
      show(reader, false);
    },
    /** Show the letters as they are now: the envelope, the list, the letter being read if it was replaced. */
    refresh(fresh = []) {
      const unread = letters.unread;
      show(envelope, unread.length > 0);
      envelope.querySelector('.count').textContent = unread.length > 1 ? String(unread.length) : '';
      envelope.title = unread.length ? `${unread.length} 封没读的信：${unread[0].title}` : '';
      if (fresh.some((letter) => !letters.isRead(letter))) {
        envelope.classList.remove('new');
        void envelope.offsetWidth; // start the little hop again
        envelope.classList.add('new');
      }
      if (!reader.hidden && reading) {
        const now = letters.find(reading.id);
        if (now && (now.time !== reading.time || now.body !== reading.body)) api.read(now); // replaced while open
      }
      if (listRoot.hidden) return;
      list.replaceChildren(
        ...letters.items
          .slice()
          .reverse()
          .map((letter) => {
            const row = document.createElement('li');
            const button = document.createElement('button');
            button.type = 'button';
            if (!letters.isRead(letter)) button.className = 'unread';
            const title = document.createElement('b');
            title.textContent = letter.title;
            button.append(title, timeElement(letter.time));
            button.addEventListener('click', () => api.read(letter));
            row.append(button);
            return row;
          }),
      );
      show(listRoot.querySelector('.empty'), letters.items.length === 0);
    },
  };

  envelope.addEventListener('click', () => {
    const unread = letters.unread;
    if (unread.length) api.read(unread[0]); // the oldest that is not read
    else api.openList();
  });
  envelope.addEventListener('animationend', () => envelope.classList.remove('new'));
  for (const root of [listRoot, reader]) root.querySelector('[data-do=close]').addEventListener('click', () => api.close());
  document.addEventListener('keydown', (event) => event.key === 'Escape' && api.isOpen && api.close());
  reader.querySelector('[data-do=back]').addEventListener('click', () => api.openList());
  return api;
}
