# Mindform specification

Mindform specifies how a persistent LLM agent, a **mind**, is put together from
three separable layers:

| Layer | Question | Spec |
|---|---|---|
| Root | What is a module, and how is a mind composed from modules? | [module.md](../packages/kit/spec/module.md) (shared by the three layers) |
| Internal | How does a mind persist, evolve and stay consistent? | [ontology.md](../packages/mind/spec/ontology.md), [organizer.md](../packages/mind/spec/organizer.md), [harness.md](../packages/mind/spec/harness.md), [codec.md](../packages/mind/spec/codec.md), [mind.md](../packages/mind/spec/mind.md), [design.md](../packages/mind/spec/design.md) |
| External | Which modules does the mind have and how does it interact with them? | [environment.md](../packages/kit/spec/environment.md), [perception.md](../packages/kit/spec/perception.md), [identity.md](../packages/mind/spec/identity.md), [computer.md](../packages/mind/spec/computer.md), [board.md](../packages/mind/spec/board.md), [library.md](../packages/mind/spec/library.md), [claude_code.md](../packages/mind/spec/claude_code.md), [xirang.md](../packages/xirang/spec/xirang.md) |
| Interaction | How are the mind and its modules shown to people, and how do people interact with them? | [world.md](../apps/house/spec/world.md), [voice_vision.md](../apps/house/spec/voice_vision.md), [presence.md](../apps/house/spec/presence.md) |

The layers depend on each other in that order, and the interfaces between them
are small:

- **modules** (time, the owner, other minds, a computer, a room, ...) push **perceptions** and expose **actions**;
- the mind's **context organizer** turns its ontology, the perceptions and its history into **segments**;
- the **harness** runs a tool loop over a replaceable **LLM backend**;
- the interaction layer consists of further modules (the mind's body in the shared world Xirang, voice,
  vision, the owner's presence in person) and of the owner's window into the world, whose viewers are thin
  clients.

## Where the spec lives

The spec is split along the packages of the repository (`docs/design/SPLIT.md`); each package owns the
statements its code implements, and its conformance tests sit next to it:

| Package | Spec | Prefixes | Tests |
|---|---|---|---|
| `packages/kit` (the module system, `mindform-kit`) | [module](../packages/kit/spec/module.md), [environment](../packages/kit/spec/environment.md), [perception](../packages/kit/spec/perception.md) | S, E, P | `packages/kit/kit_tests` |
| `packages/mind` (the reference mind, `mindform-mind`) | [ontology](../packages/mind/spec/ontology.md), [organizer](../packages/mind/spec/organizer.md), [harness](../packages/mind/spec/harness.md), [codec](../packages/mind/spec/codec.md), [mind](../packages/mind/spec/mind.md), [design](../packages/mind/spec/design.md), [definition](../packages/mind/spec/definition.md), [identity](../packages/mind/spec/identity.md), [computer](../packages/mind/spec/computer.md), [board](../packages/mind/spec/board.md), [library](../packages/mind/spec/library.md), [claude_code](../packages/mind/spec/claude_code.md) | N, O, H, T, M, G, D, I, C, B, L, K | `packages/mind/mind_tests` |
| `packages/xirang` (the open world, `xirang`) | [xirang](../packages/xirang/spec/xirang.md) | X | `packages/xirang/xirang_tests` |
| `apps/house` (the demo, `mindform-house`) | [world](../apps/house/spec/world.md), [voice_vision](../apps/house/spec/voice_vision.md), [presence](../apps/house/spec/presence.md) | W, V, R | `apps/house/house_tests` |

## Lean specification

Part of the spec is formalized in Lean 4 (`spec/lean/`, a lake project on core Lean, no Mathlib; the design is
`docs/design/M12.md`): the module system (`Mindform/Module.lean`), the definition language
(`Mindform/Definition.lean`), the canonical encoding and the signature domains (`Mindform/Canon.lean`) and
Xirang's registry state machine with the land rules (`Mindform/Xirang/Registry.lean`). Where a statement has a
Lean counterpart, the Lean is normative and the Markdown is its explanation; the parts without one (harness, LLM,
interaction, voice) stay Markdown plus conformance tests.

- **Links.** A statement that Lean specifies ends with `(Lean: Mindform.Plan.check, Mindform.Plan.order)`: the
  declarations (definitions and theorems) it is specified by, by full name, at least one of them a theorem;
  a statement that Lean only defines (no theorem says anything about it) links with `(Lean-def: ...)`.
  `tests/test_spec_coverage.py` checks offline that every linked name is declared in `spec/lean/**/*.lean` and
  that every `Lean:` link names a theorem; `lake build` is the real check.
- **Golden sets.** `lake exe golden <dir>` (`spec/lean/Golden.lean`) exports what the Lean definitions compute
  into `testdata/lean_golden/`, committed so the tests run without Lean: `modules_golden.json` (the static check
  of plans), `definition_golden.json` (programs evaluated to plans), `canon_golden.json` (canonical bytes,
  digests, domains) and `registry_golden.json` (a scripted log with every step's outcome and state digest). The
  Python packages and the node engine replay them: `kit_tests/test_lean_golden_canon.py`,
  `mind_tests/test_lean_golden_definition.py`, `xirang_tests/test_lean_golden_registry.py`,
  `house_tests/test_lean_golden_modules.py` (which also regenerates the sets when `lake` is installed) and
  `web/test/engine.test.ts`. A difference is settled in favour of Lean: the Python changes.
- **Checking.** `scripts/lean_check.sh` builds the project, regenerates the golden sets and compares them with
  the committed ones (`--update` rewrites them), and lists the axioms every theorem depends on; the acceptance
  of M12 runs it.

## Conventions

- Normative statements carry an id in brackets, e.g. **[E-3]**. Every id is
  covered by at least one conformance test, which carries the marker
  `@pytest.mark.spec("E-3")`. `tests/test_spec_coverage.py` fails if an id has
  no test, if a test names an id that does not exist, or if an id is defined
  twice.
- A package covers its own statements with its own tests. A statement that only
  a downstream package can test today (it needs the mind, or the house) is listed
  in that package's `spec/covered-downstream.txt`; the list may only shrink (a
  statement that gains a test in its own package must leave it, and a new
  statement cannot join it). It is what has to move before the package becomes a
  repository of its own.
- "must" is a requirement; "should" is a recommendation.
- Names in `code` refer to the reference implementation: `mindform.*` in
  `packages/kit/src`, `packages/mind/src` and `apps/house/src` (one namespace),
  `xirang.*` in `packages/xirang/src`.
- Drafts live in each package's `spec/draft/` and are not normative: [xirang](../packages/xirang/spec/draft/xirang.md)
  (Xirang after M7: service challenges and mirrors in M9, consensus and the holders' veto in M10, open
  questions; the M7 part is [xirang.md](../packages/xirang/spec/xirang.md)) and [streams](../packages/kit/spec/draft/streams.md)
  (module-to-module perception streams; after M8). A draft statement moves into its package's `spec/` when it
  is implemented and covered by a conformance test.
