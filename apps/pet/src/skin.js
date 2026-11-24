// The skin: reading the `skin` signal of the pet module into something that can be drawn, and keeping the last
// one so the pet appears at once on the next launch and while there is no connection.
//
// The format is in body/modules/pet/README.md of the Mindform repository. A skin that cannot be read throws; the
// caller keeps the one it has.

const DB = 'pet';
const STORE = 'kv';
const CACHE_KEY = 'skin';
const LOCAL_KEY = 'pet.skin';

const int = (value, min, max) => Number.isInteger(value) && value >= min && value <= max;

async function decode(base64) {
  if (typeof base64 !== 'string' || !/^[A-Za-z0-9+/=\s]+$/.test(base64)) throw new Error('not base64');
  const image = new Image();
  image.src = `data:image/png;base64,${base64}`;
  await image.decode();
  return image;
}

async function readAnimation(spec, files, [cellW, cellH]) {
  if (!spec || typeof spec !== 'object') throw new Error('not an animation');
  const image = await decode(files[spec.file]);
  if (image.naturalHeight < cellH || image.naturalWidth < cellW) throw new Error(`${spec.file} is smaller than a cell`);
  const wanted = spec.frames === undefined ? 1 : spec.frames;
  if (!int(wanted, 1, 1024)) throw new Error('frames is not a count');
  const frames = Math.min(wanted, Math.floor(image.naturalWidth / cellW));
  const fps = typeof spec.fps === 'number' && spec.fps > 0 ? spec.fps : 8;
  let durations = new Array(frames).fill(1000 / fps);
  if (Array.isArray(spec.durations) && spec.durations.length >= frames && spec.durations.every((d) => d > 0))
    durations = spec.durations.slice(0, frames);
  const starts = [];
  let total = 0;
  for (const d of durations) {
    starts.push(total);
    total += d;
  }
  return { image, frames, durations, starts, total, loop: spec.loop !== false };
}

/** Animations of one group; one that cannot be read is left out, with a warning. */
async function readGroup(group, files, cell, label) {
  const out = {};
  if (!group || typeof group !== 'object') return out;
  for (const [name, spec] of Object.entries(group)) {
    try {
      out[name] = await readAnimation(spec, files, cell);
      if (label === 'expressions') out[name].seconds = spec.seconds > 0 ? spec.seconds : 4;
    } catch (error) {
      console.warn(`pet: skin: ${label}.${name} left out: ${error.message}`);
    }
  }
  return out;
}

/** {hash, manifest, files} -> a skin ready to draw. Throws when the skin cannot be used. */
export async function buildSkin(payload) {
  if (!payload || typeof payload !== 'object') throw new Error('not a skin');
  const { hash, manifest, files } = payload;
  if (!manifest || typeof manifest !== 'object' || !files || typeof files !== 'object') throw new Error('no manifest or files');
  if (manifest.format !== 1) throw new Error(`format ${manifest.format} is not known`);
  const cell = manifest.cell;
  if (!Array.isArray(cell) || !int(cell[0], 1, 1024) || !int(cell[1], 1, 1024)) throw new Error('cell is not a size');
  const [cellW, cellH] = cell;
  const scale = int(manifest.scale, 1, 32) ? manifest.scale : 4;
  const numbers = (value, n) => Array.isArray(value) && value.length === n && value.every((v) => typeof v === 'number');
  const touch = numbers(manifest.touch, 4) ? manifest.touch : [0, 0, cellW, cellH];
  const bubble = numbers(manifest.bubble, 2) ? manifest.bubble : [cellW / 2, 0];

  const states = await readGroup(manifest.states, files, cell, 'states');
  if (!states.idle) throw new Error('the state idle is missing or unreadable');
  return {
    hash: typeof hash === 'string' ? hash : '',
    name: typeof manifest.name === 'string' ? manifest.name : '',
    cell: [cellW, cellH],
    scale,
    touch,
    bubble,
    states,
    expressions: await readGroup(manifest.expressions, files, cell, 'expressions'),
    reactions: await readGroup(manifest.reactions, files, cell, 'reactions'),
  };
}

/** What the pet looks like before it has ever received a skin: a grey blob that blinks. */
export function placeholderSkin() {
  const [w, h, frames] = [16, 16, 2];
  const image = document.createElement('canvas');
  image.width = w * frames;
  image.height = h;
  const ctx = image.getContext('2d');
  for (let f = 0; f < frames; f++) {
    ctx.fillStyle = '#9aa0a6';
    ctx.fillRect(f * w + 4, 4, 8, 10);
    ctx.fillRect(f * w + 3, 6, 10, 8);
    ctx.fillStyle = '#2b2d31';
    ctx.fillRect(f * w + 5, 8, 2, f ? 1 : 2);
    ctx.fillRect(f * w + 9, 8, 2, f ? 1 : 2);
  }
  const idle = { image, frames, durations: [2600, 200], starts: [0, 2600], total: 2800, loop: true };
  return { hash: '', name: '', cell: [w, h], scale: 6, touch: [3, 4, 10, 6], bubble: [8, 3], states: { idle }, expressions: {}, reactions: {} };
}

// --------------------------------------------------------------------------------------------------- the cache

function open() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error('blocked'));
  });
}

async function withStore(mode, work) {
  const db = await open();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const request = work(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(request.result);
      tx.onerror = tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

/** The skin kept from the last time, as it came on the wire; or null. */
export async function loadCached() {
  try {
    const payload = await withStore('readonly', (store) => store.get(CACHE_KEY));
    if (payload) return payload;
  } catch (error) {
    console.warn('pet: skin cache (IndexedDB):', error?.message);
  }
  try {
    return JSON.parse(localStorage.getItem(LOCAL_KEY));
  } catch {
    return null;
  }
}

/** Keep a skin for the next time. IndexedDB first; localStorage when that fails and the skin is small enough. */
export async function storeCached(payload) {
  try {
    await withStore('readwrite', (store) => store.put(payload, CACHE_KEY));
    localStorage.removeItem(LOCAL_KEY);
    return;
  } catch (error) {
    console.warn('pet: skin cache (IndexedDB):', error?.message);
  }
  try {
    localStorage.setItem(LOCAL_KEY, JSON.stringify(payload));
  } catch (error) {
    console.warn('pet: skin cache (localStorage):', error?.message);
  }
}
