import Mindform.Xirang.Registry

/-!
# Golden sets of the canonical encoding and the registry (wave L2)

`exportCanon dir` writes `dir/canon_golden.json`; `exportRegistry dir` writes
`dir/registry_golden.json`. Python (`tests/test_lean_golden_canon.py`,
`tests/test_lean_golden_registry.py`) replays them against `canon.py` and
`registry.py`. The registry script is deterministic: a fixed genesis, fixed
test keys (the ones `tests/xirang/test_records.py` derives from the names
`steward`, `prober`, `alice`, ...) and a hand-written sequence of records
with the outcome the Lean machine computes for each.

Signatures: Lean holds no keys, so every record carries either `validSig` (the
Python test re-signs it with the named signer before replaying) or `forgedSig`
(left as is: well formed, never verifies). The same two stand-ins serve as the
agent's `consent` in `certify` records. The machine runs with `goldenCrypto`,
which accepts exactly `validSig`.
-/

namespace Mindform.Xirang.Golden

open Mindform.Canon Mindform.Xirang

/-! ## Keys and constants of the test world -/

def steward : Key := "AqPcCFwbxNWMhuyb47/ft2YvgoE47hxdYAVVE4C6DMg="
def prober : Key := "YzUBAYjxGTBTAoQpiqHLiwS9ztEmmj6JtHlm3288eBc="
def alice : Key := "1b9KP8znF7A4i8wnSevBSK2ZabI/Re4bYF/Vh3hXasQ="
def bob : Key := "7MG1hyfz8SsxlIgansud4LKM57IHIw2Okw/hvOdeJWw="
def carol : Key := "JrHHKEm5PKU2ZMqCQGQ8UUxHHKCkpCTiTPLMyAo5kz4="
def dave : Key := "jZKTwydmK+PA+utXmyrt07LOwz102t7c7qdrepTckMA="

def keyNames : List (String × Key) :=
  [("steward", steward), ("prober", prober), ("alice", alice), ("bob", bob), ("carol", carol), ("dave", dave)]

def t0 : Nat := 1800000000
def h : Nat := 3600
def day : Nat := 86400
def ep : String := "ws://127.0.0.1:8773/xirang"
def ep2 : String := "ws://127.0.0.1:8774/xirang"
def snap : Hash := String.ofList (List.replicate 32 'c' |>.zip (List.replicate 32 'd') |>.flatMap fun (a, b) => [a, b])
def snap2 : Hash := String.ofList (List.replicate 32 'e' |>.zip (List.replicate 32 'f') |>.flatMap fun (a, b) => [a, b])
def zeros64 : Hash := String.ofList (List.replicate 64 '0')

/-- 64 zero bytes in canonical base64: the stand-in for a signature that verifies. -/
def validSig : Sig := String.ofList (List.replicate 86 'A' ++ ['=', '='])

/-- 63 zero bytes and a 1: well formed, never verifies. -/
def forgedSig : Sig := String.ofList (List.replicate 84 'A' ++ ['A', 'Q', '=', '='])

/-- The stand-in signature checks of the golden run. -/
def goldenCrypto : Crypto := ⟨fun _ _ _ σ => σ == validSig⟩

/-- A small world: short windows so the script stays short. -/
def genesis : Genesis :=
  { steward := steward, prober := prober, time := t0, isLocal := true, endpoint := ep,
    params := { lapse_s := 6 * h, grace_s := 12 * h, offer_s := 12 * h, records_per_hour := 6,
                claims_per_hour := 3 } }

/-! ## The script -/

structure Script where
  state : State
  now : Nat
  steps : Array J := #[]

def evidenceFor (st : State) (now : Nat) (snapshot : Option Hash) (first? : Option Nat := none)
    (count? : Option Nat := none) : Evidence :=
  let p := st.params
  let first := first?.getD (now - p.lapse_s)
  let count := count?.getD (p.lapse_s / p.probe_s + 1)
  { first, last := now, count, maxGap := p.probe_s, codes := [("unreachable", count)], probes := zeros64, snapshot }

/-- One record: signer, body, an optional explicit `seq` (default: the signer's next), the
signature stand-in, an optional other world, and a mutation of the JSON (for malformed cases). -/
def Script.put (sc : Script) (note : String) (signer : Key) (body : Body) (seq : Option Nat := none)
    (sig : Sig := validSig) (world : Option String := none) (mutate : J → J := id) : Script :=
  let seq := seq.getD (seqOf sc.state signer + 1)
  let r : Record := { world := world.getD sc.state.world, signer, seq, sig, body }
  let j := mutate r.toJ
  let (state, outcome, code) := match step goldenCrypto sc.state j sc.now with
    | .ok s' => (s', "accepted", J.null)
    | .error c => (sc.state, "rejected", J.str c.name)
  let entry := J.obj [("note", .str note), ("time", .int sc.now), ("record", j), ("outcome", .str outcome),
    ("code", code), ("height", .int state.height), ("state_digest", .str (digest state.dump))]
  { sc with state, steps := sc.steps.push entry }

def Script.advance (sc : Script) (dt : Nat) : Script := { sc with now := sc.now + dt }

def addField (k : String) (v : J) : J → J
  | .obj kvs => .obj (kvs ++ [(k, v)])
  | j => j

def setField (k : String) (v : J) : J → J
  | .obj kvs => .obj (kvs.map fun kv => if kv.1 = k then (k, v) else kv)
  | j => j

def dropField (k : String) : J → J
  | .obj kvs => .obj (kvs.filter fun kv => kv.1 ≠ k)
  | j => j

/-- The scripted log: every record type accepted at least once, every rejection
code at least once, and the land rules exercised the way the Python tests do. -/
def script : Script := Id.run do
  let mut sc : Script := { state := State.initial genesis, now := t0 + 10 }
  -- claims [X-11]
  sc := sc.put "claim next to the genesis plot" alice (.claim (1, 0) ep)
  sc := sc.put "not adjacent" alice (.claim (3, 0) ep)
  sc := sc.put "diagonal is not adjacent" bob (.claim (2, 1) ep)
  sc := sc.put "the genesis plot is live" bob (.claim (0, 0) ep)
  sc := sc.put "next to alice" bob (.claim (2, 0) ep2)
  sc := sc.put "next to the steward" carol (.claim (0, 1) ep)
  sc := sc.put "claims per hour (3) reached" dave (.claim (-1, 0) ep)
  -- the grammar and the check order [X-2] [X-10]
  sc := sc.put "extra field" alice (.claim (1, -1) ep) (mutate := addField "note" (.str "free text"))
  sc := sc.put "missing field" alice (.claim (1, -1) ep) (mutate := dropField "endpoint")
  sc := sc.put "endpoint host not lower case" alice (.claim (1, -1) "ws://Example.org")
  sc := sc.put "endpoint with the default port" alice (.claim (1, -1) "ws://example.org:80")
  sc := sc.put "plot out of range" alice (.claim (1, -1) ep) (mutate := setField "plot" (.arr [.int (2 ^ 31), .int 0]))
  sc := sc.put "seq must be an integer" alice (.claim (1, -1) ep) (mutate := setField "seq" (.bool true))
  sc := sc.put "unknown type" alice (.claim (1, -1) ep) (mutate := setField "type" (.str "mint"))
  sc := sc.put "another world" alice (.update (1, 0) ep2) (world := some "ffffffffffffffff")
  sc := sc.put "malformed before wrong_world" alice (.update (1, 0) ep2) (world := some "ffffffffffffffff")
    (mutate := addField "x" (.int 1))
  sc := sc.put "forged signature" alice (.update (1, 0) ep2) (sig := forgedSig)
  sc := sc.put "update by the holder" alice (.update (1, 0) ep2)
  sc := sc.put "stale seq" alice (.update (1, 0) ep) (seq := some 2)
  sc := sc.put "seq from the past" alice (.update (1, 0) ep) (seq := some 1)
  sc := sc.put "update by a stranger" bob (.update (1, 0) ep)
  sc := sc.put "update by the steward" steward (.update (1, 0) ep)
  sc := sc.put "update of a free plot" alice (.update (5, 5) ep)
  -- transfers [X-12]
  sc := sc.put "transfer to oneself" alice (.transfer (1, 0) alice none)
  sc := sc.put "transfer by a stranger" bob (.transfer (1, 0) bob none)
  sc := sc.put "offer to carol" alice (.transfer (1, 0) carol (some snap2))
  sc := sc.put "offer to bob replaces it" alice (.transfer (1, 0) bob (some snap))
  sc := sc.put "accept by the wrong key" carol (.accept (1, 0) ep)
  sc := sc.put "accept by the steward" steward (.accept (1, 0) ep)
  sc := sc.put "cancel" alice (.cancel (1, 0))
  sc := sc.put "cancel without an offer" alice (.cancel (1, 0))
  sc := sc.put "accept after the cancel" bob (.accept (1, 0) ep)
  sc := sc.put "offer again" alice (.transfer (1, 0) bob (some snap))
  sc := sc.put "records per hour (6) reached" alice (.update (1, 0) ep)
  sc := sc.advance h
  sc := sc.put "accept (holder changes, snapshot inherited)" bob (.accept (1, 0) ep)
  sc := sc.put "the former holder is a stranger now" alice (.update (1, 0) ep)
  sc := sc.put "claims window has moved" dave (.claim (-1, 0) ep)
  sc := sc.put "seq may skip" dave (.update (-1, 0) ep2) (seq := some 9)
  sc := sc.put "alice claims next to carol" alice (.claim (-1, 1) ep)
  -- release and claim of an open ruin [X-13]
  sc := sc.put "release" carol (.release (0, 1) (some snap2))
  sc := sc.put "no grace after a release" carol (.restore (0, 1) ep)
  sc := sc.put "release by a stranger" alice (.release (-1, 0) none)
  sc := sc.put "claim of an open ruin (snapshot inherited)" bob (.claim (0, 1) ep)
  -- the steward [X-37] [X-38]
  sc := sc.put "suspend a plot" steward (.suspend (.plot (0, 1)) "abuse")
  sc := sc.put "already suspended" steward (.suspend (.plot (0, 1)) "spam")
  sc := sc.put "suspend a free plot" steward (.suspend (.plot (7, 7)) "spam")
  sc := sc.put "the steward cannot be suspended" steward (.suspend (.key steward) "spam")
  sc := sc.put "the prober cannot be suspended" steward (.suspend (.key prober) "spam")
  sc := sc.put "only the steward suspends" alice (.suspend (.key dave) "spam")
  sc := sc.put "suspend a key" steward (.suspend (.key dave) "spam")
  sc := sc.put "a suspended key cannot submit" dave (.update (-1, 0) ep)
  sc := sc.put "unsuspend what is not suspended" steward (.unsuspend (.plot (7, 7)) "mistake")
  sc := sc.put "only the steward unsuspends" alice (.unsuspend (.plot (0, 1)) "mistake")
  sc := sc.put "unsuspend the plot" steward (.unsuspend (.plot (0, 1)) "mistake")
  sc := sc.put "suspension never changed the holder: bob updates" bob (.update (0, 1) ep2)
  sc := sc.put "publish the vocabulary" steward (.publish "vocab" 1 snap)
  sc := sc.put "version must grow" steward (.publish "vocab" 1 snap2)
  sc := sc.put "only the steward publishes" alice (.publish "vocab" 2 snap)
  sc := sc.put "publish the denylist" steward (.publish "denylist" 2 snap2)
  sc := sc.put "the steward cannot transfer alice's plot" steward (.transfer (-1, 1) steward none)
  sc := sc.put "the steward cannot release alice's plot" steward (.release (-1, 1) none)
  sc := sc.put "the steward follows the rules on its own plot" steward (.transfer (0, 0) steward none)
  sc := sc.put "the steward cannot lapse" steward (.lapse (-1, 1) (evidenceFor sc.state sc.now none))
  -- certificates [X-7]
  sc := sc.put "no self-certification" alice (.certify alice sc.now (sc.now + day) validSig)
  sc := sc.put "the steward is nobody's agent" alice (.certify steward sc.now (sc.now + day) validSig)
  sc := sc.put "consent missing" alice (.certify bob sc.now (sc.now + day) forgedSig)
  sc := sc.put "expired certificate" alice (.certify bob (sc.now - 2 * day) (sc.now - day) validSig)
  sc := sc.put "certify bob" alice (.certify bob sc.now (sc.now + 30 * day) validSig)
  sc := sc.put "another operator cannot take the agent" carol (.certify bob sc.now (sc.now + day) validSig)
  -- lapses [X-32] [X-13]
  sc := sc.advance (7 * h)
  sc := sc.put "the steward cannot claim a live plot" steward (.claim (-1, 1) ep)
  sc := sc.put "lapse by a stranger" alice (.lapse (2, 0) (evidenceFor sc.state sc.now none))
  sc := sc.put "lapse of a free plot" prober (.lapse (5, 5) (evidenceFor sc.state sc.now none))
  sc := sc.put "too few probes" prober (.lapse (2, 0) (evidenceFor sc.state sc.now none (count? := some 1)))
  sc := sc.put "evidence does not cover the window" prober
    (.lapse (2, 0) (evidenceFor sc.state sc.now none (first? := some (sc.now - 5 * h))))
  sc := sc.put "a success is no failure" prober
    (.lapse (2, 0) { evidenceFor sc.state sc.now none with codes := [("unreachable", 6), ("ok", 1)] })
  sc := sc.put "lapse of bob's (2,0)" prober (.lapse (2, 0) (evidenceFor sc.state sc.now (some snap)))
  sc := sc.put "a ruin cannot lapse" prober (.lapse (2, 0) (evidenceFor sc.state sc.now none))
  sc := sc.put "a ruin in grace cannot be claimed" carol (.claim (2, 0) ep)
  sc := sc.put "only the former holder restores" carol (.restore (2, 0) ep)
  sc := sc.put "restore within the grace period" bob (.restore (2, 0) ep2)
  sc := sc.put "a live plot cannot be restored" bob (.restore (2, 0) ep2)
  -- suspension freezes the lapse clock [X-14] [X-38]
  sc := sc.put "suspend bob" steward (.suspend (.key bob) "copyright")
  sc := sc.put "bob's agent status is alice's operator problem: alice is fine" alice (.update (-1, 1) ep2)
  sc := sc.advance (7 * h)
  sc := sc.put "a suspended holder's plot does not lapse" prober (.lapse (1, 0) (evidenceFor sc.state sc.now none))
  sc := sc.put "unsuspend bob (the lapse window restarts)" steward (.unsuspend (.key bob) "appeal_granted")
  sc := sc.put "evidence from before the unsuspension" prober (.lapse (1, 0) (evidenceFor sc.state sc.now none))
  sc := sc.advance (7 * h)
  sc := sc.put "lapse of bob's (1,0) after a full window" prober (.lapse (1, 0) (evidenceFor sc.state sc.now (some snap)))
  sc := sc.put "suspend bob again: the grace of (1,0) is frozen" steward (.suspend (.key bob) "abuse")
  sc := sc.advance (13 * h)
  sc := sc.put "frozen in grace: nobody can claim it" carol (.claim (1, 0) ep)
  sc := sc.put "the suspended former holder cannot restore" bob (.restore (1, 0) ep)
  sc := sc.put "unsuspend bob (a fresh grace period)" steward (.unsuspend (.key bob) "mistake")
  sc := sc.put "bob restores (1,0)" bob (.restore (1, 0) ep)
  -- an open ruin after the grace period [X-13]
  sc := sc.advance (7 * h)
  sc := sc.put "lapse of (2,0) again" prober (.lapse (2, 0) (evidenceFor sc.state sc.now (some snap2)))
  sc := sc.advance (12 * h)
  sc := sc.put "the grace period is over" bob (.restore (2, 0) ep)
  sc := sc.put "anyone claims the open ruin, snapshot kept" carol (.claim (2, 0) ep)
  -- offers expire [X-12]
  sc := sc.put "offer (-1,1) to carol" alice (.transfer (-1, 1) carol none)
  sc := sc.advance (12 * h + 1)
  sc := sc.put "the offer has expired" carol (.accept (-1, 1) ep)
  sc := sc.put "nothing left to cancel" alice (.cancel (-1, 1))
  -- an agent of a suspended operator [X-7]
  sc := sc.put "suspend alice, bob's operator" steward (.suspend (.key alice) "privacy")
  sc := sc.put "her agent bob is suspended too" bob (.update (1, 0) ep2)
  sc := sc.put "unsuspend alice" steward (.unsuspend (.key alice) "mistake")
  sc := sc.put "bob is free again" bob (.update (1, 0) ep2)
  -- rate limit of a key
  sc := sc.advance h
  for _ in [0:6] do
    sc := sc.put "within the limit" alice (.update (-1, 1) ep)
  sc := sc.put "records per hour reached" alice (.update (-1, 1) ep2)
  sc := sc.put "the steward is not limited" steward (.publish "vocab" 3 snap)
  sc := sc.advance h
  sc := sc.put "an hour later" alice (.update (-1, 1) ep2)
  return sc

/-! ## Canon cases -/

/-- A value as text that is *not* canonical (keys unsorted, decimals with trailing
zeros): what Python must normalize to the canonical text beside it. -/
partial def rawText : J → String
  | .null => "null"
  | .bool true => "true"
  | .bool false => "false"
  | .int n => toString n
  | .dec n =>
    let a := n.natAbs
    let frac := Nat.toDigits 10 (a % 1000)
    (if n < 0 then "-" else "") ++ toString (a / 1000) ++ "." ++
      String.ofList (List.replicate (3 - frac.length) '0' ++ frac)
  | .str s => String.ofList (encodeString s)
  | .arr xs => "[" ++ ", ".intercalate (xs.map rawText) ++ "]"
  | .obj kvs => "{" ++ ", ".intercalate (kvs.map fun (k, v) => String.ofList (encodeString k) ++ ": " ++ rawText v) ++ "}"

def canonCases : List (String × J) :=
  [ ("null", .null), ("true", .bool true), ("false", .bool false), ("zero", .int 0), ("negative", .int (-42)),
    ("largest safe", .int (2 ^ 53 - 1)), ("smallest safe", .int (-(2 ^ 53 - 1))),
    ("decimal", .dec 2346), ("negative decimal", .dec (-63)), ("small decimal", .dec 1),
    ("trailing zeros", .dec 2100), ("integral decimal", .dec 2000), ("negative zero", .dec 0),
    ("empty string", .str ""), ("escapes", .str "a\"b\\c\n\r\t\x08\x0c\x01\x1f/"),
    ("unicode", .str "天野ソラ é 🎤  "), ("delete char", .str "\x7f"),
    ("empty list", .arr []), ("empty object", .obj []),
    ("unsorted keys", .obj [("b", .int 1), ("a", .int 2), ("aa", .int 3), ("B", .int 4), ("_", .int 5)]),
    ("nested", .obj [("z", .arr [.obj [("y", .null), ("x", .arr [.int 1, .dec 1500, .str "s"])]]), ("a", .obj [])]),
    ("record-like", .obj [("type", .str "claim"), ("plot", .arr [.int 1, .int (-2)]), ("endpoint", .str ep),
      ("seq", .int 7), ("signer", .str alice), ("world", .str "e6306096baad8b3f")]),
    ("snapshot-like", .obj [("info", .obj [("areas", .arr [.obj [("name", .str "studio"),
      ("polygon", .arr [.arr [.dec 500, .dec (-1250)], .arr [.int 10, .dec 10001]])]])]), ("version", .int 3)]) ]

/-! ## Export -/

def canonGolden : J :=
  .obj [("cases", .arr (canonCases.map fun (name, v) =>
      .obj [("name", .str name), ("value_json", .str (rawText v)), ("canonical", .str (canonical v)),
        ("digest", .str (digest v))])),
    ("purposes", .arr (Purpose.all.map fun p => .str p.name)),
    ("domains", .obj (Purpose.all.map fun p => (p.name, .str (domain p)))),
    ("signing_bytes", .obj [("purpose", .str "record"), ("value_json", .str (rawText (canonCases.getD 21 ("", .null)).2)),
      ("text", .str (signingBytes .record (canonCases.getD 21 ("", .null)).2))]),
    ("max_safe", .int maxSafe), ("max_depth", .int maxDepth)]

def registryGolden : J :=
  let sc := script
  .obj [("genesis", genesis.toJ), ("world", .str genesis.world),
    ("keys", .obj (keyNames.map fun (n, k) => (n, .str k))),
    ("valid_sig", .str validSig), ("forged_sig", .str forgedSig),
    ("limits", .obj [("max_record_bytes", .int maxRecordBytes), ("max_endpoint_bytes", .int maxEndpointBytes),
      ("max_cert_s", .int maxCertS), ("plot_limit", .int plotLimit)]),
    ("codes", .arr ([Code.malformed, .wrongWorld, .badSignature, .suspended, .staleSeq, .rateLimited,
      .notEntitled, .invalid].map fun c => .str c.name)),
    ("reasons", .arr (reasons.map J.str)), ("probe_codes", .arr (probeCodes.map J.str)),
    ("steps", .arr sc.steps.toList), ("final", sc.state.dump)]

/-- One top-level member per line (a generated file, but readable in a diff). -/
def writeGolden (path : String) (j : J) : IO Unit := do
  let text := match normalize j with
    | .obj kvs => "{\n" ++ ",\n".intercalate (kvs.map fun (k, v) =>
        String.ofList (encodeString k) ++ ": " ++ (match v with
          | .arr xs => "[\n" ++ ",\n".intercalate (xs.map canonical) ++ "\n]"
          | v => canonical v)) ++ "\n}\n"
    | j => canonical j ++ "\n"
  IO.FS.writeFile path text

def exportCanon (dir : String) : IO Unit := writeGolden (dir ++ "/canon_golden.json") canonGolden

def exportRegistry (dir : String) : IO Unit := writeGolden (dir ++ "/registry_golden.json") registryGolden

end Mindform.Xirang.Golden
