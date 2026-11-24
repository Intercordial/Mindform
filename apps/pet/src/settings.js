// What the owner has set, kept in the webview's local storage (in the app: under ~/Library/WebKit/<identifier>).
// In a browser, the query string overrides it for the one page load: ?url=ws://127.0.0.1:8716/&key=dev&scale=3.
//
// The key is a secret: nothing here or elsewhere prints it or the address that contains it.

const KEY = 'pet.settings';
// worked: this address and key have connected at least once.
const DEFAULTS = { url: '', key: '', scale: 0, clickThrough: true, worked: false };

export function loadSettings() {
  let stored = {};
  try {
    stored = JSON.parse(localStorage.getItem(KEY)) || {};
  } catch {
    /* nothing stored, or storage is not available */
  }
  const settings = { ...DEFAULTS, ...stored };
  const query = new URLSearchParams(location.search);
  if (query.has('url')) Object.assign(settings, splitAddress(query.get('url')));
  if (query.has('key')) settings.key = query.get('key');
  if (query.has('scale')) settings.scale = Number(query.get('scale')) || 0;
  settings.transient = query.has('url') || query.has('key'); // not to be stored unless the owner saves them
  return settings;
}

export function saveSettings(settings) {
  const { url, key, scale, clickThrough, worked } = settings;
  settings.transient = false;
  try {
    localStorage.setItem(KEY, JSON.stringify({ url, key, scale, clickThrough, worked }));
  } catch (error) {
    console.warn('pet: settings could not be saved:', error.message);
  }
}

/** An address as typed, with or without `?key=…`, as {url, key?}: the key is taken out of the address. */
export function splitAddress(text) {
  text = String(text || '').trim();
  if (text && !/^[a-z][a-z0-9+.-]*:\/\//i.test(text)) text = `ws://${text}`;
  try {
    const url = new URL(text);
    const key = url.searchParams.get('key');
    url.searchParams.delete('key');
    return key === null ? { url: url.href } : { url: url.href, key };
  } catch {
    return { url: text };
  }
}

/** The address to connect to, key included; null when the settings do not make one. */
export function endpoint(settings) {
  if (!settings.url) return null;
  try {
    const url = new URL(settings.url);
    if (url.protocol === 'http:') url.protocol = 'ws:';
    if (url.protocol === 'https:') url.protocol = 'wss:';
    if (url.protocol !== 'ws:' && url.protocol !== 'wss:') return null;
    if (settings.key) url.searchParams.set('key', settings.key);
    return url.href;
  } catch {
    return null;
  }
}
