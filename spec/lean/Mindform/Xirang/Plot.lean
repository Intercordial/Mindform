import Mindform.Xirang.Registry

/-!
# The plot protocol and its permissions ([X-7], [X-8], [X-15], [X-18]..[X-22], [X-26]..[X-29])

The Lean reading of `packages/xirang/src/xirang/protocol.py` and `plotserver.py`: what a
plot server decides. The registry (claim, transfer, release, suspend, ...) is
`Mindform.Xirang.Registry`; this file takes the registry's facts as given (`Facts`) and
defines, for one served plot, who may enter, move, speak, use, play and build, and what
the accepted action does to the plot. Everything is executable: the golden permission
table (`testdata/lean_golden/plot_golden.json`) is computed from `run`.

The steward has no role here: suspension and the denylist reach a plot only through the
registry's facts; on a plot the steward's key is a visitor like any other
(`stranger_is_visitor`).

## What the model leaves out (not covered by the golden set either)

* **Floors are rectangles** (`Rect`); on the wire a floor is a polygon of 3..64 points. A
  floor's region check (`_floor_ok`) goes over the rectangle's four corners.
* **Footprints turn by quarter turns only**: `turn` is exact for yaws that are multiples of
  90°; any other yaw is read as yaw 0 (Python turns by the real angle). Bounding boxes are
  whole millimetres; `std/path@1` (boxed by its points) is not modelled.
* **The replay memory is unbounded** (`World.seen`); Python's `protocol.Nonces` forgets a
  nonce once its time is out of the window and bounds the memory per key and in total.
* **Speech timing**: the floor (one speaker at a time per area, the queue, `floor_busy`,
  `speech_cut`) and the duration of a line are not modelled; `say` is the permission alone.
* **Use-argument schemas** (`bad_args`), the script's run (`script_error`,
  `script_disabled`) and the music notation of `play` are not modelled.
* **The `asset` operation** (an upload) and the `blueprint` operation are not modelled;
  `unasset` is. Sizes and bounds of the information (`too_large`, [X-16]) and the key /
  id syntax are Python's.
* **Sessions**: the syntax of `auth`, the endpoint, the world and the session capacity are not
  modelled (`admit` keeps the certificate and the block); when a key is sanctioned the model
  drops its presences and sessions (`World.enforceKeys`) and refuses its next signed action,
  where Python also closes the connection.

## Definitions and theorems (index)

Vocabulary: `Err` (the error codes, exactly `protocol.ERRORS` plus the session refusals),
`Role` (holder / agent of the holder / grantee / visitor), `Right` (`build`, `script`),
`expressions`, `gestures`, `holderOnlyOps`, the limits (`tsWindowS`, `maxVisitorLineMs`,
`reachM`, `maxPresences`, ...).

Geometry: `Pos`, `Pt` (metres), `Rect`, `inRect`, `inColumn`; `MPt` (millimetres), `turn`,
`inRectMm`, `KindDef.extent`, `footprint` (`plotinfo.footprint` plus the position:
what a grantee's placement is judged by).

Certificates ([X-7]): `Cert`, `Cert.payload` (what the operator signs), `Cert.valid`
(`protocol.check_cert`: the agent is the session's key, the times hold at `now`, and the
operator's signature verifies), `Cert.inForce` (the times alone, for a certificate that
verified when the session opened).

The registry's facts: `Facts` (certified agents, suspended keys, the denylist, the prober),
`Facts.ofState`, `Facts.agentOperator`, `Facts.isSuspendedKey`, `Facts.keyBlock`
(`_key_block`: suspended / denylisted, the prober never), `admit` (`_admit` without the
syntax and the capacity: the certificate, then the block).

The plot: `Zone`, `Floor`, `Element` (a placed signed design: `Element.definitionJ` is what
its author signed, `Element.attributed` whether it verifies [X-27]), `KindDef`, `Grant`
(`Grant.payload`, `Info.validGrants`: signed by the current holder for this plot [X-28]),
`Info`, `Info.valid` (the part of `plotinfo.validate` the model keeps), `grantedIn`.

Sessions and presences: `Session` (key and the certificate it showed), `Presence`, `World`
(the plot, its bans and presences, the sessions, the facts, the clock, the replay memory),
`World.certOf` (`_cert_of`: a certificate any session of the key showed), `World.agentOf`,
`World.certFor` (the certificate a session is judged by), `World.role`, `World.mayWindow` ([X-8]),
`World.holderSide`, `World.enforceKeys` (`_enforce_keys`), `closeEnough` ([X-26]),
`reachable` ([X-15]).

Actions ([X-20]): `Op` (the build operations), `Act`, `Action` (kind, fields, plot, key,
time, nonce, signature), `Action.unsignedJ` (what the signature covers), `signedChecks`
(`_signed`: form, signature, the session's key, the plot, freshness, the block, replay).

The decision: `run cr w s a : Except Err World` (the error the server answers, or the world
after the action), `decide`, `may`, `step`; `opGate`, `applySimple`, `applyDraft`, `applyOp`,
`applyOps` (`_Build.apply`), `builder`, `build`, `linkBack` (reverse links, sorted as Python
sorts them).

Theorems (all proved; the axioms beyond Lean's own are `Canon.verify_sound` and
`Canon.sign_keys_disjoint`):
* `accepted_signed_by_key` ([X-20]): an accepted signed action is attributed to the session's
  key, and its signature is that key's holder's signature over exactly this action
  (`verify_sound`).
* `holder_cannot_forge_visitor` ([X-20], §6): a signature the plot holder made (over anything)
  is never accepted as another key's action (`sign_keys_disjoint`).
* `accepted_targets_this_plot` ([X-20], "redirect"): every accepted action names the plot the
  server decided it for; `replayed_nonce_refused` and `replay_of_accepted` ([X-20], "replay"):
  a remembered (key, nonce) is never accepted — and, when the action is otherwise in order,
  the answer is `replayed`; the world after an accepted signed action refuses that action.
* `grant_by_holder_only` ([X-28]): a `grant` operation is accepted only from the holder's own
  session, and the grant it adds is for this plot and verifies under the holder's key;
  `valid_grant_signed_by_holder`: a valid grant carries the holder's signature over its payload.
* `visitor_build_needs_grant`, `build_not_visitor` ([X-28]): an accepted build comes from the
  holder, its agent or a key with a valid grant to it (`grantee_has_grant`).
* Cert expiry ([X-7]): an expired certificate verifies for nobody (`cert_valid_expired`),
  gives no agent (`agentOf_expired`) and so no agent role (`expired_cert_no_agent_role`);
  `agentOperator_expired`: the same for the registry's certification.
* `element_signature_fixes_definition` ([X-27], [X-29]): two attributed elements with the
  same author and signature have the same canonical definition text: a design cannot be
  changed under its author's signature; `element_author_not_transferable`: nor presented as
  someone else's (`sign_keys_disjoint`); anyone may place a copy (`copy_attributed`).
* `revoke_removes_right`, `revoked_holds_nothing` ([X-28]): after `revoke k` no grant to `k`
  remains, so `k` holds no right in any region; `revoke_by_holder_only`.
* `window_only_holder_side` ([X-8]), `visitor_enters_at_gate` ([X-19]),
  `members_use_not_visitor` ([X-22]), `stranger_is_visitor`, `holder_role`.

Helper lemmas (`may_run`, `run_ok_signed`, `signedChecks_none`, `signedChecks_none_plot`,
`role_holder`, `builder_ok`, `build_ok`, `applyOps_mem`, `applyOp_gate`, `opGate_holderOnly`,
`may_build`, `remember_role`, `perform_seen`, `step_seen`) live in the section `Lemmas`.
-/

namespace Mindform.Xirang.Plot

open Mindform.Canon Mindform.Xirang

/-! ## Vocabulary and limits (`protocol.py`, `plotserver.py`) -/

/-- The error codes a plot server answers (`protocol.ERRORS`, in order) and the codes a
session is refused with (`bad_auth`, `wrong_world`; `capacity`, `suspended` and
`denylisted` are shared). -/
inductive Err where
  | badRequest | notServed | notPresent | refused | badAction | badSignature | replayed | unknownZone
  | notOnFloor | unreachableZone | unknownElement | unknownUse | badArgs | tooFar | notPermitted | floorBusy
  | speechCut | scriptError | scriptDisabled | invalidPlot | tooLarge | badAsset | rateLimited | capacity
  | banned | suspended | denylisted | internal
  | badAuth | wrongWorld
deriving DecidableEq, Repr, Inhabited

def Err.name : Err → String
  | .badRequest => "bad_request" | .notServed => "not_served" | .notPresent => "not_present"
  | .refused => "refused" | .badAction => "bad_action" | .badSignature => "bad_signature"
  | .replayed => "replayed" | .unknownZone => "unknown_zone" | .notOnFloor => "not_on_floor"
  | .unreachableZone => "unreachable_zone" | .unknownElement => "unknown_element" | .unknownUse => "unknown_use"
  | .badArgs => "bad_args" | .tooFar => "too_far" | .notPermitted => "not_permitted" | .floorBusy => "floor_busy"
  | .speechCut => "speech_cut" | .scriptError => "script_error" | .scriptDisabled => "script_disabled"
  | .invalidPlot => "invalid_plot" | .tooLarge => "too_large" | .badAsset => "bad_asset"
  | .rateLimited => "rate_limited" | .capacity => "capacity" | .banned => "banned" | .suspended => "suspended"
  | .denylisted => "denylisted" | .internal => "internal"
  | .badAuth => "bad_auth" | .wrongWorld => "wrong_world"

/-- `protocol.ERRORS`. -/
def errorCodes : List String :=
  [Err.badRequest, .notServed, .notPresent, .refused, .badAction, .badSignature, .replayed, .unknownZone,
    .notOnFloor, .unreachableZone, .unknownElement, .unknownUse, .badArgs, .tooFar, .notPermitted, .floorBusy,
    .speechCut, .scriptError, .scriptDisabled, .invalidPlot, .tooLarge, .badAsset, .rateLimited, .capacity,
    .banned, .suspended, .denylisted, .internal].map Err.name

/-- The roles a plot server judges by (`_role`). -/
inductive Role where
  | holder | agent | grantee | visitor
deriving DecidableEq, Repr, Inhabited

def Role.name : Role → String
  | .holder => "holder" | .agent => "agent" | .grantee => "grantee" | .visitor => "visitor"

/-- The rights a grant gives ([X-28]). -/
inductive Right where
  | build | script
deriving DecidableEq, Repr, Inhabited

def Right.name : Right → String
  | .build => "build" | .script => "script"

def expressions : List String := ["neutral", "happy", "sad", "angry", "surprised", "relaxed"]
def gestures : List String :=
  ["none", "wave", "nod", "shake_head", "think", "bow", "cheer", "clap", "stretch", "dance", "shy", "laugh"]

/-- The build operations only the holder performs (`HOLDER_ONLY_OPS`). -/
def holderOnlyOps : List String := ["grant", "revoke", "ban", "unban", "enable"]

def tsWindowS : Nat := 300
def maxVisitorLineMs : Nat := 60000
def minDurationMs : Nat := 500
def maxText : Nat := 2000
def maxOps : Nat := 256
/-- Metres: how close a person (or an agent at an element without a zone) stands to use it. -/
def reachM : Int := 3
def maxPresences : Nat := 64
def plotEdge : Int := 128

/-- `protocol.speech_duration_ms`: about 7 characters per second, at least 1.8 s (integer arithmetic;
Python computes it in floating point, which agrees on the texts of the golden set). -/
def speechDurationMs (text : String) : Nat := max 1800 (1000 + text.length * 1000 / 7)

/-- `protocol.max_duration_ms`. -/
def maxDurationMs (text : String) : Nat := max (2 * speechDurationMs text) 3000 + 5000

/-! ## Geometry (local metres, integers in the model) -/

/-- A local position `[x, y, z]`. -/
abbrev Pos := Int × Int × Int
/-- A ground point `(x, z)`. -/
abbrev Pt := Int × Int

def Pos.xz (p : Pos) : Pt := (p.1, p.2.2)

/-- A grant region or a floor: `[x0, z0, x1, z1]`. -/
structure Rect where
  x0 : Int
  z0 : Int
  x1 : Int
  z1 : Int
deriving DecidableEq, Repr, Inhabited

/-- `geometry.in_rect`: edges included. -/
def inRect (p : Pt) (r : Rect) : Bool :=
  min r.x0 r.x1 ≤ p.1 && p.1 ≤ max r.x0 r.x1 && min r.z0 r.z1 ≤ p.2 && p.2 ≤ max r.z0 r.z1

def Rect.corners (r : Rect) : List Pt := [(r.x0, r.z0), (r.x1, r.z0), (r.x1, r.z1), (r.x0, r.z1)]

/-- `geometry.in_column` [X-6]. -/
def inColumn (p : Pt) : Bool := 0 ≤ p.1 && p.1 < plotEdge && 0 ≤ p.2 && p.2 < plotEdge

def dist2 (a b : Pt) : Int := (a.1 - b.1) * (a.1 - b.1) + (a.2 - b.2) * (a.2 - b.2)

/-- A ground point in millimetres: the corners of a bounding box (whole millimetres, halved)
turned by a quarter turn are exact in this unit. -/
abbrev MPt := Int × Int

def Pt.mm (p : Pt) : MPt := (1000 * p.1, 1000 * p.2)

/-- `geometry.in_rect` for a point in millimetres and a region in metres. -/
def inRectMm (p : MPt) (r : Rect) : Bool :=
  1000 * min r.x0 r.x1 ≤ p.1 && p.1 ≤ 1000 * max r.x0 r.x1 && 1000 * min r.z0 r.z1 ≤ p.2 &&
    p.2 ≤ 1000 * max r.z0 r.z1

/-- `geometry.footprint`'s turn about y (three.js `rotation.y`: `x' = x cos + z sin`,
`z' = -x sin + z cos`), exact for the quarter turns; any other yaw is read as 0 (see the
file's docstring). -/
def turn (yaw : Int) (d : Int × Int) : Int × Int :=
  match yaw % 360 with
  | 90 => (d.2, -d.1)
  | 180 => (-d.1, -d.2)
  | 270 => (-d.2, d.1)
  | _ => d

def posJ (p : Pos) : J := .arr [.int p.1, .int p.2.1, .int p.2.2]
def rectJ (r : Rect) : J := .arr [.int r.x0, .int r.z0, .int r.x1, .int r.z1]

/-! ## Agent certificates [X-7] -/

/-- `CERT = {agent, operator, issued, expires, sig}` (times in seconds). -/
structure Cert where
  agent : Key
  operator : Key
  issued : Nat
  expires : Nat
  sig : Sig
deriving DecidableEq, Repr, Inhabited

/-- `protocol.cert_payload`: what the operator signs (purpose `cert`), and what the agent signs to consent. -/
def Cert.payload (c : Cert) : J :=
  .obj [("agent", .str c.agent), ("operator", .str c.operator), ("issued", .int c.issued), ("expires", .int c.expires)]

def Cert.toJ (c : Cert) : J :=
  .obj [("agent", .str c.agent), ("operator", .str c.operator), ("issued", .int c.issued),
    ("expires", .int c.expires), ("sig", .str c.sig)]

/-- `_cert_valid`: the times of a certificate that verified when the session opened. -/
def Cert.inForce (c : Cert) (now : Nat) : Bool := c.issued ≤ now && now < c.expires

/-- `protocol.check_cert`: a certificate of `key` as an agent, signed by its operator, valid at `now`
(the key syntax Python also checks is left out). -/
def Cert.valid (cr : Crypto) (c : Cert) (key : Key) (now : Nat) : Bool :=
  c.agent == key && c.operator != c.agent && c.issued < c.expires && c.expires ≤ c.issued + maxCertS &&
    c.inForce now && cr.verify c.operator .cert c.payload c.sig

/-! ## The registry's facts, as the plot server consults them -/

/-- What of the registry a plot server consults: the prober, the certified agents
(`certify` records: agent -> (operator, expires)), the suspended keys and the steward's
denylist of keys. -/
structure Facts where
  prober : Key
  agents : List (Key × (Key × Nat))
  suspendedKeys : List Key
  denylisted : List Key
deriving Repr, Inhabited

/-- The facts of a registry state and a published denylist. -/
def Facts.ofState (s : State) (denylisted : List Key) : Facts :=
  { prober := s.prober, agents := s.agents, suspendedKeys := s.suspendedKeys.map (·.1), denylisted }

/-- `State.agentOperator`: the operator that certified `k`, while the certification holds. -/
def Facts.agentOperator (f : Facts) (k : Key) (now : Nat) : Option Key :=
  match AList.get? f.agents k with
  | some (op, expires) => if now < expires then some op else none
  | none => none

/-- `State.isSuspendedKey` [X-7]. -/
def Facts.isSuspendedKey (f : Facts) (k : Key) (now : Nat) : Bool :=
  f.suspendedKeys.contains k ||
    match AList.get? f.agents k with
    | some (op, expires) => now < expires && f.suspendedKeys.contains op
    | none => false

theorem ofState_agentOperator (s : State) (d : List Key) (k : Key) (now : Nat) :
    (Facts.ofState s d).agentOperator k now = s.agentOperator k now := rfl

/-- `_key_block`: why a key may not take part, or `none` ([X-7], [X-37], [X-39]). The prober is
never refused. A certificate the session showed extends its operator's sanction to it. -/
def Facts.keyBlock (f : Facts) (now : Nat) (k : Key) (cert : Option Cert) : Option Err :=
  if k == f.prober then none
  else if f.isSuspendedKey k now then some .suspended
  else if f.denylisted.contains k then some .denylisted
  else if (match f.agentOperator k now with | some op => f.denylisted.contains op | none => false) then
    some .denylisted
  else match cert with
    | some c =>
      if f.isSuspendedKey c.operator now then some .suspended
      else if f.denylisted.contains c.operator then some .denylisted
      else none
    | none => none

/-! ## The plot's information (`plotinfo.py`, the part the decisions read) -/

structure Use where
  id : String
  /-- `who: members`: only the holder's side and grantees [X-22]. -/
  members : Bool := false
deriving DecidableEq, Repr, Inhabited

/-- A kind: its uses, whether it is an instrument, its bounding box on the ground (x and z
extents in millimetres; `bboxParam` names the parameter that replaces it, as `std/box@1`'s
`size`) and (plot kinds) its author. -/
structure KindDef where
  id : String
  uses : List Use := []
  instrument : Bool := false
  bbox : Int × Int := (1000, 1000)
  bboxParam : Option String := none
  author : Option Key := none
  sig : Sig := ""
deriving DecidableEq, Repr, Inhabited

/-- A JSON number in millimetres (`J.dec` counts thousandths). -/
def mmOf : J → Option Int
  | .int n => some (1000 * n)
  | .dec t => some t
  | _ => none

/-- `vocab.extent` on the ground: the kind's box, or the element's parameter when the kind names
one (`none` when that parameter is not three numbers: Python's `VocabError`). -/
def KindDef.extent (k : KindDef) (params : J) : Option (Int × Int) :=
  match k.bboxParam with
  | none => some k.bbox
  | some name =>
    match params with
    | .obj kvs =>
      match AList.get? kvs name with
      | none => some k.bbox
      | some (.arr [sx, _, sz]) =>
        match mmOf sx, mmOf sz with
        | some x, some z => if 0 < x && 0 < z then some (x, z) else none
        | _, _ => none
      | some _ => none
    | _ => some k.bbox

structure Area where
  id : String
  writtenBy : Option Key := none
deriving DecidableEq, Repr, Inhabited

/-- A walkable surface (a rectangle in the model; a polygon on the wire). -/
structure Floor where
  area : String
  rect : Rect
  y : Int := 0
deriving DecidableEq, Repr, Inhabited

structure Zone where
  id : String
  area : String
  pos : Pos
  gate : Bool := false
  links : List String := []
  writtenBy : Option Key := none
deriving DecidableEq, Repr, Inhabited

/-- A placed element: a signed design (kind, params, asset, author, sig) [X-27] and its
placement (pos, yaw, area, zone), marked by whom it was placed (`placedBy`, the wire's `by`). -/
structure Element where
  id : String
  kind : String
  pos : Pos
  yaw : Int := 0
  params : J := .obj []
  asset : Option String := none
  area : String
  zone : Option String := none
  author : Key
  sig : Sig
  placedBy : Key
deriving Inhabited

/-- `plotinfo.definition`: what the author signed (purpose `element`): kind, parameters, asset
reference and author; not the placement or the state. -/
def Element.definitionJ (e : Element) : J :=
  .obj ([("kind", .str e.kind), ("params", e.params), ("author", .str e.author)] ++
    match e.asset with | some a => [("asset", .str a)] | none => [])

/-- `plotinfo.attributed` [X-27]. -/
def Element.attributed (cr : Crypto) (e : Element) : Bool := cr.verify e.author .element e.definitionJ e.sig

/-- `_Build._footprint`: the corners of the element's box (its kind's extent, halved) turned by
its yaw about its position, and the position itself — the points a grantee's placement,
move and re-parameterization are judged by. In millimetres. -/
def footprint (e : Element) (k : KindDef) : Option (List MPt) :=
  (k.extent e.params).map fun (sx, sz) =>
    let hx := sx / 2
    let hz := sz / 2
    let c := e.pos.xz.mm
    ([(-hx, -hz), (hx, -hz), (hx, hz), (-hx, hz)].map fun d =>
      let (tx, tz) := turn e.yaw d
      (c.1 + tx, c.2 + tz)) ++ [c]

/-- `Grant = {to, region, rights, plot, sig}` [X-28]. -/
structure Grant where
  to : Key
  region : Rect
  rights : List Right
  plot : Plot
  sig : Sig
deriving DecidableEq, Repr, Inhabited

/-- `plotinfo.grant_payload`: what the holder signs (purpose `grant`). -/
def Grant.payload (g : Grant) : J :=
  .obj [("to", .str g.to), ("region", rectJ g.region), ("rights", .arr (g.rights.map fun r => .str r.name)),
    ("plot", plotJ g.plot)]

/-- The plot information as the decisions read it. -/
structure Info where
  plot : Plot
  holder : Key
  spawn : Option String := none
  areas : List Area
  floors : List Floor
  zones : List Zone
  elements : List Element
  kinds : List KindDef := []
  assets : List String := []
  grants : List Grant := []
deriving Inhabited

/-- The standard kinds the model knows (their uses, instruments and boxes as `std/*.json` has them). -/
def stdKinds : List KindDef :=
  [ { id := "std/box@1", bboxParam := some "size" }, { id := "std/sign@1", bbox := (800, 150) },
    { id := "std/computer@1", uses := [{ id := "show", members := true }], bbox := (1400, 700) },
    { id := "std/stone_lantern@1", uses := [{ id := "light" }, { id := "douse" }], bbox := (3000, 3000) },
    { id := "std/keyboard_instrument@1", instrument := true, bbox := (1050, 500) } ]

def Info.zone? (i : Info) (id : String) : Option Zone := i.zones.find? (·.id == id)
def Info.element? (i : Info) (id : String) : Option Element := i.elements.find? (·.id == id)
def Info.kind? (i : Info) (id : String) : Option KindDef := (i.kinds ++ stdKinds).find? (·.id == id)
def Info.hasArea (i : Info) (id : String) : Bool := i.areas.any (·.id == id)

/-- `plotinfo.valid_grants`: the grants signed by the current holder for this plot; others are
ignored, and a change of holder drops them all [X-28]. -/
def Info.validGrants (cr : Crypto) (i : Info) : List Grant :=
  i.grants.filter fun g => g.plot == i.plot && cr.verify i.holder .grant g.payload g.sig

/-- `plotinfo.granted` over given grants: `key` holds `right` through a grant whose region holds
every point (in millimetres; any region when there are none). -/
def grantedIn (grants : List Grant) (key : Key) (right : Right) (pts : List MPt) : Bool :=
  grants.any fun g => g.to == key && g.rights.contains right && pts.all (inRectMm · g.region)

def Info.floorAt (i : Info) (p : Pt) : Option Floor :=
  if inColumn p then i.floors.find? (inRect p ·.rect) else none

def nodup (l : List String) : Bool := l.eraseDups.length == l.length

/-- The part of `plotinfo.validate` the model keeps: areas, floors and zones exist; zones stand
in the column on a floor of their area, with symmetric links to existing zones; the spawn is
a zone; elements stand in the column, in an existing area and zone, of a known kind; ids are
unique. (Sizes, schemas, kinds' scripts and assets are Python's.) -/
def Info.valid (i : Info) : Bool :=
  !i.areas.isEmpty && !i.floors.isEmpty && !i.zones.isEmpty &&
  nodup (i.areas.map (·.id)) && nodup (i.zones.map (·.id)) && nodup (i.elements.map (·.id)) &&
  nodup (i.kinds.map (·.id)) &&
  i.floors.all (fun f => i.hasArea f.area) &&
  i.zones.all (fun z => inColumn z.pos.xz && i.hasArea z.area &&
    i.floors.any (fun f => f.area == z.area && inRect z.pos.xz f.rect) &&
    !z.links.contains z.id &&
    z.links.all (fun l => match i.zone? l with | some o => o.links.contains z.id | none => false)) &&
  (match i.spawn with | some s => (i.zone? s).isSome | none => true) &&
  i.elements.all (fun e => inColumn e.pos.xz && i.hasArea e.area &&
    (match e.zone with | some z => (i.zone? z).isSome | none => true) && (i.kind? e.kind).isSome)

/-! ## Sessions, presences and the world of one plot -/

/-- An authenticated session: its key and the certificate it showed (verified when it opened). -/
structure Session where
  key : Key
  cert : Option Cert := none
deriving Repr, Inhabited

/-- Someone in the plot (`protocol.Presence`): a window has no place. -/
structure Presence where
  key : Key
  cert : Option Cert := none
  window : Bool := false
  zone : Option String := none
  pos : Option Pos := none
  area : Option String := none
deriving Repr, Inhabited

/-- One served plot as its server sees it. -/
structure World where
  info : Info
  bans : List Key := []
  presences : List Presence := []
  /-- the admitted sessions (`_by_key`): what `certOf` looks through -/
  sessions : List Session := []
  facts : Facts
  /-- the clock, in seconds -/
  now : Nat
  /-- the replay memory: (key, nonce) of the signed actions seen -/
  seen : List (Key × String) := []
  /-- `suspended` / `denylisted`: the plot is closed, only the prober reads it -/
  closed : Option Err := none
deriving Inhabited

def World.presence? (w : World) (k : Key) : Option Presence := w.presences.find? (·.key == k)

def World.setPresence (w : World) (p : Presence) : World :=
  { w with presences := p :: w.presences.filter (·.key != p.key) }

def World.removePresence (w : World) (k : Key) : World :=
  { w with presences := w.presences.filter (·.key != k) }

/-- `_agent_of`: the operator of `k` if it is an agent — certified in the registry, or by the
certificate the session showed (while its times hold). -/
def World.agentOf (w : World) (k : Key) (cert : Option Cert) : Option Key :=
  match w.facts.agentOperator k w.now with
  | some op => some op
  | none => match cert with
    | some c => if c.inForce w.now then some c.operator else none
    | none => none

def World.grants (cr : Crypto) (w : World) : List Grant := w.info.validGrants cr

/-- `_cert_of`: a certificate that any session of `k` showed (the first, in session order). -/
def World.certOf (w : World) (k : Key) : Option Cert :=
  (w.sessions.find? fun s => s.key == k && s.cert.isSome).bind (·.cert)

/-- The certificate a session's role is judged by: the one it showed, else one another session
of its key showed. -/
def World.certFor (w : World) (s : Session) : Option Cert :=
  match s.cert with
  | some c => some c
  | none => w.certOf s.key

/-- `_role`: holder | agent (of the holder) | grantee | visitor. A session that showed no
certificate is judged by a certificate another session of its key showed (`certFor`). -/
def World.role (cr : Crypto) (w : World) (s : Session) : Role :=
  if s.key == w.info.holder then .holder
  else if w.agentOf s.key (w.certFor s) == some w.info.holder then .agent
  else if (w.grants cr).any (·.to == s.key) then .grantee
  else .visitor

/-- `_may_window` [X-8]: the holder, and the holder's operator when the holder is an agent. -/
def World.mayWindow (w : World) (k : Key) : Bool :=
  k == w.info.holder || w.facts.agentOperator w.info.holder w.now == some k

/-- `_holder_side`: the holder, its agents and its operator. -/
def World.holderSide (w : World) (s : Session) : Bool :=
  s.key == w.info.holder || w.agentOf s.key s.cert == some w.info.holder ||
    w.facts.agentOperator w.info.holder w.now == some s.key

def World.keyBlock (w : World) (k : Key) (cert : Option Cert) : Option Err := w.facts.keyBlock w.now k cert

/-- `_enforce_keys`: after the facts changed, the presences and sessions of keys that are now
blocked are dropped (Python also closes their connections). -/
def World.enforceKeys (w : World) : World :=
  { w with presences := w.presences.filter fun p => (w.keyBlock p.key p.cert).isNone,
           sessions := w.sessions.filter fun s => (w.keyBlock s.key s.cert).isNone }

/-- `_admit` (without the syntax, the world, the endpoint and the capacity): the certificate
shown must verify for this key now, and the key must not be blocked. -/
def admit (cr : Crypto) (f : Facts) (s : Session) (now : Nat) : Option Err :=
  match s.cert with
  | some c => if !c.valid cr s.key now then some .badAuth else f.keyBlock now s.key s.cert
  | none => f.keyBlock now s.key none

/-- `_close_enough` [X-26]: an agent stands on the element's zone (or within reach of an
element without one); a person within reach; a window never. -/
def closeEnough (w : World) (s : Session) (p : Presence) (el : Element) : Bool :=
  if p.window then false
  else match p.pos with
    | none => false
    | some q =>
      if (w.agentOf s.key s.cert).isSome && el.zone.isSome then p.zone == el.zone
      else dist2 q.xz el.pos.xz ≤ reachM * reachM

/-- The zones reachable along links from `seen`, one more step. -/
def expand (zones : List Zone) (seen : List String) : List String :=
  seen.foldl (fun acc z =>
    match zones.find? (·.id == z) with
    | some zn => zn.links.foldl (fun acc l =>
        if acc.contains l || (zones.find? (·.id == l)).isNone then acc else acc ++ [l]) acc
    | none => acc) seen

def closure (zones : List Zone) : Nat → List String → List String
  | 0, seen => seen
  | n + 1, seen => closure zones n (expand zones seen)

/-- `_reachable` [X-15]: along links from `start` to `goal`, through existing zones. -/
def reachable (zones : List Zone) (start : Option String) (goal : String) : Bool :=
  match start with
  | none => false
  | some s => if (zones.find? (·.id == s)).isNone then false else (closure zones zones.length [s]).contains goal

/-! ## Actions [X-20] -/

/-- The build operations (design M7 §6.4). `area`, `floor` and `zone` each come as a `set`
and a `remove`; `asset` (an upload) is not modelled. -/
inductive Op where
  | place (el : Element)
  | moveEl (id : String) (pos : Pos) (yaw : Int)
  | params (id : String) (kind : String) (params : J) (author : Key) (sig : Sig)
  | remove (id : String)
  | kind (k : KindDef)
  | enable (kind : String)
  | area (a : Area)
  | removeArea (id : String)
  | floor (f : Floor)
  | removeFloor (i : Nat)
  | zone (z : Zone)
  | removeZone (id : String)
  | unasset (pkg : String)
  | grant (g : Grant)
  | revoke (to : Key)
  | ban (k : Key)
  | unban (k : Key)
deriving Inhabited

/-- The wire name (`op`). -/
def Op.name : Op → String
  | .place _ => "place" | .moveEl .. => "move" | .params .. => "params" | .remove _ => "remove"
  | .kind _ => "kind" | .enable _ => "enable" | .area _ => "area" | .removeArea _ => "area"
  | .floor _ => "floor" | .removeFloor _ => "floor" | .zone _ => "zone" | .removeZone _ => "zone"
  | .unasset _ => "unasset" | .grant _ => "grant" | .revoke _ => "revoke" | .ban _ => "ban" | .unban _ => "unban"

def Op.holderOnly (op : Op) : Bool := holderOnlyOps.contains op.name

/-- What a participant asks of a plot. `enter`, `leave`, `say`, `use`, `play` and `build` are
signed; `move` and `emote` (like `look` and `status`) travel over the session. -/
inductive Act where
  | enter (atZone : Option String) (window : Bool)
  | leave
  | move (zone : Option String) (pos : Option Pos)
  | emote (expression : Option String) (gesture : Option String)
  | say (text : String) (durationMs : Nat)
  | use (element : String) (use : String) (args : J)
  | play (element : String)
  | build (ops : List Op)
deriving Inhabited

def Act.typeName : Act → String
  | .enter .. => "enter" | .leave => "leave" | .move .. => "move" | .emote .. => "emote" | .say .. => "say"
  | .use .. => "use" | .play _ => "play" | .build _ => "build"

/-- Content-bearing actions are signed [X-20]. -/
def Act.signed : Act → Bool
  | .move .. => false | .emote .. => false | _ => true

/-- An action as the protocol carries it: the fields of its type, the plot, the actor's key, a
time (ms), a nonce and the signature (ignored for the session-authenticated types). -/
structure Action where
  act : Act
  plot : Plot
  key : Key
  ts : Nat
  nonce : String
  sig : Sig := ""
deriving Inhabited

/-- The part of `protocol.check_action` the model keeps (field bounds). -/
def Act.wellFormed : Act → Bool
  | .say text d => 0 < text.length && text.length ≤ maxText && minDurationMs ≤ d && d ≤ maxDurationMs text
  | .build ops => 0 < ops.length && ops.length ≤ maxOps
  | _ => true

def optStrJ : Option String → J
  | some s => .str s
  | none => .null

def Area.toJ (a : Area) : J :=
  .obj ([("id", .str a.id), ("label", .str a.id)] ++ match a.writtenBy with | some k => [("by", .str k)] | none => [])

def Floor.toJ (f : Floor) : J :=
  .obj [("area", .str f.area), ("y", .int f.y),
    ("polygon", .arr (f.rect.corners.map fun (x, z) => .arr [.int x, .int z]))]

def Zone.toJ (z : Zone) : J :=
  .obj ([("id", .str z.id), ("area", .str z.area), ("label", .str z.id), ("pos", posJ z.pos),
    ("links", .arr (z.links.map J.str))] ++
    (if z.gate then [("gate", .str "west")] else []) ++
    (match z.writtenBy with | some k => [("by", .str k)] | none => []))

def Element.toJ (e : Element) : J :=
  .obj ([("id", .str e.id), ("kind", .str e.kind), ("pos", posJ e.pos), ("yaw", .int e.yaw), ("params", e.params),
    ("area", .str e.area), ("author", .str e.author), ("sig", .str e.sig), ("by", .str e.placedBy)] ++
    (match e.zone with | some z => [("zone", .str z)] | none => []) ++
    (match e.asset with | some a => [("asset", .str a)] | none => []))

def KindDef.toJ (k : KindDef) : J :=
  .obj ([("id", .str k.id), ("instrument", .bool k.instrument), ("sig", .str k.sig),
    ("uses", .arr (k.uses.map fun u =>
      .obj [("id", .str u.id), ("who", .str (if u.members then "members" else "anyone"))]))]
    ++ match k.author with | some a => [("author", .str a)] | none => [])

def Grant.toJ (g : Grant) : J :=
  .obj [("to", .str g.to), ("region", rectJ g.region), ("rights", .arr (g.rights.map fun r => .str r.name)),
    ("plot", plotJ g.plot), ("sig", .str g.sig)]

def Op.toJ (op : Op) : J :=
  .obj (("op", .str op.name) :: match op with
    | .place el => [("element", el.toJ)]
    | .moveEl id pos yaw => [("element", .str id), ("pos", posJ pos), ("yaw", .int yaw)]
    | .params id kid ps au sg =>
      [("element", .str id), ("definition", .obj [("kind", .str kid), ("params", ps), ("author", .str au),
        ("sig", .str sg)])]
    | .remove id => [("element", .str id)]
    | .kind k => [("kind", k.toJ)]
    | .enable k => [("kind", .str k)]
    | .area a => [("set", a.toJ)]
    | .removeArea id => [("remove", .str id)]
    | .floor f => [("set", f.toJ)]
    | .removeFloor i => [("remove", .int i)]
    | .zone z => [("set", z.toJ)]
    | .removeZone id => [("remove", .str id)]
    | .unasset p => [("package", .str p)]
    | .grant g => [("grant", g.toJ)]
    | .revoke to => [("to", .str to)]
    | .ban k => [("key", .str k)]
    | .unban k => [("key", .str k)])

def Act.fields : Act → List (String × J)
  | .enter atZone window => [("at", optStrJ atZone), ("window", .bool window)]
  | .leave => []
  | .move zone pos => [("zone", optStrJ zone), ("pos", match pos with | some p => posJ p | none => .null)]
  | .emote e g => [("expression", optStrJ e), ("gesture", optStrJ g)]
  | .say text d => [("text", .str text), ("duration_ms", .int d)]
  | .use el u args => [("element", .str el), ("use", .str u), ("args", args)]
  | .play el => [("element", .str el), ("notes", .str "C4 D4 E4"), ("bpm", .int 120), ("title", .str "a tune")]
  | .build ops => [("ops", .arr (ops.map Op.toJ))]

/-- What the signature of an action covers (`sign_action`): the action without `sig`. -/
def Action.unsignedJ (a : Action) : J :=
  .obj ([("type", .str a.act.typeName), ("plot", plotJ a.plot), ("key", .str a.key), ("ts", .int a.ts),
    ("nonce", .str a.nonce)] ++ a.act.fields)

def Action.toJ (a : Action) : J :=
  match a.unsignedJ with
  | .obj kvs => .obj (kvs ++ [("sig", .str a.sig)])
  | j => j

/-- `protocol.fresh`: |ts − now| ≤ 300 s. -/
def fresh (a : Action) (now : Nat) : Bool :=
  (if a.ts ≥ now * 1000 then a.ts - now * 1000 else now * 1000 - a.ts) ≤ tsWindowS * 1000

/-- `_signed` [X-20]: a signed action is acted on only if it is well formed, signed by its key,
by the session's key, for this plot (served and open), fresh, from a key that is not blocked,
and not seen before. -/
def signedChecks (cr : Crypto) (w : World) (s : Session) (a : Action) : Option Err :=
  if !a.act.wellFormed then some .badAction
  else if !cr.verify a.key .action a.unsignedJ a.sig then some .badSignature
  else if a.key != s.key then some .badAction
  else if a.plot != w.info.plot then some .notServed
  else match w.closed with
    | some c => some c
    | none =>
      if !fresh a w.now then some .badAction
      else match w.keyBlock s.key s.cert with
        | some e => some e
        | none => if w.seen.contains (a.key, a.nonce) then some .replayed else none

/-- The replay memory remembers an action once the signed checks passed, whatever the act then does. -/
def World.remember (w : World) (a : Action) : World := { w with seen := (a.key, a.nonce) :: w.seen }

/-- `_open`: the plot a session-authenticated request names must be this one, and open. -/
def openPlot (w : World) (a : Action) : Except Err Unit :=
  if a.plot != w.info.plot then .error .notServed
  else match w.closed with
    | some c => .error c
    | none => .ok ()

def present (w : World) (s : Session) : Except Err Presence :=
  match w.presence? s.key with
  | some p => .ok p
  | none => .error .notPresent

/-! ## The acts -/

/-- The presence of a session that came in: a window has no place; else the zone's. -/
def Presence.of (s : Session) (window : Bool) (zone : Option Zone) : Presence :=
  { key := s.key, cert := s.cert, window := window, zone := zone.map (·.id), pos := zone.map (·.pos),
    area := zone.map (·.area) }

/-- Where one comes in [X-19]: a window nowhere; at the zone asked for (a visitor only at a gate
or the spawn); else at the spawn, or the first zone. -/
def spot (w : World) (role : Role) (atZone : Option String) (window : Bool) : Except Err (Option Zone) :=
  if window then .ok none
  else match atZone with
    | some z =>
      match w.info.zone? z with
      | none => .error .unknownZone
      | some zn =>
        if role == .visitor && !zn.gate && some z != w.info.spawn then .error .notPermitted else .ok (some zn)
    | none => .ok (match w.info.spawn.bind w.info.zone? with | some zn => some zn | none => w.info.zones.head?)

/-- The presences that count against the plot's capacity: not the holder, its agents or the prober. -/
def World.others (cr : Crypto) (w : World) : List Presence :=
  w.presences.filter fun p =>
    let r := w.role cr { key := p.key, cert := p.cert }
    r != .holder && r != .agent && p.key != w.facts.prober

/-- Who does not count against the capacity: the holder, its agents and the prober. -/
def World.exempt (cr : Crypto) (w : World) (s : Session) : Bool :=
  w.role cr s == .holder || w.role cr s == .agent || s.key == w.facts.prober

/-- `_rq_enter` [X-18], [X-19], [X-8]: bans, the window, the capacity, the zone. -/
def enter (cr : Crypto) (w : World) (s : Session) (atZone : Option String) (window : Bool) : Except Err World :=
  if w.bans.contains s.key then .error .banned
  else if window && !w.mayWindow s.key then .error .notPermitted
  else if !w.exempt cr s && (w.presence? s.key).isNone && (w.others cr).length ≥ maxPresences then .error .capacity
  else match spot w (w.role cr s) atZone window with
    | .error e => .error e
    | .ok zone => .ok (w.setPresence (Presence.of s window zone))

/-- `_rq_move` [X-15]: agents (anyone's) move from zone to zone along links; people to any zone
or to any position on a floor; a window does not move. -/
def move (w : World) (s : Session) (zone : Option String) (pos : Option Pos) : Except Err World := do
  let p ← present w s
  if p.window then throw .notPermitted
  let agent := (w.agentOf s.key s.cert).isSome
  match zone, pos with
  | some zid, _ =>
    match w.info.zone? zid with
    | none => throw .unknownZone
    | some zn =>
      if agent && some zid != p.zone && !reachable w.info.zones p.zone zid then throw .unreachableZone
      pure (w.setPresence { p with zone := some zid, pos := some zn.pos, area := some zn.area })
  | none, some q =>
    if agent then throw .notPermitted
    match w.info.floorAt q.xz with
    | none => throw .notOnFloor
    | some f => pure (w.setPresence { p with zone := none, pos := some (q.1, f.y, q.2.2), area := some f.area })
  | none, none => throw .badRequest

/-- `_rq_emote`. -/
def emote (w : World) (s : Session) (expression gesture : Option String) : Except Err World := do
  let _ ← present w s
  if expression.any (fun e => !expressions.contains e) then throw .badRequest
  if gesture.any (fun g => !gestures.contains g) then throw .badRequest
  if expression.isNone && gesture.isNone then throw .badRequest
  pure w

/-- `_act_say` [X-21]: a visitor's line holds the floor for at most 60 s. (The floor's timing
is not modelled.) -/
def say (cr : Crypto) (w : World) (s : Session) (durationMs : Nat) : Except Err World := do
  let _ ← present w s
  if durationMs > maxVisitorLineMs && !w.holderSide s && w.role cr s == .visitor then throw .badAction
  pure w

/-- `_use_checks` [X-26], [X-22]. (The script's run and the args schema are not modelled.) -/
def use (cr : Crypto) (w : World) (s : Session) (eid uid : String) : Except Err World :=
  match present w s with
  | .error e => .error e
  | .ok p =>
    if p.window then .error .notPermitted
    else match w.info.element? eid with
      | none => .error .unknownElement
      | some el =>
        match w.info.kind? el.kind with
        | none => .error .unknownElement
        | some k =>
          match k.uses.find? (·.id == uid) with
          | none => .error .unknownUse
          | some u =>
            if u.members && w.role cr s == .visitor then .error .notPermitted
            else if !closeEnough w s p el then .error .tooFar
            else match w.keyBlock s.key s.cert with
              | some e => .error e
              | none => .ok w

/-- `_act_play` [W-8]. (The notation is not modelled.) -/
def play (w : World) (s : Session) (eid : String) : Except Err World := do
  let p ← present w s
  if p.window then throw .notPermitted
  let some el := w.info.element? eid | throw .unknownElement
  let some k := w.info.kind? el.kind | throw .unknownElement
  if !k.instrument then throw .badArgs
  if !closeEnough w s p el then throw .tooFar
  pure w

/-! ## Building (`_Build`) [X-28] -/

/-- What a build is judged by, fixed when it starts: the builder, its role, the valid grants
as they stood, the holder and the plot. -/
structure Ctx where
  key : Key
  role : Role
  grants : List Grant
  holder : Key
  plot : Plot
deriving Repr, Inhabited

/-- The copy of the information a build works on, and the bans. -/
structure Draft where
  info : Info
  bans : List Key
deriving Inhabited

def Ctx.member (c : Ctx) : Bool := c.role == .holder || c.role == .agent

/-- `_Build._granted`: members always; a grantee through a grant holding every point. -/
def Ctx.granted (c : Ctx) (pts : List MPt) (right : Right := .build) : Bool :=
  c.member || grantedIn c.grants c.key right pts

/-- `_Build._footprint`: an element's footprint, by the draft's kinds (`invalid_plot` when the kind
is unknown or its box cannot be computed). -/
def Draft.footprintOf (d : Draft) (el : Element) : Except Err (List MPt) :=
  match d.info.kind? el.kind with
  | none => .error .invalidPlot
  | some k => match Plot.footprint el k with
    | none => .error .invalidPlot
    | some pts => .ok pts

/-- `_Build._own`: a grantee changes only the elements it placed, whose footprint lies inside its
region. -/
def Ctx.own (c : Ctx) (d : Draft) (el : Element) : Except Err Unit :=
  if c.member then .ok ()
  else if el.placedBy != c.key then .error .notPermitted
  else do
    let pts ← d.footprintOf el
    if !c.granted pts then throw .notPermitted

/-- A grantee's placement: the footprint must lie inside its region. -/
def Ctx.inRegion (c : Ctx) (d : Draft) (el : Element) : Except Err Unit :=
  if c.member then .ok ()
  else do
    let pts ← d.footprintOf el
    if !c.granted pts then throw .notPermitted

/-- `_signed_by`: an area or zone anyone but the holder writes is marked `by` them [X-28], [X-42]. -/
def Ctx.byOf (c : Ctx) : Option Key := if c.key == c.holder then none else some c.key

def Draft.setElement (d : Draft) (el : Element) : Draft :=
  { d with info := { d.info with elements := d.info.elements.map fun e => if e.id == el.id then el else e } }

def sortStrs (l : List String) : List String := l.mergeSort (fun a b => decide (a ≤ b))

/-- `_link_back`: links stay symmetric; the server adds (sorted, as Python's `sorted`) and
removes the reverse links. -/
def linkBack (zones : List Zone) (zid : String) (old new : List String) : List Zone :=
  zones.map fun o =>
    if new.contains o.id && !o.links.contains zid then { o with links := sortStrs (o.links ++ [zid]) }
    else if old.contains o.id && !new.contains o.id then { o with links := o.links.filter (· != zid) }
    else o

/-- The checks before every operation: holder-only operations, and the `build` right for
everything but `kind` (members have it). -/
def opGate (c : Ctx) (op : Op) : Except Err Unit :=
  if op.holderOnly && c.role != .holder then .error .notPermitted
  else if op.name != "kind" && !c.granted [] then .error .notPermitted
  else .ok ()

/-- The operations that need no draft logic beyond a check: `enable`, `grant`, `revoke`, `ban`, `unban`. -/
def applySimple (cr : Crypto) (c : Ctx) (d : Draft) : Op → Except Err Draft
  | .enable _ => .ok d
  | .grant g =>
    if !(g.plot == c.plot && cr.verify c.holder .grant g.payload g.sig) then .error .invalidPlot
    else .ok { d with info := { d.info with grants := if d.info.grants.contains g then d.info.grants
      else d.info.grants ++ [g] } }
  | .revoke to => .ok { d with info := { d.info with grants := d.info.grants.filter (·.to != to) } }
  | .ban k =>
    if k == c.holder then .error .invalidPlot
    else .ok { d with bans := if d.bans.contains k then d.bans else d.bans ++ [k] }
  | .unban k => .ok { d with bans := d.bans.filter (· != k) }
  | _ => .error .internal

/-- `_Build.apply` after `opGate`: one operation on the draft, with the permission rules of [X-28]
(design M7 §6.4): holder-only operations; the build right for everything but `kind`; a grantee
places, moves, re-parameterizes and removes only its own elements inside its region, adds (but
does not change or remove) areas, edits floors and zones inside its region, and with the
`script` right deploys the kinds it authored. A `grant` must be the holder's for this plot. -/
def applyDraft (cr : Crypto) (c : Ctx) (d : Draft) (op : Op) : Except Err Draft := do
  match op with
  | .place el =>
    if (d.info.element? el.id).isSome then throw .invalidPlot
    if (d.info.kind? el.kind).isNone then throw .invalidPlot
    let el := { el with placedBy := c.key }
    c.inRegion d el
    pure { d with info := { d.info with elements := d.info.elements ++ [el] } }
  | .moveEl id pos yaw =>
    let some el := d.info.element? id | throw .unknownElement
    c.own d el
    let el := { el with pos := pos, yaw := yaw }
    c.inRegion d el
    pure (d.setElement el)
  | .params id kid ps au sg =>
    let some el := d.info.element? id | throw .unknownElement
    c.own d el
    let el := { el with kind := kid, params := ps, author := au, sig := sg, asset := none }
    c.inRegion d el
    pure (d.setElement el)
  | .remove id =>
    let some el := d.info.element? id | throw .unknownElement
    c.own d el
    pure { d with info := { d.info with elements := d.info.elements.filter (·.id != id) } }
  | .kind k =>
    if !k.id.startsWith "plot/" then throw .invalidPlot
    let existing := d.info.kinds.find? (·.id == k.id)
    if !c.member then
      if !c.granted [] .script then throw .notPermitted
      if k.author != some c.key || (match existing with | some e => e.author != some c.key | none => false) then
        throw .notPermitted
    let kinds := if existing.isSome then d.info.kinds.map (fun e => if e.id == k.id then k else e)
      else d.info.kinds ++ [k]
    pure { d with info := { d.info with kinds := kinds } }
  | .area a =>
    let a := { a with writtenBy := c.byOf }
    if d.info.hasArea a.id then
      if !c.member then throw .notPermitted
      pure { d with info := { d.info with areas := d.info.areas.map fun x => if x.id == a.id then a else x } }
    else pure { d with info := { d.info with areas := d.info.areas ++ [a] } }
  | .removeArea id =>
    if !c.member then throw .notPermitted
    if !d.info.hasArea id then throw .invalidPlot
    pure { d with info := { d.info with areas := d.info.areas.filter (·.id != id) } }
  | .floor f =>
    if !c.granted (f.rect.corners.map Pt.mm) then throw .notPermitted
    pure { d with info := { d.info with floors := d.info.floors ++ [f] } }
  | .removeFloor i =>
    let some f := d.info.floors[i]? | throw .invalidPlot
    if !c.granted (f.rect.corners.map Pt.mm) then throw .notPermitted
    pure { d with info := { d.info with floors := d.info.floors.eraseIdx i } }
  | .zone z =>
    let z := { z with writtenBy := c.byOf }
    let existing := d.info.zone? z.id
    if !c.granted [z.pos.xz.mm] || existing.any (fun e => !c.granted [e.pos.xz.mm]) then throw .notPermitted
    let old := (existing.map (·.links)).getD []
    let zones := if existing.isSome then d.info.zones.map (fun e => if e.id == z.id then z else e)
      else d.info.zones ++ [z]
    pure { d with info := { d.info with zones := linkBack zones z.id old z.links } }
  | .removeZone id =>
    let some e := d.info.zone? id | throw .invalidPlot
    if !c.granted [e.pos.xz.mm] then throw .notPermitted
    pure { d with info := { d.info with zones := linkBack (d.info.zones.filter (·.id != id)) id e.links [] } }
  | .unasset pkg =>
    if !c.member then throw .notPermitted
    if !d.info.assets.contains pkg then throw .invalidPlot
    pure { d with info := { d.info with assets := d.info.assets.filter (· != pkg) } }
  | op => applySimple cr c d op

/-- `_Build.apply`: the gate, then the operation. -/
def applyOp (cr : Crypto) (c : Ctx) (d : Draft) (op : Op) : Except Err Draft :=
  match opGate c op with
  | .error e => .error e
  | .ok () => applyDraft cr c d op

def applyOps (cr : Crypto) (c : Ctx) (d : Draft) : List Op → Except Err Draft
  | [] => .ok d
  | op :: rest => match applyOp cr c d op with
    | .ok d' => applyOps cr c d' rest
    | .error e => .error e

/-- `_builder`: the role a build is judged by; visitors do not build [X-28]. -/
def builder (cr : Crypto) (w : World) (s : Session) : Except Err Role :=
  match w.closed with
  | some c => .error c
  | none =>
    match w.keyBlock s.key s.cert with
    | some e => .error e
    | none => if w.role cr s == .visitor then .error .notPermitted else .ok (w.role cr s)

/-- `_act_build`: the operations in order on a copy, the whole validated, then committed; newly
banned keys are ejected at once. -/
def World.ctx (cr : Crypto) (w : World) (s : Session) (role : Role) : Ctx :=
  { key := s.key, role := role, grants := w.grants cr, holder := w.info.holder, plot := w.info.plot }

def World.commit (w : World) (d : Draft) : World :=
  { w with info := d.info, bans := d.bans, presences := w.presences.filter fun p => !d.bans.contains p.key }

def build (cr : Crypto) (w : World) (s : Session) (ops : List Op) : Except Err World :=
  match builder cr w s with
  | .error e => .error e
  | .ok role =>
    match applyOps cr (w.ctx cr s role) { info := w.info, bans := w.bans } ops with
    | .error e => .error e
    | .ok d => if !d.info.valid then .error .invalidPlot else .ok (w.commit d)

/-! ## The decision -/

/-- The act, after the signed checks (for the signed types) or `_open` (for the others). -/
def perform (cr : Crypto) (w : World) (s : Session) (a : Action) : Except Err World :=
  match a.act with
  | .enter atZone window => enter cr w s atZone window
  | .leave => do let _ ← present w s; pure (w.removePresence s.key)
  | .move zone pos => do openPlot w a; move w s zone pos
  | .emote e g => do openPlot w a; emote w s e g
  | .say _ d => say cr w s d
  | .use el u _ => use cr w s el u
  | .play el => play w s el
  | .build ops => build cr w s ops

/-- **The plot server's decision**: the error it answers, or the world after the action. -/
def run (cr : Crypto) (w : World) (s : Session) (a : Action) : Except Err World :=
  if a.act.signed then
    match signedChecks cr w s a with
    | some e => .error e
    | none => perform cr (w.remember a) s a
  else perform cr w s a

def decide (cr : Crypto) (w : World) (s : Session) (a : Action) : Option Err :=
  match run cr w s a with
  | .ok _ => none
  | .error e => some e

/-- The permission judgment: is the action acted on? -/
def may (cr : Crypto) (w : World) (s : Session) (a : Action) : Bool := (decide cr w s a).isNone

/-- The world after an attempt: changed by an accepted action; a refused signed action that
passed the signed checks is still remembered (replay memory). -/
def step (cr : Crypto) (w : World) (s : Session) (a : Action) : World :=
  match run cr w s a with
  | .ok w' => w'
  | .error _ => if a.act.signed && (signedChecks cr w s a).isNone then w.remember a else w

/-- The real checks, over the abstract `verify`. -/
noncomputable def realCrypto : Crypto := ⟨Canon.check⟩

/-! ## Theorems -/

section Lemmas

theorem may_run {cr : Crypto} {w : World} {s : Session} {a : Action} (hm : may cr w s a = true) :
    ∃ w', run cr w s a = .ok w' := by
  unfold may decide at hm
  split at hm
  · exact ⟨_, ‹_›⟩
  · simp at hm

theorem run_ok_signed {cr : Crypto} {w w' : World} {s : Session} {a : Action} (h : run cr w s a = .ok w')
    (hs : a.act.signed = true) :
    signedChecks cr w s a = none ∧ perform cr (w.remember a) s a = .ok w' := by
  unfold run at h
  rw [hs] at h
  simp only [ite_true] at h
  split at h
  · cases h
  · exact ⟨‹_›, h⟩

theorem signedChecks_none {cr : Crypto} {w : World} {s : Session} {a : Action} (h : signedChecks cr w s a = none) :
    cr.verify a.key .action a.unsignedJ a.sig = true ∧ a.key = s.key := by
  unfold signedChecks at h
  repeat (split at h <;> simp_all)

/-- The signed checks passed: the action is for this open plot and its (key, nonce) is new. -/
theorem signedChecks_none_plot {cr : Crypto} {w : World} {s : Session} {a : Action}
    (h : signedChecks cr w s a = none) :
    a.plot = w.info.plot ∧ w.closed = none ∧ (a.key, a.nonce) ∉ w.seen := by
  unfold signedChecks at h
  repeat (split at h <;> simp_all)

theorem bind_ok_left {α β : Type} {x : Except Err α} {f : α → Except Err β} {b : β}
    (h : (x >>= f) = .ok b) : ∃ a, x = .ok a := by
  cases x with
  | error e => simp [Bind.bind, Except.bind] at h
  | ok a => exact ⟨a, rfl⟩

theorem openPlot_ok {w : World} {a : Action} {u : Unit} (h : openPlot w a = .ok u) : a.plot = w.info.plot := by
  unfold openPlot at h
  split at h
  · cases h
  · split at h
    · cases h
    · rename_i hp _ _
      simpa using hp

/-- The replay memory is all `remember` touches: the roles are the same. -/
theorem remember_role (cr : Crypto) (w : World) (a : Action) (s : Session) :
    (w.remember a).role cr s = w.role cr s := rfl

/-- No act touches the replay memory. -/
theorem enter_seen {cr : Crypto} {w w' : World} {s : Session} {z : Option String} {win : Bool}
    (h : enter cr w s z win = .ok w') : w'.seen = w.seen := by
  unfold enter at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem move_seen {w w' : World} {s : Session} {z : Option String} {q : Option Pos}
    (h : move w s z q = .ok w') : w'.seen = w.seen := by
  unfold move at h
  simp only [bind, Except.bind, throw, throwThe, MonadExceptOf.throw, pure, Except.pure] at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem emote_seen {w w' : World} {s : Session} {e g : Option String} (h : emote w s e g = .ok w') :
    w'.seen = w.seen := by
  unfold emote at h
  simp only [bind, Except.bind, throw, throwThe, MonadExceptOf.throw, pure, Except.pure] at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem say_seen {cr : Crypto} {w w' : World} {s : Session} {d : Nat} (h : say cr w s d = .ok w') :
    w'.seen = w.seen := by
  unfold say at h
  simp only [bind, Except.bind, throw, throwThe, MonadExceptOf.throw, pure, Except.pure] at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem use_seen {cr : Crypto} {w w' : World} {s : Session} {eid uid : String} (h : use cr w s eid uid = .ok w') :
    w'.seen = w.seen := by
  unfold use at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem play_seen {w w' : World} {s : Session} {eid : String} (h : play w s eid = .ok w') : w'.seen = w.seen := by
  unfold play at h
  simp only [bind, Except.bind, throw, throwThe, MonadExceptOf.throw, pure, Except.pure] at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem build_seen {cr : Crypto} {w w' : World} {s : Session} {ops : List Op} (h : build cr w s ops = .ok w') :
    w'.seen = w.seen := by
  unfold build at h
  repeat' split at h
  all_goals (cases h <;> rfl)

theorem perform_seen {cr : Crypto} {w w' : World} {s : Session} {a : Action} (h : perform cr w s a = .ok w') :
    w'.seen = w.seen := by
  unfold perform at h
  cases ha : a.act <;> simp only [ha] at h
  · exact enter_seen h
  · simp only [bind, Except.bind, pure, Except.pure] at h
    split at h
    · cases h
    · cases h; rfl
  · obtain ⟨u, hu⟩ := bind_ok_left h
    rw [hu] at h
    simp only [bind, Except.bind] at h
    exact move_seen h
  · obtain ⟨u, hu⟩ := bind_ok_left h
    rw [hu] at h
    simp only [bind, Except.bind] at h
    exact emote_seen h
  · exact say_seen h
  · exact use_seen h
  · exact play_seen h
  · exact build_seen h

/-- After an accepted signed action the server remembers its (key, nonce). -/
theorem step_seen {cr : Crypto} {w : World} {s : Session} {a : Action} (hs : a.act.signed = true)
    (hm : may cr w s a = true) : (a.key, a.nonce) ∈ (step cr w s a).seen := by
  obtain ⟨w', hr⟩ := may_run hm
  obtain ⟨_, hp⟩ := run_ok_signed hr hs
  have hseen : w'.seen = (w.remember a).seen := perform_seen hp
  unfold step
  rw [hr]
  simp only [hseen, World.remember]
  exact List.mem_cons_self

theorem role_holder {cr : Crypto} {w : World} {s : Session} (h : w.role cr s = .holder) : s.key = w.info.holder := by
  unfold World.role at h
  split at h
  · simp_all
  · split at h
    · cases h
    · split at h <;> cases h

theorem grantee_has_grant {cr : Crypto} {w : World} {s : Session} (h : w.role cr s = .grantee) :
    ∃ g ∈ w.info.validGrants cr, g.to = s.key := by
  unfold World.role at h
  split at h
  · cases h
  · split at h
    · cases h
    · split at h
      · rename_i hany
        have ⟨g, hg, hto⟩ := List.any_eq_true.mp hany
        exact ⟨g, hg, by simpa using hto⟩
      · cases h

theorem builder_ok {cr : Crypto} {w : World} {s : Session} {role : Role} (h : builder cr w s = .ok role) :
    role = w.role cr s ∧ w.role cr s ≠ .visitor := by
  unfold builder at h
  split at h
  · cases h
  · split at h
    · cases h
    · split at h
      · cases h
      · rename_i hv
        cases h
        exact ⟨rfl, by simpa using hv⟩

theorem build_ok {cr : Crypto} {w w' : World} {s : Session} {ops : List Op} (h : build cr w s ops = .ok w') :
    ∃ role, builder cr w s = .ok role ∧
      ∃ d, applyOps cr (w.ctx cr s role) { info := w.info, bans := w.bans } ops = .ok d := by
  unfold build at h
  split at h
  · cases h
  · split at h
    · cases h
    · exact ⟨_, ‹_›, _, ‹_›⟩

theorem applyOps_mem {cr : Crypto} {c : Ctx} {d d' : Draft} {ops : List Op} (h : applyOps cr c d ops = .ok d')
    {op : Op} (hop : op ∈ ops) :
    ∃ d₀ d₁, applyOp cr c d₀ op = .ok d₁ := by
  induction ops generalizing d with
  | nil => simp at hop
  | cons o rest ih =>
    unfold applyOps at h
    split at h
    · rcases List.mem_cons.mp hop with rfl | hop'
      · exact ⟨d, _, ‹_›⟩
      · exact ih h hop'
    · cases h

theorem applyOp_gate {cr : Crypto} {c : Ctx} {d d' : Draft} {op : Op} (h : applyOp cr c d op = .ok d') :
    opGate c op = .ok () ∧ applyDraft cr c d op = .ok d' := by
  unfold applyOp at h
  split at h
  · cases h
  · exact ⟨‹_›, h⟩

theorem opGate_holderOnly {c : Ctx} {op : Op} (h : opGate c op = .ok ()) (ho : op.holderOnly = true) :
    c.role = .holder := by
  unfold opGate at h
  split at h
  · cases h
  · rename_i hgate
    simpa [ho] using hgate

/-- An accepted build's run: the role it was judged by and the operations all went through. -/
theorem may_build {cr : Crypto} {w : World} {s : Session} {a : Action} {ops : List Op} (hm : may cr w s a = true)
    (ha : a.act = .build ops) :
    ∃ role, builder cr w s = .ok role ∧
      ∃ d, applyOps cr (w.ctx cr s role) { info := w.info, bans := w.bans } ops = .ok d := by
  obtain ⟨w', hr⟩ := may_run hm
  have hs : a.act.signed = true := by rw [ha]; rfl
  obtain ⟨_, hp⟩ := run_ok_signed hr hs
  unfold perform at hp
  simp only [ha] at hp
  obtain ⟨role, hrole, d, hd⟩ := build_ok hp
  exact ⟨role, hrole, d, hd⟩

end Lemmas

/-- **Attribution** ([X-20]): an accepted signed action is the session key's, and (with the real
checks) its signature is the one that key's holder makes over exactly this action and over no
other text (`verify_sound`). The server can drop an action but not forge or redirect one. -/
theorem accepted_signed_by_key (w : World) (s : Session) (a : Action) (hs : a.act.signed = true)
    (hm : may realCrypto w s a = true) :
    a.key = s.key ∧ Canon.sign a.key (signingBytes .action a.unsignedJ) = a.sig ∧
      ∀ m', Canon.sign a.key m' = a.sig → m' = signingBytes .action a.unsignedJ := by
  obtain ⟨w', hr⟩ := may_run hm
  obtain ⟨hv, hk⟩ := signedChecks_none (run_ok_signed hr hs).1
  have hv' : Canon.verify a.key (signingBytes .action a.unsignedJ) a.sig = true := hv
  obtain ⟨h1, h2⟩ := verify_sound _ _ _ hv'
  exact ⟨hk, h1, h2⟩

/-- **The holder cannot forge a visitor's action** ([X-20], §6 "characters belong to their own
key"): a signature the plot's holder made (over any text) is never accepted as the action of
another key (`sign_keys_disjoint`: different keys' signatures are disjoint). -/
theorem holder_cannot_forge_visitor (w : World) (s : Session) (a : Action) (hs : a.act.signed = true)
    (hne : a.key ≠ w.info.holder) (forged : ∃ m, a.sig = Canon.sign w.info.holder m) :
    may realCrypto w s a = false := by
  cases hmay : may realCrypto w s a
  · rfl
  · exfalso
    obtain ⟨_, h1, _⟩ := accepted_signed_by_key w s a hs hmay
    obtain ⟨m, hm⟩ := forged
    exact sign_keys_disjoint w.info.holder a.key m _ (Ne.symm hne) (hm.symm.trans h1.symm)

/-- **No redirect** ([X-20]): every accepted action — signed or over the session — names the
plot the server decided it for. -/
theorem accepted_targets_this_plot {cr : Crypto} {w : World} {s : Session} {a : Action}
    (hm : may cr w s a = true) : a.plot = w.info.plot := by
  obtain ⟨w', hr⟩ := may_run hm
  cases hs : a.act.signed
  · unfold run at hr
    rw [hs] at hr
    simp only [Bool.false_eq_true, ite_false] at hr
    unfold perform at hr
    cases ha : a.act <;> simp only [ha] at hr <;> (try (rw [ha] at hs; cases hs))
    · obtain ⟨u, hu⟩ := bind_ok_left hr
      exact openPlot_ok hu
    · obtain ⟨u, hu⟩ := bind_ok_left hr
      exact openPlot_ok hu
  · exact (signedChecks_none_plot (run_ok_signed hr hs).1).1

/-- **No replay** ([X-20]): a (key, nonce) the server remembers is never accepted again — and when
the action is otherwise in order (well formed, signed by the session's key for this open plot,
fresh, from a key that is not blocked) the answer is `replayed`. -/
theorem replayed_nonce_refused {cr : Crypto} {w : World} {s : Session} {a : Action}
    (hs : a.act.signed = true) (hseen : (a.key, a.nonce) ∈ w.seen) :
    may cr w s a = false ∧
      (a.act.wellFormed = true → cr.verify a.key .action a.unsignedJ a.sig = true → a.key = s.key →
        a.plot = w.info.plot → w.closed = none → fresh a w.now = true → w.keyBlock s.key s.cert = none →
        run cr w s a = .error .replayed) := by
  constructor
  · cases hmay : may cr w s a
    · rfl
    · exfalso
      obtain ⟨w', hr⟩ := may_run hmay
      exact (signedChecks_none_plot (run_ok_signed hr hs).1).2.2 hseen
  · intro hwf hv hk hp hc hf hb
    have hsc : signedChecks cr w s a = some .replayed := by
      rw [hk] at hv hseen
      unfold signedChecks
      simp [hwf, hv, hk, hp, hc, hf, hb, hseen]
    unfold run
    rw [hs]
    simp [hsc]

/-- **An accepted signed action cannot be replayed** ([X-20]): the world after it refuses the
same action from any session. -/
theorem replay_of_accepted {cr : Crypto} {w : World} {s : Session} {a : Action} (hs : a.act.signed = true)
    (hm : may cr w s a = true) (s' : Session) : may cr (step cr w s a) s' a = false :=
  (replayed_nonce_refused hs (step_seen hs hm)).1

/-- A key that is not the holder, not an agent of the holder and holds no grant is a visitor —
the steward's key included: suspension and the denylist reach a plot only as the registry's
facts (§10). -/
theorem stranger_is_visitor (cr : Crypto) (w : World) (s : Session) (hk : s.key ≠ w.info.holder)
    (hag : w.agentOf s.key (w.certFor s) ≠ some w.info.holder)
    (hg : ∀ g ∈ w.info.validGrants cr, g.to ≠ s.key) : w.role cr s = .visitor := by
  unfold World.role
  have h1 : (s.key == w.info.holder) = false := by simpa using hk
  have h2 : (w.agentOf s.key (w.certFor s) == some w.info.holder) = false := by simpa using hag
  have h3 : (w.grants cr).any (·.to == s.key) = false := by
    apply Bool.eq_false_iff.mpr
    intro hany
    obtain ⟨g, hg', hto⟩ := List.any_eq_true.mp hany
    exact hg g hg' (by simpa using hto)
  simp [h1, h2, h3]

/-- The holder of the plot has the holder's role, whatever it shows. -/
theorem holder_role (cr : Crypto) (w : World) (c : Option Cert) :
    w.role cr { key := w.info.holder, cert := c } = .holder := by
  simp [World.role]

/-- **Visitors do not build** ([X-28]): an accepted build is from the holder, its agent or a grantee. -/
theorem build_not_visitor {cr : Crypto} {w : World} {s : Session} {a : Action} {ops : List Op}
    (hm : may cr w s a = true) (ha : a.act = .build ops) :
    w.role cr s ≠ .visitor := by
  obtain ⟨role, hrole, _⟩ := may_build hm ha
  exact (builder_ok hrole).2

/-- **A visitor's build needs a grant** ([X-28]): a key that is neither the holder nor its agent
builds only with a valid grant — one signed by the current holder for this plot — to its key. -/
theorem visitor_build_needs_grant {cr : Crypto} {w : World} {s : Session} {a : Action}
    {ops : List Op} (hm : may cr w s a = true) (ha : a.act = .build ops)
    (hk : s.key ≠ w.info.holder) (hag : w.agentOf s.key (w.certFor s) ≠ some w.info.holder) :
    ∃ g ∈ w.info.validGrants cr, g.to = s.key := by
  apply Classical.byContradiction
  intro hno
  apply build_not_visitor hm ha
  apply stranger_is_visitor cr w s hk hag
  intro g hg hto
  exact hno ⟨g, hg, hto⟩

/-- **Only the holder grants** ([X-28]): a `grant` operation is accepted only from the holder's own
session, and the grant it adds is for this plot and verifies under the holder's key. -/
theorem grant_by_holder_only {cr : Crypto} {w : World} {s : Session} {a : Action} {ops : List Op}
    {g : Grant} (hm : may cr w s a = true) (ha : a.act = .build ops)
    (hg : Op.grant g ∈ ops) :
    s.key = w.info.holder ∧ g.plot = w.info.plot ∧ cr.verify w.info.holder .grant g.payload g.sig = true := by
  obtain ⟨role, hrole, d, hd⟩ := may_build hm ha
  obtain ⟨d₀, d₁, h⟩ := applyOps_mem hd hg
  obtain ⟨hgate, hdraft⟩ := applyOp_gate h
  have hh : role = .holder := opGate_holderOnly hgate rfl
  have hkey : s.key = w.info.holder := role_holder (hh ▸ (builder_ok hrole).1).symm
  refine ⟨hkey, ?_⟩
  unfold applyDraft applySimple at hdraft
  simp only [World.ctx] at hdraft
  by_cases hc : (!(g.plot == w.info.plot && cr.verify w.info.holder .grant g.payload g.sig)) = true
  · simp [hc] at hdraft
  · simpa using hc

/-- **A grant that verifies is the holder's** ([X-28]): with the real checks, a valid grant's
signature is the current holder's signature over exactly its payload. -/
theorem valid_grant_signed_by_holder (i : Info) (g : Grant) (h : g ∈ i.validGrants realCrypto) :
    Canon.sign i.holder (signingBytes .grant g.payload) = g.sig := by
  unfold Info.validGrants at h
  have ⟨_, hv⟩ := List.mem_filter.mp h
  have hv' : Canon.verify i.holder (signingBytes .grant g.payload) g.sig = true := by
    simp only [Bool.and_eq_true] at hv
    exact hv.2
  exact (verify_sound _ _ _ hv').1

/-- **Revoking removes the right** ([X-28]): after `revoke k` no grant to `k` remains. -/
theorem revoke_removes_right {cr : Crypto} {c : Ctx} {d d' : Draft} {k : Key}
    (h : applyOp cr c d (.revoke k) = .ok d') :
    ∀ g ∈ d'.info.grants, g.to ≠ k := by
  obtain ⟨_, hdraft⟩ := applyOp_gate h
  unfold applyDraft applySimple at hdraft
  cases hdraft
  intro g hg
  simpa using (List.mem_filter.mp hg).2

/-- ... so the revoked key holds no right by a grant, in any region. -/
theorem revoked_holds_nothing {cr : Crypto} {c : Ctx} {d d' : Draft} {k : Key}
    (h : applyOp cr c d (.revoke k) = .ok d') (right : Right) (pts : List Pt) :
    grantedIn (d'.info.validGrants cr) k right pts = false := by
  apply Bool.eq_false_iff.mpr
  intro hany
  obtain ⟨g, hg, hk⟩ := List.any_eq_true.mp hany
  have hto : g.to = k := by
    simp only [Bool.and_eq_true, beq_iff_eq] at hk
    exact hk.1.1
  exact revoke_removes_right h g (List.mem_filter.mp hg).1 hto

/-- Only the holder revokes (and grants, bans, re-enables): `HOLDER_ONLY_OPS`. -/
theorem revoke_by_holder_only {cr : Crypto} {c : Ctx} {d d' : Draft} {k : Key}
    (h : applyOp cr c d (.revoke k) = .ok d') : c.role = .holder :=
  opGate_holderOnly (applyOp_gate h).1 rfl

/-- **An expired certificate verifies for nobody** ([X-7]). -/
theorem cert_valid_expired (cr : Crypto) (c : Cert) (k : Key) (now : Nat) (h : c.expires ≤ now) :
    c.valid cr k now = false := by
  simp [Cert.valid, Cert.inForce]
  omega

/-- The registry's certification, once expired, names no operator ([X-7]). -/
theorem agentOperator_expired (f : Facts) (k op : Key) (e now : Nat) (hget : AList.get? f.agents k = some (op, e))
    (h : e ≤ now) : f.agentOperator k now = none := by
  simp [Facts.agentOperator, hget]
  omega

/-- **Cert expiry** ([X-7]): a certificate past its expiry, with no live certification in the
registry, makes its key nobody's agent ... -/
theorem agentOf_expired (w : World) (k : Key) (c : Cert) (hreg : w.facts.agentOperator k w.now = none)
    (h : c.expires ≤ w.now) : w.agentOf k (some c) = none := by
  simp [World.agentOf, hreg, Cert.inForce]
  omega

/-- ... and so gives it no agent role on any plot. -/
theorem expired_cert_no_agent_role (cr : Crypto) (w : World) (k : Key) (c : Cert)
    (hreg : w.facts.agentOperator k w.now = none) (h : c.expires ≤ w.now) :
    w.role cr { key := k, cert := some c } ≠ .agent := by
  intro hr
  unfold World.role at hr
  have hc : w.certFor { key := k, cert := some c } = some c := rfl
  rw [hc, agentOf_expired w k c hreg h] at hr
  split at hr
  · cases hr
  · split at hr
    · rename_i hno
      simp at hno
    · split at hr <;> cases hr

/-- **A signature fixes the definition** ([X-27], [X-29]): two attributed elements with the same
author and signature have the same canonical definition text (the encoding of kind, parameters,
asset and author): nobody changes a design under its author's signature. (That the definition
*values* are equal needs `Canon.canonical_injective` on well-formed values, not used here.) -/
theorem element_signature_fixes_definition (e e' : Element) (he : e.attributed realCrypto = true)
    (he' : e'.attributed realCrypto = true) (ha : e.author = e'.author) (hs : e.sig = e'.sig) :
    canonical e.definitionJ = canonical e'.definitionJ := by
  have h1 : Canon.verify e.author (signingBytes .element e.definitionJ) e.sig = true := he
  have h2 : Canon.verify e.author (signingBytes .element e'.definitionJ) e.sig = true := by
    rw [ha, hs]; exact he'
  obtain ⟨_, huniq⟩ := verify_sound _ _ _ h1
  obtain ⟨hsign, _⟩ := verify_sound _ _ _ h2
  have heq := huniq _ hsign
  unfold signingBytes at heq
  have hl := congrArg String.toList heq
  simp only [String.toList_append] at hl
  apply String.ext
  exact (List.append_cancel_left hl).symm

/-- **An author is not transferable** ([X-27], §6): an attributed element presented as another
key's (same signature, other author) is unattributed (`sign_keys_disjoint`). -/
theorem element_author_not_transferable (e e' : Element) (he : e.attributed realCrypto = true)
    (hs : e'.sig = e.sig) (hne : e'.author ≠ e.author) : e'.attributed realCrypto = false := by
  cases hv : e'.attributed realCrypto
  · rfl
  · exfalso
    have h1 : Canon.verify e.author (signingBytes .element e.definitionJ) e.sig = true := he
    have h2 : Canon.verify e'.author (signingBytes .element e'.definitionJ) e'.sig = true := hv
    have ⟨hs1, _⟩ := verify_sound _ _ _ h1
    have ⟨hs2, _⟩ := verify_sound _ _ _ h2
    exact sign_keys_disjoint e.author e'.author _ _ (Ne.symm hne) (hs1.trans (hs ▸ hs2.symm))

/-- **Designs are not scarce** ([X-29]): a copy of a definition — the same kind, parameters, asset,
author and signature, placed anywhere by anyone — is attributed exactly when the original is. -/
theorem copy_attributed (cr : Crypto) (e e' : Element) (hk : e'.kind = e.kind) (hp : e'.params = e.params)
    (hs : e'.asset = e.asset) (ha : e'.author = e.author) (hsig : e'.sig = e.sig) :
    e'.attributed cr = e.attributed cr := by
  simp [Element.attributed, Element.definitionJ, hk, hp, hs, ha, hsig]

/-- **Only the holder's side opens a window** ([X-8]): an accepted `enter` as a window is by the
holder, or by the holder's operator. -/
theorem window_only_holder_side {cr : Crypto} {w : World} {s : Session} {a : Action} {z : Option String}
    (hm : may cr w s a = true) (ha : a.act = .enter z true) :
    w.mayWindow s.key = true := by
  obtain ⟨w', hr⟩ := may_run hm
  have hs : a.act.signed = true := by rw [ha]; rfl
  obtain ⟨_, hp⟩ := run_ok_signed hr hs
  unfold perform at hp
  simp only [ha] at hp
  unfold enter at hp
  split at hp
  · cases hp
  · split at hp
    · cases hp
    · rename_i hw
      have e : (w.remember a).mayWindow s.key = w.mayWindow s.key := rfl
      rw [e] at hw
      simpa using hw

/-- **Visitors come in at a gate or the spawn** ([X-19]): an accepted `enter` at a named zone by a
visitor names a gate, or the plot's spawn. -/
theorem visitor_enters_at_gate {cr : Crypto} {w : World} {s : Session} {a : Action} {z : String}
    (hm : may cr w s a = true) (ha : a.act = .enter (some z) false)
    (hv : w.role cr s = .visitor) : ∃ zn, w.info.zone? z = some zn ∧ (zn.gate = true ∨ w.info.spawn = some z) := by
  obtain ⟨w', hr⟩ := may_run hm
  have hs : a.act.signed = true := by rw [ha]; rfl
  obtain ⟨_, hp⟩ := run_ok_signed hr hs
  unfold perform at hp
  simp only [ha] at hp
  unfold enter at hp
  have hv' : (w.remember a).role cr s = .visitor := hv
  split at hp
  · cases hp
  · split at hp
    · cases hp
    · split at hp
      · cases hp
      · split at hp
        · cases hp
        · rename_i hspot
          unfold spot at hspot
          simp only [Bool.false_eq_true, ite_false] at hspot
          split at hspot
          · cases hspot
          · rename_i zn hzn
            refine ⟨zn, hzn, ?_⟩
            rw [hv'] at hspot
            split at hspot
            · cases hspot
            · rename_i hcond
              by_cases hgate : zn.gate = true
              · exact Or.inl hgate
              · right
                simp [hgate] at hcond
                exact hcond.symm

/-- **A members-only use is not for visitors** ([X-22]): an accepted use of a use marked
`who: members` is by the holder, its agent or a grantee. -/
theorem members_use_not_visitor {cr : Crypto} {w : World} {s : Session} {a : Action} {eid uid : String}
    {args : J} {el : Element} {k : KindDef} {u : Use} (hm : may cr w s a = true)
    (ha : a.act = .use eid uid args) (hel : w.info.element? eid = some el) (hk : w.info.kind? el.kind = some k)
    (hu : k.uses.find? (·.id == uid) = some u) (hmem : u.members = true) : w.role cr s ≠ .visitor := by
  obtain ⟨w', hr⟩ := may_run hm
  have hs : a.act.signed = true := by rw [ha]; rfl
  obtain ⟨_, hp⟩ := run_ok_signed hr hs
  unfold perform at hp
  simp only [ha] at hp
  unfold use at hp
  have hel' : (w.remember a).info.element? eid = some el := hel
  have hk' : (w.remember a).info.kind? el.kind = some k := hk
  split at hp
  · cases hp
  · split at hp
    · cases hp
    · rw [hel'] at hp
      simp only at hp
      rw [hk'] at hp
      simp only at hp
      rw [hu] at hp
      simp only at hp
      split at hp
      · cases hp
      · intro hv
        have hv' : (w.remember a).role cr s = .visitor := hv
        simp [hmem, hv'] at *

end Mindform.Xirang.Plot
