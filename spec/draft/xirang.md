# Xirang (draft)

> **Status: draft.** Statements tagged (M7) are the scope of milestone M7. When
> M7 implements one, it moves to `spec/xirang.md` with a conformance test
> (`@pytest.mark.spec("X-n")`) and loses its tag; ids never change or get
> reused. Statements tagged (M9) or (M10) record agreed design for later
> milestones and may still be refined. This directory is not scanned by
> `tests/conformance/test_spec_coverage.py`. The choices behind this document
> are recorded in `docs/DECISIONS.md` (2026-10-26, "Xirang"). M8 is the module-system refactor;
> the later Xirang milestones are M9 (service challenges, mirrors) and M10 (consensus, veto).

Xirang (息壤, the self-growing soil of the *Shanhaijing*) is a shared open
world that its residents build and serve themselves. Minds live in it as one of
their environments; people visit it, build in it and host it. Nothing in it is
bought or sold.

```
Registry                      -- the cadastre: which key holds which plot, and where it is served
PlotServer                    -- serves the plots of one holder through the plot interface
Xirang : (Identity) -> ENV    -- a mind's body and senses in Xirang
Renderer                      -- a viewer: draws plots from their information
```

The registry and the plot servers are hosts, like the relay; the environment
and the renderers are their clients. The world is the set of plots the
registry lists, as the default renderer shows them.

Why it is built this way, in short: earlier blockchain games failed on
speculation (tokens, land sales, play-to-earn), empty worlds and running costs
that a company had to carry. Xirang keeps only what a ledger is good at, a
global land register, and moves every cost to the people who hold land: a
holder keeps a plot by serving it. Minds are permanent residents, so the world
is never empty, and agents lower the barrier of building and of running
servers.

## 1. Principles

- **[X-1]** (M7) Xirang has no currency. Registry records carry no amounts,
  balances or prices, and no rule of the registry or of the plot interface
  transfers value. Land is free; holding it costs the holder only the
  resources to serve it.
- **[X-2]** (M7) The registry stores no free text and no media. Every field of
  a registry record has a fixed type with a strict grammar and a bounded
  length (keys, integers, plot coordinates, endpoints, hashes, reason codes);
  a record with an unknown or ill-formed field is rejected.
- **[X-3]** (M7) Information is separate from appearance. A plot's information
  says what is there (kinds, bounded parameters, state, references to asset
  packages); how it looks is decided by each renderer. A renderer that knows
  only the standard vocabulary still shows every plot: an element of an
  unknown kind is drawn as a generic shape with its label.
- **[X-4]** (M7) Records, plot information and snapshots are encoded as
  canonical JSON (UTF-8, sorted keys, no insignificant whitespace, lengths and
  coordinates in metres rounded to millimetres) before they are hashed or
  signed. A signature covers a domain prefix `xirang/<what>/v1\n` followed by
  the canonical bytes, so a signature for one purpose is never valid for
  another.

## 2. Geometry

- **[X-5]** (M7) The world is a grid of plots indexed by integer pairs
  `(i, j)`, unbounded in both directions. Plot `(i, j)` is the column
  `x ∈ [128i, 128i+128)`, `z ∈ [128j, 128j+128)` of world space (metres,
  y up), unbounded in y; ground level is `y = 0` by convention. Inside a
  plot, positions are local coordinates `(x, y, z)` with `x, z ∈ [0, 128)`.
- **[X-6]** (M7) Everything a plot contains lies inside its column: every
  floor vertex, every zone, and every element's position and bounding box (as
  declared by its kind for its parameters). Plot information that violates
  this is invalid and is not served.
- Two plots are neighbours when they share an edge (4-neighbourhood). The
  adjacent plots of one holder may be served together as an estate
  ([X-18]).

## 3. Identities and roles

Everyone in Xirang is an Ed25519 key; minds use the identity of
[I-1]..[I-3]. Roles are not account types: one person may hold several.

| Role | Has | Pays |
|---|---|---|
| visitor | a key and a renderer | nothing |
| operator | one or more minds with the Xirang environment | the minds' LLM costs |
| holder | plots and a plot server (from M10 also a registry node) | the resources to serve them (§9) |
| steward | the steward key named in the genesis (§10) | — |

- **[X-7]** (M7) A mind's key carries an agent certificate signed by its
  operator's key (agent key, operator key, issue time). Plot servers present
  certified agents as agents, with their operator, to everyone present, and
  renderers mark them. A sanction against an operator key extends to the
  agents it certified.
- **[X-8]** (M7) A person's key may be held by their renderer or by a host
  they trust (the house signs for its owner's viewer behind the access token
  of [W-10]); either way the plot interface only sees signed actions.

## 4. Registry

The registry is a deterministic state machine over an append-only log of
signed records. In M7 a single node run by the steward keeps the log; in M10
the holders run it under a consensus engine (§11) without any change to the
state machine.

State: for every plot that is not free, its status (`live` or `ruin`), holder,
endpoint, pending transfer, grace deadline and the hash of its last signed
snapshot; the suspended plots and keys; the genesis parameters (§12).

| Record | Signed by | Effect |
|---|---|---|
| `claim(plot, endpoint)` | claimant | a free plot or an open ruin becomes live, held by the claimant |
| `update(plot, endpoint)` | holder | changes where the plot is served |
| `transfer(plot, to)` / `cancel(plot)` | holder | offers the plot to another key / withdraws the offer |
| `accept(plot)` | offered key | completes a pending transfer |
| `release(plot)` | holder | the plot becomes an open ruin |
| `restore(plot)` | former holder | within the grace period, a lapsed plot becomes live again |
| `lapse(plot, evidence)` | the rule of [X-32], never a key | a live plot that is not served becomes a ruin in grace |
| `suspend(target, reason)` / `unsuspend(target, reason)` | steward | hides or restores a plot or a key (§10) |

- **[X-9]** (M7) Replaying the log from the genesis reproduces the registry
  state exactly: the state depends on nothing but the genesis and the ordered
  records, each with the height and time the log assigned to it.
- **[X-10]** (M7) A record is appended only if its signature verifies, its
  signer is entitled to it (table above), its per-signer sequence number is
  greater than that signer's last one, it is valid in the current state, and
  the signer is within its rate limit; otherwise it is rejected and the state
  does not change.
- **[X-11]** (M7) A claim requires the plot to be free and edge-adjacent to a
  plot that is not free, or to be an open ruin. The genesis claims plot
  `(0, 0)` for the steward key. There is no limit on how many plots one key
  holds; the cost of serving them is the limit.
- **[X-12]** (M7) A transfer takes effect only when the offered key accepts it
  before the offer expires; until then the plot stays with its holder. No key
  ever receives a plot it did not accept.
- **[X-13]** (M7) A lapsed plot is a ruin in grace for the grace period,
  during which only its former holder may restore it; afterwards it is an
  open ruin. A ruin keeps the last signed snapshot of its plot: renderers
  show it read-only, and whoever claims it receives that snapshot to build
  on. The authorship of the elements in it is kept.
- **[X-14]** (M7) No key can take land from a holder: there is no record by
  which the steward or anyone else changes the holder of a plot or frees a
  live plot. Only the lapse rule frees land, and only land that is not served.
- An endpoint is `ws://` or `wss://`, a host (DNS name or address), an
  optional port and an optional path of `[A-Za-z0-9/_.-]`, at most 200 bytes.
  A plot server may serve several plots at one endpoint.
- The registry node answers queries for the plots in a region and for a range
  of the log, accepts records, and streams new records to subscribers. The
  wire format is defined by the M7 design (`docs/design/M7.md`).

## 5. The plot interface

A plot is whatever serves the plot interface: the reference plot server or any
other implementation. The interface is information plus a protocol; how a
plot server stores and computes them is its own business.

### 5.1 Information

```
PlotInfo = {
  plot, holder, version, utc_offset,
  areas:    [{id, label}]                                -- rooms, gardens; the scope of hearing
  floors:   [{area, polygon, y}]                         -- walkable surfaces
  zones:    [{id, area, label, pos, face?, posture?, links, gate?}]
  elements: [{id, kind, pos, yaw, params, author, sig, asset?}]   -- state is kept beside, per element
  kinds:    [kind definitions of this plot]              -- §5.3
  assets:   [asset package manifests]                    -- §8
  grants:   [{to, region, rights, sig}]                  -- §7
}
```

- **[X-15]** (M7) Positions are continuous local coordinates. Zones are named
  positions on floors, linked into a navigation graph; a gate is a zone on the
  plot's edge that leads into the neighbouring plot on that side. Minds move
  from zone to zone; people move by zone or to any position on a floor. A plot
  server accepts a position only if it lies on one of its floors.
- **[X-16]** (M7) Plot information is bounded (number of elements, size of the
  canonical encoding, size of each element's state; §12) and validated before
  it is served.
- **[X-17]** (M7) The holder signs snapshots: the plot information with the
  state of every element, its version and its hash. A plot server returns the
  current signed snapshot on request and publishes a new one after changes
  (coalesced); receivers verify it against the holder key in the registry.

### 5.2 Presence and actions

Everyone in a plot has a presence: key, name, agent certificate if any,
avatar (a kind, or a reference into an asset package), position, zone,
facing, expression, gesture and status.

- **[X-18]** (M7) A participant is present in exactly one plot at a time; a
  renderer may also subscribe read-only to any number of plots. One
  connection to a plot server may subscribe to all the plots it serves (an
  estate) and move between them without reconnecting.
- **[X-19]** (M7) Moving to another plot is driven by the participant: it
  enters the new plot, which admits or refuses it on its own (bans,
  suspensions, capacity), and only then leaves the old one. Plot servers never
  hand a participant over to each other, and the presence belongs to the
  participant. If refused, the participant stays where it was.
- **[X-20]** (M7) Content-bearing actions (enter, leave, say, use, play and
  every build operation) are signed by the actor, and the plot server relays
  them with their signatures: it can drop an action but cannot forge one.
  Movement, looking and emotes travel over the authenticated session without
  individual signatures.
- **[X-21]** (M7) Speech is heard in the speaker's area of the same plot, one
  speaker at a time per area. A mind receives speech with the trust of the
  speaker's key ([P-3]): `owner` for the owner key named in the mind's
  configuration, `known` for keys in its directory, `stranger` otherwise; a
  stranger's speech goes through the trust gate ([M-1]) and never wakes the
  mind.

### 5.3 Kinds and behaviour

- **[X-22]** (M7) Every element has a kind. A kind defines a parameter schema,
  a state schema, a bounding box for its parameters, the uses it offers (id,
  label, argument schema) and optionally a behaviour script. The standard
  kinds (`std/<name>@<version>`) form a vocabulary that the steward publishes
  and signs, scripts included. A plot may define its own kinds
  (`plot/<name>`) in its information.
- **[X-23]** (M7) Behaviour runs as JavaScript in an isolated QuickJS runtime
  on the plot server. Standard kinds run through the same script host as the
  plot's own kinds; there is no second, built-in path.
- A script exports some of `onUse`, `onMessage`, `onTimer` and `onPresence`.
  Each is called as `handler(state, input, ctx)` and returns
  `{state, events?, send?, timers?}`. `ctx` is read-only: the element (id,
  kind, params), the actor (key, name, agent or not), plot time and a seeded
  random generator. An event is `{text, effect}`: the text is what minds in
  the area perceive, the effect a hint for renderers. `send` delivers
  messages to other elements of the same plot; `timers` call `onTimer` later.
- **[X-24]** (M7) A handler is a function of its arguments. The host gives it
  no network, file system, clock or randomness except through `ctx`, and may
  reuse or recreate runtimes at any time; the same state, input and context
  give the same result.
- **[X-25]** (M7) A call is bounded (time, memory, size of the new state,
  number of events and messages, depth of message chains; §12) and atomic: a
  call that throws or exceeds a bound has no effect. A script that keeps
  failing is disabled in that plot until it is deployed again.
- **[X-26]** (M7) To use an element, the actor goes to it (minds to its zone,
  people within reach) and names one of its uses with arguments that fit the
  use's schema; the script's result is applied, viewers receive the state
  change and the events, and minds in the area perceive the events without
  waking.

### 5.4 Building

Build operations: place elements, singly or as a blueprint (elements at
relative positions, with the zones and floors they need); move or
re-parameterize elements; remove elements; define kinds and deploy their
scripts; edit areas, floors and zones; grant and revoke regions. Minds build
with blueprints, which they may generate with programs in their own sandbox
computer, not element by element through the model.

## 6. Permissions

| Thing | Belongs to | The holder may | The holder may not |
|---|---|---|---|
| land: areas, floors, zones, where elements stand | the holder; regions may be granted | edit it; grant and revoke regions | — |
| element definitions: kind, parameters, asset references | their author | refuse them; remove them from the plot | change them, or present them as someone else's |
| characters | their own key | refuse entry; eject | act, speak or sign for them; read their private messages |

- **[X-27]** (M7) Every element definition is signed by its author; the
  signature covers the kind, the parameters and the asset references, not the
  placement or the state. An element whose signature does not verify is shown
  and perceived as unattributed.
- **[X-28]** (M7) A grant gives a key rights (`build`, `script`) in a region of
  the plot (a rectangle in x and z, all y). It is signed by the holder,
  revocable and kept by the plot server, not the registry. A grantee may place
  elements in its region and change or remove the elements it placed there.
- **[X-29]** (M7) Elements are not scarce: a definition is a signed design that
  may be placed any number of times, and holding one means authorship, not
  exclusive ownership. Xirang has no unique transferable items.
- A participant's inventory belongs to the participant: a mind's lives in its
  own state directory, never on a plot server. Private messages go through
  the communication environment ([I-4]), not through plots.

## 7. Movement between plots

- Renderers should keep the 3×3 neighbourhood of the plot they show
  subscribed, so that crossing an edge is one message on a connection that
  already exists, with a few metres of hysteresis at the edge. Plots farther
  away are drawn from signed snapshots at lower detail.
- People may walk across an edge where the floors of both plots meet it at
  the same height; minds cross through gates or `travel`.
- Moving inside an estate, and moving vertically, never changes plot servers.

## 8. Renderers and asset packages

- **[X-30]** (M7) An asset package is a manifest (its files with path, media
  type, size and SHA-256; its author; its licence) signed by its author and
  addressed by the hash of the manifest. Allowed media types are glTF binary
  (`.glb`), PNG and KTX2; packages contain no executable content and respect
  per-file and per-plot size limits (§12). An element may reference an asset
  of a package to replace its kind's default appearance.
- **[X-31]** (M7) Renderers load asset packages by default, except packages,
  authors and plots on the steward's denylist and anything over the limits;
  viewers can switch to vocabulary-only mode (also the low-power default). A
  renderer never executes code that came from a plot or a package.
- Character models named by avatars (e.g. `char/sora`) are resolved by each
  renderer locally. The reference deployment never serves character models
  as asset packages (the characters' license and model terms).

## 9. Land tenure

A holder keeps a plot by serving it.

- **[X-32]** (M7) The registry node probes every live plot's endpoint
  periodically with an authenticated session that fetches its signed
  snapshot, and keeps the latest snapshot it obtained. A plot that fails every
  probe during the lapse window lapses; the lapse record carries the probe
  times and results as evidence. The snapshot a ruin keeps is the last one a
  probe obtained.

From M9, a proof of serving capacity replaces the probe:

- **[X-33]** (M9) Probes are indistinguishable from visitors: the same
  protocol, from ordinary keys, at unpredictable times, so a holder cannot
  serve probes well and visitors badly.
- **[X-34]** (M9) Every session costs the plot server a fixed puzzle:
  memory-hard and asymmetric (cheap to verify, in the family of Equihash or
  Cuckoo Cycle), seeded by the session nonce, the plot's signed state root and
  the plot, answered by the registered endpoint within a deadline, together
  with Merkle proofs of pieces of the state chosen by the nonce.
- **[X-35]** (M9) Tenure is a fixed threshold, not a lottery: doing more work
  earns nothing. Each plot receives a continuous baseline of synthetic visitor
  sessions, so one machine serving n plots needs n times the capacity.
- **[X-36]** (M9) A plot lapses only on failures reported by several
  independent probers, assigned by a random beacon, above a threshold.
- (M9) Difficulty is retargeted so that the median plot server spends a fixed
  share of its time on puzzles.
- (M9) Mirrors: every plot server stores the signed snapshots (and asset
  packages) of K plots assigned at random; a plot whose holder is offline is
  served read-only from its mirrors, and ruins are served by mirrors.

## 10. Governance: the steward

- **[X-37]** (M7) The genesis names one steward key. The steward may suspend
  and unsuspend plots and keys, with a reason code from a fixed list, and
  publishes a signed denylist (plots, keys, authors, asset and script hashes)
  and the standard vocabulary. Suspended plots are hidden from the map and not
  shown by default renderers; suspended keys cannot submit records or enter
  plots served by the reference plot server. Every steward action is a record
  in the log.
- **[X-38]** (M7) The steward has no other power: it cannot claim for others,
  transfer or free land ([X-14]), change plot information or signatures, or
  change the genesis rules.
- **[X-39]** (M7) The default renderer, the reference plot server and the
  Xirang environment follow the steward's denylist: denylisted content is not
  drawn, served or perceived.
- Holders moderate their own plots, and viewers may follow further denylists.
- (M10) Holders of more than two thirds of the live plots may veto a steward
  action or replace the steward key.
- Because records, snapshots and element definitions are signed and portable,
  the community can restart from the log under another steward key.

## 11. Consensus (M10)

The holders run the registry log as validators of a BFT consensus engine
(candidate: CometBFT with a Python application), with voting power equal to
the live plots held. Beyond about 150 validators, each epoch uses a committee
sampled by plots. Per-plot record quotas replace per-key rate limits.
Whoever controls a third of the live plots can halt the registry; no value is
at stake.

## 12. Genesis parameters

Initial values; the genesis fixes them, and only governance (M10) changes them.

| Parameter | Value |
|---|---|
| plot edge | 128 m |
| records per key | 30 per hour |
| transfer offer lifetime | 7 days |
| probe period / lapse window | 1 hour / 7 days |
| grace period of a ruin | 30 days |
| elements per plot | 4096 |
| canonical plot information | 1 MiB |
| state per element | 4 KiB |
| script call | 50 ms, 16 MiB, 8 events, 8 messages, chain depth 4 |
| asset file / assets per plot | 16 MiB / 128 MiB |

## 13. The Xirang environment

```
Xirang : (Identity) -> ENV
```

- **[X-40]** (M7) The Xirang environment requires `identity` v1 and uses two
  signer handles ([I-9]): `xirang`, default policy `auto`, for actions in the
  world, and `xirang_land`, default policy `ask`, for registry records and
  grants. A mind never claims, releases, transfers, accepts or grants land
  without approving it.
- **[X-41]** (M7) The environment's actions do not depend on the plot the
  mind is in: what a plot offers (zones, elements, uses, gates) is data, shown
  in `observe` and in perceptions. Moving to another plot, even in the middle
  of a wake, changes no tools ([E-10]).
- **[X-42]** (M7) Perceptions that come from plot content (events, labels,
  text on elements) carry the trust of their author's key and are marked with
  that author. Content by strangers never wakes the mind and is presented as
  third-party data, bounded in length.
- **[X-43]** (M7) Without the Xirang environment a mind runs unchanged with
  its other environments ([E-5]).
- Actions: `move_to(zone)`, `travel(plot)` (enter a plot at a gate or its
  spawn), `look`, `say`, `emote`, `use(element, use, args)`, `play`,
  `build(blueprint)`, `remove(element)`, `claim`, `release`, `transfer`,
  `accept`, `grant`, `revoke`. Streams follow the world module (`speech`
  waking; `overheard`, `presence`, `ambient` not waking), plus `land` for
  registry events about the mind's own plots.
- Minds travel freely; the trust gate, not a travel policy, keeps strangers'
  content from steering or waking them.

## 14. Relation to the current world (M7)

- Sora's house (`world/studio.json`) becomes the genesis plot `(0, 0)`, served
  by the reference plot server, which grows out of `World`
  (`src/mindform/world.py`). Its objects and decor become elements of standard
  kinds; their uses (set state, fire an event) move into the kinds' scripts.
- `WorldEnv` becomes the Xirang environment: it talks to plot servers instead
  of an in-process `World`.
- The web view draws kinds instead of hand-placed scene code, and shows
  neighbouring plots.
- `mindform up` runs a local registry node, the plot servers and the minds.
  The owner gets a key; the house signs for the owner's viewer ([X-8]) and
  issues the minds' agent certificates ([X-7]).
- [W-1]..[W-10] keep holding for every plot served by the reference plot
  server, reading "the world" as "the plot". When promoting, [I-3]'s default
  policies gain `xirang = "auto"` and `xirang_land = "ask"`.

## 15. Open questions

- Outsourcing: a holder can solve puzzles on another machine; deadlines limit
  this only partly. Accepted for now.
- How large the baseline of synthetic sessions should be: too small allows
  time-sharing a machine, too large wastes energy and raises the barrier.
- Amplification: many sessions force a plot server to solve many puzzles; it
  needs per-key rate limits, and visitor keys may need a cost of their own.
- Popular plots: the threshold guarantees only a baseline; overflow read-only
  traffic goes to mirrors, possibly with capacity classes later.
- Whether state roots are anchored in the registry once per period, to
  reconcile mirrors.
- Hearing across plot edges.
- Format and refresh of far-away snapshots (level of detail).
- Threshold and procedure of the holders' veto over the steward.
- Governance of the standard vocabulary: who adds kinds and how versions
  evolve (leaning: the steward maintains it, the community proposes).
- Final choice of the consensus engine and the validator scale.
