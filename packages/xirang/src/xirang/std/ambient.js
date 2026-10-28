// std/ambient@1: small events of the area it stands in, one every 15-40 minutes [W-9].
//
// An event applies when the plot's local time of day is one of its `times` (dawn 5-8 h, day 8-17 h, dusk
// 17-19.5 h, night otherwise; all times when it has none) and every `requires` entry equals the flag of that name.
// Among those, one is picked at random by `weight` (default 1, at least 0.01). Flags are what other elements
// told this one: a message {key: value} from element E sets flag "E.key" (e.g. "lanterns.lit").

const MIN_S = 900;
const MAX_S = 2400;
const MAX_FLAGS = 64;
const MAX_FLAG_NAME = 100; // characters of "<element>.<key>"
const MAX_FLAG_TEXT = 100; // characters (code points, as the state schema counts them)
const BUDGET = 3800; // bytes of the state's JSON (UTF-8); the genesis bound per element is 4096

function utf8(s) {
  let n = 0;
  for (const ch of s) {
    const c = ch.codePointAt(0);
    n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4;
  }
  return n;
}

const own = (obj, k) => Object.prototype.hasOwnProperty.call(obj, k);

function bucket(hour) {
  if (hour >= 5 && hour < 8) return "dawn";
  if (hour >= 8 && hour < 17) return "day";
  if (hour >= 17 && hour < 19.5) return "dusk";
  return "night";
}

function localHour(ctx) {
  const minutes = Math.floor(ctx.time / 60000) + ctx.utc_offset; // whole minutes, as the M6 world did
  return (((minutes % 1440) + 1440) % 1440) / 60;
}

function applies(ev, when, flags) {
  if (Array.isArray(ev.times) && ev.times.indexOf(when) < 0) return false;
  const req = ev.requires || {};
  return Object.keys(req).every((k) => (own(flags, k) ? flags[k] : null) === req[k]); // unset reads as null, as in M6
}

function pick(pool, r) {
  const weights = pool.map((e) => Math.max(0.01, typeof e.weight === "number" ? e.weight : 1));
  let x = r * weights.reduce((a, w) => a + w, 0);
  for (let i = 0; i < pool.length; i++) {
    if (x < weights[i]) return pool[i];
    x -= weights[i];
  }
  return pool[pool.length - 1];
}

export function onTimer(state, input, ctx) {
  const flags = state.flags || {};
  let events;
  if (input.name !== "init") {
    // "init" (the element was placed or the plot started) only schedules the first event
    const when = bucket(localHour(ctx));
    const pool = (ctx.element.params.events || []).filter((e) => applies(e, when, flags));
    if (pool.length) {
      const ev = pick(pool, ctx.random());
      events = [{ text: ev.text, effect: ev.effect || "none" }];
    }
  }
  const after = Math.round((MIN_S + ctx.random() * (MAX_S - MIN_S)) * 1000);
  const out = { state: { flags, next: ctx.time + after }, timers: [{ after_ms: after, name: "tick" }] };
  if (events) out.events = events;
  return out;
}

export function onMessage(state, input, ctx) {
  // a misbehaving sender must not make this element fail (and be disabled): what does not fit is dropped
  const flags = Object.assign({}, state.flags || {});
  const msg = input.msg || {};
  const out = { flags };
  if (typeof state.next === "number") out.next = state.next;
  for (const key of Object.keys(msg)) {
    let v = msg[key];
    if (v !== null && typeof v === "object") continue; // flags hold scalars only
    const name = input.from + "." + key;
    if (Array.from(name).length > MAX_FLAG_NAME) continue;
    const had = own(flags, name);
    if (!had && Object.keys(flags).length >= MAX_FLAGS) continue;
    if (typeof v === "string") v = Array.from(v).slice(0, MAX_FLAG_TEXT).join(""); // never a lone surrogate
    const old = flags[name];
    flags[name] = v;
    if (utf8(JSON.stringify(out)) > BUDGET) {
      if (had) flags[name] = old;
      else delete flags[name];
    }
  }
  return { state: out };
}
