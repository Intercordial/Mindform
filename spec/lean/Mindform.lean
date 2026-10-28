import Mindform.Module
import Mindform.Definition
import Mindform.Canon
import Mindform.Xirang.Registry
import Mindform.Xirang.Plot

/-!
# Mindform — the Lean specification (M12)

* `Mindform.Module` — the module system: signatures, functor types, plans, resolution, the dependency order,
  removing and replacing members, the kernel and the fixed point ([S-1]..[S-7], [E-2]..[E-5], [E-9]).
* `Mindform.Definition` — the definition language: types and subtyping, programs, the type check, evaluation to
  a plan, the initial definition and the migration of old genomes ([D-1]..[D-5], [D-9]).
* `Mindform.Canon` — canonical JSON, digests and domain-separated signing (wave L2).
* `Mindform.Xirang.Registry` — the registry state machine and the land rules (wave L2).

Each file opens with a "Definitions and theorems" index; `scripts/lean_check.sh` builds everything and lists
the axioms every theorem depends on.
-/
