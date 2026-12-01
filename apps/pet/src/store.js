// What the page keeps for the next launch that is too large for local storage: the skin, the letters.
// One IndexedDB database, `pet`, with one store of keys and values. Every call may throw; the callers fall back.

const DB = 'pet';
const STORE = 'kv';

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

/** The value kept under `key`, or undefined. */
export const kept = (key) => withStore('readonly', (store) => store.get(key));

/** Keep a value (anything structured clone can copy) under `key`. */
export const keep = (key, value) => withStore('readwrite', (store) => store.put(value, key));
