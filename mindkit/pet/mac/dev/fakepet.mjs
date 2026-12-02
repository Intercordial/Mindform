// A stand-in for the pet module (mindkit/pet/module): the side of it that faces a face, and nothing behind it.
// It is a Patchbay node that checks the key on the handshake, keeps `presence`, `state`, `skin` and `letters` for
// whoever subscribes, sends `say` and `express` when told to, and records what arrives on `text`, `touch`, `read` and
// `call`; a `read` also marks the letter read, as the kernel does.
//
// Places, as the module has them: a face says its place in its hello (`x-place`, else its node ID); the first place
// to come is where the Mindform is; only the faces there are offered state, say, express and letters (the module
// says hello again to each face when that changes), the others `presence` and `skin` alone. `go(place)` moves it, and
// the words and the expression still showing go along. A `send_off` from where it is sends it to no place, and the
// first face to come no longer brings it back to that place. Unlike the module it keeps no place without a face, and
// never moves the Mindform away from a place by itself.
//
//   const pet = new FakePet({ key: 'dev', name: 'Aki', skin: loadSkin('dev/skin') });
//   await pet.listen(8716);
//   pet.setState('awake'); pet.say('你好'); pet.express('happy'); pet.setSkin(loadSkin(dir));
//   pet.letter({id?, title, body});   pet.setLetters([...]): the list as it is sent, whole
//   pet.go('phone');       the Mindform goes to another place (null: to none); the last words and the expression
//                          go along while they still show
//   pet.places             the places of the faces connected; pet.here where the Mindform is
//   pet.drop();            close the connections; the server keeps listening
//   await pet.close();     stop listening as well: the server went away
//   pet.freeze(true);      stop reading and writing without closing: a connection that died silently
//   pet.received           [{port: 'text' | 'touch' | 'read' | 'call' | 'send_off', data}], and the event 'signal'
//                          for each

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { EventEmitter } from 'node:events';
import { WebSocketServer } from 'ws';

const SUBPROTOCOL = 'patchbay.v1';
const OUTPUTS = {
  presence: { types: ['application/json'], retain: true },
  state: { types: ['application/json'], retain: true },
  say: { types: ['text/plain'] },
  express: { types: ['text/plain'] },
  skin: { types: ['application/json'], retain: true },
  letters: { types: ['application/json'], retain: true },
};
const INPUTS = { text: { types: ['text/plain'] }, touch: { types: ['application/json'] }, read: { types: ['application/json'] }, call: { types: ['application/json'] }, send_off: { types: ['application/json'] } };
const AWAY = ['presence', 'skin']; // what a face where the Mindform is not is offered
const PLACE = /^[A-Za-z0-9._:-]{1,64}$/;
/** How long a face shows words in its bubble, in seconds (bubble.js). */
const readingTime = (text) => Math.min(40, Math.max(3.5, 1.5 + 0.13 * [...text].length));

/** A skin folder as the signal on `skin`: {hash, manifest, files}. `files` holds what the manifest names. */
export function loadSkin(dir) {
  const manifest = JSON.parse(fs.readFileSync(path.join(dir, 'skin.json'), 'utf8'));
  const files = {};
  for (const group of ['states', 'expressions', 'reactions'])
    for (const spec of Object.values(manifest[group] || {}))
      if (typeof spec.file === 'string' && !(spec.file in files))
        files[spec.file] = fs.readFileSync(path.join(dir, spec.file)).toString('base64');
  const hash = crypto.createHash('sha256').update(JSON.stringify([manifest, Object.entries(files).sort()])).digest('hex');
  return { hash, manifest, files };
}

export class FakePet extends EventEmitter {
  constructor({ key = 'dev', name = 'Aki', skin = null, log = () => {} } = {}) {
    super();
    this.key = key;
    this.name = name;
    this.log = log;
    this.retained = { state: { type: 'application/json', data: { status: 'idle', since: Date.now() / 1000, name }, flush: true } };
    if (skin) this.retained.skin = { type: 'application/json', data: skin, flush: true };
    this.letters = [];
    this.retained.letters = { type: 'application/json', data: { letters: [] }, flush: true };
    this.letterCount = 0;
    this.here = null; // the place where the Mindform is
    this.sentFrom = null; // the place it was sent away from: the first face to come does not bring it back there
    this.retained.presence = { type: 'application/json', data: { here: null, name }, flush: true };
    this.showing = { say: null, express: null }; // what is showing now, to go along with a move: {signal, until}
    this.conns = new Set();
    this.received = [];
    this.refused = 0; // handshakes refused for a wrong key
    this.frozen = false;
    this.server = null;
  }

  listen(port, host = '127.0.0.1') {
    return new Promise((resolve, reject) => {
      const server = new WebSocketServer({
        port,
        host,
        maxPayload: 16 * 1024 * 1024,
        handleProtocols: (protocols) => (protocols.has(SUBPROTOCOL) ? SUBPROTOCOL : false),
        verifyClient: ({ req }, done) => {
          const key = new URL(req.url, 'ws://x').searchParams.get('key');
          if (key === this.key) return done(true);
          this.refused += 1;
          this.log('refused a handshake: wrong key');
          done(false, 401, 'unauthorized');
        },
      });
      server.on('connection', (ws) => this._serve(ws));
      server.once('listening', () => {
        this.server = server;
        this.port = server.address().port;
        resolve(this.port);
      });
      server.once('error', reject);
    });
  }

  /** Stop listening and close every connection. */
  close() {
    const server = this.server;
    this.server = null;
    this.drop();
    return new Promise((resolve) => (server ? server.close(() => resolve()) : resolve()));
  }

  /** Close every connection, as a module that restarts would. */
  drop() {
    for (const conn of this.conns) conn.ws.terminate();
  }

  freeze(on) {
    this.frozen = on;
  }

  get faces() {
    return [...this.conns].filter((conn) => conn.peer).length;
  }

  get places() {
    return [...new Set([...this.conns].filter((conn) => conn.place).map((conn) => conn.place))].sort();
  }

  /** The Mindform goes to another place (or, with null, to none). What is still showing goes along. */
  go(place) {
    if (place === this.here) return;
    this.here = place;
    if (place !== null) this.sentFrom = null;
    const now = Date.now() / 1000;
    for (const conn of this.conns)
      if (conn.place === place && place !== null)
        conn.handOver = { say: this.showing.say?.until > now ? [this.showing.say.signal] : [], express: this.showing.express?.until > now ? [this.showing.express.signal] : [] };
    this._arrange();
  }

  /** Offer each face what is its own, and tell every face where the Mindform is. */
  _arrange() {
    for (const conn of this.conns) if (conn.peer) this._describe(conn);
    this.send('presence', { type: 'application/json', data: { here: this.here, name: this.name }, flush: true });
  }

  _describe(conn) {
    const offered = conn.place === this.here ? Object.keys(OUTPUTS) : AWAY;
    if (offered.join() === conn.offered.join()) return;
    conn.offered = offered;
    this._hello(conn);
    for (const [sub, output] of conn.theirs)
      if (!offered.includes(output)) {
        conn.theirs.delete(sub);
        this._write(conn, { op: 'ended', sub, reason: 'port removed or incompatible' });
      }
  }

  _hello(conn) {
    this._write(conn, {
      op: 'hello',
      id: 'pet',
      inputs: Object.entries(INPUTS).map(([id, port]) => ({ id, ...port })),
      outputs: conn.offered.map((id) => ({ id, ...OUTPUTS[id] })),
    });
  }

  // -- what the module says

  setState(status, extra = {}) {
    this.send('state', { type: 'application/json', data: { status, since: Date.now() / 1000, ...extra, name: this.name }, flush: true });
  }
  say(text) {
    const signal = { type: 'text/plain', data: text, time: Date.now() / 1000 };
    this.showing.say = { signal, until: signal.time + readingTime(text) };
    this.send('say', signal);
  }
  express(name) {
    const signal = { type: 'text/plain', data: name, time: Date.now() / 1000 };
    this.showing.express = name === 'none' ? null : { signal, until: signal.time + 4 };
    this.send('express', signal);
  }
  setSkin(payload) {
    this.send('skin', { type: 'application/json', data: payload, flush: true });
  }
  /** A letter, as the module keeps it: an id when it has none, the same id replaces. Returns the letter. */
  letter({ id, title, body }) {
    const letter = { id: id || `letter-${++this.letterCount}`, title, body, time: Date.now() / 1000, read: null };
    this.setLetters([...this.letters.filter((other) => other.id !== letter.id), letter]);
    return letter;
  }
  setLetters(list) {
    this.letters = list;
    this.send('letters', { type: 'application/json', data: { letters: list }, flush: true });
  }

  send(output, signal) {
    signal = { time: Date.now() / 1000, ...signal };
    if (OUTPUTS[output]?.retain) this.retained[output] = signal;
    for (const conn of this.conns)
      for (const [sub, held] of conn.theirs) if (held === output) this._write(conn, { op: 'signal', sub, signal });
  }

  /** Send any frame to every face, for tests of what a face must survive. */
  raw(frame) {
    for (const conn of this.conns) conn.ws.send(typeof frame === 'string' ? frame : JSON.stringify(frame));
  }

  // -- one connection

  _write(conn, message) {
    if (!this.frozen && conn.ws.readyState === 1) conn.ws.send(JSON.stringify(message));
  }

  _serve(ws) {
    const conn = { ws, peer: null, place: null, offered: Object.keys(OUTPUTS), theirs: new Map(), mine: new Map(), subs: 0, heard: Date.now() };
    this.conns.add(conn);
    this._hello(conn);
    // The side that accepted pings after 10 s of silence and closes after 20 s more (the Connections section).
    const alive = setInterval(() => {
      const silent = Date.now() - conn.heard;
      if (silent > 30000) ws.terminate();
      else if (silent > 10000) ws.ping();
    }, 5000);
    ws.on('pong', () => (conn.heard = Date.now()));
    ws.on('message', (data, binary) => {
      conn.heard = Date.now();
      if (this.frozen) return;
      if (binary) return ws.close(4003, 'binary frame');
      let msg = null;
      try {
        msg = JSON.parse(data.toString());
      } catch {
        /* handled below */
      }
      if (!msg || typeof msg !== 'object' || Array.isArray(msg)) return ws.close(4007, 'not a JSON object');
      this._receive(conn, msg);
    });
    ws.on('close', () => {
      clearInterval(alive);
      this.conns.delete(conn);
      if (conn.peer) this.log(`${conn.peer.id} left`);
      this.emit('faces', this.faces);
    });
    ws.on('error', () => {});
  }

  _receive(conn, msg) {
    if (msg.op === 'hello') {
      const ids = (ports) => new Set((Array.isArray(ports) ? ports : []).map((port) => port.id));
      const first = !conn.peer;
      conn.peer = { id: msg.id, inputs: ids(msg.inputs), outputs: ids(msg.outputs) };
      conn.place = typeof msg['x-place'] === 'string' && PLACE.test(msg['x-place']) ? msg['x-place'] : msg.id;
      if (first) this.log(`${msg.id} connected at ${conn.place}`);
      for (const input of Object.keys(INPUTS)) {
        if (!conn.peer.outputs.has(input) || [...conn.mine.values()].includes(input)) continue;
        conn.subs += 1;
        conn.mine.set(`m${conn.subs}`, input);
        this._write(conn, { op: 'subscribe', sub: `m${conn.subs}`, output: input, input });
      }
      if (this.here === null && conn.place !== this.sentFrom) this.here = conn.place; // the first place to come
      this._arrange();
      this.emit('faces', this.faces);
      return;
    }
    if (!conn.peer || typeof msg.sub !== 'string') return;
    if (msg.op === 'subscribe') {
      if (conn.theirs.has(msg.sub)) return;
      const refuse = (reason) => this._write(conn, { op: 'ended', sub: msg.sub, reason });
      if (!Object.hasOwn(OUTPUTS, msg.output) || !conn.offered.includes(msg.output)) return refuse('no such output');
      if (!conn.peer.inputs.has(msg.input)) return refuse('no such input');
      if ([...conn.theirs.values()].includes(msg.output)) return refuse('already subscribed');
      conn.theirs.set(msg.sub, msg.output);
      this._write(conn, { op: 'subscribed', sub: msg.sub });
      if (this.retained[msg.output]) this._write(conn, { op: 'signal', sub: msg.sub, signal: this.retained[msg.output] });
      for (const signal of conn.handOver?.[msg.output] || []) this._write(conn, { op: 'signal', sub: msg.sub, signal });
      if (conn.handOver) delete conn.handOver[msg.output];
    } else if (msg.op === 'unsubscribe') {
      conn.theirs.delete(msg.sub);
    } else if (msg.op === 'subscribed') {
      this.emit('subscribed', conn.mine.get(msg.sub));
    } else if (msg.op === 'ended') {
      conn.mine.delete(msg.sub);
    } else if (msg.op === 'signal') {
      const port = conn.mine.get(msg.sub);
      if (!port || !msg.signal) return;
      const item = { port, type: msg.signal.type, data: msg.signal.data };
      this.received.push(item);
      const opened = port === 'read' && this.letters.find((letter) => letter.id === item.data?.id && letter.read === null);
      if (opened) this.setLetters(this.letters.map((letter) => (letter === opened ? { ...letter, read: Date.now() / 1000 } : letter)));
      this.log(`${port}: ${JSON.stringify(item.data)}`);
      this.emit('signal', item);
      if (port === 'send_off' && conn.place === this.here) {
        this.sentFrom = this.here;
        this.go(null);
      }
    }
  }
}
