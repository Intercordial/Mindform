# Harness and LLM backends

```
LLMBackend.complete(segments, turns, tools, params) -> { text, tool_calls, usage, cost }
```

- **[H-1]** Backends are replaceable behind one interface; the reference
  implementation has a scripted fake backend (tests), DeepSeek and Anthropic.
- **[H-2]** Within a wake, the transcript is append-only: each step re-sends the
  same segments plus all previous assistant turns (replayed verbatim, including
  provider-specific blocks such as thinking) and tool results.
- **[H-3]** Tool definitions are generated from the composed environment's
  actions in sorted order. The tools that a request actually carried are
  recorded in the log, so advertised and actual tools can be compared.
- **[H-4]** Plain assistant text without a tool call is inner monologue: it is
  logged and kept in the episode, but never delivered to anyone. Everything
  outward goes through actions.
- **[H-5]** A wake ends when the model stops calling tools or when a step limit
  is reached.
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
