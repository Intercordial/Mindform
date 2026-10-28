/-!
# Canonical encoding and domain-separated signatures ([X-4], [I-18])

The Lean reading of `src/mindform/xirang/canon.py`. Everything Xirang hashes or
signs is first normalized and encoded as canonical JSON; a signature covers a
domain prefix `xirang/<purpose>/v1\n` followed by those bytes, so a signature
made for one purpose never verifies for another; a key capability signs only
for the purposes it was scoped to.

## Definitions and theorems (index)

* `J` — JSON values: `null`, `bool`, `int` (|n| < 2^53), `dec` (a non-integer
  number as an integer count of thousandths), `str`, `arr`, `obj` (an
  association list; canonical form sorts it by key).
* `normalize` — the canonical form of a value: integral decimals become
  integers, object keys are sorted (`normalize_idem`: it is idempotent).
* `encode`, `canonical`, `canonicalBytes` — the canonical JSON text of a
  normalized value and its UTF-8 bytes; `canonical_of_normalize_eq`: values with
  the same normal form have the same bytes; `canonical_injective`: distinct
  well-formed normal forms have distinct bytes (stated; proof deferred, see the
  docstring); `encode_head`: the first character of an encoding fixes the kind
  of value.
* `digest` — SHA-256 (hex) of the canonical bytes (executable, no library).
* `Purpose` — the signature purposes, exactly `canon.PURPOSES`; `domain`,
  `signingBytes`; `domain_separation`: different purposes give different signing
  bytes for every pair of values.
* `Key`, `Sig`, `sign`, `verify`, `verify_sound` — the one cryptographic axiom.
* `ScopedSigner` — a key capability over a purpose set; `sign_outside_scope`,
  `world_cannot_sign_record`, `cross_purpose_never_verifies`.
-/

namespace Mindform.Canon

/-! ## JSON values -/

/-- A JSON value as Xirang models it ([X-4]). Numbers are either integers or
non-integers with millimetre (0.001) granularity, kept as an exact count of
thousandths; `dec 2346` is the number 2.346. -/
inductive J where
  | null
  | bool (b : Bool)
  | int (n : Int)
  | dec (thousandths : Int)
  | str (s : String)
  | arr (xs : List J)
  | obj (kvs : List (String × J))
deriving Repr, Inhabited, BEq

/-- Integers and numbers must stay below `2^53` in magnitude (exact in JavaScript too). -/
def maxSafe : Int := 2 ^ 53

/-- Nesting is bounded (`canon.MAX_DEPTH`). -/
def maxDepth : Nat := 32

def keyLe (a b : String × J) : Bool := decide (a.1 ≤ b.1)

/-- Object entries in key order (a stable sort; well-formed objects have no duplicate keys). -/
def sortKeys (kvs : List (String × J)) : List (String × J) := kvs.mergeSort keyLe

mutual
/-- The canonical form of a value: a decimal that is a whole number becomes an
integer (so `2.000` and `2` are the same value), object keys are sorted. Python's
`normalize` also rounds floats to thousandths on their exact binary value; the
model takes the thousandths as given. -/
def normalize : J → J
  | .null => .null
  | .bool b => .bool b
  | .int n => .int n
  | .dec n => if n % 1000 = 0 then .int (n / 1000) else .dec n
  | .str s => .str s
  | .arr xs => .arr (normalizeList xs)
  | .obj kvs => .obj (sortKeys (normalizeObj kvs))

def normalizeList : List J → List J
  | [] => []
  | x :: xs => normalize x :: normalizeList xs

def normalizeObj : List (String × J) → List (String × J)
  | [] => []
  | (k, v) :: kvs => (k, normalize v) :: normalizeObj kvs
end

theorem normalizeObj_eq_map (kvs : List (String × J)) :
    normalizeObj kvs = kvs.map fun kv => (kv.1, normalize kv.2) := by
  induction kvs with
  | nil => rfl
  | cons kv kvs ih => cases kv; simp [normalizeObj, ih]

theorem keyLe_trans (a b c : String × J) : keyLe a b = true → keyLe b c = true → keyLe a c = true := by
  simp only [keyLe, decide_eq_true_eq]; exact String.le_trans

theorem keyLe_total (a b : String × J) : (keyLe a b || keyLe b a) = true := by
  simp only [keyLe, Bool.or_eq_true, decide_eq_true_eq]; exact String.le_total _ _

/-- Sorting by key twice is sorting once. -/
theorem sortKeys_sortKeys (kvs : List (String × J)) : sortKeys (sortKeys kvs) = sortKeys kvs :=
  List.mergeSort_of_pairwise (List.pairwise_mergeSort keyLe_trans keyLe_total kvs)

/-- Normalizing the values of an object commutes with sorting its keys. -/
theorem normalizeObj_sortKeys (kvs : List (String × J)) :
    normalizeObj (sortKeys kvs) = sortKeys (normalizeObj kvs) := by
  rw [normalizeObj_eq_map, normalizeObj_eq_map]
  exact List.map_mergeSort (fun _ _ _ _ => rfl)

mutual
/-- `normalize` is idempotent: the canonical form is a fixed point. -/
theorem normalize_idem : (v : J) → normalize (normalize v) = normalize v
  | .null => rfl
  | .bool _ => rfl
  | .int _ => rfl
  | .dec n => by
    simp only [normalize]
    split
    · rfl
    · simp only [normalize]; split <;> simp_all
  | .str _ => rfl
  | .arr xs => by simp only [normalize, normalizeList_idem xs]
  | .obj kvs => by
    simp only [normalize, normalizeObj_sortKeys, normalizeObj_idem kvs, sortKeys_sortKeys]

theorem normalizeList_idem : (xs : List J) → normalizeList (normalizeList xs) = normalizeList xs
  | [] => rfl
  | x :: xs => by simp only [normalizeList, normalize_idem x, normalizeList_idem xs]

theorem normalizeObj_idem : (kvs : List (String × J)) → normalizeObj (normalizeObj kvs) = normalizeObj kvs
  | [] => rfl
  | (k, v) :: kvs => by simp only [normalizeObj, normalize_idem v, normalizeObj_idem kvs]
end

/-! ### Well-formed values

Python raises `CanonError` for values outside this fragment (numbers out of
range, non-string keys, nesting deeper than 32). -/

def noDupKeys (kvs : List (String × J)) : Bool :=
  let ks := kvs.map (·.1)
  ks.eraseDups.length == ks.length

mutual
/-- Well-formed at nesting depth `d`: numbers in range, unique keys, depth bounded. -/
def J.wfAt : Nat → J → Bool
  | _, .null => true
  | _, .bool _ => true
  | _, .int n => decide (-maxSafe < n ∧ n < maxSafe)
  | _, .dec n => decide (-maxSafe * 1000 < n ∧ n < maxSafe * 1000) && n % 1000 != 0
  | _, .str _ => true
  | d, .arr xs => d < maxDepth && J.wfListAt (d + 1) xs
  | d, .obj kvs => d < maxDepth && noDupKeys kvs && J.wfObjAt (d + 1) kvs

def J.wfListAt : Nat → List J → Bool
  | _, [] => true
  | d, x :: xs => J.wfAt d x && J.wfListAt d xs

def J.wfObjAt : Nat → List (String × J) → Bool
  | _, [] => true
  | d, (_, v) :: kvs => J.wfAt d v && J.wfObjAt d kvs
end

/-- A well-formed value: one Python's `normalize` accepts. (`dec` must not be
integral: those are the `int`s after `normalize`.) -/
def J.wf (v : J) : Bool := J.wfAt 0 v

/-! ## Canonical text -/

def hexDigit (n : Nat) : Char := if n < 10 then Char.ofNat (48 + n) else Char.ofNat (87 + n)

/-- One character as Python's `json.dumps(ensure_ascii=False)` writes it. -/
def escapeChar (c : Char) : List Char :=
  if c = '"' then ['\\', '"']
  else if c = '\\' then ['\\', '\\']
  else if c = '\n' then ['\\', 'n']
  else if c = '\r' then ['\\', 'r']
  else if c = '\t' then ['\\', 't']
  else if c.toNat = 8 then ['\\', 'b']
  else if c.toNat = 12 then ['\\', 'f']
  else if c.toNat < 32 then ['\\', 'u', '0', '0', hexDigit (c.toNat / 16), hexDigit (c.toNat % 16)]
  else [c]

def encodeString (s : String) : List Char := '"' :: (s.toList.flatMap escapeChar) ++ ['"']

def encodeInt (n : Int) : List Char :=
  if n < 0 then '-' :: Nat.toDigits 10 n.natAbs else Nat.toDigits 10 n.natAbs

/-- A non-integral number of thousandths: `-0.063`, `2.5`, `1234567.891` (no trailing zeros,
as the shortest round-trip form of the double Python writes). -/
def encodeDec (n : Int) : List Char :=
  let a := n.natAbs
  let frac := Nat.toDigits 10 (a % 1000)
  let frac := List.replicate (3 - frac.length) '0' ++ frac
  let frac := (frac.reverse.dropWhile (· = '0')).reverse
  (if n < 0 then ['-'] else []) ++ Nat.toDigits 10 (a / 1000) ++ '.' :: frac

def sepBy (sep : Char) : List (List Char) → List Char
  | [] => []
  | [x] => x
  | x :: xs => x ++ sep :: sepBy sep xs

mutual
/-- The canonical JSON text of a normalized value: keys sorted, no whitespace, `,` and `:`. -/
def encode : J → List Char
  | .null => ['n', 'u', 'l', 'l']
  | .bool true => ['t', 'r', 'u', 'e']
  | .bool false => ['f', 'a', 'l', 's', 'e']
  | .int n => encodeInt n
  | .dec n => encodeDec n
  | .str s => encodeString s
  | .arr xs => '[' :: sepBy ',' (encodeList xs) ++ [']']
  | .obj kvs => '{' :: sepBy ',' (encodeObj kvs) ++ ['}']

def encodeList : List J → List (List Char)
  | [] => []
  | x :: xs => encode x :: encodeList xs

def encodeObj : List (String × J) → List (List Char)
  | [] => []
  | (k, v) :: kvs => (encodeString k ++ ':' :: encode v) :: encodeObj kvs
end

/-- Canonical JSON text of any value (`canon.canonical`, as text). -/
def canonical (v : J) : String := String.ofList (encode (normalize v))

/-- Canonical JSON bytes (`canon.canonical`). -/
def canonicalBytes (v : J) : ByteArray := (canonical v).toUTF8

/-- Values with the same normal form have the same canonical bytes. -/
theorem canonical_of_normalize_eq {a b : J} (h : normalize a = normalize b) : canonical a = canonical b := by
  simp [canonical, h]

/-- The first character of an encoding tells the kind of value: `n`, `t`/`f`, a
digit or `-`, `"`, `[`, `{` — the top level of the injectivity argument. -/
theorem encode_head (v : J) :
    (encode v).head? = some (match v with
      | .null => 'n' | .bool true => 't' | .bool false => 'f'
      | .int n => if n < 0 then '-' else (Nat.toDigits 10 n.natAbs).headD '0'
      | .dec n => if n < 0 then '-' else (Nat.toDigits 10 (n.natAbs / 1000)).headD '0'
      | .str _ => '"' | .arr _ => '[' | .obj _ => '{') := by
  cases v with
  | bool b => cases b <;> rfl
  | int n =>
    simp only [encode, encodeInt]
    split
    · rfl
    · cases h : Nat.toDigits 10 n.natAbs with
      | nil => exact absurd h Nat.toDigits_ne_nil
      | cons c cs => rfl
  | dec n =>
    simp only [encode, encodeDec]
    split
    · rfl
    · cases h : Nat.toDigits 10 (n.natAbs / 1000) with
      | nil => exact absurd h Nat.toDigits_ne_nil
      | cons c cs => rfl
  | _ => rfl

/-- Distinct well-formed normal forms have distinct canonical bytes ([X-4]: the
encoding is an injective function of the value, so a hash or signature names one
value). The proof needs a verified JSON parser (or a prefix-free argument over
the whole grammar) and is deferred; `encode_head` is its first layer. -/
theorem canonical_injective (a b : J) (ha : a.wf = true) (hb : b.wf = true)
    (hna : normalize a = a) (hnb : normalize b = b) (h : canonical a = canonical b) : a = b := by
  sorry

/-! ## SHA-256 (executable; `canon.digest`) -/

namespace Sha256

def k : Array UInt32 := #[
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]

def h0 : Array UInt32 :=
  #[0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]

def rotr (x : UInt32) (n : UInt32) : UInt32 := (x >>> n) ||| (x <<< (32 - n))

def pad (msg : ByteArray) : ByteArray := Id.run do
  let bits : UInt64 := (msg.size * 8).toUInt64
  let mut out := msg.push 0x80
  while out.size % 64 != 56 do
    out := out.push 0
  for i in [0:8] do
    out := out.push (bits >>> (8 * (7 - i)).toUInt64).toUInt8
  return out

def word (b : ByteArray) (i : Nat) : UInt32 :=
  (b.get! i).toUInt32 <<< 24 ||| (b.get! (i + 1)).toUInt32 <<< 16 |||
    (b.get! (i + 2)).toUInt32 <<< 8 ||| (b.get! (i + 3)).toUInt32

def compress (h : Array UInt32) (b : ByteArray) (off : Nat) : Array UInt32 := Id.run do
  let mut w : Array UInt32 := Array.replicate 64 0
  for i in [0:16] do
    w := w.set! i (word b (off + 4 * i))
  for i in [16:64] do
    let s0 := rotr w[i - 15]! 7 ^^^ rotr w[i - 15]! 18 ^^^ (w[i - 15]! >>> 3)
    let s1 := rotr w[i - 2]! 17 ^^^ rotr w[i - 2]! 19 ^^^ (w[i - 2]! >>> 10)
    w := w.set! i (w[i - 16]! + s0 + w[i - 7]! + s1)
  let mut a := h[0]!
  let mut bb := h[1]!
  let mut c := h[2]!
  let mut d := h[3]!
  let mut e := h[4]!
  let mut f := h[5]!
  let mut g := h[6]!
  let mut hh := h[7]!
  for i in [0:64] do
    let S1 := rotr e 6 ^^^ rotr e 11 ^^^ rotr e 25
    let ch := (e &&& f) ^^^ (~~~e &&& g)
    let t1 := hh + S1 + ch + k[i]! + w[i]!
    let S0 := rotr a 2 ^^^ rotr a 13 ^^^ rotr a 22
    let maj := (a &&& bb) ^^^ (a &&& c) ^^^ (bb &&& c)
    let t2 := S0 + maj
    hh := g
    g := f
    f := e
    e := d + t1
    d := c
    c := bb
    bb := a
    a := t1 + t2
  return #[h[0]! + a, h[1]! + bb, h[2]! + c, h[3]! + d, h[4]! + e, h[5]! + f, h[6]! + g, h[7]! + hh]

def hash (msg : ByteArray) : ByteArray := Id.run do
  let p := pad msg
  let mut h := h0
  for blk in [0:p.size / 64] do
    h := compress h p (blk * 64)
  let mut out := ByteArray.empty
  for x in h do
    out := out.push (x >>> 24).toUInt8
    out := out.push (x >>> 16).toUInt8
    out := out.push (x >>> 8).toUInt8
    out := out.push x.toUInt8
  return out

def hex (b : ByteArray) : String :=
  String.ofList (b.toList.flatMap fun x => [hexDigit (x.toNat / 16), hexDigit (x.toNat % 16)])

end Sha256

/-- SHA-256 (hex) of the canonical encoding (`canon.digest`). -/
def digest (v : J) : String := Sha256.hex (Sha256.hash (canonicalBytes v))

/-! ## Purposes and domain separation -/

/-- The signature purposes, exactly `canon.PURPOSES`. -/
inductive Purpose where
  | record | snapshot | element | kind | action | session | cert | grant | vocab | denylist | asset | probe
  | modulePackage | moduleIndex
deriving DecidableEq, Repr, Inhabited

def Purpose.name : Purpose → String
  | .record => "record" | .snapshot => "snapshot" | .element => "element" | .kind => "kind"
  | .action => "action" | .session => "session" | .cert => "cert" | .grant => "grant"
  | .vocab => "vocab" | .denylist => "denylist" | .asset => "asset" | .probe => "probe"
  | .modulePackage => "module_package" | .moduleIndex => "module_index"

def Purpose.all : List Purpose :=
  [.record, .snapshot, .element, .kind, .action, .session, .cert, .grant, .vocab, .denylist, .asset, .probe,
    .modulePackage, .moduleIndex]

/-- The domain prefix of a purpose (`canon.domain`): `xirang/<purpose>/v1\n`. -/
def domain (p : Purpose) : String := "xirang/" ++ p.name ++ "/v1\n"

/-- What a signature for `p` over `v` covers (`canon.signing_bytes`), as text; the
bytes are its UTF-8 encoding. -/
def signingBytes (p : Purpose) (v : J) : String := domain p ++ canonical v

/-- The characters up to and including the first newline. -/
def throughNl : List Char → List Char
  | [] => []
  | c :: cs => if c = '\n' then [c] else c :: throughNl cs

theorem throughNl_append (l a : List Char) (h : '\n' ∈ l) : throughNl (l ++ a) = throughNl l := by
  induction l with
  | nil => simp at h
  | cons c cs ih =>
    simp only [List.cons_append, throughNl]
    split
    · rfl
    · rw [ih]
      simp only [List.mem_cons] at h
      rcases h with h | h
      · exact absurd h.symm ‹_›
      · exact h

/-- Every domain is its own first line: one newline, at the end. -/
theorem domain_line (p : Purpose) : throughNl (domain p).toList = (domain p).toList ∧ '\n' ∈ (domain p).toList := by
  cases p <;> decide

/-- Domains differ between purposes. -/
theorem domain_injective (p q : Purpose) (h : domain p = domain q) : p = q := by
  cases p <;> cases q <;> first | rfl | exact absurd h (by decide)

/-- **Domain separation** ([X-4], [I-18]): signing bytes for different purposes are
never equal, whatever the values — a signature made for one purpose cannot be
presented as a signature for another. -/
theorem domain_separation (p q : Purpose) (v w : J) (hpq : p ≠ q) : signingBytes p v ≠ signingBytes q w := by
  intro h
  apply hpq
  apply domain_injective
  apply String.ext
  have h' := congrArg String.toList h
  simp only [signingBytes, String.toList_append] at h'
  have hp := domain_line p
  have hq := domain_line q
  calc (domain p).toList = throughNl ((domain p).toList ++ (canonical v).toList) := by
        rw [throughNl_append _ _ hp.2, hp.1]
    _ = throughNl ((domain q).toList ++ (canonical w).toList) := by rw [h']
    _ = (domain q).toList := by rw [throughNl_append _ _ hq.2, hq.1]

/-! ## Keys, signatures and the cryptographic axiom -/

/-- A public key (the base64 text records carry). In the model a key *names its
holder*: `sign k` is what the holder of `k` — and nobody else — can compute. -/
abbrev Key := String

/-- A signature (base64 text). -/
abbrev Sig := String

/-- The holder of `k` signing the text `m` (its UTF-8 bytes). Abstract. -/
opaque sign : Key → String → Sig

/-- Signature verification (`identity.verify` over `signing_bytes`). Abstract. -/
opaque verify : Key → String → Sig → Bool

/-- **The one cryptographic axiom** (existential unforgeability, idealized): a
signature that verifies under `k` over `m` is the signature `k`'s holder makes
over `m`, and it is not that holder's signature over any other text. (The model
cannot say "the holder ran `sign`"; it says the signature is a function of the
holder's key and the exact text, so a verified signature identifies the text
its holder signed. Correctness — the holder's own signature verifies — is not
needed by any theorem and is not assumed.) -/
axiom verify_sound (k : Key) (m : String) (s : Sig) :
    verify k m s = true → sign k m = s ∧ ∀ m', sign k m' = s → m' = m

/-- **The second cryptographic axiom** (key separation): different keys never
produce the same signature, over any texts. Together with `verify_sound` this
is what "the holder of `k` cannot produce another key's signature" means in the
model: nobody can produce a string in the range of `sign k'` for a foreign `k'`.
This is weaker than existential unforgeability (the model has no adversary and
no secret); it is the whole content of every "cannot forge" theorem, which is
why it is an axiom with a name rather than a hypothesis of those theorems. -/
axiom sign_keys_disjoint (k k' : Key) (m m' : String) : k ≠ k' → sign k m ≠ sign k' m'

/-- A verified Xirang signature under `k` for purpose `p` over `v` (`canon.check`). -/
def check (k : Key) (p : Purpose) (v : J) (s : Sig) : Bool := verify k (signingBytes p v) s

/-- A key capability limited to some purposes (`canon.ScopedSigner`): it signs
canonical values for those purposes and nothing else — never raw bytes. -/
structure ScopedSigner where
  key : Key
  purposes : List Purpose

/-- `sign` succeeds only inside the scope (Python raises `PermissionError`). -/
def ScopedSigner.sign (s : ScopedSigner) (p : Purpose) (v : J) : Option Sig :=
  if p ∈ s.purposes then some (Canon.sign s.key (signingBytes p v)) else none

theorem sign_outside_scope (s : ScopedSigner) (p : Purpose) (v : J) (h : p ∉ s.purposes) :
    s.sign p v = none := by
  simp [ScopedSigner.sign, h]

/-- The purposes of a mind's world capability (`IdentityEnv.xirang_signers().world`). -/
def worldPurposes : List Purpose := [.action, .session, .element, .kind, .asset, .cert]

/-- A `{world}` capability cannot sign a registry record ([I-9], [X-40]). -/
theorem world_cannot_sign_record (k : Key) (v : J) :
    (ScopedSigner.mk k worldPurposes).sign .record v = none :=
  sign_outside_scope _ _ _ (by simp [worldPurposes])

/-- A signature a scoped signer made for purpose `p` never verifies for a purpose
`q ≠ p`, over any value (domain separation plus `verify_sound`). -/
theorem cross_purpose_never_verifies (s : ScopedSigner) (p q : Purpose) (v w : J) (σ : Sig)
    (hsig : s.sign p v = some σ) (hpq : q ≠ p) : check s.key q w σ = false := by
  simp only [ScopedSigner.sign] at hsig
  split at hsig
  · cases hsig
    cases hv : check s.key q w (Canon.sign s.key (signingBytes p v))
    · rfl
    · exfalso
      have ⟨_, huniq⟩ := verify_sound _ _ _ hv
      exact domain_separation p q v w (Ne.symm hpq) (huniq _ rfl)
  · cases hsig

end Mindform.Canon
