// The small things around the pet: the line to type in, the menu, the settings and the record of what was said.
// Their elements are in index.html; this file makes them work.

import { splitAddress } from './settings.js';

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

/** `onSave(changes)` receives {url, key, scale, clickThrough}; `describe()` gives the line about the connection. */
export function setupSettings(root, { settings, host, onSave, describe }) {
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

  root.addEventListener('submit', (event) => {
    event.preventDefault();
    const address = splitAddress(field('url').value);
    const changes = {
      url: field('url').value.trim() ? address.url : '',
      key: address.key ?? field('key').value,
      scale: Number(field('scale').value) || 0,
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

export function setupHistory(root, history) {
  const list = root.querySelector('ol');
  const clock = new Intl.DateTimeFormat(undefined, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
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
      show(root, false);
    },
    refresh() {
      list.replaceChildren(
        ...history.items.map((item) => {
          const row = document.createElement('li');
          row.className = item.who === 'me' ? 'me' : 'pet';
          const time = document.createElement('time');
          time.textContent = `${clock.format(item.time)}${item.who === 'me' ? ' · 我' : ''}`;
          const text = document.createElement('p');
          text.textContent = item.text; // text only: what the Mindform says is not trusted as markup
          row.append(time, text);
          return row;
        }),
      );
      show(root.querySelector('.empty'), history.items.length === 0);
    },
  };
  root.querySelector('[data-do=close]').addEventListener('click', () => api.close());
  root.querySelector('[data-do=clear]').addEventListener('click', () => {
    history.clear();
    api.refresh();
  });
  root.addEventListener('keydown', (event) => event.key === 'Escape' && api.close());
  return api;
}
