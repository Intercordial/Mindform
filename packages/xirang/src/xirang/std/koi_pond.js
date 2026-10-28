// std/koi_pond@1: feeding the koi is an event the area notices; renderers show the "feed" effect.

const FED = [
  "The koi crowd to the surface, mouths open, and snap up the food.",
  "A swirl of orange and white: the koi rush in and the food is gone in a moment.",
  "The black koi gets there first; the others jostle behind it for the last crumbs.",
];

export function onUse(state, input, ctx) {
  if (input.use !== "feed") return { state };
  const text = FED[Math.floor(ctx.random() * FED.length) % FED.length];
  return { state, events: [{ text, effect: "feed" }] };
}
