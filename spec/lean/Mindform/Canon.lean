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
  the same normal form have the same bytes; `canonical_injective` (and
  `encode_injective`): distinct normal forms have distinct bytes, proved by
  reading the text back (`encode_inj`); `encode_head`: the first character of an
  encoding fixes the kind of value.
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
/-- Well-formed at nesting depth `d`: no value deeper than `maxDepth` (Python's `normalize` refuses a
value, scalar or container, at `_depth > MAX_DEPTH`), numbers in range, unique keys. -/
def J.wfAt : Nat → J → Bool
  | d, .null => d ≤ maxDepth
  | d, .bool _ => d ≤ maxDepth
  | d, .int n => d ≤ maxDepth && decide (-maxSafe < n ∧ n < maxSafe)
  | d, .dec n => d ≤ maxDepth && decide (-maxSafe * 1000 < n ∧ n < maxSafe * 1000) && n % 1000 != 0
  | d, .str _ => d ≤ maxDepth
  | d, .arr xs => d ≤ maxDepth && J.wfListAt (d + 1) xs
  | d, .obj kvs => d ≤ maxDepth && noDupKeys kvs && J.wfObjAt (d + 1) kvs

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


/-! ### Injectivity of the encoding

`canonical_injective` ([X-4]) is proved by reading an encoding back: an encoded value followed by a
*boundary* (the end of the text, `,`, `]` or `}`) determines the value and the remainder (`encode_inj`),
by structural recursion over the value, with one lemma per kind of leaf (`encodeInt_inj`,
`encodeDec_inj`, `encodeString_inj`) and the first character telling the kinds apart (`encode_tag`). -/

/-- What may follow an encoded value inside a larger encoding: nothing, or `,`, `]`, `}`. -/
def boundary (r : List Char) : Prop := ∀ c, r.head? = some c → c = ',' ∨ c = ']' ∨ c = '}'

theorem boundary_nil : boundary [] := fun _ h => by simp at h

theorem boundary_cons {c : Char} (r : List Char) (hc : c = ',' ∨ c = ']' ∨ c = '}') : boundary (c :: r) :=
  fun d h => by simp only [List.head?_cons, Option.some.injEq] at h; subst h; exact hc

theorem boundary_not_digit {r : List Char} (h : boundary r) : ∀ c, r.head? = some c → c.isDigit = false := by
  intro c hc
  rcases h c hc with rfl | rfl | rfl <;> decide

theorem boundary_ne_dot {r : List Char} (h : boundary r) (t : List Char) : r ≠ '.' :: t := by
  intro ht
  rcases h '.' (by rw [ht]; rfl) with h' | h' | h' <;> cases h'

/-- A maximal run of characters satisfying `p`, followed by something that does not, is read back uniquely. -/
theorem run_inj {p : Char → Bool} : ∀ (l l' r r' : List Char), (∀ c ∈ l, p c = true) → (∀ c ∈ l', p c = true) →
    (∀ c, r.head? = some c → p c = false) → (∀ c, r'.head? = some c → p c = false) →
    l ++ r = l' ++ r' → l = l' ∧ r = r'
  | [], [], _, _, _, _, _, _, h => ⟨rfl, h⟩
  | [], c :: l', r, _, _, hl', hr, _, h => by
    simp only [List.nil_append, List.cons_append] at h
    have h1 := hr c (by rw [h]; rfl)
    have h2 := hl' c List.mem_cons_self
    simp [h1] at h2
  | c :: l, [], _, r', hl, _, _, hr', h => by
    simp only [List.nil_append, List.cons_append] at h
    have h1 := hr' c (by rw [← h]; rfl)
    have h2 := hl c List.mem_cons_self
    simp [h1] at h2
  | c :: l, c' :: l', r, r', hl, hl', hr, hr', h => by
    simp only [List.cons_append, List.cons.injEq] at h
    obtain ⟨rfl, h⟩ := h
    have := run_inj l l' r r' (fun d hd => hl d (List.mem_cons_of_mem _ hd))
      (fun d hd => hl' d (List.mem_cons_of_mem _ hd)) hr hr' h
    exact ⟨by rw [this.1], this.2⟩

/-- The number a run of decimal digits denotes. -/
def natOfDigits (cs : List Char) : Nat := cs.foldl (fun n c => 10 * n + (c.toNat - 48)) 0

theorem natOfDigits_toDigits (n : Nat) : natOfDigits (Nat.toDigits 10 n) = n := by
  induction n using Nat.strongRecOn with
  | _ n ih =>
    rw [Nat.toDigits_eq_ite (by decide)]
    split
    · simp [natOfDigits, Nat.toNat_digitChar_sub_48_of_lt_ten ‹_›]
    · unfold natOfDigits
      rw [List.foldl_append]
      have := ih (n / 10) (Nat.div_lt_self (by omega) (by decide))
      unfold natOfDigits at this
      rw [this]
      simp [Nat.toNat_digitChar_sub_48_of_lt_ten (Nat.mod_lt _ (by decide))]
      omega

theorem toDigits_inj {a b : Nat} (h : Nat.toDigits 10 a = Nat.toDigits 10 b) : a = b := by
  have := congrArg natOfDigits h
  simpa [natOfDigits_toDigits] using this

theorem toDigits_digits {n : Nat} : ∀ c ∈ Nat.toDigits 10 n, c.isDigit = true :=
  fun _ hc => Nat.isDigit_of_mem_toDigits (by decide) (by decide) hc

theorem toDigits_head {n : Nat} : ∃ c cs, Nat.toDigits 10 n = c :: cs ∧ c.isDigit = true := by
  cases h : Nat.toDigits 10 n with
  | nil => exact absurd h Nat.toDigits_ne_nil
  | cons c cs => exact ⟨c, cs, rfl, toDigits_digits c (h ▸ List.mem_cons_self)⟩

theorem natOfDigits_zeros (k : Nat) (l : List Char) : natOfDigits (List.replicate k '0' ++ l) = natOfDigits l := by
  induction k with
  | zero => rfl
  | succ k ih => simpa [natOfDigits, List.replicate_succ] using ih

/-- A digit run followed by something that is not a digit is read back uniquely. -/
theorem digits_append_inj {a b : Nat} {r r' : List Char}
    (hr : ∀ c, r.head? = some c → c.isDigit = false) (hr' : ∀ c, r'.head? = some c → c.isDigit = false)
    (h : Nat.toDigits 10 a ++ r = Nat.toDigits 10 b ++ r') : a = b ∧ r = r' := by
  obtain ⟨h1, h2⟩ := run_inj _ _ _ _ toDigits_digits toDigits_digits hr hr' h
  exact ⟨toDigits_inj h1, h2⟩

theorem toDigits_length_le : ∀ (k n : Nat), 1 ≤ k → n < 10 ^ k → (Nat.toDigits 10 n).length ≤ k
  | 0, _, hk, _ => by omega
  | k + 1, n, _, hn => by
    rw [Nat.toDigits_eq_ite (by decide)]
    split
    · simp
    · rw [List.length_append, List.length_singleton]
      have : n / 10 < 10 ^ k := by
        rw [Nat.pow_succ] at hn
        exact Nat.div_lt_of_lt_mul (by rw [Nat.mul_comm]; exact hn)
      have hk : 1 ≤ k := by
        cases k with
        | zero => simp at hn; omega
        | succ k => omega
      have := toDigits_length_le k (n / 10) hk this
      omega

theorem mem_takeWhile {p : Char → Bool} : ∀ (l : List Char), ∀ a ∈ l.takeWhile p, p a = true
  | [], _, h => by simp at h
  | b :: l, a, h => by
    rw [List.takeWhile_cons] at h
    split at h
    · rcases List.mem_cons.mp h with rfl | h
      · assumption
      · exact mem_takeWhile l a h
    · simp at h

/-- Trailing zeros removed. -/
def stripZeros (l : List Char) : List Char := (l.reverse.dropWhile (· = '0')).reverse

theorem stripZeros_pad (l : List Char) :
    stripZeros l ++ List.replicate (l.length - (stripZeros l).length) '0' = l := by
  unfold stripZeros
  have hsplit := List.takeWhile_append_dropWhile (p := fun c => decide (c = '0')) (l := l.reverse)
  have hrep : l.reverse.takeWhile (fun c => decide (c = '0')) =
      List.replicate (l.reverse.takeWhile (fun c => decide (c = '0'))).length '0' := by
    apply List.eq_replicate_iff.mpr
    exact ⟨rfl, fun c hc => by simpa using mem_takeWhile _ c hc⟩
  have hlen : l.length - (l.reverse.dropWhile (fun c => decide (c = '0'))).reverse.length =
      (l.reverse.takeWhile (fun c => decide (c = '0'))).length := by
    have := congrArg List.length hsplit
    simp only [List.length_append, List.length_reverse] at this ⊢
    omega
  rw [hlen]
  have hrev : (l.reverse.takeWhile (fun c => decide (c = '0'))).reverse =
      l.reverse.takeWhile (fun c => decide (c = '0')) := by
    rw [hrep, List.reverse_replicate]
  calc (l.reverse.dropWhile (fun c => decide (c = '0'))).reverse ++
        List.replicate (l.reverse.takeWhile (fun c => decide (c = '0'))).length '0'
      = (l.reverse.dropWhile (fun c => decide (c = '0'))).reverse ++
          (l.reverse.takeWhile (fun c => decide (c = '0'))).reverse := by
        rw [hrev, ← hrep]
    _ = (l.reverse.takeWhile (fun c => decide (c = '0')) ++ l.reverse.dropWhile (fun c => decide (c = '0'))).reverse := by
        rw [List.reverse_append]
    _ = l := by rw [hsplit, List.reverse_reverse]

theorem mem_stripZeros {l : List Char} {c : Char} (h : c ∈ stripZeros l) : c ∈ l := by
  unfold stripZeros at h
  rw [List.mem_reverse] at h
  exact List.mem_reverse.mp ((List.dropWhile_sublist _).subset h)

/-- The fractional digits of a number of thousandths: three digits with trailing zeros removed. -/
def fracDigits (a : Nat) : List Char :=
  let frac := Nat.toDigits 10 (a % 1000)
  stripZeros (List.replicate (3 - frac.length) '0' ++ frac)

theorem fracDigits_digits {a : Nat} : ∀ c ∈ fracDigits a, c.isDigit = true := by
  intro c hc
  have := mem_stripZeros hc
  rw [List.mem_append] at this
  rcases this with h | h
  · rw [List.eq_of_mem_replicate h]; decide
  · exact toDigits_digits c h

theorem pad3_length (a : Nat) :
    (List.replicate (3 - (Nat.toDigits 10 (a % 1000)).length) '0' ++ Nat.toDigits 10 (a % 1000)).length = 3 := by
  have := toDigits_length_le 3 (a % 1000) (by decide) (Nat.mod_lt _ (by decide))
  simp only [List.length_append, List.length_replicate]
  omega

theorem fracDigits_inj {a b : Nat} (h : fracDigits a = fracDigits b) : a % 1000 = b % 1000 := by
  unfold fracDigits at h
  simp only at h
  have ha := stripZeros_pad (List.replicate (3 - (Nat.toDigits 10 (a % 1000)).length) '0' ++ Nat.toDigits 10 (a % 1000))
  have hb := stripZeros_pad (List.replicate (3 - (Nat.toDigits 10 (b % 1000)).length) '0' ++ Nat.toDigits 10 (b % 1000))
  rw [pad3_length] at ha hb
  rw [h] at ha
  have := ha.symm.trans hb
  have := congrArg natOfDigits this
  rw [natOfDigits_zeros, natOfDigits_zeros, natOfDigits_toDigits, natOfDigits_toDigits] at this
  exact this

/-- The decimal encoding, spelled with `fracDigits`. -/
theorem encodeDec_eq (n : Int) :
    encodeDec n = (if n < 0 then ['-'] else []) ++ Nat.toDigits 10 (n.natAbs / 1000) ++ '.' :: fracDigits n.natAbs := by
  simp [encodeDec, fracDigits, stripZeros]

theorem encodeInt_inj {n m : Int} {r r' : List Char} (hr : boundary r) (hr' : boundary r')
    (h : encodeInt n ++ r = encodeInt m ++ r') : n = m ∧ r = r' := by
  unfold encodeInt at h
  split at h <;> split at h
  · simp only [List.cons_append, List.cons.injEq, true_and] at h
    obtain ⟨h1, h2⟩ := digits_append_inj (boundary_not_digit hr) (boundary_not_digit hr') h
    exact ⟨by omega, h2⟩
  · obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := m.natAbs)
    rw [hc] at h
    simp only [List.cons_append, List.cons.injEq] at h
    rw [← h.1] at hd
    cases hd
  · obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := n.natAbs)
    rw [hc] at h
    simp only [List.cons_append, List.cons.injEq] at h
    rw [h.1] at hd
    cases hd
  · obtain ⟨h1, h2⟩ := digits_append_inj (boundary_not_digit hr) (boundary_not_digit hr') h
    exact ⟨by omega, h2⟩

theorem dot_not_digit (t : List Char) : ∀ c, ('.' :: t).head? = some c → c.isDigit = false := by
  intro c hc
  simp only [List.head?_cons, Option.some.injEq] at hc
  subst hc; decide

theorem encodeDec_inj {n m : Int} {r r' : List Char} (hr : boundary r) (hr' : boundary r')
    (h : encodeDec n ++ r = encodeDec m ++ r') : n = m ∧ r = r' := by
  rw [encodeDec_eq, encodeDec_eq] at h
  have key : ∀ {a b : Nat}, Nat.toDigits 10 (a / 1000) ++ '.' :: fracDigits a ++ r =
      Nat.toDigits 10 (b / 1000) ++ '.' :: fracDigits b ++ r' → a = b ∧ r = r' := by
    intro a b h
    simp only [List.append_assoc, List.cons_append] at h
    obtain ⟨h1, h2⟩ := digits_append_inj (dot_not_digit _) (dot_not_digit _) h
    simp only [List.cons.injEq, true_and] at h2
    obtain ⟨h3, h4⟩ := run_inj _ _ _ _ fracDigits_digits fracDigits_digits (boundary_not_digit hr)
      (boundary_not_digit hr') h2
    have := fracDigits_inj h3
    refine ⟨?_, h4⟩
    have ha := Nat.div_add_mod a 1000
    have hb := Nat.div_add_mod b 1000
    omega
  split at h <;> split at h
  · simp only [List.cons_append, List.cons.injEq, true_and] at h
    obtain ⟨h1, h2⟩ := key h
    exact ⟨by omega, h2⟩
  · obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := m.natAbs / 1000)
    rw [hc] at h
    simp only [List.nil_append, List.cons_append, List.cons.injEq] at h
    rw [← h.1] at hd
    cases hd
  · obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := n.natAbs / 1000)
    rw [hc] at h
    simp only [List.nil_append, List.cons_append, List.cons.injEq] at h
    rw [h.1] at hd
    cases hd
  · simp only [List.nil_append] at h
    obtain ⟨h1, h2⟩ := key h
    exact ⟨by omega, h2⟩

/-- An integer and a decimal never share an encoding: the decimal has a `.` where the integer ends. -/
theorem encodeInt_ne_encodeDec {n m : Int} {r r' : List Char} (hr : boundary r) :
    encodeInt n ++ r ≠ encodeDec m ++ r' := by
  intro h
  rw [encodeDec_eq] at h
  unfold encodeInt at h
  have key : ∀ {a b : Nat}, Nat.toDigits 10 a ++ r = Nat.toDigits 10 (b / 1000) ++ '.' :: fracDigits b ++ r' → False := by
    intro a b h
    simp only [List.append_assoc, List.cons_append] at h
    obtain ⟨-, h2⟩ := digits_append_inj (boundary_not_digit hr) (dot_not_digit _) h
    exact boundary_ne_dot hr _ h2
  split at h <;> split at h
  · simp only [List.cons_append, List.cons.injEq, true_and] at h
    exact key h
  · obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := m.natAbs / 1000)
    rw [hc] at h
    simp only [List.nil_append, List.cons_append, List.cons.injEq] at h
    rw [← h.1] at hd
    cases hd
  · obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := n.natAbs)
    rw [hc] at h
    simp only [List.nil_append, List.cons_append, List.cons.injEq] at h
    rw [h.1] at hd
    cases hd
  · simp only [List.nil_append] at h
    exact key h

/-! Strings -/

theorem hexDigit_inj : ∀ n, n < 16 → ∀ m, m < 16 → hexDigit n = hexDigit m → n = m := by decide

theorem escapeChar_head (c : Char) (x : List Char) : (escapeChar c ++ x).head? ≠ some '"' := by
  unfold escapeChar
  split <;> (try split) <;> (try split) <;> (try split) <;> (try split) <;> (try split) <;> (try split) <;>
    (try split) <;> simp_all

def hexVal (c : Char) : Nat := if c.isDigit then c.toNat - 48 else c.toNat - 87

theorem hexVal_hexDigit : ∀ n, n < 16 → hexVal (hexDigit n) = n := by decide

/-- Reading one (possibly escaped) character back: the inverse of `escapeChar`. -/
def unescape1 : List Char → Option (Char × List Char)
  | '\\' :: '"' :: r => some ('"', r)
  | '\\' :: '\\' :: r => some ('\\', r)
  | '\\' :: 'n' :: r => some ('\n', r)
  | '\\' :: 'r' :: r => some ('\r', r)
  | '\\' :: 't' :: r => some ('\t', r)
  | '\\' :: 'b' :: r => some (Char.ofNat 8, r)
  | '\\' :: 'f' :: r => some (Char.ofNat 12, r)
  | '\\' :: 'u' :: '0' :: '0' :: h1 :: h2 :: r => some (Char.ofNat (16 * hexVal h1 + hexVal h2), r)
  | '\\' :: _ => none
  | '"' :: _ => none
  | c :: r => some (c, r)
  | [] => none

theorem unescape1_escapeChar (c : Char) (x : List Char) : unescape1 (escapeChar c ++ x) = some (c, x) := by
  unfold escapeChar
  repeat' split
  all_goals (first | (subst_vars; rfl) | (rw [← Char.ofNat_toNat c, ‹c.toNat = _›]; rfl) | (simp only [List.cons_append, List.nil_append, unescape1]; rw [hexVal_hexDigit _ (by omega), hexVal_hexDigit _ (by omega), Nat.div_add_mod, Char.ofNat_toNat]) | (simp only [List.singleton_append]; rw [unescape1.eq_def]; simp [*]))

theorem escapeChar_inj (c d : Char) (x y : List Char) (h : escapeChar c ++ x = escapeChar d ++ y) : c = d ∧ x = y := by
  have := unescape1_escapeChar c x
  rw [h, unescape1_escapeChar] at this
  simpa using this.symm

theorem esc_inj : ∀ (cs ds : List Char) (r r' : List Char),
    cs.flatMap escapeChar ++ '"' :: r = ds.flatMap escapeChar ++ '"' :: r' → cs = ds ∧ r = r'
  | [], [], _, _, h => by simpa using h
  | [], d :: ds, r, r', h => by
    simp only [List.flatMap_nil, List.nil_append, List.flatMap_cons, List.append_assoc] at h
    exact absurd (by rw [← h]; rfl) (escapeChar_head d _)
  | c :: cs, [], r, r', h => by
    simp only [List.flatMap_nil, List.nil_append, List.flatMap_cons, List.append_assoc] at h
    exact absurd (by rw [h]; rfl) (escapeChar_head c _)
  | c :: cs, d :: ds, r, r', h => by
    simp only [List.flatMap_cons, List.append_assoc] at h
    obtain ⟨rfl, h2⟩ := escapeChar_inj c d _ _ h
    have := esc_inj cs ds r r' h2
    exact ⟨by rw [this.1], this.2⟩

theorem encodeString_inj {s t : String} {r r' : List Char} (h : encodeString s ++ r = encodeString t ++ r') :
    s = t ∧ r = r' := by
  unfold encodeString at h
  simp only [List.cons_append, List.cons.injEq, true_and, List.append_assoc] at h
  obtain ⟨h1, h2⟩ := esc_inj _ _ _ _ h
  exact ⟨String.toList_injective h1, h2⟩

/-! The kind of value an encoding starts with -/

/-- The kind of value a text starts: `null`, a boolean, a number, a string, an array, an object, or none. -/
def headTag (l : List Char) : Nat :=
  match l with
  | [] => 6
  | c :: _ =>
    if c = '-' ∨ c.isDigit then 2 else if c = 'n' then 0 else if c = 't' ∨ c = 'f' then 1
    else if c = '"' then 3 else if c = '[' then 4 else if c = '{' then 5 else 6

def J.tag : J → Nat
  | .null => 0 | .bool _ => 1 | .int _ => 2 | .dec _ => 2 | .str _ => 3 | .arr _ => 4 | .obj _ => 5

theorem headTag_digits (n : Nat) (r : List Char) : headTag (Nat.toDigits 10 n ++ r) = 2 := by
  obtain ⟨c, cs, hc, hd⟩ := toDigits_head (n := n)
  rw [hc]
  simp [headTag, hd]

/-- The first character of an encoding fixes the kind of value (`encode_head`, for the injectivity proof). -/
theorem encode_tag (v : J) (r : List Char) : headTag (encode v ++ r) = v.tag := by
  cases v with
  | bool b => cases b <;> rfl
  | int n =>
    simp only [encode, encodeInt, J.tag]
    split
    · rfl
    · exact headTag_digits _ _
  | dec n =>
    simp only [encode, encodeDec_eq, J.tag]
    split
    · rfl
    · simp only [List.nil_append, List.append_assoc]; exact headTag_digits _ _
  | _ => rfl

theorem tag_le (v : J) : v.tag ≤ 5 := by cases v <;> simp [J.tag]

/-! Arrays and objects -/

/-- What follows the first element of a sequence: nothing, or a comma and the rest. -/
def sepTail (xs : List J) : List Char :=
  match xs with
  | [] => []
  | _ :: _ => ',' :: sepBy ',' (encodeList xs)

theorem sepBy_encodeList_cons (x : J) (xs : List J) : sepBy ',' (encodeList (x :: xs)) = encode x ++ sepTail xs := by
  cases xs <;> simp [encodeList, sepBy, sepTail]

theorem boundary_sepTail_arr (xs : List J) (r : List Char) : boundary (sepTail xs ++ ']' :: r) := by
  cases xs <;> simp only [sepTail, List.nil_append, List.cons_append] <;> apply boundary_cons <;> simp

theorem sepTail_arr_inj {xs ys : List J} {r r' : List Char} (h : sepTail xs ++ ']' :: r = sepTail ys ++ ']' :: r') :
    (xs = [] ∧ ys = [] ∧ r = r') ∨
    (xs ≠ [] ∧ ys ≠ [] ∧ sepBy ',' (encodeList xs) ++ ']' :: r = sepBy ',' (encodeList ys) ++ ']' :: r') := by
  cases xs <;> cases ys <;> simp [sepTail] at h ⊢ <;> exact h

def sepTailObj (kvs : List (String × J)) : List Char :=
  match kvs with
  | [] => []
  | _ :: _ => ',' :: sepBy ',' (encodeObj kvs)

theorem sepBy_encodeObj_cons (k : String) (v : J) (kvs : List (String × J)) :
    sepBy ',' (encodeObj ((k, v) :: kvs)) = encodeString k ++ ':' :: encode v ++ sepTailObj kvs := by
  cases kvs <;> simp [encodeObj, sepBy, sepTailObj]

theorem boundary_sepTail_obj (kvs : List (String × J)) (r : List Char) : boundary (sepTailObj kvs ++ '}' :: r) := by
  cases kvs <;> simp only [sepTailObj, List.nil_append, List.cons_append] <;> apply boundary_cons <;> simp

theorem sepTail_obj_inj {xs ys : List (String × J)} {r r' : List Char}
    (h : sepTailObj xs ++ '}' :: r = sepTailObj ys ++ '}' :: r') :
    (xs = [] ∧ ys = [] ∧ r = r') ∨
    (xs ≠ [] ∧ ys ≠ [] ∧ sepBy ',' (encodeObj xs) ++ '}' :: r = sepBy ',' (encodeObj ys) ++ '}' :: r') := by
  cases xs <;> cases ys <;> simp [sepTailObj] at h ⊢ <;> exact h

/-! Normal forms, element-wise -/

theorem normalizeList_fixed : ∀ (xs : List J), normalizeList xs = xs → ∀ x ∈ xs, normalize x = x
  | [], _, _, h => by simp at h
  | x :: xs, h, y, hy => by
    simp only [normalizeList, List.cons.injEq] at h
    rcases List.mem_cons.mp hy with rfl | hy
    · exact h.1
    · exact normalizeList_fixed xs h.2 y hy

theorem normalizeObj_fixed (kvs : List (String × J)) (h : sortKeys (normalizeObj kvs) = kvs) :
    ∀ kv ∈ kvs, normalize kv.2 = kv.2 := by
  intro kv hkv
  have hmem : kv ∈ normalizeObj kvs := by
    rw [← h] at hkv
    exact (List.mergeSort_perm _ _).mem_iff.mp hkv
  rw [normalizeObj_eq_map] at hmem
  obtain ⟨kv', _, hkv'⟩ := List.mem_map.mp hmem
  rw [← hkv']
  simp only
  exact normalize_idem kv'.2

theorem dec_normalized (n : Int) (h : normalize (.dec n) = .dec n) : n % 1000 ≠ 0 := by
  intro hz
  simp [normalize, hz] at h

/-! The main theorem -/

mutual
/-- An encoded value followed by a boundary is read back uniquely: two normalized values whose
encodings agree, up to boundaries, are the same value with the same remainder. -/
theorem encode_inj : ∀ (a b : J) (r r' : List Char), normalize a = a → normalize b = b →
    boundary r → boundary r' → encode a ++ r = encode b ++ r' → a = b ∧ r = r'
  | a, b, r, r', ha, hb, hr, hr', h => by
    have htag := congrArg headTag h
    rw [encode_tag, encode_tag] at htag
    cases a <;> cases b <;> simp only [J.tag] at htag <;> (try (exact absurd htag (by decide)))
    case null.null => simp only [encode, List.cons_append, List.cons.injEq, true_and] at h; exact ⟨rfl, h⟩
    case bool.bool b1 b2 =>
      cases b1 <;> cases b2 <;> simp only [encode, List.cons_append, List.cons.injEq, true_and] at h
      · exact ⟨rfl, h⟩
      · exact absurd h.1 (by decide)
      · exact absurd h.1 (by decide)
      · exact ⟨rfl, h⟩
    case int.int n m =>
      simp only [encode] at h
      obtain ⟨rfl, h2⟩ := encodeInt_inj hr hr' h
      exact ⟨rfl, h2⟩
    case int.dec n m => simp only [encode] at h; exact absurd h (encodeInt_ne_encodeDec hr)
    case dec.int n m => simp only [encode] at h; exact absurd h.symm (encodeInt_ne_encodeDec hr')
    case dec.dec n m =>
      simp only [encode] at h
      obtain ⟨rfl, h2⟩ := encodeDec_inj hr hr' h
      exact ⟨rfl, h2⟩
    case str.str s t =>
      simp only [encode] at h
      obtain ⟨rfl, h2⟩ := encodeString_inj h
      exact ⟨rfl, h2⟩
    case arr.arr xs ys =>
      simp only [encode, List.cons_append, List.cons.injEq, true_and, List.append_assoc] at h
      simp only [normalize, J.arr.injEq] at ha hb
      obtain ⟨h1, h2⟩ := encodeList_inj xs ys r r' (normalizeList_fixed xs ha) (normalizeList_fixed ys hb) hr hr' h
      exact ⟨by rw [h1], h2⟩
    case obj.obj xs ys =>
      simp only [encode, List.cons_append, List.cons.injEq, true_and, List.append_assoc] at h
      simp only [normalize, J.obj.injEq] at ha hb
      obtain ⟨h1, h2⟩ := encodeObj_inj xs ys r r' (normalizeObj_fixed xs ha) (normalizeObj_fixed ys hb) hr hr' h
      exact ⟨by rw [h1], h2⟩

theorem encodeList_inj : ∀ (xs ys : List J) (r r' : List Char), (∀ x ∈ xs, normalize x = x) →
    (∀ y ∈ ys, normalize y = y) → boundary r → boundary r' →
    sepBy ',' (encodeList xs) ++ ']' :: r = sepBy ',' (encodeList ys) ++ ']' :: r' → xs = ys ∧ r = r'
  | [], [], r, r', _, _, _, _, h => by simpa [encodeList, sepBy] using h
  | [], y :: ys, r, r', _, _, _, _, h => by
    rw [sepBy_encodeList_cons] at h
    simp only [encodeList, sepBy, List.nil_append, List.append_assoc] at h
    have := congrArg headTag h
    rw [encode_tag] at this
    have := tag_le y
    simp [headTag] at *
    omega
  | x :: xs, [], r, r', _, _, _, _, h => by
    rw [sepBy_encodeList_cons] at h
    simp only [encodeList, sepBy, List.nil_append, List.append_assoc] at h
    have := congrArg headTag h
    rw [encode_tag] at this
    have := tag_le x
    simp [headTag] at *
    omega
  | x :: xs, y :: ys, r, r', hxs, hys, hr, hr', h => by
    rw [sepBy_encodeList_cons, sepBy_encodeList_cons] at h
    simp only [List.append_assoc] at h
    obtain ⟨rfl, h2⟩ := encode_inj x y _ _ (hxs x List.mem_cons_self) (hys y List.mem_cons_self)
      (boundary_sepTail_arr xs r) (boundary_sepTail_arr ys r') h
    rcases sepTail_arr_inj h2 with ⟨rfl, rfl, rfl⟩ | ⟨-, -, h3⟩
    · exact ⟨rfl, rfl⟩
    · have := encodeList_inj xs ys r r' (fun z hz => hxs z (List.mem_cons_of_mem _ hz))
        (fun z hz => hys z (List.mem_cons_of_mem _ hz)) hr hr' h3
      exact ⟨by rw [this.1], this.2⟩

theorem encodeObj_inj : ∀ (xs ys : List (String × J)) (r r' : List Char), (∀ x ∈ xs, normalize x.2 = x.2) →
    (∀ y ∈ ys, normalize y.2 = y.2) → boundary r → boundary r' →
    sepBy ',' (encodeObj xs) ++ '}' :: r = sepBy ',' (encodeObj ys) ++ '}' :: r' → xs = ys ∧ r = r'
  | [], [], r, r', _, _, _, _, h => by simpa [encodeObj, sepBy] using h
  | [], (k, v) :: ys, r, r', _, _, _, _, h => by
    rw [sepBy_encodeObj_cons] at h
    simp only [encodeObj, sepBy, encodeString, List.nil_append, List.append_assoc, List.cons_append] at h
    simp at h
  | (k, v) :: xs, [], r, r', _, _, _, _, h => by
    rw [sepBy_encodeObj_cons] at h
    simp only [encodeObj, sepBy, encodeString, List.nil_append, List.append_assoc, List.cons_append] at h
    simp only [List.cons.injEq] at h; exact absurd h.1 (by decide)
  | (k, v) :: xs, (k', v') :: ys, r, r', hxs, hys, hr, hr', h => by
    rw [sepBy_encodeObj_cons, sepBy_encodeObj_cons] at h
    simp only [List.append_assoc, List.cons_append] at h
    obtain ⟨rfl, h2⟩ := encodeString_inj h
    simp only [List.cons.injEq, true_and] at h2
    obtain ⟨rfl, h3⟩ := encode_inj v v' _ _ (hxs (k, v) List.mem_cons_self) (hys (k, v') List.mem_cons_self)
      (boundary_sepTail_obj xs r) (boundary_sepTail_obj ys r') h2
    rcases sepTail_obj_inj h3 with ⟨rfl, rfl, rfl⟩ | ⟨-, -, h4⟩
    · exact ⟨rfl, rfl⟩
    · have := encodeObj_inj xs ys r r' (fun z hz => hxs z (List.mem_cons_of_mem _ hz))
        (fun z hz => hys z (List.mem_cons_of_mem _ hz)) hr hr' h4
      exact ⟨by rw [this.1], this.2⟩
end

/-- Distinct normal forms have distinct canonical text: the encoding is injective, so a hash or a
signature names one value. (The whole text is an encoded value followed by the empty boundary.) -/
theorem encode_injective (a b : J) (hna : normalize a = a) (hnb : normalize b = b) (h : encode a = encode b) :
    a = b :=
  (encode_inj a b [] [] hna hnb boundary_nil boundary_nil (by simpa using h)).1

set_option linter.unusedVariables false in
/-- Distinct well-formed normal forms have distinct canonical bytes ([X-4]: the
encoding is an injective function of the value, so a hash or signature names one
value). Well-formedness is not needed for injectivity (`encode_injective`); it is
what Python's `normalize` accepts, kept so that the statement speaks of the values
Xirang signs. -/
theorem canonical_injective (a b : J) (ha : a.wf = true) (hb : b.wf = true)
    (hna : normalize a = a) (hnb : normalize b = b) (h : canonical a = canonical b) : a = b := by
  unfold canonical at h
  rw [hna, hnb] at h
  exact encode_injective a b hna hnb (String.ofList_injective h)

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

/-- The purposes of a mind's world capability (`IdentityEnv.xirang_signers().world`, the `xirang` handle). -/
def worldPurposes : List Purpose := [.action, .session, .element, .kind, .asset, .cert]

/-- The purposes of a mind's land capability (`.land`, the `xirang_land` handle): registry records and grants. -/
def landPurposes : List Purpose := [.record, .grant]

/-- The purposes of a mind's host capability (`.host`, the `xirang_host` handle): snapshots. -/
def hostPurposes : List Purpose := [.snapshot]

/-- The three capabilities are disjoint: no purpose is signed by two of them. -/
theorem capabilities_disjoint :
    (worldPurposes.filter (landPurposes.contains ·)) = [] ∧ (worldPurposes.filter (hostPurposes.contains ·)) = [] ∧
      (landPurposes.filter (hostPurposes.contains ·)) = [] := by decide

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
