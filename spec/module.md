# Module system

A mind is built from **modules**. The module system is the root that the three
layers share: the internal components (organizer, codec, LLM backends, router,
harness), the environments and the interaction layer are all modules of one
composition, in the sense of an ML-style module language.

```
Interface   = (name, major version, protocol?)        -- one capability, e.g. identity v1
Signature   = (name, version, kind, provides, requires, tunables
               [, actions, streams])                  -- what an instance looks like from outside; data
Functor     = id + result class + make(args)          -- type: requires -> provides
Instance    = a running Module: instance name, bindings, context, state directory
Composition = { instance name -> Instance }           -- requirements resolved to members; a DAG
Mind        = eval(Kernel ⊕ Organizer ⊕ Codec ⊕ LLM… ⊕ Router ⊕ Harness ⊕ Env…)
```

A functor's type is written like a function on signatures: `Social : (Identity) -> ENV`,
`Harness : (Kernel, Organizer, Codec, Router, Env*) -> HARNESS`, where `X*` is a `many`
requirement (all providers of `X`, possibly none). Functors are generative: every
application makes a new instance, and sharing is reference — one member bound into
several dependents. The mind is not a module but the **evaluator** of its composition:
it builds the kernel, derives the instance table from its configuration and genome,
applies the functors from the **catalog**, starts the members in dependency order and
runs the wake loop over them. There are no higher-order functors and no sharing
constraints; a functor's type is derived from its result class and never depends on
the values of its arguments.

Kernel members and the interfaces they provide and require (`env*`: all
environments; every `Env` provides `env v1` by its base class):

| Member | kind | provides | requires |
|---|---|---|---|
| `Kernel` | kernel | `kernel v1` (`KernelProto`) | — |
| `Organizer` | organizer | `organizer v1` | `kernel`, `env*` |
| `NativeCodec` / `MetaCodec` | codec | `codec v1` | — |
| `AnthropicBackend` / `DeepSeekBackend` / `FakeBackend` | llm | `llm v1` | — |
| `Router` | router | `router v1` | `llm*` (the route table picks instances) |
| `Harness` | harness | `harness v1` | `kernel`, `organizer`, `codec`, `router`, `env*` |
| `DesignEnv` | env | `env v1` | `kernel` |
| `WorldEnv` / `XirangEnv` | env | `env v1` | `identity` (xirang); `kernel` (optional, mirrors events) |
| other environments | env | `env v1` | as declared ([environment.md](environment.md)) |

The `kernel` interface is exactly the power of the design environment ([G-1]):
what `KernelProto` exposes is all a member can do to the mind that owns it.
Services outside any mind (the shared world, the relay, a gateway) are not
modules; they are constants in the functor's arguments.

- **[S-1]** A signature is data: name, version, kind, provided interfaces,
  required interfaces and tunables (an environment's also its actions and
  streams). It serializes deterministically (sorted keys, no timestamps or
  ids). The static signature is derived from the module class alone, without
  an instance; only actions and streams may depend on an instance's
  configuration.
- **[S-2]** A functor is a constructor with an id in a catalog. Its type is
  `requires -> provides`, derived from its result class. Applying a functor
  yields a new instance every time (generative); the same functor may be
  applied several times in one composition under different instance names.
- **[S-3]** A composition is a table from instance names to instances. Sharing
  is reference: a requirement is bound to exactly one member, found either
  as the unique provider of its interface or by an explicit binding, and one
  member may serve several dependents. An explicit binding is still subject
  to the version and structural checks of [E-8].
- **[S-4]** A `many` requirement is bound to all members that provide its
  interface, as a list sorted by instance name, possibly empty; every provider
  in it passes the structural check.
- **[S-5]** A mind is one composition: the kernel, organizer, codec, LLM
  backends, router, harness and the environments are members of the same
  composition, and the wake loop is its evaluator. Everything a member gets
  from the mind comes from its context or its bindings, and nothing else; the
  design environment's power is the `kernel` interface.
- **[S-6]** A plan (instance name -> functor id, plus explicit bindings) can be
  checked statically from the catalog alone — name conflicts, missing,
  ambiguous and wrong-version requirements, and dependency cycles — without
  instantiating any module. Checking a genome includes this step, so a plan
  that does not compose is rejected when it is proposed.
- **[S-7]** Hot-plug ([E-9]) applies to every member except the kernel, and
  still only at wake boundaries with the same checks and rollback; a change
  of codec is the replacement of one member.
- **[S-8]** A mind's composition can be reported deterministically at two
  levels: the functor catalog (types) and the current composition (instances
  with their bindings, start order, full signatures and genome version). The
  same configuration and genome give byte-identical output.
