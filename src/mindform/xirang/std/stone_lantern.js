// std/stone_lantern@1: lit or not. The elements in params.notify are told {lit} whenever that changes, and once
// when the lantern starts (timer "init"), so that, e.g., ambient events can depend on it.

function tell(ctx, lit) {
  const targets = (ctx.element.params && ctx.element.params.notify) || [];
  return targets.map((to) => ({ to, msg: { lit } }));
}

export function onUse(state, input, ctx) {
  const was = state.lit === true;
  const lit = input.use === "light" ? true : input.use === "douse" ? false : was;
  const out = { state: { lit } };
  if (lit !== was) out.send = tell(ctx, lit);
  return out;
}

export function onTimer(state, input, ctx) {
  const lit = state.lit === true;
  if (input.name !== "init") return { state: { lit } };
  return { state: { lit }, send: tell(ctx, lit) };
}
