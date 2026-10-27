# Mindform specification

Mindform specifies how a persistent LLM agent, a **mind**, is put together from
three separable layers:

| Layer | Question | Spec |
|---|---|---|
| Root | What is a module, and how is a mind composed from modules? | [module.md](module.md) (shared by the three layers) |
| Internal | How does a mind persist, evolve and stay consistent? | [ontology.md](ontology.md), [organizer.md](organizer.md), [harness.md](harness.md), [codec.md](codec.md), [mind.md](mind.md), [design.md](design.md) |
| External | Which modules does the mind have and how does it interact with them? | [environment.md](environment.md), [perception.md](perception.md), [identity.md](identity.md), [computer.md](computer.md), [board.md](board.md), [library.md](library.md), [claude_code.md](claude_code.md), [xirang.md](xirang.md) |
| Interaction | How are the mind and its modules shown to people, and how do people interact with them? | [world.md](world.md), [voice_vision.md](voice_vision.md), [presence.md](presence.md) |

The layers depend on each other in that order, and the interfaces between them
are small:

- **modules** (time, the owner, other minds, a computer, a room, ...) push **perceptions** and expose **actions**;
- the mind's **context organizer** turns its ontology, the perceptions and its history into **segments**;
- the **harness** runs a tool loop over a replaceable **LLM backend**;
- the interaction layer consists of further modules (the mind's body in the shared world Xirang, voice,
  vision, the owner's presence in person) and of the owner's window into the world, whose viewers are thin
  clients.

## Conventions

- Normative statements carry an id in brackets, e.g. **[E-3]**. Every id is
  covered by at least one conformance test, which carries the marker
  `@pytest.mark.spec("E-3")`. `tests/conformance/test_spec_coverage.py` fails
  if an id has no test, if a test names an id that does not exist, or if an
  id is defined twice.
- "must" is a requirement; "should" is a recommendation.
- Names in `code` refer to the reference implementation in `src/mindform/`.
- Drafts live in [draft/](draft/) and are not normative: [draft/xirang.md](draft/xirang.md)
  (Xirang after M7: service challenges and mirrors in M9, consensus and the holders' veto in M10, open
  questions; the M7 part is [xirang.md](xirang.md)) and [draft/streams.md](draft/streams.md)
  (module-to-module perception streams; after M8). A draft statement moves to `spec/` when it is
  implemented and covered by a conformance test.
