# The design environment: a mind redesigns itself

```
mind   : Fn[Self, Mind]                   -- the definition (spec/definition.md)
me     = fix(mind)                        -- the mind; the kernel ties the knot
design : Fn[Self, Env]                    -- the one member bound to `me`
propose: definition -> definition         -- checked, dry-run, returned in canonical form
trial  : Fn[Fn[Self, Mind], Report]       -- the proposal and the current design on an isolated clone
commit : definition -> next stage         -- in effect from the next wake boundary
```

The kernel (constitution, trust gate, budget, keys, sandbox policy, the action
codec, the kernel's interfaces including `context` [E-11]) is fixed by the
operator, and so are the bounds ([D-8]). Within them, a mind's design is its
definition: which environments it has, their parameters, its organizer, its
harness and models, and the functors it writes for itself. Because `design`
is one of the members the definition yields, the power to redesign is itself
part of what is redesigned; the operator pins it, so redesign stays
reachable.

- **[G-1]** A mind's design is a stored definition ([D-1]): versions in
  `genome/`, version 0 being `return operator(me)`. Every version stays within
  the operator's bounds ([D-8]); the operator's later changes take effect under
  a definition that refers to `operator(me)` ([D-9]), and what a run lacks is
  skipped with a note ([D-10]). (Lean: Mindform.Definition.v0_is_operator, Mindform.Definition.me_bound_to_kernel, Mindform.Definition.v0)
- **[G-2]** A design change is proposed — a whole definition, or a short
  change (add, remove, tune, bind, a new organizer policy) turned into one —
  checked (syntax, types, bounds, the organizer policy, the composition's
  types) and dry-run (the new composition built without starting it, a
  context rendered with its organizer policy; added, removed, rebuilt and
  tuned members, sizes and cache effects reported), and returned in canonical
  form before it can be committed. A commit stores it as the next version
  (with its organizer policy as a content-addressed blob) and it applies at
  the next wake boundary; any earlier version can be restored as a new
  version. Commits are limited per day by the kernel.
- **[G-3]** Design commits, rollbacks and trials are refused in wakes caused
  only by others (partners, strangers): the mind redesigns itself on its own
  initiative or with its owner.
- **[G-4]** A committed design that cannot be applied (it does not compose or a
  module fails to start) rolls back automatically to the last applied design,
  and the mind is told why.
- **[G-5]** The stored versions and the organizer policy are read-only to the
  mind's file access (`organizer.toml` mirrors the policy of the stage in
  effect, written at wake boundaries): the design environment is the only way
  to change them.
- **[G-6]** A trial takes a proposed definition to its fixed point as an
  isolated clone (members built anew, never started) and runs it next to the
  design in effect on a few probe situations (the owner, a heartbeat, a
  partner, or the mind's own), one model step each on each design's
  background route. Nothing leaves the clone: actions are decoded and
  type-checked but not executed, no perception is emitted, no episode or
  history is written; the calls are journaled as trials and charged to the
  budget, with a cap per trial and a daily limit.
