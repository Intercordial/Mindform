/-!
# Golden.Json — a tiny JSON writer for the golden sets

The golden files are read by Python (`tests/test_lean_golden.py`) and node
(`web/test/engine.test.ts`); they are written in the exact format of Python's
`json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False)` so that a file
generated from Lean and one generated from Python for the same cases are
byte-identical.

## Convention for exporters

Every module of the Lean spec that has a golden set defines

    def exportX (dir : System.FilePath) : IO Unit

in `Golden/X.lean`, which writes `dir / "x_golden.json"` (one file per module),
and `Golden.lean` lists it in `exporters`. An exporter builds a `Json` value with
the helpers below and calls `writeJson`.
-/

namespace Golden

/-- A JSON value. Object keys are sorted when rendered. -/
inductive Json where
  | null
  | bool (b : Bool)
  | num (n : Int)
  | str (s : String)
  | arr (items : List Json)
  | obj (fields : List (String × Json))
deriving Repr, Inhabited

namespace Json

/-- Python's `json.dumps` string escaping with `ensure_ascii=False`. -/
def escape (s : String) : String :=
  let hex (n : Nat) : String :=
    let digits := "0123456789abcdef".toList
    String.ofList [digits[(n / 4096) % 16]!, digits[(n / 256) % 16]!, digits[(n / 16) % 16]!, digits[n % 16]!]
  "\"" ++ String.join (s.toList.map fun c =>
    if c == '"' then "\\\""
    else if c == '\\' then "\\\\"
    else if c == '\n' then "\\n"
    else if c == '\r' then "\\r"
    else if c == '\t' then "\\t"
    else if c == '\x08' then "\\b"
    else if c == '\x0c' then "\\f"
    else if c.toNat < 32 then "\\u" ++ hex c.toNat
    else String.singleton c) ++ "\""

private def indent (n : Nat) : String := String.ofList (List.replicate (2 * n) ' ')

/-- Render like Python with `indent=2, sort_keys=True`. -/
partial def render (j : Json) (depth : Nat := 0) : String :=
  match j with
  | .null => "null"
  | .bool b => if b then "true" else "false"
  | .num n => toString n
  | .str s => escape s
  | .arr [] => "[]"
  | .arr items =>
    "[\n" ++ ",\n".intercalate (items.map fun i => indent (depth + 1) ++ render i (depth + 1)) ++ "\n" ++ indent depth ++ "]"
  | .obj [] => "{}"
  | .obj fields =>
    let sorted := fields.mergeSort fun a b => a.1 ≤ b.1
    "{\n" ++ ",\n".intercalate (sorted.map fun (k, v) => indent (depth + 1) ++ escape k ++ ": " ++ render v (depth + 1))
      ++ "\n" ++ indent depth ++ "}"

end Json

/-- Write a JSON value as Python would, with a trailing newline. -/
def writeJson (path : System.FilePath) (j : Json) : IO Unit := do
  if let some dir := path.parent then IO.FS.createDirAll dir
  IO.FS.writeFile path (Json.render j ++ "\n")

def strs (l : List String) : Json := .arr (l.map .str)

end Golden
