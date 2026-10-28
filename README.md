# Mindform

Mindform is a specification and a reference implementation for persistent LLM agents, called *minds*.
The design separates three layers:

- **Internal.** A mind's ontology lives in files. A data-driven *context organizer* re-synthesizes
  the mind's context for every wake, and the mind can edit that organizer itself. A self-written tool loop
  runs over replaceable LLM backends, with explicit prompt-cache control.
- **External.** Environment modules can be composed: independent ones in parallel, dependent ones as
  functors. They push *perceptions* (every wake is a perception, the heartbeat included) and expose
  *actions*. The modules cover time, the owner, messaging between minds, a cryptographic identity, a
  sandboxed computer, voice and vision, and a body in **Xirang** (息壤), an open world of square plots that
  its residents hold, serve and build themselves.
- **Interaction.** The owner's window, a three.js / VRM view of the plots around the one in focus, in the
  browser, and an Electron desktop pet. Both render the same minds from the same event stream.

The demo is three minds embodying virtual characters, Sora Amano (the protagonist), Yui Shiraishi
and Nana Minase, who live in Sora's house (a studio and a spring garden), the genesis plot (0,0) of a
local Xirang world, next to an open meadow at (1,0). It is a non-commercial fan work under the
[the characters' license](https://example.org/character-license). It is unofficial and not affiliated
with the rights holder. The voices are generic Azure neural voices, not clones.

## Quick start (server)

```sh
./scripts/up.sh            # births the minds, builds the sandbox image and web view once, then starts
```

Then, on your laptop: `ssh -L 8770:localhost:8770 <server>` and open http://localhost:8770/ .
Only that port (the owner's window) is for browsers; the relay (8771), the Xirang registry node (8772) and the
plot server (8773) listen on 127.0.0.1. The terminal where `up.sh` runs is also a chat with Sora.
Desktop pet: see [pet/README.md](pet/README.md). The full guide is in Chinese: [docs/GUIDE.md](docs/GUIDE.md).

## Requirements

- Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 20+, Docker (for the sandbox), Chrome (optional,
  for screenshots in acceptance runs).
- API keys as environment variables, never in files: `ANTHROPIC_API_KEY_MAIN` (read explicitly; not
  `ANTHROPIC_API_KEY`), `DEEPSEEK_API_KEY`, `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION`. See `.env.example`.
- Character models (VRM) are not in the repository. See docs/GUIDE.md.

## Commands

```sh
uv run mindform birth <name>              # create a mind from prefab/<name>
uv run mindform up sora yui nana [--profile demo|dev|test] [--chat sora] [--world-port 8770]
    [--registry-port 8772] [--plot-port 8773] [--no-world]
uv run mindform run <name>                # a single mind in the terminal (no Xirang)
uv run mindform xirang plots | log [-n N] # the local Xirang registry: plots and holders, the record log
uv run mindform modules <name>            # a mind's composition (also the /modules page of the window)
uv run mindform prompt-dump <name>        # the exact context, cache breakpoints and tools of the last LLM call
uv run mindform episodes <name>           # what the mind perceived, thought and did, wake by wake
uv run mindform cost                      # real API spend vs the hard cap ($50, MINDFORM_BUDGET_USD)
uv run pytest -q                          # offline test suite (fake LLM backend)
uv run python scripts/accept_mN.py [--real]   # milestone acceptance (N = 0..8; 7 = Xirang)
```

## Layout

| Path | What |
|---|---|
| `packages/kit/` | The module system (`mindform-kit`): modules, signatures, functors, composition, module packages, and their foundations (reactive core, clocks, perceptions, key capabilities, canonical signatures). |
| `packages/mind/` | The reference mind (`mindform-mind`): organizer, harness, codec, kernel and definition, LLM backends (`llm/`), the mind's own modules (`env/`), identity and relay. |
| `packages/xirang/` | Xirang, the open world (`xirang`): registry, plot servers and clients, script host, the standard vocabulary of kinds (`std/`), and the module that gives a mind a body in it (`env.py`). |
| `apps/house/` | The demo (`mindform-house`): the house (`house.py`), the owner's window (`gateway.py`), XR, voice and vision, the `mindform` command and the module tools. |
| `spec/` | The index of the normative specification; each package keeps its own part in its `spec/` (Xirang: `packages/xirang/spec/xirang.md`). Every numbered statement (`[W-3]`, `[X-20]`, ...) has a conformance test. |
| `world/` | The world instance: the owner's plot templates (`plots/`). |
| `prefab/` | Persona prefabs (Chinese souls and charters) for Sora, Yui and Nana. |
| `web/`, `pet/` | The owner's window in the browser and the Electron desktop pet. |
| `sandbox/` | The image of the minds' computer. |
| `docs/` | Spec seeds, the user guide, design per milestone (Xirang: `docs/design/M7.md`), decisions, reports. |
