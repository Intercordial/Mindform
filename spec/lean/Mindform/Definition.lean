import Mindform.Module

/-!
# Mindform.Definition — the definition language ([D-1]..[D-5], [D-9]; R2 §2–3)

A mind's design is a program whose last def is `mind(me: Self) -> Mind`; the kernel
takes its fixed point. This file models the language of `src/mindform/definition/`
(`types.py`, `check.py`, `eval.py`): its types and subtyping, its programs, the type
check and the symbolic evaluation to a **plan** — the canonical form two designs are
compared by ([D-4]). The golden set `testdata/lean_golden/definition_golden.json` is
exported from `eval` and replayed by the Python implementation.

What the model leaves out, on purpose: source positions and the exact wording of
errors (an error is a string), the operator's bounds ([D-8], a separate check in
Python), the size limits of [D-3] other than the evaluation budget (`fuel`), floating
point literals (numbers are integers; `int <= float` still holds), warnings.

## Definitions and theorems

Definitions
* `Scalar`, `Ty`, `Params` — the types: module types (the interfaces provided), lists, dicts, functor
  types with omittable parameters, `Mind`, `Self`, scalars, `data`, `never` ([D-2]).
* `isData`, `sub`, `subParams`, `join` — subtyping: width on modules, contra/covariance on functors,
  covariance on lists and dicts, `int <= float`, and the least upper bound of list elements ([D-2]).
* `typeName` — the CamelCase type name of an interface (`kernel.events` ↦ `KernelEvents`).
* `Lit`, `Expr`, `Param`, `Def`, `Program` — the syntax ([D-1]).
* `FunctorType`, `Globals`, `Globals.ofCatalog`, `paramTy`, `FunctorType.fnTy` — a catalog functor's type in
  the language: positional parameters are its explicit requirements, every one but `mind` omittable,
  the result is the intersection of what it provides ([D-2]).
* `check`, `checkDef`, `typeOf` — the type check ([D-2], [D-3], [D-5]).
* `Value`, `Node`, `Dep`, `MindV`, `EvalState`, `EvalM` — the symbolic values: `me`, literals, nodes (one
  application of a functor, compared by identity), lists, dicts, functor values, mind structures.
* `evalE`, `callDef`, `apply`, `applyCatalog`, `builtin`, `extendM`, `removeEnvs`, `operatorOf` — evaluation
  ([D-4], [D-5], [D-9]).
* `Plan`, `PMember`, `buildPlan`, `evalProgram`, `design` — the plan: members by instance name (functor, parameters,
  explicit bindings), LLM routes and route parameters ([D-4]); `Plan.toModule` is the plan the kernel
  composes (kernel, codec and router added), checked by `Mindform.Plan.check` ([S-6]).
* `v0`, `houseCatalog`, `houseParams`, `houseGlobals`, `operatorProgram` — the initial definition
  `return operator(me)` ([G-1]) and Sora's house: its catalog in the language and the operator's design as a
  program ([D-9]); the `#guard`s check that `v0` yields the operator plan of `Mindform.Module`, that it composes
  with `design` bound to the kernel's `mind`, and the functor types of R2 §2.3.
* `effectiveEnvs`, `extendEnvs` — the environments an M8 genome yields and what `extend` leaves (R2 §9).

Theorems
* `sub_refl`, `sub_trans` (with `subParams_refl`, `subParams_trans`) — subtyping is a preorder ([D-2]).
* `join_sub_left`, `join_sub_right` — the join of two types is above both ([D-2]).
* `eval_deterministic` — the same program and catalog give the same plan ([D-4]).
* `v0_is_operator` — evaluating `def mind(me: Self) -> Mind: return operator(me)` is evaluating the
  operator's design: the fixed point of the initial definition is the operator's mind ([G-1], [S-5]).
* `extendEnvs_effective` — `extend(operator(me), add=A, remove=R)` leaves exactly the environments the M8
  genome `effective_envs` yields, when nothing pinned is removed and what is added is available (R2 §9).

Not proven here (see the M12 report): progress / preservation for the evaluator. The evaluator is executable
and agrees with Python on the golden set; its typing invariants are checked by the golden cases, not by a theorem.
-/

namespace Mindform.Definition

open Mindform

/-! ## Types ([D-2]) -/

inductive Scalar where
  | str | int | float | bool | none
deriving DecidableEq, Repr

def Scalar.name : Scalar → String
  | .str => "str" | .int => "int" | .float => "float" | .bool => "bool" | .none => "None"

mutual
/-- The types of the definition language. A module type lists the interfaces a module
provides (`[]`: any module); `A & B` is the module type with both. -/
inductive Ty where
  | mod (ifaces : List Interface)
  | list (t : Ty)
  | dict (t : Ty)
  | fn (ps : Params) (r : Ty)
  | mind
  | self
  | scalar (s : Scalar)
  /-- any value built from literals: route parameters and tuned values -/
  | data
  /-- the element type of an empty list: below everything -/
  | never
deriving DecidableEq, Repr
/-- The parameters of a functor type, each possibly omittable (`A?`). -/
inductive Params where
  | nil
  | cons (t : Ty) (opt : Bool) (rest : Params)
deriving DecidableEq, Repr
end

def Params.ofList : List (Ty × Bool) → Params
  | [] => .nil
  | (t, o) :: rest => .cons t o (Params.ofList rest)

def Params.toList : Params → List (Ty × Bool)
  | .nil => []
  | .cons t o rest => (t, o) :: rest.toList

def Params.length : Params → Nat
  | .nil => 0
  | .cons _ _ rest => rest.length + 1

/-- Whether a type is data: scalars, `data`, `never`, and lists and dicts of data. -/
def isData : Ty → Bool
  | .scalar _ | .data | .never => true
  | .list t | .dict t => isData t
  | _ => false

/-- Every parameter omittable. -/
def Params.allOpt : Params → Bool
  | .nil => true
  | .cons _ o rest => o && rest.allOpt

mutual
/-- `sub a b`: `a <= b` ([D-2]). Width on modules (providing more is a subtype); `int <= float`;
lists and dicts covariant; functors contravariant in parameters, covariant in results, an
omittable parameter accepts an argument (`Fn[A?, B] <= Fn[A, B]`) and extra parameters of the
subtype must be omittable; every data type is below `data`; `never` is below everything.
(`sup a b` is `sub b a`, spelled out so that the recursion is structural: `sup_eq_sub`.) -/
def sub : Ty → Ty → Bool
  | .never, _ => true
  | .mod a, .mod b => b.all (a.contains ·)
  | .scalar a, .scalar b => a == b || (a == .int && b == .float)
  | .scalar _, .data => true
  | .list a, .list b => sub a b
  | .list a, .data => isData a
  | .dict a, .dict b => sub a b
  | .dict a, .data => isData a
  | .fn ps r, .fn qs s => subParams ps qs && sub r s
  | .mind, .mind => true
  | .self, .self => true
  | .data, .data => true
  | _, _ => false
/-- `subParams ps qs`: a functor with parameters `ps` may stand where one with `qs` is expected. -/
def subParams : Params → Params → Bool
  | .nil, .nil => true
  | .cons _ o rest, .nil => o && rest.allOpt
  | .nil, .cons _ _ _ => false
  | .cons p po ps, .cons q qo qs => sup p q && (!qo || po) && subParams ps qs
/-- `sup a b = sub b a`. -/
def sup : Ty → Ty → Bool
  | _, .never => true
  | .mod a, .mod b => a.all (b.contains ·)
  | .scalar a, .scalar b => b == a || (b == .int && a == .float)
  | .data, .scalar _ => true
  | .list a, .list b => sup a b
  | .data, .list b => isData b
  | .dict a, .dict b => sup a b
  | .data, .dict b => isData b
  | .fn ps r, .fn qs s => supParams ps qs && sup r s
  | .mind, .mind => true
  | .self, .self => true
  | .data, .data => true
  | _, _ => false
/-- `supParams ps qs = subParams qs ps`. -/
def supParams : Params → Params → Bool
  | .nil, .nil => true
  | .nil, .cons _ o rest => o && rest.allOpt
  | .cons _ _ _, .nil => false
  | .cons p po ps, .cons q qo qs => sub p q && (!po || qo) && supParams ps qs
end

/-- The least common supertype of two list elements, when there is one worth having. -/
def join (a b : Ty) : Option Ty :=
  if sub a b then some b
  else if sub b a then some a
  else match a, b with
    | .mod x, .mod y => some (.mod (x.filter (y.contains ·)))
    | _, _ => if isData a && isData b then some .data else none

/-- The type name of an interface: `identity` ↦ `Identity`, `kernel.events` ↦ `KernelEvents`,
`llm` ↦ `LLM` (`types.type_name`). -/
def typeName (iface : String) : String :=
  if iface == "llm" then "LLM"
  else String.join <| (iface.splitOn ".").flatMap fun seg => (seg.splitOn "_").map fun part =>
    match part.toList with
    | [] => ""
    | c :: cs => String.ofList (c.toUpper :: cs)

/-! ## Syntax ([D-1]) -/

/-- Literals: strings, (integer) numbers, booleans, `None`. -/
inductive Lit where
  | str (s : String)
  | int (n : Int)
  | bool (b : Bool)
  | none
deriving DecidableEq, Repr

/-- Expressions: names, calls of names with positional and keyword arguments, literals, lists
(an item may be a `*` splat) and dictionaries with string keys. -/
inductive Expr where
  | var (x : String)
  | lit (l : Lit)
  | call (f : String) (args : List Expr) (kwargs : List (String × Expr))
  | list (items : List (Bool × Expr))
  | dict (items : List (String × Expr))
deriving Repr, Inhabited

structure Param where
  name : String
  ty : Ty
deriving Repr

/-- `def name(params) -> result: (x = e)* return ret`. -/
structure Def where
  name : String
  params : List Param
  result : Ty
  lets : List (String × Expr)
  ret : Expr
deriving Repr

/-- A program: defs in order, the last one `mind`. -/
structure Program where
  defs : List Def
deriving Repr

def ENTRY : String := "mind"
def BUILTINS : List String := ["compose", "extend", "operator", "blob"]
def SELF_INTERFACE : String := "mind"
def KERNEL_PROVIDER : String := "kernel"

/-! ## The catalog's functors as the language sees them ([D-2]) -/

/-- How a program may apply a catalog functor: its explicit (positional) requirements, what it
provides, and the keyword parameters the mind may set (name and scalar type; bounds are [D-8]). -/
structure FunctorType where
  id : String
  kind : Kind
  positional : List Requirement
  provides : List Interface
  params : List (String × Scalar)
deriving Repr

/-- What a program can name: the catalog's functors with their types and every interface known. -/
structure Globals where
  functors : List (String × FunctorType)
  ifaces : List Interface
deriving Repr

/-- The type of a positional parameter: the mind itself for the `mind` interface, else the module type. -/
def paramTy (r : Requirement) : Ty :=
  if r.iface.name == SELF_INTERFACE then .self else .mod [r.iface]

/-- Whether a requirement is a positional parameter: `mind` always; otherwise when it is neither
`many` nor on an implicit interface (the kernel's and the kernel members'). -/
def explicitReq (implicit : List String) (r : Requirement) : Bool :=
  r.iface.name == SELF_INTERFACE || (!r.many && !implicit.contains r.iface.name)

/-- The functor as a value: `Fn[params, result]`, every parameter but `mind` omittable (resolved
by interface in the composition, [S-3]). -/
def FunctorType.fnTy (ft : FunctorType) : Ty :=
  .fn (Params.ofList (ft.positional.map fun r => (paramTy r, r.iface.name != SELF_INTERFACE))) (.mod ft.provides)

/-- The globals of a catalog (`Globals.build`): implicit interfaces are the kernel's (but `mind`)
and those the kernel members (every non-environment functor) provide. The kernel functor itself
is not a value of the language. -/
def Globals.ofCatalog (c : Catalog) (kernel : List Interface) (params : List (String × List (String × Scalar))) :
    Globals :=
  let rows := c.functors.filter fun (_, t) => t.kind != .kernel
  let implicit := (kernel.map (·.name)).filter (· != SELF_INTERFACE) ++
    (rows.filter fun (_, t) => t.kind != .env).flatMap fun (_, t) => t.provides.map (·.name)
  let ifaces := kernel ++ rows.flatMap (fun (_, t) => t.provides ++ t.requires.map (·.iface))
  { functors := rows.map fun (id, t) =>
      (id, { id := id, kind := t.kind, positional := t.requires.filter (explicitReq implicit),
             provides := t.provides, params := ((params.find? (·.1 == id)).map (·.2)).getD [] })
    ifaces := ifaces.eraseDups }

def Globals.functor? (g : Globals) (id : String) : Option FunctorType :=
  (g.functors.find? (·.1 == id)).map (·.2)

/-- The module type of an interface name (version from the catalog, 1 when unknown). -/
def Globals.module (g : Globals) (iname : String) : Ty :=
  match g.ifaces.find? (·.name == iname) with
  | some i => .mod [i]
  | none => .mod [⟨iname, 1⟩]

/-! ## Type checking ([D-2], [D-3], [D-5]) -/

abbrev CheckErr := String

def containsSelf : Ty → Bool
  | .self => true
  | .list t | .dict t => containsSelf t
  | .fn _ r => containsSelf r
  | _ => false

/-- A keyword parameter a call may take, and whether it must be given. -/
structure Kw where
  ty : Ty
  required : Bool := false

structure Scope where
  g : Globals
  defs : List (String × Ty)
  defName : String
  locals : List (String × Ty)

def Scope.bind (s : Scope) (name : String) (t : Ty) : Except CheckErr Scope :=
  if (s.g.functor? name).isSome || BUILTINS.contains name || (s.defs.find? (·.1 == name)).isSome then
    .error s!"`{name}` is the name of a functor; choose another name"
  else if (s.locals.find? (·.1 == name)).isSome then
    .error s!"`{name}` is already bound; every name is bound once"
  else .ok { s with locals := s.locals ++ [(name, t)] }

def litTy : Lit → Ty
  | .str _ => .scalar .str | .int _ => .scalar .int | .bool _ => .scalar .bool | .none => .scalar .none

def varTy (s : Scope) (x : String) : Except CheckErr Ty :=
  match s.locals.find? (·.1 == x) with
  | some (_, t) => .ok t
  | none =>
    match s.defs.find? (·.1 == x) with
    | some (_, t) => .ok t
    | none =>
      match s.g.functor? x with
      | some ft => .ok ft.fnTy
      | none =>
        if x == "operator" then .ok (.fn (.cons .self false .nil) .mind)
        else if BUILTINS.contains x then .error s!"`{x}` must be called: `{x}(...)`"
        else if x == s.defName then .error s!"`{x}` cannot refer to itself: definitions are not recursive"
        else .error s!"unknown name `{x}` (a def may use only defs above it)"

def argOk (what : String) (i : Nat) (got want : Ty) : Except CheckErr Unit :=
  if sub got want then .ok () else .error s!"{what}(arg {i + 1}): expected {repr want}, got {repr got}"

/-- The keyword parameters of `compose` and `extend` (`Globals.kwargs`). -/
def builtinKwargs (g : Globals) (builtin : String) : List (String × Kw) :=
  let env := g.module "env"
  let parts := [ ("organizer", (⟨g.module "organizer", true⟩ : Kw)), ("harness", ⟨g.module "harness", true⟩)
               , ("llm", ⟨.dict (g.module "llm"), true⟩), ("params", ⟨.dict .data, false⟩) ]
  if builtin == "compose" then ("envs", ⟨.list env, true⟩) :: parts
  else [ ("add", ⟨.list env, false⟩), ("remove", ⟨.list (.scalar .str), false⟩), ("tune", ⟨.dict .data, false⟩)
       , ("bind", ⟨.dict (.scalar .str), false⟩) ] ++ parts.map fun (k, kw) => (k, { kw with required := false })

mutual
/-- The type of an expression in a scope (`check._type`). -/
def typeOf (fuel : Nat) (s : Scope) : Expr → Except CheckErr Ty
  | .lit l => .ok (litTy l)
  | .var x => varTy s x
  | .list items =>
    match fuel with
    | 0 => .error "the definition is too deep"
    | fuel + 1 => do
      let elem ← items.foldlM (init := Ty.never) fun elem (splat, e) => do
        let t ← typeOf fuel s e
        let t ← if splat then
            match t with
            | .list t => pure t
            | _ => throw s!"`*` unpacks a list, not {repr t}"
          else pure t
        if t == .self then throw "`me` is the mind itself and cannot be listed"
        match join elem t with
        | some j => pure j
        | none => throw s!"a list mixes {repr elem} and {repr t}"
      return .list elem
  | .dict items =>
    match fuel with
    | 0 => .error "the definition is too deep"
    | fuel + 1 => do
      let value ← items.foldlM (init := Ty.never) fun value (key, e) => do
        let t ← typeOf fuel s e
        if t == .self then throw "`me` is the mind itself and cannot be stored in a dictionary"
        match join value t with
        | some j => pure j
        | none => throw s!"the value of {repr key} is {repr t}, unlike the others ({repr value})"
      return .dict value
  | .call f args kwargs =>
    match fuel with
    | 0 => .error "the definition is too deep"
    | fuel + 1 =>
      match s.locals.find? (·.1 == f) with
      | some (_, t) =>
        match t with
        | .fn ps r => applyFn fuel s f ps r args kwargs [("name", ⟨.scalar .str, false⟩)]
        | _ => .error s!"`{f}` is {repr t}, not a functor"
      | none =>
        match s.defs.find? (·.1 == f) with
        | some (_, .fn ps r) => applyFn fuel s f ps r args kwargs []
        | some _ => .error s!"`{f}` is not a functor"
        | none =>
          match s.g.functor? f with
          | some ft => applyFunctor fuel s ft args kwargs
          | none =>
            if BUILTINS.contains f then builtinTy fuel s f args kwargs
            else if f == s.defName then .error s!"`{f}` cannot call itself: definitions are not recursive"
            else .error s!"unknown functor `{f}` (a def may use only defs above it)"

/-- The keyword arguments of a call against what it allows (`check._kwargs`). -/
def checkKwargs (fuel : Nat) (s : Scope) (what : String) (allowed : List (String × Kw))
    (kwargs : List (String × Expr)) : Except CheckErr Unit := do
  for (key, e) in kwargs do
    match allowed.find? (·.1 == key) with
    | none => throw s!"{what} has no parameter `{key}` you can set"
    | some (_, kw) =>
      let t ← typeOf fuel s e
      if !sub t kw.ty then throw s!"{what}({key}=...): expected {repr kw.ty}, got {repr t}"
  for (key, kw) in allowed do
    if kw.required && !(kwargs.any (·.1 == key)) then throw s!"{what} needs {key}=..."

/-- Applying a functor value or a def (`check._apply_fn`): positional arguments against the
parameters, a missing one only if omittable. -/
def applyFn (fuel : Nat) (s : Scope) (name : String) (ps : Params) (r : Ty) (args : List Expr)
    (kwargs : List (String × Expr)) (kwargsOk : List (String × Kw)) : Except CheckErr Ty := do
  let params := ps.toList
  if args.length > params.length then throw s!"`{name}` takes {params.length} argument(s), got {args.length}"
  for h : i in [:params.length] do
    let (pt, opt) := params[i]
    match args[i]? with
    | none => if !opt then throw s!"`{name}` needs argument {i + 1} ({repr pt})"
    | some a =>
      let t ← typeOf fuel s a
      argOk s!"`{name}`" i t pt
  checkKwargs fuel s s!"`{name}`" kwargsOk kwargs
  return r

/-- Applying a catalog functor (`check._apply_functor`): positional arguments are modules of the
required interfaces (or `me` for `mind`, which must be passed); keyword arguments are the
settable parameters, a binding by interface name, and `name` for environments. -/
def applyFunctor (fuel : Nat) (s : Scope) (ft : FunctorType) (args : List Expr)
    (kwargs : List (String × Expr)) : Except CheckErr Ty := do
  if args.length > ft.positional.length then
    throw s!"`{ft.id}` takes {ft.positional.length} module argument(s); got {args.length}"
  for h : i in [:args.length] do
    match ft.positional[i]? with
    | some req =>
      let t ← typeOf fuel s args[i]
      argOk s!"`{ft.id}`" i t (paramTy req)
    | none => pure ()
  for h : i in [:ft.positional.length] do
    let req := ft.positional[i]
    if req.iface.name == SELF_INTERFACE && i ≥ args.length && !(kwargs.any (·.1 == req.iface.name)) then
      throw s!"`{ft.id}` needs argument {i + 1}, `me` (Self): write `{ft.id}(me)`"
  let mut allowed : List (String × Kw) := ft.params.map fun (k, sc) => (k, ⟨.scalar sc, false⟩)
  for h : i in [:ft.positional.length] do
    let req := ft.positional[i]
    if !(req.iface.name.any (· == '.')) then
      if kwargs.any (·.1 == req.iface.name) && i < args.length then
        throw s!"`{ft.id}`: {req.iface.name} is given twice (by position and by name)"
      allowed := allowed ++ [(req.iface.name, ⟨paramTy req, false⟩)]
  if ft.kind != .llm && ft.kind != .organizer && ft.kind != .harness then
    allowed := allowed ++ [("name", ⟨.scalar .str, false⟩)]
  checkKwargs fuel s s!"`{ft.id}`" allowed kwargs
  return .mod ft.provides

/-- The builtins: `compose(envs=, organizer=, harness=, llm=, params=)`, `extend(m, ...)`,
`operator(me)`, `blob("sha256:...")` (`check._builtin`). -/
def builtinTy (fuel : Nat) (s : Scope) (f : String) (args : List Expr) (kwargs : List (String × Expr)) :
    Except CheckErr Ty := do
  if f == "compose" then
    if !args.isEmpty then throw "`compose` takes only keyword arguments"
    checkKwargs fuel s "`compose`" (builtinKwargs s.g "compose") kwargs
    return .mind
  else if f == "extend" then
    match args with
    | [a] =>
      let t ← typeOf fuel s a
      argOk "`extend`" 0 t .mind
      checkKwargs fuel s "`extend`" (builtinKwargs s.g "extend") kwargs
      return .mind
    | _ => throw "`extend` takes one mind to extend"
  else if f == "operator" then
    match args, kwargs with
    | [a], [] =>
      let t ← typeOf fuel s a
      argOk "`operator`" 0 t .self
      return .mind
    | _, _ => throw "write `operator(me)`"
  else
    match args, kwargs with
    | [.lit (.str _)], [] => return .scalar .str
    | _, _ => throw "write `blob(\"sha256:<hash>\")` with the hash as a string literal"
end

/-- Check one def against its annotations (`check._check_def`): parameters bound, `Self` only as
a parameter's whole type and never returned ([D-5]), lets typed from their right-hand side, the
return expression below the result type. -/
def checkDef (fuel : Nat) (g : Globals) (defs : List (String × Ty)) (d : Def) : Except CheckErr Ty := do
  let mut s : Scope := { g := g, defs := defs, defName := d.name, locals := [] }
  for p in d.params do
    s ← s.bind p.name p.ty
    if containsSelf p.ty && p.ty != .self && !(match p.ty with | .fn _ _ => true | _ => false) then
      throw s!"`{p.name}`: Self may only be a parameter's whole type"
  if containsSelf d.result then throw s!"`{d.name}` cannot return `me` (Self): the mind itself is only passed on"
  for (x, e) in d.lets do
    let t ← typeOf fuel s e
    s ← s.bind x t
  let got ← typeOf fuel s d.ret
  if !sub got d.result then throw s!"`{d.name}` returns {repr got}, but its result type is {repr d.result}"
  return .fn (Params.ofList (d.params.map fun p => (p.ty, false))) d.result

/-- Type-check a program ([D-2]): every def in order against defs above it (no recursion, [D-3]);
the entry must read `def mind(me: Self) -> Mind`. The result is the type of every def. -/
def check (fuel : Nat) (g : Globals) (p : Program) : Except CheckErr (List (String × Ty)) := do
  let mut types : List (String × Ty) := []
  for d in p.defs do
    if (g.functor? d.name).isSome || BUILTINS.contains d.name then
      throw s!"`{d.name}` is already a functor; give your def another name"
    if (types.find? (·.1 == d.name)).isSome then throw s!"`{d.name}` is defined twice"
    let t ← checkDef fuel g types d
    types := types ++ [(d.name, t)]
  match p.defs.getLast?, types.getLast? with
  | some d, some (_, .fn (.cons .self _ .nil) .mind) =>
    if d.name != ENTRY then throw s!"the last def must be `{ENTRY}`"
  | _, _ => throw s!"the entry must read `def {ENTRY}(me: Self) -> Mind`"
  return types

/-! ## Values and evaluation ([D-4], [D-5]) -/

/-- A dependency of a node: the mind itself or another node (by identity). -/
inductive Dep where
  | me
  | node (id : Nat)
deriving DecidableEq, Repr

/-- A symbolic value. -/
inductive Value where
  | me
  | lit (l : Lit)
  /-- a node of the arena: one application of a catalog functor -/
  | node (id : Nat)
  | list (vs : List Value)
  | dict (kvs : List (String × Value))
  /-- a functor value: a catalog functor, a def, or `operator` -/
  | fn (kind : String) (name : String)
  /-- a mind structure (by index into the state's minds) -/
  | mind (id : Nat)
deriving Repr, Inhabited

mutual
def Value.beq : Value → Value → Bool
  | .me, .me => true
  | .lit a, .lit b => a == b
  | .node a, .node b => a == b
  | .list a, .list b => Value.beqList a b
  | .dict a, .dict b => Value.beqDict a b
  | .fn k n, .fn k' n' => k == k' && n == n'
  | .mind a, .mind b => a == b
  | _, _ => false
def Value.beqList : List Value → List Value → Bool
  | [], [] => true
  | a :: as, b :: bs => Value.beq a b && Value.beqList as bs
  | _, _ => false
def Value.beqDict : List (String × Value) → List (String × Value) → Bool
  | [], [] => true
  | (k, a) :: as, (k', b) :: bs => k == k' && Value.beq a b && Value.beqDict as bs
  | _, _ => false
end

instance : BEq Value := ⟨Value.beq⟩

/-- One application of a catalog functor (`eval.Node`): compared by identity (`id`) — the same node
is the same instance. -/
structure Node where
  id : Nat
  functor : String
  kind : Kind
  /-- the parameters the program set, sorted by name -/
  args : List (String × Value)
  /-- the explicit bindings: interface name -> what it was given -/
  deps : List (String × Dep)
  name : Option String
  /-- true for a node of the operator's design -/
  origin : Bool
deriving BEq, Repr, Inhabited

def Node.label (n : Node) : String := n.name.getD n.functor

/-- A mind structure being built (`eval.MindV`): what `compose` / `extend` / `operator` return. -/
structure MindV where
  envs : List Node
  organizer : Node
  harness : Node
  llm : List (String × Node)
  params : List (String × Value)
  tune : List (String × List (String × Value))
  removed : List String
  binds : List ((String × String) × String)
deriving Repr, Inhabited

structure EvalState where
  next : Nat := 0
  arena : List Node := []
  minds : List MindV := []
  warnings : List String := []

abbrev EvalM := StateT EvalState (Except String)

structure Ctx where
  g : Globals
  defs : List Def
  operator : Option Program
  origin : Bool

def newNode (functor : String) (kind : Kind) (args : List (String × Value)) (deps : List (String × Dep))
    (name : Option String) (origin : Bool) : EvalM Node := do
  let s ← get
  let n : Node := { id := s.next, functor, kind, args, deps, name, origin }
  set { s with next := s.next + 1, arena := s.arena ++ [n] }
  return n

def newMind (m : MindV) : EvalM Value := do
  let s ← get
  set { s with minds := s.minds ++ [m] }
  return .mind s.minds.length

def getMind (id : Nat) : EvalM MindV := do
  match (← get).minds[id]? with
  | some m => return m
  | none => throw "no such mind structure"

def getNode (id : Nat) : EvalM Node := do
  match (← get).arena.find? (·.id == id) with
  | some n => return n
  | none => throw "no such node"

def warn (w : String) : EvalM Unit := modify fun s => { s with warnings := s.warnings ++ [w] }

def sortByKey {α : Type} (l : List (String × α)) : List (String × α) := l.mergeSort fun a b => a.1 ≤ b.1

/-- `key.partition(".")`: the instance and what follows the first dot. -/
def splitDot (key : String) : Option (String × String) :=
  match key.splitOn "." with
  | inst :: rest@(_ :: _) =>
    let param := ".".intercalate rest
    if inst.isEmpty || param.isEmpty then none else some (inst, param)
  | _ => none

/-- A blob reference: `sha256:` and 64 hexadecimal digits. -/
def isBlobRef (s : String) : Bool :=
  let hex := s.toList.drop 7
  s.startsWith "sha256:" && hex.length == 64 && hex.all fun c => c.isDigit || ('a' ≤ c && c ≤ 'f')

/-- The labels of every node the given nodes depend on, transitively (`eval._dep_labels`). -/
def depLabels (fuel : Nat) (todo : List Node) (out : List String) : EvalM (List String) :=
  match fuel with
  | 0 => return out
  | fuel + 1 =>
    match todo with
    | [] => return out
    | n :: rest => do
      let mut out := out
      let mut todo := rest
      for (_, d) in n.deps do
        if let .node id := d then
          let dn ← getNode id
          if !out.contains dn.label then
            out := out ++ [dn.label]
            todo := todo ++ [dn]
      depLabels fuel todo out

/-- `{**a, **b}` for route parameters: a dict value replaces, two dicts merge one level. -/
def mergeParams (a b : List (String × Value)) : List (String × Value) :=
  b.foldl (init := a) fun acc (k, v) =>
    match acc.find? (·.1 == k), v with
    | some (_, .dict old), .dict new =>
      acc.map fun (k', v') => if k' == k then (k, .dict (new.foldl (init := old) fun o (nk, nv) =>
        if o.any (·.1 == nk) then o.map fun (ok, ov) => if ok == nk then (nk, nv) else (ok, ov)
        else o ++ [(nk, nv)])) else (k', v')
    | some _, _ => acc.map fun (k', v') => if k' == k then (k, v) else (k', v')
    | none, _ => acc ++ [(k, v)]

/-- `dict.update`: replace in place, append what is new. -/
def updateAssoc {α : Type} (a b : List (String × α)) : List (String × α) :=
  b.foldl (init := a) fun acc (k, v) =>
    if acc.any (·.1 == k) then acc.map fun (k', v') => if k' == k then (k, v) else (k', v') else acc ++ [(k, v)]

def ROUTES : List String := ["interactive", "background"]

def routeOrder {α : Type} (routes : List (String × α)) : List String :=
  ROUTES.filter (fun r => routes.any (·.1 == r)) ++
    ((routes.map (·.1)).filter (fun r => !ROUTES.contains r)).mergeSort (· ≤ ·)

/-- `remove=`: the environments whose instance name is not among the removed. -/
def removeEnvs (envs : List Node) (remove : List String) : List Node :=
  envs.filter fun n => !remove.contains n.label

/-- The functional update `extend(m, remove=, add=, tune=, bind=, organizer=, harness=, llm=, params=)`
(`eval.Evaluator._builtin`), in this order: remove by instance name (a name nobody has is a
warning; a name still needed is refused when the plan is built), add, tune, bind, then replace
the organizer, the harness, the routes and the route parameters. -/
def extendM (base : MindV) (remove : List String) (add : List Node)
    (tune : List (String × Value)) (bind : List (String × Value))
    (organizer harness : Option Node) (llm : List (String × Node)) (params : List (String × Value)) :
    EvalM MindV := do
  let mut m : MindV := { base with organizer := organizer.getD base.organizer, harness := harness.getD base.harness,
                                   llm := updateAssoc base.llm llm, params := mergeParams base.params params,
                                   envs := removeEnvs base.envs remove ++ add }
  let mut cur := base.envs
  for name in remove do
    let before := cur.length
    cur := cur.filter (·.label != name)
    let labels ← depLabels 1000 cur []
    if cur.length < before || labels.contains name then m := { m with removed := m.removed ++ [name] }
    else warn s!"remove: there is no environment {repr name} (nothing removed)"
  for (key, value) in tune do
    match splitDot key with
    | none => throw s!"tune keys are \"instance.parameter\", not {repr key}"
    | some (inst, param) =>
      let cur0 := ((m.tune.find? (·.1 == inst)).map (·.2)).getD []
      m := { m with tune := updateAssoc m.tune [(inst, updateAssoc cur0 [(param, value)])] }
  for (key, provider) in bind do
    match splitDot key, provider with
    | some (inst, iface), .lit (.str p) => m := { m with binds := updateAssoc' m.binds (inst, iface) p }
    | _, _ => throw s!"bind entries are \"instance.interface\": \"provider instance\", not {repr key}"
  return m
where
  updateAssoc' (binds : List ((String × String) × String)) (k : String × String) (p : String) :
      List ((String × String) × String) :=
    if binds.any (·.1 == k) then binds.map fun (k', v') => if k' == k then (k, p) else (k', v') else binds ++ [(k, p)]

def expectNode (what : String) : Value → EvalM Node
  | .node id => getNode id
  | _ => throw s!"{what}: not a module"

def expectNodes (what : String) : Value → EvalM (List Node)
  | .list vs => vs.mapM (expectNode what)
  | _ => throw s!"{what}: not a list of modules"

def expectStrs (what : String) : Value → EvalM (List String)
  | .list vs => vs.mapM fun v => match v with | .lit (.str s) => pure s | _ => throw s!"{what}: not a string"
  | _ => throw s!"{what}: not a list"

def expectDict (what : String) : Value → EvalM (List (String × Value))
  | .dict kvs => pure kvs
  | _ => throw s!"{what}: not a dictionary"

def kwarg (kwargs : List (String × Value)) (k : String) : Option Value := (kwargs.find? (·.1 == k)).map (·.2)

/-- Apply a catalog functor (`eval.Evaluator._apply` for functors): positional arguments (also
written by interface name) become explicit bindings — `me` only for the `mind` parameter, a
module for the others, an omitted one is resolved in the composition; `name=` names the
instance (a valid, unreserved name); the rest are the parameters set. A new node every time
(generative, [D-4]). -/
def applyCatalog (c : Ctx) (ft : FunctorType) (args : List Value) (kwargs : List (String × Value)) :
    EvalM Value := do
  let mut pos : List (Option Value) := args.map some
  let mut kws := kwargs
  for h : i in [:ft.positional.length] do
    let req := ft.positional[i]
    if let some v := kwarg kws req.iface.name then
      while pos.length ≤ i do pos := pos ++ [none]
      pos := pos.set i (some v)
      kws := kws.filter (·.1 != req.iface.name)
  let mut deps : List (String × Dep) := []
  for h : i in [:ft.positional.length] do
    let req := ft.positional[i]
    match pos[i]? with
    | some (some v) =>
      if req.iface.name == SELF_INTERFACE then
        if v != .me then throw s!"`{ft.id}` takes `me`, the mind itself (the fixed point), not another mind"
        deps := deps ++ [(req.iface.name, .me)]
      else
        match v with
        | .node id => deps := deps ++ [(req.iface.name, .node id)]
        | _ => throw s!"`{ft.id}`: argument for {req.iface.name} is not a module"
    | _ => pure ()
  let name ← match kwarg kws "name" with
    | some (.lit (.str n)) =>
      if !validName n then throw s!"invalid instance name {repr n}"
      if ft.kind == .env && (reservedKind n).isSome then throw s!"the instance name {repr n} is reserved"
      pure (some n)
    | some _ => throw "name= must be a string"
    | none => pure none
  kws := kws.filter (·.1 != "name")
  let n ← newNode ft.id ft.kind (sortByKey kws) deps name c.origin
  return .node n.id

mutual
/-- Evaluate an expression (`eval.Evaluator._eval`). -/
def evalE (fuel : Nat) (c : Ctx) (env : List (String × Value)) : Expr → EvalM Value
  | .lit l => return .lit l
  | .var x =>
    match env.find? (·.1 == x) with
    | some (_, v) => return v
    | none =>
      if c.defs.any (·.name == x) then return .fn "def" x
      else if (c.g.functor? x).isSome then return .fn "functor" x
      else return .fn "operator" x
  | .list items =>
    match fuel with
    | 0 => throw "the definition takes too long to evaluate"
    | fuel + 1 => do
      let mut out : List Value := []
      for (splat, e) in items do
        let v ← evalE fuel c env e
        if v == .me then throw "`me` is the mind itself and cannot be listed"
        if splat then
          match v with
          | .list vs => out := out ++ vs
          | _ => throw "`*` unpacks a list"
        else out := out ++ [v]
      return .list out
  | .dict items =>
    match fuel with
    | 0 => throw "the definition takes too long to evaluate"
    | fuel + 1 => do
      let mut out : List (String × Value) := []
      for (k, e) in items do
        let v ← evalE fuel c env e
        if v == .me then throw "`me` is the mind itself and cannot be stored in a dictionary"
        out := out ++ [(k, v)]
      return .dict out
  | .call f args kwargs =>
    match fuel with
    | 0 => throw "the definition takes too long to evaluate"
    | fuel + 1 => do
      let vs ← args.mapM (evalE fuel c env)
      let kvs ← kwargs.mapM fun (k, e) => do return (k, ← evalE fuel c env e)
      match env.find? (·.1 == f) with
      | some (_, .fn kind name) => apply fuel c kind name vs kvs
      | some _ => throw s!"`{f}` is not a functor"
      | none =>
        if c.defs.any (·.name == f) then apply fuel c "def" f vs kvs
        else if (c.g.functor? f).isSome then apply fuel c "functor" f vs kvs
        else builtin fuel c f vs kvs

/-- Apply a functor value (`eval.Evaluator._apply`). -/
def apply (fuel : Nat) (c : Ctx) (kind name : String) (args : List Value) (kwargs : List (String × Value)) :
    EvalM Value :=
  match fuel with
  | 0 => throw "the definition takes too long to evaluate"
  | fuel + 1 =>
    if kind == "def" then do
      if !kwargs.isEmpty then throw s!"`{name}` is a def: it takes no keyword arguments (not even name=)"
      match c.defs.find? (·.name == name) with
      | some d => callDef fuel c d args
      | none => throw s!"no def `{name}`"
    else if kind == "operator" then operatorOf fuel c args
    else
      match c.g.functor? name with
      | none => throw s!"no functor `{name}`"
      | some ft => applyCatalog c ft args kwargs

/-- Call a def: parameters bound to the arguments, lets in order, the return expression. -/
def callDef (fuel : Nat) (c : Ctx) (d : Def) (args : List Value) : EvalM Value :=
  match fuel with
  | 0 => throw "the definition takes too long to evaluate"
  | fuel + 1 => do
    let mut env : List (String × Value) := (d.params.map (·.name)).zip args
    for (x, e) in d.lets do
      let v ← evalE fuel c env e
      env := env ++ [(x, v)]
    evalE fuel c env d.ret

/-- `operator(me)`: the operator's design, evaluated from its own program ([D-9]). -/
def operatorOf (fuel : Nat) (c : Ctx) (args : List Value) : EvalM Value :=
  match fuel with
  | 0 => throw "the definition takes too long to evaluate"
  | fuel + 1 =>
    match args, c.operator with
    | [.me], some op =>
      match op.defs.getLast? with
      | some d => callDef fuel { c with defs := op.defs, operator := none, origin := true } d [.me]
      | none => throw "the operator's design is empty"
    | [_], _ => throw "write `operator(me)`: the operator's design is a design of the mind itself"
    | _, _ => throw "there is no operator design here"

/-- The builtins (`eval.Evaluator._builtin`). -/
def builtin (fuel : Nat) (c : Ctx) (f : String) (args : List Value) (kwargs : List (String × Value)) :
    EvalM Value :=
  match fuel with
  | 0 => throw "the definition takes too long to evaluate"
  | fuel + 1 =>
    if f == "blob" then
      match args with
      | [.lit (.str ref)] => if isBlobRef ref then return .lit (.str ref) else throw "a blob is `blob(\"sha256:<64 hexadecimal digits>\")`"
      | _ => throw "a blob is `blob(\"sha256:<64 hexadecimal digits>\")`"
    else if f == "operator" then operatorOf fuel c args
    else if f == "compose" then do
      let envs ← expectNodes "envs" ((kwarg kwargs "envs").getD (.list []))
      let organizer ← expectNode "organizer" ((kwarg kwargs "organizer").getD .me)
      let harness ← expectNode "harness" ((kwarg kwargs "harness").getD .me)
      let llm ← (← expectDict "llm" ((kwarg kwargs "llm").getD (.dict []))).mapM fun (r, v) => do
        return (r, ← expectNode "llm" v)
      let params ← expectDict "params" ((kwarg kwargs "params").getD (.dict []))
      newMind { envs, organizer, harness, llm, params, tune := [], removed := [], binds := [] }
    else if f == "extend" then do
      let base ← match args with
        | [.mind id] => getMind id
        | [.me] => throw "`me` is the mind itself; extend a mind structure such as `operator(me)`"
        | _ => throw "`extend` takes one mind to extend"
      let remove ← expectStrs "remove" ((kwarg kwargs "remove").getD (.list []))
      let add ← expectNodes "add" ((kwarg kwargs "add").getD (.list []))
      let tune ← expectDict "tune" ((kwarg kwargs "tune").getD (.dict []))
      let bind ← expectDict "bind" ((kwarg kwargs "bind").getD (.dict []))
      let organizer ← (kwarg kwargs "organizer").mapM (expectNode "organizer")
      let harness ← (kwarg kwargs "harness").mapM (expectNode "harness")
      let llm ← (← expectDict "llm" ((kwarg kwargs "llm").getD (.dict []))).mapM fun (r, v) => do
        return (r, ← expectNode "llm" v)
      let params ← expectDict "params" ((kwarg kwargs "params").getD (.dict []))
      newMind (← extendM base remove add tune bind organizer harness llm params)
    else throw s!"unknown functor `{f}`"
end

/-! ## The plan ([D-4]) -/

/-- A member of a plan: instance name, functor, kind, the parameters set, the explicit bindings. -/
structure PMember where
  name : String
  functor : String
  kind : Kind
  args : List (String × Value)
  binds : List (String × String)
deriving BEq, Repr

/-- The plan: members by instance name (no kernel, codec or router: the kernel adds them), the LLM
routes and their parameters. Two programs with the same plan are the same design ([D-4]). -/
structure Plan where
  members : List PMember
  routes : List (String × String)
  params : List (String × Value)
deriving BEq, Repr

def MAX_MEMBERS : Nat := 64

/-- Depth-first, post-order visit of the nodes reachable from `n` (`build_plan.visit`). -/
def visitNodes (fuel : Nat) (seen : List Nat) (order : List Node) (n : Node) : EvalM (List Nat × List Node) :=
  match fuel with
  | 0 => throw "too many members"
  | fuel + 1 => do
    if seen.contains n.id then return (seen, order)
    let mut seen := seen ++ [n.id]
    let mut order := order
    for (_, d) in n.deps do
      if let .node id := d then
        let dn ← getNode id
        (seen, order) ← visitNodes fuel seen order dn
    return (seen, order ++ [n])

/-- The instance name of a dependency, for comparing two nodes. -/
def depName (names : List (Nat × String)) : Dep → String
  | .me => KERNEL_PROVIDER
  | .node id => ((names.find? (·.1 == id)).map (·.2)).getD s!"#{id}"

/-- The plan of a mind structure (`eval.build_plan`): every node reachable from it is a member; LLM
backends are named by their routes (`llm`, or `llm_<first route>`), organizer and harness by their
kind, the rest by `name=` or their functor; two different instances with the same name are refused
(the same functor, arguments and bindings once from the mind and once from the operator are one
member); a removed name still needed is refused; at most one `design(me)` ([D-5]); tuned values are
applied; `bind=` entries are added, an existing binding may not be changed. -/
def buildPlan (m : MindV) : EvalM Plan := do
  for r in ROUTES do
    if !m.llm.any (·.1 == r) then throw s!"the mind needs LLM routes {", ".intercalate ROUTES} (llm=...)"
  let mut seen : List Nat := []
  let mut order : List Node := []
  for n in m.envs ++ [m.organizer, m.harness] do
    (seen, order) ← visitNodes 1000 seen order n
  let routes := routeOrder m.llm
  let llmNodes := routes.filterMap fun r => (m.llm.find? (·.1 == r)).map (·.2)
  let first : List (Nat × String) := (routes.zip llmNodes).foldl (init := []) fun acc (r, n) =>
    if acc.any (·.1 == n.id) then acc else acc ++ [(n.id, r)]
  for n in llmNodes do
    (seen, order) ← visitNodes 1000 seen order n
  let names : List (Nat × String) := order.map fun n =>
    (n.id, match n.kind with
      | .llm => if first.length == 1 then "llm" else "llm_" ++ (((first.find? (·.1 == n.id)).map (·.2)).getD "")
      | .organizer => "organizer"
      | .harness => "harness"
      | _ => n.label)
  let nameOf (n : Node) : String := ((names.find? (·.1 == n.id)).map (·.2)).getD n.label
  if m.organizer.kind != .organizer then throw s!"organizer= must be the organizer, not {m.organizer.functor}"
  if m.harness.kind != .harness then throw s!"harness= must be the harness, not {m.harness.functor}"
  let mut byName : List (String × Node) := []
  for n in order do
    let name := nameOf n
    match byName.find? (·.1 == name) with
    | some (_, other) =>
      if other.id != n.id then
        let key (x : Node) := (x.functor, x.args, x.deps.map fun (i, d) => (i, depName names d))
        if key other == key n && other.origin != n.origin then pure ()
        else throw s!"two instances are named {repr name}; give one of them a name"
    | none => byName := byName ++ [(name, n)]
  if byName.length > MAX_MEMBERS then throw s!"too many members ({byName.length}; at most {MAX_MEMBERS})"
  for name in m.removed do
    if byName.any (·.1 == name) then throw s!"cannot remove {repr name}: it is still needed"
  let selfs := byName.filter fun (_, n) => n.deps.any (·.2 == .me)
  if selfs.length > 1 then throw s!"a mind has at most one design(me), the fixed point"
  let mut members : List PMember := []
  for (name, n) in sortByKey byName do
    let args := updateAssoc n.args (((m.tune.find? (·.1 == name)).map (·.2)).getD [])
    let binds := n.deps.map fun (i, d) => (i, depName names d)
    members := members ++ [{ name, functor := n.functor, kind := n.kind, args := sortByKey args, binds := sortByKey binds }]
  for (inst, _) in sortByKey m.tune do
    if !members.any (·.name == inst) then warn s!"tune: there is no instance {repr inst} (ignored)"
  for ((inst, iface), provider) in m.binds.mergeSort (fun a b => a.1.1 < b.1.1 || (a.1.1 == b.1.1 && a.1.2 ≤ b.1.2)) do
    if !members.any (·.name == inst) then warn s!"bind: there is no instance {repr inst} (ignored)"
    else if !members.any (·.name == provider) then throw s!"bind {inst}.{iface}: there is no instance {repr provider}"
    else
      members ← members.mapM fun mem => do
        if mem.name != inst then return mem
        match mem.binds.find? (·.1 == iface) with
        | some (_, p) =>
          if p != provider then throw s!"bind {inst}.{iface}: it is already bound to {repr p} by an argument"
          return mem
        | none => return { mem with binds := sortByKey (mem.binds ++ [(iface, provider)]) }
  let routeNames := routes.filterMap fun r => (m.llm.find? (·.1 == r)).map fun (_, n) => (r, nameOf n)
  return { members, routes := routeNames, params := sortByKey m.params }

def DEFAULT_FUEL : Nat := 10000

/-- Evaluate a program to its plan: `mind(me)` with `me` the placeholder for the mind itself
(`eval.evaluate`); `operator` is the operator's own program, for `operator(me)` ([D-9]). -/
def evalProgram (fuel : Nat) (g : Globals) (operator : Option Program) (p : Program) : Except String Plan :=
  let c : Ctx := { g, defs := p.defs, operator, origin := false }
  let run : EvalM Plan := do
    match p.defs.getLast? with
    | none => throw "the definition has no `def`"
    | some d =>
      match ← callDef fuel c d [.me] with
      | .mind id => buildPlan (← getMind id)
      | _ => throw "`mind` must return a mind"
  (run.run' {})

/-- Check and evaluate (`Designer.stage` without the bounds). -/
def design (g : Globals) (operator : Option Program) (p : Program) : Except String Plan := do
  let _ ← check DEFAULT_FUEL g p
  evalProgram DEFAULT_FUEL g operator p

/-- The plan the kernel composes ([S-5], [S-6]): the members plus the kernel, the codec (`meta`) and
the router, and the explicit bindings as binds. -/
def Plan.toModule (p : Plan) : Mindform.Plan :=
  { instances := [("kernel", "kernel"), ("codec", "meta"), ("router", "router")] ++ p.members.map fun m => (m.name, m.functor)
    binds := p.members.flatMap fun m => m.binds.map fun (i, pr) => ⟨m.name, i, pr⟩ }

/-! ## Theorems: subtyping ([D-2]) -/

mutual
/-- `sup` is `sub` with its arguments swapped. -/
theorem sup_eq_sub : ∀ a b, sup a b = sub b a
  | .never, b => by cases b <;> simp [sub, sup]
  | .mod a, b => by cases b <;> simp [sub, sup]
  | .scalar s, b => by cases b <;> simp [sub, sup]
  | .list a, b => by cases b <;> simp [sub, sup, sup_eq_sub a]
  | .dict a, b => by cases b <;> simp [sub, sup, sup_eq_sub a]
  | .fn ps r, b => by cases b <;> simp [sub, sup, sup_eq_sub r, supParams_eq ps]
  | .mind, b => by cases b <;> simp [sub, sup]
  | .self, b => by cases b <;> simp [sub, sup]
  | .data, b => by cases b <;> simp [sub, sup]
theorem sub_eq_sup : ∀ a b, sub a b = sup b a
  | .never, b => by cases b <;> simp [sub, sup]
  | .mod a, b => by cases b <;> simp [sub, sup]
  | .scalar s, b => by cases b <;> simp [sub, sup]
  | .list a, b => by cases b <;> simp [sub, sup, sub_eq_sup a]
  | .dict a, b => by cases b <;> simp [sub, sup, sub_eq_sup a]
  | .fn ps r, b => by cases b <;> simp [sub, sup, sub_eq_sup r, subParams_eq ps]
  | .mind, b => by cases b <;> simp [sub, sup]
  | .self, b => by cases b <;> simp [sub, sup]
  | .data, b => by cases b <;> simp [sub, sup]
theorem supParams_eq : ∀ ps qs, supParams ps qs = subParams qs ps
  | .nil, qs => by cases qs <;> simp [subParams, supParams]
  | .cons p po ps, qs => by cases qs <;> simp [subParams, supParams, sub_eq_sup p, supParams_eq ps]
theorem subParams_eq : ∀ ps qs, subParams ps qs = supParams qs ps
  | .nil, qs => by cases qs <;> simp [subParams, supParams]
  | .cons p po ps, qs => by cases qs <;> simp [subParams, supParams, sup_eq_sub p, subParams_eq ps]
end

mutual
/-- `sub` is reflexive ([D-2]). -/
theorem sub_refl : ∀ a, sub a a = true
  | .never => by simp [sub]
  | .mod a => by simp [sub, List.all_eq_true]
  | .scalar s => by simp [sub]
  | .list a => by simp [sub, sub_refl a]
  | .dict a => by simp [sub, sub_refl a]
  | .fn ps r => by simp [sub, sub_refl r, subParams_refl ps]
  | .mind => by simp [sub]
  | .self => by simp [sub]
  | .data => by simp [sub]
theorem subParams_refl : ∀ ps, subParams ps ps = true
  | .nil => by simp [subParams]
  | .cons t o rest => by simp [subParams, sup_refl t, subParams_refl rest]
theorem sup_refl : ∀ a, sup a a = true
  | .never => by simp [sup]
  | .mod a => by simp [sup, List.all_eq_true]
  | .scalar s => by simp [sup]
  | .list a => by simp [sup, sup_refl a]
  | .dict a => by simp [sup, sup_refl a]
  | .fn ps r => by simp [sup, sup_refl r, supParams_refl ps]
  | .mind => by simp [sup]
  | .self => by simp [sup]
  | .data => by simp [sup]
theorem supParams_refl : ∀ ps, supParams ps ps = true
  | .nil => by simp [supParams]
  | .cons t o rest => by simp [supParams, sub_refl t, supParams_refl rest]
end

theorem sub_data_of_isData (a : Ty) (h : isData a = true) : sub a .data = true := by
  cases a <;> simp [sub, isData] at h ⊢ <;> exact h

/-- Below a data type is a data type. -/
theorem isData_of_sub : ∀ a b, isData b = true → sub a b = true → isData a = true
  | .never, _, _, _ => by simp [isData]
  | .data, b, hb, h => by cases b <;> simp [sub, isData] at *
  | .scalar _, _, _, _ => by simp [isData]
  | .list a, b, hb, h => by
      cases b <;> simp [sub, isData] at * <;> first | exact h | exact isData_of_sub a _ hb h
  | .dict a, b, hb, h => by
      cases b <;> simp [sub, isData] at * <;> first | exact h | exact isData_of_sub a _ hb h
  | .fn _ _, b, hb, h => by cases b <;> simp [sub, isData] at *
  | .mod _, b, hb, h => by cases b <;> simp [sub, isData] at *
  | .mind, b, hb, h => by cases b <;> simp [sub, isData] at *
  | .self, b, hb, h => by cases b <;> simp [sub, isData] at *

/-- Every parameter of `ps` is omittable when `ps` stands below a shorter `qs` whose own are. -/
theorem allOpt_of_subParams : ∀ ps qs, subParams ps qs = true → qs.allOpt = true → ps.allOpt = true
  | .nil, _, _, _ => by simp [Params.allOpt]
  | .cons _ o rest, .nil, h1, _ => by simpa [subParams, Params.allOpt] using h1
  | .cons _ o rest, .cons _ qo qs, h1, h2 => by
      simp only [subParams, Params.allOpt, Bool.and_eq_true] at *
      exact ⟨by cases qo <;> simp_all, allOpt_of_subParams rest qs h1.2 h2.2⟩

theorem allOpt_of_supParams : ∀ ps qs, supParams ps qs = true → ps.allOpt = true → qs.allOpt = true
  | _, .nil, _, _ => by simp [Params.allOpt]
  | .nil, .cons _ o rest, h1, _ => by simpa [supParams, Params.allOpt] using h1
  | .cons _ po ps, .cons _ qo qs, h1, h2 => by
      simp only [supParams, Params.allOpt, Bool.and_eq_true] at *
      exact ⟨by cases po <;> simp_all, allOpt_of_supParams ps qs h1.2 h2.2⟩

mutual
/-- `sub` is transitive ([D-2]). -/
theorem sub_trans : ∀ a b c, sub a b = true → sub b c = true → sub a c = true
  | .never, _, _, _, _ => by simp [sub]
  | .mod a, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sub, List.all_eq_true] at * <;>
        exact fun i hi => h1 i (h2 i hi)
  | .scalar s, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sub] at * <;> (rename_i t u; cases s <;> cases t <;> cases u <;> simp at *)
  | .list a, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sub] at * <;>
        first | exact h1 | exact sub_trans a _ _ h1 h2 | exact isData_of_sub a _ h2 h1
  | .dict a, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sub] at * <;>
        first | exact h1 | exact sub_trans a _ _ h1 h2 | exact isData_of_sub a _ h2 h1
  | .fn ps r, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sub] at * <;>
        exact ⟨subParams_trans ps _ _ h1.1 h2.1, sub_trans r _ _ h1.2 h2.2⟩
  | .mind, b, c, h1, h2 => by cases b <;> cases c <;> simp [sub] at *
  | .self, b, c, h1, h2 => by cases b <;> cases c <;> simp [sub] at *
  | .data, b, c, h1, h2 => by cases b <;> cases c <;> simp [sub] at *
theorem subParams_trans : ∀ ps qs ts, subParams ps qs = true → subParams qs ts = true → subParams ps ts = true
  | .nil, qs, ts, h1, h2 => by cases qs <;> cases ts <;> simp [subParams] at *
  | .cons p po ps, qs, ts, h1, h2 => by
      cases qs with
      | nil => cases ts <;> simp [subParams] at *; exact h1
      | cons q qo qs =>
        cases ts with
        | nil =>
          simp only [subParams, Bool.and_eq_true] at *
          exact ⟨by cases qo <;> simp_all, allOpt_of_subParams ps qs h1.2 h2.2⟩
        | cons t to ts =>
          simp only [subParams, Bool.and_eq_true] at *
          refine ⟨⟨sup_trans p q t h1.1.1 h2.1.1, ?_⟩, subParams_trans ps qs ts h1.2 h2.2⟩
          cases to <;> cases qo <;> cases po <;> simp_all
theorem sup_trans : ∀ a b c, sup a b = true → sup b c = true → sup a c = true
  | .never, b, c, h1, h2 => by cases b <;> cases c <;> simp [sup] at *
  | .mod a, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sup, List.all_eq_true] at * <;>
        exact fun i hi => h2 i (h1 i hi)
  | .scalar s, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sup] at * <;> (rename_i t u; cases s <;> cases t <;> cases u <;> simp at *)
  | .list a, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sup] at * <;> exact sup_trans a _ _ h1 h2
  | .dict a, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sup] at * <;> exact sup_trans a _ _ h1 h2
  | .fn ps r, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sup] at * <;>
        exact ⟨supParams_trans ps _ _ h1.1 h2.1, sup_trans r _ _ h1.2 h2.2⟩
  | .mind, b, c, h1, h2 => by cases b <;> cases c <;> simp [sup] at *
  | .self, b, c, h1, h2 => by cases b <;> cases c <;> simp [sup] at *
  | .data, b, c, h1, h2 => by
      cases b <;> cases c <;> simp [sup] at * <;>
        first | exact h2 | (rw [sup_eq_sub] at h2; exact isData_of_sub _ _ h1 h2)
theorem supParams_trans : ∀ ps qs ts, supParams ps qs = true → supParams qs ts = true → supParams ps ts = true
  | .nil, qs, ts, h1, h2 => by
      cases qs with
      | nil => cases ts <;> simp [supParams] at *; exact h2
      | cons q qo qs =>
        cases ts with
        | nil => simp [supParams] at h2
        | cons t to ts =>
          simp only [supParams, Bool.and_eq_true] at *
          exact ⟨by cases qo <;> simp_all, allOpt_of_supParams qs ts h2.2 h1.2⟩
  | .cons p po ps, qs, ts, h1, h2 => by
      cases qs with
      | nil => simp [supParams] at h1
      | cons q qo qs =>
        cases ts with
        | nil => simp [supParams] at h2
        | cons t to ts =>
          simp only [supParams, Bool.and_eq_true] at *
          refine ⟨⟨sub_trans p q t h1.1.1 h2.1.1, ?_⟩, supParams_trans ps qs ts h1.2 h2.2⟩
          cases to <;> cases qo <;> cases po <;> simp_all
end

/-- The join of two types is above the first ([D-2]). -/
theorem join_sub_left (a b j : Ty) (h : join a b = some j) : sub a j = true := by
  unfold join at h
  split at h
  · cases h; assumption
  · split at h
    · cases h; exact sub_refl a
    · split at h
      · cases h
        simp only [sub, List.all_eq_true]
        intro i hi
        exact List.contains_iff_mem.mpr (List.mem_filter.mp hi).1
      · split at h
        · cases h; rename_i hd
          exact sub_data_of_isData a (Bool.and_eq_true _ _ |>.mp hd).1
        · cases h

/-- The join of two types is above the second ([D-2]). -/
theorem join_sub_right (a b j : Ty) (h : join a b = some j) : sub b j = true := by
  unfold join at h
  split at h
  · cases h; exact sub_refl b
  · split at h
    · cases h; assumption
    · split at h
      · cases h
        simp only [sub, List.all_eq_true]
        intro i hi
        exact (List.mem_filter.mp hi).2
      · split at h
        · cases h; rename_i hd
          exact sub_data_of_isData b (Bool.and_eq_true _ _ |>.mp hd).2
        · cases h

/-! ## Theorems: evaluation ([D-4], [G-1], R2 §9) -/

/-- Evaluation is a function of the program, the catalog and the operator's design: the same inputs
give the same plan ([D-4]; the golden set rests on it). -/
theorem eval_deterministic (fuel : Nat) (g : Globals) (op : Option Program) (p : Program) :
    evalProgram fuel g op p = evalProgram fuel g op p := rfl

/-- The initial definition ([G-1], R2 §2.5): `def mind(me: Self) -> Mind: return operator(me)`. -/
def v0 : Program :=
  { defs := [ { name := ENTRY, params := [⟨"me", .self⟩], result := .mind, lets := [],
                ret := .call "operator" [.var "me"] [] } ] }

/-- The plan of the operator's own program, evaluated as the operator's design (`eval.operator_from`). -/
def operatorPlanOf (fuel : Nat) (g : Globals) (op : Program) : Except String Plan :=
  let c : Ctx := { g, defs := op.defs, operator := none, origin := true }
  let run : EvalM Plan := do
    match op.defs.getLast? with
    | none => throw "the operator's design is empty"
    | some d =>
      match ← callDef fuel c d [.me] with
      | .mind id => buildPlan (← getMind id)
      | _ => throw "`mind` must return a mind"
  run.run' {}

/-- Fixed point ([G-1], [S-5]): the initial definition evaluates to the operator's design — `me`
is the mind the operator described, and the knot (`design(me)`) is tied inside `operator(me)`. -/
theorem v0_is_operator (fuel : Nat) (g : Globals) (op : Program) (hg : g.functor? "operator" = none) :
    evalProgram (fuel + 4) g (some op) v0 = operatorPlanOf fuel g op := by
  cases hd : op.defs.getLast? with
  | none => simp [evalProgram, operatorPlanOf, v0, callDef, evalE, builtin, operatorOf, hg, hd, ENTRY]; rfl
  | some d => simp [evalProgram, operatorPlanOf, v0, callDef, evalE, builtin, operatorOf, hg, hd, ENTRY]

/-! ## Sora's house in the language ([D-9], R2 §2.3) -/

/-- The catalog of `Mindform.Module` plus the functors the examples of R2 use. -/
def houseCatalog : Catalog := ⟨Mindform.catalog.functors ++
  [ ("library",   { kind := .env, provides := [env], requires := [] })
  , ("board",     { kind := .env, provides := [env], requires := [] })
  , ("anthropic", { kind := .llm, provides := [⟨"llm", 1⟩], requires := [] }) ]⟩

def kernelIfaces : List Interface := [kernelEvents, kernelServices, context, mindI]

/-- The settable parameters (name and type; the bounds are [D-8]). -/
def houseParams : List (String × List (String × Scalar)) :=
  [ ("time", [("heartbeat_seconds", .int), ("active_every", .int)])
  , ("anthropic", [("model", .str)]), ("deepseek", [("model", .str)])
  , ("organizer", [("policy", .str)]) ]

def houseGlobals : Globals := Globals.ofCatalog houseCatalog kernelIfaces houseParams

-- `design : Fn[Self, Env]`; `xirang : Fn[Identity?, Env]` (its optional `kernel.events` is implicit);
-- `harness : Fn[[], Harness]`; `identity : Fn[[], Env & Identity]`.
#guard (houseGlobals.functor? "design").map FunctorType.fnTy == some (.fn (.cons .self false .nil) (.mod [env]))
#guard (houseGlobals.functor? "xirang").map FunctorType.fnTy ==
  some (.fn (.cons (.mod [identity]) true .nil) (.mod [env]))
#guard (houseGlobals.functor? "harness").map FunctorType.fnTy == some (.fn .nil (.mod [⟨"harness", 1⟩]))
#guard (houseGlobals.functor? "identity").map FunctorType.fnTy == some (.fn .nil (.mod [env, identity]))
-- `Identity & Env <= Env`; `Fn[Identity?, Env] <= Fn[Identity, Env]` and not the other way round; `int <= float`.
#guard sub (.mod [env, identity]) (.mod [env]) && !sub (.mod [env]) (.mod [env, identity])
#guard sub (.fn (.cons (.mod [identity]) true .nil) (.mod [env])) (.fn (.cons (.mod [identity]) false .nil) (.mod [env]))
#guard !sub (.fn (.cons (.mod [identity]) false .nil) (.mod [env])) (.fn (.cons (.mod [identity]) true .nil) (.mod [env]))
#guard sub (.scalar .int) (.scalar .float) && !sub (.scalar .float) (.scalar .int)

/-- The operator's design of Sora's house as a program ([D-9]): one backend for both routes, so the
backend member is `llm`; `design(me)` ties the knot. -/
def operatorProgram : Program := ⟨[
  { name := ENTRY, params := [⟨"me", .self⟩], result := .mind
  , lets := [("d", .call "deepseek" [] [("model", .lit (.str "deepseek-chat"))])]
  , ret := .call "compose" []
      [ ("envs", .list [ (false, .call "time" [] []), (false, .call "user" [] []), (false, .call "self" [] [])
                       , (false, .call "identity" [] []), (false, .call "social" [] [])
                       , (false, .call "design" [.var "me"] []) ])
      , ("organizer", .call "organizer" [] []), ("harness", .call "harness" [] [])
      , ("llm", .dict [("interactive", .var "d"), ("background", .var "d")]) ] } ]⟩

/-- The plan of `v0` under the house: the operator's design. -/
def housePlan : Except String Plan := design houseGlobals (some operatorProgram) v0

-- The fixed point in the concrete: `v0` names exactly the members of `Mindform.operatorPlan`, the plan
-- composes ([S-6]) and `design` is bound to the kernel's `mind` ([S-5]).
#guard match housePlan with
  | .ok p =>
    (p.toModule.instances.map (·.1)).mergeSort (· ≤ ·) == (operatorPlan.instances.map (·.1)).mergeSort (· ≤ ·)
      && p.toModule.composes Mindform.catalog
      && boundTo Mindform.catalog p.toModule "design" "mind" == some (.one "kernel")
      && p.routes == [("interactive", "llm"), ("background", "llm")]
  | .error _ => false


/-- The environments an M8 genome yields from the operator's `enabled` and `available` lists
(`genome.Genome.effective_envs`): the enabled ones not removed (a pinned one is never removed),
then the added ones that are available and not already there. -/
def PINNED : List String := ["time", "user", "self", "design"]

def effectiveEnvs (enabled available added removed : List String) : List String :=
  let allowed := enabled ++ available.filter (!enabled.contains ·)
  let out := enabled.filter fun e => !removed.contains e || PINNED.contains e
  out ++ added.filter fun e => allowed.contains e && !out.contains e

/-- What `extend(m, remove=R, add=A)` does to the environment names of `m` (`extendM`: remove by
label, then append). -/
def extendEnvs (envs removed added : List String) : List String :=
  envs.filter (fun e => !removed.contains e) ++ added

/-- Migration (R2 §9): `extend(operator(me), add=A, remove=R)` yields exactly the environments the
M8 genome `effective_envs` yields, when the removal spares the pinned members (else the bounds
refuse it), what is added is available, and what is added is not already kept (a re-added
enabled environment is one member either way: `buildPlan` merges it). -/
theorem extendEnvs_effective (enabled available added removed : List String)
    (hpin : ∀ r ∈ removed, r ∉ PINNED)
    (hadd : ∀ a ∈ added, a ∈ enabled ++ available.filter (!enabled.contains ·))
    (hkept : ∀ a ∈ added, a ∉ enabled.filter (fun e => !removed.contains e)) :
    extendEnvs enabled removed added = effectiveEnvs enabled available added removed := by
  unfold extendEnvs effectiveEnvs
  simp only
  have hout : enabled.filter (fun e => !removed.contains e || PINNED.contains e) =
      enabled.filter (fun e => !removed.contains e) := by
    apply List.filter_congr
    intro e _
    cases hr : removed.contains e
    · simp
    · have : e ∈ removed := List.contains_iff_mem.mp hr
      have := hpin e this
      simp [List.contains_eq_mem, this]
  rw [hout]
  congr 1
  symm
  rw [List.filter_eq_self]
  intro a ha
  simp only [Bool.and_eq_true, Bool.not_eq_true', List.contains_eq_mem, decide_eq_true_eq, decide_eq_false_iff_not]
  exact ⟨hadd a ha, hkept a ha⟩

/-- The environment names `extendM` leaves (`removeEnvs base.envs remove ++ add`) are `extendEnvs` of
the base's names: the link between the evaluator and `extendEnvs_effective`. -/
theorem removeEnvs_labels (envs : List Node) (remove : List String) (add : List Node) :
    (removeEnvs envs remove ++ add).map Node.label = extendEnvs (envs.map Node.label) remove (add.map Node.label) := by
  unfold removeEnvs extendEnvs
  rw [List.map_append, List.filter_map]
  rfl

end Mindform.Definition
