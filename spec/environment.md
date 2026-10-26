# Modules

Everything outside a mind (time, its owner, other minds, a computer, a 3D room,
a microphone) is a **module**. The modules of one mind form its composition.
(Earlier versions said "environment module" or "environment"; the file name
and the `E-` ids keep that history.)

## Signatures

A module's signature is

```
sig MODULE = {
  name     : Name                      -- also the namespace of its actions and streams
  requires : [Module]                  -- functor parameters
  actions  : [Action(name, params-schema, description, confirm?)]
  streams  : [Stream(name, modality, overflow, wake?, interactive?)]
  instructions : Text                  -- stable usage notes, contributed to the context
  observe  : () -> Text                -- current state snapshot, contributed to the context
  start(ctx) / stop()
}
```

A module with parameters is a functor: `Social : (Identity) -> MODULE`. In the
reference implementation a functor is just a class whose constructor takes the
modules it depends on; no module type system is implemented.

- **[E-1]** Module, action and stream names are lowercase identifiers
  (`[a-z][a-z0-9_]*`) without a double underscore. Actions are addressed by
  qualified names `module.action`; on the wire to an LLM they are encoded as
  `module__action`.
- **[E-2]** Parallel composition `A ⊕ B` of independent modules has the union of
  their actions and streams. Two modules with the same name cannot be composed
  (namespace conflict).
- **[E-3]** The empty composition `∅` is the unit: `A ⊕ ∅ = ∅ ⊕ A = A`
  (same signature), and composition is associative.
- **[E-4]** A composition must contain every module that any member depends on;
  members start in dependency order (a DAG; cycles are rejected) and stop in
  reverse order.
- **[E-5]** Removing a module from a composition leaves a valid composition for
  the mind: the mind keeps running with the remaining modules (e.g. without the
  communication module, only time and user remain).
- **[E-6]** An action invocation returns a result to the mind; failures are
  returned as error results, not raised into the harness. Unknown actions
  produce an error result.
- **[E-7]** `instructions` must be deterministic for a given module
  configuration (it is part of the cached stable prefix); anything that changes
  over time belongs in `observe`.

Design note: the boundary between a mind and a module only establishes push
channels (perceptions in, actions out). A module receives nothing from the mind
but a `ModuleContext` (a push function, a clock, a state directory and a logger).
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
  run checks a composition without binding anything.
- **[E-9]** Modules can be plugged in and out while a mind runs (from the
  operator's config or the mind's genome). A change is applied only between
  wakes: the new composition is checked first, added modules start before
  removed ones stop, inbox and gate follow the new streams, and the mind is
  told what changed at its next wake. A change that does not compose or
  whose modules fail to start leaves the running composition untouched and is
  not retried until something changes.
- **[E-10]** Within one wake the set of tools and streams is fixed, so the
  transcript of a wake stays consistent (and provider-side caches and thinking
  blocks stay valid); changes made during a wake apply at the next boundary.

## The kernel's context module (R1)

- **[E-11]** The context organizer is part of the kernel. It appears in every
  composition as the module `context`, which provides the interface
  `context@1` (request a reorganization of the mind's context; read the
  current session's info) and the non-waking stream `reorganize`, and has no
  actions and no instructions. The mind adds it itself (it is not in the
  operator's module lists); hot-plugging never removes it and design changes
  cannot remove it. Modules that change what the context is made of (the
  design and self modules) may require it optionally to ask for a
  reorganization.
