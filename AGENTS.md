# Mindform — notes for coding agents

Mindform is a specification plus a reference implementation for persistent LLM
"minds" (心智体): an internal layer (ontology files, a data-driven context
organizer, a self-written tool loop over replaceable LLM backends), an external
layer (composable modules that push perceptions and expose actions), and an
interaction layer (a three.js world view and a desktop pet). The demo embodies
Sora Amano and partner characters (the characters' license, non-commercial
fan work).

The repository is `Intercordial/Mindform` (private; the organization Intercordial, 心际穿越, is the user's). It
is one uv workspace of four packages with enforced boundaries (`docs/design/SPLIT.md`); each may later become a
repository of its own.

Spec seeds (the user's own documents the spec grows from: product intent, modules, Xirang, XR support, art style):
`docs/SPEC-SEED/`, starting with `docs/SPEC-SEED/PRODUCT.md`. The normative spec (each package's `spec/`, indexed
by `spec/README.md`) wins where they differ. Decisions: `docs/DECISIONS.md`. Status: `docs/PROGRESS.md`.

## Layout

```
packages/kit/         mindform-kit: the module system (imports as mindform.*; may import nothing of the others)
  src/mindform/
    rx.py clock.py      asyncio reactive core (overflow buffers, streams, Coalescer); Clock, ScaledClock, ManualClock
    perception.py       Perception, Trust, Modality, StreamSpec; how outside text is quoted (quoted, one_line)
    module.py catalog.py  Module/Signature/Interface/Requirement, Tunable; functors, Catalog, Args, Services (by name)
    env/base.py env/compose.py  Module, ActionSpec, ModuleContext (legacy Env, EnvContext), Tier; composition
    packages.py modpkg.py modhost.py env/remote.py  module packages: manifests, loading, check results; signed
                        publish/install; the out-of-process host and RemoteEnv
    keys.py canon.py redact.py schema_check.py  Signer + caller-bound handles (policy ask by default);
                        canonical JSON + domain-separated signatures (ScopedSigner); log redaction; JSON schema check
  kit_tests/ spec/      module.md, environment.md, perception.md (+ covered-downstream.txt, draft/streams.md)
packages/mind/        mindform-mind: the reference mind (mindform.*; imports only the kit)
  src/mindform/
    organizer.py harness.py codec.py  context organizer (policy = ontology/organizer.toml); tool loop of one wake;
                        the action encoding (one "meta" call tool)
    mind.py kernel.py session.py history.py  trust gate, inbox, wakes, episodes, hot-plug; kernel members
    definition/         a mind's design as a program (R2): the fixed point of `def mind(me: Self) -> Mind`
    trial.py            trial runs of a proposed design on an isolated clone (nothing executed)
    assembly.py         the mind's own functors (BUILTINS) and build_mind; the house adds its own (house_catalog)
    env/                the mind's modules: time user self identity social computer board library claude_code
                        design (Redesign : Fn[Self, Env]) context (context@1)
    identity.py relay.py  the mind's key policy (DEFAULT_POLICY), birth checks, sealed codec; local message relay
    llm/ budget.py journal.py config.py genome.py ontology.py paths.py  backends, spend cap, JSONL logs, mind.toml,
                        legacy names, the mind's files; paths (REPO_ROOT, MINDFORM_ROOT / _HOME / _RUNS / _MODULES)
    assets/             constitution.md (immutable), default organizer and mind config
  modules/library/      a module package: the builtin library run out of process (library_remote)
  mind_tests/ spec/     ontology organizer harness codec mind design definition identity computer board library
                        claude_code (+ covered-downstream.txt)
packages/xirang/      xirang: Xirang (息壤), the world of plots (imports as xirang.*; imports only the kit);
                      the wire contract is docs/design/M7.md
  src/xirang/
    geometry.py sky.py records.py registry.py  plots; daylight; registry record grammar; Genesis and the state machine
    node.py regclient.py          RegistryNode (WebSocket, log, docs, snapshots, prober); RegistryClient (replica)
    vocab.py plotinfo.py assets.py std/  kinds (std/: the standard vocabulary, append-only); PlotInfo; asset packages
    script.py scriptworker.py     script host: atomic transactions over a QuickJS worker process
    protocol.py plotserver.py plotclient.py  plot protocol (signed actions, sessions, certs, TONES); servers; clients
    seed.py deps.py               local deployment (keys, genesis, records, seeding, certificates); XirangDeps
    env.py attention.py music.py  XirangEnv : (Identity) -> ENV, a mind's body; whom speech is for; play notation
  xirang_tests/ spec/   xirang.md (+ draft/xirang.md); xirang_tests/fixtures.py: a whole deployment
apps/house/           mindform-house: the demo (mindform.*; imports kit, mind and xirang); the `mindform` command
  src/mindform/
    house.py house_catalog.py  minds + relay + registry node + plot server + Gateway (`mindform up`); the house's
                        catalog: the mind's functors plus xirang, voice, glance, watch, presence
    gateway.py speech.py guard.py  the owner's window (viewer protocol v2 on /ws, TTS, tokens, asset proxy); Azure
    xr.py presence.py   the owner's XR body (XRHub); its pure logic (tracker, addressing [R-3], notes)
    env/voice.py env/vision.py env/presence.py  microphone; glance / watch; the owner in person
    cli.py report.py modcheck.py modsite.py  the command; composition report; module check; the module site
  house_tests/ spec/    world.md, voice_vision.md, presence.md; house_tests/bodies.py: minds' bodies over a deployment
tests/                the workspace's own checks: test_boundaries.py (who may import whom), test_spec_coverage.py
spec/README.md        the spec's index (which package owns which statements)
world/plots/          the world instance: house.json = (0,0) Sora's house, meadow.json = (1,0) (the house seeds them)
prefab/<id>/          persona prefabs (ontology seed + prefab.toml + mind.extra.toml)
scripts/              accept_m0..m11.py, accept_r1.py, accept_r2.py, accept_xr.py, accept_split1.py (fake by default,
                      --real for paid APIs; accept_m7 = Xirang), up.sh, world_mock.py, soak.py, smoke_llm.py
web/                  three.js + three-vrm owner's window (plots rendered by kind), pet page, modules page (Vite);
                      src/xr/ the WebXR mode (Vision Pro first); e2e/xr.mjs its IWER browser run
pet/                  Electron desktop pet (runs on the owner's laptop)
sandbox/              Dockerfile of the minds' computer
library/              the minds' library (catalog.json + texts; rebuilt by library/tools/build.py)
testdata/             test prefabs, module packages, golden reports, test keys (_test_only)
docs/                 SPEC-SEED/ (spec seeds), GUIDE (user guide, Chinese), design/, reports/, DECISIONS, PROGRESS
var/  runs/           runtime state and logs (gitignored); var/xirang (world), var/owner (owner key), var/minds
```

## Commands

```
uv sync                                  # install the workspace (all four packages, editable)
uv run pytest -q                         # all tests (offline, deterministic), boundaries and spec coverage included
uv run pytest -q packages/xirang/xirang_tests   # one package's tests (kit_tests, mind_tests, xirang_tests, house_tests)
uv run --isolated --package xirang --with pytest --with pytest-asyncio pytest -q packages/xirang/xirang_tests
                                         # ... with nothing but that package and its dependencies installed
MINDFORM_BROWSER=1 uv run pytest -q apps/house/house_tests/test_xr_browser.py   # opt-in XR browser test (~3 min)
uv run ruff check packages apps tests scripts conftest.py && uv run ruff format packages apps tests scripts conftest.py
uv run python scripts/accept_m0.py       # milestone acceptance with the fake backend (m0..m11; m7 = Xirang)
uv run python scripts/accept_split1.py   # the package boundaries: contracts, each package alone, the whole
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
- A new normative rule goes into the `spec/` of the package that implements it, with an id, and gets a test in
  that package's tests marked `@pytest.mark.spec("<id>")` (`tests/test_spec_coverage.py`).
- Package boundaries (`tests/test_boundaries.py`): kit imports nothing of the others; mind and xirang import only
  the kit and never each other; the house imports all three. Lazy imports count. A package imports only its
  declared dependencies. `mindform` is a namespace package: no `__init__.py` in `src/mindform/` or
  `src/mindform/env/`.
- Tests use the fake backend; never call paid APIs from `pytest`.
- Conventional Commits. Commit only when asked or at logical steps of a milestone.

Xirang (M7):

- The wire formats, limits and module interfaces are in `docs/design/M7.md` (records §18-§21 note where the code
  settled things); change that file first when a contract changes. Normative text: `packages/xirang/spec/xirang.md`.
- Every Xirang signature goes through a `canon.ScopedSigner` limited to its purposes (`canon.sign` takes nothing
  else); never sign raw bytes or pass a `Signer` around. A mind's handles come from `IdentityEnv.xirang_signers()`
  (`world`, `land`, `host`), the owner's from `seed.owner_signers`.
- Registry state changes only through `RegistryState.check/apply` (deterministic: replay gives the same state).
  Records are signed, submitted, then awaited with `RegistryClient.until_height` before the next one.
- Plot behaviour is scripts only (std kinds included, `packages/xirang/src/xirang/std/*.js`), run by
  `ScriptHost`; no second path in Python. Published std kinds never change: add `@N+1` (the vocabulary is append-only).
- The registry node (8772) and the plot server (8773) bind 127.0.0.1 (unless `--xirang-public`) and refuse
  browser Origins; only the Gateway (8770) faces browsers. Tests use port 0 and `xirang_tests/fixtures.py`; scripts
  deploy into their own root (`House._var`), never into the owner's `var/xirang`.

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
