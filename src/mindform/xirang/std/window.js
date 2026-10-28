// std/window@1: a window or sliding door that is open or closed.

export function onUse(state, input, ctx) {
  if (input.use === "open") return { state: { open: true } };
  if (input.use === "close") return { state: { open: false } };
  return { state };
}
