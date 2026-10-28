/-!
# The Mindform module system, as a Lean 4 model

A formal sketch of `spec/module.md` ([S-1]..[S-7]) and the typed definition
language of R2 (`docs/design/R2.md` §2.3), written so that the concepts have one
precise reading. Core Lean only (no Mathlib); `lean docs/design/ModuleSystem.lean`
checks it.

Vocabulary:

* an **interface** is a named, versioned capability — the atom of signature types;
* a **signature** is what an instance looks like from outside: its kind, what it
  provides and what it requires ([S-1]);
* a **functor** is a named constructor whose type is `requires -> provides`,
  derived from its result class ([S-2]); applying it yields a fresh instance
  (generative), so a plan names instances, not functors;
* a **plan** maps instance names to functor ids plus explicit bindings ([S-3]);
* **resolution** binds every requirement of every instance to a member of the
  composition: the unique provider of the interface, or the explicitly bound one;
  an optional requirement may stay unbound; a `many` requirement takes every
  provider, sorted by name ([S-3], [S-4]);
* the **mind** is one composition whose kernel provides the `mind` interface that
  its own design environment requires: the fixed point `Mind = fix mind` ([S-5], R2).
-/

namespace Mindform

/-! ## Interfaces, requirements, signatures -/

/-- A named, versioned capability; only the major version matters for matching. -/
structure Interface where
  name : String
  version : Nat := 1
deriving DecidableEq, Repr

/-- What a module needs from the composition it is placed in. -/
structure Requirement where
  iface : Interface
  optional : Bool := false
  /-- `many`: bound to every provider, as a list sorted by instance name. -/
  many : Bool := false
deriving DecidableEq, Repr

/-- The kinds of member a mind is made of ([S-5]). Environments face the world;
the other kinds are the kernel members. -/
inductive Kind where
  | kernel | organizer | codec | llm | router | harness | env
deriving DecidableEq, Repr

/-- A signature: data, derived from a module class without an instance ([S-1]).
Actions, streams and tunables are left out of the model: they do not take part
in resolution. -/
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

/-! ## Plans and compositions -/

/-- An explicit binding: instance `inst` takes interface `iface` from `provider`. -/
structure Bind where
  inst : String
  iface : String
  provider : String
deriving DecidableEq, Repr

/-- A plan: instance name -> functor id, plus explicit bindings ([S-3]). Instance
names are the namespace; the same functor may appear under several names
(generative functors, [S-2]). -/
structure Plan where
  instances : List (String × String)
  binds : List Bind := []

/-- A member of a composition: an instance name with its signature. -/
structure Member where
  name : String
  sig : Signature

/-- Parallel composition is a list of members ([E-2]); forming one checks that
names are distinct. -/
abbrev Composition := List Member

/-- `A ∥ B`: the union of independent members ([E-2]; the spec writes `A ⊕ B`,
which Lean reserves for `Sum`). -/
def compose (a b : Composition) : Composition := a ++ b

infixl:65 " ∥ " => compose

/-- The empty composition is the unit ([E-3]). -/
theorem compose_nil (a : Composition) : a ∥ [] = a := List.append_nil a

theorem nil_compose (a : Composition) : [] ∥ a = a := List.nil_append a

/-- Composition is associative ([E-3]). -/
theorem compose_assoc (a b c : Composition) : (a ∥ b) ∥ c = a ∥ (b ∥ c) :=
  List.append_assoc a b c

def Composition.names (m : Composition) : List String := m.map (·.name)

/-- Namespace conflict: two members with the same name ([E-2]). -/
def Composition.distinctNames (m : Composition) : Bool :=
  let ns := m.names
  ns.eraseDups.length == ns.length

/-! ## Resolution ([S-3], [S-4]) -/

/-- What a requirement is bound to. -/
inductive Binding where
  /-- a single member -/
  | one (provider : String)
  /-- every provider, sorted by name (`many`) -/
  | all (providers : List String)
  /-- an absent optional requirement -/
  | none
deriving DecidableEq, Repr

/-- Why a plan does not compose. These are the `error_kind`s the web engine and
the reference implementation agree on over the golden set ([S-14]). -/
inductive Failure where
  | unknownFunctor (inst functor : String)
  | missing (inst : String) (iface : Interface)
  | ambiguous (inst : String) (iface : Interface) (providers : List String)
  | badBind (b : Bind) (why : String)
deriving Repr

/-- The members (other than `self`) that provide `iface` with the right major
version, in name order. A member never provides for itself. -/
def providersOf (m : Composition) (self : String) (iface : Interface) : List String :=
  (m.filter fun x => x.name != self && x.sig.provides.contains iface).map (·.name)
    |>.mergeSort (· ≤ ·)

/-- Resolve one requirement of `self` ([S-3], [S-4]). -/
def resolveReq (m : Composition) (binds : List Bind) (self : String) (r : Requirement) :
    Except Failure Binding :=
  let ps := providersOf m self r.iface
  if r.many then
    .ok (.all ps)                                   -- every provider, possibly none
  else
    match binds.find? fun b => b.inst == self && b.iface == r.iface.name with
    | some b =>                                     -- an explicit binding, still version-checked
      if ps.contains b.provider then .ok (.one b.provider)
      else .error (.badBind b "the bound member does not provide this interface (or not at this version)")
    | none =>
      match ps with
      | [p] => .ok (.one p)
      | [] => if r.optional then .ok .none else .error (.missing self r.iface)
      | _ => .error (.ambiguous self r.iface ps)

/-- The bindings of one member. -/
def resolveMember (m : Composition) (binds : List Bind) (x : Member) :
    Except Failure (List (Requirement × Binding)) :=
  x.sig.requires.mapM fun r => (resolveReq m binds x.name r).map (r, ·)

/-- Build the composition a plan describes, from the catalog alone — no instance is
made ([S-6]). -/
def Plan.members (c : Catalog) (p : Plan) : Except Failure Composition :=
  p.instances.mapM fun (name, fid) =>
    match c.lookup fid with
    | some t => .ok { name := name, sig := t }
    | none => .error (.unknownFunctor name fid)

/-- The static check: every requirement of every member resolves ([S-6]). The
result is the binding table the running composition will have. -/
def Plan.check (c : Catalog) (p : Plan) :
    Except Failure (List (String × List (Requirement × Binding))) := do
  let m ← p.members c
  m.mapM fun x => (resolveMember m p.binds x).map (x.name, ·)

/-- Resolution is a function of the plan and the catalog: the same inputs give the
same bindings — the determinism [S-8] and the golden set rest on. -/
theorem check_deterministic (c : Catalog) (p : Plan) : p.check c = p.check c := rfl

/-- A required (non-optional, non-many) requirement that resolves is bound to one
member: `resolveReq` never answers `.none` for it. -/
theorem resolveReq_required (m : Composition) (binds : List Bind) (self : String)
    (r : Requirement) (h₁ : r.optional = false) (h₂ : r.many = false) :
    resolveReq m binds self r ≠ .ok .none := by
  unfold resolveReq
  simp only [h₂, Bool.false_eq_true, ↓reduceIte]
  split
  · split <;> simp
  · split
    · simp
    · simp [h₁]
    · simp

/-! ## The kernel and the fixed point ([S-5], R2 §3) -/

def env : Interface := ⟨"env", 1⟩
def identity : Interface := ⟨"identity", 1⟩
def kernelEvents : Interface := ⟨"kernel.events", 1⟩
def kernelServices : Interface := ⟨"kernel.services", 1⟩
/-- `mind v1`: the mind's own definition and what may be done with it — exactly the
power of the design environment ([G-1]). The kernel provides it; `Self` in the
definition language names the member that provides it. -/
def mindI : Interface := ⟨"mind", 1⟩
def context : Interface := ⟨"context", 1⟩

/-- The kernel is one member with four interfaces and no requirements. -/
def kernelSig : Signature :=
  { kind := .kernel, provides := [kernelEvents, kernelServices, mindI, context], requires := [] }

/-- The catalog of Sora's house, as `mindform modules` reports it (2026-10-28):
every environment provides `env`; the ones with dependencies are listed in full. -/
def catalog : Catalog := ⟨
  [ ("kernel",    kernelSig)
  , ("organizer", { kind := .organizer, provides := [⟨"organizer", 1⟩],
                    requires := [⟨kernelServices, false, false⟩, ⟨env, false, true⟩] })
  , ("meta",      { kind := .codec,   provides := [⟨"codec", 1⟩], requires := [] })
  , ("deepseek",  { kind := .llm,     provides := [⟨"llm", 1⟩],   requires := [] })
  , ("router",    { kind := .router,  provides := [⟨"router", 1⟩],
                    requires := [⟨⟨"llm", 1⟩, false, true⟩] })
  , ("harness",   { kind := .harness, provides := [⟨"harness", 1⟩],
                    requires := [ ⟨kernelServices, false, false⟩, ⟨kernelEvents, false, false⟩
                                , ⟨⟨"organizer", 1⟩, false, false⟩, ⟨⟨"codec", 1⟩, false, false⟩
                                , ⟨⟨"router", 1⟩, false, false⟩, ⟨env, false, true⟩ ] })
  , ("time",      { kind := .env, provides := [env], requires := [] })
  , ("user",      { kind := .env, provides := [env], requires := [] })
  , ("self",      { kind := .env, provides := [env], requires := [⟨context, true, false⟩] })
  , ("identity",  { kind := .env, provides := [env, identity], requires := [] })
  , ("social",    { kind := .env, provides := [env], requires := [⟨identity, false, false⟩] })
  , ("design",    { kind := .env, provides := [env],
                    requires := [⟨mindI, false, false⟩, ⟨context, true, false⟩] })
  , ("xirang",    { kind := .env, provides := [env],
                    requires := [⟨identity, true, false⟩, ⟨kernelEvents, true, false⟩] })
  ]⟩

/-- The operator's design of a small mind: `def mind(me: Self) -> Mind: return operator(me)`.
Instance name = functor id by default ([S-2]); the kernel is the member the definition
calls `me`. -/
def operatorPlan : Plan :=
  { instances := [ ("kernel", "kernel"), ("time", "time"), ("user", "user"), ("self", "self")
                 , ("identity", "identity"), ("social", "social"), ("design", "design")
                 , ("organizer", "organizer"), ("codec", "meta"), ("llm", "deepseek")
                 , ("router", "router"), ("harness", "harness") ] }

/-- Does a plan compose? (`#guard` evaluates; kernel `decide` would have to reduce
string sorting.) -/
def Plan.composes (c : Catalog) (p : Plan) : Bool := (p.check c).toOption.isSome

-- It composes: `design` takes `mind` from the kernel (the knot), `social` takes
-- `identity`, organizer and harness take every environment.
#guard operatorPlan.composes catalog

/-- `social` is bound to `identity`, `design` to the kernel. -/
def boundTo (c : Catalog) (p : Plan) (inst iface : String) : Option Binding :=
  match p.check c with
  | .ok table => (table.find? (·.1 == inst)).bind fun (_, bs) =>
      (bs.find? (·.1.iface.name == iface)).map (·.2)
  | .error _ => none

#guard boundTo catalog operatorPlan "social" "identity" == some (.one "identity")
#guard boundTo catalog operatorPlan "design" "mind" == some (.one "kernel")
#guard boundTo catalog operatorPlan "organizer" "env" ==
  some (.all ["design", "identity", "self", "social", "time", "user"])

/-- Dropping `identity` leaves `social` unmet: the static check says so before
anything is built ([S-6]) — the error `propose` reports. -/
def withoutIdentity : Plan :=
  { instances := operatorPlan.instances.filter (·.1 != "identity") }

#guard match withoutIdentity.check catalog with
  | .error (.missing "social" i) => i == identity
  | _ => false

/-- The same functor twice, under two names, over one shared identity: generative
functors, sharing by reference ([S-2], [S-3]). -/
def twoSocials : Plan :=
  { instances := operatorPlan.instances ++ [("social_b", "social")] }

#guard twoSocials.composes catalog
#guard boundTo catalog twoSocials "social_b" "identity" == some (.one "identity")

/-- Two identities make `social` ambiguous — unless an explicit binding picks one
([S-3]). -/
def twoIdentities : Plan :=
  { instances := operatorPlan.instances ++ [("identity_b", "identity")] }

#guard match twoIdentities.check catalog with
  | .error (.ambiguous "social" _ ps) => ps == ["identity", "identity_b"]
  | _ => false

#guard { twoIdentities with binds := [⟨"social", "identity", "identity_b"⟩] }.composes catalog

/-! ## The definition language's view (R2 §2.3)

A functor's type in the definition language hides what resolves implicitly
(kernel interfaces, kernel members, `many`) and shows the rest as positional
parameters; `mind` is always explicit and typed `Self`, so the fixed point is
visible in the program: `design : Fn[Self, Env]`, `social : Fn[Identity?, Env]`.
The result type is the intersection of what is provided. -/

inductive Ty where
  /-- an interface type, `Identity`, `Env`, ... -/
  | iface (i : Interface)
  /-- `A & B`: a module providing both (width subtyping: `A & B ≤ A`) -/
  | inter (a b : Ty)
  /-- `Self`: the member that provides `mind` -/
  | self
  /-- `Mind`: the type of a whole composition -/
  | mind
  /-- `Fn[params, result]`; an optional parameter may be left to resolution -/
  | fn (params : List (Ty × Bool)) (result : Ty)
deriving Repr

/-- Which requirements are implicit in the definition language. -/
def implicitIface (i : Interface) : Bool :=
  i.name.startsWith "kernel." || i.name == "context" ||
    ["organizer", "codec", "router", "harness", "llm"].contains i.name

def tyOfProvides : List Interface → Ty
  | [] => .mind
  | [i] => .iface i
  | i :: rest => .inter (.iface i) (tyOfProvides rest)

/-- The type of a catalog functor in the definition language. -/
def fnType (t : FunctorType) : Ty :=
  let params := t.requires.filterMap fun r =>
    if r.iface == mindI then some (Ty.self, false)
    else if r.many || implicitIface r.iface then none
    else some (Ty.iface r.iface, r.optional)
  .fn params (tyOfProvides t.provides)

-- `design : Fn[Self, Env]`
#eval (catalog.lookup "design").map fnType
-- `social : Fn[Identity, Env]`; `xirang : Fn[Identity?, Env]`; `harness : Fn[[], Harness]`
#eval (catalog.lookup "xirang").map fnType
#eval (catalog.lookup "harness").map fnType

end Mindform
