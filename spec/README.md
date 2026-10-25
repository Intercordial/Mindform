# Mindform specification

Mindform specifies how a persistent LLM agent, a **mind**, is put together from
three separable layers:

| Layer | Question | Spec |
|---|---|---|
| Internal | How does a mind persist, evolve and stay consistent? | [ontology.md](ontology.md), [organizer.md](organizer.md), [harness.md](harness.md), [mind.md](mind.md) |
| External | What is the mind's environment and how does it interact with it? | [environment.md](environment.md), [perception.md](perception.md) |
| Interaction | How are the mind and its environments shown to people? | [interaction.md](interaction.md) (M4+) |

The layers depend on each other in that order, and the interfaces between them
are small: environments push **perceptions** and expose **actions**; the mind's
**context organizer** turns its ontology, the perceptions and its history into
**segments**; the **harness** runs a tool loop over a replaceable **LLM backend**.

## Conventions

- Normative statements carry an id in brackets, e.g. **[E-3]**. Every id is
  covered by at least one conformance test, which carries the marker
  `@pytest.mark.spec("E-3")`. `tests/conformance/test_spec_coverage.py` fails
  if an id has no test.
- "must" is a requirement; "should" is a recommendation.
- Names in `code` refer to the reference implementation in `src/mindform/`.
