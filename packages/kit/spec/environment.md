# Environment modules

Everything outside a mind (time, its owner, other minds, a computer, a 3D room,
a microphone) is an **environment module**. Modules are composed into the
environment of one mind.

## Signatures

A module's signature is

```
sig ENV = {
  name     : Name                      -- also the namespace of its actions and streams
  requires : [Module]                  -- functor parameters
  actions  : [Action(name, params-schema, description, confirm?)]
  streams  : [Stream(name, modality, overflow, wake?, interactive?)]
  instructions : Text                  -- stable usage notes, contributed to the context
  observe  : () -> Text                -- current state snapshot, contributed to the context
  start(ctx) / stop()
}
```

A module with parameters is a functor: `Social : (Identity) -> ENV`. Signatures,
functors, instances and compositions are defined for all of a mind's modules in
[module.md](module.md); environments are the modules with the port shape above
(actions in, perceptions out).

- **[E-1]** Module, action and stream names are lowercase identifiers
  (`[a-z][a-z0-9_]*`) without a double underscore. Actions are addressed by
  qualified names `module.action`; on the wire to an LLM they are encoded as
  `module__action`.
- **[E-2]** Parallel composition `A ⊕ B` of independent modules has the union of
  their actions and streams. Two modules with the same name cannot be composed
  (namespace conflict). (Lean: Mindform.members_distinct_names, Mindform.compose)
- **[E-3]** The empty composition `∅` is the unit: `A ⊕ ∅ = ∅ ⊕ A = A`
  (same signature), and composition is associative. (Lean: Mindform.compose_assoc, Mindform.compose_nil)
- **[E-4]** A composition must contain every module that any member depends on;
  members start in dependency order (a DAG; cycles are rejected) and stop in
  reverse order. (Lean: Mindform.order_after_deps, Mindform.order_complete)
- **[E-5]** Removing a module from a composition leaves a valid environment for
  the mind: the mind keeps running with the remaining modules (e.g. without the
  communication environment, only time and user remain). (Lean: Mindform.checkComp_remove_drop, Mindform.checkComp_remove)
- **[E-6]** An action invocation returns a result to the mind; failures are
  returned as error results, not raised into the harness. Unknown actions
  produce an error result.
- **[E-7]** `instructions` must be deterministic for a given module
  configuration (it is part of the cached stable prefix); anything that changes
  over time belongs in `observe`.

Design note: the boundary between a mind and a module only establishes push
channels (perceptions in, actions out). A module receives nothing from the mind
but an `EnvContext` (a push function, a clock, a state directory and a logger).
How a mind processes a modality (e.g. audio) is the mind's business, not the
module's.

## Signature types and hot-plug (M6)

- **[E-8]** Besides constructor injection, a module may declare required
  interfaces (name, major version, optionally a structural protocol) and
  provided interfaces. Forming a composition resolves every requirement to
  exactly one member that provides the same name and version and passes the
  structural check; a missing, ambiguous, wrong-version or structurally
  incompatible provider is a composition error, and an absent optional one is
  bound as nothing. Providers start before the modules bound to them. A dry
  run checks a composition without binding anything. A requirement declared
  `many` is instead bound to all providers of its interface, sorted by
  instance name, possibly none ([S-4]). An explicit binding names the member
  an instance's requirement is bound to; it replaces the search by interface
  but not the version and structural checks ([S-3]).
- **[E-9]** Environments can be plugged in and out while a mind runs (from the
  operator's config or the mind's genome). A change is applied only between
  wakes: the new composition is checked first, added modules start before
  removed ones stop, inbox and gate follow the new streams, and the mind is
  told what changed at its next wake. A change that does not compose or
  whose modules fail to start leaves the running composition untouched and is
  not retried until something changes. (Lean: Mindform.applyChange_refused, Mindform.applyChange_local)
- **[E-10]** Within one wake the set of tools and streams is fixed, so the
  transcript of a wake stays consistent (and provider-side caches and thinking
  blocks stay valid); changes made during a wake apply at the next boundary.
- **[E-11]** Every mind's kernel provides the interface `context@1`: ask for a
  reorganization of the mind's context (the next conversation starts a new
  session from the files instead of continuing), and read the current
  conversation session's info. The organizer keeps the session and the
  request; the kernel provides the interface because it requires nothing, so
  any module may require `context@1` without a dependency cycle (the organizer
  requires every environment). Modules that change what the context is made
  of (the design and self environments) require it optionally and ask for a
  reorganization after such a change.

