// The speech bubble, and the record of what was said.
//
// What the Mindform says is untrusted plain text: it only ever becomes text nodes. Lines that arrive while the
// bubble is up are added under the ones showing (the newest stays in view), so nothing is lost when the Mindform
// says several things in a row. The bubble stays for a time that grows with the length of the newest line, waits
// while the pointer is on it, then fades.

const KEEP = 5; // lines in the bubble at most
const FADE = 400;

/** How long a line stays up, in milliseconds: time to read it, between 3.5 and 40 seconds. */
export function readingTime(text) {
  return Math.min(40000, Math.max(3500, 1500 + 130 * [...text].length));
}

export class Bubble {
  constructor(root, { onShow, onHide } = {}) {
    this.root = root; // the row the bubble sits in; `.box` is the bubble itself
    this.lines = root.querySelector('.lines');
    this.onShow = onShow || (() => {});
    this.onHide = onHide || (() => {});
    this.until = 0;
    this.hovered = false;
    this._timer = null;
    const box = root.querySelector('.box');
    box.addEventListener('pointerenter', () => {
      this.hovered = true;
      clearTimeout(this._timer);
      root.classList.remove('fading');
    });
    box.addEventListener('pointerleave', () => {
      this.hovered = false;
      this._arm(Math.max(1500, this.until - Date.now()));
    });
    root.querySelector('.close').addEventListener('click', () => this.hide());
  }

  get visible() {
    return !this.root.hidden;
  }

  say(text) {
    const line = document.createElement('p');
    line.textContent = text;
    if (!this.visible || this.root.classList.contains('fading')) this.lines.replaceChildren();
    this.lines.append(line);
    while (this.lines.childElementCount > KEEP) this.lines.firstElementChild.remove();
    this.root.hidden = false;
    this.root.classList.remove('fading');
    this.lines.scrollTop = line.offsetTop - this.lines.offsetTop; // the newest line, from its start
    this.until = Math.max(this.until, Date.now() + readingTime(text));
    if (!this.hovered) this._arm(this.until - Date.now());
    this.onShow();
  }

  hide() {
    clearTimeout(this._timer);
    if (!this.visible) return;
    this.root.hidden = true;
    this.root.classList.remove('fading');
    this.lines.replaceChildren();
    this.until = 0;
    this.hovered = false;
    this.onHide();
  }

  _arm(wait) {
    clearTimeout(this._timer);
    this._timer = setTimeout(() => {
      this.root.classList.add('fading');
      this._timer = setTimeout(() => this.hide(), FADE);
    }, wait);
  }
}

// ------------------------------------------------------------------------------------------------ the record

const HISTORY_KEY = 'pet.history';
const HISTORY_MAX = 50;

export class History {
  constructor() {
    this.items = [];
    try {
      const stored = JSON.parse(localStorage.getItem(HISTORY_KEY));
      if (Array.isArray(stored)) this.items = stored.filter((item) => item && typeof item.text === 'string');
    } catch {
      /* none */
    }
  }

  /** who: 'pet' (the Mindform said it) or 'me' (the owner typed it). */
  add(who, text) {
    this.items.push({ who, text: text.slice(0, 8000), time: Date.now() });
    this.items = this.items.slice(-HISTORY_MAX);
    try {
      localStorage.setItem(HISTORY_KEY, JSON.stringify(this.items));
    } catch {
      /* the record then lives until the app quits */
    }
  }

  clear() {
    this.items = [];
    try {
      localStorage.removeItem(HISTORY_KEY);
    } catch {
      /* nothing to remove */
    }
  }
}
