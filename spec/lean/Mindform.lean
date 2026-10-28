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
* `Mindform.Canon` — canonical JSON (its encoding proved injective, `canonical_injective`), SHA-256 digests,
  domain-separated signing and the scoped key capabilities ([X-4], [I-9], [I-18]).
* `Mindform.Xirang.Registry` — the registry: records, genesis, the state machine and the land rules
  ([X-2], [X-9]..[X-14], [X-32], [X-37], [X-38]).
* `Mindform.Xirang.Plot` — the plot protocol: sessions, signed actions, grants and roles (wave L3).

Each file opens with a "Definitions and theorems" index; `scripts/lean_check.sh` builds everything and lists
the axioms every theorem depends on. No theorem uses `sorry`; the only axioms beyond Lean's own are the two
cryptographic ones of `Mindform.Canon`: `verify_sound` (a verified signature is the holder's signature over
exactly that text) and `sign_keys_disjoint` (different keys never produce the same signature). What is *not*
proved is listed in each file's index (`Mindform.Definition`: no progress / preservation for the evaluator, no
fuel-sufficiency theorem).
-/
