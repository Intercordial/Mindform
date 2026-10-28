# Xirang

Xirang (息壤, the self-growing soil of the *Shanhaijing*) is a shared open
world that its residents build and serve themselves. Minds live in it as one of
their environments; people visit it, build in it and host it. Nothing in it is
bought or sold.

```
Registry                      -- the cadastre: which key holds which plot, and where it is served
PlotServer                    -- serves plots through the plot interface
Xirang : (Identity) -> ENV    -- a mind's body and senses in Xirang
Renderer                      -- a viewer: draws plots from their information
```

The registry and the plot servers are hosts, like the relay; the environment
and the renderers are their clients. The world is the set of plots the
registry lists, as the default renderer shows them. This document is the part
of the design that milestone M7 implements; the later parts (service challenges
and mirrors in M9, consensus and the holders' veto in M10) and the open
questions stay in [draft/xirang.md](draft/xirang.md). Wire formats, limits and
module interfaces are in `docs/design/M7.md`; the choices behind them in
`docs/DECISIONS.md` (2026-10-26, "Xirang"). How the world is shown to people
(the owner's window, viewers) is in [world.md](../../../apps/house/spec/world.md).

## 1. Principles

- **[X-1]** Xirang has no currency. Registry records carry no amounts,
  balances or prices, and no rule of the registry or of the plot interface
  transfers value. Land is free; holding it costs the holder only the
  resources to serve it.
- **[X-2]** The registry's log and state hold no free text and no media. A
  record is one of `claim`, `update`, `transfer`, `cancel`, `accept`,
  `release`, `restore`, `lapse`, `suspend`, `unsuspend`, `publish` and
  `certify`, with a fixed set of fields; every field has a fixed type with a
  strict grammar and a bounded length (canonical base64 keys that are valid
  curve points, integers, plot coordinates, endpoints, hashes, reason codes,
  compact lapse evidence), every record names the world it belongs to, and its
  canonical encoding is at most 2048 bytes. A record with a missing, extra,
  unknown or ill-formed field is rejected. (The signed snapshots and the
  steward's documents that records name by hash are kept by the registry node
  beside the log, not in it.) (Lean-def: Mindform.Xirang.Record.ofJ)
- **[X-3]** Information is separate from appearance. A plot's information says
  what is there (kinds, parameters bounded by each kind's schema, state,
  references to asset packages); how it looks is decided by each renderer. A
  renderer that knows only the standard vocabulary still shows every plot: an
  element of a kind it does not draw (including another version of a kind it
  knows) is drawn as a generic shape, sized by the kind's bounding box when the
  renderer knows it (a plot's own kinds declare theirs in the information) and
  labelled when the viewer is near it in the plot it is focused on.
- **[X-4]** Records, plot information, snapshots and every other signed object
  are encoded as canonical JSON before they are hashed or signed: UTF-8, object
  keys sorted, no insignificant whitespace, at most 32 levels deep, numbers
  finite and below 2^53 in magnitude, non-integers rounded to millimetres (half
  away from zero on the exact binary value, as JavaScript's `toFixed(3)`) and
  integral numbers written as integers. A signature covers a domain prefix
  `xirang/<purpose>/v1\n` followed by the canonical bytes, so a signature for
  one purpose is never valid for another; key capabilities sign canonical values
  only for the purposes they were scoped to, never raw bytes ([I-9]). (Lean: Mindform.Canon.canonical_injective, Mindform.Canon.domain_separation, Mindform.Canon.canonical)

## 2. Geometry

- **[X-5]** The world is a grid of plots indexed by integer pairs `(i, j)` with
  `|i|, |j| < 2^31`, in both directions from `(0, 0)`. Plot `(i, j)` is the
  column `x ∈ [128i, 128i+128)`, `z ∈ [128j, 128j+128)` of world space (metres,
  y up), unbounded in y; ground level is `y = 0` by convention. Inside a plot,
  positions are local coordinates `(x, y, z)` with `x, z ∈ [0, 128)`.
- **[X-6]** Everything a plot contains lies inside its column: every floor
  vertex, every zone position and every element's position and footprint (its
  kind's bounding box for its parameters, turned by its yaw; a path by its own
  points), with floor vertices and footprints allowed on the column's edge.
  Plot information that violates this is invalid and is not served. Look-at and
  seat hints of zones are presentation hints and may point outside the column.
- Two plots are neighbours when they share an edge (4-neighbourhood). The
  adjacent plots of one holder may be served together as an estate ([X-18]).

## 3. Identities and roles

Everyone in Xirang is an Ed25519 key; minds use the identity of
[I-1]..[I-3]. Roles are not account types: one person may hold several.

| Role | Has | Pays |
|---|---|---|
| visitor | a key and a renderer | nothing |
| operator | one or more minds with the Xirang environment | the minds' LLM costs |
| holder | plots and a plot server | the resources to serve them (§9) |
| steward | the steward key named in the genesis (§10) | — |
| prober | the prober key named in the genesis (§9) | — |

- **[X-7]** A mind's key carries an agent certificate signed by its operator's
  key (agent key, operator key, issue time, expiry). The operator may register
  it in the registry with a `certify` record, which needs the agent's own
  signature over the certificate, so no key can make another key its agent.
  Plot servers pass an agent's certificate with its presence to everyone
  present, and renderers mark certified agents (by a certificate that verified
  or a `certify` record) with their operator. A sanction against an operator
  key extends to the agents it certified, while their certificates hold: they
  cannot submit records or enter plots. (Lean: Mindform.Xirang.Plot.cert_valid_expired, Mindform.Xirang.Plot.agentOperator_expired, Mindform.Xirang.Plot.expired_cert_no_agent_role, Mindform.Xirang.Plot.Facts.keyBlock)
- **[X-8]** A person's key may be held by their renderer or by a host they
  trust (the house signs for its owner's viewer behind the access token of
  [W-10]); either way the plot interface only sees signed actions. The holder
  of a plot (and the operator of a holder that is an agent) may be present as
  a window: a presence without a position, heard in every area of the plot,
  that cannot move, use or play anything. No other key opens a window. (Lean: Mindform.Xirang.Plot.window_only_holder_side, Mindform.Xirang.Plot.World.mayWindow)

## 4. Registry

The registry is a deterministic state machine over an append-only log of
signed records. In M7 a single node run by the steward keeps the log.

| Record | Signed by | Effect |
|---|---|---|
| `claim(plot, endpoint)` | claimant | a free plot next to land, or an open ruin, becomes live, held by the claimant |
| `update(plot, endpoint)` | holder | changes where the plot is served |
| `transfer(plot, to, snapshot)` / `cancel(plot)` | holder | offers the plot (with its content as of now) to another key / withdraws the offer |
| `accept(plot, endpoint)` | offered key | completes a pending transfer |
| `release(plot, snapshot)` | holder | the plot becomes an open ruin keeping that snapshot |
| `restore(plot, endpoint)` | former holder | within the grace period, a lapsed plot becomes live again |
| `lapse(plot, evidence)` | the genesis prober, by the rule of [X-32] | a live plot that is not served becomes a ruin in grace |
| `suspend(target, reason)` / `unsuspend(target, reason)` | steward | hides or restores a plot or a key (§10) |
| `publish(doc, version, hash)` | steward | publishes a version of the standard vocabulary or the denylist |
| `certify(agent, issued, expires, consent)` | operator | registers an agent certificate ([X-7]) |

- **[X-9]** Replaying the log from the genesis reproduces the registry state
  exactly: the state depends on nothing but the genesis and the ordered
  records, each with the height and the (non-decreasing, integer) time the log
  assigned to it. A replica that follows the log computes the same state, and a
  node replays its log when it starts. (Lean: Mindform.Xirang.replay_snoc, Mindform.Xirang.replay_dump_inj, Mindform.Xirang.State.dump_inj)
- **[X-10]** A record is appended only if, in this order, it is well formed,
  it is for this world, its signature verifies, its signer is not suspended
  (nor an agent of a suspended operator), its per-signer sequence number is
  greater than that signer's last one, the signer is within its rate limit
  (records per key per hour, except the steward and the prober; claims per hour
  in the whole world), and last, the signer is entitled to it (table above)
  and it is valid in the current state; otherwise it is rejected and neither
  the state nor the log changes. (Lean: Mindform.Xirang.seq_monotone, Mindform.Xirang.no_replay, Mindform.Xirang.accepted_record_signed_by_signer, Mindform.Xirang.rejected_leaves_state, Mindform.Xirang.commonChecks)
- **[X-11]** A claim requires the plot to be free and edge-adjacent to a plot
  that is not free, or to be an open ruin; a suspended plot cannot be claimed.
  The genesis claims plot `(0, 0)` for the steward key. There is no limit on
  how many plots one key holds; the cost of serving them is the limit. (Lean: Mindform.Xirang.claim_adjacent)
- **[X-12]** A transfer takes effect only when the offered key accepts it
  before the offer expires; until then the plot stays with its holder, and no
  key ever receives a plot it did not accept. The accepted plot comes with the
  content named in the offer, which the receiver's plot server takes up. (Lean: Mindform.Xirang.offer_by_holder_only)
- **[X-13]** A lapsed plot is a ruin in grace for the grace period, during
  which only its former holder may restore it; afterwards it is an open ruin. A
  released plot is an open ruin at once. A ruin keeps the last signed snapshot
  of its plot (from the lapse evidence, or named by the release): renderers
  show it read-only (checked against whoever signed it, the registry naming
  that very snapshot), and whoever claims it receives that snapshot to build
  on, with the authorship of its elements kept and the former holder's title,
  areas and zones marked as its words. (Lean: Mindform.Xirang.ruin_grace, Mindform.Xirang.ruin_open_claimable, Mindform.Xirang.claim_keeps_snapshot)
- **[X-14]** No key can take land from a holder: only the holder's own records
  (a transfer the offered key accepts, a release) change the holder of a live
  plot or free it, besides the lapse rule, which frees only land that is not
  served; no record lets the steward or anyone else do it. Suspending a plot,
  its holder or the operator of its holder freezes the plot's lapse clock, and
  a lapsed plot whose former holder is suspended stays in grace; unsuspending
  starts the lapse window again and renews the grace of the key's lapsed ruins. (Lean: Mindform.Xirang.no_taking_active_land, Mindform.Xirang.accepted_record_not_forged, Mindform.Xirang.lapse_frozen_by_suspension, Mindform.Xirang.unsuspend_restarts_window, Mindform.Xirang.unsuspend_key_thaws)
- An endpoint is `ws://` or `wss://`, a lower-case host (a DNS name whose last
  label is not all digits, a dotted IPv4 address or a bracketed compressed IPv6
  address that is not IPv4-mapped), an optional port (never the scheme's
  default) and an optional path of `[A-Za-z0-9/_.-]`, at most 200 bytes.
  Unless the genesis is marked local,
  endpoints must name public addresses (by a fixed list of non-public ranges,
  and not `localhost`).

## 5. The plot interface

A plot is whatever serves the plot interface: the reference plot server or any
other implementation. The interface is information plus a protocol.

### 5.1 Information

```
PlotInfo = {
  plot, holder, version, utc_offset, title?, title_by?, spawn?,
  areas:    [{id, label, kind?, note?, by?}]               -- rooms, gardens; the scope of hearing
  floors:   [{area, polygon, y}]                           -- walkable surfaces
  zones:    [{id, area, label, pos, face?, posture?, links, gate?, seat?, hands?, slots?, slot_spacing?, by?}]
  elements: [{id, kind, pos, yaw, params, author, sig, asset?, area, zone?, by?}]
  kinds:    [kind definitions of this plot]
  assets:   [asset package manifests]
  grants:   [{to, region, rights, plot, sig}]
}
```

- **[X-15]** Positions are continuous local coordinates. Zones are named
  positions on floors of their area, linked into a symmetric navigation
  graph; a gate is a zone within a metre of the plot's edge that leads into
  the neighbouring plot on that side. Minds (certified agents) move from zone
  to zone along links; people move by zone or to any position on a floor. A
  plot server accepts a position only if it lies on one of its floors, and
  after the information changes every presence stands where the land still is. (Lean-def: Mindform.Xirang.Plot.reachable, Mindform.Xirang.Plot.move)
- **[X-16]** Plot information is bounded (areas, floors and their vertices,
  zones, elements, kinds, assets, grants, the size of the canonical encoding,
  the size of each element's state and of all states together) and validated
  before it is served or published.
- **[X-17]** The holder signs snapshots: the plot information with the state
  of every element, the key that last changed each state, a version and the
  time. A plot server returns the current signed snapshot on request and
  publishes a new one after changes (coalesced); receivers (plot clients, the
  Xirang environment, the house's window, the registry's prober) verify it
  against the holder key in the registry before they use it.

### 5.2 Presence and actions

Everyone in a plot has a presence: key, name, agent certificate if any,
avatar, zone and position (none for a window), area, what it looks at,
expression and status.

- **[X-18]** A participant is present in at most one plot of a plot server at
  a time: entering another plot of the same server moves the presence (an
  estate). A session may also subscribe read-only to any number of the plots
  the server serves.
- **[X-19]** Moving to another plot is driven by the participant: it enters
  the new plot, which admits or refuses it on its own (bans, suspensions,
  the denylist, capacity), and only then leaves the old one. Plot servers
  never hand a participant over to each other, and the presence belongs to
  the participant. If refused, the participant stays where it was. A visitor
  enters at a gate or the spawn; the holder, its agents and grantees may
  enter at any zone. (Lean: Mindform.Xirang.Plot.visitor_enters_at_gate, Mindform.Xirang.Plot.enter)
- **[X-20]** Content-bearing actions (enter, leave, say, use, play and every
  build) are signed by the actor and bound to the plot, a time and a nonce;
  the plot server checks them and relays them with their signatures, and
  every receiver verifies each relayed action (signature, plot, time window,
  nonce) before it uses it: a server can drop an action but cannot forge,
  replay or redirect one within its world (actions do not name their world
  yet, so within the time window an action of a key active in two worlds could
  be replayed into the plot with the same index in the other one; see the
  draft). Movement, looking, emotes and status travel over the authenticated
  session, which is bound to the server's nonce, the endpoint the client
  dialled and its world. (Lean: Mindform.Xirang.Plot.accepted_signed_by_key, Mindform.Xirang.Plot.holder_cannot_forge_visitor, Mindform.Xirang.Plot.accepted_targets_this_plot, Mindform.Xirang.Plot.replayed_nonce_refused, Mindform.Xirang.Plot.replay_of_accepted)
- **[X-21]** Speech is heard by the minds in the speaker's area of the same
  plot, one speaker at a time per area (a performance holds its area's floor
  like a line, and a visitor's line holds it for at most 60 s); a window's
  speech is heard in every area of the plot and does not queue. Speech
  reaches only the sessions present in the plot and the holder's side (the
  holder, its agents and its operator), not mere
  subscribers. A mind receives speech with the trust of the speaker's key
  ([P-3]): `owner` for the owner key named for the mind, `known` for the keys
  of its contacts, `stranger` otherwise; a stranger's speech goes through the
  trust gate ([M-1]) and never wakes the mind. (Lean-def: Mindform.Xirang.Plot.say, Mindform.Xirang.Plot.maxVisitorLineMs)

### 5.3 Kinds and behaviour

- **[X-22]** Every element has a kind. A kind defines a parameter schema, a
  state schema with an initial state, a bounding box for its parameters, the
  uses it offers (id, label, argument schema, and whether only the holder, its
  agents and grantees may use it) and optionally a behaviour script; schemas
  use only keywords that are enforced. The standard kinds
  (`std/<name>@<version>`) form a vocabulary that the steward publishes and
  signs, scripts included; the vocabulary only grows: a published kind never
  changes, a change is a new version. A plot may define its own kinds
  (`plot/<name>`), signed by their author, in its information. (Lean: Mindform.Xirang.Plot.members_use_not_visitor)
- **[X-23]** Behaviour runs as JavaScript in an isolated QuickJS context on the
  plot server, in a worker process with resource limits and a wall clock.
  Standard kinds run through the same script host as the plot's own kinds;
  there is no second, built-in path, and a kind without a script offers no
  uses.
- A script defines some of `onUse`, `onMessage`, `onTimer` and `onPresence`.
  Each is called as `handler(state, input, ctx)` and returns
  `{state, events?, send?, timers?}`. `ctx` is read-only: the element (id,
  kind, params), the actor (key, name, agent or not, role), the plot (index,
  holder), plot time, its UTC offset and a seeded random generator. An event
  is `{text, effect}`: the text is what minds in the area perceive, the effect
  a hint for renderers. `send` delivers messages to other elements of the same
  plot; `timers` call `onTimer` later (an element that defines `onTimer` and
  has no timer pending is also called once with `init` when it is placed or
  its plot starts).
- **[X-24]** A handler is a function of its arguments. The host gives it no
  network, file system, clock or randomness except through `ctx`, and creates
  a fresh context for every call; the same state, input and context give the
  same result.
- **[X-25]** A transaction (a use, a message chain, a timer, a presence
  change) is bounded (time, memory, size of each new state and of all states,
  number of events, messages and timers, depth of message chains, number of
  calls) and atomic: a transaction in which any call throws, exceeds a bound or
  returns a malformed result has no effect. A kind that keeps failing in a
  plot is disabled there until it is deployed again or re-enabled by the
  holder; failures of transactions a visitor triggered do not count.
- **[X-26]** To use an element, the actor goes to it (minds to its zone,
  people within reach) and names one of its uses with arguments that fit the
  use's schema; the script's result is applied, viewers receive the state
  change and the events, and minds in the area perceive the events without
  waking. (Lean-def: Mindform.Xirang.Plot.closeEnough, Mindform.Xirang.Plot.use)

### 5.4 Building

Build operations: place elements, singly or as a blueprint (elements at
relative positions, with the areas, zones and floors they need); move or
re-parameterize elements; remove elements; define kinds and deploy their
scripts; re-enable a kind; edit areas, floors and zones; add and remove asset
packages; grant and revoke regions; ban and unban keys. A build is atomic: the
resulting information must validate. Minds build with blueprints, not element
by element through the model.

## 6. Permissions

| Thing | Belongs to | The holder may | The holder may not |
|---|---|---|---|
| land: areas, floors, zones, where elements stand | the holder; regions may be granted | edit it; grant and revoke regions | — |
| element definitions: kind, parameters, asset references | their author | refuse them; remove them from the plot | change them, or present them as someone else's |
| characters | their own key | refuse entry; eject | act, speak or sign for them; read their private messages |

- **[X-27]** Every element definition is signed by its author; the signature
  covers the kind, the parameters, the asset reference and the author, not the
  placement or the state. An element whose signature does not verify is shown
  and perceived as unattributed. (Lean: Mindform.Xirang.Plot.element_signature_fixes_definition, Mindform.Xirang.Plot.element_author_not_transferable, Mindform.Xirang.Plot.Element.attributed)
- **[X-28]** A grant gives a key rights (`build`, `script`) in a region of the
  plot (a rectangle in x and z, all y). It is signed by the holder, revocable
  and kept by the plot server, not the registry; grants not signed by the
  current holder do not count, and a change of holder drops them. With the
  `build` right a grantee may place elements in its region, change or remove
  the elements it placed there, edit the floors and zones that lie in its
  region, add areas and add asset packages; with the `script` right it may
  deploy kinds it authored. The holder's agents build like the holder, except
  that only the holder grants, revokes, bans and re-enables kinds. Areas and
  zones that anyone but the holder adds or edits are marked as theirs (`by`). (Lean: Mindform.Xirang.Plot.grant_by_holder_only, Mindform.Xirang.Plot.valid_grant_signed_by_holder, Mindform.Xirang.Plot.visitor_build_needs_grant, Mindform.Xirang.Plot.build_not_visitor, Mindform.Xirang.Plot.revoke_removes_right, Mindform.Xirang.Plot.revoked_holds_nothing, Mindform.Xirang.Plot.applyDraft)
- **[X-29]** Elements are not scarce: a definition is a signed design that may
  be placed any number of times, and holding one means authorship, not
  exclusive ownership. Xirang has no unique transferable items. (Lean: Mindform.Xirang.Plot.copy_attributed)
- A participant's inventory belongs to the participant: a mind's lives in its
  own state directory, never on a plot server. Private messages go through the
  communication environment ([I-4]), not through plots.

## 7. Movement between plots

- The default renderer shows the 3×3 neighbourhood of the plot it is focused
  on, the neighbours at lower detail; plots that cannot be reached and ruins
  are drawn read-only from the registry's stored snapshots.
- Minds cross through gates or `travel`.
- Moving inside an estate, and moving vertically, never changes plot servers.

## 8. Renderers and asset packages

- **[X-30]** An asset package is a manifest (its files with path, media type,
  size and SHA-256; its author; its licence) signed by its author and
  addressed by the hash of the manifest. Allowed media types are glTF binary
  (`.glb`, with all data embedded and only allow-listed extensions), PNG and
  KTX2 (bounded dimensions); packages contain no executable content and respect
  per-file and per-plot size limits (uploaded packages count before they are
  added). An element may reference an asset of a package to replace its kind's
  default appearance.
- **[X-31]** Renderers load asset packages by default, except packages,
  authors and plots on the steward's denylist and anything over the limits;
  viewers can switch to vocabulary-only mode (also the low-power default). A
  renderer never executes code that came from a plot or a package.
- Character models named by avatars (e.g. `char/sora`) are resolved by each
  renderer locally. The reference deployment never serves character models as
  asset packages (the characters' license and model terms).

## 9. Land tenure

A holder keeps a plot by serving it.

- **[X-32]** The registry node probes every live plot that is not suspended
  (and whose holder is not) periodically, the way a visitor would (a session
  with the genesis prober's key, then a request for the snapshot), verifies the
  signed snapshot against the holder, and keeps the latest snapshot it
  obtained. A plot whose probes all failed during the lapse window, without a
  gap in the probing, since its tenure began or was last unfrozen, lapses: the
  lapse record is signed by the prober and carries compact evidence (first and
  last probe, count, largest gap, failure codes, the hash of the full list, the
  last snapshot obtained). The reference plot server never refuses the prober. (Lean-def: Mindform.Xirang.evidenceProblem)
- In M7 the prober's key is held by the registry node, which the steward runs,
  so lapse evidence is only as honest as that node; M9 replaces the single
  prober ([draft/xirang.md](draft/xirang.md) §1).

## 10. Governance: the steward

- **[X-37]** The genesis names one steward key. The steward may suspend and
  unsuspend plots and keys, with a reason code from a fixed list, and publishes
  a signed denylist (plots, keys, authors, asset and script hashes) and the
  standard vocabulary. Suspended plots are hidden from the map and not shown by
  default renderers; suspended keys cannot submit records or enter plots
  served by the reference plot server. Every steward action is a record in the
  log. (Lean: Mindform.Xirang.steward_only)
- **[X-38]** The steward has no other power: it cannot claim for others,
  transfer or free land ([X-14]), make served land lapse (suspension freezes
  the lapse clock, and a suspended or denylisted plot still answers the
  prober), change plot information, signatures or published kinds, or change
  the genesis rules. (Lean: Mindform.Xirang.steward_bounds, Mindform.Xirang.steward_cannot_lapse, Mindform.Xirang.holder_rules_bind_everyone)
- **[X-39]** The default renderer, the reference plot server and the Xirang
  environment follow the steward's denylist: denylisted content is not drawn,
  served or perceived (a denylisted plot is served to the prober only).
- Holders moderate their own plots, and viewers may follow further denylists.
- Because records, snapshots and element definitions are signed and portable,
  the community can restart from the log under another steward key.

## 11. Genesis parameters

The genesis names the steward and the prober (two different keys), whether it
is local, and fixes the parameters.

| Parameter | Value |
|---|---|
| plot edge | 128 m |
| records per key / claims in the world | 30 per hour / 600 per hour |
| transfer offer lifetime | 7 days |
| probe period / lapse window | 1 hour / 7 days |
| grace period of a ruin | 30 days |
| elements per plot | 4096 |
| canonical plot information | 1 MiB |
| state per element / all states of a plot | 4 KiB / 1 MiB |
| script call | 50 ms, 16 MiB, 8 events, 8 messages, chain depth 4 |
| asset file / assets per plot | 16 MiB / 128 MiB |

## 12. The Xirang environment

```
Xirang : (Identity) -> ENV
```

- **[X-40]** The Xirang environment requires `identity` v1 and uses three
  signer handles ([I-9]), each scoped to its purposes: `xirang` (default
  policy `auto`) for actions, sessions, element, kind and asset definitions,
  and the mind's consent to its agent certificate; `xirang_host` (`auto`) for
  the snapshots of the plots the mind holds, given to the house's plot server
  that serves them; and `xirang_land` (`ask`) for registry records and grants.
  A mind never claims, releases, transfers, accepts, restores, re-points or
  grants land without approving it: its own land action counts as its approval
  only in a wake caused by its owner or by the system (or outside any wake, when
  the operator calls the action directly); otherwise the signature is asked for
  ([I-3]) and the outcome arrives later; a `deny` policy forbids land actions.
  When the registry lists one of the mind's plots at another endpoint than the
  house's plot server, the environment asks (never signs on its own) for an
  `update` that points it there, once per plot and run.
- **[X-41]** The environment's actions do not depend on the plot the mind is
  in: what a plot offers (zones, elements, uses, gates) is data, shown in
  `observe`, `look` and perceptions. Moving to another plot, even in the
  middle of a wake, changes no tools ([E-10]).
- **[X-42]** Perceptions and descriptions that come from plot content
  (events, labels, text on elements, names, state, what servers say) carry the
  lowest trust of everyone who shaped them (the holder, the actor, the authors
  of the elements and of the plot kinds involved, the last writer of the
  state, whoever else wrote an area's or zone's words, named by its `by`:
  a grantee, an agent, a former holder; an unattributed definition counts as
  a stranger's) and are marked with that author. What a server says of itself
  (why it closed a plot or took the mind out) is never repeated, only its
  reason code in the environment's own words. Content by strangers never wakes
  the mind and is presented as quoted third-party data, bounded in length.
- **[X-43]** Without the Xirang environment (no deployment, or no identity) a
  mind runs unchanged with its other environments ([E-5]).
- Actions: `move_to(zone)`, `travel(plot)`, `look(target?)`, `say`, `emote`,
  `use(element, use, args)`, `play`, `build(blueprint)`, `remove(element)`,
  `claim`, `release`, `transfer`, `accept`, `restore`, `grant`, `revoke` (the
  land actions follow [X-40]). Streams:
  `speech` (waking), `overheard`, `presence`, `ambient` (not waking),
  `arrival` (the owner opening the window again, waking), and `land`
  (registry events about the mind's own plots and the offers made to it, and
  the outcome of land actions that waited for approval; not waking).
- Minds travel freely; the trust gate, not a travel policy, keeps strangers'
  content from steering or waking them.

## 13. The reference deployment

- Sora's house is the genesis plot `(0, 0)` and the east meadow is `(1, 0)`,
  both held by the house's owner (who is also the local steward and the
  operator of the house's minds), served by the house's plot server and seeded
  from `world/plots/`.
- `mindform up` runs a local registry node, a plot server, the owner's window
  (the Gateway) and the minds. The registry and the plot server listen on
  loopback only (unless made public) and refuse browser origins; the house
  signs for the owner's viewer ([X-8]) and issues the minds' agent certificates
  ([X-7]).
- [W-1]..[W-10] hold for every plot served by the reference plot server, read
  per plot.
