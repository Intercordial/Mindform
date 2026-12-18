// What the owner has set, kept in the webview's local storage (in the app: under ~/Library/WebKit/<identifier>).
// In a browser, the query string overrides it for the one page load: ?url=ws://127.0.0.1:8716/&key=dev&scale=3&place=phone;
// without `url`, a page served by the pet module itself connects to where it came from (?key=…&place=phone).
//
// `place` is the name of the place where this face is (the owner's Mac, a phone): the module draws the Mindform at one
// place at a time. Empty: the device's name (`defaultPlace`), or `browser` in a browser.
//
// `guest` is the name this face's key belongs to when the key is a guest's (the page `/join` gave it for an invitation
// and wrote these settings): a guest's face is at the guest's own place, whatever `place` says, and shows the Mindform
// wherever it is.
//
// The key is a secret: nothing here or elsewhere prints it or the address that contains it.

const KEY = 'pet.settings';
// worked: this address and key have connected at least once.
const DEFAULTS = { url: '', key: '', scale: 0, place: '', worked: false, guest: '' };
/** The name of a place, as the module and the kernel take it. */
export const PLACE = /^[A-Za-z0-9._:-]{1,64}$/;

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
  // The page as the pet module serves it (to a phone's browser): with a key and no address, the module is where the
  // page came from.
  else if (query.has('key') && /^https?:$/.test(location.protocol)) settings.url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/`;
  if (query.has('key')) settings.key = query.get('key');
  if (query.has('key') || query.has('url')) settings.guest = query.get('guest') || ''; // another key: not the guest's kept here
  if (query.has('scale')) settings.scale = Number(query.get('scale')) || 0;
  if (query.has('place')) settings.place = query.get('place').trim();
  settings.transient = query.has('url') || query.has('key') || query.has('place'); // not to be stored unless the owner saves them
  return settings;
}

export function saveSettings(settings) {
  const { url, key, scale, place, worked, guest } = settings;
  settings.transient = false;
  try {
    localStorage.setItem(KEY, JSON.stringify({ url, key, scale, place, worked, guest }));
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

/** A device's name as the name of a place: `Alices-MacBook-Pro.local` -> `alices-macbook-pro`. Null when nothing
 *  is left of it. */
export function defaultPlace(hostname) {
  const name = String(hostname || '')
    .trim()
    .replace(/\.local\.?$/i, '')
    .toLowerCase()
    .replace(/[^a-z0-9._:-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64);
  return PLACE.test(name) ? name : null;
}

/** The place this face says it is at: the one set when it is a name, else the device's, else `browser`. */
export function placeOf(settings, hostname) {
  return PLACE.test(settings.place || '') ? settings.place : defaultPlace(hostname) || 'browser';
}
