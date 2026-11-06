/-!
# The Mindform module system, as a Lean 4 model (the master)

This file is the master copy of the module system. Decisions are taken here first;
`packages/kit/spec/module.md` ([S-1]..[S-7]), `packages/kit/spec/environment.md`
([E-8]), R2 §2.3, `spec/lean/Mindform/Module.lean`, the Python, the golden set and
the web engine are redone from it. Core Lean only (no Mathlib);
`lean docs/design/ModuleSystem.lean` checks it.

## Decisions (2026-11-04)

* **D1 Explicit binding only.** A requirement is bound to the member the definition
  names for it, and to nothing else: resolution never searches the composition by
  interface. An optional requirement nobody names stays unbound. The named member must
  provide the interface at the required major version. So `ambiguous` is gone, adding
  a member never changes or breaks another member's bindings (`resolveMember_append`),
  and the stored definition states every edge (`resolveReq_written`).
* **D2 No `many`.** The organizer and the harness see the mind's environments, and the
  router the mind's LLM routes, because the shape of a mind gives them those positions
  (`Plan`), not through a requirement. Organizer and harness see one and the same list
  by construction (`Wiring.envs`).
* **D3 Kernel interfaces are context.** `kernel.events`, `kernel.services` and `context`
  reach every member through its module context, never through a requirement; a
  catalog functor that requires one is malformed (`Catalog.wellFormed`). `mind` stays a
  requirement, bound to the kernel by name: `design(me)`, the fixed point.
* **D4 Search is a writing aid.** Finding the unique provider of an interface
  (`suggest`) is what the generator of the operator's design and the shorthand of
  `propose` do when they write a definition. What they write is explicit; the check
  reads only what is written and never calls `suggest`.

Consequences: in the house's catalog only environments have requirements; the static
check is the type check of function application; in `Fn[A?, B]` the `?` only means
"this dependency is optional" (R2's omittable parameters are gone).

## To redo from this file

* `module.md`: [S-3] (no search), [S-4] (removed), [S-5] (positions), [S-6] (failure
  kinds); `environment.md` [E-8]; R2 §2.3 (parameters, `?`).
* Python: `Requirement.many`, resolution in `env/compose.py`, kernel interfaces moved to
  `ModuleContext`, `definition/` (no omitted arguments; `operator(me)` and `propose`'s
  shorthand write the bindings), stored definitions with omitted arguments migrated.
* `report.py` fixtures, the golden set, the web engine, `spec/lean/Mindform/Module.lean`.

## Open

* Kind: the codec (always `meta`) and the router (made from the routes) are made by the
  kernel, not chosen by any definition; whether they stay kinds of their own.
  `docs/design/AgentProtocol.md` (draft) proposes removing Kind altogether: a mind is a
  runtime, one agent and environments, and only environments are composed ([AP-1]..[AP-4]).

## Vocabulary

* an **interface** is a named, versioned capability — the atom of signature types;
* a **signature** is what an instance looks like from outside: its kind, what it
  provides and what it requires ([S-1]);
* a **functor** is a named constructor whose type is `requires -> provides`, derived
  from its result class ([S-2]); applying it yields a fresh instance (generative);
* a **plan** is the canonical form of a definition: the shape of a mind with its
  positions filled, every environment with the members it names for its requirements;
* **resolution** reads those names and checks them; it never chooses ([S-3], D1);
* the **mind** is one composition whose kernel provides the `mind` interface that its
  own design environment requires: the fixed point `Mind = fix mind` ([S-5], R2).
-/

namespace Mindform

/-! ## Interfaces, requirements, signatures -/

/-- A named, versioned capability; `version` is the major version, the only one that
matters for matching. -/
structure Interface where
  name : String
  version : Nat := 1
deriving DecidableEq, Repr

/-- What a module needs from the composition: one member providing `iface`, named by
the definition (D1). An optional requirement may be left unnamed. -/
structure Requirement where
  iface : Interface
  optional : Bool := false
deriving DecidableEq, Repr

/-- The kinds of member a mind is made of ([S-5]). Each kind but `env` is a position
of the mind's shape (`Plan`); environments are the members that face the world. -/
inductive Kind where
  /-- The mind itself: inbox, trust gate, wakes, episodes; it carries the context every
  member gets (events, services, `context`) and provides `mind`. One per mind, named
  `kernel`, never replaced ([S-7]). -/
  | kernel
  /-- Builds each wake's context from the environments' perceptions (its policy is
  `organizer.toml`). -/
  | organizer
  /-- The action encoding: how the environments' actions become the LLM's tools and its
  calls become actions again (`meta`: one call tool). -/
  | codec
  /-- An LLM backend. -/
  | llm
  /-- Which backend serves a wake, by route (interactive, background). -/
  | router
  /-- The tool loop of one wake. -/
  | harness
  /-- An environment: pushes perceptions, exposes actions. -/
  | env
deriving DecidableEq, Repr

/-- A signature: data, derived from a module class without an instance ([S-1]).
Actions, streams and tunables are left out: they do not take part in resolution. -/
structure Signature where
  kind : Kind
  provides : List Interface
  requires : List Requirement
deriving Repr

/-- The type of a functor: `requires -> provides` ([S-2]). It *is* the static
signature; naming it is what lets a plan be checked without instantiating. -/
abbrev FunctorType := Signature

/-- A catalog: functor ids and their types. -/
structure Catalog where
  functors : List (String × FunctorType)

def Catalog.lookup (c : Catalog) (id : String) : Option FunctorType :=
  (c.functors.find? (·.1 == id)).map (·.2)

def env : Interface := ⟨"env", 1⟩
def identity : Interface := ⟨"identity", 1⟩
def kernelEvents : Interface := ⟨"kernel.events", 1⟩
def kernelServices : Interface := ⟨"kernel.services", 1⟩
def context : Interface := ⟨"context", 1⟩
/-- `mind v1`: the mind's own definition and what may be done with it — exactly the
power of the design environment ([G-1]). The kernel provides it; `Self` in the
definition language names the member that provides it. -/
def mindI : Interface := ⟨"mind", 1⟩

/-- What every member's context carries (D3); no requirement may name these. -/
def contextIfaces : List Interface := [kernelEvents, kernelServices, context]

/-- A well-formed catalog: every functor provides something, and no functor requires
what the context carries (D3). -/
def Catalog.wellFormed (c : Catalog) : Bool :=
  c.functors.all fun (_, t) =>
    !t.provides.isEmpty && t.requires.all fun r => !contextIfaces.contains r.iface

/-! ## Plans: the shape of a mind ([S-3], [S-5], D2) -/

/-- An environment in a definition's canonical form: its instance name, its functor,
and for each requirement the member the definition names (interface name -> instance
name). The arguments of `social(idn)` are exactly `binds`. -/
structure Inst where
  name : String
  functor : String
  binds : List (String × String) := []
deriving Repr

/-- A plan: the canonical form of a definition. The positions are the mind's shape;
the kernel is always there, named `kernel`: it is the `me` of the definition. The codec
and the router are the kernel's (R2: `compose` has no position for them): the codec is
`meta`, the router is made from `routes`. -/
structure Plan where
  envs : List Inst
  organizer : String := "organizer"
  harness : String := "harness"
  codec : String := "meta"
  /-- the LLM backends: instance name (`llm` or `llm_<route>`) -> functor id -/
  llms : List (String × String)
  /-- the router's table: route -> LLM instance name -/
  routes : List (String × String)
deriving Repr

/-- A member of a composition: an instance name, its signature and the names it was
given for its requirements. -/
structure Member where
  name : String
  sig : Signature
  binds : List (String × String) := []

/-- Parallel composition is a list of members ([E-2]). -/
abbrev Composition := List Member

/-- `A ∥ B`: the union of independent members ([E-2]; the spec writes `A ⊕ B`, which
Lean reserves for `Sum`). -/
def compose (a b : Composition) : Composition := a ++ b

infixl:65 " ∥ " => compose

/-- The empty composition is the unit ([E-3]). -/
theorem compose_nil (a : Composition) : a ∥ [] = a := List.append_nil a

theorem nil_compose (a : Composition) : [] ∥ a = a := List.nil_append a

/-- Composition is associative ([E-3]). -/
theorem compose_assoc (a b c : Composition) : (a ∥ b) ∥ c = a ∥ (b ∥ c) :=
  List.append_assoc a b c

def Composition.names (m : Composition) : List String := m.map (·.name)

/-- The names reserved for the positions of the shape ([S-3]). -/
def reservedKind (n : String) : Option Kind :=
  if n == "llm" || n.startsWith "llm_" then some .llm
  else if n == "kernel" then some .kernel
  else if n == "organizer" then some .organizer
  else if n == "codec" then some .codec
  else if n == "router" then some .router
  else if n == "harness" then some .harness
  else none

/-! ## Resolution: reading the names (D1) -/

/-- What a requirement is bound to. -/
inductive Binding where
  /-- the member the definition named -/
  | one (provider : String)
  /-- an optional requirement the definition left unnamed -/
  | none
deriving DecidableEq, Repr

/-- Why a plan does not compose ([S-6]); the `error_kind`s the web engine and the
reference implementation will agree on over the golden set ([S-14]). `ambiguous` is
gone (D1); a member bound to itself is a cycle. -/
inductive Failure where
  | unknownFunctor (inst functor : String)
  | wrongKind (inst functor : String) (expected : Kind)
  | reservedName (inst : String)
  | duplicateName (inst : String)
  /-- a required argument not passed -/
  | unbound (inst : String) (iface : Interface)
  /-- an argument for no requirement of the functor -/
  | unknownParam (inst iface : String)
  /-- an argument naming no member -/
  | noSuchMember (inst : String) (iface : Interface) (provider : String)
  /-- an argument naming a member that does not provide the interface at this version -/
  | wrongProvider (inst : String) (iface : Interface) (provider : String)
  | unknownRoute (route inst : String)
  | cycle (insts : List String)
deriving Repr

/-- Resolve one requirement of `x`: look up the member it names and check it. The
composition is consulted only for that member (D1). -/
def resolveReq (m : Composition) (x : Member) (r : Requirement) : Except Failure Binding :=
  match x.binds.find? (·.1 == r.iface.name) with
  | none => if r.optional then .ok .none else .error (.unbound x.name r.iface)
  | some (_, p) =>
    match m.find? (·.name == p) with
    | none => .error (.noSuchMember x.name r.iface p)
    | some y =>
      if y.sig.provides.contains r.iface then .ok (.one p)
      else .error (.wrongProvider x.name r.iface p)

/-- Every argument names a requirement of the functor. -/
def checkParams (x : Member) : Except Failure Unit :=
  match x.binds.find? (fun b => !x.sig.requires.any (·.iface.name == b.1)) with
  | some (i, _) => .error (.unknownParam x.name i)
  | none => .ok ()

/-- The bindings of one member. -/
def resolveMember (m : Composition) (x : Member) :
    Except Failure (List (Requirement × Binding)) := do
  checkParams x
  x.sig.requires.mapM fun r => (resolveReq m x r).map (r, ·)

/-! ## Theorems about resolution -/

theorem Except.bind_eq_ok {ε α β : Type} {x : Except ε α} {k : α → Except ε β} {r : β} :
    (x >>= k) = .ok r ↔ ∃ a, x = .ok a ∧ k a = .ok r := by
  cases x <;> simp [Bind.bind, Except.bind]

theorem Except.pure_eq_ok {ε α : Type} {a r : α} : (pure a : Except ε α) = .ok r ↔ a = r := by
  simp [Pure.pure, Except.pure]

theorem Except.map_eq_ok {ε α β : Type} {f : α → β} {x : Except ε α} {r : β} :
    Except.map f x = .ok r ↔ ∃ a, x = .ok a ∧ f a = r := by
  cases x <;> simp [Except.map]

/-- `mapM` over `Except`: if `g` succeeds wherever `f` does, with the same value, then
`g` succeeds on a list wherever `f` does. -/
theorem mapM_ok_mono {ε α β : Type} {f g : α → Except ε β}
    (hfg : ∀ a b, f a = .ok b → g a = .ok b) :
    ∀ (l : List α) (r : List β), l.mapM f = .ok r → l.mapM g = .ok r := by
  intro l
  induction l with
  | nil => intro r hr; exact hr
  | cons a l ih =>
    intro r hr
    rw [List.mapM_cons, Except.bind_eq_ok] at hr ⊢
    obtain ⟨b1, h1, hr⟩ := hr
    rw [Except.bind_eq_ok] at hr
    obtain ⟨bs, h2, hr⟩ := hr
    refine ⟨b1, hfg a b1 h1, ?_⟩
    rw [Except.bind_eq_ok]
    exact ⟨bs, ih bs h2, hr⟩

/-- D1, the edge is written: a requirement bound to `p` is one the definition named `p`. -/
theorem resolveReq_written (m : Composition) (x : Member) (r : Requirement) (p : String)
    (h : resolveReq m x r = .ok (.one p)) : (r.iface.name, p) ∈ x.binds := by
  unfold resolveReq at h
  split at h
  · split at h <;> simp at h
  · rename_i i p' hb
    split at h
    · simp at h
    · split at h
      · simp only [Except.ok.injEq, Binding.one.injEq] at h
        subst h
        have hi : i = r.iface.name := by simpa using List.find?_some hb
        rw [← hi]
        exact List.mem_of_find?_eq_some hb
      · simp at h

/-- A required requirement that resolves is bound to a member: never `.none`. -/
theorem resolveReq_required (m : Composition) (x : Member) (r : Requirement)
    (h : r.optional = false) : resolveReq m x r ≠ .ok .none := by
  unfold resolveReq
  split
  · simp [h]
  · split
    · simp
    · split <;> simp

/-- D1, locality: a requirement that resolves in `m` resolves to the same binding in
`m ∥ ys`. Adding members never changes or breaks an existing binding (under the old
search rule a second `identity` made `social` ambiguous). -/
theorem resolveReq_append (m ys : Composition) (x : Member) (r : Requirement) (b : Binding)
    (h : resolveReq m x r = .ok b) : resolveReq (m ∥ ys) x r = .ok b := by
  unfold resolveReq at h ⊢
  cases hb : x.binds.find? (·.1 == r.iface.name) with
  | none => rw [hb] at h; exact h
  | some q =>
    obtain ⟨i, p⟩ := q
    rw [hb] at h
    simp only at h ⊢
    cases hy : m.find? (·.name == p) with
    | none => simp [hy] at h
    | some y =>
      have happ : (m ∥ ys).find? (·.name == p) = some y := by
        simp [compose, List.find?_append, hy]
      rw [happ]
      rw [hy] at h
      exact h

/-- Locality for a whole member ([E-9], [S-7], D1). -/
theorem resolveMember_append (m ys : Composition) (x : Member)
    (bs : List (Requirement × Binding)) (h : resolveMember m x = .ok bs) :
    resolveMember (m ∥ ys) x = .ok bs := by
  unfold resolveMember at h ⊢
  rw [Except.bind_eq_ok] at h ⊢
  obtain ⟨u, hu, h⟩ := h
  refine ⟨u, hu, ?_⟩
  refine mapM_ok_mono (fun r b hr => ?_) _ _ h
  rw [Except.map_eq_ok] at hr ⊢
  obtain ⟨b', hb', hr⟩ := hr
  exact ⟨b', resolveReq_append m ys x r b' hb', hr⟩

/-! ## The static check of a plan ([S-6]) -/

/-- Fill a position with a functor of the right kind. -/
def slot (c : Catalog) (name fid : String) (k : Kind) (binds : List (String × String) := []) :
    Except Failure Member :=
  match c.lookup fid with
  | none => .error (.unknownFunctor name fid)
  | some t => if t.kind == k then .ok { name, sig := t, binds } else .error (.wrongKind name fid k)

def firstDup : List String → Option String
  | [] => none
  | n :: rest => if rest.contains n then some n else firstDup rest

/-- The composition a plan describes, from the catalog alone — no instance is made
([S-6]). Environments come last, so adding one appends to the composition. -/
def Plan.members (c : Catalog) (p : Plan) : Except Failure Composition := do
  let kernel ← slot c "kernel" "kernel" .kernel
  let organizer ← slot c "organizer" p.organizer .organizer
  let codec ← slot c "codec" p.codec .codec
  let router ← slot c "router" "router" .router
  let harness ← slot c "harness" p.harness .harness
  let llms ← p.llms.mapM fun (n, f) =>
    if reservedKind n == some .llm then slot c n f .llm else .error (.reservedName n)
  let envs ← p.envs.mapM fun x =>
    if (reservedKind x.name).isSome then .error (.reservedName x.name)
    else slot c x.name x.functor .env x.binds
  let m := [kernel, organizer, codec, router, harness] ++ llms ++ envs
  match firstDup (Composition.names m) with
  | some n => .error (.duplicateName n)
  | none => pure m

def checkRoutes (p : Plan) : Except Failure Unit :=
  match p.routes.find? fun (_, i) => !p.llms.any (·.1 == i) with
  | some (r, i) => .error (.unknownRoute r i)
  | none => .ok ()

/-- Start order of the environments: each after the members it names ([E-4]); what
cannot be placed is a cycle. -/
def startOrder (deps : String → List String) : Nat → List String → List String →
    Except Failure (List String)
  | _, placed, [] => .ok placed
  | 0, _, rest => .error (.cycle rest)
  | fuel + 1, placed, rest =>
    let ready := rest.filter fun n => (deps n).all placed.contains
    if ready.isEmpty then .error (.cycle rest)
    else startOrder deps fuel (placed ++ ready) (rest.filter fun n => !ready.contains n)

/-- What a composing plan wires. -/
structure Wiring where
  /-- every member's bindings, in member order -/
  binds : List (String × List (Requirement × Binding))
  /-- what the organizer and the harness both see: the environments, by name (D2) -/
  envs : List String
  /-- the router's table -/
  routes : List (String × String)
  /-- start order: the kernel, the environments after what they name, then the rest of
  the shape -/
  order : List String

/-- The static check ([S-6]): positions filled with the right kinds, names distinct and
not reserved, every argument read and checked, routes to existing backends, no cycle. -/
def Plan.check (c : Catalog) (p : Plan) : Except Failure Wiring := do
  let m ← p.members c
  checkRoutes p
  let binds ← m.mapM fun x => (resolveMember m x).map (x.name, ·)
  let names := p.envs.map (·.name)
  let deps := fun n => match p.envs.find? (·.name == n) with
    | some x => x.binds.map (·.2) |>.filter (· != "kernel")
    | none => []
  let envOrder ← startOrder deps names.length [] names
  pure { binds
         envs := names.mergeSort (· ≤ ·)
         routes := p.routes
         order := ["kernel"] ++ envOrder ++ p.llms.map (·.1) ++ ["router", "codec", "organizer", "harness"] }

/-- Resolution is a function of the plan and the catalog: the same inputs give the
same wiring — the determinism [S-8] and the golden set rest on. -/
theorem check_deterministic (c : Catalog) (p : Plan) : p.check c = p.check c := rfl

def Plan.composes (c : Catalog) (p : Plan) : Bool := (p.check c).toOption.isSome

def boundTo (c : Catalog) (p : Plan) (inst iface : String) : Option Binding :=
  match p.check c with
  | .ok w => (w.binds.find? (·.1 == inst)).bind fun (_, bs) =>
      (bs.find? (·.1.iface.name == iface)).map (·.2)
  | .error _ => none

/-! ## The writing aid (D4) -/

/-- For each requirement of `x` the definition does not name: the other member of `m`
providing it, if there is exactly one. The check never calls this; the generator of the
operator's design and `propose`'s shorthand do, and write the answer down. -/
def suggest (m : Composition) (x : Member) : List (String × String) :=
  x.sig.requires.filterMap fun r =>
    if x.binds.any (·.1 == r.iface.name) then none
    else match m.filter (fun y => y.name != x.name && y.sig.provides.contains r.iface) with
      | [y] => some (r.iface.name, y.name)
      | _ => none

/-- A plan with every environment's unnamed requirements filled in by `suggest`. -/
def withSuggestions (c : Catalog) (p : Plan) : Plan :=
  match p.members c with
  | .error _ => p
  | .ok m => { p with envs := p.envs.map fun x =>
      (match m.find? (·.name == x.name) with
       | some y => { x with binds := x.binds ++ suggest m y }
       | none => x) }

/-! ## The house's catalog and the operator's design ([S-5], R2 §3) -/

/-- The kernel provides only `mind`; events, services and `context` are its context (D3). -/
def kernelSig : Signature := { kind := .kernel, provides := [mindI], requires := [] }

def envSig (ps : List Interface := [env]) (rs : List Requirement := []) : Signature :=
  { kind := .env, provides := ps, requires := rs }

/-- The catalog of Sora's house under D1–D3: the kernel members require nothing (their
inputs are positions and context); `self`, `design` and `xirang` lost their `context`
and `kernel.events` requirements to the context. -/
def catalog : Catalog := ⟨
  [ ("kernel",    kernelSig)
  , ("organizer", { kind := .organizer, provides := [⟨"organizer", 1⟩], requires := [] })
  , ("meta",      { kind := .codec,     provides := [⟨"codec", 1⟩],     requires := [] })
  , ("deepseek",  { kind := .llm,       provides := [⟨"llm", 1⟩],       requires := [] })
  , ("anthropic", { kind := .llm,       provides := [⟨"llm", 1⟩],       requires := [] })
  , ("router",    { kind := .router,    provides := [⟨"router", 1⟩],    requires := [] })
  , ("harness",   { kind := .harness,   provides := [⟨"harness", 1⟩],   requires := [] })
  , ("time",      envSig)
  , ("user",      envSig)
  , ("self",      envSig)
  , ("identity",  envSig [env, identity])
  , ("social",    envSig [env] [⟨identity, false⟩])
  , ("design",    envSig [env] [⟨mindI, false⟩])
  , ("xirang",    envSig [env] [⟨identity, true⟩])
  ]⟩

#guard catalog.wellFormed
-- In this catalog only environments have requirements (an observation, not a rule).
#guard catalog.functors.all fun (_, t) => t.kind == .env || t.requires.isEmpty

/-- The operator's design of a small mind, as the generator writes it: `social` names
`identity`, `design` names the kernel (`design(me)`). -/
def operatorPlan : Plan :=
  { envs := [ ⟨"time", "time", []⟩, ⟨"user", "user", []⟩, ⟨"self", "self", []⟩
            , ⟨"identity", "identity", []⟩
            , ⟨"social", "social", [("identity", "identity")]⟩
            , ⟨"design", "design", [("mind", "kernel")]⟩ ]
    llms := [("llm", "deepseek")]
    routes := [("interactive", "llm"), ("background", "llm")] }

#guard operatorPlan.composes catalog
#guard boundTo catalog operatorPlan "social" "identity" == some (.one "identity")
#guard boundTo catalog operatorPlan "design" "mind" == some (.one "kernel")
#guard match operatorPlan.check catalog with
  | .ok w => w.envs == ["design", "identity", "self", "social", "time", "user"] &&
             w.order == ["kernel", "time", "user", "self", "identity", "design", "social",
                         "llm", "router", "codec", "organizer", "harness"]
  | .error _ => false

/-- What the operator enables, before the generator writes the bindings (D4). -/
def bare : Plan :=
  { operatorPlan with envs := operatorPlan.envs.map fun x => { x with binds := [] } }

-- Unwritten, `social` is unbound: the check does not search.
#guard match bare.check catalog with
  | .error (.unbound "social" i) => i == identity
  | _ => false
-- The aid writes exactly the operator's design.
#guard (withSuggestions catalog bare).composes catalog
#guard boundTo catalog (withSuggestions catalog bare) "social" "identity" == some (.one "identity")
#guard boundTo catalog (withSuggestions catalog bare) "design" "mind" == some (.one "kernel")

/-- A second identity breaks nothing: `social` still names the first (D1). -/
def twoIdentities : Plan :=
  { operatorPlan with envs := operatorPlan.envs ++ [⟨"identity_b", "identity", []⟩] }

#guard twoIdentities.composes catalog
#guard boundTo catalog twoIdentities "social" "identity" == some (.one "identity")
-- The aid will not guess between two identities: a bare `social` stays unbound.
#guard match (withSuggestions catalog { bare with envs := bare.envs ++ [Inst.mk "identity_b" "identity" []] }).check catalog with
  | .error (.unbound "social" _) => true
  | _ => false

/-- The same functor twice over two identities: generative functors ([S-2]). -/
def twoSocials : Plan :=
  { twoIdentities with envs := twoIdentities.envs ++ [⟨"social_b", "social", [("identity", "identity_b")]⟩] }

#guard twoSocials.composes catalog
#guard boundTo catalog twoSocials "social_b" "identity" == some (.one "identity_b")

/-- An optional requirement may be left unnamed. -/
def withXirang (binds : List (String × String)) : Plan :=
  { operatorPlan with envs := operatorPlan.envs ++ [⟨"xirang", "xirang", binds⟩] }

#guard boundTo catalog (withXirang []) "xirang" "identity" == some .none
#guard boundTo catalog (withXirang [("identity", "identity")]) "xirang" "identity" == some (.one "identity")

/-- Replace one environment of the operator's design. -/
def operatorWith (n : String) (x : Inst) : Plan :=
  { operatorPlan with envs := operatorPlan.envs.map fun y => if y.name == n then x else y }

-- Removing `identity` breaks the member that names it, and says which.
#guard match { operatorPlan with envs := operatorPlan.envs.filter (·.name != "identity") }.check catalog with
  | .error (.noSuchMember "social" i "identity") => i == identity
  | _ => false
-- Naming a member that does not provide the interface.
#guard match (operatorWith "social" ⟨"social", "social", [("identity", "time")]⟩).check catalog with
  | .error (.wrongProvider "social" _ "time") => true
  | _ => false
-- An argument for no requirement.
#guard match (operatorWith "social" ⟨"social", "social", [("identity", "identity"), ("llm", "llm")]⟩).check catalog with
  | .error (.unknownParam "social" "llm") => true
  | _ => false
-- A position name taken by an environment; a kernel-member functor in an environment's place.
#guard match (operatorWith "time" ⟨"organizer", "time", []⟩).check catalog with
  | .error (.reservedName "organizer") => true
  | _ => false
#guard match { operatorPlan with organizer := "time" }.check catalog with
  | .error (.wrongKind "organizer" "time" .organizer) => true
  | _ => false
-- Two instances under one name; a route to a backend the mind lacks.
#guard match { operatorPlan with envs := operatorPlan.envs ++ [Inst.mk "time" "time" []] }.check catalog with
  | .error (.duplicateName "time") => true
  | _ => false
#guard match { operatorPlan with routes := [("interactive", "llm_fast")] }.check catalog with
  | .error (.unknownRoute "interactive" "llm_fast") => true
  | _ => false
-- Two backends: the router's table names both, and the start order lists both.
#guard match { operatorPlan with llms := [("llm_interactive", "anthropic"), ("llm_background", "deepseek")]
                                 routes := [("interactive", "llm_interactive"), ("background", "llm_background")] }.check catalog with
  | .ok w => w.routes.length == 2 && w.order.contains "llm_interactive" && w.order.contains "llm_background"
  | .error _ => false

/-- Two test-only environments that need each other: a cycle, refused. -/
def cycleCatalog : Catalog := ⟨catalog.functors ++
  [ ("ping", envSig [env, ⟨"ping", 1⟩] [⟨⟨"pong", 1⟩, false⟩])
  , ("pong", envSig [env, ⟨"pong", 1⟩] [⟨⟨"ping", 1⟩, false⟩]) ]⟩

#guard match { operatorPlan with envs := operatorPlan.envs ++
    [Inst.mk "ping" "ping" [("pong", "pong")], Inst.mk "pong" "pong" [("ping", "ping")]] }.check cycleCatalog with
  | .error (.cycle ns) => ns == ["ping", "pong"]
  | _ => false

/-! ## The definition language's view (R2 §2.3)

Every requirement is a positional parameter, in declaration order; `mind` is typed
`Self`, so the fixed point is visible in the program (`design(me)`). Nothing is
implicit any more: kernel interfaces are context (D3) and `many` is gone (D2), so the
kernel members' functors take no parameters. `?` marks an optional dependency, which a
call may leave out; a required one must be passed (D1). The result type is the
intersection of what is provided. -/

inductive Ty where
  /-- an interface type, `Identity`, `Env`, ... -/
  | iface (i : Interface)
  /-- `A & B`: a module providing both (width subtyping: `A & B ≤ A`) -/
  | inter (a b : Ty)
  /-- `Self`: the member that provides `mind` -/
  | self
  /-- `Fn[params, result]`; `true` marks an optional parameter -/
  | fn (params : List (Ty × Bool)) (result : Ty)
deriving Repr

/-- `identity` -> `Identity`, `kernel.events` -> `KernelEvents`. -/
def ifaceTypeName (i : Interface) : String :=
  String.join ((i.name.splitOn ".").map String.capitalize)

/-- The intersection of a non-empty list of interfaces (a well-formed functor provides
at least one). -/
def tyOfProvides (i : Interface) : List Interface → Ty
  | [] => .iface i
  | j :: rest => .inter (.iface i) (tyOfProvides j rest)

/-- The type of a catalog functor in the definition language. -/
def fnType (t : FunctorType) : Ty :=
  let params := t.requires.map fun r =>
    if r.iface == mindI then (Ty.self, false) else (Ty.iface r.iface, r.optional)
  match t.provides with
  | [] => .fn params (.iface ⟨"", 0⟩)   -- not in a well-formed catalog
  | i :: rest => .fn params (tyOfProvides i rest)

def Ty.render : Ty → String
  | .iface i => ifaceTypeName i
  | .inter a b => a.render ++ " & " ++ b.render
  | .self => "Self"
  | .fn ps r =>
    let rec go : List (Ty × Bool) → List String
      | [] => []
      | (t, opt) :: rest => (t.render ++ if opt then "?" else "") :: go rest
    "Fn[" ++ (if ps.isEmpty then "[]" else ", ".intercalate (go ps)) ++ ", " ++ r.render ++ "]"

def typeOf (id : String) : Option String := (catalog.lookup id).map fun t => (fnType t).render

#guard typeOf "design" == some "Fn[Self, Env]"
#guard typeOf "social" == some "Fn[Identity, Env]"
#guard typeOf "xirang" == some "Fn[Identity?, Env]"
#guard typeOf "identity" == some "Fn[[], Env & Identity]"
#guard typeOf "harness" == some "Fn[[], Harness]"
#guard typeOf "organizer" == some "Fn[[], Organizer]"

end Mindform
