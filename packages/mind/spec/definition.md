# The definition language: a mind as the fixed point of its definition

```
type     τ ::= I | τ & τ | list[τ] | dict[str, τ] | Fn[[τ, …], τ] | Mind | Self | str | int | float | bool
def      D ::= def f(x: τ, …) -> τ:  (x = e)*  return e
program  P ::= D*  ending with  def mind(me: Self) -> Mind
the mind = fix(mind)       mind : Fn[Self, Mind]
```

A mind's design is a program. Its last def, `mind`, says what the mind is
made of given the mind itself (`me`); the kernel takes its fixed point. The
kernel and the action codec are part of every mind and are not written in the
program; everything else that makes up the mind is: its environments, its
organizer and its policy, its harness, its LLM backends and route parameters,
explicit instances and bindings, and the functors it defines for itself.
Functors are values: a catalog functor or a def named without arguments has a
type `Fn[...]` and may be passed to another def, which applies it.

Interface types are written in CamelCase of the interface name (`identity` is
`Identity`, `kernel.events` is `KernelEvents`, `llm` is `LLM`). Built-ins:
`compose(envs=…, organizer=…, harness=…, llm={route: backend}, params=…)`
builds a mind; `extend(m, add=…, remove=…, tune={"instance.parameter": v},
organizer=…, harness=…, llm=…, params=…)` updates one; `operator(me)` is the
operator's design; `blob("sha256:…")` is a content-addressed text (an
organizer policy).

- **[D-1]** A design is a program in a subset of Python that is parsed and
  never executed: only `def`s with annotated parameters and result, whose
  bodies are single-assignment bindings and a final `return`; expressions are
  names, calls of names, literals (strings, finite numbers, booleans, None),
  lists (with `*` unpacking) and dictionaries with string keys. Anything else
  is refused with its line and column. A program is stored in its canonical
  form (`ast.unparse`), which is deterministic; comments are dropped,
  docstrings kept. (Lean: Mindform.Definition.Program)
- **[D-2]** Every def is type-checked against its annotations before anything
  is evaluated. A module's type is the set of interfaces it provides; a
  module providing more is a subtype (`Identity & Env <= Env`); functor types
  are contravariant in their parameters and covariant in their results; lists
  and dicts are covariant; `int <= float`. A catalog functor's type is derived
  from its result class: its positional parameters are its requirements on
  environment interfaces in declaration order; requirements on the kernel's
  and the kernel members' interfaces and `many` requirements are resolved
  implicitly; the mind's own interface (`mind`) is always explicit. Keyword
  arguments are the functor's settable parameters and `name` (the instance
  name). A type error names the line, the column, what was expected and what
  was given. (Lean: Mindform.Definition.sub, Mindform.Definition.sub_trans, Mindform.Definition.FunctorType.fnTy, Mindform.Definition.check)
- **[D-3]** There is no recursion: a def may refer only to defs above it, and
  not to itself; there are no loops or conditionals; the size of a program is
  bounded (12 000 characters, 32 defs, nesting depth 32, 64 members, 128
  items in a list, 256 functor applications, 50 000 evaluation steps).
  Evaluation therefore terminates. The only fixed point is the one the kernel
  takes of `mind`.
- **[D-4]** Evaluating `mind(me)` yields a plan: the members by instance name
  (functor, the parameters set, the explicit bindings), the LLM routes and
  their parameters. Every application of a functor is a new instance
  (generative); a value bound with `x = …` and used twice is one instance
  (sharing is reference); a module passed as a positional argument is an
  explicit binding and a member of the mind; an omitted requirement is
  resolved by interface in the composition ([S-3]). Two programs with the
  same plan are the same design. (Lean: Mindform.Definition.buildPlan, Mindform.Definition.eval_deterministic)
- **[D-5]** `me` is the mind itself, of type `Self`; `Mind` is the type of a
  description of what a mind is made of (`compose`, `extend`, `operator`).
  `Self` may only be passed on — to `design` (the fixed point), to `operator`
  and to defs whose parameter is `Self` — and never returned, listed, stored
  in a dictionary or extended. A mind has at most one member bound to `me`,
  the design environment (none only when its operator gave it no design
  environment: then the fixed point is trivial and the mind cannot redesign
  itself); a design with two is refused. (Lean: Mindform.Definition.checkDef)
- **[D-6]** Safe recursion: the knot is tied when the composition binds
  `design` to the kernel's `mind` interface; until the composition has
  started, that interface refuses every call. Nothing reads the mind's own
  design while the mind is being built.
- **[D-7]** Stages: a committed definition takes effect at the next wake
  boundary, where the mind replaces, adds, removes and tunes members to match
  its plan; within a wake, `me` is the stage in effect, and the committed one
  is reported as pending. A stage that cannot be applied rolls back ([G-4]).
- **[D-8]** A design stays within the operator's bounds: environment functors
  only from the instances the operator listed (`envs.enabled ∪ envs.available`),
  at most a set number of instances per functor (one by default); an
  operator's instance name only with its declared functor and only when
  listed; `time`, `user`, `self` and `design` present by name and functor;
  parameters only those a functor declares settable, within their bounds
  (the rest is fixed by the operator); LLM models from a per-route white list;
  route parameters only from a white list of keys and only lower than the
  operator's (`effort` in its order, `max_tokens` down to a floor). A
  proposal outside the bounds is refused with the reason.
- **[D-10]** What a stored design names but this run or the operator's
  current configuration does not allow — a functor this run lacks, a value
  outside bounds the operator has since tightened, a model this profile does
  not allow — is skipped with a note to the mind (a member left out together
  with the members bound to it, a value back to its default, the route's
  configured model used instead); the stored version is unchanged. A design
  that no longer has its pinned members is an error and is rolled back
  ([G-4]).
- **[D-9]** `operator(me)` is the operator's current configuration as a
  program: the enabled instances in order (an instance whose name is not its
  functor is written `functor(name=...)`, `design` takes `me`), the organizer,
  the harness, and the routes' backends (one instance per distinct backend
  spec); the operator's explicit bindings as `extend(..., bind=...)`. What the
  operator fixes for an instance is applied when it is built, not written in
  the program. A definition that refers to `operator(me)` follows the
  operator's changes at the next wake boundary. (Lean: Mindform.Definition.operatorProgram, Mindform.Definition.v0_is_operator)
