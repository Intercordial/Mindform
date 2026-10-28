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
* `Plan`, `PMember`, `buildPlan` (= `collectOrder`, the nodes in order, then `finishPlan`: `collectByName`,
  `memberOf`, `applyBind`), `evalProgram`, `design` — the plan: members by instance name (functor, parameters,
  explicit bindings, `self` for the member bound to `me`), LLM routes and route parameters ([D-4]);
  `Plan.toModule` is the plan the kernel composes (kernel, codec and router added), checked by
  `Mindform.Plan.check` ([S-6]).
* `v0`, `houseCatalog`, `houseParams`, `houseGlobals`, `operatorProgram` — the initial definition
  `return operator(me)` ([G-1]) and Sora's house: its catalog in the language and the operator's design as a
  program ([D-9]); the `#guard`s check that `v0` yields the operator plan of `Mindform.Module`, that it composes
  with `design` bound to the kernel's `mind`, and the functor types of R2 §2.3.
* `effectiveEnvs`, `extendEnvs` — the environments an M8 genome yields and what `extend` leaves (R2 §9).

Theorems
* `sub_refl`, `sub_trans` (with `subParams_refl`, `subParams_trans`) — subtyping is a preorder ([D-2]).
* `join_sub_left`, `join_sub_right` — the join of two types is above both ([D-2]).
* `v0_is_operator` — for every evaluation budget of at least four steps, evaluating
  `def mind(me: Self) -> Mind: return operator(me)` is evaluating the operator's design: the fixed point of the
  initial definition is the operator's mind ([G-1], [S-5]).
* `me_bound_to_kernel` (with `buildPlan_self`, `finishPlan_self`) — in the plan of every design that evaluates,
  a member bound to the mind itself (`me`, [D-5]) is bound for the `mind` interface to the kernel member, and
  there is at most one such member: the knot is tied by the kernel ([S-5], [D-5], [G-1]).
* `plan_no_me` (with `eval_clean`, the invariant of the evaluator: every value it produces and every node and
  mind structure in its state is *clean*, `Value.clean`; and `applyCatalog_clean`, `extendM_clean`,
  `buildPlan_noMe`) — the `Self` discipline: in the plan of every design that evaluates, no parameter of any
  member and no route parameter is `me` or holds `me` inside a list or a dictionary ([D-5]).
* `extendEnvs_effective` — `extend(operator(me), add=A, remove=R)` leaves exactly the environments the M8
  genome `effective_envs` yields, when nothing pinned is removed and what is added is available (R2 §9).

**What is not proved** (the M12 report quotes this): the evaluator is executable and agrees with Python on the
golden set, but its typing invariants are not theorems. In particular
* **no progress / preservation**: it is not proved that a program `check` accepts evaluates without a type
  error inside `evalE` / `apply` / `callDef` (a non-functor called, a non-module passed for a module, a `me`
  parameter, a def applied to the wrong number of arguments): `evalProgram` may still answer `.error` for a
  checked program, and `design` reports it;
* **fuel sufficiency**: the evaluation budget `DEFAULT_FUEL` (and `1000` for the node visits) is a bound, not a
  proved one; a program the size limits of [D-3] admit is believed to evaluate within it, but no theorem says
  so, and running out of fuel is an error like any other;
* **determinism** is not a theorem: `evalProgram` is a pure function, so the same inputs give the same plan
  by construction (the former `eval_deterministic` was `rfl` and was removed);
* the `Self` discipline (`plan_no_me`) is proved from the evaluator's own refusals (`evalE` refuses `me` in a
  list or a dictionary, `applyCatalog` refuses it as a parameter value), not from the type check: a program
  the check accepts never reaches those refusals, but that is the unproved preservation above.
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

/-- The `name=` of an application: a valid instance name, not reserved for an environment, if given. -/
def instanceName (ft : FunctorType) (kws : List (String × Value)) : Except String (Option String) :=
  match kwarg kws "name" with
  | some (.lit (.str n)) =>
    if !validName n then throw s!"invalid instance name {repr n}"
    else if ft.kind == .env && (reservedKind n).isSome then throw s!"the instance name {repr n} is reserved"
    else pure (some n)
  | some _ => throw "name= must be a string"
  | none => pure none

def liftE {α : Type} (x : Except String α) : EvalM α :=
  match x with
  | .ok a => pure a
  | .error e => throw e

/-- Apply a catalog functor (`eval.Evaluator._apply` for functors): positional arguments (also
written by interface name) become explicit bindings — `me` only for the `mind` parameter, a
module for the others, an omitted one is resolved in the composition; `name=` names the
instance (a valid, unreserved name); the rest are the parameters set. A new node every time
(generative, [D-4]). -/
def applyCatalog (c : Ctx) (ft : FunctorType) (args : List Value) (kwargs : List (String × Value)) :
    EvalM Value := do
  let mut pos : List (Option Value) := args.map some
  let mut kws := kwargs
  for (req, i) in ft.positional.zipIdx do
    if let some v := kwarg kws req.iface.name then
      pos := (pos ++ List.replicate (i + 1 - pos.length) none).set i (some v)
      kws := kws.filter (·.1 != req.iface.name)
  let mut deps : List (String × Dep) := []
  for (req, i) in ft.positional.zipIdx do
    match pos[i]? with
    | some (some v) =>
      if req.iface.name == SELF_INTERFACE then
        if v != .me then throw s!"`{ft.id}` takes `me`, the mind itself (the fixed point), not another mind"
        deps := deps ++ [(SELF_INTERFACE, .me)]
      else
        match v with
        | .node id => deps := deps ++ [(req.iface.name, .node id)]
        | _ => throw s!"`{ft.id}`: argument for {req.iface.name} is not a module"
    | _ => pure ()
  let name ← liftE (instanceName ft kws)
  kws := kws.filter (·.1 != "name")
  -- `me` is only ever passed on, never set as a parameter ([D-5]); the type check refuses it (`Self` is below no
  -- scalar or module type), this keeps the evaluator's own invariant without the check
  if kws.any (·.2 == .me) then throw s!"`{ft.id}`: `me` is the mind itself and cannot be a parameter"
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

/-- A member of a plan: instance name, functor, kind, the parameters set, the explicit bindings; `self` marks the
member bound to the mind itself (`me` passed for the `mind` interface: the design environment, [D-5]). -/
structure PMember where
  name : String
  functor : String
  kind : Kind
  args : List (String × Value)
  binds : List (String × String)
  self : Bool := false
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

/-- The instance name of a node (`buildPlan`): LLM backends by their routes (`llm`, or `llm_<first route>`),
organizer and harness by their kind, the rest by `name=` or their functor. -/
def nodeName (first : List (Nat × String)) (n : Node) : String :=
  match n.kind with
  | .llm => if first.length == 1 then "llm" else "llm_" ++ (((first.find? (·.1 == n.id)).map (·.2)).getD "")
  | .organizer => "organizer"
  | .harness => "harness"
  | _ => n.label

def nameOf (names : List (Nat × String)) (n : Node) : String := ((names.find? (·.1 == n.id)).map (·.2)).getD n.label

/-- Members by name (`buildPlan`): two different instances with the same name are refused, unless they are the
same application (functor, arguments and bindings) once from the mind and once from the operator. -/
def collectByName (names : List (Nat × String)) (order : List Node) : Except String (List (String × Node)) :=
  order.foldlM (init := []) fun byName n =>
    let name := nameOf names n
    match byName.find? (·.1 == name) with
    | some (_, other) =>
      if other.id != n.id then
        let key (x : Node) := (x.functor, x.args, x.deps.map fun (i, d) => (i, depName names d))
        if key other == key n && other.origin != n.origin then pure byName
        else throw s!"two instances are named {repr name}; give one of them a name"
      else pure byName
    | none => pure (byName ++ [(name, n)])

/-- Whether a node depends on the mind itself (`me`, for the `mind` interface). -/
def Node.selfDep (n : Node) : Bool := n.deps.any fun (i, d) => i == SELF_INTERFACE && d == .me

/-- The member a node becomes ([D-4]): its arguments with the tuned values applied, its explicit bindings
(`me` bound to the kernel member, [S-5]). -/
def memberOf (names : List (Nat × String)) (tune : List (String × List (String × Value))) (name : String) (n : Node) :
    PMember :=
  let args := updateAssoc n.args (((tune.find? (·.1 == name)).map (·.2)).getD [])
  let binds := n.deps.map fun (i, d) => (i, depName names d)
  { name, functor := n.functor, kind := n.kind, args := sortByKey args, binds := sortByKey binds, self := n.selfDep }

/-- One `bind=` entry (`buildPlan`): an unknown instance is a warning, an unknown provider an error, an existing
binding may not be changed. -/
def applyBind (members : List PMember) (inst iface provider : String) :
    Except String (List PMember × Option String) :=
  if !members.any (·.name == inst) then pure (members, some s!"bind: there is no instance {repr inst} (ignored)")
  else if !members.any (·.name == provider) then throw s!"bind {inst}.{iface}: there is no instance {repr provider}"
  else do
    let members ← members.mapM fun mem => do
      if mem.name != inst then return mem
      match mem.binds.find? (·.1 == iface) with
      | some (_, p) =>
        if p != provider then throw s!"bind {inst}.{iface}: it is already bound to {repr p} by an argument"
        return mem
      | none => return { mem with binds := sortByKey (mem.binds ++ [(iface, provider)]) }
    pure (members, none)

/-- The LLM routes in their order and the first route of every backend node (its name is `llm_<route>`). -/
def routeFirst (m : MindV) : List String × List (Nat × String) :=
  let routes := routeOrder m.llm
  let llmNodes := routes.filterMap fun r => (m.llm.find? (·.1 == r)).map (·.2)
  (routes, (routes.zip llmNodes).foldl (init := []) fun acc (r, n) =>
    if acc.any (·.1 == n.id) then acc else acc ++ [(n.id, r)])

/-- The nodes reachable from a mind structure, in post-order: the environments, the organizer and the harness,
then the backends (`buildPlan`'s visit). -/
def collectOrder (m : MindV) : EvalM (List Node) := do
  let mut seen : List Nat := []
  let mut order : List Node := []
  for n in m.envs ++ [m.organizer, m.harness] do
    (seen, order) ← visitNodes 1000 seen order n
  let routes := (routeFirst m).1
  for n in routes.filterMap (fun r => (m.llm.find? (·.1 == r)).map (·.2)) do
    (seen, order) ← visitNodes 1000 seen order n
  return order

/-- The pure half of `buildPlan`: from the nodes in order, the plan and the warnings — or why there is no plan. -/
def finishPlan (m : MindV) (order : List Node) : Except String (Plan × List String) := do
  let (routes, first) := routeFirst m
  let names : List (Nat × String) := order.map fun n => (n.id, nodeName first n)
  if m.organizer.kind != .organizer then throw s!"organizer= must be the organizer, not {m.organizer.functor}"
  if m.harness.kind != .harness then throw s!"harness= must be the harness, not {m.harness.functor}"
  let byName ← collectByName names order
  if byName.length > MAX_MEMBERS then throw s!"too many members ({byName.length}; at most {MAX_MEMBERS})"
  for name in m.removed do
    if byName.any (·.1 == name) then throw s!"cannot remove {repr name}: it is still needed"
  let selfs := byName.filter fun (_, n) => n.deps.any (·.2 == .me)
  if selfs.length > 1 then throw s!"a mind has at most one design(me), the fixed point"
  let members : List PMember := (sortByKey byName).map fun (name, n) => memberOf names m.tune name n
  let warnings := (sortByKey m.tune).filterMap fun (inst, _) =>
    if members.any (·.name == inst) then none else some s!"tune: there is no instance {repr inst} (ignored)"
  let (members, warnings) ← (m.binds.mergeSort fun a b => a.1.1 < b.1.1 || (a.1.1 == b.1.1 && a.1.2 ≤ b.1.2)).foldlM
    (init := (members, warnings)) fun (members, warnings) ((inst, iface), provider) => do
      let (ms, w) ← applyBind members inst iface provider
      pure (ms, warnings ++ w.toList)
  let routeNames := routes.filterMap fun r => (m.llm.find? (·.1 == r)).map fun (_, n) => (r, nameOf names n)
  pure ({ members, routes := routeNames, params := sortByKey m.params }, warnings)

/-- The plan of a mind structure (`eval.build_plan`): every node reachable from it is a member; LLM
backends are named by their routes (`llm`, or `llm_<first route>`), organizer and harness by their
kind, the rest by `name=` or their functor; two different instances with the same name are refused
(the same functor, arguments and bindings once from the mind and once from the operator are one
member); a removed name still needed is refused; at most one `design(me)` ([D-5]); tuned values are
applied; `bind=` entries are added, an existing binding may not be changed (`finishPlan`). -/
def buildPlan (m : MindV) : EvalM Plan := do
  for r in ROUTES do
    if !m.llm.any (·.1 == r) then throw s!"the mind needs LLM routes {", ".intercalate ROUTES} (llm=...)"
  let order ← collectOrder m
  let (plan, warnings) ← liftE (finishPlan m order)
  warnings.forM warn
  return plan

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

-- Evaluation is a function of the program, the catalog and the operator's design: `evalProgram` is a pure
-- function, so the determinism of [D-4] is its shape, not a theorem (the earlier `eval_deterministic` was `rfl`);
-- the golden set (`testdata/lean_golden/definition_golden.json`) is where it is checked against Python.
example (fuel : Nat) (g : Globals) (op : Option Program) (p : Program) :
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

theorem v0_is_operator_succ (fuel : Nat) (g : Globals) (op : Program) (hg : g.functor? "operator" = none) :
    evalProgram (fuel + 4) g (some op) v0 = operatorPlanOf fuel g op := by
  cases hd : op.defs.getLast? with
  | none => simp [evalProgram, operatorPlanOf, v0, callDef, evalE, builtin, operatorOf, hg, hd, ENTRY]; rfl
  | some d => simp [evalProgram, operatorPlanOf, v0, callDef, evalE, builtin, operatorOf, hg, hd, ENTRY]

/-- Fixed point ([G-1], [S-5]): the initial definition evaluates to the operator's design — `me`
is the mind the operator described, and the knot (`design(me)`) is tied inside `operator(me)`. The four
steps `v0` spends (the call of `mind`, its body, the call of `operator`, the operator's own `mind`) are the
only difference: with any budget of at least four, `v0` yields what the operator's program yields with the
rest. -/
theorem v0_is_operator (fuel : Nat) (hf : 4 ≤ fuel) (g : Globals) (op : Program)
    (hg : g.functor? "operator" = none) :
    evalProgram fuel g (some op) v0 = operatorPlanOf (fuel - 4) g op := by
  obtain ⟨k, rfl⟩ : ∃ k, fuel = k + 4 := ⟨fuel - 4, by omega⟩
  rw [Nat.add_sub_cancel]
  exact v0_is_operator_succ k g op hg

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


/-! ## The fixed point in every plan ([S-5], [D-5], [G-1]) -/

/-- Every member bound to the mind itself is bound, for the `mind` interface, to the kernel member, and there is
at most one such member. -/
def Plan.selfOk (plan : Plan) : Prop :=
  (∀ mem ∈ plan.members, mem.self = true → (SELF_INTERFACE, KERNEL_PROVIDER) ∈ mem.binds) ∧
    (plan.members.filter (·.self)).length ≤ 1

theorem EvalM.bind_ok {α β : Type} {x : EvalM α} {f : α → EvalM β} {st : EvalState} {r : β × EvalState} :
    (x >>= f) st = .ok r ↔ ∃ a st1, x st = .ok (a, st1) ∧ f a st1 = .ok r := by
  simp only [Bind.bind, StateT.bind]
  cases hx : x st with
  | error e => simp [Except.bind]
  | ok p =>
    obtain ⟨a, st1⟩ := p
    simp only [Except.bind]
    exact ⟨fun h => ⟨a, st1, rfl, h⟩, fun ⟨_, _, he, h⟩ => by cases he; exact h⟩

theorem EvalM.throw_ne_ok {α : Type} (e : String) (st : EvalState) (r : α × EvalState) :
    (throw e : EvalM α) st ≠ .ok r := by
  intro h
  cases h

theorem EvalM.pure_ok {α : Type} {a : α} {st : EvalState} {r : α × EvalState} :
    (pure a : EvalM α) st = .ok r ↔ r = (a, st) := by
  simp [Pure.pure, StateT.pure, Except.pure, eq_comm]

theorem liftE_ok {α : Type} {x : Except String α} {st : EvalState} {r : α × EvalState} :
    liftE x st = .ok r ↔ ∃ a, x = .ok a ∧ r = (a, st) := by
  cases x <;> simp [liftE, EvalM.pure_ok, throw, throwThe, MonadExceptOf.throw, StateT.lift,
    Functor.map, Except.map]

theorem map_self_filter_length : ∀ (ms ms' : List PMember), ms.map (·.self) = ms'.map (·.self) →
    (ms.filter (·.self)).length = (ms'.filter (·.self)).length
  | [], [], _ => rfl
  | [], _ :: _, h => by simp at h
  | _ :: _, [], h => by simp at h
  | m :: ms, m' :: ms', h => by
    simp only [List.map_cons, List.cons.injEq] at h
    simp only [List.filter_cons, h.1]
    split <;> simp [map_self_filter_length ms ms' h.2]

/-- `applyBind` keeps every member's `self` and its bindings (it only adds one). -/
theorem applyBind_self (members : List PMember) (inst iface provider : String) (ms : List PMember) (w : Option String)
    (h : applyBind members inst iface provider = .ok (ms, w)) :
    ms.map (·.self) = members.map (·.self) ∧
      ∀ mem' ∈ ms, ∃ mem ∈ members, mem'.self = mem.self ∧ ∀ b ∈ mem.binds, b ∈ mem'.binds := by
  unfold applyBind at h
  split at h
  · rw [Except.pure_eq_ok] at h; cases h
    exact ⟨rfl, fun mem' hm => ⟨mem', hm, rfl, fun _ hb => hb⟩⟩
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨ms', hms, h⟩ := h
  rw [Except.pure_eq_ok] at h
  cases h
  have hstep : ∀ mem mem', (fun mem : PMember => (do
      if mem.name != inst then return mem
      match mem.binds.find? (·.1 == iface) with
      | some (_, p) =>
        if p != provider then throw s!"bind {inst}.{iface}: it is already bound to {repr p} by an argument"
        return mem
      | none => return { mem with binds := sortByKey (mem.binds ++ [(iface, provider)]) } : Except String PMember)) mem = .ok mem' →
      mem'.self = mem.self ∧ ∀ b ∈ mem.binds, b ∈ mem'.binds := by
    intro mem mem' hm
    simp only at hm
    split at hm
    · rw [Except.pure_eq_ok] at hm; cases hm; exact ⟨rfl, fun _ hb => hb⟩
    · split at hm
      · split at hm
        · cases hm
        · rw [Except.pure_eq_ok] at hm; cases hm; exact ⟨rfl, fun _ hb => hb⟩
      · rw [Except.pure_eq_ok] at hm; cases hm
        refine ⟨rfl, fun b hb => ?_⟩
        simp only [sortByKey]
        exact (List.mergeSort_perm _ _).mem_iff.mpr (List.mem_append_left _ hb)
  refine ⟨?_, ?_⟩
  · exact mapM_names' (fun a b hab => (hstep a b hab).1) _ _ hms
  · intro mem' hm'
    obtain ⟨mem, hmem, hf⟩ := mapM_ok_forall _ _ hms mem' hm'
    exact ⟨mem, hmem, hstep mem mem' hf⟩
where
  mapM_names' {ε : Type} {f : PMember → Except ε PMember} (hf : ∀ a b, f a = .ok b → b.self = a.self) :
      ∀ (l r : List PMember), l.mapM f = .ok r → r.map (·.self) = l.map (·.self) := by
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

/-- The invariant the bind loop keeps: `self` members bound to the kernel, at most one of them. -/
def membersOk (ms : List PMember) : Prop :=
  (∀ mem ∈ ms, mem.self = true → (SELF_INTERFACE, KERNEL_PROVIDER) ∈ mem.binds) ∧ (ms.filter (·.self)).length ≤ 1

theorem applyBind_ok (members : List PMember) (inst iface provider : String) (ms : List PMember) (w : Option String)
    (h : applyBind members inst iface provider = .ok (ms, w)) (hm : membersOk members) : membersOk ms := by
  obtain ⟨h1, h2⟩ := applyBind_self members inst iface provider ms w h
  refine ⟨?_, ?_⟩
  · intro mem' hm' hs
    obtain ⟨mem, hmem, hself, hb⟩ := h2 mem' hm'
    exact hb _ (hm.1 mem hmem (hself ▸ hs))
  · rw [map_self_filter_length ms members h1]; exact hm.2

/-- The members `memberOf` builds from the nodes: a `me` dependency becomes the binding to the kernel, and the
members marked `self` are among the nodes with a `me` dependency (`selfs` of `finishPlan`). -/
theorem memberOf_self (names : List (Nat × String)) (tune : List (String × List (String × Value))) (name : String)
    (n : Node) : (memberOf names tune name n).self = n.selfDep ∧
      (n.selfDep = true → (SELF_INTERFACE, KERNEL_PROVIDER) ∈ (memberOf names tune name n).binds) := by
  refine ⟨rfl, fun hs => ?_⟩
  simp only [memberOf, sortByKey]
  apply (List.mergeSort_perm _ _).mem_iff.mpr
  unfold Node.selfDep at hs
  obtain ⟨⟨i, d⟩, hd, hid⟩ := List.any_eq_true.mp hs
  simp only [Bool.and_eq_true, beq_iff_eq] at hid
  obtain ⟨rfl, rfl⟩ := hid
  exact List.mem_map.mpr ⟨(SELF_INTERFACE, .me), hd, rfl⟩

theorem filter_length_le_of_sub {α : Type} (p q : α → Bool) (l : List α) (h : ∀ a ∈ l, p a = true → q a = true) :
    (l.filter p).length ≤ (l.filter q).length := by
  induction l with
  | nil => simp
  | cons a l ih =>
    have ih := ih (fun a ha => h a (List.mem_cons_of_mem _ ha))
    cases hp : p a <;> cases hq : q a <;> simp [hp, hq]
    all_goals first | omega | (have := h a List.mem_cons_self hp; simp_all)

theorem filter_map_length {α β : Type} (p : β → Bool) (f : α → β) (l : List α) :
    ((l.map f).filter p).length = (l.filter (p ∘ f)).length := by
  rw [List.filter_map, List.length_map]

/-- The members `finishPlan` starts from satisfy the invariant: `selfs` (the nodes with a `me` dependency) are at
most one, and the `self` members are among them. -/
theorem initial_membersOk (names : List (Nat × String)) (tune : List (String × List (String × Value)))
    (byName : List (String × Node))
    (hs : (byName.filter fun (_, n) => n.deps.any (·.2 == .me)).length ≤ 1) :
    membersOk ((sortByKey byName).map fun (name, n) => memberOf names tune name n) := by
  refine ⟨?_, ?_⟩
  · intro mem hmem hself
    obtain ⟨⟨name, n⟩, _, rfl⟩ := List.mem_map.mp hmem
    exact (memberOf_self names tune name n).2 ((memberOf_self names tune name n).1 ▸ hself)
  · rw [filter_map_length]
    refine Nat.le_trans (Nat.le_of_eq ((List.mergeSort_perm byName _).filter _ |>.length_eq)) ?_
    refine Nat.le_trans (filter_length_le_of_sub _ _ byName ?_) hs
    intro ⟨name, n⟩ _ hp
    simp only [Function.comp] at hp
    rw [(memberOf_self names tune name n).1] at hp
    unfold Node.selfDep at hp
    obtain ⟨⟨i, d⟩, hd, hid⟩ := List.any_eq_true.mp hp
    simp only [Bool.and_eq_true, beq_iff_eq] at hid
    exact List.any_eq_true.mpr ⟨(i, d), hd, by simp [hid.2]⟩

theorem finishPlan_self (m : MindV) (order : List Node) (plan : Plan) (ws : List String)
    (h : finishPlan m order = .ok (plan, ws)) : plan.selfOk := by
  unfold finishPlan at h
  simp only at h
  split at h
  · cases h
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨byName, -, h⟩ := h
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨u, -, h⟩ := h
  cases u
  split at h
  · cases h
  rename_i hselfs
  rw [Except.bind_eq_ok] at h
  obtain ⟨⟨members, warnings⟩, hfold, h⟩ := h
  rw [Except.pure_eq_ok] at h
  cases h
  have hinv := foldlM_ok_inv (P := fun (acc : List PMember × List String) => membersOk acc.1)
    (fun acc d r hacc hr => by
      obtain ⟨⟨inst, iface⟩, provider⟩ := d
      obtain ⟨ms0, ws0⟩ := acc
      simp only at hr
      rw [Except.bind_eq_ok] at hr
      obtain ⟨⟨ms1, w1⟩, hb, hr⟩ := hr
      rw [Except.pure_eq_ok] at hr
      cases hr
      exact applyBind_ok ms0 inst iface provider ms1 w1 hb hacc) _ _ _
    (initial_membersOk _ _ byName (by simpa using hselfs)) hfold
  exact hinv

theorem buildPlan_self (m : MindV) (st st' : EvalState) (plan : Plan) (h : buildPlan m st = .ok (plan, st')) :
    plan.selfOk := by
  unfold buildPlan at h
  rw [EvalM.bind_ok] at h
  obtain ⟨_, _, -, h⟩ := h
  rw [EvalM.bind_ok] at h
  obtain ⟨order, st2, -, h⟩ := h
  rw [EvalM.bind_ok] at h
  obtain ⟨⟨plan', ws⟩, st3, hf, h⟩ := h
  rw [liftE_ok] at hf
  obtain ⟨a, hfin, ha⟩ := hf
  obtain ⟨ha1, rfl⟩ := Prod.mk.inj ha
  subst ha1
  simp only at h
  rw [EvalM.bind_ok] at h
  obtain ⟨_, _, -, h⟩ := h
  rw [EvalM.pure_ok] at h
  cases h
  exact finishPlan_self m order plan ws hfin

/-- The plan of a program comes out of `buildPlan` on some mind structure. -/
theorem evalProgram_buildPlan (fuel : Nat) (g : Globals) (op : Option Program) (p : Program) (plan : Plan)
    (h : evalProgram fuel g op p = .ok plan) : ∃ m st st', buildPlan m st = .ok (plan, st') := by
  unfold evalProgram at h
  simp only [StateT.run', Functor.map] at h
  rw [Except.map_eq_ok] at h
  obtain ⟨⟨plan', st'⟩, h, rfl⟩ := h
  simp only at h ⊢
  cases hd : p.defs.getLast? with
  | none => rw [hd] at h; exact absurd h (EvalM.throw_ne_ok _ _ _)
  | some d =>
    rw [hd] at h
    rw [EvalM.bind_ok] at h
    obtain ⟨v, st1, -, h⟩ := h
    cases v <;> simp only at h <;> (try exact absurd h (EvalM.throw_ne_ok _ _ _))
    rw [EvalM.bind_ok] at h
    obtain ⟨mv, st2, -, h⟩ := h
    exact ⟨mv, st2, st', h⟩

/-- **The fixed point in every plan** ([S-5], [D-5], [G-1]): in the plan of any design that evaluates, every
member bound to the mind itself (`me`, [D-5]) is bound for the `mind` interface to the kernel member — the
knot `design(me)` is tied by the kernel — and there is at most one such member. -/
theorem me_bound_to_kernel (g : Globals) (op : Option Program) (p : Program) (plan : Plan)
    (h : design g op p = .ok plan) :
    (∀ mem ∈ plan.members, mem.self = true → (SELF_INTERFACE, KERNEL_PROVIDER) ∈ mem.binds) ∧
      (plan.members.filter (·.self)).length ≤ 1 := by
  unfold design at h
  rw [Except.bind_eq_ok] at h
  obtain ⟨-, -, h⟩ := h
  obtain ⟨m, st, st', hb⟩ := evalProgram_buildPlan _ _ _ _ _ h
  exact buildPlan_self m st st' plan hb


/-! ## The `Self` discipline ([D-5]): `me` never sits inside a list, a dictionary or a parameter -/

def Value.isMe : Value → Bool
  | .me => true
  | _ => false

mutual
/-- No `me` under a list or a dictionary (the value itself may be `me`: it is passed on). -/
def Value.clean : Value → Bool
  | .list vs => Value.cleanList vs
  | .dict kvs => Value.cleanDict kvs
  | _ => true
def Value.cleanList : List Value → Bool
  | [] => true
  | v :: vs => !v.isMe && v.clean && Value.cleanList vs
def Value.cleanDict : List (String × Value) → Bool
  | [] => true
  | (_, v) :: kvs => !v.isMe && v.clean && Value.cleanDict kvs
end

/-- A value that is not `me` and has no `me` inside: what a parameter, a list item or a dictionary entry may be. -/
def Value.noMe (v : Value) : Bool := !v.isMe && v.clean

def Node.clean (n : Node) : Bool := n.args.all fun kv => kv.2.noMe

def MindV.clean (m : MindV) : Bool :=
  m.envs.all Node.clean && m.organizer.clean && m.harness.clean && m.llm.all (fun kv => kv.2.clean) &&
    m.params.all (fun kv => kv.2.noMe) && m.tune.all fun kv => kv.2.all fun kv' => kv'.2.noMe

def EvalState.clean (st : EvalState) : Bool := st.arena.all Node.clean && st.minds.all MindV.clean

def EnvClean (env : List (String × Value)) : Prop := ∀ kv ∈ env, kv.2.clean = true

theorem beq_me (v : Value) : (v == Value.me) = v.isMe := by
  cases v <;> rfl

theorem cleanList_iff : ∀ (vs : List Value), Value.cleanList vs = true ↔ ∀ v ∈ vs, v.noMe = true
  | [] => by simp [Value.cleanList]
  | v :: vs => by
    simp only [Value.cleanList, Bool.and_eq_true, cleanList_iff vs, List.mem_cons, forall_eq_or_imp, Value.noMe]

theorem cleanDict_iff : ∀ (kvs : List (String × Value)), Value.cleanDict kvs = true ↔ ∀ kv ∈ kvs, kv.2.noMe = true
  | [] => by simp [Value.cleanDict]
  | (k, v) :: kvs => by
    simp only [Value.cleanDict, Bool.and_eq_true, cleanDict_iff kvs, List.mem_cons, forall_eq_or_imp, Value.noMe]

theorem clean_list_iff (vs : List Value) : (Value.list vs).clean = true ↔ ∀ v ∈ vs, v.noMe = true := by
  simp only [Value.clean]; exact cleanList_iff vs

theorem clean_dict_iff (kvs : List (String × Value)) : (Value.dict kvs).clean = true ↔ ∀ kv ∈ kvs, kv.2.noMe = true := by
  simp only [Value.clean]; exact cleanDict_iff kvs

theorem clean_of_noMe {v : Value} (h : v.noMe = true) : v.clean = true := (Bool.and_eq_true _ _ |>.mp h).2

theorem noMe_of_clean_not_me {v : Value} (hc : v.clean = true) (hm : v.isMe = false) : v.noMe = true := by
  simp [Value.noMe, hc, hm]

theorem lit_clean (l : Lit) : (Value.lit l).clean = true := rfl
theorem node_clean (id : Nat) : (Value.node id).clean = true := rfl
theorem fn_clean (k n : String) : (Value.fn k n).clean = true := rfl
theorem mind_clean (id : Nat) : (Value.mind id).clean = true := rfl
theorem me_clean : Value.me.clean = true := rfl

theorem EvalM.throw_bind_ne_ok {α β : Type} (e : String) (f : α → EvalM β) (st : EvalState) (r : β × EvalState) :
    ((throw e : EvalM α) >>= f) st ≠ .ok r := by
  intro h
  rw [EvalM.bind_ok] at h
  obtain ⟨_, _, h, -⟩ := h
  exact EvalM.throw_ne_ok _ _ _ h

/-- Close a goal whose hypothesis says a `throw` (possibly followed by more) returned `ok`. -/
macro "no_throw" h:ident : tactic =>
  `(tactic| first | exact absurd $h (EvalM.throw_ne_ok _ _ _) | exact absurd $h (EvalM.throw_bind_ne_ok _ _ _ _))

/-! ### The state primitives -/

theorem newNode_ok {functor : String} {kind : Kind} {args : List (String × Value)} {deps : List (String × Dep)}
    {name : Option String} {origin : Bool} {st st' : EvalState} {n : Node}
    (h : newNode functor kind args deps name origin st = .ok (n, st')) :
    n.args = args ∧ st'.arena = st.arena ++ [n] ∧ st'.minds = st.minds := by
  simp only [newNode, bind, StateT.bind, get, getThe, MonadStateOf.get, StateT.get, set, StateT.set,
    pure, StateT.pure, Except.bind, Except.pure] at h
  cases h
  exact ⟨rfl, rfl, rfl⟩

theorem newNode_clean {functor : String} {kind : Kind} {args : List (String × Value)} {deps : List (String × Dep)}
    {name : Option String} {origin : Bool} {st st' : EvalState} {n : Node}
    (h : newNode functor kind args deps name origin st = .ok (n, st')) (hs : st.clean = true)
    (ha : ∀ kv ∈ args, kv.2.noMe = true) : st'.clean = true := by
  obtain ⟨h1, h2, h3⟩ := newNode_ok h
  simp only [EvalState.clean, Bool.and_eq_true, List.all_eq_true] at hs ⊢
  rw [h2, h3]
  refine ⟨fun x hx => ?_, hs.2⟩
  rcases List.mem_append.mp hx with hx | hx
  · exact hs.1 x hx
  · rw [List.mem_singleton] at hx; subst hx
    simp only [Node.clean, h1, List.all_eq_true]; exact ha

theorem newMind_ok {m : MindV} {st st' : EvalState} {v : Value} (h : newMind m st = .ok (v, st')) :
    st'.arena = st.arena ∧ st'.minds = st.minds ++ [m] := by
  simp only [newMind, bind, StateT.bind, get, getThe, MonadStateOf.get, StateT.get, set, StateT.set,
    pure, StateT.pure, Except.bind, Except.pure] at h
  cases h
  exact ⟨rfl, rfl⟩

theorem newMind_clean {m : MindV} {st st' : EvalState} {v : Value} (h : newMind m st = .ok (v, st'))
    (hs : st.clean = true) (hm : m.clean = true) : v.clean = true ∧ st'.clean = true := by
  obtain ⟨h1, h2⟩ := newMind_ok h
  refine ⟨?_, ?_⟩
  · simp only [newMind, bind, StateT.bind, get, getThe, MonadStateOf.get, StateT.get, set, StateT.set,
      pure, StateT.pure, Except.bind, Except.pure] at h
    cases h; rfl
  · simp only [EvalState.clean, Bool.and_eq_true, List.all_eq_true] at hs ⊢
    rw [h1, h2]
    refine ⟨hs.1, fun x hx => ?_⟩
    rcases List.mem_append.mp hx with hx | hx
    · exact hs.2 x hx
    · rw [List.mem_singleton] at hx; subst hx; exact hm

theorem get_ok {st st' s : EvalState} (h : (get : EvalM EvalState) st = .ok (s, st')) : s = st ∧ st' = st := by
  simp only [get, getThe, MonadStateOf.get, StateT.get, pure, Except.pure, Except.ok.injEq, Prod.mk.injEq] at h
  exact ⟨h.1.symm, h.2.symm⟩

theorem getMind_ok' (id : Nat) (s : EvalState) {st' : EvalState} {m : MindV}
    (h : (match s.minds[id]? with
      | some m => (pure m : EvalM MindV)
      | none => throw "no such mind structure") s = .ok (m, st')) : st' = s ∧ m ∈ s.minds := by
  cases hm : s.minds[id]? with
  | none => rw [hm] at h; exact absurd h (EvalM.throw_ne_ok _ _ _)
  | some m' => rw [hm, EvalM.pure_ok] at h; cases h; exact ⟨rfl, List.mem_of_getElem? hm⟩

theorem getMind_ok {id : Nat} {st st' : EvalState} {m : MindV} (h : getMind id st = .ok (m, st')) :
    st' = st ∧ m ∈ st.minds := by
  simp only [getMind] at h
  rw [EvalM.bind_ok] at h
  obtain ⟨s, st1, hg, h⟩ := h
  obtain ⟨h1, h2⟩ := get_ok hg
  subst h1; subst h2
  exact getMind_ok' id _ h

theorem getMind_clean {id : Nat} {st st' : EvalState} {m : MindV} (h : getMind id st = .ok (m, st'))
    (hs : st.clean = true) : st' = st ∧ m.clean = true := by
  obtain ⟨rfl, hm⟩ := getMind_ok h
  simp only [EvalState.clean, Bool.and_eq_true, List.all_eq_true] at hs
  exact ⟨rfl, hs.2 m hm⟩

theorem getNode_ok' (id : Nat) (s : EvalState) {st' : EvalState} {n : Node}
    (h : (match s.arena.find? (fun x : Node => x.id == id) with
      | some n => (pure n : EvalM Node)
      | none => throw "no such node") s = .ok (n, st')) : st' = s ∧ n ∈ s.arena := by
  cases hm : s.arena.find? (fun x : Node => x.id == id) with
  | none => rw [hm] at h; exact absurd h (EvalM.throw_ne_ok _ _ _)
  | some n' => rw [hm, EvalM.pure_ok] at h; cases h; exact ⟨rfl, List.mem_of_find?_eq_some hm⟩

theorem getNode_ok {id : Nat} {st st' : EvalState} {n : Node} (h : getNode id st = .ok (n, st')) :
    st' = st ∧ n ∈ st.arena := by
  simp only [getNode] at h
  rw [EvalM.bind_ok] at h
  obtain ⟨s, st1, hg, h⟩ := h
  obtain ⟨h1, h2⟩ := get_ok hg
  subst h1; subst h2
  exact getNode_ok' id _ h

theorem getNode_clean {id : Nat} {st st' : EvalState} {n : Node} (h : getNode id st = .ok (n, st'))
    (hs : st.clean = true) : st' = st ∧ n.clean = true := by
  obtain ⟨rfl, hn⟩ := getNode_ok h
  simp only [EvalState.clean, Bool.and_eq_true, List.all_eq_true] at hs
  exact ⟨rfl, hs.1 n hn⟩

theorem warn_ok {w : String} {st st' : EvalState} {u : Unit} (h : warn w st = .ok (u, st')) :
    st'.arena = st.arena ∧ st'.minds = st.minds := by
  simp only [warn, modify, modifyGet, MonadStateOf.modifyGet, StateT.modifyGet, pure, Except.pure] at h
  cases h
  exact ⟨rfl, rfl⟩

theorem clean_of_same {st st' : EvalState} (ha : st'.arena = st.arena) (hm : st'.minds = st.minds)
    (hs : st.clean = true) : st'.clean = true := by
  simp only [EvalState.clean, ha, hm]; exact hs

theorem warn_clean {w : String} {st st' : EvalState} {u : Unit} (h : warn w st = .ok (u, st')) (hs : st.clean = true) :
    st'.clean = true :=
  clean_of_same (warn_ok h).1 (warn_ok h).2 hs

/-! ### Loops and `mapM` in `EvalM` -/

def stepVal {β : Type} : ForInStep β → β
  | .done b => b
  | .yield b => b

/-- An invariant of the loop variables and the state that every step keeps is kept by the loop. -/
theorem forIn_inv' {α β : Type} {P : β → EvalState → Prop} :
    ∀ (l : List α) (b : β) (f : α → β → EvalM (ForInStep β)) (st : EvalState) (r : β) (st' : EvalState),
      P b st → (∀ a ∈ l, ∀ b st r st', P b st → f a b st = .ok (r, st') → P (stepVal r) st') →
      forIn l b f st = .ok (r, st') → P r st' := by
  intro l
  induction l with
  | nil => intro b f st r st' hb _ h; rw [List.forIn_nil, EvalM.pure_ok] at h; cases h; exact hb
  | cons a l ih =>
    intro b f st r st' hb hf h
    rw [List.forIn_cons, EvalM.bind_ok] at h
    obtain ⟨step, st1, h1, h⟩ := h
    have hp := hf a List.mem_cons_self b st step st1 hb h1
    cases step with
    | done b' => simp only at h; rw [EvalM.pure_ok] at h; cases h; exact hp
    | yield b' => exact ih b' f st1 r st' hp (fun a ha => hf a (List.mem_cons_of_mem _ ha)) h

theorem forIn_inv {α β : Type} {P : β → EvalState → Prop} {l : List α} {b : β} {f : α → β → EvalM (ForInStep β)}
    {st : EvalState} {r : β} {st' : EvalState} (h : forIn l b f st = .ok (r, st')) (hb : P b st)
    (hf : ∀ a ∈ l, ∀ b st r st', P b st → f a b st = .ok (r, st') → P (stepVal r) st') : P r st' :=
  forIn_inv' l b f st r st' hb hf h

/-- `mapM` in `EvalM`: a property of the results and the state that `f` keeps. -/
theorem mapM_inv' {α β : Type} {Q : β → Prop} {f : α → EvalM β} :
    ∀ (l : List α) (st : EvalState) (r : List β) (st' : EvalState),
      st.clean = true →
      (∀ a ∈ l, ∀ st b st', st.clean = true → f a st = .ok (b, st') → Q b ∧ st'.clean = true) →
      l.mapM f st = .ok (r, st') → (∀ b ∈ r, Q b) ∧ st'.clean = true := by
  intro l
  induction l with
  | nil => intro st r st' hs _ h; rw [List.mapM_nil, EvalM.pure_ok] at h; cases h; exact ⟨fun _ h => by simp at h, hs⟩
  | cons a l ih =>
    intro st r st' hs hf h
    rw [List.mapM_cons, EvalM.bind_ok] at h
    obtain ⟨b, st1, h1, h⟩ := h
    rw [EvalM.bind_ok] at h
    obtain ⟨bs, st2, h2, h⟩ := h
    rw [EvalM.pure_ok] at h
    cases h
    obtain ⟨hq, hs1⟩ := hf a List.mem_cons_self st b st1 hs h1
    obtain ⟨hqs, hs2⟩ := ih st1 bs _ hs1 (fun a ha => hf a (List.mem_cons_of_mem _ ha)) h2
    refine ⟨fun x hx => ?_, hs2⟩
    rcases List.mem_cons.mp hx with rfl | hx
    · exact hq
    · exact hqs x hx

theorem mapM_inv {α β : Type} {Q : β → Prop} {f : α → EvalM β} {l : List α} {st : EvalState} {r : List β}
    {st' : EvalState} (h : l.mapM f st = .ok (r, st')) (hs : st.clean = true)
    (hf : ∀ a ∈ l, ∀ st b st', st.clean = true → f a st = .ok (b, st') → Q b ∧ st'.clean = true) :
    (∀ b ∈ r, Q b) ∧ st'.clean = true :=
  mapM_inv' l st r st' hs hf h

/-! ### Applying a catalog functor keeps the state clean -/

theorem sortByKey_mem {α : Type} (l : List (String × α)) (kv : String × α) (h : kv ∈ sortByKey l) : kv ∈ l :=
  (List.mergeSort_perm _ _).mem_iff.mp h

theorem applyCatalog_clean (c : Ctx) (ft : FunctorType) (args : List Value) (kwargs : List (String × Value))
    (st st' : EvalState) (v : Value) (hs : st.clean = true) (hk : ∀ kv ∈ kwargs, kv.2.clean = true)
    (h : applyCatalog c ft args kwargs st = .ok (v, st')) : v.clean = true ∧ st'.clean = true := by
  unfold applyCatalog at h
  rw [EvalM.bind_ok] at h
  obtain ⟨⟨pos, kws⟩, st1, h1, h⟩ := h
  -- the first loop: `kws` stays within `kwargs`, the state is untouched
  have hinv : (∀ kv ∈ kws, kv ∈ kwargs) ∧ st1 = st := by
    refine forIn_inv (P := fun (r : List (Option Value) × List (String × Value)) st1 =>
      (∀ kv ∈ r.2, kv ∈ kwargs) ∧ st1 = st) h1 ⟨fun _ h => h, rfl⟩ ?_
    intro a _ b st2 r st3 hb hf
    obtain ⟨req, i⟩ := a
    simp only at hf
    cases hv : kwarg b.snd req.iface.name with
    | some v =>
      rw [hv] at hf; simp only at hf
      rw [EvalM.pure_ok] at hf; cases hf
      exact ⟨fun kv hkv => hb.1 kv (List.mem_filter.mp hkv).1, hb.2⟩
    | none => rw [hv] at hf; simp only at hf; rw [EvalM.pure_ok] at hf; cases hf; exact hb
  obtain ⟨hkws, hst1⟩ := hinv
  subst st1
  simp only at h
  rw [EvalM.bind_ok] at h
  obtain ⟨deps, st2, h2, h⟩ := h
  -- the second loop builds `deps` and touches nothing else
  have hinv2 : st2 = st := by
    refine forIn_inv (P := fun (_ : List (String × Dep)) st2 => st2 = st) h2 rfl ?_
    intro a _ b st2 r st3 hb hf
    obtain ⟨req, i⟩ := a
    simp only at hf
    cases hp : pos[i]? with
    | none => rw [hp] at hf; simp only at hf; rw [EvalM.pure_ok] at hf; cases hf; exact hb
    | some ov =>
      rw [hp] at hf
      cases ov with
      | none => simp only at hf; rw [EvalM.pure_ok] at hf; cases hf; exact hb
      | some v =>
        simp only at hf
        by_cases hself : (req.iface.name == SELF_INTERFACE) = true
        · simp only [hself, ↓reduceIte] at hf
          by_cases hme : (v != Value.me) = true
          · simp only [hme, ↓reduceIte] at hf
            rw [EvalM.bind_ok] at hf
            obtain ⟨u, st4, hu, -⟩ := hf
            exact absurd hu (EvalM.throw_ne_ok _ _ _)
          · simp only [hme, Bool.false_eq_true, ↓reduceIte] at hf
            rw [EvalM.pure_ok] at hf; cases hf; exact hb
        · simp only [hself, Bool.false_eq_true, ↓reduceIte] at hf
          cases v <;> simp only at hf <;> (try no_throw hf)
          rw [EvalM.pure_ok] at hf; cases hf; exact hb
  subst st2
  rw [EvalM.bind_ok] at h
  obtain ⟨name, st3, h3, h⟩ := h
  rw [liftE_ok] at h3
  obtain ⟨_, -, h3⟩ := h3
  obtain ⟨-, rfl⟩ := Prod.mk.inj h3
  by_cases hnome : ((kws.filter (·.1 != "name")).any (·.2 == Value.me)) = true
  · simp only [hnome, ↓reduceIte] at h
    rw [EvalM.bind_ok] at h
    obtain ⟨_, _, hu, -⟩ := h
    exact absurd hu (EvalM.throw_ne_ok _ _ _)
  · simp only [hnome, Bool.false_eq_true, ↓reduceIte] at h
    rw [EvalM.bind_ok] at h
    obtain ⟨n, st4, hn, h⟩ := h
    rw [EvalM.pure_ok] at h
    cases h
    refine ⟨rfl, newNode_clean hn hs fun kv hkv => ?_⟩
    have hkv := sortByKey_mem _ _ hkv
    have hkv' := (List.mem_filter.mp hkv).1
    have hc := hk kv (hkws kv hkv')
    have hm : kv.2.isMe = false := by
      rw [Bool.not_eq_true, List.any_eq_false] at hnome
      have := hnome kv hkv
      rw [beq_me] at this
      simpa using this
    exact noMe_of_clean_not_me hc hm

/-! ### Tables: `updateAssoc` and `mergeParams` keep what their inputs satisfy -/

theorem updateAssoc_all {α : Type} (Q : α → Prop) : ∀ (b a : List (String × α)), (∀ kv ∈ a, Q kv.2) →
    (∀ kv ∈ b, Q kv.2) → ∀ kv ∈ updateAssoc a b, Q kv.2
  | [], a, ha, _, kv, hkv => ha kv hkv
  | (k, v) :: b, a, ha, hb, kv, hkv => by
    simp only [updateAssoc, List.foldl_cons] at hkv
    refine updateAssoc_all Q b _ ?_ (fun kv hkv => hb kv (List.mem_cons_of_mem _ hkv)) kv hkv
    intro kv' hkv'
    split at hkv'
    · obtain ⟨⟨k1, v1⟩, h1, h2⟩ := List.mem_map.mp hkv'
      simp only at h2
      split at h2
      · subst h2; exact hb (k, v) List.mem_cons_self
      · subst h2; exact ha (k1, v1) h1
    · rcases List.mem_append.mp hkv' with h | h
      · exact ha kv' h
      · rw [List.mem_singleton] at h; subst h; exact hb (k, v) List.mem_cons_self

theorem mergeParams_all : ∀ (b a : List (String × Value)), (∀ kv ∈ a, kv.2.noMe = true) →
    (∀ kv ∈ b, kv.2.noMe = true) → ∀ kv ∈ mergeParams a b, kv.2.noMe = true
  | [], a, ha, _, kv, hkv => ha kv hkv
  | (k, v) :: b, a, ha, hb, kv, hkv => by
    simp only [mergeParams, List.foldl_cons] at hkv
    refine mergeParams_all b _ ?_ (fun kv hkv => hb kv (List.mem_cons_of_mem _ hkv)) kv hkv
    intro kv' hkv'
    split at hkv'
    · rename_i old new hfind
      obtain ⟨⟨k1, v1⟩, h1, h2⟩ := List.mem_map.mp hkv'
      simp only at h2
      split at h2
      · subst h2
        have hold : ∀ kv ∈ old, kv.2.noMe = true := by
          have := ha _ (List.mem_of_find?_eq_some hfind)
          simp only [Value.noMe, Bool.and_eq_true] at this
          exact (clean_dict_iff old).mp this.2
        have hnew : ∀ kv ∈ new, kv.2.noMe = true := by
          have := hb (k, .dict new) List.mem_cons_self
          simp only [Value.noMe, Bool.and_eq_true] at this
          exact (clean_dict_iff new).mp this.2
        simp only [Value.noMe, Value.isMe, Bool.not_false, Bool.true_and]
        exact (clean_dict_iff _).mpr fun kv hkv =>
          updateAssoc_all (fun v : Value => v.noMe = true) new old hold hnew kv hkv
      · subst h2; exact ha (k1, v1) h1
    · obtain ⟨⟨k1, v1⟩, h1, h2⟩ := List.mem_map.mp hkv'
      simp only at h2
      split at h2
      · subst h2; exact hb _ List.mem_cons_self
      · subst h2; exact ha (k1, v1) h1
    · rcases List.mem_append.mp hkv' with h | h
      · exact ha kv' h
      · rw [List.mem_singleton] at h; subst h; exact hb _ List.mem_cons_self

/-! ### Reading values and nodes -/

theorem expectNode_clean {what : String} {v : Value} {st st' : EvalState} {n : Node}
    (h : expectNode what v st = .ok (n, st')) (hs : st.clean = true) : st' = st ∧ n.clean = true := by
  cases v <;> simp only [expectNode] at h <;> (try no_throw h)
  exact getNode_clean h hs

theorem expectNodes_clean {what : String} {v : Value} {st st' : EvalState} {ns : List Node}
    (h : expectNodes what v st = .ok (ns, st')) (hs : st.clean = true) : st'.clean = true ∧ ∀ n ∈ ns, n.clean = true := by
  cases v <;> simp only [expectNodes] at h <;> (try no_throw h)
  have := mapM_inv (Q := fun n : Node => n.clean = true) h hs (fun a _ st b st' hs' hb =>
    let ⟨he, hc⟩ := expectNode_clean hb hs'; ⟨hc, he ▸ hs'⟩)
  exact ⟨this.2, this.1⟩

/-- `mapM` in `EvalM` with a function that leaves the state alone leaves the state alone. -/
theorem mapM_state {α β : Type} {f : α → EvalM β} : ∀ (l : List α) (st : EvalState) (r : List β) (st' : EvalState),
    (∀ a ∈ l, ∀ st b st', f a st = .ok (b, st') → st' = st) → l.mapM f st = .ok (r, st') → st' = st := by
  intro l
  induction l with
  | nil => intro st r st' _ h; rw [List.mapM_nil, EvalM.pure_ok] at h; cases h; rfl
  | cons a l ih =>
    intro st r st' hf h
    rw [List.mapM_cons, EvalM.bind_ok] at h
    obtain ⟨b, st1, h1, h⟩ := h
    rw [EvalM.bind_ok] at h
    obtain ⟨bs, st2, h2, h⟩ := h
    rw [EvalM.pure_ok] at h
    cases h
    rw [ih st1 bs _ (fun a ha => hf a (List.mem_cons_of_mem _ ha)) h2, hf a List.mem_cons_self st b st1 h1]

theorem expectStrs_state {what : String} {v : Value} {st st' : EvalState} {ss : List String}
    (h : expectStrs what v st = .ok (ss, st')) : st' = st := by
  cases v <;> simp only [expectStrs] at h <;> (try no_throw h)
  refine mapM_state _ st ss st' (fun a _ st b st' hb => ?_) h
  rcases a with _ | l | _ | _ | _ | _ | _ <;> (try simp only at hb) <;> (try no_throw hb)
  cases l <;> (try simp only at hb) <;> (try no_throw hb)
  rw [EvalM.pure_ok] at hb; cases hb; rfl

theorem expectDict_clean {what : String} {v : Value} {st st' : EvalState} {kvs : List (String × Value)}
    (h : expectDict what v st = .ok (kvs, st')) (hv : v.clean = true) :
    st' = st ∧ ∀ kv ∈ kvs, kv.2.noMe = true := by
  cases v <;> simp only [expectDict] at h <;> (try no_throw h)
  rw [EvalM.pure_ok] at h
  cases h
  exact ⟨rfl, (clean_dict_iff _).mp hv⟩

/-! ### `depLabels` reads the state; `extendM` keeps a clean mind clean -/

theorem depLabels_state : ∀ (fuel : Nat) (todo : List Node) (out : List String) (st st' : EvalState) (r : List String),
    depLabels fuel todo out st = .ok (r, st') → st' = st := by
  intro fuel
  induction fuel with
  | zero => intro todo out st st' r h; simp only [depLabels] at h; rw [EvalM.pure_ok] at h; cases h; rfl
  | succ fuel ih =>
    intro todo out st st' r h
    cases todo with
    | nil => simp only [depLabels] at h; rw [EvalM.pure_ok] at h; cases h; rfl
    | cons n rest =>
      simp only [depLabels] at h
      rw [EvalM.bind_ok] at h
      obtain ⟨⟨out1, todo1⟩, st1, h1, h⟩ := h
      have hst1 : st1 = st := by
        refine forIn_inv (P := fun (_ : List String × List Node) st1 => st1 = st) h1 rfl ?_
        intro a _ b st2 r st3 hb hf
        obtain ⟨i, d⟩ := a
        simp only at hf
        cases d with
        | me => simp only at hf; rw [EvalM.pure_ok] at hf; cases hf; exact hb
        | node id =>
          simp only at hf
          rw [EvalM.bind_ok] at hf
          obtain ⟨dn, st4, hn, hf⟩ := hf
          obtain ⟨rfl, -⟩ := getNode_ok hn
          split at hf <;> (rw [EvalM.pure_ok] at hf; cases hf; exact hb)
      subst hst1
      exact ih _ _ _ _ _ h

theorem removeEnvs_sub (envs : List Node) (remove : List String) : ∀ n ∈ removeEnvs envs remove, n ∈ envs :=
  fun _ hn => (List.mem_filter.mp hn).1

theorem extendM_clean (base : MindV) (remove : List String) (add : List Node) (tune : List (String × Value))
    (bind : List (String × Value)) (organizer harness : Option Node) (llm : List (String × Node))
    (params : List (String × Value)) (st st' : EvalState) (m : MindV)
    (hbase : base.clean = true) (hadd : ∀ n ∈ add, n.clean = true) (htune : ∀ kv ∈ tune, kv.2.noMe = true)
    (horg : ∀ n ∈ organizer, n.clean = true) (hhar : ∀ n ∈ harness, n.clean = true)
    (hllm : ∀ kv ∈ llm, kv.2.clean = true) (hparams : ∀ kv ∈ params, kv.2.noMe = true) (hs : st.clean = true)
    (h : extendM base remove add tune bind organizer harness llm params st = .ok (m, st')) :
    m.clean = true ∧ st'.clean = true := by
  unfold extendM at h
  simp only [MindV.clean, Bool.and_eq_true, List.all_eq_true] at hbase
  obtain ⟨⟨⟨⟨⟨henvs, horg0⟩, hhar0⟩, hllm0⟩, hparams0⟩, htune0⟩ := hbase
  have hm0 : MindV.clean
      { base with
        organizer := organizer.getD base.organizer, harness := harness.getD base.harness,
        llm := updateAssoc base.llm llm, params := mergeParams base.params params,
        envs := removeEnvs base.envs remove ++ add } = true := by
    simp only [MindV.clean, Bool.and_eq_true, List.all_eq_true]
    refine ⟨⟨⟨⟨⟨fun n hn => ?_, ?_⟩, ?_⟩, ?_⟩, ?_⟩, htune0⟩
    · rcases List.mem_append.mp hn with hn | hn
      · exact henvs n (removeEnvs_sub _ _ n hn)
      · exact hadd n hn
    · cases organizer with
      | none => exact horg0
      | some o => exact horg o (Option.mem_def.mpr rfl)
    · cases harness with
      | none => exact hhar0
      | some o => exact hhar o (Option.mem_def.mpr rfl)
    · exact updateAssoc_all (fun n : Node => n.clean = true) llm base.llm hllm0 hllm
    · exact mergeParams_all params base.params hparams0 hparams
  rw [EvalM.bind_ok] at h
  obtain ⟨⟨m1, cur1⟩, st1, h1, h⟩ := h
  -- the remove loop: `removed` grows, warnings are written
  have hinv1 : m1.clean = true ∧ st1.clean = true := by
    refine forIn_inv (P := fun (r : MindV × List Node) st1 => r.1.clean = true ∧ st1.clean = true) h1 ⟨hm0, hs⟩ ?_
    intro name _ b st2 r st3 hb hf
    simp only at hf
    rw [EvalM.bind_ok] at hf
    obtain ⟨labels, st4, hl, hf⟩ := hf
    have := depLabels_state _ _ _ _ _ _ hl
    subst this
    split at hf
    · rw [EvalM.pure_ok] at hf; cases hf
      refine ⟨?_, hb.2⟩
      simp only [MindV.clean] at hb ⊢; exact hb.1
    · rw [EvalM.bind_ok] at hf
      obtain ⟨u, st5, hw, hf⟩ := hf
      rw [EvalM.pure_ok] at hf; cases hf
      exact ⟨hb.1, warn_clean hw hb.2⟩
  (try simp only at h)
  rw [EvalM.bind_ok] at h
  obtain ⟨m2, st2, h2, h⟩ := h
  -- the tune loop: tuned values are the dictionary's
  have hinv2 : m2.clean = true ∧ st2.clean = true := by
    refine forIn_inv (P := fun (r : MindV) st2 => r.clean = true ∧ st2.clean = true) h2 hinv1 ?_
    intro kv _ b st3 r st4 hb hf
    obtain ⟨key, value⟩ := kv
    simp only at hf
    cases hsplit : splitDot key with
    | none => rw [hsplit] at hf; simp only at hf; no_throw hf
    | some ip =>
      obtain ⟨inst, param⟩ := ip
      rw [hsplit] at hf; simp only at hf
      rw [EvalM.pure_ok] at hf; cases hf
      refine ⟨?_, hb.2⟩
      have hb1 := hb.1
      simp only [MindV.clean, Bool.and_eq_true, List.all_eq_true] at hb1 ⊢
      refine ⟨hb1.1, ?_⟩
      intro kv hkv
      refine updateAssoc_all (fun ps : List (String × Value) => ∀ kv' ∈ ps, kv'.2.noMe = true) _ _ hb1.2 ?_ kv hkv
      intro kv' hkv'
      rw [List.mem_singleton] at hkv'
      subst hkv'
      intro kv'' hkv''
      refine updateAssoc_all (fun v : Value => v.noMe = true) _ _ ?_ ?_ kv'' hkv''
      · intro kv3 hkv3
        cases hfind : b.tune.find? (·.1 == inst) with
        | none => simp [hfind] at hkv3
        | some e =>
          simp only [hfind, Option.map_some, Option.getD_some] at hkv3
          exact hb1.2 e (List.mem_of_find?_eq_some hfind) kv3 hkv3
      · intro kv3 hkv3
        rw [List.mem_singleton] at hkv3; subst hkv3
        exact htune (key, value) ‹_›
  (try simp only at h)
  rw [EvalM.bind_ok] at h
  obtain ⟨m3, st3, h3, h⟩ := h
  -- the bind loop: binds only
  have hinv3 : m3.clean = true ∧ st3.clean = true := by
    refine forIn_inv (P := fun (r : MindV) st3 => r.clean = true ∧ st3.clean = true) h3 hinv2 ?_
    intro kv _ b st4 r st5 hb hf
    obtain ⟨key, provider⟩ := kv
    simp only at hf
    cases hsplit : splitDot key with
    | none => rw [hsplit] at hf; simp only at hf; no_throw hf
    | some ip =>
      obtain ⟨inst, iface⟩ := ip
      rw [hsplit] at hf
      rcases provider with _ | l | _ | _ | _ | _ | _ <;> (try simp only at hf) <;> (try no_throw hf)
      cases l <;> (try simp only at hf) <;> (try no_throw hf)
      rw [EvalM.pure_ok] at hf; cases hf
      refine ⟨?_, hb.2⟩
      simp only [MindV.clean] at hb ⊢; exact hb.1
  rw [EvalM.pure_ok] at h
  cases h
  exact hinv3

/-! ### The evaluator keeps every value and the state clean -/

theorem kwarg_clean {kwargs : List (String × Value)} (hk : ∀ kv ∈ kwargs, kv.2.clean = true) (k : String) {d : Value}
    (hd : d.clean = true) : ((kwarg kwargs k).getD d).clean = true := by
  unfold kwarg
  cases hf : kwargs.find? (·.1 == k) with
  | none => simpa using hd
  | some kv => simpa using hk kv (List.mem_of_find?_eq_some hf)

theorem EvalM.map_ok {α β : Type} {f : α → β} {x : EvalM α} {st : EvalState} {r : β × EvalState} :
    (f <$> x) st = .ok r ↔ ∃ a st1, x st = .ok (a, st1) ∧ r = (f a, st1) := by
  simp only [Functor.map, StateT.map]
  cases hx : x st with
  | error e => simp [Except.bind, Bind.bind]
  | ok p =>
    obtain ⟨a, st1⟩ := p
    simp only [Except.bind, Bind.bind, pure, Except.pure, Except.ok.injEq]
    exact ⟨fun h => ⟨a, st1, rfl, h.symm⟩, fun ⟨_, _, he, h⟩ => by cases he; exact h.symm⟩

theorem optionMapM_node {what : String} {o : Option Value} {st st' : EvalState} {r : Option Node}
    (h : o.mapM (expectNode what) st = .ok (r, st')) (hs : st.clean = true) : st' = st ∧ ∀ n ∈ r, n.clean = true := by
  cases o with
  | none => simp only [Option.mapM] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, fun n hn => by cases hn⟩
  | some v =>
    simp only [Option.mapM] at h
    rw [EvalM.map_ok] at h
    obtain ⟨n, st1, hn, h⟩ := h
    cases h
    obtain ⟨rfl, hc⟩ := expectNode_clean hn hs
    exact ⟨rfl, fun n' hn' => by cases hn'; exact hc⟩

theorem evalE_var_clean (fuel : Nat) (c : Ctx) (env : List (String × Value)) (x : String) (st : EvalState)
    (v : Value) (st' : EvalState) (henv : EnvClean env) (hs : st.clean = true)
    (h : evalE fuel c env (.var x) st = .ok (v, st')) : v.clean = true ∧ st'.clean = true := by
  simp only [evalE] at h
  cases hf : env.find? (·.1 == x) with
  | some kv =>
    rw [hf] at h; simp only at h
    rw [EvalM.pure_ok] at h; cases h
    exact ⟨henv kv (List.mem_of_find?_eq_some hf), hs⟩
  | none =>
    rw [hf] at h; simp only at h
    by_cases hd : (c.defs.any (·.name == x)) = true
    · simp only [hd, ↓reduceIte] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, hs⟩
    · simp only [hd, Bool.false_eq_true, ↓reduceIte] at h
      by_cases hg : (c.g.functor? x).isSome = true
      · simp only [hg, ↓reduceIte] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, hs⟩
      · simp only [hg, Bool.false_eq_true, ↓reduceIte] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, hs⟩

theorem EnvClean_append {env : List (String × Value)} {x : String} {v : Value} (henv : EnvClean env)
    (hv : v.clean = true) : EnvClean (env ++ [(x, v)]) := by
  intro kv hkv
  rcases List.mem_append.mp hkv with h | h
  · exact henv kv h
  · rw [List.mem_singleton] at h; subst h; exact hv

theorem eval_clean : ∀ fuel : Nat,
    (∀ (c : Ctx) (env : List (String × Value)) (e : Expr) (st : EvalState) (v : Value) (st' : EvalState),
      EnvClean env → st.clean = true → evalE fuel c env e st = .ok (v, st') → v.clean = true ∧ st'.clean = true) ∧
    (∀ (c : Ctx) (kind name : String) (args : List Value) (kwargs : List (String × Value)) (st : EvalState)
      (v : Value) (st' : EvalState), (∀ a ∈ args, a.clean = true) → (∀ kv ∈ kwargs, kv.2.clean = true) →
      st.clean = true → apply fuel c kind name args kwargs st = .ok (v, st') → v.clean = true ∧ st'.clean = true) ∧
    (∀ (c : Ctx) (d : Def) (args : List Value) (st : EvalState) (v : Value) (st' : EvalState),
      (∀ a ∈ args, a.clean = true) → st.clean = true → callDef fuel c d args st = .ok (v, st') →
      v.clean = true ∧ st'.clean = true) ∧
    (∀ (c : Ctx) (args : List Value) (st : EvalState) (v : Value) (st' : EvalState),
      (∀ a ∈ args, a.clean = true) → st.clean = true → operatorOf fuel c args st = .ok (v, st') →
      v.clean = true ∧ st'.clean = true) ∧
    (∀ (c : Ctx) (f : String) (args : List Value) (kwargs : List (String × Value)) (st : EvalState) (v : Value)
      (st' : EvalState), (∀ a ∈ args, a.clean = true) → (∀ kv ∈ kwargs, kv.2.clean = true) → st.clean = true →
      builtin fuel c f args kwargs st = .ok (v, st') → v.clean = true ∧ st'.clean = true) := by
  intro fuel
  induction fuel with
  | zero =>
    refine ⟨?_, ?_, ?_, ?_, ?_⟩
    · intro c env e st v st' henv hs h
      cases e with
      | lit l => simp only [evalE] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, hs⟩
      | var x => exact evalE_var_clean 0 c env x st v st' henv hs h
      | list items => simp only [evalE] at h; no_throw h
      | dict items => simp only [evalE] at h; no_throw h
      | call f args kwargs => simp only [evalE] at h; no_throw h
    · intro c kind name args kwargs st v st' _ _ _ h; simp only [apply] at h; no_throw h
    · intro c d args st v st' _ _ h; simp only [callDef] at h; no_throw h
    · intro c args st v st' _ _ h; simp only [operatorOf] at h; no_throw h
    · intro c f args kwargs st v st' _ _ _ h; simp only [builtin] at h; no_throw h
  | succ fuel ih =>
    obtain ⟨ihE, ihA, ihC, ihO, ihB⟩ := ih
    refine ⟨?_, ?_, ?_, ?_, ?_⟩
    -- evalE
    · intro c env e st v st' henv hs h
      cases e with
      | lit l => simp only [evalE] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, hs⟩
      | var x => exact evalE_var_clean _ c env x st v st' henv hs h
      | list items =>
        simp only [evalE] at h
        rw [EvalM.bind_ok] at h
        obtain ⟨out, st1, h1, h⟩ := h
        have hinv : (∀ x ∈ out, x.noMe = true) ∧ st1.clean = true := by
          refine forIn_inv (P := fun (out : List Value) st1 => (∀ x ∈ out, x.noMe = true) ∧ st1.clean = true) h1
            ⟨fun _ h => by simp at h, hs⟩ ?_
          intro a _ b st2 r st3 hb hf
          obtain ⟨splat, e⟩ := a
          simp only at hf
          rw [EvalM.bind_ok] at hf
          obtain ⟨w, st4, hw, hf⟩ := hf
          obtain ⟨hwc, hs4⟩ := ihE c env e st2 w st4 henv hb.2 hw
          by_cases hme : (w == Value.me) = true
          · simp only [hme, ↓reduceIte] at hf; no_throw hf
          · simp only [hme, Bool.false_eq_true, ↓reduceIte] at hf
            have hnm : w.isMe = false := by rw [beq_me] at hme; simpa using hme
            cases splat with
            | false =>
              simp only [Bool.false_eq_true, ↓reduceIte] at hf
              rw [EvalM.pure_ok] at hf; cases hf
              refine ⟨fun x hx => ?_, hs4⟩
              rcases List.mem_append.mp hx with hx | hx
              · exact hb.1 x hx
              · rw [List.mem_singleton] at hx; subst hx; exact noMe_of_clean_not_me hwc hnm
            | true =>
              simp only [↓reduceIte] at hf
              rcases w with _ | _ | _ | vs | _ | _ | _ <;> (try simp only at hf) <;> (try no_throw hf)
              rw [EvalM.pure_ok] at hf; cases hf
              refine ⟨fun x hx => ?_, hs4⟩
              rcases List.mem_append.mp hx with hx | hx
              · exact hb.1 x hx
              · exact (clean_list_iff vs).mp hwc x hx
        rw [EvalM.pure_ok] at h; cases h
        exact ⟨(clean_list_iff out).mpr hinv.1, hinv.2⟩
      | dict items =>
        simp only [evalE] at h
        rw [EvalM.bind_ok] at h
        obtain ⟨out, st1, h1, h⟩ := h
        have hinv : (∀ x ∈ out, x.2.noMe = true) ∧ st1.clean = true := by
          refine forIn_inv (P := fun (out : List (String × Value)) st1 => (∀ x ∈ out, x.2.noMe = true) ∧ st1.clean = true)
            h1 ⟨fun _ h => by simp at h, hs⟩ ?_
          intro a _ b st2 r st3 hb hf
          obtain ⟨k, e⟩ := a
          simp only at hf
          rw [EvalM.bind_ok] at hf
          obtain ⟨w, st4, hw, hf⟩ := hf
          obtain ⟨hwc, hs4⟩ := ihE c env e st2 w st4 henv hb.2 hw
          by_cases hme : (w == Value.me) = true
          · simp only [hme, ↓reduceIte] at hf; no_throw hf
          · simp only [hme, Bool.false_eq_true, ↓reduceIte] at hf
            have hnm : w.isMe = false := by rw [beq_me] at hme; simpa using hme
            rw [EvalM.pure_ok] at hf; cases hf
            refine ⟨fun x hx => ?_, hs4⟩
            rcases List.mem_append.mp hx with hx | hx
            · exact hb.1 x hx
            · rw [List.mem_singleton] at hx; subst hx; exact noMe_of_clean_not_me hwc hnm
        rw [EvalM.pure_ok] at h; cases h
        exact ⟨(clean_dict_iff out).mpr hinv.1, hinv.2⟩
      | call f args kwargs =>
        simp only [evalE] at h
        rw [EvalM.bind_ok] at h
        obtain ⟨vs, st1, h1, h⟩ := h
        obtain ⟨hvs, hs1⟩ := mapM_inv (Q := fun x : Value => x.clean = true) h1 hs
          (fun a _ st b st' hs' hb => ihE c env a st b st' henv hs' hb)
        rw [EvalM.bind_ok] at h
        obtain ⟨kvs, st2, h2, h⟩ := h
        obtain ⟨hkvs, hs2⟩ := mapM_inv (Q := fun kv : String × Value => kv.2.clean = true) h2 hs1
          (fun a _ st b st' hs' hb => by
            obtain ⟨k, e⟩ := a
            simp only at hb
            rw [EvalM.bind_ok] at hb
            obtain ⟨w, st3, hw, hb⟩ := hb
            rw [EvalM.pure_ok] at hb
            cases hb
            have := ihE c env e st w _ henv hs' hw
            exact ⟨this.1, this.2⟩)
        cases hf : env.find? (·.1 == f) with
        | some kv =>
          rw [hf] at h
          obtain ⟨k, w⟩ := kv
          rcases w with _ | _ | _ | _ | _ | ⟨kind, name⟩ | _ <;> (try simp only at h) <;> (try no_throw h)
          exact ihA c kind name vs kvs st2 v st' hvs hkvs hs2 h
        | none =>
          rw [hf] at h; simp only at h
          by_cases hd : (c.defs.any (·.name == f)) = true
          · simp only [hd, ↓reduceIte] at h; exact ihA c "def" f vs kvs st2 v st' hvs hkvs hs2 h
          · simp only [hd, Bool.false_eq_true, ↓reduceIte] at h
            by_cases hg : (c.g.functor? f).isSome = true
            · simp only [hg, ↓reduceIte] at h; exact ihA c "functor" f vs kvs st2 v st' hvs hkvs hs2 h
            · simp only [hg, Bool.false_eq_true, ↓reduceIte] at h; exact ihB c f vs kvs st2 v st' hvs hkvs hs2 h
    -- apply
    · intro c kind name args kwargs st v st' hargs hk hs h
      simp only [apply] at h
      by_cases hk1 : (kind == "def") = true
      · simp only [hk1, ↓reduceIte] at h
        by_cases hkw : (!kwargs.isEmpty) = true
        · simp only [hkw, ↓reduceIte] at h; no_throw h
        · simp only [hkw, Bool.false_eq_true, ↓reduceIte] at h
          cases hd : c.defs.find? (·.name == name) with
          | some d => rw [hd] at h; simp only at h; exact ihC c d args st v st' hargs hs h
          | none => rw [hd] at h; simp only at h; no_throw h
      · simp only [hk1, Bool.false_eq_true, ↓reduceIte] at h
        by_cases hk2 : (kind == "operator") = true
        · simp only [hk2, ↓reduceIte] at h; exact ihO c args st v st' hargs hs h
        · simp only [hk2, Bool.false_eq_true, ↓reduceIte] at h
          cases hg : c.g.functor? name with
          | none => rw [hg] at h; simp only at h; no_throw h
          | some ft => rw [hg] at h; simp only at h; exact applyCatalog_clean c ft args kwargs st st' v hs hk h
    -- callDef
    · intro c d args st v st' hargs hs h
      simp only [callDef] at h
      rw [EvalM.bind_ok] at h
      obtain ⟨env, st1, h1, h⟩ := h
      have hinv : EnvClean env ∧ st1.clean = true := by
        refine forIn_inv (P := fun (env : List (String × Value)) st1 => EnvClean env ∧ st1.clean = true) h1
          ⟨fun kv hkv => hargs kv.2 (List.of_mem_zip hkv).2, hs⟩ ?_
        intro a _ b st2 r st3 hb hf
        obtain ⟨x, e⟩ := a
        simp only at hf
        rw [EvalM.bind_ok] at hf
        obtain ⟨w, st4, hw, hf⟩ := hf
        obtain ⟨hwc, hs4⟩ := ihE c b e st2 w st4 hb.1 hb.2 hw
        rw [EvalM.pure_ok] at hf; cases hf
        exact ⟨EnvClean_append hb.1 hwc, hs4⟩
      exact ihE c env d.ret st1 v st' hinv.1 hinv.2 h
    -- operatorOf
    · intro c args st v st' hargs hs h
      simp only [operatorOf] at h
      rcases args with _ | ⟨a, _ | ⟨b, as⟩⟩
      · simp only at h; no_throw h
      · cases hop : c.operator with
        | none =>
          rw [hop] at h
          rcases a with _ | _ | _ | _ | _ | _ | _ <;> (try simp only at h) <;> (try no_throw h)
        | some op =>
          rw [hop] at h
          rcases a with _ | _ | _ | _ | _ | _ | _ <;> (try simp only at h) <;> (try no_throw h)
          cases hl : op.defs.getLast? with
          | none => rw [hl] at h; simp only at h; no_throw h
          | some d =>
            rw [hl] at h; simp only at h
            exact ihC _ d [.me] st v st' (fun a ha => by rw [List.mem_singleton] at ha; subst ha; rfl) hs h
      · simp only at h; no_throw h
    -- builtin
    · intro c f args kwargs st v st' hargs hk hs h
      simp only [builtin] at h
      by_cases hf1 : (f == "blob") = true
      · simp only [hf1, ↓reduceIte] at h
        rcases args with _ | ⟨a, _ | ⟨b, as⟩⟩ <;> (try simp only at h) <;> (try no_throw h)
        rcases a with _ | l | _ | _ | _ | _ | _ <;> (try simp only at h) <;> (try no_throw h)
        cases l with
        | str ref =>
          simp only at h
          by_cases hr : isBlobRef ref = true
          · simp only [hr, ↓reduceIte] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, hs⟩
          · simp only [hr, Bool.false_eq_true, ↓reduceIte] at h; no_throw h
        | int _ => simp only at h; no_throw h
        | bool _ => simp only at h; no_throw h
        | none => simp only at h; no_throw h
      · simp only [hf1, Bool.false_eq_true, ↓reduceIte] at h
        by_cases hf2 : (f == "operator") = true
        · simp only [hf2, ↓reduceIte] at h; exact ihO c args st v st' hargs hs h
        · simp only [hf2, Bool.false_eq_true, ↓reduceIte] at h
          by_cases hf3 : (f == "compose") = true
          · simp only [hf3, ↓reduceIte] at h
            rw [EvalM.bind_ok] at h; obtain ⟨envs, st1, h1, h⟩ := h
            obtain ⟨hs1, henvs⟩ := expectNodes_clean h1 hs
            rw [EvalM.bind_ok] at h; obtain ⟨org, st2, h2, h⟩ := h
            obtain ⟨rfl, horg⟩ := expectNode_clean h2 hs1
            rw [EvalM.bind_ok] at h; obtain ⟨har, st3, h3, h⟩ := h
            obtain ⟨rfl, hhar⟩ := expectNode_clean h3 hs1
            rw [EvalM.bind_ok] at h; obtain ⟨llmd, st4, h4, h⟩ := h
            obtain ⟨rfl, -⟩ := expectDict_clean h4 (kwarg_clean hk "llm" rfl)
            rw [EvalM.bind_ok] at h; obtain ⟨llm, st5, h5, h⟩ := h
            obtain ⟨hllm, hs5⟩ := mapM_inv (Q := fun kv : String × Node => kv.2.clean = true) h5 hs1
              (fun a _ st b st' hs' hb => by
                obtain ⟨r, w⟩ := a
                simp only at hb
                rw [EvalM.bind_ok] at hb
                obtain ⟨n, st6, hn, hb⟩ := hb
                rw [EvalM.pure_ok] at hb; cases hb
                obtain ⟨rfl, hc⟩ := expectNode_clean hn hs'
                exact ⟨hc, hs'⟩)
            rw [EvalM.bind_ok] at h; obtain ⟨params, st6, h6, h⟩ := h
            obtain ⟨rfl, hparams⟩ := expectDict_clean h6 (kwarg_clean hk "params" rfl)
            refine newMind_clean h hs5 ?_
            simp only [MindV.clean, Bool.and_eq_true, List.all_eq_true]
            exact ⟨⟨⟨⟨⟨henvs, horg⟩, hhar⟩, hllm⟩, hparams⟩, fun _ h => by simp at h⟩
          · simp only [hf3, Bool.false_eq_true, ↓reduceIte] at h
            by_cases hf4 : (f == "extend") = true
            · simp only [hf4, ↓reduceIte] at h
              rcases args with _ | ⟨a, _ | ⟨b, as⟩⟩ <;> (try simp only at h) <;> (try no_throw h)
              rcases a with _ | _ | _ | _ | _ | _ | id <;> (try simp only at h) <;> (try no_throw h)
              rw [EvalM.bind_ok] at h; obtain ⟨base, st1, h1, h⟩ := h
              obtain ⟨rfl, hbase⟩ := getMind_clean h1 hs
              rw [EvalM.bind_ok] at h; obtain ⟨remove, st2, h2, h⟩ := h
              obtain rfl := expectStrs_state h2
              rw [EvalM.bind_ok] at h; obtain ⟨add, st3, h3, h⟩ := h
              obtain ⟨hs3, hadd⟩ := expectNodes_clean h3 hs
              rw [EvalM.bind_ok] at h; obtain ⟨tune, st4, h4, h⟩ := h
              obtain ⟨rfl, htune⟩ := expectDict_clean h4 (kwarg_clean hk "tune" rfl)
              rw [EvalM.bind_ok] at h; obtain ⟨bind, st5, h5, h⟩ := h
              obtain ⟨rfl, -⟩ := expectDict_clean h5 (kwarg_clean hk "bind" rfl)
              rw [EvalM.bind_ok] at h; obtain ⟨org, st6, h6, h⟩ := h
              obtain ⟨rfl, horg⟩ := optionMapM_node h6 hs3
              rw [EvalM.bind_ok] at h; obtain ⟨har, st7, h7, h⟩ := h
              obtain ⟨rfl, hhar⟩ := optionMapM_node h7 hs3
              rw [EvalM.bind_ok] at h; obtain ⟨llmd, st8, h8, h⟩ := h
              obtain ⟨rfl, -⟩ := expectDict_clean h8 (kwarg_clean hk "llm" rfl)
              rw [EvalM.bind_ok] at h; obtain ⟨llm, st9, h9, h⟩ := h
              obtain ⟨hllm, hs9⟩ := mapM_inv (Q := fun kv : String × Node => kv.2.clean = true) h9 hs3
                (fun a _ st b st' hs' hb => by
                  obtain ⟨r, w⟩ := a
                  simp only at hb
                  rw [EvalM.bind_ok] at hb
                  obtain ⟨n, st10, hn, hb⟩ := hb
                  rw [EvalM.pure_ok] at hb; cases hb
                  obtain ⟨rfl, hc⟩ := expectNode_clean hn hs'
                  exact ⟨hc, hs'⟩)
              rw [EvalM.bind_ok] at h; obtain ⟨params, st10, h10, h⟩ := h
              obtain ⟨rfl, hparams⟩ := expectDict_clean h10 (kwarg_clean hk "params" rfl)
              rw [EvalM.bind_ok] at h; obtain ⟨m, st11, h11, h⟩ := h
              obtain ⟨hm, hs11⟩ := extendM_clean base remove add tune bind org har llm params _ _ m hbase hadd htune
                horg hhar hllm hparams hs9 h11
              exact newMind_clean h hs11 hm
            · simp only [hf4, Bool.false_eq_true, ↓reduceIte] at h; no_throw h

/-! ### From the mind structure to the plan: no `me` in any parameter -/

theorem visitNodes_clean : ∀ (fuel : Nat) (seen : List Nat) (order : List Node) (n : Node) (st st' : EvalState)
    (r : List Nat × List Node), st.clean = true → (∀ x ∈ order, x.clean = true) → n.clean = true →
    visitNodes fuel seen order n st = .ok (r, st') → st' = st ∧ ∀ x ∈ r.2, x.clean = true := by
  intro fuel
  induction fuel with
  | zero => intro seen order n st st' r _ _ _ h; simp only [visitNodes] at h; no_throw h
  | succ fuel ih =>
    intro seen order n st st' r hs horder hn h
    simp only [visitNodes] at h
    by_cases hseen : seen.contains n.id = true
    · simp only [hseen, ↓reduceIte] at h; rw [EvalM.pure_ok] at h; cases h; exact ⟨rfl, horder⟩
    · simp only [hseen, Bool.false_eq_true, ↓reduceIte] at h
      rw [EvalM.bind_ok] at h
      obtain ⟨⟨seen1, order1⟩, st1, h1, h⟩ := h
      have hinv : st1 = st ∧ ∀ x ∈ order1, x.clean = true := by
        refine forIn_inv (P := fun (r : List Nat × List Node) st1 => st1 = st ∧ ∀ x ∈ r.2, x.clean = true) h1
          ⟨rfl, horder⟩ ?_
        intro a _ b st2 r st3 hb hf
        obtain ⟨hst2, hb2⟩ := hb
        subst st2
        obtain ⟨i, d⟩ := a
        simp only at hf
        cases d with
        | me => simp only at hf; rw [EvalM.pure_ok] at hf; cases hf; exact ⟨rfl, hb2⟩
        | node id =>
          simp only at hf
          rw [EvalM.bind_ok] at hf
          obtain ⟨dn, st4, hdn, hf⟩ := hf
          obtain ⟨hst4, hdc⟩ := getNode_clean hdn hs
          subst st4
          rw [EvalM.bind_ok] at hf
          obtain ⟨⟨seen2, order2⟩, st5, hv, hf⟩ := hf
          obtain ⟨hst5, hclean⟩ := ih _ _ _ _ _ _ hs hb2 hdc hv
          subst st5
          rw [EvalM.pure_ok] at hf; cases hf
          exact ⟨rfl, hclean⟩
      obtain ⟨hst1, hclean⟩ := hinv
      subst st1
      simp only at h
      rw [EvalM.pure_ok] at h; cases h
      refine ⟨rfl, fun x hx => ?_⟩
      rcases List.mem_append.mp hx with hx | hx
      · exact hclean x hx
      · rw [List.mem_singleton] at hx; subst hx; exact hn

theorem collectOrder_clean (m : MindV) (st st' : EvalState) (order : List Node) (hm : m.clean = true)
    (hs : st.clean = true) (h : collectOrder m st = .ok (order, st')) : st' = st ∧ ∀ x ∈ order, x.clean = true := by
  simp only [MindV.clean, Bool.and_eq_true, List.all_eq_true] at hm
  obtain ⟨⟨⟨⟨⟨henvs, horg⟩, hhar⟩, hllm⟩, -⟩, -⟩ := hm
  unfold collectOrder at h
  rw [EvalM.bind_ok] at h
  obtain ⟨⟨seen1, order1⟩, st1, h1, h⟩ := h
  have hinv1 : st1 = st ∧ ∀ x ∈ order1, x.clean = true := by
    refine forIn_inv (P := fun (r : List Nat × List Node) st1 => st1 = st ∧ ∀ x ∈ r.2, x.clean = true) h1
      ⟨rfl, fun _ h => by simp at h⟩ ?_
    intro n hn b st2 r st3 hb hf
    obtain ⟨hst2, hb2⟩ := hb
    subst st2
    simp only at hf
    rw [EvalM.bind_ok] at hf
    obtain ⟨⟨seen2, order2⟩, st4, hv, hf⟩ := hf
    have hnc : n.clean = true := by
      rcases List.mem_append.mp hn with hn | hn
      · exact henvs n hn
      · simp only [List.mem_cons, List.not_mem_nil, or_false] at hn
        rcases hn with rfl | rfl
        · exact horg
        · exact hhar
    obtain ⟨hst4, hclean⟩ := visitNodes_clean _ _ _ _ _ _ _ hs hb2 hnc hv
    subst st4
    rw [EvalM.pure_ok] at hf; cases hf
    exact ⟨rfl, hclean⟩
  obtain ⟨hst1, hclean1⟩ := hinv1
  subst st1
  simp only at h
  rw [EvalM.bind_ok] at h
  obtain ⟨⟨seen2, order2⟩, st2, h2, h⟩ := h
  have hinv2 : st2 = st ∧ ∀ x ∈ order2, x.clean = true := by
    refine forIn_inv (P := fun (r : List Nat × List Node) st2 => st2 = st ∧ ∀ x ∈ r.2, x.clean = true) h2
      ⟨rfl, hclean1⟩ ?_
    intro n hn b st3 r st4 hb hf
    obtain ⟨hst3, hb2⟩ := hb
    subst st3
    (try simp only at hf)
    rw [EvalM.bind_ok] at hf
    obtain ⟨⟨seen3, order3⟩, st5, hv, hf⟩ := hf
    have hnc : n.clean = true := by
      obtain ⟨r, hr, hfind⟩ := List.mem_filterMap.mp hn
      cases hf' : m.llm.find? (·.1 == r) with
      | none => rw [hf'] at hfind; cases hfind
      | some kv =>
        rw [hf'] at hfind
        simp only [Option.map_some, Option.some.injEq] at hfind
        subst hfind
        exact hllm kv (List.mem_of_find?_eq_some hf')
    obtain ⟨hst5, hclean⟩ := visitNodes_clean _ _ _ _ _ _ _ hs hb2 hnc hv
    subst st5
    rw [EvalM.pure_ok] at hf; cases hf
    exact ⟨rfl, hclean⟩
  obtain ⟨hst2, hclean2⟩ := hinv2
  subst st2
  simp only at h
  rw [EvalM.pure_ok] at h; cases h
  exact ⟨rfl, hclean2⟩

/-- `foldlM` over `Except`: an invariant every step keeps, for the elements of the list. -/
theorem foldlM_ok_inv_mem {ε α σ : Type} {step : σ → α → Except ε σ} {P : σ → Prop} :
    ∀ (l : List α), (∀ a, ∀ d ∈ l, ∀ r, P a → step a d = .ok r → P r) →
      ∀ (acc r : σ), P acc → l.foldlM step acc = .ok r → P r := by
  intro l
  induction l with
  | nil => intro _ acc r h hr; rw [List.foldlM_nil, Except.pure_eq_ok] at hr; exact hr ▸ h
  | cons d l ih =>
    intro hstep acc r h hr
    rw [List.foldlM_cons, Except.bind_eq_ok] at hr
    obtain ⟨a1, h1, h2⟩ := hr
    exact ih (fun a d hd r ha hr => hstep a d (List.mem_cons_of_mem _ hd) r ha hr) a1 r
      (hstep acc d List.mem_cons_self a1 h h1) h2

theorem collectByName_sub (names : List (Nat × String)) (order : List Node) (byName : List (String × Node))
    (h : collectByName names order = .ok byName) : ∀ x ∈ byName, x.2 ∈ order := by
  unfold collectByName at h
  refine foldlM_ok_inv_mem (P := fun (acc : List (String × Node)) => ∀ x ∈ acc, x.2 ∈ order) order ?_ [] byName
    (fun _ h => by simp at h) h
  intro a n hn r ha hr
  simp only at hr
  split at hr
  · split at hr
    · split at hr
      · rw [Except.pure_eq_ok] at hr; subst hr; exact ha
      · cases hr
    · rw [Except.pure_eq_ok] at hr; subst hr; exact ha
  · rw [Except.pure_eq_ok] at hr; subst hr
    intro x hx
    rcases List.mem_append.mp hx with hx | hx
    · exact ha x hx
    · rw [List.mem_singleton] at hx; subst hx; exact hn

/-- `applyBind` keeps every member's parameters. -/
theorem applyBind_args (members : List PMember) (inst iface provider : String) (ms : List PMember) (w : Option String)
    (h : applyBind members inst iface provider = .ok (ms, w)) :
    ∀ mem' ∈ ms, ∃ mem ∈ members, mem'.args = mem.args := by
  unfold applyBind at h
  split at h
  · rw [Except.pure_eq_ok] at h; cases h
    exact fun mem' hm => ⟨mem', hm, rfl⟩
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨ms', hms, h⟩ := h
  rw [Except.pure_eq_ok] at h
  cases h
  intro mem' hm'
  obtain ⟨mem, hmem, hf⟩ := mapM_ok_forall _ _ hms mem' hm'
  refine ⟨mem, hmem, ?_⟩
  simp only at hf
  split at hf
  · rw [Except.pure_eq_ok] at hf; cases hf; rfl
  · split at hf
    · split at hf
      · cases hf
      · rw [Except.pure_eq_ok] at hf; cases hf; rfl
    · rw [Except.pure_eq_ok] at hf; cases hf; rfl

/-- The parameters of every member and route of a plan: nothing is `me`, nothing holds `me`. -/
def Plan.noMe (plan : Plan) : Prop :=
  (∀ mem ∈ plan.members, ∀ kv ∈ mem.args, kv.2.noMe = true) ∧ ∀ kv ∈ plan.params, kv.2.noMe = true

theorem finishPlan_noMe (m : MindV) (order : List Node) (plan : Plan) (ws : List String) (hm : m.clean = true)
    (horder : ∀ x ∈ order, x.clean = true) (h : finishPlan m order = .ok (plan, ws)) : plan.noMe := by
  simp only [MindV.clean, Bool.and_eq_true, List.all_eq_true] at hm
  obtain ⟨⟨-, hparams⟩, htune⟩ := hm
  unfold finishPlan at h
  (try simp only at h)
  split at h
  · cases h
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨byName, hby, h⟩ := h
  have hsub := collectByName_sub _ _ _ hby
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨u, -, h⟩ := h
  cases u
  split at h
  · cases h
  rw [Except.bind_eq_ok] at h
  obtain ⟨⟨members, warnings⟩, hfold, h⟩ := h
  rw [Except.pure_eq_ok] at h
  cases h
  refine ⟨?_, fun kv hkv => hparams kv (sortByKey_mem _ _ hkv)⟩
  have hinv := foldlM_ok_inv (P := fun (acc : List PMember × List String) =>
      ∀ mem ∈ acc.1, ∀ kv ∈ mem.args, kv.2.noMe = true)
    (fun acc d r hacc hr => by
      obtain ⟨⟨inst, iface⟩, provider⟩ := d
      obtain ⟨ms0, ws0⟩ := acc
      simp only at hr
      rw [Except.bind_eq_ok] at hr
      obtain ⟨⟨ms1, w1⟩, hb, hr⟩ := hr
      rw [Except.pure_eq_ok] at hr
      cases hr
      intro mem' hm' kv hkv
      obtain ⟨mem, hmem, hargs⟩ := applyBind_args ms0 inst iface provider ms1 w1 hb mem' hm'
      exact hacc mem hmem kv (hargs ▸ hkv)) _ _ _ ?_ hfold
  · exact hinv
  · intro mem hmem kv hkv
    obtain ⟨⟨name, n⟩, hn, rfl⟩ := List.mem_map.mp hmem
    have hn' : n ∈ order := hsub (name, n) (sortByKey_mem _ _ hn)
    have hnc := horder n hn'
    simp only [Node.clean, List.all_eq_true] at hnc
    simp only [memberOf] at hkv
    refine updateAssoc_all (fun v : Value => v.noMe = true) _ _ hnc ?_ kv (sortByKey_mem _ _ hkv)
    intro kv' hkv'
    cases hfind : m.tune.find? (·.1 == name) with
    | none => simp [hfind] at hkv'
    | some e =>
      simp only [hfind, Option.map_some, Option.getD_some] at hkv'
      exact htune e (List.mem_of_find?_eq_some hfind) kv' hkv'

theorem buildPlan_noMe (m : MindV) (st st' : EvalState) (plan : Plan) (hm : m.clean = true) (hs : st.clean = true)
    (h : buildPlan m st = .ok (plan, st')) : plan.noMe := by
  unfold buildPlan at h
  rw [EvalM.bind_ok] at h
  obtain ⟨_, st1, h0, h⟩ := h
  have hst1 : st1 = st := by
    refine forIn_inv (P := fun (_ : Unit) st1 => st1 = st) h0 rfl ?_
    intro a _ b st2 r st3 hb hf
    (try simp only at hf)
    by_cases hr : (!m.llm.any (·.1 == a)) = true
    · simp only [hr, ↓reduceIte] at hf; no_throw hf
    · simp only [hr, Bool.false_eq_true, ↓reduceIte] at hf; rw [EvalM.pure_ok] at hf; cases hf; exact hb
  subst hst1
  rw [EvalM.bind_ok] at h
  obtain ⟨order, st2, h1, h⟩ := h
  obtain ⟨rfl, horder⟩ := collectOrder_clean m _ _ order hm hs h1
  rw [EvalM.bind_ok] at h
  obtain ⟨⟨plan', ws⟩, st3, hf, h⟩ := h
  rw [liftE_ok] at hf
  obtain ⟨a, hfin, ha⟩ := hf
  obtain ⟨ha1, rfl⟩ := Prod.mk.inj ha
  subst ha1
  simp only at h
  rw [EvalM.bind_ok] at h
  obtain ⟨_, _, -, h⟩ := h
  rw [EvalM.pure_ok] at h
  cases h
  exact finishPlan_noMe m order plan ws hm horder hfin

theorem evalProgram_buildPlan_clean (fuel : Nat) (g : Globals) (op : Option Program) (p : Program) (plan : Plan)
    (h : evalProgram fuel g op p = .ok plan) :
    ∃ m st st', m.clean = true ∧ st.clean = true ∧ buildPlan m st = .ok (plan, st') := by
  unfold evalProgram at h
  simp only [StateT.run', Functor.map] at h
  rw [Except.map_eq_ok] at h
  obtain ⟨⟨plan', st'⟩, h, rfl⟩ := h
  simp only at h ⊢
  cases hd : p.defs.getLast? with
  | none => rw [hd] at h; exact absurd h (EvalM.throw_ne_ok _ _ _)
  | some d =>
    rw [hd] at h
    rw [EvalM.bind_ok] at h
    obtain ⟨v, st1, hc, h⟩ := h
    have hs1 := ((eval_clean fuel).2.2.1 _ d [.me] {} v st1
      (fun a ha => by rw [List.mem_singleton] at ha; subst ha; rfl) rfl hc).2
    cases v <;> simp only at h <;> (try exact absurd h (EvalM.throw_ne_ok _ _ _))
    rw [EvalM.bind_ok] at h
    obtain ⟨mv, st2, hg, h⟩ := h
    obtain ⟨hst2, hmv⟩ := getMind_clean hg hs1
    subst st2
    exact ⟨mv, st1, st', hmv, hs1, h⟩

/-- **The `Self` discipline** ([D-5]): in the plan of any design that evaluates, no parameter of any member and
no route parameter is `me` or holds `me` inside a list or a dictionary. `me` is only ever passed on — to the
members bound to it (`me_bound_to_kernel`). -/
theorem plan_no_me (g : Globals) (op : Option Program) (p : Program) (plan : Plan) (h : design g op p = .ok plan) :
    (∀ mem ∈ plan.members, ∀ kv ∈ mem.args, kv.2.noMe = true) ∧ ∀ kv ∈ plan.params, kv.2.noMe = true := by
  unfold design at h
  rw [Except.bind_eq_ok] at h
  obtain ⟨-, -, h⟩ := h
  obtain ⟨m, st, st', hm, hs, hb⟩ := evalProgram_buildPlan_clean _ _ _ _ _ h
  exact buildPlan_noMe m st st' plan hm hs hb

end Mindform.Definition
