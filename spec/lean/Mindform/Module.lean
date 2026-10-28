/-!
# Mindform.Module — the module system ([S-1]..[S-7], [E-2]..[E-5], [E-9])

A Lean 4 model of `spec/module.md`, written so that the concepts have one precise
reading and the static check has one reference behaviour (the golden set
`testdata/lean_golden/modules_golden.json` is exported from it). Core Lean only.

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

## Definitions and theorems

Definitions
* `Interface`, `Requirement`, `Kind`, `Signature`, `FunctorType`, `Catalog` — signatures and functor types ([S-1], [S-2]).
* `Bind`, `Plan`, `Member`, `Composition`, `compose` (`∥`) — plans and compositions ([S-3], [E-2]).
* `validName`, `reservedKind` — the name rules ([E-1], [S-3]: the kernel members' names are reserved).
* `Binding`, `Failure`, `Failure.kind`, `Failure.message` — what resolution yields or why it refuses; the kinds and
  messages are those of the reference implementation (`report.ERROR_KINDS`).
* `candidates`, `offersOf`, `fitsOf`, `wrongOf`, `resolveReq`, `resolveMember`, `checkBinds`, `checkComp` — resolution of
  one requirement, one member and a whole composition ([S-3], [S-4], [E-8]).
* `Plan.members`, `Plan.check`, `Plan.order`, `Plan.result`, `Plan.composes`, `boundTo` — the static check of a plan
  from the catalog alone ([S-6]); `visit`/`topo` is the dependency order with cycle detection ([E-4]).
* `Composition.remove`, `Binding.drop`, `Table.remove`, `Table.removable`, `replaceMember`, `Table.boundTo`,
  `applyChange` — removing a member ([E-5]), hot-plugging one and the all-or-nothing apply step ([E-9], [S-7]).
* `kernelSig`, `catalog`, `operatorPlan` and the examples — the kernel and the operator's design of Sora's house
  ([S-5]).

Theorems
* `compose_nil`, `nil_compose`, `compose_assoc` — the empty composition is the unit and `∥` is associative ([E-3]).
* `members_distinct_names` — a plan whose members are built has distinct instance names; a name twice is the
  failure `name` ([E-2]).
* `resolveReq_required` — a required, single requirement is never left unbound ([S-3]).
* `resolveReq_ok_iff` — the specification of `resolveReq`: exactly when it binds, and to what ([S-3], [S-4]).
* `Ordered`, `topo_ordered`, `topo_complete`, `order_after_deps`, `order_complete` — the start order lists every
  member after all its dependencies, and lists every member ([E-4]).
* `resolveReq_remove`, `checkComp_remove` — removing a member nobody is bound to leaves every other member's
  bindings as they were; `resolveReq_remove_drop`, `checkComp_remove_drop` — removing a member no one needs
  (`Table.removable`: no explicit bind to it, no required single binding to it) leaves a composition that
  resolves, with the member dropped from `many` bindings and optional bindings to it empty ([E-5]).
* `applyChange_refused`, `applyChange_ok`, `applyChange_local` — a change is applied all or nothing: a refused plan
  leaves the running table untouched, an accepted one replaces it; replacing a member changes no binding of
  another member unless that binding involved the replaced one, before or after (`resolveReq_replace`)
  ([E-9], [S-7]).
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
deriving DecidableEq, Repr, Inhabited

def Kind.name : Kind → String
  | .kernel => "kernel" | .organizer => "organizer" | .codec => "codec" | .llm => "llm"
  | .router => "router" | .harness => "harness" | .env => "env"

def Kind.ofName? : String → Option Kind
  | "kernel" => some .kernel | "organizer" => some .organizer | "codec" => some .codec | "llm" => some .llm
  | "router" => some .router | "harness" => some .harness | "env" => some .env | _ => none

/-- A signature: data, derived from a module class without an instance ([S-1]).
Actions, streams and tunables are left out of the model: they do not take part
in resolution. -/
structure Signature where
  kind : Kind
  provides : List Interface
  requires : List Requirement
deriving DecidableEq, Repr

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
deriving Repr

/-- A member of a composition: an instance name with its signature. -/
structure Member where
  name : String
  sig : Signature
deriving DecidableEq, Repr

/-- Parallel composition is a list of members ([E-2]); forming one checks that
names are distinct. The reference implementation keeps members in name order; so
does `Plan.members`, and `resolveReq` relies on it for the order of a `many`
binding ([S-4]). -/
abbrev Composition := List Member

/-- `A ∥ B`: the union of independent members ([E-2]; the spec writes `A ⊕ B`,
which Lean reserves for `Sum`). -/
def compose (a b : Composition) : Composition := a ++ b

infixl:65 " ∥ " => compose

/-- The empty composition is the unit ([E-3]). -/
theorem compose_nil (a : Composition) : a ∥ [] = a := List.append_nil a

/-- The empty composition is the unit ([E-3]). -/
theorem nil_compose (a : Composition) : [] ∥ a = a := List.nil_append a

/-- Composition is associative ([E-3]). -/
theorem compose_assoc (a b c : Composition) : (a ∥ b) ∥ c = a ∥ (b ∥ c) :=
  List.append_assoc a b c

def Composition.names (m : Composition) : List String := m.map (·.name)

/-- The first name that occurs twice, if any. -/
def firstDup : List String → Option String
  | [] => none
  | x :: xs => if xs.contains x then some x else firstDup xs

/-- Namespace conflict: two members with the same name ([E-2]). -/
def Composition.distinctNames (m : Composition) : Bool := (firstDup m.names).isNone

/-! ## Names ([E-1]; the reserved names of [S-3]) -/

/-- A module / instance name: `[a-z][a-z0-9_]*` without a double underscore (the
wire separator) — `module.check_name`. -/
def validName (s : String) : Bool :=
  match s.toList with
  | [] => false
  | c :: cs =>
    c.isLower && cs.all (fun d => d.isLower || d.isDigit || d == '_') && (s.splitOn "__").length == 1

/-- The kind of kernel member an instance name is reserved for (`module.reserved_kind`):
`kernel`, `organizer`, `codec`, `router`, `harness`, and `llm` / `llm_*` for the backends. -/
def reservedKind (name : String) : Option Kind :=
  if name == "llm" || name.startsWith "llm_" then some .llm
  else match name with
    | "kernel" => some .kernel | "organizer" => some .organizer | "codec" => some .codec
    | "router" => some .router | "harness" => some .harness
    | _ => none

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

/-- The members a binding names. -/
def Binding.members : Binding → List String
  | .one p => [p]
  | .all ps => ps
  | .none => []

/-- Whether a binding involves the member `n`. -/
def Binding.mentions (b : Binding) (n : String) : Bool := b.members.contains n

/-- Why an explicit bind is refused. -/
inductive BindFailure where
  /-- the bound instance is not in the composition -/
  | noInstance
  /-- the bound instance does not require that interface -/
  | notRequired
  /-- the named provider is not in the composition -/
  | noProvider
  /-- the named provider does not provide the interface (at any version) -/
  | doesNotProvide (iface : Interface)
deriving DecidableEq, Repr

/-- Why a plan does not compose: the `error_kind`s the web engine and the reference
implementation agree on over the golden set ([S-14]), `report.ERROR_KINDS`, plus
`unknown` for a functor id the catalog lacks ([S-15]). -/
inductive Failure where
  | unknown (inst functor : String)
  | name (inst : String)
  | reserved (inst : String) (kind expected : Kind)
  | bind (b : Bind) (why : BindFailure)
  | version (inst : String) (iface : Interface) (provider : String) (offered : Nat)
  | ambiguous (inst : String) (iface : Interface) (providers : List String)
  | missing (inst : String) (iface : Interface)
  | cycle (inst : String)
deriving DecidableEq, Repr

/-- The error kind, as the golden set names it. -/
def Failure.kind : Failure → String
  | .unknown .. => "unknown" | .name _ => "name" | .reserved .. => "reserved" | .bind .. => "bind"
  | .version .. => "version" | .ambiguous .. => "ambiguous" | .missing .. => "missing" | .cycle _ => "cycle"

private def q (s : String) : String := "'" ++ s ++ "'"

private def Interface.show (i : Interface) : String := i.name ++ " v" ++ toString i.version

/-- The message, word for word what the reference implementation says. -/
def Failure.message : Failure → String
  | .unknown inst f => "unknown functor " ++ q f ++ " for instance " ++ q inst
  | .name inst => "invalid module name " ++ q inst ++ ": use lowercase letters, digits and single underscores"
  | .reserved inst k e =>
    "instance name " ++ q inst ++ " is reserved for the mind's " ++ e.name ++ " member; a " ++ k.name ++ " cannot take it"
  | .bind b .noInstance => "bind " ++ b.inst ++ "." ++ b.iface ++ ": " ++ q b.inst ++ " is not in the composition"
  | .bind b .notRequired =>
    "bind " ++ b.inst ++ "." ++ b.iface ++ ": module " ++ q b.inst ++ " does not require " ++ q b.iface
  | .bind b .noProvider =>
    "bind " ++ b.inst ++ "." ++ b.iface ++ " = " ++ q b.provider ++ ": " ++ q b.provider ++ " is not in the composition"
  | .bind b (.doesNotProvide i) =>
    "bind " ++ b.inst ++ "." ++ b.iface ++ " = " ++ q b.provider ++ ": it does not provide " ++ i.show
  | .version inst i p v =>
    "module " ++ q inst ++ " requires " ++ i.show ++ ", but " ++ q p ++ " offers version " ++ toString v
  | .ambiguous inst i ps =>
    "module " ++ q inst ++ " requires " ++ i.show ++ ", provided by several: " ++ String.intercalate ", " ps
  | .missing inst i => "module " ++ q inst ++ " requires " ++ i.show ++ ", which no module provides"
  | .cycle inst => "dependency cycle through " ++ q inst

/-- The explicit bind of `self` for the interface `iname`, if any. -/
def explicitBind (binds : List Bind) (self iname : String) : Option Bind :=
  binds.find? fun b => b.inst == self && b.iface == iname

/-- The members a requirement of `self` may be served by: the explicitly bound one, or
every other member (a member never provides for itself). -/
def candidates (m : Composition) (binds : List Bind) (self : String) (r : Requirement) : Composition :=
  match explicitBind binds self r.iface.name with
  | some b => m.filter (·.name == b.provider)
  | none => m.filter (·.name != self)

/-- The version at which a member offers the interface named `iname` (0 when it does not). -/
def Member.versionOf (x : Member) (iname : String) : Nat :=
  match x.sig.provides.find? (·.name == iname) with
  | some i => i.version
  | none => 0

/-- Whether a member offers the interface named `iname`, at any version. -/
def Member.offers (x : Member) (iname : String) : Bool := x.sig.provides.any (·.name == iname)

/-- The candidates that offer the interface by name, at any version. -/
def offersOf (cands : Composition) (iname : String) : Composition :=
  cands.filter fun x => x.offers iname

/-- The names of the candidates that offer the interface at the required version, in
composition order (name order, [S-4]). -/
def fitsOf (cands : Composition) (i : Interface) : List String :=
  (cands.filter fun x => x.offers i.name && x.versionOf i.name == i.version).map (·.name)

/-- The candidates that offer the interface at another version. -/
def wrongOf (cands : Composition) (i : Interface) : Composition :=
  cands.filter fun x => x.offers i.name && x.versionOf i.name != i.version

/-- Resolve one requirement of `self` ([S-3], [S-4]; `compose._resolve`): an explicit bind
must name a provider of the interface; a provider at another version is a `version`
failure when nothing fits (or the requirement is `many`); a `many` requirement takes
every fit; otherwise exactly one must fit, or none when optional. -/
def resolveReq (m : Composition) (binds : List Bind) (self : String) (r : Requirement) :
    Except Failure Binding :=
  let explicit := explicitBind binds self r.iface.name
  let cands := candidates m binds self r
  let fits := fitsOf cands r.iface
  let wrong := wrongOf cands r.iface
  match explicit, (offersOf cands r.iface.name).isEmpty with
  | some b, true => .error (.bind b (.doesNotProvide r.iface))
  | _, _ =>
    match wrong with
    | w :: _ =>
      if r.many || fits.isEmpty then .error (.version self r.iface w.name (w.versionOf r.iface.name))
      else resolveFits self r fits
    | [] => resolveFits self r fits
where
  resolveFits (self : String) (r : Requirement) (fits : List String) : Except Failure Binding :=
    if r.many then .ok (.all fits)
    else match fits with
      | [p] => .ok (.one p)
      | [] => if r.optional then .ok .none else .error (.missing self r.iface)
      | _ => .error (.ambiguous self r.iface fits)

/-- The bindings of one member, requirements in declaration order. -/
def resolveMember (m : Composition) (binds : List Bind) (x : Member) :
    Except Failure (List (Requirement × Binding)) :=
  x.sig.requires.mapM fun r => (resolveReq m binds x.name r).map (r, ·)

/-- The binding table of a composition: member name -> (requirement, binding). -/
abbrev Table := List (String × List (Requirement × Binding))

private def bindLE (a b : Bind) : Bool := a.inst < b.inst || (a.inst == b.inst && a.iface ≤ b.iface)

/-- Explicit binds are validated first, sorted by instance then interface: the instance
and the provider must be members and the instance must require the interface ([S-3]). -/
def checkBind (m : Composition) (b : Bind) : Except Failure Unit :=
  match m.find? (·.name == b.inst) with
  | none => .error (.bind b .noInstance)
  | some x =>
    if !x.sig.requires.any (·.iface.name == b.iface) then .error (.bind b .notRequired)
    else if !m.any (·.name == b.provider) then .error (.bind b .noProvider)
    else .ok ()

def checkBinds (m : Composition) (binds : List Bind) : Except Failure Unit :=
  (binds.mergeSort bindLE).forM (checkBind m)

/-- Resolve a whole composition: binds validated, then every member in order, each
requirement in declaration order ([S-3], [S-4], [E-8]). -/
def checkComp (m : Composition) (binds : List Bind) : Except Failure Table := do
  checkBinds m binds
  m.mapM fun x => (resolveMember m binds x).map (x.name, ·)

/-- Build the composition a plan describes, from the catalog alone — no instance is
made ([S-6]): instances in name order, each name valid and, when reserved, of the
reserved kind. -/
def Plan.members (c : Catalog) (p : Plan) : Except Failure Composition :=
  let sorted := p.instances.mergeSort fun a b => a.1 ≤ b.1
  match firstDup (sorted.map (·.1)) with
  | some name => .error (.name name)  -- a name twice: a namespace conflict ([E-2]; a dict in the implementation)
  | none => sorted.mapM fun (name, fid) =>
    if !validName name then .error (.name name)
    else match c.lookup fid with
      | none => .error (.unknown name fid)
      | some t =>
        match reservedKind name with
        | some k => if k != t.kind then .error (.reserved name t.kind k) else .ok { name := name, sig := t }
        | none => .ok { name := name, sig := t }

/-- The static check: every requirement of every member resolves ([S-6]). The
result is the binding table the running composition will have. -/
def Plan.check (c : Catalog) (p : Plan) : Except Failure Table := do
  let m ← p.members c
  checkComp m p.binds

/-- The members `x` depends on, in the table: its providers, requirements in declaration
order, a `many` binding's members in name order. -/
def depsOf (t : Table) (x : String) : List String :=
  match t.find? (·.1 == x) with
  | some (_, bs) => bs.flatMap (·.2.members)
  | none => []

/-- Depth-first visit of one member (`compose._topo_order`): a member already placed is
skipped, one on the current path closes a cycle, otherwise its dependencies are placed
first and then itself. `fuel` bounds the depth (the number of members suffices). -/
def visit (deps : String → List String) : Nat → List String → List String → String →
    Except Failure (List String)
  | fuel, path, acc, x =>
    if acc.contains x then .ok acc
    else if path.contains x then .error (.cycle x)
    else match fuel with
      | 0 => .error (.cycle x)
      | fuel + 1 => do
        let acc' ← (deps x).foldlM (fun a d => visit deps fuel (x :: path) a d) acc
        return acc' ++ [x]

/-- The dependency order of the named members ([E-4]), roots in the given (name) order. -/
def topo (deps : String → List String) (names : List String) : Except Failure (List String) :=
  names.foldlM (fun a x => visit deps (names.length + 1) [] a x) []

/-- The start order of a plan: a linearization of its dependency DAG, ties by name; a cycle
is the failure `cycle` ([E-4], [S-6]). -/
def Plan.order (c : Catalog) (p : Plan) : Except Failure (List String) := do
  let t ← p.check c
  topo (depsOf t) (t.map (·.1))

/-- What the static check says of a plan: its start order and its binding table
(`report.check_plan`). -/
def Plan.result (c : Catalog) (p : Plan) : Except Failure (List String × Table) := do
  let t ← p.check c
  let o ← topo (depsOf t) (t.map (·.1))
  return (o, t)

/-- Does a plan compose? -/
def Plan.composes (c : Catalog) (p : Plan) : Bool := (p.result c).toOption.isSome

-- Resolution is a function of the plan and the catalog: `Plan.check` is a pure function, so the
-- determinism of [S-8] is its shape, not a theorem (the earlier `check_deterministic` was `rfl`);
-- the golden set (`testdata/lean_golden/modules_golden.json`) is where it is checked against Python.
example (c : Catalog) (p : Plan) : p.check c = p.check c := rfl

/-! ## Removing and replacing members ([E-5], [E-9], [S-7]) -/

/-- Whether any member of the table is bound to `n`. -/
def Table.boundTo (t : Table) (n : String) : Bool :=
  t.any fun p => p.2.any (·.2.mentions n)

/-- Remove the member `n` and the explicit binds that mention it. -/
def Composition.remove (m : Composition) (n : String) : Composition := m.filter (·.name != n)

def removeBinds (binds : List Bind) (n : String) : List Bind :=
  binds.filter fun b => b.inst != n && b.provider != n

/-- Hot-plug: the member `n` with a new signature, every other member as it was ([E-9]). -/
def replaceMember (m : Composition) (n : String) (s : Signature) : Composition :=
  m.map fun x => if x.name == n then { x with sig := s } else x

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

instance {ε α : Type} [BEq ε] [BEq α] : BEq (Except ε α) where
  beq
    | .ok a, .ok b => a == b
    | .error a, .error b => a == b
    | _, _ => false

-- It composes: `design` takes `mind` from the kernel (the knot), `social` takes
-- `identity`, organizer and harness take every environment.
#guard operatorPlan.composes catalog

/-- The binding of `inst` for `iface` in a plan, if the plan composes. -/
def boundTo (c : Catalog) (p : Plan) (inst iface : String) : Option Binding :=
  match p.check c with
  | .ok table => (table.find? (·.1 == inst)).bind fun (_, bs) =>
      (bs.find? (·.1.iface.name == iface)).map (·.2)
  | .error _ => none

#guard boundTo catalog operatorPlan "social" "identity" == some (.one "identity")
#guard boundTo catalog operatorPlan "design" "mind" == some (.one "kernel")
#guard boundTo catalog operatorPlan "organizer" "env" ==
  some (.all ["design", "identity", "self", "social", "time", "user"])
-- The start order: every member after its providers, ties by name.
#guard operatorPlan.order catalog ==
  .ok ["codec", "kernel", "design", "identity", "self", "social", "time", "user", "organizer", "llm", "router", "harness"]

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

-- A cycle is refused ([E-4]); a reserved name is refused for another kind ([S-3]).
/-- Two environments requiring each other. -/
def ring : Catalog := ⟨
  [ ("ring_a", { kind := .env, provides := [env, ⟨"ring_a", 1⟩], requires := [⟨⟨"ring_b", 1⟩, false, false⟩] })
  , ("ring_b", { kind := .env, provides := [env, ⟨"ring_b", 1⟩], requires := [⟨⟨"ring_a", 1⟩, false, false⟩] }) ]⟩

#guard Plan.order ring ⟨[("ring_a", "ring_a"), ("ring_b", "ring_b")], []⟩ == .error (.cycle "ring_a")
#guard (Plan.check catalog ⟨[("codec", "time")], []⟩) == .error (.reserved "codec" .env .codec)
#guard (Plan.check catalog ⟨[("Bad-Name", "time")], []⟩) == .error (.name "Bad-Name")
#guard validName "a__b" == false && validName "llm_2" && validName "_a" == false

/-! ## Monadic helpers (`Except`) -/

theorem Except.bind_eq_ok {ε α β : Type} {x : Except ε α} {k : α → Except ε β} {r : β} :
    (x >>= k) = .ok r ↔ ∃ a, x = .ok a ∧ k a = .ok r := by
  cases x <;> simp [Bind.bind, Except.bind]

theorem Except.pure_eq_ok {ε α : Type} {a r : α} : (pure a : Except ε α) = .ok r ↔ a = r := by
  simp [Pure.pure, Except.pure]

theorem Except.map_eq_ok {ε α β : Type} {f : α → β} {x : Except ε α} {r : β} :
    Except.map f x = .ok r ↔ ∃ a, x = .ok a ∧ f a = r := by
  cases x <;> simp [Except.map]

/-- `foldlM` over `Except`: an invariant of the accumulator that every step keeps is kept. -/
theorem foldlM_ok_inv {ε α σ : Type} {step : σ → α → Except ε σ} {P : σ → Prop}
    (hstep : ∀ a d r, P a → step a d = .ok r → P r) :
    ∀ (l : List α) (acc r : σ), P acc → l.foldlM step acc = .ok r → P r := by
  intro l
  induction l with
  | nil => intro acc r h hr; rw [List.foldlM_nil, Except.pure_eq_ok] at hr; exact hr ▸ h
  | cons d l ih =>
    intro acc r h hr
    rw [List.foldlM_cons, Except.bind_eq_ok] at hr
    obtain ⟨a1, h1, h2⟩ := hr
    exact ih a1 r (hstep acc d a1 h h1) h2

/-- `foldlM` over `Except`, accumulating a list: every step only appends. -/
theorem foldlM_ok_prefix {ε α β : Type} {step : List β → α → Except ε (List β)}
    (hstep : ∀ a d r, step a d = .ok r → ∃ e, r = a ++ e) :
    ∀ (l : List α) (acc r : List β), l.foldlM step acc = .ok r → ∃ e, r = acc ++ e := by
  intro l
  induction l with
  | nil => intro acc r hr; rw [List.foldlM_nil, Except.pure_eq_ok] at hr; exact ⟨[], by simp [hr]⟩
  | cons d l ih =>
    intro acc r hr
    rw [List.foldlM_cons, Except.bind_eq_ok] at hr
    obtain ⟨a1, h1, h2⟩ := hr
    obtain ⟨e1, he1⟩ := hstep acc d a1 h1
    obtain ⟨e2, he2⟩ := ih a1 r h2
    exact ⟨e1 ++ e2, by simp [he2, he1]⟩

/-- `foldlM` over `Except`, accumulating a list: what every step puts in stays in. -/
theorem foldlM_ok_mem {ε α : Type} {step : List α → α → Except ε (List α)}
    (hstep : ∀ a d r, step a d = .ok r → ∃ e, r = a ++ e)
    (hmem : ∀ a d r, step a d = .ok r → d ∈ r) :
    ∀ (l : List α) (acc r : List α), l.foldlM step acc = .ok r → ∀ d ∈ l, d ∈ r := by
  intro l
  induction l with
  | nil => intro acc r _ d hd; simp at hd
  | cons d l ih =>
    intro acc r hr x hx
    rw [List.foldlM_cons, Except.bind_eq_ok] at hr
    obtain ⟨a1, h1, h2⟩ := hr
    rcases List.mem_cons.mp hx with rfl | hx
    · obtain ⟨e, he⟩ := foldlM_ok_prefix hstep l a1 r h2
      rw [he]; exact List.mem_append_left _ (hmem acc x a1 h1)
    · exact ih a1 r h2 x hx

/-- `mapM` over `Except`: every element of the result comes from an element of the input. -/
theorem mapM_ok_forall {ε α β : Type} {f : α → Except ε β} :
    ∀ (l : List α) (r : List β), l.mapM f = .ok r → ∀ b ∈ r, ∃ a ∈ l, f a = .ok b := by
  intro l
  induction l with
  | nil => intro r hr b hb; rw [List.mapM_nil, Except.pure_eq_ok] at hr; subst hr; simp at hb
  | cons a l ih =>
    intro r hr b hb
    rw [List.mapM_cons, Except.bind_eq_ok] at hr
    obtain ⟨b1, h1, hr⟩ := hr
    rw [Except.bind_eq_ok] at hr
    obtain ⟨bs, h2, hr⟩ := hr
    rw [Except.pure_eq_ok] at hr
    subst hr
    rcases List.mem_cons.mp hb with rfl | hb
    · exact ⟨a, List.mem_cons_self, h1⟩
    · obtain ⟨a', ha', hf⟩ := ih bs h2 b hb
      exact ⟨a', List.mem_cons_of_mem _ ha', hf⟩

/-- `mapM` over `Except`: every element of the input is mapped into the result. -/
theorem mapM_ok_mem {ε α β : Type} {f : α → Except ε β} :
    ∀ (l : List α) (r : List β), l.mapM f = .ok r → ∀ a ∈ l, ∃ b ∈ r, f a = .ok b := by
  intro l
  induction l with
  | nil => intro r _ a ha; simp at ha
  | cons a l ih =>
    intro r hr x hx
    rw [List.mapM_cons, Except.bind_eq_ok] at hr
    obtain ⟨b1, h1, hr⟩ := hr
    rw [Except.bind_eq_ok] at hr
    obtain ⟨bs, h2, hr⟩ := hr
    rw [Except.pure_eq_ok] at hr
    subst hr
    rcases List.mem_cons.mp hx with rfl | hx
    · exact ⟨b1, List.mem_cons_self, h1⟩
    · obtain ⟨b, hb, hf⟩ := ih bs h2 x hx
      exact ⟨b, List.mem_cons_of_mem _ hb, hf⟩

/-- `mapM` over `Except` is pointwise: if `f` agrees with `g` on the input, so do the results. -/
theorem mapM_congr {ε α β : Type} {f g : α → Except ε β} :
    ∀ (l : List α), (∀ a ∈ l, f a = g a) → l.mapM f = l.mapM g := by
  intro l
  induction l with
  | nil => intro _; rfl
  | cons a l ih =>
    intro h
    rw [List.mapM_cons, List.mapM_cons, h a List.mem_cons_self,
      ih (fun x hx => h x (List.mem_cons_of_mem _ hx))]

/-! ## Theorems about resolution ([S-3], [S-4]) -/

/-- A required (non-optional, non-many) requirement that resolves is bound to one
member: `resolveReq` never answers `.none` for it ([S-3]). -/
theorem resolveReq_required (m : Composition) (binds : List Bind) (self : String)
    (r : Requirement) (h₁ : r.optional = false) (h₂ : r.many = false) :
    resolveReq m binds self r ≠ .ok .none := by
  unfold resolveReq
  simp only [h₂, Bool.false_or]
  split
  · simp
  · split
    · split
      · simp
      · unfold resolveReq.resolveFits; simp only [h₂, Bool.false_eq_true, ↓reduceIte]
        split <;> simp [h₁]
    · unfold resolveReq.resolveFits; simp only [h₂, Bool.false_eq_true, ↓reduceIte]
      split <;> simp [h₁]

theorem resolveFits_ok_iff (self : String) (r : Requirement) (fits : List String) (b : Binding) :
    resolveReq.resolveFits self r fits = .ok b ↔
      (if r.many then b = .all fits
       else (∃ p, fits = [p] ∧ b = .one p) ∨ (fits = [] ∧ r.optional = true ∧ b = .none)) := by
  unfold resolveReq.resolveFits
  cases hm : r.many
  · simp only [Bool.false_eq_true, ↓reduceIte]
    cases fits with
    | nil => cases r.optional <;> simp <;> exact ⟨Eq.symm, Eq.symm⟩
    | cons p ps => cases ps <;> simp <;> exact ⟨Eq.symm, Eq.symm⟩
  · simp; exact ⟨Eq.symm, Eq.symm⟩

/-- The specification of `resolveReq` ([S-3], [S-4]): it binds `b` exactly when the explicit
bind (if any) names a provider, no provider at another version stands in the way, and
`b` is every fit (`many`), the single fit, or nothing (optional, no fit). -/
theorem resolveReq_ok_iff (m : Composition) (binds : List Bind) (self : String) (r : Requirement)
    (b : Binding) :
    resolveReq m binds self r = .ok b ↔
      ((explicitBind binds self r.iface.name).isSome → offersOf (candidates m binds self r) r.iface.name ≠ []) ∧
      (wrongOf (candidates m binds self r) r.iface ≠ [] → r.many = false ∧ fitsOf (candidates m binds self r) r.iface ≠ []) ∧
      (if r.many then b = .all (fitsOf (candidates m binds self r) r.iface)
       else (∃ p, fitsOf (candidates m binds self r) r.iface = [p] ∧ b = .one p) ∨
         (fitsOf (candidates m binds self r) r.iface = [] ∧ r.optional = true ∧ b = .none)) := by
  unfold resolveReq
  simp only
  cases he : explicitBind binds self r.iface.name <;>
  cases ho : (offersOf (candidates m binds self r) r.iface.name).isEmpty <;>
  cases hw : wrongOf (candidates m binds self r) r.iface <;>
  cases hm : r.many <;>
  cases hfe : (fitsOf (candidates m binds self r) r.iface).isEmpty <;>
  simp_all [resolveFits_ok_iff, List.isEmpty_iff, List.isEmpty_eq_false_iff]

/-! ## The dependency order ([E-4]) -/

/-- A list in which every element comes after all its dependencies. -/
inductive Ordered (deps : String → List String) : List String → Prop where
  | nil : Ordered deps []
  | snoc {l : List String} {x : String} : Ordered deps l → (∀ d ∈ deps x, d ∈ l) → Ordered deps (l ++ [x])

theorem visit_prefix (deps : String → List String) :
    ∀ (fuel : Nat) (path acc : List String) (x : String) (r : List String),
      visit deps fuel path acc x = .ok r → ∃ e, r = acc ++ e := by
  intro fuel
  induction fuel with
  | zero =>
    intro path acc x r h
    unfold visit at h
    split at h
    · simp at h; exact ⟨[], by simp [h]⟩
    · split at h
      · simp at h
      · simp at h
  | succ fuel ih =>
    intro path acc x r h
    unfold visit at h
    split at h
    · simp at h; exact ⟨[], by simp [h]⟩
    · split at h
      · simp at h
      · simp only [Except.bind_eq_ok] at h
        obtain ⟨acc', h1, h2⟩ := h
        rw [Except.pure_eq_ok] at h2
        obtain ⟨e, he⟩ := foldlM_ok_prefix (fun a d r hr => ih (x :: path) a d r hr) (deps x) acc acc' h1
        exact ⟨e ++ [x], by simp [← h2, he]⟩

theorem visit_mem (deps : String → List String) (fuel : Nat) (path acc : List String) (x : String)
    (r : List String) (h : visit deps fuel path acc x = .ok r) : x ∈ r := by
  unfold visit at h
  split at h
  · rename_i hc; simp at h; subst h; exact List.contains_iff_mem.mp hc
  · split at h
    · simp at h
    · split at h
      · simp at h
      · simp only [Except.bind_eq_ok] at h
        obtain ⟨acc', _, h2⟩ := h
        rw [Except.pure_eq_ok] at h2
        subst h2; simp

/-- The visit keeps the list ordered: a member is appended only after every dependency
of it is in the list. -/
theorem visit_ordered (deps : String → List String) :
    ∀ (fuel : Nat) (path acc : List String) (x : String) (r : List String),
      Ordered deps acc → visit deps fuel path acc x = .ok r → Ordered deps r := by
  intro fuel
  induction fuel with
  | zero =>
    intro path acc x r ho h
    unfold visit at h
    split at h
    · simp at h; exact h ▸ ho
    · split at h <;> simp at h
  | succ fuel ih =>
    intro path acc x r ho h
    unfold visit at h
    split at h
    · simp at h; exact h ▸ ho
    · split at h
      · simp at h
      · simp only [Except.bind_eq_ok] at h
        obtain ⟨acc', h1, h2⟩ := h
        rw [Except.pure_eq_ok] at h2
        subst h2
        have hpre := fun a d r hr => visit_prefix deps fuel (x :: path) a d r hr
        have ho' : Ordered deps acc' :=
          foldlM_ok_inv (fun a d r ha hr => ih (x :: path) a d r ha hr) (deps x) acc acc' ho h1
        have hall : ∀ d ∈ deps x, d ∈ acc' :=
          foldlM_ok_mem hpre (fun a d r hr => visit_mem deps fuel (x :: path) a d r hr) (deps x) acc acc' h1
        exact Ordered.snoc ho' hall

/-- The dependency order is ordered: every member after all its dependencies ([E-4]). -/
theorem topo_ordered (deps : String → List String) (names : List String) (r : List String)
    (h : topo deps names = .ok r) : Ordered deps r :=
  foldlM_ok_inv (fun a x r ha hr => visit_ordered deps _ [] a x r ha hr) names [] r Ordered.nil h

/-- The dependency order lists every member ([E-4]). -/
theorem topo_complete (deps : String → List String) (names : List String) (r : List String)
    (h : topo deps names = .ok r) : ∀ x ∈ names, x ∈ r :=
  foldlM_ok_mem (fun a x r hr => visit_prefix deps _ [] a x r hr)
    (fun a x r hr => visit_mem deps _ [] a x r hr) names [] r h

/-- In an ordered list, every dependency of a member appears before it. -/
theorem Ordered.before {deps : String → List String} :
    ∀ {l : List String}, Ordered deps l →
      ∀ x ∈ l, ∀ d ∈ deps x, ∃ pre post, l = pre ++ x :: post ∧ d ∈ pre := by
  intro l ho
  induction ho with
  | nil => intro x hx; simp at hx
  | @snoc l y hl hy ih =>
    intro x hx d hd
    rcases List.mem_append.mp hx with hx | hx
    · obtain ⟨pre, post, hl', hpre⟩ := ih x hx d hd
      exact ⟨pre, post ++ [y], by simp [hl'], hpre⟩
    · rw [List.mem_singleton] at hx
      subst hx
      exact ⟨l, [], rfl, hy d hd⟩

/-- The start order of a plan places every member after all the members it is bound to
([E-4]): `d ∈ depsOf t x` means `x` requires something `d` provides. -/
theorem order_after_deps (c : Catalog) (p : Plan) (t : Table) (l : List String)
    (ht : p.check c = .ok t) (hl : p.order c = .ok l) :
    ∀ x ∈ l, ∀ d ∈ depsOf t x, ∃ pre post, l = pre ++ x :: post ∧ d ∈ pre := by
  unfold Plan.order at hl
  rw [ht] at hl
  rw [Except.bind_eq_ok] at hl
  obtain ⟨a, ha, hl⟩ := hl
  cases ha
  exact Ordered.before (topo_ordered _ _ l hl)

/-- The start order of a plan lists every member of the plan ([E-4]). -/
theorem order_complete (c : Catalog) (p : Plan) (t : Table) (l : List String)
    (ht : p.check c = .ok t) (hl : p.order c = .ok l) : ∀ x ∈ t.map (·.1), x ∈ l := by
  unfold Plan.order at hl
  rw [ht] at hl
  rw [Except.bind_eq_ok] at hl
  obtain ⟨a, ha, hl⟩ := hl
  cases ha
  exact topo_complete _ _ l hl

/-! ## Removing a member ([E-5]) -/

theorem find?_filter_of_find? {α : Type} {p qf : α → Bool} :
    ∀ (l : List α) (b : α), l.find? p = some b → qf b = true → (l.filter qf).find? p = some b := by
  intro l
  induction l with
  | nil => intro b h; simp at h
  | cons a l ih =>
    intro b h hq
    rw [List.find?_cons] at h
    by_cases hp : p a = true
    · simp only [hp] at h; cases h
      simp [hq, hp]
    · simp only [Bool.not_eq_true] at hp
      simp only [hp] at h
      rw [List.filter_cons]
      split
      · rw [List.find?_cons]; simp only [hp]; exact ih b h hq
      · exact ih b h hq

theorem find?_filter_none {α : Type} {p qf : α → Bool} (l : List α) (h : l.find? p = none) :
    (l.filter qf).find? p = none := by
  rw [List.find?_eq_none] at h ⊢
  intro x hx; exact h x (List.mem_filter.mp hx).1

theorem filter_filter_of_imp {α : Type} {p qf : α → Bool} (l : List α) (h : ∀ x, p x = true → qf x = true) :
    (l.filter qf).filter p = l.filter p := by
  rw [List.filter_filter]
  apply List.filter_congr
  intro x _
  cases hp : p x
  · simp
  · simp [h x hp]

theorem offersOf_filter (cands : Composition) (iname : String) (n : String) :
    offersOf (cands.filter (·.name != n)) iname = (offersOf cands iname).filter (·.name != n) := by
  unfold offersOf; rw [List.filter_filter, List.filter_filter]
  apply List.filter_congr; intro x _; exact Bool.and_comm _ _

theorem fitsOf_filter (cands : Composition) (i : Interface) (n : String) :
    fitsOf (cands.filter (·.name != n)) i = (fitsOf cands i).filter (· != n) := by
  unfold fitsOf; rw [List.filter_map, List.filter_filter, List.filter_filter]
  apply congrArg; apply List.filter_congr; intro x _
  simp only [Function.comp]; exact Bool.and_comm _ _

theorem wrongOf_filter (cands : Composition) (i : Interface) (n : String) :
    wrongOf (cands.filter (·.name != n)) i = (wrongOf cands i).filter (·.name != n) := by
  unfold wrongOf; rw [List.filter_filter, List.filter_filter]
  apply List.filter_congr; intro x _; exact Bool.and_comm _ _

/-- A resolved binding that does not mention `n` has no fit named `n`. -/
theorem fits_not_mentioned (m : Composition) (binds : List Bind) (self n : String) (r : Requirement)
    (b : Binding) (h : resolveReq m binds self r = .ok b) (hn : b.mentions n = false) :
    n ∉ fitsOf (candidates m binds self r) r.iface := by
  rw [resolveReq_ok_iff] at h
  obtain ⟨_, _, h3⟩ := h
  intro hp
  simp only [Binding.mentions, Binding.members, List.contains_eq_mem, decide_eq_false_iff_not] at hn
  split at h3
  · subst h3; exact hn hp
  · rcases h3 with ⟨p', hp'', rfl⟩ | ⟨hfe, _, _⟩
    · rw [hp''] at hp; simp at hp; subst hp; simp at hn
    · rw [hfe] at hp; simp at hp

/-- Removing a member no other member is bound to leaves the other members' bindings exactly
as they were ([E-5]): a requirement of `self` resolves to the same binding in the composition
without `n` (and without the explicit binds mentioning `n`). -/
theorem resolveReq_remove (m : Composition) (binds : List Bind) (self n : String) (r : Requirement)
    (b : Binding) (hself : self ≠ n) (h : resolveReq m binds self r = .ok b) (hn : b.mentions n = false) :
    resolveReq (m.remove n) (removeBinds binds n) self r = .ok b := by
  have hnf := fits_not_mentioned m binds self n r b h hn
  cases hf : explicitBind binds self r.iface.name with
  | some bd =>
    -- `bd.provider ≠ n`: otherwise `self` would be bound to `n`
    have hprov : bd.provider ≠ n := by
      intro hp
      have hok := h
      rw [resolveReq_ok_iff] at hok
      obtain ⟨h1, h2, h3⟩ := hok
      have hx : ∀ x ∈ candidates m binds self r, x.name = n := by
        intro x hx
        unfold candidates at hx
        rw [hf] at hx
        have := (List.mem_filter.mp hx).2
        simpa [hp] using this
      have hfits : ∀ p ∈ fitsOf (candidates m binds self r) r.iface, p = n := by
        intro p hp'
        unfold fitsOf at hp'
        obtain ⟨x, hx', rfl⟩ := List.mem_map.mp hp'
        exact hx x (List.mem_filter.mp hx').1
      have hoff : offersOf (candidates m binds self r) r.iface.name ≠ [] := h1 (by simp [hf])
      -- some fit exists: a wrong offer forces a fit (h2); otherwise every offer fits
      have hne : fitsOf (candidates m binds self r) r.iface ≠ [] := by
        cases hw : wrongOf (candidates m binds self r) r.iface with
        | cons w ws => exact (h2 (by simp [hw])).2
        | nil =>
          intro hfe
          unfold fitsOf at hfe
          unfold wrongOf at hw
          unfold offersOf at hoff
          rw [List.filter_eq_nil_iff] at hw
          rw [List.map_eq_nil_iff, List.filter_eq_nil_iff] at hfe
          obtain ⟨x, hx'⟩ := List.exists_mem_of_ne_nil _ hoff
          have hx'' := List.mem_filter.mp hx'
          have h4 := hw x hx''.1
          have h5 := hfe x hx''.1
          simp [hx''.2] at h4 h5
          exact h5 h4
      obtain ⟨p, hp'⟩ := List.exists_mem_of_ne_nil _ hne
      have hpn := hfits p hp'
      subst hpn
      exact hnf hp'
    have he' : explicitBind (removeBinds binds n) self r.iface.name = some bd := by
      unfold explicitBind removeBinds
      apply find?_filter_of_find? binds bd hf
      have hi : bd.inst = self := by
        have := List.find?_some hf; simp at this; exact this.1
      simp [hi, hself, hprov]
    have hc' : candidates (m.remove n) (removeBinds binds n) self r = candidates m binds self r := by
      unfold candidates
      rw [he', hf]
      unfold Composition.remove
      apply filter_filter_of_imp
      intro x hx
      simp only [beq_iff_eq] at hx
      simp [hx, hprov]
    unfold resolveReq at h ⊢
    simp only at h ⊢
    rw [he', hc']
    rw [hf] at h
    exact h
  | none =>
    have he' : explicitBind (removeBinds binds n) self r.iface.name = none := by
      unfold explicitBind at hf
      unfold explicitBind removeBinds
      exact find?_filter_none binds hf
    have hc' : candidates (m.remove n) (removeBinds binds n) self r = (candidates m binds self r).filter (·.name != n) := by
      unfold candidates
      rw [he', hf]
      simp only [Composition.remove, List.filter_filter]
      apply List.filter_congr; intro x _; exact Bool.and_comm _ _
    rw [resolveReq_ok_iff] at h ⊢
    rw [he', hc', fitsOf_filter, wrongOf_filter]
    have hnf' : (fitsOf (candidates m binds self r) r.iface).filter (· != n) = fitsOf (candidates m binds self r) r.iface := by
      rw [List.filter_eq_self]
      intro p hp
      simp only [bne_iff_ne, ne_eq]
      intro hpn; subst hpn; exact hnf hp
    rw [hnf']
    obtain ⟨_, h2, h3⟩ := h
    refine ⟨by simp, ?_, h3⟩
    intro hw
    apply h2
    intro hw'
    apply hw
    rw [hw']
    rfl

theorem forM_ok_iff {ε α : Type} {f : α → Except ε Unit} :
    ∀ (l : List α), l.forM f = .ok () ↔ ∀ x ∈ l, f x = .ok () := by
  intro l
  induction l with
  | nil => simp [List.forM, Except.pure_eq_ok]
  | cons a l ih =>
    simp only [List.forM]
    rw [Except.bind_eq_ok]
    constructor
    · rintro ⟨u, hu, hl⟩ x hx
      rcases List.mem_cons.mp hx with rfl | hx
      · cases u; exact hu
      · exact ih.mp hl x hx
    · intro h
      exact ⟨(), h a List.mem_cons_self, ih.mpr fun x hx => h x (List.mem_cons_of_mem _ hx)⟩

/-- The binds validate exactly when each one does (their order only picks the first failure). -/
theorem checkBinds_ok_iff (m : Composition) (binds : List Bind) :
    checkBinds m binds = .ok () ↔ ∀ b ∈ binds, checkBind m b = .ok () := by
  unfold checkBinds
  rw [forM_ok_iff]
  constructor
  · intro h b hb; exact h b ((List.mergeSort_perm binds bindLE).mem_iff.mpr hb)
  · intro h b hb; exact h b ((List.mergeSort_perm binds bindLE).mem_iff.mp hb)

/-- `mapM` over a filtered list, when the function agrees on the kept elements and the filter
on results mirrors the filter on inputs. -/
theorem mapM_filter {ε α β : Type} {f f' : α → Except ε β} {q : α → Bool} {q' : β → Bool} :
    ∀ (l : List α) (r : List β), l.mapM f = .ok r → (∀ x ∈ l, q x = true → f' x = f x) →
      (∀ x ∈ l, ∀ y, f x = .ok y → q' y = q x) → (l.filter q).mapM f' = .ok (r.filter q') := by
  intro l
  induction l with
  | nil => intro r hr _ _; rw [List.mapM_nil, Except.pure_eq_ok] at hr; subst hr; simp [Pure.pure, Except.pure]
  | cons a l ih =>
    intro r hr hf hq
    rw [List.mapM_cons, Except.bind_eq_ok] at hr
    obtain ⟨b1, h1, hr⟩ := hr
    rw [Except.bind_eq_ok] at hr
    obtain ⟨bs, h2, hr⟩ := hr
    rw [Except.pure_eq_ok] at hr
    subst hr
    have ih' := ih bs h2 (fun x hx => hf x (List.mem_cons_of_mem _ hx)) (fun x hx => hq x (List.mem_cons_of_mem _ hx))
    have hqa := hq a List.mem_cons_self b1 h1
    rw [List.filter_cons, List.filter_cons, hqa]
    cases hqa' : q a
    · simpa [hqa'] using ih'
    · simp only [↓reduceIte]
      rw [List.mapM_cons, hf a List.mem_cons_self hqa', h1]
      simp [Bind.bind, Except.bind, ih', Pure.pure, Except.pure]

theorem boundTo_false {t : Table} {n : String} (h : t.boundTo n = false) :
    ∀ p ∈ t, ∀ z ∈ p.2, z.2.mentions n = false := by
  intro p hp z hz
  unfold Table.boundTo at h
  rw [List.any_eq_false] at h
  have := h p hp
  cases hc : z.snd.mentions n with
  | false => rfl
  | true => exact absurd (List.any_eq_true.mpr ⟨z, hz, hc⟩) this

/-- Removing a member nobody is bound to from a resolved composition leaves a composition
that resolves, with every other member's bindings as they were ([E-5]). -/
theorem checkComp_remove (m : Composition) (binds : List Bind) (n : String) (t : Table)
    (h : checkComp m binds = .ok t) (hn : t.boundTo n = false) :
    checkComp (m.remove n) (removeBinds binds n) = .ok (t.filter (·.1 != n)) := by
  unfold checkComp at h ⊢
  rw [Except.bind_eq_ok] at h
  obtain ⟨u, hb, h⟩ := h
  cases u
  rw [Except.bind_eq_ok]
  refine ⟨(), ?_, ?_⟩
  · -- the remaining binds still validate: their instance and provider are still members
    rw [checkBinds_ok_iff] at hb ⊢
    intro b hb'
    have hmem := (List.mem_filter.mp hb').1
    have hbn := (List.mem_filter.mp hb').2
    simp only [Bool.and_eq_true, bne_iff_ne, ne_eq] at hbn
    have hok := hb b hmem
    unfold checkBind at hok ⊢
    cases hx : m.find? (·.name == b.inst) with
    | none => rw [hx] at hok; simp at hok
    | some x =>
      rw [hx] at hok
      have hxn : (x.name != n) = true := by
        have := List.find?_some hx; simp at this; simp [this, hbn.1]
      unfold Composition.remove
      rw [find?_filter_of_find? m x hx hxn]
      cases h1 : x.sig.requires.any (·.iface.name == b.iface)
      · simp [h1] at hok
      · cases h2 : m.any (·.name == b.provider)
        · simp [h1, h2] at hok
        · have h3 : (m.filter (·.name != n)).any (·.name == b.provider) = true := by
            rw [List.any_eq_true] at h2 ⊢
            obtain ⟨y, hy, hyp⟩ := h2
            exact ⟨y, List.mem_filter.mpr ⟨hy, by simp at hyp; simp [hyp, hbn.2]⟩, hyp⟩
          simp [h1, h3]
  · apply mapM_filter m t h
    · intro x hx hq
      obtain ⟨y, hy, hfy⟩ := mapM_ok_mem m t h x hx
      rw [Except.map_eq_ok] at hfy
      obtain ⟨bs, hbs, rfl⟩ := hfy
      have hself : x.name ≠ n := by simpa [bne_iff_ne] using hq
      have : resolveMember (m.remove n) (removeBinds binds n) x = resolveMember m binds x := by
        unfold resolveMember
        apply mapM_congr
        intro r hr
        obtain ⟨z, hz, hfz⟩ := mapM_ok_mem _ bs hbs r hr
        rw [Except.map_eq_ok] at hfz
        obtain ⟨bz, hbz, rfl⟩ := hfz
        have hzn := boundTo_false hn _ hy _ hz
        rw [hbz, resolveReq_remove m binds x.name n r bz hself hbz hzn]
      rw [this]
    · intro x _ y hy
      rw [Except.map_eq_ok] at hy
      obtain ⟨bs, _, rfl⟩ := hy
      rfl

/-! ## Replacing a member ([E-9], [S-7]) -/

theorem replace_name (n : String) (s : Signature) (x : Member) :
    (if x.name == n then { x with sig := s } else x).name = x.name := by
  split <;> rfl

/-- A name-based filter commutes with replacement. -/
theorem filter_replace (m : Composition) (n : String) (s : Signature) (q : String → Bool) :
    (replaceMember m n s).filter (fun x => q x.name) = replaceMember (m.filter (fun x => q x.name)) n s := by
  unfold replaceMember
  rw [List.filter_map]
  apply congrArg
  apply List.filter_congr
  intro x _
  simp only [Function.comp, replace_name]

theorem candidates_replace (m : Composition) (binds : List Bind) (self n : String) (s : Signature)
    (r : Requirement) :
    candidates (replaceMember m n s) binds self r = replaceMember (candidates m binds self r) n s := by
  unfold candidates
  cases explicitBind binds self r.iface.name with
  | some bd => exact filter_replace m n s (· == bd.provider)
  | none => exact filter_replace m n s (· != self)

/-- The fits other than `n` are the same before and after replacing `n`. -/
theorem fitsOf_replace (c : Composition) (n : String) (s : Signature) (i : Interface) :
    (fitsOf (replaceMember c n s) i).filter (· != n) = (fitsOf c i).filter (· != n) := by
  unfold fitsOf replaceMember
  simp only [List.filter_map, List.map_map, List.filter_filter, Function.comp_def, replace_name]
  apply congrArg
  apply List.filter_congr
  intro x _
  cases hx : x.name == n
  · simp
  · simp [bne, hx]

/-- Hot-plugging a member changes no binding of another member unless that binding involved
the replaced member before or after ([E-9], [S-7]): if `self`'s requirement resolved to `b`
before and to `b'` after replacing `n`, and neither mentions `n`, then `b' = b`. -/
theorem resolveReq_replace (m : Composition) (binds : List Bind) (self n : String) (s : Signature)
    (r : Requirement) (b b' : Binding)
    (h : resolveReq m binds self r = .ok b) (h' : resolveReq (replaceMember m n s) binds self r = .ok b')
    (hn : b.mentions n = false) (hn' : b'.mentions n = false) : b' = b := by
  have hnf := fits_not_mentioned m binds self n r b h hn
  have hnf' := fits_not_mentioned (replaceMember m n s) binds self n r b' h' hn'
  have hfits : fitsOf (candidates (replaceMember m n s) binds self r) r.iface =
      fitsOf (candidates m binds self r) r.iface := by
    have e := fitsOf_replace (candidates m binds self r) n s r.iface
    rw [← candidates_replace] at e
    rw [List.filter_eq_self.mpr, List.filter_eq_self.mpr] at e
    · exact e
    · intro p hp; simp only [bne_iff_ne, ne_eq]; intro hpn; subst hpn; exact hnf hp
    · intro p hp; simp only [bne_iff_ne, ne_eq]; intro hpn; subst hpn; exact hnf' hp
  rw [resolveReq_ok_iff] at h h'
  obtain ⟨_, _, h3⟩ := h
  obtain ⟨_, _, h3'⟩ := h'
  rw [hfits] at h3'
  split at h3
  · rename_i hm; simp only [hm, ↓reduceIte] at h3'; rw [h3, h3']
  · rename_i hm; simp only [hm, Bool.false_eq_true, ↓reduceIte] at h3'
    rcases h3 with ⟨p, hp, rfl⟩ | ⟨hp, _, rfl⟩ <;>
    rcases h3' with ⟨p', hp', rfl⟩ | ⟨hp', _, rfl⟩
    · rw [hp] at hp'; simp at hp'; rw [hp']
    · rw [hp] at hp'; simp at hp'
    · rw [hp] at hp'; simp at hp'
    · rfl

/-! ## Names are distinct ([E-2]) -/

theorem mapM_names {ε : Type} {f : String × String → Except ε Member}
    (hf : ∀ a b, f a = .ok b → b.name = a.1) :
    ∀ (l : List (String × String)) (r : List Member), l.mapM f = .ok r → r.map (·.name) = l.map (·.1) := by
  intro l
  induction l with
  | nil => intro r hr; rw [List.mapM_nil, Except.pure_eq_ok] at hr; subst hr; rfl
  | cons a l ih =>
    intro r hr
    rw [List.mapM_cons, Except.bind_eq_ok] at hr
    obtain ⟨b, hb, hr⟩ := hr
    rw [Except.bind_eq_ok] at hr
    obtain ⟨bs, hbs, hr⟩ := hr
    rw [Except.pure_eq_ok] at hr
    subst hr
    simp [hf a b hb, ih bs hbs]

/-- The members a plan builds have distinct names: two instances with the same name are the failure `name`
([E-2]: a namespace conflict). -/
theorem members_distinct_names (c : Catalog) (p : Plan) (m : Composition) (h : p.members c = .ok m) :
    m.distinctNames = true := by
  unfold Plan.members at h
  simp only at h
  split at h
  · cases h
  · rename_i hdup
    have hn := mapM_names (fun a b hab => by
      split at hab
      · cases hab
      · split at hab
        · cases hab
        · split at hab
          · split at hab
            · cases hab
            · cases hab; rfl
          · cases hab; rfl) _ _ h
    unfold Composition.distinctNames Composition.names
    rw [hn, hdup]
    rfl

/-! ## Removing a member others still use ([E-5]) -/

/-- A binding without the member `n`: a `many` binding drops it, a single binding to it becomes `.none`. -/
def Binding.drop (b : Binding) (n : String) : Binding :=
  match b with
  | .one p => if p = n then .none else .one p
  | .all ps => .all (ps.filter (· != n))
  | .none => .none

/-- The table without the member `n`: its row removed, `n` dropped from every binding. -/
def Table.remove (t : Table) (n : String) : Table :=
  (t.filter (·.1 != n)).map fun (x, bs) => (x, bs.map fun (r, b) => (r, b.drop n))

/-- When `n` may be removed from a resolved composition: no explicit bind names it as a provider, and every
single binding to it is of an optional requirement that no other member offers at the wrong version (such an
offer is tolerated only while a fit exists). Required single bindings to `n` make it indispensable. -/
def Table.removable (m : Composition) (binds : List Bind) (t : Table) (n : String) : Prop :=
  (∀ b ∈ binds, b.provider ≠ n) ∧
  ∀ x ∈ t, ∀ z ∈ x.2, z.2 = .one n → z.1.optional = true ∧ wrongOf (candidates m binds x.1 z.1) z.1.iface = []

theorem drop_of_not_mentions (b : Binding) (n : String) (h : b.mentions n = false) : b.drop n = b := by
  cases b with
  | one p =>
    simp only [Binding.mentions, Binding.members, List.contains_cons, List.contains_nil, Bool.or_false, beq_eq_false_iff_ne] at h
    simp [Binding.drop, Ne.symm h]
  | all ps =>
    simp only [Binding.mentions, Binding.members, List.contains_eq_mem, decide_eq_false_iff_not] at h
    simp only [Binding.drop, Binding.all.injEq]
    rw [List.filter_eq_self]
    intro p hp; simp only [bne_iff_ne, ne_eq]; intro hpn; subst hpn; exact h hp
  | none => rfl

/-- Removing a member no one needs resolves every other member's requirement to its old binding without `n`
([E-5]). -/
theorem resolveReq_remove_drop (m : Composition) (binds : List Bind) (self n : String) (r : Requirement)
    (b : Binding) (hself : self ≠ n) (h : resolveReq m binds self r = .ok b)
    (hbind : ∀ bd ∈ binds, bd.provider ≠ n)
    (hone : b = .one n → r.optional = true ∧ wrongOf (candidates m binds self r) r.iface = []) :
    resolveReq (m.remove n) (removeBinds binds n) self r = .ok (b.drop n) := by
  cases hm : b.mentions n with
  | false => rw [drop_of_not_mentions b n hm]; exact resolveReq_remove m binds self n r b hself h hm
  | true =>
    -- `n` is among the fits, so there is no explicit bind (its provider is not `n`)
    have hok := h
    rw [resolveReq_ok_iff] at hok
    obtain ⟨h1, h2, h3⟩ := hok
    have hfit : n ∈ fitsOf (candidates m binds self r) r.iface := by
      simp only [Binding.mentions, List.contains_eq_mem, decide_eq_true_eq] at hm
      split at h3
      · subst h3; exact hm
      · rcases h3 with ⟨p, hp, rfl⟩ | ⟨-, -, rfl⟩
        · simp only [Binding.members, List.mem_singleton] at hm; subst hm; rw [hp]; simp
        · simp [Binding.members] at hm
    have hcand : n ∈ (candidates m binds self r).map (·.name) := by
      unfold fitsOf at hfit
      obtain ⟨x, hx, rfl⟩ := List.mem_map.mp hfit
      exact List.mem_map.mpr ⟨x, (List.mem_filter.mp hx).1, rfl⟩
    have hex : explicitBind binds self r.iface.name = none := by
      cases he : explicitBind binds self r.iface.name with
      | none => rfl
      | some bd =>
        exfalso
        have hbd := hbind bd (List.mem_of_find?_eq_some he)
        unfold candidates at hcand
        rw [he] at hcand
        obtain ⟨x, hx, hxn⟩ := List.mem_map.mp hcand
        have := (List.mem_filter.mp hx).2
        simp only [beq_iff_eq] at this
        exact hbd (by rw [← this]; exact hxn)
    have hex' : explicitBind (removeBinds binds n) self r.iface.name = none := by
      unfold explicitBind at hex
      unfold explicitBind removeBinds
      exact find?_filter_none binds hex
    have hc' : candidates (m.remove n) (removeBinds binds n) self r = (candidates m binds self r).filter (·.name != n) := by
      unfold candidates
      rw [hex', hex]
      simp only [Composition.remove, List.filter_filter]
      apply List.filter_congr; intro x _; exact Bool.and_comm _ _
    rw [resolveReq_ok_iff, hex', hc', fitsOf_filter, wrongOf_filter]
    refine ⟨by simp, ?_, ?_⟩
    · -- no provider at the wrong version is left: there was none, or (single binding to `n`) none by hypothesis
      intro hw
      exfalso
      apply hw
      split at h3
      · rename_i hmany
        have hw0 : wrongOf (candidates m binds self r) r.iface = [] := by
          by_cases hw' : wrongOf (candidates m binds self r) r.iface = []
          · exact hw'
          · have := (h2 hw').1; simp [hmany] at this
        rw [hw0]; rfl
      · rcases h3 with ⟨p, hp, rfl⟩ | ⟨hfe, -, rfl⟩
        · simp only [Binding.mentions, Binding.members, List.contains_cons, List.contains_nil, Bool.or_false,
            beq_iff_eq] at hm
          subst hm
          rw [(hone rfl).2]; rfl
        · rw [hfe] at hfit; simp at hfit
    · split
      · rename_i hmany
        simp only [hmany, ↓reduceIte] at h3
        subst h3
        rfl
      · rename_i hmany
        simp only [hmany, Bool.false_eq_true, ↓reduceIte] at h3
        rcases h3 with ⟨p, hp, rfl⟩ | ⟨hfe, -, rfl⟩
        · simp only [Binding.mentions, Binding.members, List.contains_cons, List.contains_nil, Bool.or_false,
            beq_iff_eq] at hm
          subst hm
          right
          refine ⟨by rw [hp]; simp, (hone rfl).1, by simp [Binding.drop]⟩
        · rw [hfe] at hfit; simp at hfit

/-- `mapM` over `Except`: a pointwise refinement of the function maps the result. -/
theorem mapM_map {ε α β γ : Type} {f : α → Except ε β} {f' : α → Except ε γ} {g : β → γ} :
    ∀ (l : List α) (r : List β), l.mapM f = .ok r → (∀ a ∈ l, ∀ b, f a = .ok b → f' a = .ok (g b)) →
      l.mapM f' = .ok (r.map g) := by
  intro l
  induction l with
  | nil => intro r hr _; rw [List.mapM_nil, Except.pure_eq_ok] at hr; subst hr; rfl
  | cons a l ih =>
    intro r hr hf
    rw [List.mapM_cons, Except.bind_eq_ok] at hr
    obtain ⟨b1, h1, hr⟩ := hr
    rw [Except.bind_eq_ok] at hr
    obtain ⟨bs, h2, hr⟩ := hr
    rw [Except.pure_eq_ok] at hr
    subst hr
    rw [List.mapM_cons, hf a List.mem_cons_self b1 h1]
    simp [Bind.bind, Except.bind, ih bs h2 (fun x hx => hf x (List.mem_cons_of_mem _ hx)), Pure.pure, Except.pure]

/-- The remaining binds still validate after removing `n`: their instance and provider are still members. -/
theorem checkBinds_remove (m : Composition) (binds : List Bind) (n : String) (hb : checkBinds m binds = .ok ()) :
    checkBinds (m.remove n) (removeBinds binds n) = .ok () := by
  rw [checkBinds_ok_iff] at hb ⊢
  intro b hb'
  have hmem := (List.mem_filter.mp hb').1
  have hbn := (List.mem_filter.mp hb').2
  simp only [Bool.and_eq_true, bne_iff_ne, ne_eq] at hbn
  have hok := hb b hmem
  unfold checkBind at hok ⊢
  cases hx : m.find? (·.name == b.inst) with
  | none => rw [hx] at hok; simp at hok
  | some x =>
    rw [hx] at hok
    have hxn : (x.name != n) = true := by
      have := List.find?_some hx; simp at this; simp [this, hbn.1]
    unfold Composition.remove
    rw [find?_filter_of_find? m x hx hxn]
    cases h1 : x.sig.requires.any (·.iface.name == b.iface)
    · simp [h1] at hok
    · cases h2 : m.any (·.name == b.provider)
      · simp [h1, h2] at hok
      · have h3 : (m.filter (·.name != n)).any (·.name == b.provider) = true := by
          rw [List.any_eq_true] at h2 ⊢
          obtain ⟨y, hy, hyp⟩ := h2
          exact ⟨y, List.mem_filter.mpr ⟨hy, by simp at hyp; simp [hyp, hbn.2]⟩, hyp⟩
        simp [h1, h3]

/-- Removing a member no one needs (`Table.removable`) from a resolved composition leaves a composition that
resolves, to the old table without that member: dropped from every `many` binding, optional single bindings
to it now empty ([E-5]: the mind keeps running with the remaining modules). -/
theorem checkComp_remove_drop (m : Composition) (binds : List Bind) (n : String) (t : Table)
    (h : checkComp m binds = .ok t) (hr : Table.removable m binds t n) :
    checkComp (m.remove n) (removeBinds binds n) = .ok (t.remove n) := by
  unfold checkComp at h ⊢
  rw [Except.bind_eq_ok] at h
  obtain ⟨u, hb, h⟩ := h
  cases u
  rw [Except.bind_eq_ok]
  refine ⟨(), checkBinds_remove m binds n hb, ?_⟩
  unfold Table.remove
  have hfil := mapM_filter (f' := fun x => (resolveMember m binds x).map (x.name, ·)) (q := (·.name != n))
    (q' := (·.1 != n)) m t h (fun _ _ _ => rfl) (fun x _ y hy => by
      rw [Except.map_eq_ok] at hy; obtain ⟨bs, _, rfl⟩ := hy; rfl)
  apply mapM_map _ _ hfil
  intro x hx y hy
  have hxn : x.name ≠ n := by simpa [bne_iff_ne] using (List.mem_filter.mp hx).2
  rw [Except.map_eq_ok] at hy
  obtain ⟨bs, hbs, rfl⟩ := hy
  rw [Except.map_eq_ok]
  refine ⟨bs.map fun (r, b) => (r, b.drop n), ?_, rfl⟩
  have hrow : (x.name, bs) ∈ t := by
    obtain ⟨y, hy, hfy⟩ := mapM_ok_mem m t h x (List.mem_filter.mp hx).1
    rw [Except.map_eq_ok] at hfy
    obtain ⟨bs', hbs', rfl⟩ := hfy
    rw [hbs] at hbs'
    cases hbs'
    exact hy
  unfold resolveMember at hbs ⊢
  apply mapM_map _ _ hbs
  intro r hr' bz hbz
  rw [Except.map_eq_ok] at hbz
  obtain ⟨b, hb', rfl⟩ := hbz
  rw [Except.map_eq_ok]
  refine ⟨b.drop n, ?_, rfl⟩
  have hz : (r, b) ∈ bs := by
    obtain ⟨z, hz, hfz⟩ := mapM_ok_mem _ bs hbs r hr'
    rw [Except.map_eq_ok] at hfz
    obtain ⟨b', hb'', rfl⟩ := hfz
    rw [hb'] at hb''
    cases hb''
    exact hz
  exact resolveReq_remove_drop m binds x.name n r b hxn hb' hr.1 (hr.2 (x.name, bs) hrow (r, b) hz)

/-! ## The apply step of a change ([S-7], [E-9]) -/

/-- Applying a change: the composition's binding table becomes the new plan's when it checks; a plan that does not
compose leaves the running table — all or nothing. -/
def applyChange (old : Table) (c : Catalog) (p : Plan) : Table :=
  match p.check c with
  | .ok t => t
  | .error _ => old

/-- A refused change leaves every member and every binding as it was ([S-7], [E-9]). -/
theorem applyChange_refused (old : Table) (c : Catalog) (p : Plan) (f : Failure) (h : p.check c = .error f) :
    applyChange old c p = old := by
  simp [applyChange, h]

/-- An accepted change installs exactly the checked table ([S-7], [E-9]). -/
theorem applyChange_ok (old : Table) (c : Catalog) (p : Plan) (t : Table) (h : p.check c = .ok t) :
    applyChange old c p = t := by
  simp [applyChange, h]

/-- Locality of a hot-plug ([S-7], [E-9]): `resolveReq_replace` — replacing one member changes no binding of
another member unless that binding involved the replaced one, before or after. -/
theorem applyChange_local (m : Composition) (binds : List Bind) (self n : String) (s : Signature)
    (r : Requirement) (b b' : Binding)
    (h : resolveReq m binds self r = .ok b) (h' : resolveReq (replaceMember m n s) binds self r = .ok b')
    (hn : b.mentions n = false) (hn' : b'.mentions n = false) : b' = b :=
  resolveReq_replace m binds self n s r b b' h h' hn hn'

end Mindform
