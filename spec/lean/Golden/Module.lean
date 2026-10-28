import Mindform.Module
import Golden.Json

/-!
# Golden.Module — the module golden set ([S-14])

The cases of `report.golden_cases` (the Python generator of `testdata/modules_golden.json`),
stated over `Mindform.Module` and evaluated by `Plan.result`: a catalog of functor types, a
plan `{instances, binds}` and what the static check says — `{ok, order, bindings}` or
`{ok: false, error_kind, message}`. Same case names as Python's, so the two sets can be
compared case by case; the shape is what the web engine's test reads.
-/

namespace Golden.ModuleCases

open Mindform

def env : Interface := ⟨"env", 1⟩
def ident : Interface := ⟨"identity", 1⟩
def ident2 : Interface := ⟨"identity", 2⟩
def probe : Interface := ⟨"probe", 1⟩

def req (name : String) (version : Nat := 1) (optional : Bool := false) (many : Bool := false) : Requirement :=
  ⟨⟨name, version⟩, optional, many⟩

def envF (reqs : List Requirement := []) (provs : List Interface := []) : FunctorType :=
  { kind := .env, provides := env :: provs, requires := reqs }

def typed (kind : Kind) (provs : List Interface) (reqs : List Requirement := []) : FunctorType :=
  { kind, provides := provs, requires := reqs }

/-- The functors of the golden set (`report.golden_cases`). -/
def functors : Catalog := ⟨
  [ ("kernel", kernelSig)
  , ("plain", envF)
  , ("other", envF)
  , ("identity", envF (provs := [ident]))
  , ("identity_v2", envF (provs := [ident2]))
  , ("social", envF [req "identity"])
  , ("wants_v2", envF [req "identity" 2])
  , ("maybe_social", envF [req "identity" 1 true])
  , ("wants_probe", envF [req "probe"])
  , ("all_identities", envF [req "identity" 1 false true])
  , ("probe", envF (provs := [probe]))
  , ("mirror", envF [req "kernel.events" 1 true])
  , ("design", envF [req "mind"])
  , ("self_provider", envF [req "identity"] [ident])
  , ("organizer", typed .organizer [⟨"organizer", 1⟩] [req "kernel.services", req "env" 1 false true])
  , ("codec", typed .codec [⟨"codec", 1⟩])
  , ("llm", typed .llm [⟨"llm", 1⟩])
  , ("router", typed .router [⟨"router", 1⟩] [req "llm" 1 false true])
  , ("harness", typed .harness [⟨"harness", 1⟩]
      [req "kernel.services", req "organizer", req "codec", req "router", req "env" 1 false true])
  , ("counter", envF [req "env" 1 true true])
  , ("ring_a", envF [req "ring_b"] [⟨"ring_a", 1⟩])
  , ("ring_b", envF [req "ring_a"] [⟨"ring_b", 1⟩])
  , ("bus_a", envF [req "bus_b" 1 false true] [⟨"bus_a", 1⟩])
  , ("bus_b", envF [req "bus_a"] [⟨"bus_b", 1⟩])
  ]⟩

def kernelMembers : List (String × String) :=
  [("kernel", "kernel"), ("organizer", "organizer"), ("codec", "codec"), ("llm", "llm"), ("router", "router"),
   ("harness", "harness")]

def b (inst iface provider : String) : Bind := ⟨inst, iface, provider⟩

/-- (name, instances, binds), in the order of `report.golden_cases`. -/
def cases : List (String × List (String × String) × List Bind) :=
  [ ("kernel_only", [("kernel", "kernel")], [])
  , ("independent_members_order_by_name", [("plain", "plain"), ("other", "other"), ("kernel", "kernel")], [])
  , ("simple_dependency", [("identity", "identity"), ("social", "social")], [])
  , ("shared_provider", [("identity", "identity"), ("social", "social"), ("social_b", "social")], [])
  , ("generative_renamed_instances", [("id_a", "identity"), ("soc_x", "social")], [])
  , ("optional_absent", [("maybe_social", "maybe_social")], [])
  , ("optional_present", [("maybe_social", "maybe_social"), ("identity", "identity")], [])
  , ("many_sorted_by_name", kernelMembers ++ [("zeta", "plain"), ("alpha", "plain"), ("mid", "identity")], [])
  , ("many_empty", kernelMembers, [])
  , ("many_with_optional_flag", [("counter", "counter"), ("plain", "plain")], [])
  , ("kernel_interfaces", [("kernel", "kernel"), ("design", "design"), ("mirror", "mirror")], [])
  , ("kernel_optional_absent", [("mirror", "mirror")], [])
  , ("explicit_bind_disambiguates", [("identity", "identity"), ("id_b", "identity"), ("social", "social")],
      [b "social" "identity" "id_b"])
  , ("explicit_bind_redundant", [("identity", "identity"), ("social", "social")], [b "social" "identity" "identity"])
  , ("version_mismatch_ignored_when_another_fits",
      [("identity", "identity"), ("identity_v2", "identity_v2"), ("social", "social")], [])
  , ("missing_requirement", [("social", "social")], [])
  , ("self_provider_is_not_a_candidate", [("self_provider", "self_provider")], [])
  , ("ambiguous_providers", [("identity", "identity"), ("id_b", "identity"), ("social", "social")], [])
  , ("wrong_version", [("identity_v2", "identity_v2"), ("social", "social")], [])
  , ("wrong_version_other_way", [("identity", "identity"), ("wants_v2", "wants_v2")], [])
  , ("many_collects_every_provider",
      [("all_identities", "all_identities"), ("identity", "identity"), ("id_b", "identity")], [])
  , ("wrong_version_in_many",
      [("all_identities", "all_identities"), ("identity", "identity"), ("identity_v2", "identity_v2")], [])
  , ("explicit_bind_wrong_version",
      [("identity", "identity"), ("identity_v2", "identity_v2"), ("social", "social")],
      [b "social" "identity" "identity_v2"])
  , ("bind_unknown_instance", [("identity", "identity"), ("social", "social")], [b "nobody" "identity" "identity"])
  , ("bind_not_required", [("identity", "identity"), ("plain", "plain")], [b "plain" "identity" "identity"])
  , ("bind_unknown_provider", [("identity", "identity"), ("social", "social")], [b "social" "identity" "id_b"])
  , ("bind_provider_lacks_interface",
      [("identity", "identity"), ("plain", "plain"), ("social", "social")], [b "social" "identity" "plain"])
  , ("cycle_of_two", [("ring_a", "ring_a"), ("ring_b", "ring_b")], [])
  , ("cycle_through_many", [("bus_a", "bus_a"), ("bus_b", "bus_b")], [])
  , ("reserved_name_wrong_kind", [("codec", "plain"), ("kernel", "kernel")], [])
  , ("reserved_llm_prefix", [("llm_extra", "plain")], [])
  , ("reserved_names_for_their_kinds", kernelMembers ++ [("llm_b", "llm")], [])
  , ("invalid_instance_name", [("Bad-Name", "plain")], [])
  , ("invalid_instance_name_wire_separator", [("a__b", "plain")], [])
  , ("first_error_is_the_bind", [("social", "social")], [b "social" "identity" "nobody"])
  , ("first_error_by_instance_name", [("wants_probe", "wants_probe"), ("social", "social")], [])
  -- Lean-only: a functor id the catalog lacks is the tool-side `unknown` kind ([S-15])
  , ("unknown_functor", [("ghost", "ghost")], [])
  ]

def ifaceJson (i : Interface) : Json :=
  .obj [("name", .str i.name), ("version", .num i.version), ("protocol", .null)]

def reqJson (r : Requirement) : Json :=
  .obj [("name", .str r.iface.name), ("version", .num r.iface.version), ("optional", .bool r.optional),
        ("many", .bool r.many)]

def functorJson (id : String) (t : FunctorType) : Json :=
  .obj [ ("id", .str id), ("kind", .str t.kind.name), ("requires", .arr (t.requires.map reqJson))
       , ("provides", .arr (t.provides.map ifaceJson)), ("origin", .str "lean"), ("cls", .str s!"Golden.{id}")
       , ("config", .arr []) ]

def bindingJson : Binding → Json
  | .one p => .str p
  | .all ps => strs ps
  | .none => .null

def expectedJson (c : Catalog) (p : Plan) : Json :=
  match p.result c with
  | .ok (order, table) =>
    .obj [ ("ok", .bool true), ("order", strs order)
         , ("bindings", .obj (table.flatMap fun (inst, bs) => bs.map fun (r, bnd) =>
             (inst ++ "." ++ r.iface.name, bindingJson bnd))) ]
  | .error f => .obj [("ok", .bool false), ("error_kind", .str f.kind), ("message", .str f.message)]

def caseJson (name : String) (instances : List (String × String)) (binds : List Bind) : Json :=
  let used := (instances.map (·.2)).eraseDups.mergeSort (· ≤ ·)
  let cat := used.filterMap fun fid => (functors.lookup fid).map (fid, ·)
  .obj [ ("name", .str name)
       , ("catalog", .arr (cat.map fun (fid, t) => functorJson fid t))
       , ("plan", .obj [ ("instances", .obj (instances.map fun (n, f) => (n, .str f)))
                       , ("binds", .obj (binds.map fun bd => (bd.inst ++ "." ++ bd.iface, .str bd.provider))) ])
       , ("expected", expectedJson ⟨cat⟩ { instances, binds }) ]

def json : Json := .arr (cases.map fun (n, i, bs) => caseJson n i bs)

end Golden.ModuleCases

namespace Golden

/-- `modules_golden.json`: the module golden set. -/
def exportModule (dir : System.FilePath) : IO Unit :=
  writeJson (dir / "modules_golden.json") ModuleCases.json

end Golden
