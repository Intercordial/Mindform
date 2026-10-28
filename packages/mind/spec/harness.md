# Harness and LLM backends

```
LLMBackend.complete(segments, turns, tools, params) -> { text, tool_calls, thinking, usage, cost }
turns: assistant turns, tool results, user turns (new context or perceptions), effort changes
```

An **activation** (a wake) is one tool loop started by perceptions. On the
interactive route consecutive activations continue one transcript, a
**session** (see [O-10]).

- **[H-1]** Backends are replaceable behind one interface; the reference
  implementation has a scripted fake backend (tests), DeepSeek and Anthropic.
- **[H-2]** Within a wake, the transcript is append-only: each step re-sends the
  same segments plus all previous assistant turns (replayed verbatim, including
  provider-specific blocks such as thinking) and tool results.
- **[H-3]** Tool definitions are generated from the composed environment's
  actions in sorted order. The tools that a request actually carried are
  recorded in the log, so advertised and actual tools can be compared.
- **[H-4]** A mind's inner monologue is its thinking (where the raw chain of
  thought is not available, the provider's summary of it); it is kept in the
  episode. Plain assistant text without a tool call is no channel: it is
  logged, but delivered to no one and not kept as a thought. Everything
  outward goes through actions.
- **[H-5]** An activation ends when the model stops calling tools, or when a
  guard stops it: its own cost cap (per route), the same calls with the same
  results three steps in a row, six steps in a row in which every tool result
  is an error, the global budget ([H-7]), or yielding to a more urgent
  activation ([M-8]). There is no fixed step limit unless the operator
  configures one.
- **[H-6]** Every LLM call is logged as one JSON line with the segments, the
  exact wire request, the raw response, usage, cost and latency. Known secret
  values are redacted before anything is written.
- **[H-7]** Real (paid) calls pass a global budget check before they are sent
  and are recorded in a shared ledger. Real calls are refused once spend
  reaches the cap minus a safety margin that covers requests already in
  flight, so the cap is never exceeded. A wake that hits the budget ends
  gracefully and keeps what it already did.
- **[H-8]** One wake uses one backend. The backend is chosen per wake by route:
  `interactive` when an owner perception arrived on an interactive stream,
  otherwise `background`.
- **[H-9]** Perceptions delivered in the middle of an activation are user
  content that follows the tool_result blocks of the step that just ran; they
  are never placed inside a tool_result block.
