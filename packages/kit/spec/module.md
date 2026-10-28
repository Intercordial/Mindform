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
several dependents. A mind is the fixed point of its **definition**, a program in the
definition language ([definition.md](../../mind/spec/definition.md)), where functors are values: a def
may take a functor (`Fn[A, B]`) and apply it, which makes the module language
higher-order. The runtime is the **evaluator**: it builds the kernel, evaluates the
definition to a plan (the instance table), applies the functors from the **catalog**,
ties the knot (`design(me)` bound to the kernel's `mind` interface), starts the members
in dependency order and runs the wake loop over them. There are no sharing
constraints; a catalog functor's type is derived from its result class and never
depends on the values of its arguments.

Kernel members and the interfaces they provide and require (`env*`: all
environments; every `Env` provides `env v1` by its base class):

| Member | kind | provides | requires |
|---|---|---|---|
| `Kernel` | kernel | `kernel.events v1` (`KernelEvents`), `kernel.services v1` (`KernelServices`), `mind v1` (`MindSelf`), `context v1` (`ContextService`) | — |
| `Organizer` | organizer | `organizer v1` | `kernel.services`, `env*` |
| `MetaCodec` | codec | `codec v1` | — |
| `AnthropicBackend` / `DeepSeekBackend` / `FakeBackend` | llm | `llm v1` | — |
| `Router` | router | `router v1` | `llm*` (the route table picks instances) |
| `Harness` | harness | `harness v1` | `kernel.services`, `kernel.events`, `organizer`, `codec`, `router`, `env*` |
| `DesignEnv` | env | `env v1` | `mind`, `context` |
| `XirangEnv` | env | `env v1` | `identity`; `kernel.events` (optional, mirrors events) |
| other environments | env | `env v1` | as declared ([environment.md](environment.md)) |

The kernel is one member with four interfaces, each the power one kind of
member needs and nothing more: `kernel.events` is the mind's status / thought /
action event stream (what a presentation layer mirrors); `kernel.services` is
what running a wake needs (the mind's name, clock, ontology, history, journal,
ledger, read access to its settings, the wake in progress); `mind` is the
mind's own definition and what may be done with it (the stored versions, the
design space and its bounds, propose / trial / commit / rollback, the members'
signatures; [design.md](../../mind/spec/design.md)); `context` is the context service a module
uses to offer segments ([O-9]). The `mind` interface is exactly the power of
the design environment ([G-1]): what `MindSelf` exposes is all the mind can do
to its own design. No interface hands a member the mutable configuration or
another member. Services outside any mind (the registry and plot servers of
the shared world, the relay, the owner's window) are not modules; they are
constants in the functor's arguments.
The kernel members' instance names (`kernel`, `organizer`, `codec`, `router`,
`harness`, `llm` / `llm_*`) are reserved for members of those kinds.

- **[S-1]** A signature is data: name, version, kind, provided interfaces,
  required interfaces and tunables (an environment's also its actions and
  streams). It serializes deterministically (sorted keys, no timestamps or
  ids). The static signature is derived from the module class alone, without
  an instance; only actions and streams may depend on an instance's
  configuration. (Lean-def: Mindform.Signature)
- **[S-2]** A functor is a constructor with an id in a catalog. Its type is
  `requires -> provides`, derived from its result class. Applying a functor
  yields a new instance every time (generative); the same functor may be
  applied several times in one composition under different instance names. (Lean-def: Mindform.FunctorType, Mindform.Catalog)
- **[S-3]** A composition is a table from instance names to instances. Sharing
  is reference: a requirement is bound to exactly one member, found either
  as the unique provider of its interface or by an explicit binding, and one
  member may serve several dependents. An explicit binding is still subject
  to the version and structural checks of [E-8]. (Lean: Mindform.resolveReq, Mindform.resolveReq_ok_iff, Mindform.reservedKind)
- **[S-4]** A `many` requirement is bound to all members that provide its
  interface, as a list sorted by instance name, possibly empty; every provider
  in it passes the structural check. (Lean: Mindform.resolveReq_ok_iff, Mindform.fitsOf)
- **[S-5]** A mind is one composition: the kernel, organizer, codec, LLM
  backends, router, harness and the environments are members of the same
  composition, which is the fixed point of the mind's definition ([D-5]),
  and the wake loop is its evaluator. Everything a member gets from the mind
  comes from its context or its bindings, and nothing else; the design
  environment's power is the `mind` interface, bound to `me`. (Lean: Mindform.Definition.me_bound_to_kernel, Mindform.kernelSig, Mindform.operatorPlan, Mindform.Definition.housePlan)
- **[S-6]** A plan (instance name -> functor id, plus explicit bindings) can be
  checked statically from the catalog alone — name conflicts, missing,
  ambiguous and wrong-version requirements, and dependency cycles — without
  instantiating any module. Checking a genome includes this step, so a plan
  that does not compose is rejected when it is proposed. (Lean: Mindform.members_distinct_names, Mindform.order_after_deps, Mindform.Plan.check, Mindform.Plan.order)
- **[S-7]** Hot-plug ([E-9]) applies to every member except the kernel, and
  still only at wake boundaries with the same checks and rollback; a change
  of a member's arguments (a model, a route table, an instance's settings) is
  the replacement of that one member. A refused or failed change leaves every
  member and every binding as it was: a composition binds its members all or
  nothing, after every member accepted its providers. (Lean: Mindform.applyChange_refused, Mindform.applyChange_local)
- **[S-8]** A mind's composition can be reported deterministically at two
  levels: the functor catalog (types) and the current composition (instances
  with their bindings, start order, full signatures and genome version). The
  same configuration and genome give byte-identical output. (The evidence is the golden set
  `testdata/lean_golden/modules_golden.json`: the static check is a pure function in Lean, and Python's
  report agrees with it case by case; determinism is not a Lean theorem.)

## Packages, loading, checking, distribution and remote modules (M11)

A **module package** is a directory: the manifest `module.toml`, the Python
package its `entry` points into and, optionally, the package's own `tests/`.
Builtin functors have no manifest; `mindform module manifest <id>` generates one
from any registered functor as the starting point of a package. The operator's
packages live in `var/modules/<id>/` (a house-level directory) or behind the
entry-point group `mindform.modules`; `mindform module list | check | manifest |
publish | install` are the commands over them.

- **[S-9]** A module package is a manifest plus files. The manifest declares
  the functor's id, semantic version, kind, entry (and optional `make`), the
  configuration keys it reads, the house services it takes, the capabilities
  it needs (`network`, `subprocess`, `docker`, `files`), how it is hosted, and
  a required `[signature]` table restating the result class's static signature
  (provides and requires), so a tool can read a package's type without
  importing Python. Loading imports the entry, requires a `Module` subclass of
  the declared kind, and refuses the package when the restatement differs from
  `cls.static_signature()`. Loading executes the package's import with the
  house's privileges: an in-process package is trusted code once it is
  registered, and the capability declarations are what the operator reviews,
  not what confines it.
- **[S-10]** The catalog is the builtins plus the sources loaded in a fixed
  order — builtins, then entry points, then `var/modules/` — and a later source
  never shadows an earlier one: a functor id already registered is refused.
  Every functor records its origin (`builtin`, a package path or an entry
  point) and its manifest. A package that needs capabilities beyond those the
  operator allowed (`allowed.toml` next to the package, plus the operator's
  `--allow`) is not registered but reported; `allowed.toml` is a review record,
  not a sandbox. One package's failure — any exception raised by the import,
  a `sys.exit()` included — is a `LoadReport` that affects neither the other
  sources nor the start of a mind.
- **[S-11]** `mindform module check <id | path>` checks a package level by
  level and stops at the first failure: (1) manifest — fields, semver, kind,
  an id free in the catalog (a package loaded from the very directory being
  checked is itself, not a conflict), the declared against the allowed
  capabilities; (2) import — the entry imports, the class has the declared
  kind, and the functor applied to inert arguments builds an instance of it
  (inertness by convention; the configuration keys it reads are recorded);
  (3) signature — the restatement equals the static signature; (4)
  composition — a static check and an instance-level dry run next to the
  pinned kernel (time, user, self, design and the kernel members); (5) tests —
  the package's own `tests/` under pytest in a subprocess, only on request.
  Levels 2–5 execute the package's code (its import, its constructor, its
  tests). The result is data with a text form.
- **[S-12]** Distribution: `mindform module publish` archives a package
  addressed by the hash of its `package.json` listing (paths, sizes, sha256,
  the manifest, the author's key), which the author signs with purpose
  `module_package`; the index (`index.json`) is signed by its publisher with
  purpose `module_index`, and an existing index is extended only by the key
  that signed it. `mindform module install` accepts only publishers in the
  operator's trusted list (`var/modules/trusted.toml`, by default the owner's
  key alone), verifies the index signature, the archive's hash and the
  author's signature before unpacking, imports and executes nothing before
  verification, writes `allowed.toml` from the operator's choice and then runs
  check levels 1–4 in a fresh interpreter (these execute the verified
  package's code); a failure at any step leaves no file of the package behind
  (`var/modules/` and `trusted.toml` may have been created).
- **[S-13]** An out-of-process module (`[host] out_of_process = true`) has the
  type its manifest's `[signature]` restates (the mind never imports its class)
  and in v1 may have no requirements. It exchanges signature, actions,
  observations, instructions and perceptions with the mind only through the
  module host protocol — JSON lines over the child process's stdio: `start`,
  `signature`, `instructions`, `observe`, `act`, `tune`, `stop` from the mind,
  each carrying `now`; `reply` and `emit` from the module — and a perception
  it emits carries a trust no higher than the manifest declares (default
  `system`), never `owner`. The module reads only the configuration keys its
  manifest declares in `[config]`: those are the values `start` carries. The
  mind validates the child's signature before using it and refuses a child
  whose signature is malformed; a reply not within the host timeout, a line
  over the limit or a line that is not JSON is a protocol failure that fails
  the calls in flight and kills the child. The child's failure becomes an
  error result of the action or stops that member, and never stops the mind.
- **[S-14]** The report has a schema 2: the catalog with every functor's
  origin, the packages' load reports, the house services and, per mind, the
  composition, its static plan with the explicit binds, the definition in
  effect and `definitions` — the static plan of every stored version of the
  mind's definition (version 0 the operator's design), each evaluated under
  the run's configuration, nothing instantiated; the same configuration and
  stored versions give byte-identical output, and one mind's failure is
  reported in its place.
  The static resolution of the tool's client-side engine and of the reference
  implementation agree verbatim on a shared golden set
  (`testdata/lean_golden/modules_golden.json`, generated by Lean with `lake exe golden`
  and checked by the Python and the node tests; Python's own generator,
  `testdata/modules_golden.json`, must agree with it on every shared case) that
  covers every error kind (`name`, `reserved`, `missing`, `ambiguous`, `version`,
  `bind`, `cycle`) and the binding forms. (Lean-def: Mindform.Failure.kind)
- **[S-15]** The module site (`mindform modules serve`, `mindform modules
  export`) is read-only: its report and API (`/modules.json`, `/api/*`,
  `/events`) describe minds and packages and change nothing of them, and
  `POST /api/check` is the static check of [S-6] on data — the plan typed over
  the site's catalog, nothing instantiated — so its result is what
  `Composite.check` / `Composite.resolve_plan` say of that plan (the report's
  `check_plan` form; a functor id the catalog lacks is the `unknown` kind).
  Every mind of the report says its `source`: `home` (planned from its files)
  or `house` (the live composition of a running house, which wins over the
  home entry of the same name); a source that cannot be reached degrades the
  report and is told in `sources` and on `/events`, it never fails the site.
  Access from anything but a loopback bind is behind the Gateway's guard of
  [W-10] (the token, same origin, allowed host names, forwarded headers
  believed only from a loopback peer). An exported site is self-contained:
  every page embeds its report and makes no external request.
