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
spec/                 normative spec; every [X-n] statement has a conformance test (tests/conformance/)
src/mindform/
  rx.py               asyncio reactive core (overflow buffers, streams, Coalescer)
  perception.py       Perception, Trust, Modality, StreamSpec
  env/                modules (the package keeps its name `env/` until M7 lands):
    base.py compose.py   Module, ActionSpec, ModuleContext (legacy aliases Env, EnvContext); parallel composition and functor dependencies
    time.py user.py self.py   heartbeat/alarms; owner chat (CLI); the mind's own files
    identity.py social.py     key capabilities (Signer handles); signed+encrypted messaging via the relay
    computer.py               Docker sandbox (all file ops inside the container)
    world.py voice.py vision.py   body in the shared world (studio + garden); microphone utterances; glance / watch
    board.py library.py           shared project board; public-domain library with bookmarks
    claude_code.py                the owner's Claude Code CLI as a restricted headless contractor
    design.py                     the Redesign functor: propose / dry-run / commit / rollback of the genome
  organizer.py        context organizer (policy = ontology/organizer.toml)
  harness.py          tool-calling loop of one wake
  codec.py schema_check.py  action encodings (native tools / one "meta" call tool) and the shared schema checker
  genome.py           the mind-changeable, versioned design (modules, tunables, codec, organizer); kernel bounds
  music.py            melody notation for world.play
  mind.py             trust gate, inbox, wake scheduling, episodes, hot-plug at wake boundaries
  llm/                backends: fake (tests), anthropic, deepseek; pricing
  identity.py relay.py  Signer + sealed codec; local message relay
  world.py speech.py  shared 3D studio server (viewer WebSocket, TTS audio, tokens); Azure speech helpers
  house.py            several minds + relay + world in one process (`mindform up`)
  journal.py budget.py  JSONL logs with redaction; global spend ledger with a hard cap
  assembly.py cli.py  builds minds from var/minds/<name>/; the `mindform` command
  assets/             constitution.md (immutable), default organizer and mind config
prefab/<id>/          persona prefabs (ontology seed + prefab.toml + mind.extra.toml)
tests/                unit, integration and conformance tests (Docker-based ones skip without the image)
scripts/              accept_m0..m5.py (fake by default, --real for paid APIs), up.sh, world_mock.py, smoke_llm.py
web/                  three.js + three-vrm studio and pet page (TypeScript, Vite)
pet/                  Electron desktop pet (runs on the owner's laptop)
sandbox/              Dockerfile of the minds' computer
world/                world layout (areas, zones, objects, uses) shared by server and client; ambient.json
library/              the minds' library (catalog.json + texts; rebuilt by library/tools/build.py)
docs/                 SPEC-SEED/ (spec seeds), GUIDE (user guide, Chinese), design/, reports/, DECISIONS, PROGRESS
var/  runs/           runtime state and logs (gitignored)
```

## Commands

```
uv sync                                  # install
uv run pytest -q                         # all tests (offline, deterministic)
uv run ruff check src tests && uv run ruff format src tests
uv run python scripts/accept_m0.py       # milestone acceptance with the fake backend (m0..m5)
bash -ic 'uv run python scripts/accept_m0.py --real'   # with real APIs (keys come from ~/.bashrc)
./scripts/up.sh                          # the demo: three minds + studio (+ terminal chat with Sora)
docker build -t mindform-sandbox:0.1 sandbox/   # the sandbox image (up.sh does it once)
uv run mindform birth sora               # create a mind from prefab/sora into var/minds/sora
uv run mindform run sora [--profile dev|demo|accept|test]   # single mind, no shared world
uv run mindform up sora yui nana [--chat sora] [--world-port 8770] [--host 127.0.0.1]
uv run mindform prompt-dump sora [--full|--raw]   # exact context + tools of the last LLM call
uv run mindform cost                     # real spend vs the cap
cd web && npm install && npm run build   # world view
```

## Conventions

- Python 3.12, asyncio only (no threads except to wrap blocking SDKs), type hints, small modules, KISS.
  Code, comments, README and spec in English; design docs, decisions and reports may be in Chinese.
- Modules never call `time.time()` / `asyncio.sleep` directly: use `ctx.clock` (tests use `ScaledClock`).
- Anything that ends up in a stable/semi segment must be deterministic (no timestamps, ids, unordered sets;
  `json.dumps(..., sort_keys=True)`); tools are sorted by name.
- Within a wake the transcript is append-only; assistant turns are replayed verbatim (thinking blocks).
- A new normative rule goes into `spec/` with an id and gets a test marked `@pytest.mark.spec("<id>")`.
- Tests use the fake backend; never call paid APIs from `pytest`.
- Conventional Commits. Commit only when asked or at logical steps of a milestone.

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
