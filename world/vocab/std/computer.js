// std/computer@1: a screen with a title and some text. A mind's use of its sandbox computer is mirrored here
// through the `show` use (members only), so what the screen shows is part of the plot's state [W-3].
//
// Lengths count code points, as the use's argument schema does (never cut a surrogate pair: a lone surrogate
// has no canonical form and would fail the call). Terminal output can be mostly escapes (\u001b..., 6 bytes each
// in JSON), so the text is also cut to keep the state well under the genesis bound of 4096 bytes per element.

const MAX_TITLE = 60;
const MAX_TEXT = 800;
const BUDGET = 3800; // bytes of the state's JSON (UTF-8)

function cut(s, n) {
  const cps = Array.from(s);
  return cps.length > n ? cps.slice(0, n).join("") : s;
}

function utf8(s) {
  let n = 0;
  for (const ch of s) {
    const c = ch.codePointAt(0);
    n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4;
  }
  return n;
}

function screen(title, text) {
  const state = { on: true, title, text };
  if (utf8(JSON.stringify(state)) <= BUDGET) return state;
  const cps = Array.from(text);
  let lo = 0;
  let hi = cps.length; // the longest prefix that fits: lo fits, hi + 1 does not
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (utf8(JSON.stringify({ on: true, title, text: cps.slice(0, mid).join("") })) <= BUDGET) lo = mid;
    else hi = mid - 1;
  }
  return { on: true, title, text: cps.slice(0, lo).join("") };
}

export function onUse(state, input, ctx) {
  if (input.use !== "show") return { state };
  const args = input.args || {};
  const title = typeof args.title === "string" ? args.title : state.title;
  return { state: screen(cut(String(title || ""), MAX_TITLE), cut(String(args.text || ""), MAX_TEXT)) };
}
