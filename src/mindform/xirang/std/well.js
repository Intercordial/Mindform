// std/well@1: drawing water is an event the area notices.

const DRAWN = [
  "The bucket rattles down into the well and comes back up full of cold, clear water.",
  "The rope creaks on the pulley; a bucket of water comes up from the dark, dripping.",
];

export function onUse(state, input, ctx) {
  if (input.use !== "draw") return { state };
  const text = DRAWN[Math.floor(ctx.random() * DRAWN.length) % DRAWN.length];
  return { state, events: [{ text, effect: "draw" }] };
}
