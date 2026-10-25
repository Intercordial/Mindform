# Mindform

Mindform is a specification and a reference implementation for persistent LLM agents, called *minds*.
The design separates three layers:

- **Internal.** A mind's ontology lives in files. A data-driven *context organizer* re-synthesizes
  the mind's context for every wake, and the mind can edit that organizer itself. A self-written tool loop
  runs over replaceable LLM backends, with explicit prompt-cache control.
- **External.** Environment modules can be composed: independent ones in parallel, dependent ones as
  functors. They push *perceptions* (every wake is a perception, the heartbeat included) and expose
  *actions*. The modules cover time, the owner, messaging between minds, a cryptographic identity, a
  sandboxed computer, a shared 3D world, voice and vision.
- **Interaction.** A three.js / VRM studio in the browser and an Electron desktop pet. Both render the
  same minds from the same event stream.

The demo is three minds embodying virtual characters, Sora Amano (the protagonist), Yui Shiraishi
and Nana Minase, who live in a small studio. It is a non-commercial fan work under the
[the characters' license](https://example.org/character-license). It is unofficial and not affiliated
with the rights holder. The voices are generic Azure neural voices, not clones.

## Quick start (server)

```sh
./scripts/up.sh            # births the minds, builds the sandbox image and web view once, then starts
```

Then, on your laptop: `ssh -L 8770:localhost:8770 <server>` and open http://localhost:8770/ .
The terminal where `up.sh` runs is also a chat with Sora. Desktop pet: see [pet/README.md](pet/README.md).
The full guide is in Chinese: [docs/GUIDE.md](docs/GUIDE.md).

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
uv run mindform run <name>                # a single mind in the terminal (no shared world)
uv run mindform prompt-dump <name>        # the exact context, cache breakpoints and tools of the last LLM call
uv run mindform episodes <name>           # what the mind perceived, thought and did, wake by wake
uv run mindform cost                      # real API spend vs the hard cap ($50, MINDFORM_BUDGET_USD)
uv run pytest -q                          # offline test suite (fake LLM backend)
uv run python scripts/accept_mN.py [--real]   # milestone acceptance (N = 0..5)
```

## Layout

| Path | What |
|---|---|
| `spec/` | The normative specification. Every `[X-n]` statement has a conformance test. |
| `src/mindform/` | The runtime: organizer, harness, mind, environments (`env/`), LLM backends (`llm/`), relay, world, identity, speech. |
| `prefab/` | Persona prefabs (Chinese souls and charters) for Sora, Yui and Nana. |
| `web/`, `pet/` | The browser studio and the Electron desktop pet. |
| `sandbox/` | The image of the minds' computer. |
| `docs/` | Product, instructions, design per milestone, decisions, reports. |
