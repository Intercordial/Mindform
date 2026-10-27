# Mindform — notes for coding agents

Mindform is a specification plus a reference implementation for persistent LLM
"minds" (心智体): an internal layer (ontology files, a data-driven context
organizer, a self-written tool loop over replaceable LLM backends), an external
layer (composable modules that push perceptions and expose actions), and an
interaction layer (a three.js world view and a desktop pet). The demo embodies
Sora Amano and partner characters (the characters' license, non-commercial
fan work).

Spec seeds (the user's own documents the spec grows from: product intent, Xirang, XR support, art style):
`docs/SPEC-SEED/`, starting with `docs/SPEC-SEED/PRODUCT.md`. The normative spec in `spec/` wins where they
differ. Decisions: `docs/DECISIONS.md`. Status: `docs/PROGRESS.md`.

## Layout

```
spec/                 normative spec; every [ID-n] statement has a conformance test (tests/conformance/); draft/ = later
src/mindform/
  rx.py clock.py      asyncio reactive core (overflow buffers, streams, Coalescer); Clock, ScaledClock, ManualClock
  perception.py       Perception, Trust, Modality, StreamSpec
  module.py catalog.py kernel.py report.py  module system (M8): Module/Signature, functors, kernel members, report
  env/                modules (the package keeps its name `env/`):
    base.py compose.py   Module, ActionSpec, ModuleContext (legacy aliases Env, EnvContext); parallel composition and functor dependencies
    time.py user.py self.py   heartbeat/alarms; owner chat (CLI); the mind's own files
    identity.py social.py     key capabilities (Signer handles, scoped Xirang signers); signed+encrypted messaging
    computer.py               Docker sandbox (all file ops inside the container)
    xirang.py                 Xirang : (Identity) -> ENV: body and senses in Xirang (move_to, travel, use, build, land)
    voice.py vision.py        microphone utterances; glance / watch (both through the Gateway)
    presence.py               the owner visiting in person (WebXR, through the Gateway): near / attention / gesture
    board.py library.py           shared project board; public-domain library with bookmarks
    claude_code.py                the owner's Claude Code CLI as a restricted headless contractor
    design.py                     Redesign : Fn[Self, Env] — show / propose / trial / commit / rollback of the definition
  xirang/             Xirang (息壤), the world of plots; the wire contract is docs/design/M7.md:
    canon.py geometry.py sky.py   canonical JSON, digests, domain-separated signatures, ScopedSigner; plots; daylight
    records.py registry.py        registry record grammar; Genesis and the deterministic state machine
    node.py regclient.py          RegistryNode (WebSocket, log, docs, snapshots, prober); RegistryClient (replica)
    vocab.py plotinfo.py assets.py  kinds and the std vocabulary (append-only); PlotInfo, snapshots; asset packages
    script.py scriptworker.py     script host: atomic transactions over a QuickJS worker process
    protocol.py plotserver.py plotclient.py  plot protocol (signed actions, sessions, certs); PlotServer; PlotClient
    seed.py deps.py               local deployment (keys, genesis, records, seeding, certificates); XirangDeps
  organizer.py        context organizer (policy = ontology/organizer.toml)
  harness.py          tool-calling loop of one wake
  definition/         a mind's design as a program (R2): the mind is the fixed point of `def mind(me: Self) -> Mind`
    syntax.py types.py check.py eval.py   Python subset (parsed, never run); types with Fn and width subtyping; plans
    bounds.py operator.py runtime.py      the operator's bounds; operator(me) from mind.toml; plan -> member table
    store.py edit.py designer.py interface.py  versions, blobs, M6 migration; short edits; the mind's side; mind v1
  trial.py            trial runs of a proposed design on an isolated clone (nothing executed)
  codec.py schema_check.py  the action encoding (one "meta" call tool, the only one since R2) and the schema checker
  genome.py config.py legacy names (world -> xirang) and Tunable; mind.toml (legacy env names migrated on load)
  music.py            melody notation for xirang.play
  mind.py             trust gate, inbox, wake scheduling, episodes, hot-plug at wake boundaries
  llm/                backends: fake (tests), anthropic, deepseek; router; pricing
  identity.py relay.py  Signer + sealed codec; local message relay
  gateway.py speech.py  the owner's window: viewer protocol v2 on /ws, TTS audio, tokens, asset proxy; Azure speech
  xr.py presence.py   the owner's XR body in the Gateway (XRHub: xr_pose / point / gesture, telemetry under runs/xr,
                      reload); its pure logic (tracker, addressing [R-3], notes)
  house.py            minds + relay + registry node + plot server + Gateway in one process (`mindform up`)
  journal.py budget.py  JSONL logs with redaction; global spend ledger with a hard cap
  assembly.py cli.py  builds minds from var/minds/<name>/; the `mindform` command
  assets/             constitution.md (immutable), default organizer and mind config
prefab/<id>/          persona prefabs (ontology seed + prefab.toml + mind.extra.toml)
tests/                unit, integration, conformance tests; tests/xirang/ (fixtures.xirang_world: a whole deployment)
scripts/              accept_m0..m8.py, accept_r1.py, accept_r2.py, accept_xr.py (fake by default, --real for paid APIs;
                      accept_m7 = Xirang), up.sh,
                      world_mock.py (a mock Gateway speaking viewer protocol v2), soak.py, smoke_llm.py
web/                  three.js + three-vrm owner's window (plots rendered by kind), pet page, modules page (Vite);
                      src/xr/ the WebXR mode (Vision Pro first); e2e/xr.mjs its IWER browser run
pet/                  Electron desktop pet (runs on the owner's laptop)
sandbox/              Dockerfile of the minds' computer
world/                plots/ (templates: house.json = (0,0) Sora's house, meadow.json = (1,0)); vocab/std/ (kinds + .js)
library/              the minds' library (catalog.json + texts; rebuilt by library/tools/build.py)
docs/                 SPEC-SEED/ (spec seeds), GUIDE (user guide, Chinese), design/, reports/, DECISIONS, PROGRESS
var/  runs/           runtime state and logs (gitignored); var/xirang (world), var/owner (owner key), var/minds
```

## Commands

```
uv sync                                  # install
uv run pytest -q                         # all tests (offline, deterministic)
MINDFORM_BROWSER=1 uv run pytest -q tests/test_xr_browser.py   # opt-in XR browser test (IWER, headless Chromium, ~3 min)
uv run ruff check src tests && uv run ruff format src tests
uv run python scripts/accept_m0.py       # milestone acceptance with the fake backend (m0..m8; m7 = Xirang)
bash -ic 'uv run python scripts/accept_m7.py --real'   # with real APIs (keys come from ~/.bashrc)
./scripts/up.sh                          # the demo: three minds in Xirang + the owner's window (+ terminal chat)
docker build -t mindform-sandbox:0.1 sandbox/   # the sandbox image (up.sh does it once)
uv run mindform birth sora               # create a mind from prefab/sora into var/minds/sora
uv run mindform run sora [--profile dev|demo|accept|test]   # single mind, no Xirang
uv run mindform up sora yui nana [--chat sora] [--host 127.0.0.1] [--world-port 8770] [--relay-port 8771]
    [--registry-port 8772] [--plot-port 8773] [--xirang-public] [--tailscale] [--allow-host NAME] [--no-world]
uv run mindform xirang plots | log [-n N]   # read-only views of var/xirang (registry state, registry log)
uv run mindform modules sora [--json]    # composition report (also /modules under `mindform up`)
uv run mindform design sora [--version N]   # the definition a mind is the fixed point of, and its history
uv run mindform prompt-dump sora [--full|--raw]   # exact context + tools of the last LLM call
uv run mindform cost                     # real spend vs the cap
cd web && npm install && npm run build   # owner's window; ?offline renders world/plots without a server
```

## Conventions

- Python 3.12, asyncio only (no threads except to wrap blocking SDKs), type hints, small modules, KISS.
  Code, comments, README and spec in English; design docs, decisions and reports may be in Chinese.
- Modules (and the Xirang hosts) never call `time.time()` / `asyncio.sleep` directly: use the injected clock
  (`ctx.clock`; tests use `ScaledClock`, or `ManualClock` with `await clock.advance(s)`).
- Anything that ends up in a stable/semi segment must be deterministic (no timestamps, ids, unordered sets;
  `json.dumps(..., sort_keys=True)`); tools are sorted by name.
- Within a wake the transcript is append-only; assistant turns are replayed verbatim (thinking blocks).
- A new normative rule goes into `spec/` with an id and gets a test marked `@pytest.mark.spec("<id>")`.
- Tests use the fake backend; never call paid APIs from `pytest`.
- Conventional Commits. Commit only when asked or at logical steps of a milestone.

Xirang (M7):

- The wire formats, limits and module interfaces are in `docs/design/M7.md` (records §18-§21 note where the code
  settled things); change that file first when a contract changes. Normative text: `spec/xirang.md`.
- Every Xirang signature goes through a `canon.ScopedSigner` limited to its purposes (`canon.sign` takes nothing
  else); never sign raw bytes or pass a `Signer` around. A mind's handles come from `IdentityEnv.xirang_signers()`
  (`world`, `land`, `host`), the owner's from `seed.owner_signers`.
- Registry state changes only through `RegistryState.check/apply` (deterministic: replay gives the same state).
  Records are signed, submitted, then awaited with `RegistryClient.until_height` before the next one.
- Plot behaviour is scripts only (std kinds included, `world/vocab/std/*.js`), run by `ScriptHost`; no second
  path in Python. Published std kinds never change: add `@N+1` (the vocabulary is append-only).
- The registry node (8772) and the plot server (8773) bind 127.0.0.1 (unless `--xirang-public`) and refuse
  browser Origins; only the Gateway (8770) faces browsers. Tests use port 0 and `tests/xirang/fixtures.py`; scripts deploy into their
  own root (`House._var`), never into the owner's `var/xirang`.

## Working rules

- The user answers design questions but does not review code. Ask only at real decision points, with
  AskUserQuestion: 2-4 options, the recommended one first and marked "(Recommended)", each with its consequences
  spelled out. Batch questions. Other choices: take the sensible default and record it in `docs/DECISIONS.md`
  (date, question, choice, reason, how to revert).
- Per milestone: a design in `docs/design/Mx.md`; the implementation with tests; an acceptance script
  `scripts/accept_mx.py` (fake backend by default, `--real` once with paid APIs, logs in `runs/`); an independent
  review at the end (a fresh reviewer given the code, not your conclusions), with the real findings fixed; a short
  report in `docs/reports/Mx.md` (what it does, how to run it, acceptance results, API spend, known issues,
  decisions the user needs to make). The next milestone starts only when the acceptance passes.
- Keep `docs/PROGRESS.md` current (milestone, done, next, known issues), so work can resume after an interruption.

## Hard constraints

- Never write API keys, private keys, OAuth tokens or real IPs into the repo or logs. Code reads keys from
  environment variables only; `.env.example` holds fake placeholders; test keys live in `testdata/` with a
  `_test_only` suffix. The journal redacts known secret values.
- Anthropic: read `ANTHROPIC_API_KEY_MAIN` explicitly and pass it as `api_key`; never rename/export it as
  `ANTHROPIC_API_KEY`. Keys are loaded by the user's `~/.bashrc`, so run real calls via `bash -ic '...'`.
- Budget: hard cap $50 total (`MINDFORM_BUDGET_USD`), enforced by `budget.Ledger` before every real call.
- Sora Amano related model files and images never enter the repo (`assets/models/` is gitignored); follow the
  the characters' license and model authors' terms; non-commercial; never clone Saki Fujita's voice.
- Computer operation happens only inside the sandbox; no sudo, no host configuration changes, no access to
  `~/vault`.
- Publish nothing (no push beyond the private `Intercordial/Mindform` remote, no posts, uploads or public relays)
  without the user's consent.
- Do not work inside `/data/eidopsyche` or `~/vault` (other projects' rules, plaintext credentials).
