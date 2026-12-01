// The small things around the pet: the line to type in, the menu, the settings and the record of what was said.
// Their elements are in index.html; this file makes them work.

import { splitAddress, PLACE } from './settings.js';

const show = (el, on) => {
  el.hidden = !on;
};

// ------------------------------------------------------------------------------------------- the line to type

/** `send(text)` returns true when the text went out, or the reason (a string) why it could not. */
export function setupAsk(root, { send, onOpen, onClose }) {
  const input = root.querySelector('input');
  const note = root.querySelector('.note');
  let opened = 0;
  const api = {
    get isOpen() {
      return !root.hidden;
    },
    open() {
      show(root, true);
      show(note, false);
      opened = performance.now();
      onOpen?.();
      input.focus();
    },
    close() {
      if (root.hidden) return;
      show(root, false);
      input.blur();
      onClose?.();
    },
    toggle() {
      if (api.isOpen) api.close();
      else api.open();
    },
  };

  input.addEventListener('keydown', (event) => {
    // The Enter that confirms an input-method composition is not ours. WebKit reports it after the composition
    // has ended (isComposing is false by then) but with keyCode 229.
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      api.close();
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const text = input.value.trim();
      if (!text) return api.close();
      const result = send(text);
      if (result === true) {
        input.value = '';
        api.close();
      } else {
        note.textContent = result;
        show(note, true);
      }
    }
  });
  input.addEventListener('input', () => show(note, false));
  // Turning to something else puts an empty line away; a line with text in it stays. (Not in the first moment:
  // the window may still be on its way to the front.)
  const away = () => !input.value && performance.now() - opened > 600 && api.close();
  input.addEventListener('blur', () => setTimeout(() => document.activeElement !== input && away(), 150));
  window.addEventListener('blur', away);
  return api;
}

// ---------------------------------------------------------------------------------------------------- the menu

/** `actions` is {name: fn} for the buttons' data-do; `describe()` gives {name, status} for the heading. */
export function setupMenu(root, frame, { actions, describe }) {
  const api = {
    get isOpen() {
      return !root.hidden;
    },
    openAt(clientX, clientY) {
      const info = describe();
      root.querySelector('.name').textContent = info.name;
      root.querySelector('.status').textContent = info.status;
      for (const button of root.querySelectorAll('button')) show(button, Boolean(actions[button.dataset.do]));
      show(root, true);
      const box = frame.getBoundingClientRect();
      const clamp = (value, max) => Math.max(4, Math.min(value, max - 4));
      root.style.left = `${clamp(clientX - box.left, box.width - root.offsetWidth)}px`;
      root.style.top = `${clamp(clientY - box.top - root.offsetHeight, box.height - root.offsetHeight)}px`;
    },
    close() {
      show(root, false);
    },
  };
  root.addEventListener('click', (event) => {
    const name = event.target.closest('button')?.dataset.do;
    if (!name) return;
    api.close();
    actions[name]?.();
  });
  document.addEventListener('pointerdown', (event) => !root.contains(event.target) && api.close(), true);
  document.addEventListener('keydown', (event) => event.key === 'Escape' && api.close());
  window.addEventListener('blur', () => api.close());
  return api;
}

// ------------------------------------------------------------------------------------------------ the settings

/** `onSave(changes)` receives {url, key, scale, place, clickThrough}; `describe()` gives the line about the
 *  connection; `place()` the name of the place this face is at when none is set (the device's). */
export function setupSettings(root, { settings, host, onSave, describe, place = () => 'browser' }) {
  const field = (name) => root.elements[name];
  for (const el of root.querySelectorAll('.app-only')) show(el, host.tauri);

  const api = {
    get isOpen() {
      return !root.hidden;
    },
    async open() {
      field('url').value = settings.url;
      field('key').value = settings.key;
      field('scale').value = String(settings.scale || 0);
      field('place').value = settings.place;
      field('place').placeholder = place();
      field('place').setCustomValidity('');
      field('clickThrough').checked = settings.clickThrough;
      api.refresh();
      show(root, true);
      host.focus();
      (settings.url ? field('key') : field('url')).focus();
      if (host.autostart) field('autostart').checked = (await host.autostart.get()) === true;
    },
    close() {
      show(root, false);
    },
    /** Show the state of the connection as it is now. */
    refresh() {
      root.querySelector('.state').textContent = describe();
    },
  };

  // The name of the place: letters, digits and . _ : -, as the module takes it; empty for the device's name.
  field('place').addEventListener('input', () => {
    const value = field('place').value.trim();
    field('place').setCustomValidity(!value || PLACE.test(value) ? '' : '位置的名字只用字母、数字和 . _ : -');
  });

  root.addEventListener('submit', (event) => {
    event.preventDefault();
    const address = splitAddress(field('url').value);
    const changes = {
      url: field('url').value.trim() ? address.url : '',
      key: address.key ?? field('key').value,
      scale: Number(field('scale').value) || 0,
      place: field('place').value.trim(),
      clickThrough: field('clickThrough').checked,
    };
    if (host.autostart) host.autostart.set(field('autostart').checked);
    api.close();
    onSave(changes);
  });
  root.querySelector('[data-do=cancel]').addEventListener('click', () => api.close());
  root.addEventListener('keydown', (event) => event.key === 'Escape' && api.close());
  return api;
}

// -------------------------------------------------------------------------------------------------- the record

/** `name()` gives the Mindform's name, for what it said before names were kept; `openLetter(id)` opens a letter
 *  of the record and returns false when it is no longer kept. */
export function setupHistory(root, history, { name = () => 'Mindform', openLetter = () => false } = {}) {
  const list = root.querySelector('ol');
  const clear = root.querySelector('[data-do=clear]');
  const clock = new Intl.DateTimeFormat(undefined, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  let confirming = null; // the timer while 清空 waits for a second click
  const unconfirm = () => {
    clearTimeout(confirming);
    confirming = null;
    clear.textContent = '清空';
    clear.classList.remove('confirm');
  };
  const api = {
    get isOpen() {
      return !root.hidden;
    },
    open() {
      api.refresh();
      show(root, true);
      list.scrollTop = list.scrollHeight;
    },
    close() {
      unconfirm();
      show(root, false);
    },
    refresh() {
      const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 8;
      list.replaceChildren(
        ...history.items.map((item) => {
          const me = item.who === 'me';
          const row = document.createElement('li');
          row.className = me ? 'me' : 'pet';
          const head = document.createElement('div');
          const who = document.createElement('b');
          who.textContent = me ? '我' : item.name || name();
          const time = document.createElement('time');
          time.dateTime = new Date(item.time).toISOString();
          time.textContent = clock.format(item.time);
          head.append(who, ' · ', time);
          const text = document.createElement('p');
          text.textContent = item.text; // text only: what the Mindform says is not trusted as markup
          if (item.letter) {
            // a letter: its title, to open it by
            const tag = document.createElement('span');
            tag.className = 'tag';
            tag.textContent = '信';
            text.prepend(tag, ' ');
            text.className = 'letter';
            text.tabIndex = 0;
            text.title = '打开这封信';
            const open = () => openLetter(item.letter) || ((text.title = '这封信已经不在了'), text.classList.add('gone'));
            text.addEventListener('click', open);
            text.addEventListener('keydown', (event) => event.key === 'Enter' && open());
          }
          row.append(head, text);
          return row;
        }),
      );
      show(root.querySelector('.empty'), history.items.length === 0);
      show(clear, history.items.length > 0);
      if (atEnd) list.scrollTop = list.scrollHeight; // reading the newest: stay with it; reading back: stay there
    },
  };
  root.querySelector('[data-do=close]').addEventListener('click', () => api.close());
  // Clearing takes a second click within a few seconds: the record cannot be brought back.
  clear.addEventListener('click', () => {
    if (!confirming) {
      clear.textContent = '确定清空？';
      clear.classList.add('confirm');
      confirming = setTimeout(unconfirm, 3000);
      return;
    }
    unconfirm();
    history.clear();
    api.refresh();
  });
  root.addEventListener('keydown', (event) => event.key === 'Escape' && api.close());
  return api;
}
