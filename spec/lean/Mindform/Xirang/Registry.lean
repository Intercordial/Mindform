import Mindform.Canon

/-!
# The Xirang registry: records, genesis and the state machine ([X-2], [X-9]..[X-14], [X-32], [X-37], [X-38])

The Lean reading of `src/mindform/xirang/records.py` and `registry.py`. The
registry is a deterministic state machine over an append-only log of signed
records; this file is the normative definition of what a record is, which
records a state accepts, and what they do. Everything is executable (the golden
set is computed from it), and the land rules of §9–§10 are theorems about it.

## Definitions and theorems (index)

Records ([X-2]): `Plot`, `Evidence`, `Target`, `Body` (one constructor per record
type with its own fields), `Record` (the common fields and a body), `Record.toJ`,
`Record.unsignedJ`; the grammar `endpointProblem`, `validKey`, `validSig`,
`validHash`, `Record.ofJ` (a JSON value is a record only if it has a canonical
encoding (`J.wf`: Python's `CanonError` is `malformed`), exactly the fields of its
type, each well formed, and its canonical encoding is at most `maxRecordBytes`). `Code` are the rejection codes (`records.CODES`).

Genesis (§11): `Params` (the same names as `DEFAULT_PARAMS`), `Genesis`,
`Genesis.toJ`, `Genesis.world` (= `digest[:16]`), `Genesis.valid`.

State ([X-9], [X-10]): `PlotEntry`, `State`, `State.initial`, `State.status`
(free / live / ruin_grace / ruin_open), `State.isSuspendedKey`, `Crypto` (the
signature checks the machine is given), `commonChecks`, `rule` (entitlement and
validity, one case per record type, giving an `Effect`), `runEffect`,
`bookkeep`, `applyR` (typed record), `step` (JSON record: parse, then
`applyR`), `replay` (a fold of `step` over the log), `State.dump`.

Theorems (each names its spec statement; all proved, no `sorry`):
* `replay_snoc` ([X-9]): a replica continues from the state it holds; `State.dump_inj`,
  `replay_dump_inj`: the dump a node serves determines its state (two replicas of one
  world with equal dumps hold equal states). `replay` is by definition the fold of
  `stepEntry` over the log, so "the state depends on nothing but the genesis and the
  ordered, timed records" is its shape, not a theorem.
* `rejected_leaves_state` ([X-10]): a rejection is a code, never a state.
* `seq_monotone` ([X-10]): an accepted record's `seq` exceeds the signer's last and
  becomes it; `no_replay`: the same record is never accepted twice.
* `accepted_record_signed_by_signer`, `accepted_record_not_forged` ([X-10], [X-14]):
  under the real checks (`realCrypto`) an accepted record carries its signer's signature
  over its unsigned form, which no other key produced (`verify_sound`, `sign_keys_disjoint`).
* `claim_adjacent` ([X-11]): an accepted claim is of an unsuspended plot that is
  free next to a plot that is not free, or an open ruin.
* `no_taking_active_land` ([X-14], [X-12]): an accepted record changes the holder
  of a live plot only by the accept of the key the holder offered it to, and
  makes it a ruin only by the holder's release or the prober's lapse.
* `offer_by_holder_only` ([X-12]): only the holder's transfer creates an offer.
* `ruin_grace` ([X-13]): a ruin in grace comes back to life only through its
  former holder's restore; `ruin_open_claimable`: an open ruin can be claimed by
  anyone; `claim_keeps_snapshot`: a claim keeps the ruin's snapshot.
* `lapse_frozen_by_suspension`, `lapsed_ruin_stays_in_grace`,
  `unsuspend_restarts_window`, `unsuspend_key_thaws` ([X-14], [X-38]): no lapse of a
  suspended plot or of a plot whose holder is suspended; a lapsed ruin stays in grace
  while its former holder is suspended; unsuspending a plot restarts its lapse window;
  unsuspending a key restarts the windows of its live plots and renews the grace of
  its lapsed ruins (`PlotEntry.thaw`).
* `steward_bounds`, `steward_cannot_lapse`, `holder_rules_bind_everyone`,
  `steward_only` ([X-37], [X-38]): the steward's own record types touch no
  plot's tenancy; the steward signs no lapse; the holder-only records are
  accepted from the holder alone, the steward included; suspend, unsuspend and
  publish come from the steward alone.

Helper lemmas (`applyR_ok`, `commonChecks_ok`, `rule_*`, `plot?_*`, ...) live in
the sections `Lemmas` and `RuleLemmas`.
-/

namespace Mindform.Xirang

open Mindform.Canon

/-! ## Association lists (the model's tables) -/

namespace AList

variable {κ α : Type} [DecidableEq κ]

def get? : List (κ × α) → κ → Option α
  | [], _ => none
  | (k', v) :: l, k => if k' = k then some v else get? l k

def has (l : List (κ × α)) (k : κ) : Bool := (get? l k).isSome

def set : List (κ × α) → κ → α → List (κ × α)
  | [], k, v => [(k, v)]
  | (k', v') :: l, k, v => if k' = k then (k, v) :: l else (k', v') :: set l k v

def erase : List (κ × α) → κ → List (κ × α)
  | [], _ => []
  | (k', v') :: l, k => if k' = k then l else (k', v') :: erase l k

theorem get?_set_self (l : List (κ × α)) (k : κ) (v : α) : get? (set l k v) k = some v := by
  induction l with
  | nil => simp [set, get?]
  | cons kv l ih => cases kv; simp only [set]; split <;> simp_all [get?]

theorem get?_set_ne (l : List (κ × α)) (k k' : κ) (v : α) (h : k' ≠ k) : get? (set l k v) k' = get? l k' := by
  induction l with
  | nil => simp [set, get?, Ne.symm h]
  | cons kv l ih =>
    cases kv
    simp only [set]
    split
    · subst ‹_ = k›; simp [get?, Ne.symm h]
    · simp_all [get?]

theorem get?_erase_self (l : List (κ × α)) (k : κ) (hnd : (l.map (·.1)).Nodup) : get? (erase l k) k = none := by
  induction l with
  | nil => simp [erase, get?]
  | cons kv l ih =>
    cases kv with
    | mk k₁ v₁ =>
      simp only [List.map_cons, List.nodup_cons, List.mem_map] at hnd
      simp only [erase]
      split
      · subst ‹k₁ = k›
        clear ih
        induction l with
        | nil => simp [get?]
        | cons kv' l' ih' =>
          cases kv'
          simp only [get?]
          split
          · exact absurd ⟨_, List.mem_cons_self, by simp_all⟩ hnd.1
          · exact ih' ⟨fun ⟨x, hx, he⟩ => hnd.1 ⟨x, List.mem_cons_of_mem _ hx, he⟩, hnd.2.of_cons⟩
      · simp only [get?]; split
        · exact absurd ‹k₁ = k› ‹_›
        · exact ih hnd.2

theorem get?_erase_ne (l : List (κ × α)) (k k' : κ) (h : k' ≠ k) : get? (erase l k) k' = get? l k' := by
  induction l with
  | nil => simp [erase, get?]
  | cons kv l ih =>
    cases kv
    simp only [erase]
    split
    · subst ‹_ = k›; simp [get?, Ne.symm h]
    · simp_all [get?]

theorem get?_map_snd (l : List (κ × α)) (f : α → α) (k : κ) :
    get? (l.map fun kv => (kv.1, f kv.2)) k = (get? l k).map f := by
  induction l with
  | nil => rfl
  | cons kv l ih => cases kv; simp only [List.map_cons, get?]; split <;> simp_all

end AList

/-! ## Records ([X-2]) -/

/-- A plot index `(i, j)` with `|i|, |j| < 2^31` (`geometry.is_plot`). -/
abbrev Plot := Int × Int

def plotLimit : Int := 2 ^ 31

def Plot.valid (p : Plot) : Bool := decide (-plotLimit < p.1 ∧ p.1 < plotLimit ∧ -plotLimit < p.2 ∧ p.2 < plotLimit)

/-- The four edge-adjacent plots (east, west, south, north). -/
def neighbours (p : Plot) : List Plot := [(p.1 + 1, p.2), (p.1 - 1, p.2), (p.1, p.2 + 1), (p.1, p.2 - 1)]

/-- `"i,j"` (`geometry.plot_key`). -/
def plotKey (p : Plot) : String := toString p.1 ++ "," ++ toString p.2

abbrev Hash := String

/-- Compact lapse evidence ([X-32]). -/
structure Evidence where
  first : Nat
  last : Nat
  count : Nat
  maxGap : Nat
  codes : List (String × Nat)
  probes : Hash
  snapshot : Option Hash
deriving Repr, BEq, DecidableEq

inductive Target where
  | plot (p : Plot)
  | key (k : Key)
deriving Repr, BEq, DecidableEq

/-- The type-specific part of a record: one constructor per record type, with
exactly the fields `records.FIELDS` lists. -/
inductive Body where
  | claim (plot : Plot) (endpoint : String)
  | update (plot : Plot) (endpoint : String)
  | transfer (plot : Plot) (to : Key) (snapshot : Option Hash)
  | cancel (plot : Plot)
  | accept (plot : Plot) (endpoint : String)
  | release (plot : Plot) (snapshot : Option Hash)
  | restore (plot : Plot) (endpoint : String)
  | lapse (plot : Plot) (evidence : Evidence)
  | suspend (target : Target) (reason : String)
  | unsuspend (target : Target) (reason : String)
  | publish (doc : String) (version : Nat) (hash : Hash)
  | certify (agent : Key) (issued expires : Nat) (consent : Sig)
deriving Repr, BEq, DecidableEq

def Body.typeName : Body → String
  | .claim .. => "claim" | .update .. => "update" | .transfer .. => "transfer" | .cancel .. => "cancel"
  | .accept .. => "accept" | .release .. => "release" | .restore .. => "restore" | .lapse .. => "lapse"
  | .suspend .. => "suspend" | .unsuspend .. => "unsuspend" | .publish .. => "publish" | .certify .. => "certify"

/-- A record: the common fields and the body. -/
structure Record where
  world : String
  signer : Key
  seq : Nat
  sig : Sig
  body : Body
deriving Repr, BEq, DecidableEq

def typeNames : List String :=
  ["claim", "update", "transfer", "cancel", "accept", "release", "restore", "lapse", "suspend", "unsuspend",
    "publish", "certify"]

/-- `records.FIELDS`: the fields of each type besides the common ones. -/
def typeFields : String → Option (List String)
  | "claim" => some ["plot", "endpoint"]
  | "update" => some ["plot", "endpoint"]
  | "transfer" => some ["plot", "to", "snapshot"]
  | "cancel" => some ["plot"]
  | "accept" => some ["plot", "endpoint"]
  | "release" => some ["plot", "snapshot"]
  | "restore" => some ["plot", "endpoint"]
  | "lapse" => some ["plot", "evidence"]
  | "suspend" => some ["target", "reason"]
  | "unsuspend" => some ["target", "reason"]
  | "publish" => some ["doc", "version", "hash"]
  | "certify" => some ["agent", "issued", "expires", "consent"]
  | _ => none

def commonFields : List String := ["type", "world", "signer", "seq", "sig"]

def reasons : List String :=
  ["illegal_content", "abuse", "spam", "malware", "impersonation", "copyright", "privacy", "security",
    "appeal_granted", "mistake"]

def probeCodes : List String := ["ok", "unreachable", "refused", "timeout", "bad_snapshot", "wrong_holder"]

def failureCodes : List String := probeCodes.drop 1

def docs : List String := ["vocab", "denylist"]

def maxRecordBytes : Nat := 2048
def maxEndpointBytes : Nat := 200
def maxVersion : Int := 2 ^ 31
def maxCount : Int := 2 ^ 31
def maxCertS : Nat := 366 * 86400
def hour : Nat := 3600

/-! ### JSON form -/

def plotJ (p : Plot) : J := .arr [.int p.1, .int p.2]

def optHashJ : Option Hash → J
  | none => .null
  | some h => .str h

def Evidence.toJ (e : Evidence) : J :=
  .obj [("first", .int e.first), ("last", .int e.last), ("count", .int e.count), ("max_gap", .int e.maxGap),
    ("codes", .obj (e.codes.map fun (c, n) => (c, .int n))), ("probes", .str e.probes),
    ("snapshot", optHashJ e.snapshot)]

def Target.toJ : Target → J
  | .plot p => .obj [("plot", plotJ p)]
  | .key k => .obj [("key", .str k)]

def Body.fields : Body → List (String × J)
  | .claim p ep => [("plot", plotJ p), ("endpoint", .str ep)]
  | .update p ep => [("plot", plotJ p), ("endpoint", .str ep)]
  | .transfer p to snap => [("plot", plotJ p), ("to", .str to), ("snapshot", optHashJ snap)]
  | .cancel p => [("plot", plotJ p)]
  | .accept p ep => [("plot", plotJ p), ("endpoint", .str ep)]
  | .release p snap => [("plot", plotJ p), ("snapshot", optHashJ snap)]
  | .restore p ep => [("plot", plotJ p), ("endpoint", .str ep)]
  | .lapse p ev => [("plot", plotJ p), ("evidence", ev.toJ)]
  | .suspend t r => [("target", t.toJ), ("reason", .str r)]
  | .unsuspend t r => [("target", t.toJ), ("reason", .str r)]
  | .publish d v h => [("doc", .str d), ("version", .int v), ("hash", .str h)]
  | .certify a i e c => [("agent", .str a), ("issued", .int i), ("expires", .int e), ("consent", .str c)]

/-- The record without its signature: what the signature covers (`canon.unsigned`). -/
def Record.unsignedJ (r : Record) : J :=
  .obj ([("type", .str r.body.typeName), ("world", .str r.world), ("signer", .str r.signer), ("seq", .int r.seq)] ++
    r.body.fields)

/-- The record as the JSON object the log holds. -/
def Record.toJ (r : Record) : J :=
  .obj ([("type", .str r.body.typeName), ("world", .str r.world), ("signer", .str r.signer), ("seq", .int r.seq),
    ("sig", .str r.sig)] ++ r.body.fields)

/-! ### Field grammars -/

def isLowerHex (c : Char) : Bool := c.isDigit || ('a' ≤ c && c ≤ 'f')
def isHexDigit (c : Char) : Bool := c.isDigit || ('a' ≤ c && c ≤ 'f') || ('A' ≤ c && c ≤ 'F')
def isLowerAlnum (c : Char) : Bool := c.isDigit || c.isLower

def validHash (s : String) : Bool := s.length == 64 && s.toList.all isLowerHex
def validWorld (s : String) : Bool := s.length == 16 && s.toList.all isLowerHex

def b64Char (c : Char) : Bool := c.isAlphanum || c = '+' || c = '/'

/-- Canonical base64 of exactly `size` bytes (`records._canonical_b64`): the right
length, the alphabet, the padding, and zero padding bits. -/
def canonicalB64 (s : String) (size : Nat) : Bool :=
  let cs := s.toList
  let len := 4 * ((size + 2) / 3)
  cs.length == len &&
    match size % 3 with
    | 0 => cs.all b64Char
    | 1 => (cs.take (len - 2)).all b64Char && cs.drop (len - 2) == ['=', '=']
        && ['A', 'Q', 'g', 'w'].contains (cs.getD (len - 3) ' ')
    | _ => (cs.take (len - 1)).all b64Char && cs.drop (len - 1) == ['=']
        && "AEIMQUYcgkosw048".toList.contains (cs.getD (len - 2) ' ')

/-- An Ed25519 public key as text. Python also checks that it is a valid point of
the main subgroup (`crypto_core_ed25519_is_valid_point`); the model cannot, so a
`Key` is any canonical base64 of 32 bytes. -/
def validKey (s : String) : Bool := canonicalB64 s 32

/-- A signature as text: canonical base64 of 64 bytes (whether it verifies is separate). -/
def validSig (s : String) : Bool := canonicalB64 s 64

def intIn (v : J) (lo hi : Int) : Bool :=
  match v with
  | .int n => decide (lo ≤ n ∧ n < hi)
  | _ => false

def validTime (v : J) : Bool := intIn v 0 maxSafe

/-! ### Endpoints -/

def hostChar (c : Char) : Bool := c.isAlphanum || c = '.' || c = '-'
def v6Char (c : Char) : Bool := isHexDigit c || c = ':' || c = '.'
def pathChar (c : Char) : Bool := c.isAlphanum || c = '/' || c = '_' || c = '.' || c = '-'

def splitOn (sep : Char) : List Char → List (List Char)
  | [] => [[]]
  | c :: cs => if c = sep then [] :: splitOn sep cs
    else match splitOn sep cs with
      | [] => [[c]]
      | g :: gs => (c :: g) :: gs

def digitsToNat (cs : List Char) : Nat := cs.foldl (fun n c => 10 * n + (c.toNat - 48)) 0

def hexToNat (cs : List Char) : Nat := cs.foldl (fun n c =>
  16 * n + (if c.isDigit then c.toNat - 48 else if c.isLower then c.toNat - 87 else c.toNat - 55)) 0

/-- `LABEL_RE`: `[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?`. -/
def validLabel (l : List Char) : Bool :=
  match l with
  | [] => false
  | [c] => isLowerAlnum c
  | c :: rest => l.length ≤ 63 && isLowerAlnum c && isLowerAlnum (rest.getLast!) &&
      rest.all (fun d => isLowerAlnum d || d = '-')

def dnsName (host : List Char) : Bool :=
  host.length ≤ 253 &&
    let labels := splitOn '.' host
    labels.all validLabel && !(labels.getLast!.all Char.isDigit)

/-- `IPV4_RE`: four groups of `0 | [1-9][0-9]{0,2}`. -/
def ipv4Syntax (host : List Char) : Option (List Nat) :=
  let parts := splitOn '.' host
  let okPart (p : List Char) : Bool := match p with
    | ['0'] => true
    | c :: rest => c.isDigit && c ≠ '0' && rest.length ≤ 2 && rest.all Char.isDigit
    | [] => false
  if parts.length == 4 && parts.all okPart then some (parts.map digitsToNat) else none

/-- The fixed list of non-public IPv4 ranges (`records.NON_PUBLIC_V4`). -/
def publicV4 (o : List Nat) : Bool :=
  match o with
  | [a, b, c, _] =>
    !(a == 0 || a == 10 || (a == 100 && 64 ≤ b && b ≤ 127) || a == 127 || (a == 169 && b == 254) ||
      (a == 172 && 16 ≤ b && b ≤ 31) || (a == 192 && b == 0 && c == 0) || (a == 192 && b == 0 && c == 2) ||
      (a == 192 && b == 88 && c == 99) || (a == 192 && b == 168) || (a == 198 && (b == 18 || b == 19)) ||
      (a == 198 && b == 51 && c == 100) || (a == 203 && b == 0 && c == 113) || a ≥ 224)
  | _ => false

/-- Split at the first `::`, if any (and reject a second one). -/
def splitDoubleColon : List Char → Option (List Char × Option (List Char))
  | [] => some ([], none)
  | ':' :: ':' :: rest =>
    if (rest.zip (rest.drop 1)).any (fun (a, b) => a = ':' ∧ b = ':') then none else some ([], some rest)
  | c :: rest => (splitDoubleColon rest).map fun (l, r) => (c :: l, r)

def v6Groups (side : List Char) : Option (List Nat) :=
  if side.isEmpty then some [] else
  let gs := splitOn ':' side
  if gs.all (fun g => 1 ≤ g.length && g.length ≤ 4 && g.all isHexDigit) then some (gs.map hexToNat) else none

/-- The 8 hextets of an IPv6 address text (Python's `ipaddress.IPv6Address` parse, without dotted quads). -/
def parseV6 (s : List Char) : Option (List Nat) := do
  if s.any (· = '.') then none
  let (l, r) ← splitDoubleColon s
  let left ← v6Groups l
  match r with
  | none => if left.length == 8 then some left else none
  | some r =>
    let right ← v6Groups r
    if left.length + right.length ≤ 7 then
      some (left ++ List.replicate (8 - left.length - right.length) 0 ++ right)
    else none

/-- Python's `compressed` form: the leftmost longest run of two or more zero hextets becomes `::`. -/
def compressV6 (hs : List Nat) : List Char :=
  let hex (n : Nat) : List Char := Nat.toDigits 16 n
  let runs := (List.range 8).map fun i => (i, ((hs.drop i).takeWhile (· = 0)).length)
  let best := runs.foldl (fun (b : Nat × Nat) r => if r.2 > b.2 then r else b) (0, 0)
  if best.2 ≥ 2 then
    let before := hs.take best.1
    let after := hs.drop (best.1 + best.2)
    sepBy ':' (before.map hex) ++ [':', ':'] ++ sepBy ':' (after.map hex)
  else sepBy ':' (hs.map hex)

def publicV6 (h : List Nat) : Bool :=
  match h with
  | g0 :: g1 :: _ =>
    0x2000 ≤ g0 && g0 ≤ 0x3fff && !(g0 == 0x2001 && g1 < 0x200) && !(g0 == 0x2001 && g1 == 0xdb8) &&
      !(g0 == 0x2002) && !(g0 == 0x3fff && g1 < 0x1000)
  | _ => false

def ipv4Mapped (h : List Nat) : Bool := h.take 5 == [0, 0, 0, 0, 0] && h.getD 5 0 == 0xffff

def hostProblem (host : List Char) (isLocal : Bool) : Option String :=
  match host with
  | '[' :: inner =>
    match parseV6 (inner.dropLast) with
    | none => some "bad IPv6 address"
    | some h =>
      if ipv4Mapped h then some "an IPv4-mapped IPv6 address is not an endpoint host"
      else if compressV6 h ≠ inner.dropLast then some "IPv6 address not in its compressed lower-case form"
      else if !isLocal && !publicV6 h then some "non-public address"
      else none
  | _ =>
    match ipv4Syntax host with
    | some octets =>
      if octets.any (· > 255) then some "bad IPv4 address"
      else if !isLocal && !publicV4 octets then some "non-public address"
      else none
    | none =>
      if dnsName host then
        if !isLocal && (host = "localhost".toList || host.reverse.take 10 = ".localhost".toList.reverse) then
          some "localhost is not a public endpoint"
        else none
      else some "host is not a lower-case DNS name, dotted IPv4 address or [IPv6] address"

def splitHost : List Char → Option (List Char × List Char)
  | '[' :: cs =>
    let inner := cs.takeWhile v6Char
    match cs.drop inner.length with
    | ']' :: rest => if inner.isEmpty then none else some ('[' :: inner ++ [']'], rest)
    | _ => none
  | cs =>
    let h := cs.takeWhile hostChar
    if h.isEmpty then none else some (h, cs.drop h.length)

def pathOk : List Char → Bool
  | [] => true
  | '/' :: rest => rest.all pathChar
  | _ => false

/-- Why `s` is not an endpoint in canonical form (`records.endpoint_problem`); `none` if it is one. -/
def endpointProblem (s : String) (isLocal : Bool) : Option String :=
  if s.utf8ByteSize > maxEndpointBytes then some "longer than 200 bytes" else
  let cs := s.toList
  let (scheme, rest) :=
    if cs.take 6 = "wss://".toList then ("wss", cs.drop 6)
    else if cs.take 5 = "ws://".toList then ("ws", cs.drop 5) else ("", cs)
  if scheme = "" then some "not ws[s]://host[:port][/path]" else
  match splitHost rest with
  | none => some "not ws[s]://host[:port][/path]"
  | some (host, rest) =>
    let portPath : Option (Option (List Char)) :=  -- none: syntax error; some port
      match rest with
      | ':' :: r =>
        let ds := r.takeWhile Char.isDigit
        if 1 ≤ ds.length && ds.length ≤ 5 && pathOk (r.drop ds.length) then some (some ds) else none
      | r => if pathOk r then some none else none
    match portPath with
    | none => some "not ws[s]://host[:port][/path]"
    | some port =>
      if host.any Char.isUpper then some "host must be lower case" else
      let portProblem : Option String := match port with
        | none => none
        | some ds =>
          let n := digitsToNat ds
          if (ds.length > 1 && ds.head? = some '0') || n < 1 || n > 65535 then
            some "port must be 1..65535 without leading zeros"
          else if n == (if scheme = "ws" then 80 else 443) then some "the scheme's default port must be left out"
          else none
      match portProblem with
      | some p => some p
      | none => hostProblem host isLocal

def validEndpoint (s : String) (isLocal : Bool) : Bool := (endpointProblem s isLocal).isNone

/-! ## Genesis (§11) -/

/-- The genesis parameters, with the names of `registry.DEFAULT_PARAMS`. -/
structure Params where
  plot_edge : Nat := 128
  records_per_hour : Nat := 30
  claims_per_hour : Nat := 600
  offer_s : Nat := 7 * 86400
  probe_s : Nat := 3600
  lapse_s : Nat := 7 * 86400
  grace_s : Nat := 30 * 86400
  elements : Nat := 4096
  info_bytes : Nat := 1048576
  state_bytes : Nat := 4096
  states_bytes : Nat := 1048576
  script_ms : Nat := 50
  script_bytes : Nat := 16777216
  script_events : Nat := 8
  script_messages : Nat := 8
  script_depth : Nat := 4
  asset_file_bytes : Nat := 16777216
  asset_plot_bytes : Nat := 134217728
deriving Repr, DecidableEq, Inhabited

def Params.toJ (p : Params) : J :=
  .obj [("plot_edge", .int p.plot_edge), ("records_per_hour", .int p.records_per_hour),
    ("claims_per_hour", .int p.claims_per_hour), ("offer_s", .int p.offer_s), ("probe_s", .int p.probe_s),
    ("lapse_s", .int p.lapse_s), ("grace_s", .int p.grace_s), ("elements", .int p.elements),
    ("info_bytes", .int p.info_bytes), ("state_bytes", .int p.state_bytes), ("states_bytes", .int p.states_bytes),
    ("script_ms", .int p.script_ms), ("script_bytes", .int p.script_bytes), ("script_events", .int p.script_events),
    ("script_messages", .int p.script_messages), ("script_depth", .int p.script_depth),
    ("asset_file_bytes", .int p.asset_file_bytes), ("asset_plot_bytes", .int p.asset_plot_bytes)]

def Params.all (p : Params) : List Nat :=
  [p.plot_edge, p.records_per_hour, p.claims_per_hour, p.offer_s, p.probe_s, p.lapse_s, p.grace_s, p.elements,
    p.info_bytes, p.state_bytes, p.states_bytes, p.script_ms, p.script_bytes, p.script_events, p.script_messages,
    p.script_depth, p.asset_file_bytes, p.asset_plot_bytes]

/-- The genesis plot. -/
def genesisPlot : Plot := (0, 0)

/-- A genesis: the steward and the prober (two different keys), whether endpoints
may be isLocal, the parameters, and the endpoint of plot `(0, 0)` ([X-11]). -/
structure Genesis where
  steward : Key
  prober : Key
  time : Nat
  isLocal : Bool
  params : Params
  endpoint : String
deriving Repr, DecidableEq, Inhabited

/-- The genesis document (`make_genesis`), whose digest names the world. -/
def Genesis.toJ (g : Genesis) : J :=
  .obj [("xirang", .int 1), ("steward", .str g.steward), ("prober", .str g.prober), ("time", .int g.time),
    ("local", .bool g.isLocal), ("params", g.params.toJ),
    ("plots", .arr [.obj [("plot", plotJ genesisPlot), ("endpoint", .str g.endpoint)]])]

/-- The world id: `digest(genesis)[:16]`. -/
def Genesis.world (g : Genesis) : String := String.ofList ((digest g.toJ).toList.take 16)

/-- What `Genesis.parse` checks beyond the shape of the document. -/
def Genesis.valid (g : Genesis) : Bool :=
  validKey g.steward && validKey g.prober && g.steward != g.prober && decide ((g.time : Int) < maxSafe) &&
    g.params.all.all (fun v => 1 ≤ v ∧ (v : Int) < maxSafe) && g.params.plot_edge == 128 &&
    validEndpoint g.endpoint g.isLocal

/-! ## Parsing a record from JSON ([X-2]) -/

/-- The rejection codes (`records.CODES`), in check order ([X-10]). -/
inductive Code where
  | malformed | wrongWorld | badSignature | suspended | staleSeq | rateLimited | notEntitled | invalid
deriving DecidableEq, Repr

def Code.name : Code → String
  | .malformed => "malformed" | .wrongWorld => "wrong_world" | .badSignature => "bad_signature"
  | .suspended => "suspended" | .staleSeq => "stale_seq" | .rateLimited => "rate_limited"
  | .notEntitled => "not_entitled" | .invalid => "invalid"

def J.get? (j : J) (k : String) : Option J :=
  match j with
  | .obj kvs => AList.get? kvs k
  | _ => none

def strField (kvs : List (String × J)) (name : String) : Except String String :=
  match AList.get? kvs name with
  | some (.str s) => .ok s
  | _ => .error (name ++ ": ill-formed")

def intField (kvs : List (String × J)) (name : String) (lo hi : Int) : Except String Nat :=
  match AList.get? kvs name with
  | some (.int n) => if lo ≤ n ∧ n < hi then .ok n.toNat else .error (name ++ ": ill-formed")
  | _ => .error (name ++ ": ill-formed")

def plotOfJ : J → Option Plot
  | .arr [.int i, .int j] => if Plot.valid (i, j) then some (i, j) else none
  | _ => none

def plotField (kvs : List (String × J)) : Except String Plot :=
  match (AList.get? kvs "plot").bind plotOfJ with
  | some p => .ok p
  | none => .error "plot: ill-formed"

def keyField (kvs : List (String × J)) (name : String) : Except String Key := do
  let s ← strField kvs name
  if validKey s then pure s else throw (name ++ ": ill-formed")

def hashField (kvs : List (String × J)) (name : String) : Except String Hash := do
  let s ← strField kvs name
  if validHash s then pure s else throw (name ++ ": ill-formed")

def snapshotField (kvs : List (String × J)) (name : String) : Except String (Option Hash) :=
  match AList.get? kvs name with
  | some .null => .ok none
  | some (.str s) => if validHash s then .ok (some s) else .error (name ++ ": ill-formed")
  | _ => .error (name ++ ": ill-formed")

def endpointField (kvs : List (String × J)) (isLocal : Bool) : Except String String := do
  let s ← strField kvs "endpoint"
  match endpointProblem s isLocal with
  | none => pure s
  | some p => throw ("endpoint: " ++ p)

def sigField (kvs : List (String × J)) (name : String) : Except String Sig := do
  let s ← strField kvs name
  if validSig s then pure s else throw (name ++ ": ill-formed")

def sortedKeys (kvs : List (String × J)) : List String := (kvs.map (·.1)).mergeSort (fun a b => decide (a ≤ b))

def exactFields (kvs : List (String × J)) (expected : List String) : Bool :=
  sortedKeys kvs == expected.mergeSort (fun a b => decide (a ≤ b))

def targetField (kvs : List (String × J)) : Except String Target :=
  match AList.get? kvs "target" with
  | some (.obj [("plot", p)]) => match plotOfJ p with
    | some p => .ok (.plot p)
    | none => .error "target: bad target plot"
  | some (.obj [("key", .str k)]) => if validKey k then .ok (.key k) else .error "target: bad target key"
  | _ => .error "target must be {plot: [i, j]} or {key: KEY}"

def codeEntry : String × J → Except String (String × Nat)
  | (c, .int n) =>
    if probeCodes.contains c ∧ 0 ≤ n ∧ n < maxCount then .ok (c, n.toNat)
    else .error "evidence.codes must map probe codes to counts"
  | _ => .error "evidence.codes must map probe codes to counts"

def evidenceField (kvs : List (String × J)) : Except String Evidence := do
  let some (.obj ev) := AList.get? kvs "evidence" | throw "evidence: ill-formed"
  unless exactFields ev ["first", "last", "count", "max_gap", "codes", "probes", "snapshot"] do
    throw "evidence must have exactly its fields"
  let first ← intField ev "first" 0 maxSafe
  let last ← intField ev "last" 0 maxSafe
  let maxGap ← intField ev "max_gap" 0 maxSafe
  let count ← intField ev "count" 0 maxCount
  let some (.obj codes) := AList.get? ev "codes" | throw "evidence.codes must map probe codes to counts"
  unless noDupKeys codes do throw "evidence.codes must map probe codes to counts"
  let codes ← codes.mapM codeEntry
  let probes ← hashField ev "probes"
  let snapshot ← snapshotField ev "snapshot"
  pure { first, last, count, maxGap, codes, probes, snapshot }

def bodyOfJ (g : Genesis) (ty : String) (kvs : List (String × J)) : Except String Body :=
  match ty with
  | "claim" => do pure (.claim (← plotField kvs) (← endpointField kvs g.isLocal))
  | "update" => do pure (.update (← plotField kvs) (← endpointField kvs g.isLocal))
  | "transfer" => do pure (.transfer (← plotField kvs) (← keyField kvs "to") (← snapshotField kvs "snapshot"))
  | "cancel" => do pure (.cancel (← plotField kvs))
  | "accept" => do pure (.accept (← plotField kvs) (← endpointField kvs g.isLocal))
  | "release" => do pure (.release (← plotField kvs) (← snapshotField kvs "snapshot"))
  | "restore" => do pure (.restore (← plotField kvs) (← endpointField kvs g.isLocal))
  | "lapse" => do pure (.lapse (← plotField kvs) (← evidenceField kvs))
  | "suspend" => do
    let r ← strField kvs "reason"
    unless reasons.contains r do throw "reason: ill-formed"
    pure (.suspend (← targetField kvs) r)
  | "unsuspend" => do
    let r ← strField kvs "reason"
    unless reasons.contains r do throw "reason: ill-formed"
    pure (.unsuspend (← targetField kvs) r)
  | "publish" => do
    let d ← strField kvs "doc"
    unless docs.contains d do throw "doc: ill-formed"
    pure (.publish d (← intField kvs "version" 1 maxVersion) (← hashField kvs "hash"))
  | "certify" => do
    let agent ← keyField kvs "agent"
    let issued ← intField kvs "issued" 0 maxSafe
    let expires ← intField kvs "expires" 0 maxSafe
    unless issued < expires ∧ expires ≤ issued + maxCertS do throw "expires: ill-formed"
    pure (.certify agent issued expires (← sigField kvs "consent"))
  | _ => throw "type must be one of the record types"

/-- A JSON value as a record of this genesis ([X-2]): exactly the fields of its
type, each well formed, canonical size within bounds (`records.validate`). -/
def Record.ofJ (g : Genesis) (j : J) : Except String Record := do
  let .obj kvs := j | throw "a record is a JSON object"
  unless (normalize j).wf do throw "no canonical encoding (CanonError: number out of range, nested too deeply, duplicate keys)"
  let some (.str ty) := AList.get? kvs "type" | throw "type must be one of the record types"
  let some fields := typeFields ty | throw "type must be one of the record types"
  unless exactFields kvs (commonFields ++ fields) do throw (ty ++ ": missing or unexpected fields")
  let world ← strField kvs "world"
  unless validWorld world do throw "world: ill-formed"
  let signer ← keyField kvs "signer"
  let seq ← intField kvs "seq" 1 maxSafe
  let sig ← sigField kvs "sig"
  let body ← bodyOfJ g ty kvs
  unless (canonicalBytes j).size ≤ maxRecordBytes do throw "canonical record longer than 2048 bytes"
  pure { world, signer, seq, sig, body }

/-! ## State ([X-9]) -/

inductive PlotStatus where
  | live | ruin
deriving DecidableEq, Repr, BEq

/-- One plot of the registry (`registry.PlotEntry`). -/
structure PlotEntry where
  status : PlotStatus
  /-- live: the holder; ruin: the former holder -/
  holder : Key
  endpoint : Option String
  /-- (to, deadline, snapshot) -/
  offer : Option (Key × Nat × Option Hash)
  /-- ruin: the former holder may restore while `now < graceUntil` -/
  graceUntil : Option Nat
  snapshot : Option Hash
  /-- when the plot became live from free or ruin (claim, restore) -/
  tenureSince : Nat
  /-- `max(tenureSince, last unsuspension of the plot or of its holder)` -/
  tenureReset : Nat
  /-- a ruin made by the lapse rule (not released): suspension freezes and extends its grace -/
  lapsed : Bool
deriving DecidableEq, Repr, BEq

/-- The registry state at some height of the log (`registry.RegistryState`). -/
structure State where
  genesis : Genesis
  world : String
  height : Nat
  time : Nat
  plots : List (Plot × PlotEntry)
  seq : List (Key × Nat)
  /-- signer -> times of its accepted records in the last hour -/
  recent : List (Key × List Nat)
  /-- times of the accepted claims in the last hour (everyone's) -/
  recentClaims : List Nat
  suspendedPlots : List (Plot × String)
  suspendedKeys : List (Key × String)
  /-- agent key -> (operator, expires) -/
  agents : List (Key × (Key × Nat))
  /-- doc name -> (version, hash) -/
  docs : List (String × (Nat × Hash))
deriving Repr, Inhabited

def State.params (s : State) : Params := s.genesis.params
def State.steward (s : State) : Key := s.genesis.steward
def State.prober (s : State) : Key := s.genesis.prober

/-- The state at height 0: the steward holds plot `(0, 0)` ([X-11]). -/
def State.initial (g : Genesis) : State :=
  { genesis := g, world := g.world, height := 0, time := g.time,
    plots := [(genesisPlot,
      { status := .live, holder := g.steward, endpoint := some g.endpoint, offer := none, graceUntil := none,
        snapshot := none, tenureSince := g.time, tenureReset := g.time, lapsed := false })],
    seq := [], recent := [], recentClaims := [], suspendedPlots := [], suspendedKeys := [], agents := [], docs := [] }

def State.plot? (s : State) (p : Plot) : Option PlotEntry := AList.get? s.plots p

/-- The key is suspended, or it is a certified agent (unexpired) whose operator is suspended ([X-7]). -/
def State.isSuspendedKey (s : State) (k : Key) (now : Nat) : Bool :=
  AList.has s.suspendedKeys k ||
    match AList.get? s.agents k with
    | some (op, expires) => now < expires && AList.has s.suspendedKeys op
    | none => false

inductive Status where
  | free | live | ruinGrace | ruinOpen
deriving DecidableEq, Repr

def Status.name : Status → String
  | .free => "free" | .live => "live" | .ruinGrace => "ruin_grace" | .ruinOpen => "ruin_open"

/-- free | live | ruin_grace | ruin_open (a lapsed ruin whose former holder is
suspended stays in grace) ([X-13], [X-14]). -/
def State.status (s : State) (p : Plot) (now : Nat) : Status :=
  match s.plot? p with
  | none => .free
  | some e =>
    if e.status = .live then .live
    else if e.lapsed && s.isSuspendedKey e.holder now then .ruinGrace
    else match e.graceUntil with
      | some g => if now < g then .ruinGrace else .ruinOpen
      | none => .ruinOpen

/-- The operator that certified `k` as its agent, while the certification holds. -/
def State.agentOperator (s : State) (k : Key) (now : Nat) : Option Key :=
  match AList.get? s.agents k with
  | some (op, expires) => if now < expires then some op else none
  | none => none

/-! ## Checks ([X-10]) -/

/-- The signature checks the state machine is given: a record's signature
(purpose `record` over the record without `sig`) and an agent's consent
(purpose `cert` over `{agent, operator, issued, expires}`). `Canon.realCrypto`
is the real one; the golden set uses a stand-in, since Lean holds no keys. -/
structure Crypto where
  verify : Key → Purpose → J → Sig → Bool

/-- The real checks, over the abstract `verify`. -/
noncomputable def realCrypto : Crypto := ⟨Canon.check⟩

def certJ (agent operator : Key) (issued expires : Nat) : J :=
  .obj [("agent", .str agent), ("operator", .str operator), ("issued", .int issued), ("expires", .int expires)]

def seqOf (s : State) (k : Key) : Nat := (AList.get? s.seq k).getD 0

def recentOf (s : State) (k : Key) : List Nat := (AList.get? s.recent k).getD []

def inLastHour (now : Nat) (times : List Nat) : Nat := (times.filter fun t => t + hour > now).length

/-- Checks 2–6 of [X-10]: world, signature, suspension, sequence number, rate limits. -/
def Body.isClaim : Body → Bool
  | .claim .. => true
  | _ => false

def commonChecks (c : Crypto) (s : State) (r : Record) (now : Nat) : Except Code Unit :=
  if r.world ≠ s.world then .error .wrongWorld
  else if c.verify r.signer .record r.unsignedJ r.sig = false then .error .badSignature
  else if s.isSuspendedKey r.signer now = true then .error .suspended
  else if r.seq ≤ seqOf s r.signer then .error .staleSeq
  else if r.signer ≠ s.steward ∧ r.signer ≠ s.prober ∧ s.params.records_per_hour ≤ inLastHour now (recentOf s r.signer)
    then .error .rateLimited
  else if r.body.isClaim = true ∧ s.params.claims_per_hour ≤ inLastHour now s.recentClaims then .error .rateLimited
  else .ok ()

/-- What an accepted record does to the state: the transitions of the table of §4. -/
inductive Effect where
  | claim (p : Plot) (holder : Key) (endpoint : String) (inherited : Option Hash)
  | update (p : Plot) (endpoint : String)
  | offer (p : Plot) (to : Key) (deadline : Nat) (snapshot : Option Hash)
  | cancel (p : Plot)
  | accept (p : Plot) (holder : Key) (endpoint : String) (snapshot : Option Hash)
  | release (p : Plot) (snapshot : Option Hash)
  | restore (p : Plot) (endpoint : String)
  | lapse (p : Plot) (graceUntil : Nat) (snapshot : Option Hash)
  | suspendPlot (p : Plot) (reason : String)
  | suspendKey (k : Key) (reason : String)
  | unsuspendPlot (p : Plot)
  | unsuspendKey (k : Key)
  | publish (doc : String) (version : Nat) (hash : Hash)
  | certify (agent operator : Key) (expires : Nat)
deriving DecidableEq, Repr

/-- The live plot of a holder-only record (`not_entitled` for anyone but its holder). -/
def held (s : State) (p : Plot) (signer : Key) : Except Code PlotEntry :=
  match s.plot? p with
  | none => .error .invalid
  | some e => if e.holder ≠ signer then .error .notEntitled else if e.status ≠ .live then .error .invalid else .ok e

/-- Why lapse evidence does not show that a plot went unserved for the whole lapse
window since its tenure began or was last unfrozen ([X-32]); `none` if it does.
Subtractions are written additively so that the arithmetic is exact. -/
def evidenceProblem (ev : Evidence) (tenureReset now : Nat) (params : Params) : Option String :=
  let probe := params.probe_s
  let lapse := params.lapse_s
  if ev.codes.any (fun (c, _) => !failureCodes.contains c) || (ev.codes.map (·.2)).sum ≠ ev.count then
    some "codes must be failure codes that add up to count"
  else if ev.count < 1 ∨ ev.first > ev.last then some "evidence needs at least one probe, first <= last"
  else if ev.first < tenureReset then some "evidence starts before the plot's tenure (or its last unsuspension)"
  else if ev.first + lapse > now then some "evidence does not cover the lapse window"
  else if ¬(now ≤ ev.last + 2 * probe ∧ ev.last ≤ now) then some "the last failed probe is not recent"
  else if ev.maxGap > 2 * probe then some "probes are too far apart"
  else if ev.count * (2 * probe) < ev.last - ev.first then some "too few probes for the window"
  else none

/-- The agent is certified, by an operator other than `signer`. -/
def State.agentBoundElsewhere (s : State) (agent signer : Key) (now : Nat) : Bool :=
  match s.agentOperator agent now with
  | some op => op != signer
  | none => false

/-- Check 7 of [X-10]: entitlement and validity in the current state, one case per
record type; the result is the effect the record will have. -/
def rule (c : Crypto) (s : State) (r : Record) (now : Nat) : Except Code Effect :=
  match r.body with
  | .claim p ep =>
    if AList.has s.suspendedPlots p then .error .invalid
    else match s.status p now with
      | .free =>
        if (neighbours p).any (fun n => AList.has s.plots n) then
          .ok (.claim p r.signer ep none)
        else .error .invalid
      | .ruinOpen => .ok (.claim p r.signer ep ((s.plot? p).bind (·.snapshot)))
      | _ => .error .invalid
  | .update p ep =>
    match held s p r.signer with
    | .error code => .error code
    | .ok _ => .ok (.update p ep)
  | .transfer p to snap =>
    match held s p r.signer with
    | .error code => .error code
    | .ok _ => if to = r.signer then .error .invalid else .ok (.offer p to (now + s.params.offer_s) snap)
  | .cancel p =>
    match held s p r.signer with
    | .error code => .error code
    | .ok e =>
      match e.offer with
      | some (_, deadline, _) => if now > deadline then .error .invalid else .ok (.cancel p)
      | none => .error .invalid
  | .accept p ep =>
    match s.plot? p with
    | none => .error .notEntitled
    | some e => match e.offer with
      | none => .error .notEntitled
      | some (to, deadline, snap) =>
        if to ≠ r.signer then .error .notEntitled
        else if e.status ≠ .live ∨ now > deadline then .error .invalid
        else .ok (.accept p r.signer ep snap)
  | .release p snap =>
    match held s p r.signer with
    | .error code => .error code
    | .ok _ => .ok (.release p snap)
  | .restore p ep =>
    match s.plot? p with
    | none => .error .invalid
    | some e =>
      if e.status ≠ .ruin then .error .invalid
      else if e.holder ≠ r.signer then .error .notEntitled
      else if s.status p now ≠ .ruinGrace then .error .invalid
      else .ok (.restore p ep)
  | .lapse p ev =>
    if r.signer ≠ s.prober then .error .notEntitled
    else match s.plot? p with
      | none => .error .invalid
      | some e =>
        if e.status ≠ .live then .error .invalid
        else if AList.has s.suspendedPlots p || s.isSuspendedKey e.holder now then .error .invalid
        else match evidenceProblem ev e.tenureReset now s.params with
          | some _ => .error .invalid
          | none => .ok (.lapse p (now + s.params.grace_s) ev.snapshot)
  | .suspend t reason =>
    if r.signer ≠ s.steward then .error .notEntitled
    else match t with
      | .plot p =>
        if ¬AList.has s.plots p then .error .invalid
        else if AList.has s.suspendedPlots p then .error .invalid
        else .ok (.suspendPlot p reason)
      | .key k =>
        if k = s.steward ∨ k = s.prober then .error .invalid
        else if AList.has s.suspendedKeys k then .error .invalid
        else .ok (.suspendKey k reason)
  | .unsuspend t _ =>
    if r.signer ≠ s.steward then .error .notEntitled
    else match t with
      | .plot p => if AList.has s.suspendedPlots p then .ok (.unsuspendPlot p) else .error .invalid
      | .key k => if AList.has s.suspendedKeys k then .ok (.unsuspendKey k) else .error .invalid
  | .publish d v h =>
    if r.signer ≠ s.steward then .error .notEntitled
    else if v ≤ ((AList.get? s.docs d).map (·.1)).getD 0 then .error .invalid
    else .ok (.publish d v h)
  | .certify agent issued expires consent =>
    if agent = r.signer ∨ agent = s.steward ∨ agent = s.prober then .error .invalid
    else if c.verify agent .cert (certJ agent r.signer issued expires) consent = false then .error .notEntitled
    else if s.agentBoundElsewhere agent r.signer now then .error .notEntitled
    else if expires ≤ now then .error .invalid
    else .ok (.certify agent r.signer expires)

/-! ## Transitions -/

def State.setPlot (s : State) (p : Plot) (e : PlotEntry) : State := { s with plots := AList.set s.plots p e }

def State.modifyPlot (s : State) (p : Plot) (f : PlotEntry → PlotEntry) : State :=
  match s.plot? p with
  | some e => s.setPlot p (f e)
  | none => s

def PlotEntry.thaw (e : PlotEntry) (now grace : Nat) : PlotEntry :=
  if e.status = .live then { e with tenureReset := now }
  else if e.lapsed then { e with graceUntil := some (max (e.graceUntil.getD now) (now + grace)) }
  else e

/-- The keys whose frozen clocks an unsuspension of `k` starts again: `k` and its certified agents. -/
def State.frozenBy (s : State) (k : Key) (now : Nat) : List Key :=
  k :: (s.agents.filterMap fun (a, op, expires) => if op = k ∧ now < expires then some a else none)

def thawIf (frozen : List Key) (now grace : Nat) (e : PlotEntry) : PlotEntry :=
  if frozen.contains e.holder then e.thaw now grace else e

/-- The effect of an accepted record on the state (the "effect" column of §4). -/
def runEffect (s : State) (now : Nat) : Effect → State
  | .claim p holder ep inherited =>
    s.setPlot p
      { status := .live, holder := holder, endpoint := some ep, offer := none, graceUntil := none,
        snapshot := inherited, tenureSince := now, tenureReset := now, lapsed := false }
  | .update p ep => s.modifyPlot p fun e => { e with endpoint := some ep }
  | .offer p to deadline snap => s.modifyPlot p fun e => { e with offer := some (to, deadline, snap) }
  | .cancel p => s.modifyPlot p fun e => { e with offer := none }
  | .accept p holder ep snap =>
    s.modifyPlot p fun e => { e with holder := holder, endpoint := some ep, snapshot := snap, offer := none }
  | .release p snap =>
    s.modifyPlot p fun e =>
      { e with
          status := .ruin, endpoint := none, offer := none, graceUntil := some now, snapshot := snap,
          lapsed := false }
  | .restore p ep =>
    s.modifyPlot p fun e =>
      { e with
          status := .live, endpoint := some ep, offer := none, graceUntil := none, lapsed := false,
          tenureSince := now, tenureReset := now }
  | .lapse p graceUntil snap =>
    s.modifyPlot p fun e =>
      { e with
          status := .ruin, endpoint := none, offer := none, graceUntil := some graceUntil, snapshot := snap,
          lapsed := true }
  | .suspendPlot p reason => { s with suspendedPlots := AList.set s.suspendedPlots p reason }
  | .suspendKey k reason => { s with suspendedKeys := AList.set s.suspendedKeys k reason }
  | .unsuspendPlot p =>
    let s := { s with suspendedPlots := AList.erase s.suspendedPlots p }
    s.modifyPlot p fun e => { e with tenureReset := now }
  | .unsuspendKey k =>
    { s with
        suspendedKeys := AList.erase s.suspendedKeys k,
        plots := s.plots.map fun kv => (kv.1, thawIf (s.frozenBy k now) now s.params.grace_s kv.2) }
  | .publish d v h => { s with docs := AList.set s.docs d (v, h) }
  | .certify agent op expires => { s with agents := AList.set s.agents agent (op, expires) }

/-- After the effect: the signer's `seq`, the rate-limit windows, height and time. -/
def bookkeep (s : State) (r : Record) (now : Nat) : State :=
  let s := { s with seq := AList.set s.seq r.signer r.seq }
  let s := if r.signer ≠ s.steward ∧ r.signer ≠ s.prober then
      { s with
          recent := AList.set s.recent r.signer ((recentOf s r.signer).filter (fun t => t + hour > now) ++ [now]) }
    else s
  let s := if let .claim .. := r.body then
      { s with recentClaims := s.recentClaims.filter (fun t => t + hour > now) ++ [now] }
    else s
  { s with height := s.height + 1, time := now }

/-- Apply a (parsed) record at log time `now`: the checks of [X-10] in order, then
the transition. A rejection is a code; the state is untouched. -/
def applyR (c : Crypto) (s : State) (r : Record) (now : Nat) : Except Code State := do
  commonChecks c s r now
  let e ← rule c s r now
  pure (bookkeep (runEffect s now e) r now)

/-- Apply a JSON record: the grammar (check 1, `malformed`), then `applyR`. -/
def step (c : Crypto) (s : State) (j : J) (now : Nat) : Except Code State :=
  match Record.ofJ s.genesis j with
  | .error _ => .error .malformed
  | .ok r => applyR c s r now

/-- The outcome of a record: `none` if accepted (`check` in Python), else the code. -/
def check (c : Crypto) (s : State) (j : J) (now : Nat) : Option Code :=
  match step c s j now with
  | .ok _ => none
  | .error code => some code

/-- A log entry: the time the log assigned and the record. -/
structure Entry where
  time : Nat
  record : J

inductive ReplayError where
  | rejected (height : Nat) (code : Code)
  | timeOrder (height : Nat)
deriving Repr, DecidableEq

def stepEntry (c : Crypto) (s : State) (e : Entry) : Except ReplayError State :=
  if e.time < s.time then .error (.timeOrder (s.height + 1))
  else match step c s e.record e.time with
    | .ok s' => .ok s'
    | .error code => .error (.rejected (s.height + 1) code)

/-- Replaying the log from the genesis ([X-9]): a fold of `stepEntry`; a log that
breaks a rule does not replay. -/
def replay (c : Crypto) (g : Genesis) (log : List Entry) : Except ReplayError State :=
  log.foldlM (stepEntry c) (State.initial g)

/-! ## Dump (`RegistryState.dump`): equal dumps = equal states (`State.dump_inj`) -/

def optJ (f : α → J) : Option α → J
  | none => .null
  | some x => f x

def PlotEntry.dump (e : PlotEntry) : J :=
  .obj [("status", .str (match e.status with | .live => "live" | .ruin => "ruin")), ("holder", .str e.holder),
    ("endpoint", optJ J.str e.endpoint),
    ("offer", optJ (fun (to, deadline, snap) => .arr [.str to, .int deadline, optHashJ snap]) e.offer),
    ("grace_until", optJ (fun n => .int n) e.graceUntil), ("snapshot", optHashJ e.snapshot),
    ("tenure_since", .int e.tenureSince), ("tenure_reset", .int e.tenureReset), ("lapsed", .bool e.lapsed)]

def State.dump (s : State) : J :=
  .obj [("world", .str s.world), ("height", .int s.height), ("time", .int s.time),
    ("plots", .obj (s.plots.map fun (p, e) => (plotKey p, e.dump))),
    ("seq", .obj (s.seq.map fun (k, n) => (k, .int n))),
    ("recent", .obj (s.recent.map fun (k, ts) => (k, .arr (ts.map fun (t : Nat) => J.int t)))),
    ("recent_claims", .arr (s.recentClaims.map fun (t : Nat) => J.int t)),
    ("suspended_plots", .obj (s.suspendedPlots.map fun (p, r) => (plotKey p, .str r))),
    ("suspended_keys", .obj (s.suspendedKeys.map fun (k, r) => (k, .str r))),
    ("agents", .obj (s.agents.map fun (a, op, ex) => (a, .arr [.str op, .int ex]))),
    ("docs", .obj (s.docs.map fun (d, v, h) => (d, .arr [.int v, .str h])))]

theorem natRepr_inj {a b : Nat} (h : Nat.repr a = Nat.repr b) : a = b :=
  toDigits_inj (String.ofList_injective h)

theorem natRepr_toList (n : Nat) : (Nat.repr n).toList = Nat.toDigits 10 n := by
  simp [Nat.repr]

theorem dash_toList : "-".toList = ['-'] := rfl
theorem comma_toList : ",".toList = [','] := rfl

theorem intRepr_inj {a b : Int} (h : Int.repr a = Int.repr b) : a = b := by
  rw [Int.repr_eq_ite, Int.repr_eq_ite] at h
  split at h <;> split at h
  · have := natRepr_inj h; omega
  · have := congrArg String.toList h
    rw [natRepr_toList, String.toList_append, natRepr_toList, dash_toList] at this
    obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := a.toNat)
    rw [hc] at this
    simp at this
    rw [this.1] at hd
    cases hd
  · have := congrArg String.toList h
    rw [natRepr_toList, String.toList_append, natRepr_toList, dash_toList] at this
    obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := b.toNat)
    rw [hc] at this
    simp at this
    rw [← this.1] at hd
    cases hd
  · have := congrArg String.toList h
    rw [String.toList_append, String.toList_append, natRepr_toList, natRepr_toList, dash_toList] at this
    simp only [List.cons_append, List.nil_append, List.cons.injEq, true_and] at this
    have := toDigits_inj this
    omega

theorem intRepr_no_comma (a : Int) : ∀ c ∈ (Int.repr a).toList, (c != ',') = true := by
  intro c hc
  rw [Int.repr_eq_ite] at hc
  split at hc
  · rw [natRepr_toList] at hc
    have := toDigits_digits c hc
    cases hc' : c == ',' with
    | true => rw [beq_iff_eq] at hc'; subst hc'; cases this
    | false => simp [bne, hc']
  · rw [String.toList_append, natRepr_toList, dash_toList] at hc
    simp only [List.mem_append] at hc
    rcases hc with hc | hc
    · simp at hc; subst hc; decide
    · have := toDigits_digits c hc
      cases hc' : c == ',' with
      | true => rw [beq_iff_eq] at hc'; subst hc'; cases this
      | false => simp [bne, hc']

theorem plotKey_inj {p q : Plot} (h : plotKey p = plotKey q) : p = q := by
  unfold plotKey at h
  have := congrArg String.toList h
  simp only [String.toList_append, Int.toString_eq_repr, List.append_assoc, comma_toList] at this
  obtain ⟨h1, h3⟩ := run_inj (p := fun c => c != ',') _ _ _ _ (intRepr_no_comma p.1) (intRepr_no_comma q.1)
    (fun c hc => by simp at hc; subst hc; decide) (fun c hc => by simp at hc; subst hc; decide) this
  have h1 := intRepr_inj (String.toList_injective h1)
  simp only [List.cons_append, List.cons.injEq, true_and] at h3
  have h3 := intRepr_inj (String.toList_injective h3)
  exact Prod.ext h1 h3

theorem PlotEntry.dump_inj (e e' : PlotEntry) (h : e.dump = e'.dump) : e = e' := by
  obtain ⟨st, ho, ep, of, gu, sn, ts, tr, la⟩ := e
  obtain ⟨st', ho', ep', of', gu', sn', ts', tr', la'⟩ := e'
  simp only [PlotEntry.dump, J.obj.injEq, List.cons.injEq, Prod.mk.injEq, J.str.injEq, J.int.injEq, J.bool.injEq,
    true_and, and_true] at h
  obtain ⟨h1, rfl, h3, h4, h5, h6, h7, h8, rfl⟩ := h
  cases st <;> cases st' <;> simp at h1
  all_goals
    cases ep <;> cases ep' <;> simp [optJ] at h3
    all_goals
      cases sn <;> cases sn' <;> simp [optHashJ] at h6
      all_goals
        cases gu <;> cases gu' <;> simp [optJ] at h5
        all_goals
          rcases of with _ | ⟨to, dl, snp⟩ <;> rcases of' with _ | ⟨to', dl', snp'⟩ <;> simp [optJ] at h4
          all_goals
            (try (cases snp <;> cases snp' <;> simp [optHashJ] at h4))
            all_goals (simp_all; repeat' apply And.intro; all_goals omega)

theorem State.dump_inj (s s' : State) (hg : s.genesis = s'.genesis) (h : s.dump = s'.dump) : s = s' := by
  obtain ⟨g, w, ht, t, pl, sq, rc, rcl, sp, sk, ag, dc⟩ := s
  obtain ⟨g', w', ht', t', pl', sq', rc', rcl', sp', sk', ag', dc'⟩ := s'
  simp only at hg
  subst hg
  simp only [State.dump, J.obj.injEq, List.cons.injEq, Prod.mk.injEq, J.str.injEq, J.int.injEq, J.arr.injEq,
    true_and, and_true] at h
  obtain ⟨rfl, h2, h3, h4, h5, h6, h7, h8, h9, h10, h11⟩ := h
  have h2 : ht = ht' := by omega
  have h3 : t = t' := by omega
  subst h2 h3
  have hnat : ∀ (l l' : List Nat), l.map (fun t : Nat => J.int t) = l'.map (fun t : Nat => J.int t) → l = l' :=
    fun l l' => (List.map_inj_right (fun x y hxy => by simp at hxy; omega)).mp
  have h4 := (List.map_inj_right (fun (x y : Plot × PlotEntry) hxy => by
    simp only [Prod.mk.injEq] at hxy
    exact Prod.ext (plotKey_inj hxy.1) (PlotEntry.dump_inj _ _ hxy.2))).mp h4
  have h5 := (List.map_inj_right (fun (x y : Key × Nat) hxy => by
    simp only [Prod.mk.injEq, J.int.injEq] at hxy
    exact Prod.ext hxy.1 (by have := hxy.2; omega))).mp h5
  have h6 := (List.map_inj_right (fun (x y : Key × List Nat) hxy => by
    simp only [Prod.mk.injEq, J.arr.injEq] at hxy
    exact Prod.ext hxy.1 (hnat _ _ hxy.2))).mp h6
  have h7 := hnat _ _ h7
  have h8 := (List.map_inj_right (fun (x y : Plot × String) hxy => by
    simp only [Prod.mk.injEq, J.str.injEq] at hxy
    exact Prod.ext (plotKey_inj hxy.1) hxy.2)).mp h8
  have h9 := (List.map_inj_right (fun (x y : Key × String) hxy => by
    simp only [Prod.mk.injEq, J.str.injEq] at hxy
    exact Prod.ext hxy.1 hxy.2)).mp h9
  have h10 := (List.map_inj_right (fun (x y : Key × (Key × Nat)) hxy => by
    obtain ⟨a, op, ex⟩ := x
    obtain ⟨a', op', ex'⟩ := y
    simp only [Prod.mk.injEq, J.str.injEq, J.int.injEq, List.cons.injEq, J.arr.injEq, and_true] at hxy
    simp only [Prod.mk.injEq]
    exact ⟨hxy.1, hxy.2.1, by have := hxy.2.2; omega⟩)).mp h10
  have h11 := (List.map_inj_right (fun (x y : String × (Nat × Hash)) hxy => by
    obtain ⟨d, v, hs⟩ := x
    obtain ⟨d', v', hs'⟩ := y
    simp only [Prod.mk.injEq, J.str.injEq, J.int.injEq, List.cons.injEq, J.arr.injEq, and_true] at hxy
    simp only [Prod.mk.injEq]
    exact ⟨hxy.1, by have := hxy.2.1; omega, hxy.2.2⟩)).mp h11
  subst h4 h5 h6 h7 h8 h9 h10 h11
  rfl

/-! ## Theorems

The land rules of §9–§10 as properties of `applyR` (a parsed record at a log time,
with any signature checks `c`). `applyR_ok` is the shape every proof starts from. -/

section Lemmas

variable {c : Crypto} {s s' : State} {r : Record} {now : Nat}

theorem applyR_ok (h : applyR c s r now = .ok s') :
    commonChecks c s r now = .ok () ∧ ∃ e, rule c s r now = .ok e ∧ s' = bookkeep (runEffect s now e) r now := by
  unfold applyR at h
  cases h₁ : commonChecks c s r now with
  | error _ => simp [h₁, bind, Except.bind] at h
  | ok u =>
    cases u
    cases h₂ : rule c s r now with
    | error _ => simp [h₁, h₂, bind, Except.bind] at h
    | ok e =>
      simp [h₁, h₂, bind, Except.bind, pure, Except.pure] at h
      exact ⟨rfl, e, rfl, h.symm⟩

theorem commonChecks_ok (h : commonChecks c s r now = .ok ()) :
    r.world = s.world ∧ c.verify r.signer .record r.unsignedJ r.sig = true ∧ s.isSuspendedKey r.signer now = false ∧
      seqOf s r.signer < r.seq := by
  unfold commonChecks at h
  split at h
  · cases h
  split at h
  · cases h
  split at h
  · cases h
  split at h
  · cases h
  refine ⟨by simp_all, by simp_all, by simp_all, by omega⟩

theorem bookkeep_plots : (bookkeep s r now).plots = s.plots := by
  simp only [bookkeep]; split <;> split <;> rfl

theorem bookkeep_plot? (p : Plot) : (bookkeep s r now).plot? p = s.plot? p := by
  simp [State.plot?, bookkeep_plots]

theorem bookkeep_seq : (bookkeep s r now).seq = AList.set s.seq r.signer r.seq := by
  simp only [bookkeep]; split <;> split <;> rfl

theorem runEffect_seq (e : Effect) : (runEffect s now e).seq = s.seq := by
  cases e <;> simp only [runEffect, State.setPlot, State.modifyPlot] <;> (try split) <;> rfl

theorem setPlot_plot? (q p : Plot) (e : PlotEntry) : (s.setPlot q e).plot? p = if p = q then some e else s.plot? p := by
  simp only [State.setPlot, State.plot?]
  by_cases hpq : p = q
  · subst hpq; simp [AList.get?_set_self]
  · simp [hpq, AList.get?_set_ne _ _ _ _ hpq]

theorem modifyPlot_plot? (q p : Plot) (f : PlotEntry → PlotEntry) :
    (s.modifyPlot q f).plot? p = if p = q then (s.plot? q).map f else s.plot? p := by
  simp only [State.modifyPlot]
  split
  · rw [setPlot_plot?]
    split
    · subst ‹p = q›; simp_all
    · rfl
  · split
    · subst ‹p = q›; simp_all
    · rfl

theorem held_ok {p : Plot} {k : Key} {e : PlotEntry} (h : held s p k = .ok e) :
    s.plot? p = some e ∧ e.holder = k ∧ e.status = .live := by
  unfold held at h
  split at h
  · cases h
  · split at h
    · cases h
    · split at h
      · cases h
      · cases h; exact ⟨‹_›, by simp_all, by simp_all⟩

theorem status_free {p : Plot} (h : s.status p now = .free) : s.plot? p = none := by
  unfold State.status at h
  split at h
  · assumption
  · split at h
    · cases h
    · split at h
      · cases h
      · split at h
        · split at h <;> cases h
        · cases h

theorem status_live {p : Plot} {e : PlotEntry} (hp : s.plot? p = some e) (he : e.status = .live) :
    s.status p now = .live := by
  simp [State.status, hp, he]

theorem status_ruin {p : Plot} {e : PlotEntry} (hp : s.plot? p = some e) (he : e.status = .ruin) :
    s.status p now ≠ .live := by
  simp only [State.status, hp, he]
  split
  · simp_all
  · split
    · simp
    · split
      · split <;> simp
      · simp

theorem unsuspendKey_plot? (k : Key) (p : Plot) :
    (runEffect s now (.unsuspendKey k)).plot? p = (s.plot? p).map (thawIf (s.frozenBy k now) now s.params.grace_s) := by
  simp [runEffect, State.plot?, AList.get?_map_snd]

theorem thawIf_tenancy (frozen : List Key) (grace : Nat) (e : PlotEntry) :
    (thawIf frozen now grace e).holder = e.holder ∧ (thawIf frozen now grace e).status = e.status ∧
      (thawIf frozen now grace e).endpoint = e.endpoint ∧ (thawIf frozen now grace e).snapshot = e.snapshot ∧
      (thawIf frozen now grace e).offer = e.offer := by
  simp only [thawIf, PlotEntry.thaw]; split <;> (try split) <;> (try split) <;> simp

end Lemmas

/-! ### What each rule says about its effect -/

section RuleLemmas

variable {c : Crypto} {s : State} {r : Record} {now : Nat} {eff : Effect}

theorem rule_claim {q : Plot} {ep : String} (hb : r.body = .claim q ep) (he : rule c s r now = .ok eff) :
    AList.has s.suspendedPlots q = false ∧ (s.status q now = .free ∨ s.status q now = .ruinOpen) ∧
      ∃ inh, eff = .claim q r.signer ep inh := by
  simp only [rule, hb] at he
  split at he
  · cases he
  refine ⟨by simp_all, ?_⟩
  split at he
  · split at he
    · cases he; exact ⟨Or.inl ‹_›, _, rfl⟩
    · cases he
  · cases he; exact ⟨Or.inr ‹_›, _, rfl⟩
  · cases he

theorem rule_update {q : Plot} {ep : String} (hb : r.body = .update q ep) (he : rule c s r now = .ok eff) :
    eff = .update q ep ∧ ∃ e, s.plot? q = some e ∧ e.holder = r.signer ∧ e.status = .live := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · cases he; exact ⟨rfl, _, held_ok ‹_›⟩

theorem rule_transfer {q : Plot} {to : Key} {snap : Option Hash} (hb : r.body = .transfer q to snap)
    (he : rule c s r now = .ok eff) :
    eff = .offer q to (now + s.params.offer_s) snap ∧ to ≠ r.signer ∧
      ∃ e, s.plot? q = some e ∧ e.holder = r.signer ∧ e.status = .live := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · split at he
    · cases he
    · cases he; exact ⟨rfl, ‹_›, _, held_ok ‹_›⟩

theorem rule_cancel {q : Plot} (hb : r.body = .cancel q) (he : rule c s r now = .ok eff) :
    eff = .cancel q ∧ ∃ e, s.plot? q = some e ∧ e.holder = r.signer ∧ e.status = .live := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · split at he
    · split at he
      · cases he
      · cases he; exact ⟨rfl, _, held_ok ‹_›⟩
    · cases he

theorem rule_accept {q : Plot} {ep : String} (hb : r.body = .accept q ep) (he : rule c s r now = .ok eff) :
    ∃ e deadline snap, s.plot? q = some e ∧ e.offer = some (r.signer, deadline, snap) ∧ e.status = .live ∧
      now ≤ deadline ∧ eff = .accept q r.signer ep snap := by
  simp only [rule, hb] at he
  cases hq : s.plot? q with
  | none => simp [hq] at he
  | some e =>
    simp only [hq] at he
    cases ho : e.offer with
    | none => simp [ho] at he
    | some tds =>
      obtain ⟨to, deadline, snap⟩ := tds
      simp only [ho] at he
      split at he
      · cases he
      · split at he
        · cases he
        · cases he
          rename_i hto hok
          simp only [ne_eq, Decidable.not_not] at hto
          simp only [not_or, Decidable.not_not, Nat.not_lt] at hok
          exact ⟨e, deadline, snap, rfl, by rw [ho, hto], hok.1, hok.2, rfl⟩

theorem rule_release {q : Plot} {snap : Option Hash} (hb : r.body = .release q snap) (he : rule c s r now = .ok eff) :
    eff = .release q snap ∧ ∃ e, s.plot? q = some e ∧ e.holder = r.signer ∧ e.status = .live := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · cases he; exact ⟨rfl, _, held_ok ‹_›⟩

theorem rule_restore {q : Plot} {ep : String} (hb : r.body = .restore q ep) (he : rule c s r now = .ok eff) :
    eff = .restore q ep ∧ s.status q now = .ruinGrace ∧
      ∃ e, s.plot? q = some e ∧ e.status = .ruin ∧ e.holder = r.signer := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · split at he
    · cases he
    · split at he
      · cases he
      · split at he
        · cases he
        · cases he; exact ⟨rfl, by simp_all, _, ‹_›, by simp_all, by simp_all⟩

theorem rule_lapse {q : Plot} {ev : Evidence} (hb : r.body = .lapse q ev) (he : rule c s r now = .ok eff) :
    eff = .lapse q (now + s.params.grace_s) ev.snapshot ∧ r.signer = s.prober ∧
      ∃ e, s.plot? q = some e ∧ e.status = .live ∧ AList.has s.suspendedPlots q = false ∧
        s.isSuspendedKey e.holder now = false := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · split at he
    · cases he
    · split at he
      · cases he
      · split at he
        · cases he
        · split at he
          · cases he
          · cases he
            refine ⟨rfl, by simp_all, _, ‹_›, by simp_all, ?_, ?_⟩ <;> simp_all

theorem rule_suspend {t : Target} {reason : String} (hb : r.body = .suspend t reason) (he : rule c s r now = .ok eff) :
    r.signer = s.steward ∧ ((∃ q, eff = .suspendPlot q reason) ∨ ∃ k, eff = .suspendKey k reason) := by
  simp only [rule, hb] at he
  split at he
  · cases he
  refine ⟨by simp_all, ?_⟩
  split at he <;> split at he <;> (try cases he) <;> split at he <;> cases he
  · exact Or.inl ⟨_, rfl⟩
  · exact Or.inr ⟨_, rfl⟩

theorem rule_unsuspend {t : Target} {reason : String} (hb : r.body = .unsuspend t reason)
    (he : rule c s r now = .ok eff) :
    r.signer = s.steward ∧ ((∃ q, eff = .unsuspendPlot q) ∨ ∃ k, eff = .unsuspendKey k) := by
  simp only [rule, hb] at he
  split at he
  · cases he
  refine ⟨by simp_all, ?_⟩
  split at he <;> split at he <;> cases he
  · exact Or.inl ⟨_, rfl⟩
  · exact Or.inr ⟨_, rfl⟩

theorem rule_publish {d : String} {v : Nat} {hash : Hash} (hb : r.body = .publish d v hash)
    (he : rule c s r now = .ok eff) : r.signer = s.steward ∧ eff = .publish d v hash := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · split at he
    · cases he
    · cases he; exact ⟨by simp_all, rfl⟩

theorem rule_certify {a : Key} {i x : Nat} {consent : Sig} (hb : r.body = .certify a i x consent)
    (he : rule c s r now = .ok eff) : eff = .certify a r.signer x := by
  simp only [rule, hb] at he
  split at he
  · cases he
  · split at he
    · cases he
    · split at he
      · cases he
      · split at he
        · cases he
        · cases he; rfl

/-! ### What each effect does to the plot table -/

theorem plot?_claim (q p : Plot) (k : Key) (ep : String) (inh : Option Hash) :
    (runEffect s now (.claim q k ep inh)).plot? p =
      if p = q then
        some { status := .live, holder := k, endpoint := some ep, offer := none, graceUntil := none,
               snapshot := inh, tenureSince := now, tenureReset := now, lapsed := false }
      else s.plot? p := by
  simp [runEffect, setPlot_plot?]

theorem plot?_untouched (eff : Effect) (p : Plot)
    (h : (∃ q reason, eff = .suspendPlot q reason) ∨ (∃ k reason, eff = .suspendKey k reason) ∨
      (∃ d v hash, eff = .publish d v hash) ∨ (∃ a op x, eff = .certify a op x)) :
    (runEffect s now eff).plot? p = s.plot? p := by
  rcases h with ⟨q, reason, rfl⟩ | ⟨k, reason, rfl⟩ | ⟨d, v, hash, rfl⟩ | ⟨a, op, x, rfl⟩ <;> simp [runEffect, State.plot?]

theorem plot?_unsuspendPlot (q p : Plot) :
    (runEffect s now (.unsuspendPlot q)).plot? p =
      if p = q then (s.plot? q).map (fun e => { e with tenureReset := now }) else s.plot? p := by
  simp only [runEffect]
  rw [modifyPlot_plot?]
  simp [State.plot?]

end RuleLemmas

section LandRules

variable {c : Crypto} {s s' : State} {r : Record} {now : Nat}

-- `replay` is *by definition* the fold of `stepEntry` from the genesis state ([X-9]): that the state depends
-- on nothing but the genesis and the ordered, timed records is the shape of `replay`, not a theorem
-- (the earlier `replay_deterministic` was `rfl`). What is proved: `replay_snoc` and `dump_inj`.
example (c : Crypto) (g : Genesis) (log : List Entry) :
    replay c g log = log.foldlM (stepEntry c) (State.initial g) := rfl

/-- **[X-9]** A replica that holds the state of a log continues from it: one more
entry is one more step. -/
theorem replay_snoc (c : Crypto) (g : Genesis) (log : List Entry) (e : Entry) :
    replay c g (log ++ [e]) = replay c g log >>= fun s => stepEntry c s e := by
  simp [replay, List.foldlM_append]

/-- **[X-10]** A rejected record is a code, not a state: `check` answers `some code`
exactly when no state results. -/
theorem rejected_leaves_state (c : Crypto) (s : State) (j : J) (now : Nat) (code : Code) :
    check c s j now = some code ↔ step c s j now = .error code := by
  unfold check
  cases step c s j now <;> simp

/-- **[X-10]** The sequence number of an accepted record is greater than the
signer's last one, and becomes it. -/
theorem seq_monotone (h : applyR c s r now = .ok s') : seqOf s r.signer < r.seq ∧ seqOf s' r.signer = r.seq := by
  obtain ⟨hc, e, -, rfl⟩ := applyR_ok h
  refine ⟨(commonChecks_ok hc).2.2.2, ?_⟩
  simp [seqOf, bookkeep_seq, runEffect_seq, AList.get?_set_self]

/-- **[X-10]** The same record is never accepted twice (replay protection). -/
theorem no_replay (h : applyR c s r now = .ok s') (now' : Nat) (s'' : State) : applyR c s' r now' ≠ .ok s'' := by
  intro h'
  have h₁ := (seq_monotone h).2
  have h₂ := (seq_monotone h').1
  omega

/-- **[X-11]** An accepted claim is of a plot that is not suspended and is either
free with a neighbour that is not free, or an open ruin. -/
theorem claim_adjacent {p : Plot} {ep : String} (h : applyR c s r now = .ok s') (hb : r.body = .claim p ep) :
    AList.has s.suspendedPlots p = false ∧
      ((s.plot? p = none ∧ ∃ n ∈ neighbours p, s.plot? n ≠ none) ∨ s.status p now = .ruinOpen) := by
  obtain ⟨-, e, he, -⟩ := applyR_ok h
  simp only [rule, hb] at he
  split at he
  · cases he
  refine ⟨by simp_all, ?_⟩
  split at he
  · rename_i hfree
    split at he
    · rename_i hany
      left
      refine ⟨status_free hfree, ?_⟩
      have ⟨n, hn, hhas⟩ := List.any_eq_true.mp hany
      exact ⟨n, hn, by simpa [AList.has, State.plot?, Option.isSome_iff_ne_none] using hhas⟩
    · cases he
  · right; assumption
  · cases he

/-- **[X-14]**, **[X-12]** No key takes land from a holder: after any accepted record, a
plot that was live keeps its holder — unless the record is the accept, by the
key the holder offered it to, of that offer — and stays live — unless the
record is the holder's own release, or the prober's lapse. -/
theorem no_taking_active_land {p : Plot} {e : PlotEntry} (h : applyR c s r now = .ok s')
    (hp : s.plot? p = some e) (hlive : e.status = .live) :
    ∃ e', s'.plot? p = some e' ∧
      (e'.holder = e.holder ∨
        ∃ ep deadline snap, r.body = .accept p ep ∧ e.offer = some (r.signer, deadline, snap) ∧ e'.holder = r.signer) ∧
      (e'.status = .live ∨
        (∃ snap, r.body = .release p snap ∧ r.signer = e.holder) ∨
        (∃ ev, r.body = .lapse p ev ∧ r.signer = s.prober)) := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  rw [bookkeep_plot?]
  cases hb : r.body with
  | claim q ep' =>
    obtain ⟨-, hst, inh, rfl⟩ := rule_claim hb he
    rw [plot?_claim]
    split
    · subst ‹p = q›
      have := status_live (now := now) hp hlive
      rcases hst with hst | hst <;> simp_all
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | update q ep' =>
    obtain ⟨rfl, -⟩ := rule_update hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›; rw [hp]; exact ⟨_, rfl, Or.inl rfl, Or.inl hlive⟩
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | transfer q to snap =>
    obtain ⟨rfl, -⟩ := rule_transfer hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›; rw [hp]; exact ⟨_, rfl, Or.inl rfl, Or.inl hlive⟩
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | cancel q =>
    obtain ⟨rfl, -⟩ := rule_cancel hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›; rw [hp]; exact ⟨_, rfl, Or.inl rfl, Or.inl hlive⟩
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | accept q ep' =>
    obtain ⟨e₀, deadline, snap, hq, hoffer, -, -, rfl⟩ := rule_accept hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›
      rw [hp] at hq; cases hq
      rw [hp]
      exact ⟨_, rfl, Or.inr ⟨ep', deadline, snap, by first | rfl | exact hb, hoffer, rfl⟩, Or.inl hlive⟩
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | release q snap =>
    obtain ⟨rfl, e₀, hq, hholder, -⟩ := rule_release hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›
      rw [hp] at hq; cases hq
      rw [hp]
      exact ⟨_, rfl, Or.inl rfl, Or.inr (Or.inl ⟨snap, by first | rfl | exact hb, hholder.symm⟩)⟩
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | restore q ep' =>
    obtain ⟨rfl, -, e₀, hq, hruin, -⟩ := rule_restore hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | lapse q ev =>
    obtain ⟨rfl, hprober, -⟩ := rule_lapse hb he
    simp only [runEffect]; rw [modifyPlot_plot?]
    split
    · subst ‹p = q›
      rw [hp]
      exact ⟨_, rfl, Or.inl rfl, Or.inr (Or.inr ⟨ev, by first | rfl | exact hb, hprober⟩)⟩
    · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | suspend t reason =>
    obtain ⟨-, h'⟩ := rule_suspend hb he
    rw [plot?_untouched eff p (by
      rcases h' with ⟨q, h'⟩ | ⟨k, h'⟩
      · exact Or.inl ⟨q, reason, h'⟩
      · exact Or.inr (Or.inl ⟨k, reason, h'⟩))]
    exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | unsuspend t reason =>
    obtain ⟨-, h'⟩ := rule_unsuspend hb he
    rcases h' with ⟨q, rfl⟩ | ⟨k, rfl⟩
    · rw [plot?_unsuspendPlot]
      split
      · subst ‹p = q›; rw [hp]; exact ⟨_, rfl, Or.inl rfl, Or.inl hlive⟩
      · exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
    · rw [unsuspendKey_plot?, hp]
      exact ⟨_, rfl, Or.inl (thawIf_tenancy _ _ _).1, Or.inl (by rw [(thawIf_tenancy _ _ _).2.1]; exact hlive)⟩
  | publish d v hash =>
    obtain ⟨-, rfl⟩ := rule_publish hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inl ⟨d, v, hash, rfl⟩)))]
    exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩
  | certify a i x consent =>
    obtain rfl := rule_certify hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inr ⟨a, r.signer, x, rfl⟩)))]
    exact ⟨e, hp, Or.inl rfl, Or.inl hlive⟩

/-- **[X-12]** Only the holder's transfer creates an offer: an offer that appears
on a plot is the holder's, to the key and with the snapshot the transfer names,
for `offer_s` seconds. -/
theorem offer_by_holder_only {p : Plot} {e e' : PlotEntry} (h : applyR c s r now = .ok s')
    (hp : s.plot? p = some e) (hp' : s'.plot? p = some e') (hne : e'.offer ≠ e.offer) :
    e'.offer = none ∨
      ∃ to snap, r.body = .transfer p to snap ∧ r.signer = e.holder ∧ e'.offer = some (to, now + s.params.offer_s, snap) := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  rw [bookkeep_plot?] at hp'
  cases hb : r.body with
  | claim q ep' =>
    obtain ⟨-, -, inh, rfl⟩ := rule_claim hb he
    rw [plot?_claim] at hp'
    split at hp'
    · cases hp'; exact Or.inl rfl
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | update q ep' =>
    obtain ⟨rfl, -⟩ := rule_update hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact absurd rfl hne
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | transfer q to snap =>
    obtain ⟨rfl, -, e₀, hq, hholder, -⟩ := rule_transfer hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›
      rw [hp] at hp' hq; cases hp'; cases hq
      exact Or.inr ⟨to, snap, by first | rfl | exact hb, hholder.symm, rfl⟩
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | cancel q =>
    obtain ⟨rfl, -⟩ := rule_cancel hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact Or.inl rfl
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | accept q ep' =>
    obtain ⟨e₀, deadline, snap, -, -, -, -, rfl⟩ := rule_accept hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact Or.inl rfl
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | release q snap =>
    obtain ⟨rfl, -⟩ := rule_release hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact Or.inl rfl
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | restore q ep' =>
    obtain ⟨rfl, -⟩ := rule_restore hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact Or.inl rfl
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | lapse q ev =>
    obtain ⟨rfl, -⟩ := rule_lapse hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact Or.inl rfl
    · rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | suspend t reason =>
    obtain ⟨-, h'⟩ := rule_suspend hb he
    rw [plot?_untouched eff p (by
      rcases h' with ⟨q, h'⟩ | ⟨k, h'⟩
      · exact Or.inl ⟨q, reason, h'⟩
      · exact Or.inr (Or.inl ⟨k, reason, h'⟩))] at hp'
    rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | unsuspend t reason =>
    obtain ⟨-, h'⟩ := rule_unsuspend hb he
    rcases h' with ⟨q, rfl⟩ | ⟨k, rfl⟩
    · rw [plot?_unsuspendPlot] at hp'
      split at hp'
      · subst ‹p = q›; rw [hp] at hp'; cases hp'; exact absurd rfl hne
      · rw [hp] at hp'; cases hp'; exact absurd rfl hne
    · rw [unsuspendKey_plot?, hp] at hp'
      cases hp'
      exact absurd (thawIf_tenancy _ _ _).2.2.2.2 hne
  | publish d v hash =>
    obtain ⟨-, rfl⟩ := rule_publish hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inl ⟨d, v, hash, rfl⟩)))] at hp'
    rw [hp] at hp'; cases hp'; exact absurd rfl hne
  | certify a i x consent =>
    obtain rfl := rule_certify hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inr ⟨a, r.signer, x, rfl⟩)))] at hp'
    rw [hp] at hp'; cases hp'; exact absurd rfl hne

/-- **[X-13]** During the grace period only the former holder brings a ruin back
to life, and only by a restore. -/
theorem ruin_grace {p : Plot} {e e' : PlotEntry} (h : applyR c s r now = .ok s') (hp : s.plot? p = some e)
    (hg : s.status p now = .ruinGrace) (hp' : s'.plot? p = some e') (hlive : e'.status = .live) :
    ∃ ep, r.body = .restore p ep ∧ r.signer = e.holder := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  rw [bookkeep_plot?] at hp'
  have hruin : e.status = .ruin := by
    cases hst : e.status
    · have := status_live (now := now) hp hst; rw [hg] at this; cases this
    · rfl
  cases hb : r.body with
  | claim q ep' =>
    obtain ⟨-, hst, inh, rfl⟩ := rule_claim hb he
    rw [plot?_claim] at hp'
    split at hp'
    · subst ‹p = q›; rcases hst with hst | hst <;> simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | update q ep' =>
    obtain ⟨rfl, e₀, hq, -, hl⟩ := rule_update hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | transfer q to snap =>
    obtain ⟨rfl, -, e₀, hq, -, hl⟩ := rule_transfer hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | cancel q =>
    obtain ⟨rfl, e₀, hq, -, hl⟩ := rule_cancel hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | accept q ep' =>
    obtain ⟨e₀, deadline, snap, hq, -, hl, -, rfl⟩ := rule_accept hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | release q snap =>
    obtain ⟨rfl, e₀, hq, -, hl⟩ := rule_release hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | restore q ep' =>
    obtain ⟨rfl, -, e₀, hq, -, hholder⟩ := rule_restore hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; exact ⟨ep', by first | rfl | exact hb, hholder.symm⟩
    · rw [hp] at hp'; cases hp'; simp_all
  | lapse q ev =>
    obtain ⟨rfl, -, e₀, hq, hl, -⟩ := rule_lapse hb he
    simp only [runEffect] at hp'; rw [modifyPlot_plot?] at hp'
    split at hp'
    · subst ‹p = q›; rw [hp] at hq; cases hq; simp_all
    · rw [hp] at hp'; cases hp'; simp_all
  | suspend t reason =>
    obtain ⟨-, h'⟩ := rule_suspend hb he
    rw [plot?_untouched eff p (by
      rcases h' with ⟨q, h'⟩ | ⟨k, h'⟩
      · exact Or.inl ⟨q, reason, h'⟩
      · exact Or.inr (Or.inl ⟨k, reason, h'⟩))] at hp'
    rw [hp] at hp'; cases hp'; simp_all
  | unsuspend t reason =>
    obtain ⟨-, h'⟩ := rule_unsuspend hb he
    rcases h' with ⟨q, rfl⟩ | ⟨k, rfl⟩
    · rw [plot?_unsuspendPlot] at hp'
      split at hp'
      · subst ‹p = q›; rw [hp] at hp'; cases hp'; simp_all
      · rw [hp] at hp'; cases hp'; simp_all
    · rw [unsuspendKey_plot?, hp] at hp'
      cases hp'
      rw [(thawIf_tenancy _ _ _).2.1] at hlive
      simp_all
  | publish d v hash =>
    obtain ⟨-, rfl⟩ := rule_publish hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inl ⟨d, v, hash, rfl⟩)))] at hp'
    rw [hp] at hp'; cases hp'; simp_all
  | certify a i x consent =>
    obtain rfl := rule_certify hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inr ⟨a, r.signer, x, rfl⟩)))] at hp'
    rw [hp] at hp'; cases hp'; simp_all

/-- **[X-13]** After the grace period anyone may claim the ruin: the rule accepts
a claim of an open, unsuspended ruin by any key. -/
theorem ruin_open_claimable {p : Plot} {ep : String} (hopen : s.status p now = .ruinOpen)
    (hsusp : AList.has s.suspendedPlots p = false) (hb : r.body = .claim p ep) :
    rule c s r now = .ok (.claim p r.signer ep ((s.plot? p).bind (·.snapshot))) := by
  simp [rule, hb, hsusp, hopen]

/-- **[X-13]** Whoever claims a ruin receives its snapshot: the claim keeps it
(the registry's part of "authorship is kept"; the elements' authors live in the
snapshot itself). -/
theorem claim_keeps_snapshot {p : Plot} {ep : String} {e : PlotEntry} (h : applyR c s r now = .ok s')
    (hb : r.body = .claim p ep) (hp : s.plot? p = some e) : ∃ e', s'.plot? p = some e' ∧ e'.snapshot = e.snapshot := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  simp only [rule, hb] at he
  split at he
  · cases he
  split at he
  · exfalso; have := status_free ‹_›; simp_all
  · cases he
    rw [bookkeep_plot?]
    simp [runEffect, setPlot_plot?, hp]
  · cases he

/-- **[X-14]**, **[X-38]** Suspension freezes the lapse clock: no lapse of a
suspended plot, nor of a plot whose holder (or its operator) is suspended. -/
theorem lapse_frozen_by_suspension {p : Plot} {ev : Evidence} {e : PlotEntry} (hb : r.body = .lapse p ev)
    (hp : s.plot? p = some e) (hs : AList.has s.suspendedPlots p = true ∨ s.isSuspendedKey e.holder now = true) :
    applyR c s r now ≠ .ok s' := by
  intro h
  obtain ⟨-, eff, he, -⟩ := applyR_ok h
  simp only [rule, hb, hp] at he
  split at he
  · cases he
  split at he
  · cases he
  split at he
  · cases he
  rcases hs with hs | hs <;> simp_all

/-- **[X-13]**, **[X-14]** A lapsed ruin whose former holder is suspended stays in
grace, however much time passes. -/
theorem lapsed_ruin_stays_in_grace {p : Plot} {e : PlotEntry} (hp : s.plot? p = some e) (hr : e.status = .ruin)
    (hl : e.lapsed = true) (hs : s.isSuspendedKey e.holder now = true) : s.status p now = .ruinGrace := by
  simp [State.status, hp, hr, hl, hs]

/-- **[X-14]** Unsuspending a plot starts its lapse window again (`tenure_reset := now`). -/
theorem unsuspend_restarts_window {p : Plot} {reason : String} {e : PlotEntry} (h : applyR c s r now = .ok s')
    (hb : r.body = .unsuspend (.plot p) reason) (hp : s.plot? p = some e) :
    s'.plot? p = some { e with tenureReset := now } := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  simp only [rule, hb] at he
  split at he
  · cases he
  split at he
  · cases he
    rw [bookkeep_plot?]
    simp only [runEffect]
    rw [modifyPlot_plot?]
    simp only [State.plot?] at hp ⊢
    simp [hp]
  · cases he

/-- **[X-37]**, **[X-38]** The steward's own records — suspend, unsuspend, publish,
certify — change no plot's tenancy: holder, status, endpoint, snapshot and offer
of every plot stay as they are, and no plot appears or disappears. -/
theorem steward_bounds (h : applyR c s r now = .ok s')
    (hb : (∃ t reason, r.body = .suspend t reason) ∨ (∃ t reason, r.body = .unsuspend t reason) ∨
      (∃ d v hash, r.body = .publish d v hash) ∨ (∃ a i x consent, r.body = .certify a i x consent))
    (p : Plot) :
    (s'.plot? p = none ↔ s.plot? p = none) ∧
      ∀ e, s.plot? p = some e → ∃ e', s'.plot? p = some e' ∧ e'.holder = e.holder ∧ e'.status = e.status ∧
        e'.endpoint = e.endpoint ∧ e'.snapshot = e.snapshot ∧ e'.offer = e.offer := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  rw [bookkeep_plot?]
  rcases hb with ⟨t, reason, hb⟩ | ⟨t, reason, hb⟩ | ⟨d, v, hash, hb⟩ | ⟨a, i, x, consent, hb⟩
  · obtain ⟨-, h'⟩ := rule_suspend hb he
    rw [plot?_untouched eff p (by
      rcases h' with ⟨q, h'⟩ | ⟨k, h'⟩
      · exact Or.inl ⟨q, reason, h'⟩
      · exact Or.inr (Or.inl ⟨k, reason, h'⟩))]
    exact ⟨Iff.rfl, fun e he => ⟨e, he, rfl, rfl, rfl, rfl, rfl⟩⟩
  · obtain ⟨-, h'⟩ := rule_unsuspend hb he
    rcases h' with ⟨q, rfl⟩ | ⟨k, rfl⟩
    · rw [plot?_unsuspendPlot]
      split
      · subst ‹p = q›
        refine ⟨by simp, fun e he => ?_⟩
        rw [he]; exact ⟨_, rfl, rfl, rfl, rfl, rfl, rfl⟩
      · exact ⟨Iff.rfl, fun e he => ⟨e, he, rfl, rfl, rfl, rfl, rfl⟩⟩
    · rw [unsuspendKey_plot?]
      refine ⟨by simp, fun e he => ?_⟩
      rw [he]
      exact ⟨_, rfl, (thawIf_tenancy _ _ _).1, (thawIf_tenancy _ _ _).2.1, (thawIf_tenancy _ _ _).2.2.1,
        (thawIf_tenancy _ _ _).2.2.2.1, (thawIf_tenancy _ _ _).2.2.2.2⟩
  · obtain ⟨-, rfl⟩ := rule_publish hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inl ⟨d, v, hash, rfl⟩)))]
    exact ⟨Iff.rfl, fun e he => ⟨e, he, rfl, rfl, rfl, rfl, rfl⟩⟩
  · obtain rfl := rule_certify hb he
    rw [plot?_untouched _ p (Or.inr (Or.inr (Or.inr ⟨a, r.signer, x, rfl⟩)))]
    exact ⟨Iff.rfl, fun e he => ⟨e, he, rfl, rfl, rfl, rfl, rfl⟩⟩

/-- **[X-38]** The steward signs no lapse: in a valid genesis the steward and the
prober are different keys, and only the prober's lapse is accepted. -/
theorem steward_cannot_lapse {p : Plot} {ev : Evidence} (hg : s.genesis.valid = true) (hb : r.body = .lapse p ev)
    (hs : r.signer = s.steward) : applyR c s r now ≠ .ok s' := by
  intro h
  obtain ⟨-, eff, he, -⟩ := applyR_ok h
  simp only [rule, hb] at he
  split at he
  · cases he
  · simp only [Genesis.valid, Bool.and_eq_true, bne_iff_ne, ne_eq] at hg
    simp_all [State.steward, State.prober]

/-- **[X-14]**, **[X-38]** The holder-only records (update, transfer, cancel, release)
are accepted only from the live plot's holder — the steward included: the rule
has no exception. -/
theorem holder_rules_bind_everyone {p : Plot} (h : applyR c s r now = .ok s')
    (hb : (∃ ep, r.body = .update p ep) ∨ (∃ to snap, r.body = .transfer p to snap) ∨ r.body = .cancel p ∨
      (∃ snap, r.body = .release p snap)) :
    ∃ e, s.plot? p = some e ∧ e.holder = r.signer ∧ e.status = .live := by
  obtain ⟨-, eff, he, -⟩ := applyR_ok h
  rcases hb with ⟨ep, hb⟩ | ⟨to, snap, hb⟩ | hb | ⟨snap, hb⟩ <;> simp only [rule, hb] at he <;> split at he <;>
    first | (rename_i heq; exact ⟨_, held_ok heq⟩) | cases he

/-- **[X-37]** Suspend, unsuspend and publish are accepted from the steward only. -/
theorem steward_only (h : applyR c s r now = .ok s')
    (hb : (∃ t reason, r.body = .suspend t reason) ∨ (∃ t reason, r.body = .unsuspend t reason) ∨
      (∃ d v hash, r.body = .publish d v hash)) : r.signer = s.steward := by
  obtain ⟨-, eff, he, -⟩ := applyR_ok h
  rcases hb with ⟨t, reason, hb⟩ | ⟨t, reason, hb⟩ | ⟨d, v, hash, hb⟩ <;> simp only [rule, hb] at he <;>
    split at he <;> simp_all

end LandRules

section Replicas

/-! ## Replay keeps the genesis; equal dumps of two replicas = equal states -/

theorem runEffect_genesis (s : State) (now : Nat) (e : Effect) : (runEffect s now e).genesis = s.genesis := by
  cases e <;> simp only [runEffect, State.setPlot, State.modifyPlot] <;> (try split) <;> rfl

theorem bookkeep_genesis (s : State) (r : Record) (now : Nat) : (bookkeep s r now).genesis = s.genesis := by
  simp only [bookkeep]; split <;> split <;> rfl

theorem applyR_genesis {c : Crypto} {s s' : State} {r : Record} {now : Nat} (h : applyR c s r now = .ok s') :
    s'.genesis = s.genesis := by
  obtain ⟨-, e, -, rfl⟩ := applyR_ok h
  rw [bookkeep_genesis, runEffect_genesis]

theorem step_genesis {c : Crypto} {s s' : State} {j : J} {now : Nat} (h : step c s j now = .ok s') :
    s'.genesis = s.genesis := by
  unfold step at h
  split at h
  · cases h
  · exact applyR_genesis h

theorem stepEntry_genesis {c : Crypto} {s s' : State} {e : Entry} (h : stepEntry c s e = .ok s') :
    s'.genesis = s.genesis := by
  unfold stepEntry at h
  split at h
  · cases h
  · split at h
    · cases h; exact step_genesis ‹_›
    · cases h

/-- Every state a log replays to has the genesis the replay started from. -/
theorem replay_genesis {c : Crypto} {g : Genesis} : ∀ (log : List Entry) (s : State),
    replay c g log = .ok s → s.genesis = g := by
  suffices ∀ (log : List Entry) (s₀ s : State), log.foldlM (stepEntry c) s₀ = .ok s → s.genesis = s₀.genesis by
    intro log s h; exact this log _ s h
  intro log
  induction log with
  | nil => intro s₀ s h; simp [List.foldlM_nil, pure, Except.pure] at h; subst h; rfl
  | cons e log ih =>
    intro s₀ s h
    rw [List.foldlM_cons] at h
    cases h₁ : stepEntry c s₀ e with
    | error _ => simp [h₁, bind, Except.bind] at h
    | ok s₁ =>
      simp only [h₁, bind, Except.bind] at h
      rw [ih s₁ s h, stepEntry_genesis h₁]

/-- **[X-9]** Two replicas of one world whose dumps agree hold the same state: `State.dump`
(what a node serves as its state) determines the state. -/
theorem replay_dump_inj {c : Crypto} {g : Genesis} {log log' : List Entry} {s s' : State}
    (h : replay c g log = .ok s) (h' : replay c g log' = .ok s') (hd : s.dump = s'.dump) : s = s' :=
  State.dump_inj s s' (by rw [replay_genesis log s h, replay_genesis log' s' h']) hd

/-! ## Signatures of accepted records -/

/-- **[X-10]**, **[X-14]** Under the real signature checks an accepted record carries its signer's
signature over its unsigned form (`verify_sound`): the record was signed by the key it names. -/
theorem accepted_record_signed_by_signer {s s' : State} {r : Record} {now : Nat}
    (h : applyR realCrypto s r now = .ok s') :
    Canon.sign r.signer (signingBytes .record r.unsignedJ) = r.sig := by
  obtain ⟨hc, -⟩ := applyR_ok h
  exact (verify_sound _ _ _ (commonChecks_ok hc).2.1).1

/-- **[X-14]** No other key produced an accepted record's signature (`sign_keys_disjoint`): a holder's
records cannot be forged by the steward or anyone else. -/
theorem accepted_record_not_forged {s s' : State} {r : Record} {now : Nat}
    (h : applyR realCrypto s r now = .ok s') (k : Key) (hk : k ≠ r.signer) (m : String) :
    Canon.sign k m ≠ r.sig := by
  rw [← accepted_record_signed_by_signer h]
  exact sign_keys_disjoint k r.signer m _ hk

/-- **[X-14]** Unsuspending a key thaws what its suspension froze (`PlotEntry.thaw`): every live plot
held by the key (or by an agent it certified) has its lapse window restarted, and every lapsed ruin
of theirs has a grace period of at least `grace_s` from now. -/
theorem unsuspend_key_thaws {c : Crypto} {s s' : State} {r : Record} {now : Nat} {p : Plot} {k : Key}
    {reason : String} {e : PlotEntry} (h : applyR c s r now = .ok s')
    (hb : r.body = .unsuspend (.key k) reason) (hp : s.plot? p = some e) (hk : e.holder ∈ s.frozenBy k now) :
    ∃ e', s'.plot? p = some e' ∧ (e.status = .live → e'.tenureReset = now) ∧
      (e.status = .ruin → e.lapsed = true → ∃ g, e'.graceUntil = some g ∧ now + s.params.grace_s ≤ g) := by
  obtain ⟨-, eff, he, rfl⟩ := applyR_ok h
  simp only [rule, hb] at he
  split at he
  · cases he
  split at he
  · cases he
    rw [bookkeep_plot?, unsuspendKey_plot?, hp]
    refine ⟨_, rfl, ?_, ?_⟩
    · intro hl; simp [thawIf, PlotEntry.thaw, hk, hl]
    · intro hr hl
      simp [thawIf, PlotEntry.thaw, hk, hr, hl]
      exact Nat.le_max_right _ _
  · cases he

end Replicas

end Mindform.Xirang
