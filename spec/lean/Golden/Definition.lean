import Mindform.Definition
import Golden.Json

/-!
# Golden.Definition — the definition-language golden set ([D-2], [D-4], [D-9])

Programs stated as Lean syntax trees, printed as Python source (the canonical form
`ast.unparse` gives) and evaluated by `Mindform.Definition.design` under the catalog of
Sora's house plus a few functors. Python replays every case through
`mindform.definition` (parse, check, evaluate) and must produce the same plan — or refuse
when Lean refuses.

File shape (`definition_golden.json`):

    { "catalog": [{id, kind, requires, provides, params}], "kernel": [{name, version}],
      "operator": "<source>",
      "cases": [{"name", "source", "expected": {"plan": {...}} | {"error": true}}] }
-/

namespace Golden.DefinitionCases

open Mindform Mindform.Definition

/-- Sora's house plus the functors the examples of R2 use (`Mindform.Definition.houseCatalog`). -/
def catalog : Catalog := houseCatalog
def params : List (String × List (String × Scalar)) := houseParams
def globals : Globals := houseGlobals

/-! ### Syntax helpers -/

def v (x : String) : Expr := .var x
def str (s : String) : Expr := .lit (.str s)
def int (n : Int) : Expr := .lit (.int n)
def c (f : String) (args : List Expr := []) (kwargs : List (String × Expr) := []) : Expr := .call f args kwargs
def lst (items : List Expr) : Expr := .list (items.map (false, ·))
def dict (items : List (String × Expr)) : Expr := .dict items
def ty (iface : String) : Ty := .mod [⟨iface, 1⟩]
def Env : Ty := ty "env"
def Identity : Ty := ty "identity"

def mindDef (lets : List (String × Expr)) (ret : Expr) : Def :=
  { name := ENTRY, params := [⟨"me", .self⟩], result := .mind, lets, ret }

def program (defs : List Def) : Program := ⟨defs⟩

def H : String := "sha256:" ++ String.ofList (List.replicate 64 'a')

def extendOp (kwargs : List (String × Expr)) : Program := program [mindDef [] (c "extend" [c "operator" [v "me"]] kwargs)]

/-- The cases: name and program. -/
def cases : List (String × Program) :=
  [ ("v0_operator", v0)
  , ("extend_add_remove_tune_params", extendOp
      [ ("add", lst [c "library"]), ("remove", lst [str "social"]), ("tune", dict [("time.active_every", int 2)])
      , ("params", dict [("interactive", dict [("effort", str "low")])]) ])
  , ("extend_organizer_policy_blob", extendOp
      [("organizer", c "organizer" [] [("policy", c "blob" [str H])])])
  , ("extend_readd_enabled_env_is_one_member", extendOp [("add", lst [c "social"])])
  , ("extend_bind_reaches_operator_instances", extendOp
      [("add", lst [c "identity" [] [("name", str "id2")]]), ("bind", dict [("social.identity", str "id2")])])
  , ("extend_tune_unknown_instance_is_ignored", extendOp [("tune", dict [("gizmo.x", int 1)])])
  , ("extend_twice_through_def", program
      [ { name := "add_library", params := [⟨"m", .mind⟩], result := .mind, lets := []
        , ret := c "extend" [v "m"] [("add", lst [c "library"]), ("tune", dict [("time.active_every", int 2)])] }
      , mindDef [] (c "add_library" [c "operator" [v "me"]]) ])
  , ("compose_shared_identity_and_higher_order", program
      [ { name := "with_id", params := [⟨"f", .fn (.cons Identity false .nil) Env⟩, ⟨"idn", Identity⟩]
        , result := .list Env, lets := [], ret := lst [c "social" [v "idn"], c "f" [v "idn"]] }
      , mindDef [("idn", c "identity")]
          (c "compose" [] [ ("envs", .list [ (false, c "time" [] [("heartbeat_seconds", int 600)]), (false, c "user")
                                           , (false, c "self"), (false, c "library"), (false, v "idn")
                                           , (true, c "with_id" [v "xirang", v "idn"]), (false, c "design" [v "me"]) ])
                          , ("organizer", c "organizer" [] [("policy", c "blob" [str H])]), ("harness", c "harness")
                          , ("llm", dict [ ("interactive", c "anthropic" [] [("model", str "claude-sonnet-5-5")])
                                         , ("background", c "anthropic" [] [("model", str "claude-haiku-5-5")]) ]) ]) ])
  , ("compose_bind_by_interface_name_and_renamed", program [mindDef [("idn", c "identity")]
      (c "compose" [] [ ("envs", lst [ c "time", c "user", c "self", v "idn", c "social" [] [("identity", v "idn")]
                                     , c "social" [] [("name", str "social_b")], c "design" [v "me"] ])
                      , ("organizer", c "organizer"), ("harness", c "harness")
                      , ("llm", dict [("interactive", c "deepseek"), ("background", c "deepseek")]) ])])
  , ("compose_local_functor_value_with_name", program
      [ { name := "mk", params := [⟨"f", .fn .nil Env⟩], result := Env, lets := [], ret := c "f" [] [("name", str "lib2")] }
      , mindDef [("d", c "deepseek")]
          (c "compose" [] [ ("envs", lst [c "time", c "user", c "self", c "mk" [v "library"], c "design" [v "me"]])
                          , ("organizer", c "organizer"), ("harness", c "harness")
                          , ("llm", dict [("interactive", v "d"), ("background", v "d")]) ]) ])
  , ("compose_without_design_is_trivial_fixed_point", program [mindDef [("d", c "deepseek")]
      (c "compose" [] [ ("envs", lst [c "time", c "user", c "self"]), ("organizer", c "organizer"), ("harness", c "harness")
                      , ("llm", dict [("interactive", v "d"), ("background", v "d"), ("night", c "anthropic" [] [("model", str "x")])]) ])])
  -- refused by the check or the evaluation
  , ("error_remove_still_needed", program [mindDef []
      (c "extend" [c "extend" [c "operator" [v "me"]] [("add", lst [c "xirang" [c "identity" [] [("name", str "i2")]]])]]
        [("remove", lst [str "i2"])])])
  , ("error_two_design_me", extendOp [("add", lst [c "design" [v "me"] [("name", str "d2")]])])
  , ("error_extend_me", program [mindDef [] (c "extend" [v "me"] [("add", lst [c "library"])])])
  , ("error_type_of_argument", program [mindDef []
      (c "extend" [c "operator" [v "me"]] [("add", lst [c "social" [str "x"]])])])
  , ("error_unknown_name", program [mindDef [] (c "extend" [c "operator" [v "me"]] [("add", lst [c "nothing"])])])
  , ("error_me_in_list", program [mindDef [] (c "extend" [c "operator" [v "me"]] [("add", lst [v "me"])])])
  , ("error_reserved_instance_name", extendOp [("add", lst [c "library" [] [("name", str "codec")]])])
  , ("error_bind_unknown_provider", extendOp [("bind", dict [("social.identity", str "nobody")])])
  , ("error_def_returns_self", program
      [ { name := "f", params := [⟨"x", .self⟩], result := .self, lets := [], ret := v "x" }
      , mindDef [] (c "operator" [c "f" [v "me"]]) ])
  , ("error_unknown_parameter", extendOp [("add", lst [c "library" [] [("speed", int 3)]])])
  , ("error_missing_me_argument", extendOp [("add", lst [c "design" [] [("name", str "d2")]])])
  , ("error_mind_param_not_me", program [mindDef [("m", c "operator" [v "me"])] (c "extend" [v "m"] [("add", lst [c "design" [v "m"]])])])
  , ("error_duplicate_names_in_compose", program [mindDef [("d", c "deepseek")]
      (c "compose" [] [ ("envs", lst [c "time", c "library", c "library"]), ("organizer", c "organizer"), ("harness", c "harness")
                      , ("llm", dict [("interactive", v "d"), ("background", v "d")]) ])])
  , ("error_missing_route", program [mindDef []
      (c "compose" [] [ ("envs", lst [c "time"]), ("organizer", c "organizer"), ("harness", c "harness")
                      , ("llm", dict [("interactive", c "deepseek")]) ])])
  ]

/-! ### Printing as Python source (the canonical form) -/

def pyStr (s : String) : String :=
  "'" ++ String.join (s.toList.map fun ch => if ch == '\'' then "\\'" else if ch == '\\' then "\\\\" else String.singleton ch) ++ "'"

def pyLit : Lit → String
  | .str s => pyStr s
  | .int n => toString n
  | .bool b => if b then "True" else "False"
  | .none => "None"

partial def pyExpr : Expr → String
  | .var x => x
  | .lit l => pyLit l
  | .call f args kwargs =>
    f ++ "(" ++ ", ".intercalate (args.map pyExpr ++ kwargs.map fun (k, e) => k ++ "=" ++ pyExpr e) ++ ")"
  | .list items => "[" ++ ", ".intercalate (items.map fun (splat, e) => (if splat then "*" else "") ++ pyExpr e) ++ "]"
  | .dict items => "{" ++ ", ".intercalate (items.map fun (k, e) => pyStr k ++ ": " ++ pyExpr e) ++ "}"

partial def pyTy : Ty → String
  | .mod [] => "Module"
  | .mod is =>
    let names := is.map fun i => typeName i.name
    -- Python shows `Identity & Env`: `Env` last
    let names := (names.filter (· != "Env")).mergeSort (· ≤ ·) ++ names.filter (· == "Env")
    " & ".intercalate names
  | .list t => "list[" ++ pyTy t ++ "]"
  | .dict t => "dict[str, " ++ pyTy t ++ "]"
  | .fn ps r => "Fn[[" ++ ", ".intercalate (ps.toList.map fun (t, _) => pyTy t) ++ "], " ++ pyTy r ++ "]"
  | .mind => "Mind"
  | .self => "Self"
  | .scalar s => s.name
  | .data => "data"
  | .never => "never"

def pyDef (d : Def) : String :=
  "def " ++ d.name ++ "(" ++ ", ".intercalate (d.params.map fun p => p.name ++ ": " ++ pyTy p.ty) ++ ") -> " ++ pyTy d.result ++ ":\n"
    ++ String.join (d.lets.map fun (x, e) => "    " ++ x ++ " = " ++ pyExpr e ++ "\n")
    ++ "    return " ++ pyExpr d.ret

def pyProgram (p : Program) : String := "\n\n".intercalate (p.defs.map pyDef)

/-! ### JSON -/

partial def valueJson : Value → Json
  | .lit (.str s) => .str s
  | .lit (.int n) => .num n
  | .lit (.bool b) => .bool b
  | .lit .none => .null
  | .list vs => .arr (vs.map valueJson)
  | .dict kvs => .obj (kvs.map fun (k, v) => (k, valueJson v))
  | .me => .str "me"
  | .node id => .str s!"<node {id}>"
  | .fn k n => .str s!"<{k} {n}>"
  | .mind id => .str s!"<mind {id}>"

def planJson (p : Definition.Plan) : Json :=
  .obj [ ("members", .obj (p.members.map fun m => (m.name, .obj
            [ ("functor", .str m.functor), ("args", .obj (m.args.map fun (k, v) => (k, valueJson v)))
            , ("binds", .obj (m.binds.map fun (i, pr) => (i, .str pr))) ])))
       , ("routes", .obj (p.routes.map fun (r, n) => (r, .str n)))
       , ("params", .obj (p.params.map fun (k, v) => (k, valueJson v))) ]

def expectedJson (p : Program) : Json :=
  match design globals (some Mindform.Definition.operatorProgram) p with
  | .ok plan => .obj [("plan", planJson plan)]
  | .error e => .obj [("error", .bool true), ("message", .str e)]

def rowJson (id : String) (t : Mindform.FunctorType) : Json :=
  .obj [ ("id", .str id), ("kind", .str t.kind.name)
       , ("requires", .arr (t.requires.map fun r => .obj
           [("name", .str r.iface.name), ("version", .num r.iface.version), ("optional", .bool r.optional), ("many", .bool r.many)]))
       , ("provides", .arr (t.provides.map fun i => .obj [("name", .str i.name), ("version", .num i.version)]))
       , ("params", .obj ((((params.find? (·.1 == id)).map (·.2)).getD []).map fun (k, sc) => (k, .str sc.name))) ]

def json : Json :=
  .obj [ ("catalog", .arr ((catalog.functors.filter fun (_, t) => t.kind != .kernel).map fun (id, t) => rowJson id t))
       , ("kernel", .arr (kernelIfaces.map fun i => .obj [("name", .str i.name), ("version", .num i.version)]))
       , ("operator", .str (pyProgram Mindform.Definition.operatorProgram))
       , ("cases", .arr (cases.map fun (name, p) => .obj
           [("name", .str name), ("source", .str (pyProgram p)), ("expected", expectedJson p)])) ]

end Golden.DefinitionCases

namespace Golden

/-- `definition_golden.json`: the definition-language golden set. -/
def exportDefinition (dir : System.FilePath) : IO Unit :=
  writeJson (dir / "definition_golden.json") DefinitionCases.json

end Golden
