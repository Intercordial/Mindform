# Mindform specification

Mindform specifies how a persistent LLM agent, a **mind**, is put together:

| Layer | Question | Spec |
|---|---|---|
| Root | What is a module, and how is a mind composed from modules? | [module.md](../packages/kit/spec/module.md) |
| Internal | How does a mind persist, evolve and stay consistent? | [ontology.md](../packages/mind/spec/ontology.md), [organizer.md](../packages/mind/spec/organizer.md), [harness.md](../packages/mind/spec/harness.md), [codec.md](../packages/mind/spec/codec.md), [mind.md](../packages/mind/spec/mind.md), [design.md](../packages/mind/spec/design.md) |
| External | Which modules does the mind have and how does it interact with them? | [environment.md](../packages/kit/spec/environment.md), [perception.md](../packages/kit/spec/perception.md), [identity.md](../packages/mind/spec/identity.md), [computer.md](../packages/mind/spec/computer.md), [board.md](../packages/mind/spec/board.md), [library.md](../packages/mind/spec/library.md), [claude_code.md](../packages/mind/spec/claude_code.md) |

- **modules** (time, the owner, other minds, a computer, ...) push **perceptions** and expose **actions**;
- the mind's **context organizer** turns its ontology, the perceptions and its history into **segments**;
- the **harness** runs a tool loop over a replaceable **LLM backend**.

The world the minds lived in (Atoll, formerly Xirang) and the interaction layer (the demo house: the owner's
window, voice, vision, presence) left for repositories of their own on 2026-11-06, with their specs. A new agent
protocol, built on the interaction graph (`docs/design/InteractionGraph.md`, a draft), is to replace the module and
environment statements here.

## Where the spec lives

| Package | Spec | Prefixes | Tests |
|---|---|---|---|
| `packages/kit` (the module system, `mindform-kit`) | [module](../packages/kit/spec/module.md), [environment](../packages/kit/spec/environment.md), [perception](../packages/kit/spec/perception.md) | S, E, P | `packages/kit/kit_tests` |
| `packages/mind` (the reference mind, `mindform-mind`) | [ontology](../packages/mind/spec/ontology.md), [organizer](../packages/mind/spec/organizer.md), [harness](../packages/mind/spec/harness.md), [codec](../packages/mind/spec/codec.md), [mind](../packages/mind/spec/mind.md), [design](../packages/mind/spec/design.md), [definition](../packages/mind/spec/definition.md), [identity](../packages/mind/spec/identity.md), [computer](../packages/mind/spec/computer.md), [board](../packages/mind/spec/board.md), [library](../packages/mind/spec/library.md), [claude_code](../packages/mind/spec/claude_code.md) | N, O, H, T, M, G, D, I, C, B, L, K | `packages/mind/mind_tests` |

## Lean specification

Part of the spec is formalized in Lean 4 (`spec/lean/`, a lake project on core Lean, no Mathlib): the module
system (`Mindform/Module.lean`), the definition language (`Mindform/Definition.lean`) and the canonical encoding
with the signature domains (`Mindform/Canon.lean`). Where a statement has a Lean counterpart, the Lean is
normative and the Markdown is its explanation.

- **Links.** A statement that Lean specifies ends with `(Lean: Mindform.Plan.check, Mindform.Plan.order)`: the
  declarations it is specified by, by full name, at least one of them a theorem; a statement that Lean only
  defines links with `(Lean-def: ...)`. `tests/test_spec_coverage.py` checks offline that every linked name is
  declared in `spec/lean/**/*.lean`; `lake build` is the real check.
- **Golden sets.** `lake exe golden <dir>` exports `modules_golden.json` and `definition_golden.json` into
  `testdata/lean_golden/`; `canon_golden.json` is committed but no longer exported here (its exporter moved to
  Atoll). Replayed by `kit_tests/test_lean_golden_canon.py`, `mind_tests/test_lean_golden_definition.py` and
  `mind_tests/test_lean_golden_identity.py`; `modules_golden.json` has no replaying test since the house left.
- **Checking.** `scripts/lean_check.sh` builds the project, regenerates the golden sets, compares them with the
  committed ones (`--update` rewrites them) and lists the axioms every theorem depends on.

## Conventions

- Normative statements carry an id in brackets, e.g. **[E-3]**. Every id is covered by at least one conformance
  test, which carries the marker `@pytest.mark.spec("E-3")`, or is listed in its package's `spec/untested.txt`.
  `tests/test_spec_coverage.py` fails if an id has neither, if a test names an id that does not exist, or if an
  id is defined twice.
- A package covers its own statements with its own tests. `spec/untested.txt` names exactly the statements
  without one: those the demo house used to test before it left (2026-11-06). The list may only shrink.
- "must" is a requirement; "should" is a recommendation.
- Names in `code` refer to the reference implementation: `mindform.*` in `packages/kit/src` and
  `packages/mind/src` (one namespace).
- Drafts live in each package's `spec/draft/` and are not normative: [streams](../packages/kit/spec/draft/streams.md)
  (module-to-module perception streams).
