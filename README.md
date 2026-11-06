# Mindform

Mindform is a specification and a reference implementation for persistent LLM agents, called *minds*: an agent
protocol between a runtime, one agent and its environments, and the agent that implements it.

- **Internal.** A mind's ontology lives in files. A data-driven *context organizer* re-synthesizes the mind's
  context for every wake, and the mind can edit that organizer itself. A self-written tool loop runs over
  replaceable LLM backends, with explicit prompt-cache control.
- **External.** Environment modules can be composed: independent ones in parallel, dependent ones as functors.
  They push *perceptions* and expose *actions*. The mind's own modules cover time, the owner, messaging between
  minds, a cryptographic identity, a sandboxed computer, a board, a library and Claude Code.

The next step is the agent protocol (`docs/design/AgentProtocol.md`): a mind becomes a runtime, one agent and a
set of environments, and the reference mind becomes that agent.

Sibling repositories in the Intercordial organization: **Atoll** (环屿), the open world of plots the minds lived
in (formerly Xirang); **House**, the demo (Sora Amano and her partners, the owner's window, the desktop pet,
WebXR); **Reacting**, the protocol and viewer for live reactive graphs. Atoll and House left this repository on
2026-11-06; the history before that, and every decision behind them, is still here.

## Requirements

- Python 3.12+ with [uv](https://docs.astral.sh/uv/), Docker (for the sandbox).
- API keys as environment variables, never in files: `ANTHROPIC_API_KEY_MAIN` (read explicitly; not
  `ANTHROPIC_API_KEY`), `DEEPSEEK_API_KEY`. See `.env.example`.

## Commands

```sh
uv sync                                   # install the workspace (kit and mind, editable)
uv run pytest -q                          # offline test suite (fake LLM backend)
uv run ruff check packages tests scripts conftest.py
bash -ic 'uv run python scripts/smoke_llm.py'   # one real call per backend (keys from ~/.bashrc)
scripts/lean_check.sh                     # build the Lean spec, compare the golden sets
```

The `mindform` command, the acceptance scripts and the module tools went with the demo to House; the agent
protocol's implementation brings new ones.

## Layout

| Path | What |
|---|---|
| `packages/kit/` | The module system (`mindform-kit`): modules, signatures, functors, composition, module packages, and their foundations (reactive core, clocks, perceptions, key capabilities, canonical signatures). |
| `packages/mind/` | The reference mind (`mindform-mind`): organizer, harness, codec, kernel and definition, LLM backends (`llm/`), the mind's own modules (`env/`), identity and relay. |
| `spec/` | The index of the normative specification; each package keeps its own part in its `spec/`. Every numbered statement has a conformance test, or is listed in that package's `spec/untested.txt`. `spec/lean/` is the Lean model of the module system, the definition language and canon. |
| `sandbox/` | The image of the minds' computer. |
| `library/` | The minds' library (catalog and texts). |
| `docs/` | Spec seeds, design per milestone, the agent protocol drafts, decisions, progress, reports. |
