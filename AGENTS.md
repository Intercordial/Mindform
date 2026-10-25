# Mindform — notes for coding agents

Mindform is a specification plus a reference implementation for persistent LLM
"minds" (心智体): an internal layer (ontology files, a data-driven context
organizer, a self-written tool loop over replaceable LLM backends), an external
layer (composable environment modules that push perceptions and expose
actions), and an interaction layer (a three.js world view and a desktop pet).
The demo embodies Sora Amano and partner characters (the character license Character
License, non-commercial fan work).

Product intent: `docs/PRODUCT.md`. Working rules and milestones:
`docs/instruction.md`. Decisions: `docs/DECISIONS.md`. Status: `docs/PROGRESS.md`.

## Layout

```
spec/                 normative spec; every [X-n] statement has a conformance test
src/mindform/
  rx.py               asyncio reactive core (overflow buffers, streams)
  perception.py       Perception, Trust, StreamSpec
  env/                environment modules: base (Env, ActionSpec), compose (⊕, functors), time, user, self, ...
  organizer.py        context organizer (policy = ontology/organizer.toml)
  harness.py          tool-calling loop of one wake
  mind.py             trust gate, inbox, wake scheduling, episodes
  llm/                backends: fake (tests), anthropic, deepseek; pricing
  journal.py          JSONL logs with secret redaction
  budget.py           global spend ledger with a hard cap
  assembly.py         builds a Mind from var/minds/<name>/
  cli.py              `mindform` command
  assets/             constitution.md (immutable), default organizer and mind config
prefab/<id>/          persona prefabs (ontology seed + prefab.toml)
tests/                unit, integration and tests/conformance/
scripts/accept_mN.py  milestone acceptance scripts (fake by default, --real for paid APIs)
web/                  three.js + three-vrm world view (TypeScript, Vite)
world/                room layout data shared by server and client
docs/                 design docs (docs/design/), reports (docs/reports/), decisions, progress
var/  runs/           runtime state and logs (gitignored)
```

## Commands

```
uv sync                                  # install
uv run pytest -q                         # all tests (offline, deterministic)
uv run ruff check src tests && uv run ruff format src tests
uv run python scripts/accept_m0.py       # milestone acceptance with the fake backend
bash -ic 'uv run python scripts/accept_m0.py --real'   # with real APIs (see "Keys" below)
uv run mindform birth sora               # create a mind from prefab/sora into var/minds/sora
uv run mindform run sora [--profile dev|demo|accept|test]
uv run mindform prompt-dump sora [--full|--raw]   # exact context + tools of the last LLM call
uv run mindform cost                     # real spend vs the cap
cd web && npm install && npm run build   # world view
```

## Conventions

- Python 3.12, asyncio only (no threads except to wrap blocking SDKs), type hints, small modules, KISS.
  Code, comments, README and spec in English; design docs, decisions and reports may be in Chinese.
- Environments never call `time.time()` / `asyncio.sleep` directly: use `ctx.clock` (tests use `ScaledClock`).
- Anything that ends up in a stable/semi segment must be deterministic (no timestamps, ids, unordered sets;
  `json.dumps(..., sort_keys=True)`); tools are sorted by name.
- Within a wake the transcript is append-only; assistant turns are replayed verbatim (thinking blocks).
- A new normative rule goes into `spec/` with an id and gets a test marked `@pytest.mark.spec("<id>")`.
- Tests use the fake backend; never call paid APIs from `pytest`.
- Conventional Commits. Commit only when asked or at logical steps of a milestone.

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
