import Mindform.Xirang.Plot

/-!
# Golden sets of the canonical encoding, the registry (wave L2) and the plot protocol (wave L3)

`exportCanon dir` writes `dir/canon_golden.json`; `exportRegistry dir` writes
`dir/registry_golden.json`; `exportPlot dir` writes `dir/plot_golden.json`. Python
(`tests/test_lean_golden_canon.py`, `tests/test_lean_golden_registry.py`,
`packages/xirang/xirang_tests/test_lean_golden_plot.py`) replays them against `canon.py`,
`registry.py` and a real `PlotServer`. The registry script is deterministic: a fixed genesis, fixed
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
  -- the steward and the prober are not above the sequence rule [X-10]
  sc := sc.advance h
  sc := sc.put "a stale record from the steward" steward (.publish "vocab" 4 snap) (seq := some 1)
  sc := sc.put "a stale record from the prober" prober (.lapse (2, 0) (evidenceFor sc.state sc.now none)) (seq := some 1)
  -- a suspended plot does not lapse; unsuspending it restarts the window from the unsuspension [X-14] [X-38]
  sc := sc.put "suspend carol's (2,0)" steward (.suspend (.plot (2, 0)) "spam")
  sc := sc.put "a suspended plot does not lapse" prober (.lapse (2, 0) (evidenceFor sc.state sc.now none))
  sc := sc.advance (7 * h)
  sc := sc.put "unsuspend (2,0): its window starts again" steward (.unsuspend (.plot (2, 0)) "mistake")
  sc := sc.put "evidence from before the plot's unsuspension" prober (.lapse (2, 0) (evidenceFor sc.state sc.now none))
  sc := sc.advance (7 * h)
  -- lapse evidence edge cases [X-32]
  sc := sc.put "probes too far apart" prober
    (.lapse (2, 0) { evidenceFor sc.state sc.now none with maxGap := 2 * sc.state.params.probe_s + 1 })
  sc := sc.put "first after last" prober
    (.lapse (2, 0) { evidenceFor sc.state sc.now none with first := sc.now + 1 })
  sc := sc.put "the last probe is not recent" prober
    (.lapse (2, 0) { evidenceFor sc.state sc.now none (first? := some (sc.now - 7 * h)) with last := sc.now - 3 * h })
  sc := sc.put "lapse of (2,0) after a full window since the unsuspension" prober
    (.lapse (2, 0) (evidenceFor sc.state sc.now (some snap)))
  -- a claim next to a ruin [X-11]; an offer does not survive the plot's ruin [X-12]
  sc := sc.put "a claim adjacent only to a ruin" carol (.claim (3, 0) ep)
  sc := sc.put "offer (-1,1) to carol" alice (.transfer (-1, 1) carol none)
  sc := sc.put "release (-1,1) while it is offered" alice (.release (-1, 1) none)
  sc := sc.put "accept after the plot became a ruin" carol (.accept (-1, 1) ep)
  -- certificates: renewal by the same operator; re-certification after expiry [X-7]
  sc := sc.put "alice renews bob's certificate" alice (.certify bob sc.now (sc.now + 60 * day) validSig)
  sc := sc.put "alice certifies carol for an hour" alice (.certify carol sc.now (sc.now + h) validSig)
  sc := sc.put "while it holds, bob cannot take carol" bob (.certify carol sc.now (sc.now + day) validSig)
  sc := sc.advance (2 * h)
  sc := sc.put "after the expiry, bob certifies carol" bob (.certify carol sc.now (sc.now + day) validSig)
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
      ("polygon", .arr [.arr [.dec 500, .dec (-1250)], .arr [.int 10, .dec 10001]])]])]), ("version", .int 3)]),
    -- the depth limit: a value at depth 32 is the deepest allowed (`J.wf`, `canon.MAX_DEPTH`)
    ("scalar at depth 32", nested 32 (.int 1)), ("empty array at depth 32", nested 32 (.arr [])) ]
where
  nested : Nat → J → J
    | 0, v => v
    | n + 1, v => .arr [nested n v]

/-- Values with no canonical encoding (`J.wf = false`; Python raises `CanonError`). -/
def refusedCases : List (String × J) :=
  [ ("2^53", .int (2 ^ 53)), ("-2^53", .int (-(2 ^ 53))), ("decimal beyond 2^53", .dec (2 ^ 53 * 1000)),
    ("scalar at depth 33", canonCases.nested 33 (.int 1)), ("empty array at depth 33", canonCases.nested 33 (.arr [])) ]

-- every refused case is refused by `J.wf` (of the normal form: Python's `normalize` raises), every other accepted
#guard refusedCases.all fun (_, v) => !(normalize v).wf
#guard canonCases.all fun (_, v) => (normalize v).wf

/-! ## Export -/

def canonGolden : J :=
  .obj [("cases", .arr (canonCases.map fun (name, v) =>
      .obj [("name", .str name), ("value_json", .str (rawText v)), ("canonical", .str (canonical v)),
        ("digest", .str (digest v))])),
    ("refused", .arr (refusedCases.map fun (name, v) => .obj [("name", .str name), ("value_json", .str (rawText v))])),
    ("purposes", .arr (Purpose.all.map fun p => .str p.name)),
    ("domains", .obj (Purpose.all.map fun p => (p.name, .str (domain p)))),
    ("signing_bytes", .obj [("purpose", .str "record"), ("value_json", .str (rawText (canonCases.getD 21 ("", .null)).2)),
      ("text", .str (signingBytes .record (canonCases.getD 21 ("", .null)).2))]),
    ("scopes", .obj [("xirang", .arr (worldPurposes.map fun p => .str p.name)),
      ("xirang_land", .arr (landPurposes.map fun p => .str p.name)),
      ("xirang_host", .arr (hostPurposes.map fun p => .str p.name))]),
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

/-! ## The plot protocol: a permission table (wave L3)

A small world on plot `(2, 0)`: one holder (itself an agent certified by `operator`, who may
open a window [X-8]), its certified agent (with a second, certificate-less session), an aide
certified only by the certificate its session shows (and a certificate-less session of the
same key), an agent whose certification expired, a visitor, the steward (a visitor on this
plot), a grantee (`build` in a region), a scripter (`build` and `script` in another), a
suspended and a denylisted key. Keys are the names themselves; the Python test maps them onto
real keys and re-signs what carries `validSig` with the named key (`forgedSig` stays, well
formed and never verifying). Then a scripted sequence of (session, action) rows with the outcome
`Plot.run` computes for each, the clock driven by the rows' `time`; an accepted row (and a
registry event: a suspension, a new denylist) also carries the projection of the world after it
(`stateJ`), which the Python test compares with the served plot. -/

namespace PlotG

open Mindform.Xirang.Plot

def holder : Key := "holder"
def operator : Key := "operator"
def agent : Key := "agent"
def aide : Key := "aide"
def expired : Key := "expired"
def visitor : Key := "visitor"
def steward : Key := "steward"
def grantee : Key := "grantee"
def scripter : Key := "scripter"
def suspended : Key := "suspended"
def denylisted : Key := "denylisted"
def prober : Key := "prober"

def keys : List Key :=
  [holder, operator, agent, aide, expired, visitor, steward, grantee, scripter, suspended, denylisted, prober]

def plot : Plot := (2, 0)
def otherPlot : Plot := (0, 5)
def rowGap : Nat := 5
/-- The rows start a day and an hour after the certificates were issued (at `t0`). -/
def now0 : Nat := t0 + day + h

def agentCert : Cert := { agent := agent, operator := holder, issued := t0, expires := t0 + 30 * day, sig := validSig }
/-- Shown by the aide's session, registered nowhere. -/
def aideCert : Cert := { agent := aide, operator := holder, issued := t0, expires := t0 + 30 * day, sig := validSig }
def expiredCert : Cert := { agent := expired, operator := holder, issued := t0, expires := t0 + day, sig := validSig }

def facts : Facts :=
  { prober := prober,
    agents := [(holder, (operator, t0 + 30 * day)), (agent, (holder, t0 + 30 * day)), (expired, (holder, t0 + day))],
    suspendedKeys := [suspended], denylisted := [denylisted] }

def zone (id : String) (x z : Int) (links : List String) (gate : Bool := false) : Zone :=
  { id := id, area := "field", pos := (x, 0, z), gate := gate, links := links }

def element (id kind : String) (x z : Int) (placedBy : Key := holder) (zone : Option String := none)
    (sig : Sig := validSig) (params : J := .obj []) (yaw : Int := 0) : Element :=
  { id := id, kind := kind, pos := (x, 0, z), yaw := yaw, params := params, area := "field", zone := zone,
    author := placedBy, sig := sig, placedBy := placedBy }

def grantOf (to : Key) (region : Rect) (rights : List Right) (sig : Sig := validSig) (plot : Plot := plot) : Grant :=
  { to := to, region := region, rights := rights, plot := plot, sig := sig }

def granteeRegion : Rect := ⟨10, 80, 30, 100⟩
def scripterRegion : Rect := ⟨60, 80, 80, 100⟩

def info0 : Info :=
  { plot := plot, holder := holder, spawn := some "path", areas := [{ id := "field" }],
    floors := [{ area := "field", rect := ⟨0, 0, 128, 128⟩ }],
    zones := [ zone "gate_w" 0 64 ["path"] (gate := true), zone "path" 10 64 ["gate_w", "hall", "stage"],
      zone "hall" 40 64 ["path", "desk"], zone "desk" 50 60 ["hall"], zone "stage" 20 30 ["path"],
      zone "far" 100 100 [] ],
    elements := [ element "computer" "std/computer@1" 50 59 (zone := some "desk"),
      element "lantern" "std/stone_lantern@1" 40 66 (zone := some "hall"),
      element "piano" "std/keyboard_instrument@1" 20 29 (zone := some "stage"),
      element "mine" "std/box@1" 20 90 (placedBy := grantee), element "box" "std/box@1" 60 90 ],
    grants := [grantOf grantee granteeRegion [.build], grantOf scripter scripterRegion [.build, .script]] }

/-- The sessions, in order: (name, session). Two keys open two sessions each: `agent_bare` and
`aide_bare` show no certificate. -/
def sessions : List (String × Session) :=
  [ ("holder", { key := holder }), ("operator", { key := operator }),
    ("agent", { key := agent, cert := some agentCert }), ("agent_bare", { key := agent }),
    ("aide", { key := aide, cert := some aideCert }), ("aide_bare", { key := aide }),
    ("expired_cert", { key := expired, cert := some expiredCert }), ("expired", { key := expired }),
    ("visitor", { key := visitor }), ("steward", { key := steward }), ("grantee", { key := grantee }),
    ("scripter", { key := scripter }), ("suspended", { key := suspended }), ("denylisted", { key := denylisted }) ]

/-- The sessions the server admitted (`admit`), in order. -/
def admitted : List Session :=
  (sessions.filter fun (_, s) => (admit goldenCrypto facts s now0).isNone).map (·.2)

def world0 : World := { info := info0, sessions := admitted, facts := facts, now := now0 }

def session? (name : String) : Session := ((sessions.find? (·.1 == name)).map (·.2)).getD { key := name }

def sortedStrs (l : List String) : List String := l.mergeSort (fun a b => decide (a ≤ b))

def strsJ (l : List String) : J := .arr ((sortedStrs l).map J.str)

def byJ : Option Key → List (String × J)
  | some k => [("by", .str k)]
  | none => []

def sortBy (l : List J) (key : J → String) : List J := l.mergeSort (fun a b => decide (key a ≤ key b))

def idOf : J → String
  | .obj kvs => match AList.get? kvs "id" with | some (.str s) => s | _ => ""
  | _ => ""

/-- **The projection of a world** the Python test compares with the served plot after every
accepted row: the elements (placement, parameters, who placed them, whether attributed), the
zones (with their links as the server keeps them), the areas, the floors, the kinds, the
valid grants, the bans and the presences. -/
def stateJ (w : World) : J :=
  .obj [("elements", .arr (sortBy (w.info.elements.map fun e =>
      .obj ([("id", .str e.id), ("kind", .str e.kind), ("pos", posJ e.pos), ("yaw", .int e.yaw),
        ("params", e.params), ("area", .str e.area), ("zone", optStrJ e.zone), ("by", .str e.placedBy),
        ("attributed", .bool (e.attributed goldenCrypto))])) idOf)),
    ("zones", .arr (sortBy (w.info.zones.map fun z =>
      .obj ([("id", .str z.id), ("area", .str z.area), ("pos", posJ z.pos), ("links", .arr (z.links.map J.str)),
        ("gate", .bool z.gate)] ++ byJ z.writtenBy)) idOf)),
    ("areas", .arr (sortBy (w.info.areas.map fun a => .obj ([("id", .str a.id)] ++ byJ a.writtenBy)) idOf)),
    ("floors", .arr (w.info.floors.map Floor.toJ)),
    ("kinds", .arr (sortBy (w.info.kinds.map fun k =>
      .obj [("id", .str k.id), ("author", optStrJ k.author)]) idOf)),
    ("grants_to", strsJ ((w.info.validGrants goldenCrypto).map (·.to))),
    ("bans", strsJ w.bans),
    ("presences", .arr ((w.presences.mergeSort (fun a b => decide (a.key ≤ b.key))).map fun p =>
      .obj [("key", .str p.key), ("window", .bool p.window), ("zone", optStrJ p.zone),
        ("pos", match p.pos with | some q => posJ q | none => .null), ("area", optStrJ p.area)]))]

structure Script where
  world : World
  now : Nat
  n : Nat := 0
  actions : Array Action := #[]
  steps : Array J := #[]

def Script.advance (sc : Script) (dt : Nat) : Script := { sc with now := sc.now + dt }

def resultJ : Except Err World → J
  | .ok _ => .null
  | .error e => .str e.name

def stateOf : Except Err World → J
  | .ok w => stateJ w
  | .error _ => .null

/-- One row: the clock moves `rowGap` on, the session acts; the outcome and (when accepted) the
projection of the world after it are recorded. `sig`, `tsOffset` and `plot` make the malformed
cases. -/
def Script.row (sc : Script) (note : String) (who : String) (act : Act) (sig : Sig := validSig)
    (tsOffset : Int := 0) (plot : Plot := plot) : Script :=
  let sc := sc.advance rowGap
  let s := session? who
  let a : Action := { act := act, plot := plot, key := s.key, ts := Int.toNat (sc.now * 1000 + tsOffset * 1000)
                      nonce := s!"nonce{sc.n}", sig := sig }
  let w := { sc.world with now := sc.now }
  let res := Plot.run goldenCrypto w s a
  let entry := J.obj [("note", .str note), ("session", .str who), ("time", .int sc.now), ("action", a.toJ),
    ("replay_of", .null), ("event", .null), ("result", resultJ res), ("state", stateOf res)]
  { sc with world := Plot.step goldenCrypto w s a, n := sc.n + 1, actions := sc.actions.push a,
            steps := sc.steps.push entry }

/-- The action of row `i` sent again, as it was. -/
def Script.replay (sc : Script) (note : String) (who : String) (i : Nat) : Script :=
  let sc := sc.advance rowGap
  let s := session? who
  let a := sc.actions.getD i default
  let w := { sc.world with now := sc.now }
  let res := Plot.run goldenCrypto w s a
  let entry := J.obj [("note", .str note), ("session", .str who), ("time", .int sc.now), ("action", a.toJ),
    ("replay_of", .int i), ("event", .null), ("result", resultJ res), ("state", stateOf res)]
  { sc with world := Plot.step goldenCrypto w s a, actions := sc.actions.push a, steps := sc.steps.push entry }

/-- A registry event the plot server learns of at its next sync: the facts change, and the
presences and sessions of keys now blocked are dropped (`World.enforceKeys`). `event` is
`{suspend: key}` or `{denylist: [keys]}` (the whole published list). -/
def Script.event (sc : Script) (note : String) (event : J) (facts : Facts) : Script :=
  let sc := sc.advance rowGap
  let w := { sc.world with now := sc.now, facts := facts }.enforceKeys
  let entry := J.obj [("note", .str note), ("session", .null), ("time", .int sc.now), ("action", .null),
    ("replay_of", .null), ("event", event), ("result", .null), ("state", stateJ w)]
  { sc with world := w, steps := sc.steps.push entry }

def Script.suspend (sc : Script) (note : String) (k : Key) : Script :=
  sc.event note (.obj [("suspend", .str k)])
    { sc.world.facts with suspendedKeys := sc.world.facts.suspendedKeys ++ [k] }

def Script.denylist (sc : Script) (note : String) (ks : List Key) : Script :=
  sc.event note (.obj [("denylist", .arr (ks.map J.str))]) { sc.world.facts with denylisted := ks }

def hello : Act := .say "hello" 1800
def longLine : Act := .say (String.ofList (List.replicate 300 'x')) 70000
def showText (text : String) : Act := .use "computer" "show" (.obj [("text", .str text)])
def place (id : String) (x z : Int) (author : Key) (sig : Sig := validSig) (kind : String := "std/box@1")
    (params : J := .obj []) (yaw : Int := 0) : Op :=
  .place (element id kind x z (placedBy := author) (sig := sig) (params := params) (yaw := yaw))
def kindBy (id : String) (author : Key) : KindDef := { id := id, author := some author, sig := validSig }
/-- A `std/box@1` of `size` metres (x, y, z). -/
def sized (x y z : Int) : J := .obj [("size", .arr [.int x, .int y, .int z])]
def floor (x0 z0 x1 z1 : Int) : Floor := { area := "field", rect := ⟨x0, z0, x1, z1⟩ }

/-- The rows. -/
def script : Script := Id.run do
  let mut sc : Script := { world := world0, now := now0 }
  -- entering [X-19] [X-8]
  sc := sc.row "a visitor comes in at a gate or the spawn, not at the desk" "visitor" (.enter (some "desk") false)
  sc := sc.row "no such zone" "visitor" (.enter (some "attic") false)
  sc := sc.row "no window for a visitor" "visitor" (.enter none true)
  sc := sc.row "the visitor enters at the spawn" "visitor" (.enter none false)
  sc := sc.row "the visitor enters at the gate" "visitor" (.enter (some "gate_w") false)
  sc := sc.row "the holder opens a window" "holder" (.enter none true)
  sc := sc.row "the window speaks: heard plot-wide, at once" "holder" hello
  sc := sc.row "the operator of an agent holder opens a window too" "operator" (.enter none true)
  sc := sc.row "the operator's window speaks" "operator" hello
  sc := sc.row "a window cannot use things" "operator" (showText "hi")
  sc := sc.row "the operator is otherwise a visitor: no building" "operator"
    (.build [place "obox" 50 30 operator])
  sc := sc.row "no window for the holder's agent" "agent" (.enter none true)
  sc := sc.row "the agent enters at the desk" "agent" (.enter (some "desk") false)
  sc := sc.row "the aide, certified only by the certificate its session shows, enters at the desk" "aide"
    (.enter (some "desk") false)
  sc := sc.row "the aide's second session shows no certificate: judged by its other session's, it enters at the desk"
    "aide_bare" (.enter (some "desk") false)
  sc := sc.row "but it moves like a person: the certificate is the session's" "aide_bare"
    (.move none (some (45, 0, 64)))
  sc := sc.row "the certified session moves from zone to zone only" "aide" (.move none (some (45, 0, 64)))
  sc := sc.row "the aide leaves" "aide" .leave
  sc := sc.row "an agent whose certification expired is a visitor: not at the desk" "expired"
    (.enter (some "desk") false)
  sc := sc.row "it enters at the gate" "expired" (.enter (some "gate_w") false)
  sc := sc.row "the steward is a visitor on this plot: not at the desk" "steward" (.enter (some "desk") false)
  sc := sc.row "the steward enters at the spawn" "steward" (.enter none false)
  sc := sc.row "a grantee enters anywhere" "grantee" (.enter (some "hall") false)
  sc := sc.row "the scripter enters anywhere" "scripter" (.enter (some "hall") false)
  -- moving [X-15]
  sc := sc.row "a window does not move" "holder" (.move (some "desk") none)
  sc := sc.row "the holder closes the window" "holder" .leave
  sc := sc.row "not present" "holder" (.move (some "desk") none)
  sc := sc.row "the holder enters at the desk" "holder" (.enter (some "desk") false)
  sc := sc.row "agents move along links: 'far' has none" "agent" (.move (some "far") none)
  sc := sc.row "agents move from zone to zone, not to a position" "agent" (.move none (some (45, 0, 64)))
  sc := sc.row "the agent walks to the hall" "agent" (.move (some "hall") none)
  sc := sc.row "and back to the desk" "agent" (.move (some "desk") none)
  sc := sc.row "people go anywhere on a floor" "visitor" (.move none (some (45, 0, 64)))
  sc := sc.row "but not off the floor" "visitor" (.move none (some (200, 0, 64)))
  sc := sc.row "a move needs a zone or a position" "visitor" (.move none none)
  sc := sc.row "people may go to any zone" "visitor" (.move (some "desk") none)
  -- using [X-26] [X-22]
  sc := sc.row "the computer is for the holder's people" "visitor" (showText "pwned")
  sc := sc.row "the lantern is for anyone, but it is far" "visitor" (.use "lantern" "light" (.obj []))
  sc := sc.row "the agent at the desk uses the computer" "agent" (showText "hi")
  sc := sc.row "no such use" "agent" (.use "computer" "hack" (.obj []))
  sc := sc.row "no such element" "agent" (.use "ghost" "light" (.obj []))
  sc := sc.row "an agent uses things from their zone" "agent" (.use "lantern" "light" (.obj []))
  sc := sc.row "the visitor walks to the hall" "visitor" (.move (some "hall") none)
  sc := sc.row "and lights the lantern" "visitor" (.use "lantern" "light" (.obj []))
  sc := sc.row "a lantern is not an instrument" "visitor" (.play "lantern")
  sc := sc.row "the piano is far" "visitor" (.play "piano")
  sc := sc.row "the visitor walks to the stage" "visitor" (.move (some "stage") none)
  sc := sc.row "and plays" "visitor" (.play "piano")
  sc := sc.row "the agent is not on the stage" "agent" (.play "piano")
  -- speaking [X-21]
  sc := sc.row "the holder speaks" "holder" hello
  sc := sc.row "the visitor speaks" "visitor" hello
  sc := sc.row "a visitor's line holds the floor for at most 60 s" "visitor" longLine
  sc := sc.row "a smile" "visitor" (.emote (some "happy") none)
  sc := sc.row "not an expression" "visitor" (.emote (some "weird") none)
  sc := sc.row "an emote needs an expression or a gesture" "steward" (.emote none none)
  sc := sc.row "a wave" "steward" (.emote none (some "wave"))
  -- building [X-28]: the holder and its agent
  sc := sc.row "visitors do not build" "visitor" (.build [place "vbox" 50 30 visitor])
  sc := sc.row "nor does the steward" "steward" (.build [place "sbox" 50 30 steward])
  sc := sc.row "the holder builds" "holder" (.build [place "hbox" 60 30 holder])
  sc := sc.row "an element id is taken" "holder" (.build [place "hbox" 61 30 holder])
  sc := sc.row "an unknown kind" "holder" (.build [place "nbox" 62 30 holder (kind := "std/nothing@1")])
  sc := sc.row "a definition whose signature fails is placed, unattributed [X-27]" "holder"
    (.build [place "ghostbox" 63 30 holder (sig := forgedSig)])
  sc := sc.row "the holder re-parameterizes its box" "holder"
    (.build [.params "hbox" "std/box@1" (.obj [("color", .str "red")]) holder validSig])
  sc := sc.row "the agent builds like the holder" "agent" (.build [place "abox" 65 30 agent])
  sc := sc.row "only the holder bans" "agent" (.build [.ban visitor])
  sc := sc.row "only the holder grants" "agent" (.build [.grant (grantOf agent ⟨0, 0, 9, 9⟩ [.build])])
  sc := sc.row "only the holder re-enables a kind" "agent" (.build [.enable "plot/x"])
  sc := sc.row "the agent removes what anyone placed" "agent" (.build [.remove "abox"])
  sc := sc.row "the holder adds a floor" "holder" (.build [.floor (floor 0 0 10 10)])
  sc := sc.row "no such floor" "holder" (.build [.removeFloor 9])
  sc := sc.row "the holder removes the floor it added" "holder" (.build [.removeFloor 1])
  sc := sc.row "no such package" "holder" (.build [.unasset "pkg"])
  sc := sc.row "removing the spawn leaves the plot invalid" "holder" (.build [.removeZone "path"])
  sc := sc.row "no such zone to remove" "holder" (.build [.removeZone "attic"])
  -- building: the grantee, judged by footprints
  sc := sc.row "a grantee places in its region" "grantee" (.build [place "gbox" 20 85 grantee])
  sc := sc.row "not outside it" "grantee" (.build [place "gout" 50 85 grantee])
  sc := sc.row "a box centred on the region's edge crosses it" "grantee" (.build [place "gedge" 10 85 grantee])
  sc := sc.row "a 4 m wide box whose footprint fits" "grantee"
    (.build [place "gwide" 12 85 grantee (params := sized 4 1 2)])
  sc := sc.row "the same box a metre further crosses the edge" "grantee"
    (.build [place "gwide2" 11 85 grantee (params := sized 4 1 2)])
  sc := sc.row "turned by a quarter turn it fits" "grantee"
    (.build [place "gturn" 11 85 grantee (params := sized 4 1 2) (yaw := 90)])
  sc := sc.row "it moves its own element inside the region" "grantee" (.build [.moveEl "mine" (25, 0, 90) 0])
  sc := sc.row "not onto the edge" "grantee" (.build [.moveEl "mine" (30, 0, 90) 0])
  sc := sc.row "not out of the region" "grantee" (.build [.moveEl "mine" (35, 0, 90) 0])
  sc := sc.row "the holder's box is not its to move" "grantee" (.build [.moveEl "box" (61, 0, 90) 0])
  sc := sc.row "nor to remove" "grantee" (.build [.remove "box"])
  sc := sc.row "a zone inside the region (the reverse link is added, sorted)" "grantee"
    (.build [.zone (zone "nook" 20 95 ["path"])])
  sc := sc.row "a zone outside it" "grantee" (.build [.zone (zone "farz" 90 90 [])])
  sc := sc.row "the grantee edits its zone: a link to the hall too" "grantee"
    (.build [.zone (zone "nook" 20 95 ["path", "hall"])])
  sc := sc.row "a grantee does not remove a zone outside its region" "grantee" (.build [.removeZone "far"])
  sc := sc.row "it removes its zone; the reverse links go" "grantee" (.build [.removeZone "nook"])
  sc := sc.row "a grantee adds a floor inside its region" "grantee" (.build [.floor (floor 12 82 28 98)])
  sc := sc.row "not one crossing it" "grantee" (.build [.floor (floor 12 82 40 98)])
  sc := sc.row "nor does it remove the plot's floor" "grantee" (.build [.removeFloor 0])
  sc := sc.row "it removes its floor" "grantee" (.build [.removeFloor 1])
  sc := sc.row "grantees do not remove areas" "grantee" (.build [.removeArea "field"])
  sc := sc.row "grantees add areas" "grantee" (.build [.area { id := "annex" }])
  sc := sc.row "but do not edit existing ones" "grantee" (.build [.area { id := "field" }])
  sc := sc.row "not even the ones they added" "grantee" (.build [.area { id := "annex" }])
  sc := sc.row "the holder edits an area (its words: no `by`)" "holder" (.build [.area { id := "annex" }])
  sc := sc.row "grantees do not remove packages" "grantee" (.build [.unasset "pkg"])
  sc := sc.row "defining kinds needs the script right" "grantee" (.build [.kind (kindBy "plot/g" grantee)])
  sc := sc.row "a grantee does not ban" "grantee" (.build [.ban visitor])
  sc := sc.row "nor grant" "grantee" (.build [.grant (grantOf grantee ⟨0, 0, 9, 9⟩ [.build])])
  sc := sc.row "it removes its own element" "grantee" (.build [.remove "mine"])
  -- building: kinds
  sc := sc.row "the scripter deploys a kind it authored" "scripter" (.build [.kind (kindBy "plot/mine" scripter)])
  sc := sc.row "and deploys it again" "scripter" (.build [.kind (kindBy "plot/mine" scripter)])
  sc := sc.row "not a kind the holder authored" "scripter" (.build [.kind (kindBy "plot/holders" holder)])
  sc := sc.row "the holder redeploys any plot kind" "holder" (.build [.kind (kindBy "plot/mine" holder)])
  sc := sc.row "now plot/mine is the holder's: the scripter may not redeploy it" "scripter"
    (.build [.kind (kindBy "plot/mine" scripter)])
  -- grants come and go [X-28]
  sc := sc.row "the holder grants the visitor a region" "holder"
    (.build [.grant (grantOf visitor ⟨40, 20, 60, 40⟩ [.build])])
  sc := sc.row "the visitor, a grantee now, builds there" "visitor" (.build [place "vbox" 50 30 visitor])
  sc := sc.row "the holder revokes" "holder" (.build [.revoke visitor])
  sc := sc.row "the right is gone" "visitor" (.build [place "vbox2" 51 30 visitor])
  sc := sc.row "a grant not signed by the holder does not count" "holder"
    (.build [.grant (grantOf visitor ⟨40, 20, 60, 40⟩ [.build] (sig := forgedSig))])
  sc := sc.row "a grant for another plot does not count" "holder"
    (.build [.grant (grantOf visitor ⟨40, 20, 60, 40⟩ [.build] (plot := otherPlot))])
  sc := sc.row "the holder cannot ban itself" "holder" (.build [.ban holder])
  sc := sc.row "the holder bans the visitor, who is ejected" "holder" (.build [.ban visitor])
  sc := sc.row "ejected: not present" "visitor" (.move (some "hall") none)
  sc := sc.row "banned: no entry" "visitor" (.enter none false)
  sc := sc.row "the holder lifts the ban" "holder" (.build [.unban visitor])
  sc := sc.row "the visitor is back" "visitor" (.enter none false)
  -- the signed checks [X-20]
  sc := sc.row "a forged signature" "visitor" hello (sig := forgedSig)
  sc := sc.row "a stale action" "visitor" hello (tsOffset := -400)
  sc := sc.row "an action for a plot not served here" "visitor" hello (plot := otherPlot)
  sc := sc.row "a line, to be replayed" "visitor" hello
  sc := sc.replay "the same action again" "visitor" (sc.actions.size - 1)
  sc := sc.row "the expired agent walks to the desk like any person" "expired" (.move (some "desk") none)
  sc := sc.row "and has no agent rights there" "expired" (showText "hi")
  sc := sc.row "the holder leaves" "holder" .leave
  sc := sc.row "and cannot speak from outside" "holder" hello
  sc := sc.row "the holder's side may hold the floor longer" "agent" longLine
  -- sanctions reach a key in the middle of its session [X-7]
  sc := sc.suspend "the steward suspends the scripter's key: its presence is dropped" scripter
  sc := sc.row "a suspended key cannot speak" "scripter" hello
  sc := sc.row "nor build" "scripter" (.build [place "sbox2" 70 90 scripter])
  sc := sc.row "nor come back" "scripter" (.enter none false)
  sc := sc.denylist "the steward denylists the grantee's key: its presence is dropped" [denylisted, grantee]
  sc := sc.row "a denylisted key cannot act" "grantee" hello
  sc := sc.row "the agent is unaffected" "agent" (showText "still here")
  return sc

def sessionsJ : J :=
  .arr (sessions.map fun (name, s) =>
    .obj [("name", .str name), ("key", .str s.key), ("cert", match s.cert with | some c => c.toJ | none => .null),
      ("outcome", match admit goldenCrypto facts s now0 with | none => .str "welcome" | some e => .str e.name)])

/-- The projection of the final world the Python test compares with the served plot. -/
def finalJ (w : World) : J :=
  .obj [("elements", strsJ (w.info.elements.map (·.id))),
    ("unattributed", strsJ ((w.info.elements.filter fun e => !e.attributed goldenCrypto).map (·.id))),
    ("zones", strsJ (w.info.zones.map (·.id))), ("areas", strsJ (w.info.areas.map (·.id))),
    ("kinds", strsJ (w.info.kinds.map (·.id))), ("grants_to", strsJ ((w.info.validGrants goldenCrypto).map (·.to))),
    ("bans", strsJ w.bans),
    ("presences", .arr ((w.presences.mergeSort (fun a b => decide (a.key ≤ b.key))).map fun p =>
      .obj [("key", .str p.key), ("window", .bool p.window), ("zone", optStrJ p.zone)]))]

def infoJ (i : Info) : J :=
  .obj [("plot", plotJ i.plot), ("holder", .str i.holder), ("spawn", optStrJ i.spawn),
    ("areas", .arr (i.areas.map Area.toJ)), ("floors", .arr (i.floors.map Floor.toJ)),
    ("zones", .arr (i.zones.map Zone.toJ)), ("elements", .arr (i.elements.map Element.toJ)),
    ("kinds", .arr (i.kinds.map KindDef.toJ)), ("grants", .arr (i.grants.map Grant.toJ))]

def plotGolden : J :=
  let sc := script
  .obj [("keys", .arr (keys.map J.str)), ("plot", plotJ plot), ("t0", .int t0), ("now0", .int now0),
    ("valid_sig", .str validSig), ("forged_sig", .str forgedSig),
    ("facts", .obj [("prober", .str prober),
      ("agents", .arr (facts.agents.map fun (k, op, e) =>
        .obj [("agent", .str k), ("operator", .str op), ("expires", .int e)])),
      ("suspended", .arr (facts.suspendedKeys.map J.str)), ("denylisted", .arr (facts.denylisted.map J.str))]),
    ("constants", .obj [("errors", .arr (errorCodes.map J.str)), ("expressions", .arr (expressions.map J.str)),
      ("gestures", .arr (gestures.map J.str)), ("holder_only_ops", .arr (holderOnlyOps.map J.str)),
      ("ts_window_s", .int tsWindowS), ("max_visitor_line_ms", .int maxVisitorLineMs),
      ("min_duration_ms", .int minDurationMs), ("max_text", .int maxText), ("max_ops", .int maxOps),
      ("reach_m", .int reachM), ("max_presences", .int maxPresences), ("max_cert_s", .int maxCertS)]),
    ("info", infoJ info0), ("sessions", sessionsJ), ("rows", .arr sc.steps.toList), ("final", finalJ sc.world)]

end PlotG

def exportPlot (dir : String) : IO Unit := writeGolden (dir ++ "/plot_golden.json") PlotG.plotGolden

end Mindform.Xirang.Golden
