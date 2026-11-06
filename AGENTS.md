# Mindform — notes for coding agents

Mindform is a specification plus a reference implementation for persistent LLM "minds" (心智体): an internal layer
(ontology files, a data-driven context organizer, a self-written tool loop over replaceable LLM backends) and an
external layer (composable modules that push perceptions and expose actions). The next step is the agent protocol
(`docs/design/AgentProtocol.md`, with `AgentProtocol-notes.md`): a mind becomes a runtime, one agent and a set of
environments, and the reference mind becomes that agent. Breaking changes are expected.

The repository is `Intercordial/Mindform` (private; the organization Intercordial, 心际穿越, is the user's): one uv
workspace of two packages, kit and mind. Sibling repositories (2026-11-06): `Intercordial/Atoll` (环屿, the open
world of plots, formerly 息壤 / Xirang; locally `/data/Atoll`), `Intercordial/House` (the demo: Sora Amano and her
partners, the owner's window, the desktop pet, WebXR; locally `/data/House`) and `Intercordial/Reacting` (the
protocol and viewer for live reactive graphs; locally `~/vault/assets/1-projects/Reacting`). Atoll and House
are snapshots taken from this repository at 1be60e0; their history and decisions up to then are here.

Spec seeds (the user's own documents the spec grows from): `docs/SPEC-SEED/PRODUCT.md`, `docs/SPEC-SEED/Module.md`.
The normative spec (each package's `spec/`, indexed by `spec/README.md`) wins where they differ. Decisions:
`docs/DECISIONS.md`. Status: `docs/PROGRESS.md`.
Company-level planning lives in the user's vault: `~/vault/assets/2-areas/Intercordial/`, a JSON Canvas board
(`约束与决定.canvas`) of constraints and decisions; its rules are in `Intercordial.md` there (card positions are the
user's: never move existing cards, put new ones in the 「待整理」 group). Follow `~/vault/AGENTS.md` inside the vault.

## Layout

```
packages/kit/         mindform-kit: the module system (imports as mindform.*; may import nothing of the mind)
  src/mindform/
    rx.py clock.py      asyncio reactive core (overflow buffers, streams, Coalescer); Clock, ScaledClock, ManualClock
    perception.py       Perception, Trust, Modality, StreamSpec; how outside text is quoted (quoted, one_line)
    module.py catalog.py  Module/Signature/Interface/Requirement, Tunable; functors, Catalog, Args, Services (by name)
    env/base.py env/compose.py  Module, ActionSpec, ModuleContext (legacy Env, EnvContext), Tier; composition
    packages.py modpkg.py modhost.py env/remote.py  module packages: manifests, loading, check results; signed
                        publish/install; the out-of-process host and RemoteEnv
    keys.py canon.py redact.py schema_check.py  Signer + caller-bound handles (policy ask by default);
                        canonical JSON + domain-separated signatures (ScopedSigner); log redaction; JSON schema check
  kit_tests/ spec/      module.md, environment.md, perception.md (+ untested.txt, draft/streams.md)
packages/mind/        mindform-mind: the reference mind (mindform.*; imports only the kit)
  src/mindform/
    organizer.py harness.py codec.py  context organizer (policy = ontology/organizer.toml); tool loop of one wake;
                        the action encoding (one "meta" call tool)
    mind.py kernel.py session.py history.py  trust gate, inbox, wakes, episodes, hot-plug; kernel members
    definition/         a mind's design as a program (R2): the fixed point of `def mind(me: Self) -> Mind`
    trial.py            trial runs of a proposed design on an isolated clone (nothing executed)
    assembly.py         the mind's own functors (BUILTINS) and build_mind
    env/                the mind's modules: time user self identity social computer board library claude_code
                        design (Redesign : Fn[Self, Env]) context (context@1)
    identity.py relay.py  the mind's key policy (DEFAULT_POLICY), birth checks, sealed codec; local message relay
    llm/ budget.py journal.py config.py genome.py ontology.py paths.py  backends, spend cap, JSONL logs, mind.toml,
                        legacy names, the mind's files; paths (REPO_ROOT, MINDFORM_ROOT / _HOME / _RUNS / _MODULES)
    assets/             constitution.md (immutable), default organizer and mind config
  modules/library/      a module package: the builtin library run out of process (library_remote)
  mind_tests/ spec/     ontology organizer harness codec mind design definition identity computer board library
                        claude_code (+ untested.txt)
tests/                the workspace's own checks: test_boundaries.py (who may import whom), test_spec_coverage.py
spec/README.md        the spec's index (which package owns which statements); spec/lean/ the Lean model (Module,
                      Definition, Canon; `lake exe golden <dir>`)
scripts/              smoke_llm.py (one real call per backend), lean_check.sh
sandbox/              Dockerfile of the minds' computer
testdata/             test prefabs, module packages, golden sets, test keys (_test_only), a small library (the
                      house's corpus is in House; MINDFORM_LIBRARY points the library module at one)
docs/                 SPEC-SEED/ (spec seeds), design/ (per milestone; AgentProtocol*, ModuleSystem.lean,
                      InteractionGraph, GraphSignals), reports/, DECISIONS, PROGRESS
var/  runs/           runtime state and logs (gitignored)
```

Some code still names the world (Xirang) it was written for: the kit's signature domains in `canon.py`,
`IdentityEnv.xirang_signers()`, mentions in `assembly.py`, `codec.py`, `mind.py`. They go in the agent protocol
rewrite; do not add new ones.

## Commands

```
uv sync                                  # install the workspace (kit and mind, editable)
uv run pytest -q                         # all tests (offline, deterministic), boundaries and spec coverage included
uv run pytest -q packages/mind/mind_tests   # one package's tests (kit_tests, mind_tests)
uv run --isolated --package mindform-kit --with pytest --with pytest-asyncio pytest -q packages/kit/kit_tests
                                         # ... with nothing but that package and its dependencies installed
uv run ruff check packages tests scripts conftest.py && uv run ruff format packages tests scripts conftest.py
bash -ic 'uv run python scripts/smoke_llm.py'   # real APIs (keys come from ~/.bashrc)
scripts/lean_check.sh                    # build spec/lean, regenerate and compare the golden sets, list axioms
docker build -t mindform-sandbox:0.1 sandbox/   # the sandbox image
```

## Conventions

- Python 3.12, asyncio only (no threads except to wrap blocking SDKs), type hints, small modules, KISS.
  Code, comments, README and spec in English; design docs, decisions and reports may be in Chinese.
- Modules never call `time.time()` / `asyncio.sleep` directly: use the injected clock (`ctx.clock`; tests use
  `ScaledClock`, or `ManualClock` with `await clock.advance(s)`).
- Anything that ends up in a stable/semi segment must be deterministic (no timestamps, ids, unordered sets;
  `json.dumps(..., sort_keys=True)`); tools are sorted by name.
- Within a wake the transcript is append-only; assistant turns are replayed verbatim (thinking blocks).
- A new normative rule goes into the `spec/` of the package that implements it, with an id, and gets a test in
  that package's tests marked `@pytest.mark.spec("<id>")` (`tests/test_spec_coverage.py`).
- Package boundaries (`tests/test_boundaries.py`): the kit imports nothing of the mind. Lazy imports count. A
  package imports only its declared dependencies. `mindform` is a namespace package: no `__init__.py` in
  `src/mindform/` or `src/mindform/env/`.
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
- Character content (Sora Amano and her partners: prefabs, models, images, voices) belongs to House and never
  enters this repository.
- Computer operation happens only inside the sandbox; no sudo, no host configuration changes.
- Publish nothing (no push beyond the private Intercordial remotes, no posts, uploads or public relays) without
  the user's consent.
- Do not work inside `/data/eidopsyche` (another project's rules).
