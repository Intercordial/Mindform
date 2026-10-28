# Module-to-module perception streams (draft)

> **Status: draft.** This document records agreed design for a milestone after
> M8 (it waits for the first audio environment) and may still be refined. It
> carries no ids; when it is implemented, its statements move to
> [module.md](../module.md) with conformance tests. This directory is not
> scanned by `tests/conformance/test_spec_coverage.py`. The choices behind it
> are recorded in `docs/DECISIONS.md` (2026-10-26, "M8 模块系统") and in
> `docs/design/M8.md` §7.

Some modules make perceptions out of other modules' perceptions: a transcriber
turns microphone utterances into text, a scene describer turns frames into
captions.

```
Transcriber : (Microphone) -> ENV     -- subscribes to microphone.utterances, emits transcriber.text
```

Today a module receives nothing from the mind but its context and its bindings
([S-5]), and every perception goes straight to the mind. A **subscription** is
the one addition: a declared, typed edge from one module's stream to another
module's input, resolved by the composition like any other dependency.

## Subscriptions

- A module may declare `subscribes`: a list of qualified stream names
  (`module.stream`). On start, the composition connects each named stream to
  the subscriber's `on_perception(p)`. The subscriber emits its own perceptions
  on its own streams, under its own namespace, like any environment.
- The mind still receives the original perceptions. A stream may be declared
  `internal`; its perceptions are then delivered only to subscribers and never
  reach the mind's inbox, gate or context. Overflow policies ([P-4]) apply per
  consumer: a slow subscriber loses perceptions by the stream's policy, never
  blocks the publisher, and never affects what the mind receives.
- A subscription is a dependency: the subscribed module must be a member of
  the composition and starts before the subscriber, under the same DAG rules
  as [E-4]. A subscription to an undeclared stream or to a module outside the
  composition is a composition error, and the static check of a plan ([S-6])
  reports it.

## Trust never upgrades

- A perception the subscriber emits carries a trust level ([P-3]) no higher
  than the lowest trust of the perceptions it was derived from. A transcriber
  listening to a stranger's voice produces stranger text, whatever its own
  `system` standing. An environment that emits from nothing (a clock, a
  heartbeat) keeps assigning trust itself.
- The derived perception records its provenance (the source perception ids),
  so the mind can see that `transcriber.text` came from `microphone.utterances`
  and the journal can follow a perception through the chain.

## Signature and report

- `subscribes` is part of the signature ([S-1]); the report of a composition
  ([S-8]) lists subscriptions as edges beside the bindings.
- Within one wake the set of subscriptions is fixed, like tools and streams
  ([E-10]); hot-plugging a subscriber or a publisher follows [S-7].

The implementation needs nothing beyond `rx.Stream`.
