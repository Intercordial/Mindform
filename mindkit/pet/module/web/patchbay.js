// A Patchbay v1 node that makes one connection and keeps it (spec: Intercordial/Patchbay, spec/Patchbay.md).
//
//   const link = new Link({ id, inputs, outputs, onSignal, onStatus });
//   link.connect('ws://host:port/?key=…');      // connects, and reconnects for ever
//   link.send('text', 'text/plain', 'hello');   // -> the number of subscriptions that carried it (0: nobody heard)
//
// `inputs` and `outputs` are {portId: mediaType}. Each input is subscribed to the peer's output of the same ID.
// `link.hello` holds what else goes into this node's hello (attributes outside the specification start with `x-`);
// it is read each time a connection is made.
// onSignal(inputId, signal) is called for each signal; onStatus(online) when the peer's hello arrives and when
// the connection is lost; onFail(attempts) each time a connection could not be made or was lost.
//
// A WebSocket in a page cannot see why a handshake failed: a wrong key (HTTP 401) and a server that is not there
// look the same. `attempts` counts the connections tried since the last one that worked.

const SUBPROTOCOL = 'patchbay.v1';
const ID = /^[A-Za-z0-9_-]{1,64}$/;

const DEFAULTS = {
  backoffMin: 1000, // the first retry comes after this, each later one after twice as long,
  backoffMax: 30000, // up to this
  connectTimeout: 10000, // a connection that has not brought the peer's hello by then is given up
  quiet: 15000, // after this much silence, ask the peer for a sign of life
  probeWait: 10000, // and take the connection for dead when none comes within this
  nudgeWait: 3000, // the same, when there is a reason to doubt the connection (the machine woke up)
};

// ------------------------------------------------------------------------------------------------ media types

function parsePattern(text) {
  if (typeof text !== 'string') return null;
  const [head, ...rest] = text.split(';');
  const parts = head.split('/').map((part) => part.trim().toLowerCase());
  if (parts.length !== 2 || !parts[0] || !parts[1] || (parts[0] === '*' && parts[1] !== '*')) return null;
  const params = [];
  for (const item of rest) {
    const at = item.indexOf('=');
    if (at < 0) return null;
    params.push(`${item.slice(0, at).trim().toLowerCase()}=${item.slice(at + 1).trim()}`);
  }
  if (params.length && parts[1] === '*') return null;
  return { type: parts[0], subtype: parts[1], params: params.sort().join(';') };
}

/** Pattern `a` matches every media type that pattern `b` matches. */
export function covers(a, b) {
  a = parsePattern(a);
  b = parsePattern(b);
  if (!a || !b) return false;
  if (a.type === '*') return true;
  if (b.type === '*') return false;
  if (a.subtype === '*') return a.type === b.type;
  if (b.subtype === '*' || a.type !== b.type || a.subtype !== b.subtype) return false;
  return !a.params || a.params === b.params;
}

const compatible = (outputTypes, inputTypes) => outputTypes.every((o) => inputTypes.some((i) => covers(i, o)));

/** The ports of a hello as Map(id -> types), or null when the list breaks a rule. */
function readPorts(items) {
  if (items === undefined || items === null) return new Map();
  if (!Array.isArray(items)) return null;
  const ports = new Map();
  for (const item of items) {
    if (!item || typeof item !== 'object') return null;
    if (typeof item.id !== 'string' || !ID.test(item.id) || ports.has(item.id)) return null;
    if (!Array.isArray(item.types) || !item.types.length || !item.types.every(parsePattern)) return null;
    ports.set(item.id, item.types);
  }
  return ports;
}

/** A signal as it came over the wire, checked: {type, data, time?}; or null. */
function readSignal(obj) {
  if (!obj || typeof obj !== 'object' || !('data' in obj)) return null;
  const media = parsePattern(obj.type);
  if (!media || media.type === '*' || media.subtype === '*') return null;
  const json = (media.type === 'application' && media.subtype === 'json') || media.subtype.endsWith('+json');
  if (!json && typeof obj.data !== 'string') return null;
  return { type: obj.type, data: obj.data, time: typeof obj.time === 'number' ? obj.time : undefined };
}

// ------------------------------------------------------------------------------------------------------ link

export class Link {
  constructor({ id, inputs = {}, outputs = {}, hello = {}, onSignal, onStatus, onFail, timing = {} }) {
    this.id = id;
    this.hello = hello;
    this.inputs = inputs;
    this.outputs = outputs;
    this.onSignal = onSignal || (() => {});
    this.onStatus = onStatus || (() => {});
    this.onFail = onFail || (() => {});
    this.timing = { ...DEFAULTS, ...timing };
    this.url = null;
    this.conn = null; // the connection being made or in use
    this.online = false; // the peer has said hello on it
    this.peerId = null;
    this.delay = this.timing.backoffMin;
    this.attempts = 0; // connections tried since the last one that worked
    this._retry = null;
    this._lastTick = Date.now();
    this._watch = setInterval(() => this._check(), Math.min(1000, this.timing.quiet / 3));
  }

  /** Connect to `url` (or stop, with null), dropping the connection there is. */
  connect(url) {
    this.url = url || null;
    this.delay = this.timing.backoffMin;
    this.attempts = 0;
    this._drop('reconnect');
    clearTimeout(this._retry);
    if (this.url) this._open();
  }

  /** Something happened that puts the connection in doubt (the machine woke up, the network came back): when
   *  there is none, try now instead of waiting out the backoff; when there is one, ask it for a sign of life. */
  nudge() {
    if (!this.url) return;
    if (this.online) return this._probe(this.timing.nudgeWait);
    if (this.conn && this.conn.ws.readyState === WebSocket.CONNECTING) return;
    this.delay = this.timing.backoffMin;
    this._drop('retry');
    clearTimeout(this._retry);
    this._open();
  }

  /** Send a signal on an output. Returns how many subscriptions carried it. */
  send(output, type, data) {
    const conn = this.conn;
    if (!conn || !this.online || conn.ws.readyState !== WebSocket.OPEN) return 0;
    let count = 0;
    for (const [sub, held] of conn.theirs) {
      if (held.output !== output) continue;
      this._write(conn, { op: 'signal', sub, signal: { type, data, time: Date.now() / 1000 } });
      count += 1;
    }
    return count;
  }

  // -- connecting

  _open() {
    const conn = { ws: null, peer: null, mine: new Map(), theirs: new Map(), subs: 0, heard: Date.now(), deadline: 0 };
    this.conn = conn;
    this.attempts += 1;
    try {
      conn.ws = new WebSocket(this.url, SUBPROTOCOL);
    } catch (error) {
      console.warn('pet: the address cannot be used:', error.message); // never print the URL: it holds the key
      this.conn = null;
      this._later();
      return;
    }
    // the handshake and the peer's hello must both have come by then
    conn.timeout = setTimeout(() => this._lost(conn, 'no answer'), this.timing.connectTimeout);
    conn.ws.onopen = () => {
      conn.heard = Date.now();
      this._write(conn, {
        ...this.hello,
        op: 'hello',
        id: this.id,
        inputs: Object.entries(this.inputs).map(([id, type]) => ({ id, types: [type] })),
        outputs: Object.entries(this.outputs).map(([id, type]) => ({ id, types: [type] })),
      });
    };
    conn.ws.onmessage = (event) => this._frame(conn, event.data);
    conn.ws.onclose = () => this._lost(conn, 'closed');
    conn.ws.onerror = () => {}; // a close event follows
  }

  _drop(reason) {
    const conn = this.conn;
    if (!conn) return;
    this.conn = null;
    clearTimeout(conn.timeout);
    conn.ws.onopen = conn.ws.onmessage = conn.ws.onclose = conn.ws.onerror = null;
    try {
      conn.ws.close();
    } catch {
      /* already gone */
    }
    if (this.online) {
      this.online = false;
      this.onStatus(false, reason);
    }
  }

  _lost(conn, reason) {
    if (conn !== this.conn) return;
    this._drop(reason);
    this._later();
  }

  _later() {
    clearTimeout(this._retry);
    if (!this.url) return;
    this._retry = setTimeout(() => this._open(), this.delay);
    this.delay = Math.min(this.delay * 2, this.timing.backoffMax);
    this.onFail(this.attempts);
  }

  /** Notice a connection that died without a close event: after sleep, or when the network went away. */
  _check() {
    const now = Date.now();
    const slept = now - this._lastTick > 30000; // this timer did not run: the machine was asleep
    this._lastTick = now;
    if (slept) return this.nudge();
    const conn = this.conn;
    if (!conn || !this.online) return;
    if (conn.deadline && now >= conn.deadline) {
      console.warn('pet: no sign of life from the peer; reconnecting');
      this._lost(conn, 'silent');
    } else if (!conn.deadline && now - conn.heard >= this.timing.quiet) {
      this._probe(this.timing.probeWait);
    }
  }

  /** Ask the peer for a sign of life, to arrive within `wait`. The spec has no ping between nodes; a subscription
   *  to an output the peer does not have serves as one: the peer must answer it with `ended`. */
  _probe(wait) {
    const conn = this.conn;
    if (!conn || !this.online) return;
    const deadline = Date.now() + wait;
    if (conn.deadline && conn.deadline <= deadline) return;
    if (!conn.deadline) {
      conn.subs += 1;
      this._write(conn, { op: 'subscribe', sub: `alive${conn.subs}`, output: 'x-alive', input: Object.keys(this.inputs)[0] });
    }
    conn.deadline = deadline;
  }

  // -- messages

  _write(conn, message) {
    try {
      conn.ws.send(JSON.stringify(message));
    } catch (error) {
      console.warn('pet: could not send:', error.message);
    }
  }

  _frame(conn, frame) {
    if (conn !== this.conn) return;
    conn.heard = Date.now();
    conn.deadline = 0;
    if (typeof frame !== 'string') return conn.ws.close(4003, 'binary frame');
    let message = null;
    try {
      message = JSON.parse(frame);
    } catch {
      /* handled below */
    }
    if (!message || typeof message !== 'object' || Array.isArray(message)) return conn.ws.close(4007, 'not a JSON object');
    try {
      this._receive(conn, message);
    } catch (error) {
      console.error('pet: handling', message.op, error);
    }
  }

  _receive(conn, msg) {
    if (msg.op === 'hello') {
      const inputs = readPorts(msg.inputs);
      const outputs = readPorts(msg.outputs);
      if (typeof msg.id !== 'string' || !ID.test(msg.id) || !inputs || !outputs) return;
      conn.peer = { id: msg.id, inputs, outputs };
      // end the subscriptions of the peer that its new hello has made invalid
      for (const [sub, held] of conn.theirs) {
        const theirs = inputs.get(held.input);
        if (!theirs || !compatible([this.outputs[held.output]], theirs)) {
          conn.theirs.delete(sub);
          this._write(conn, { op: 'ended', sub, reason: 'port removed or incompatible' });
        }
      }
      // subscribe each of our inputs to the output of the same name
      const wanted = new Set([...conn.mine.values()]);
      for (const [id, type] of Object.entries(this.inputs)) {
        const theirs = outputs.get(id);
        if (wanted.has(id) || !theirs || !compatible(theirs, [type])) continue;
        conn.subs += 1;
        const sub = `s${conn.subs}`;
        conn.mine.set(sub, id);
        this._write(conn, { op: 'subscribe', sub, output: id, input: id });
      }
      this.peerId = msg.id;
      clearTimeout(conn.timeout);
      if (!this.online) {
        this.online = true;
        this.delay = this.timing.backoffMin;
        this.attempts = 0;
        this.onStatus(true, msg.id);
      }
      return;
    }
    if (!conn.peer) return; // nothing counts before the peer's hello
    const sub = msg.sub;
    if (typeof sub !== 'string' || !ID.test(sub)) return;
    if (msg.op === 'subscribe') {
      if (conn.theirs.has(sub)) return;
      const queue = msg.queue === undefined ? 100 : msg.queue;
      if (!Number.isInteger(queue) || queue < 1 || queue > 10000) return;
      const refuse = (reason) => this._write(conn, { op: 'ended', sub, reason });
      const ours = this.outputs[msg.output];
      const theirs = conn.peer.inputs.get(msg.input);
      if (typeof msg.output !== 'string' || !Object.keys(this.outputs).includes(msg.output)) return refuse('no such output');
      if (!theirs) return refuse('no such input');
      if (!compatible([ours], theirs)) return refuse('incompatible types');
      for (const held of conn.theirs.values())
        if (held.output === msg.output && held.input === msg.input) return refuse('already subscribed');
      conn.theirs.set(sub, { output: msg.output, input: msg.input });
      this._write(conn, { op: 'subscribed', sub });
    } else if (msg.op === 'unsubscribe') {
      conn.theirs.delete(sub);
    } else if (msg.op === 'ended') {
      conn.mine.delete(sub);
    } else if (msg.op === 'signal') {
      const input = conn.mine.get(sub);
      const signal = readSignal(msg.signal);
      if (!input || !signal || !covers(this.inputs[input], signal.type)) return;
      this.onSignal(input, signal);
    }
  }
}
