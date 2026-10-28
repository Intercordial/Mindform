import Lean
import Mindform

/-!
# Axioms of every theorem of the Lean spec

Run with `lake env lean scripts/Axioms.lean` (from `spec/lean/`; `scripts/lean_check.sh` does).
Prints one line per theorem of the `Mindform` namespace: its name and the axioms its proof
depends on (`propext`, `Classical.choice`, `Quot.sound` are Lean's own; anything else — a
`sorryAx`, or an axiom the spec declares such as the signature abstraction — is listed by name).
-/

open Lean

def isTheorem : ConstantInfo → Bool
  | .thmInfo _ => true
  | _ => false

/-- Theorems Lean generates for inductives and definitions (`inj`, `sizeOf_spec`, equation lemmas, ...). -/
def generated (n : Name) : Bool :=
  match n with
  | .str _ last =>
    ["inj", "injEq", "sizeOf_spec", "eq_def", "ofNat_ctorIdx", "eq_unfold"].contains last ||
      last.startsWith "eq_" || last.startsWith "match_" || last.startsWith "proof_" ||
      n.components.any fun c => c.toString.startsWith "brecOn"
  | _ => true

def main : IO Unit := do
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := `Mindform }] {} 0
  let all : Array (Name × ConstantInfo) := env.constants.fold (fun acc n c => acc.push (n, c)) #[]
  let names := all.filterMap fun (n, c) =>
    if n.getRoot == `Mindform && isTheorem c && !n.isInternal && !generated n then some n else none
  let names := names.qsort (fun a b => a.toString < b.toString)
  let mut declared : Array Name := #[]
  for (n, c) in all do
    if n.getRoot == `Mindform then
      if let .axiomInfo _ := c then declared := declared.push n
  IO.println s!"theorems: {names.size}"
  let ctx : Core.Context := { fileName := "Axioms.lean", fileMap := default }
  for n in names do
    let (axioms, _) ← (collectAxioms n : CoreM (Array Name)).toIO ctx { env }
    let axioms := axioms.qsort (fun a b => a.toString < b.toString)
    IO.println s!"{n}: {axioms.toList.map (·.toString)}"
  IO.println s!"declared axioms: {(declared.qsort (fun a b => a.toString < b.toString)).toList.map (·.toString)}"
