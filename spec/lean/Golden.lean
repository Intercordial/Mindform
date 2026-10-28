import Golden.Json
import Golden.Module
import Golden.Definition
import Mindform.Xirang.Golden

/-!
# Golden — `lake exe golden <dir>`

Writes the golden sets of the Lean spec into `<dir>` (`testdata/lean_golden/` in the repo),
one JSON file per module. Each module's exporter is `Golden.exportX : System.FilePath → IO Unit`
(see `Golden/Json.lean` for the convention); add it to `exporters` below.
-/

open Golden

def exporters : List (String × (System.FilePath → IO Unit)) :=
  [ ("modules_golden.json", exportModule)
  , ("definition_golden.json", exportDefinition)
  , ("canon_golden.json", fun d => Mindform.Xirang.Golden.exportCanon d.toString)
  , ("registry_golden.json", fun d => Mindform.Xirang.Golden.exportRegistry d.toString)
  , ("plot_golden.json", fun d => Mindform.Xirang.Golden.exportPlot d.toString)
  ]

def main (args : List String) : IO UInt32 := do
  match args with
  | [dir] =>
    IO.FS.createDirAll dir
    for (file, run) in exporters do
      run dir
      IO.println s!"wrote {dir}/{file}"
    return 0
  | _ =>
    IO.eprintln "usage: lake exe golden <out dir>"
    return 2
