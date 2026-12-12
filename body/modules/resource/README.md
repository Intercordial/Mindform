# resource

The resource module. A Patchbay node that keeps account of what the mind's agent consumes, and of the limits of the
subscription it runs on, when it runs on one (an API key has none).

| Port | Direction | Type | Content |
|---|---|---|---|
| `agent` | input | `application/json` | What the mind's node reports of its agent (the mind's output `agent`): each turn, and the provider's limits. |
| `ask` | input | `application/json` | `{}`. Answered on `usage`. |
| `set` | input | `application/json` | Sets or cancels an alert. |
| `usage` | output | `application/json` | The answer to `ask`. |
| `alert` | output | `application/json` | An alert has come true. |

A `usage` signal holds:

- `billing`: what the agent's turns are billed to, as the last turn said: `"subscription"` (it logs in with the OAuth
  token of a Claude subscription, or, on Codex, to a ChatGPT subscription) or `"api"` (with an Anthropic or OpenAI API
  key, billed per token); `null` before a turn said.
- `limits`: what the provider last said of the subscription, unchanged, with times added in ISO form (`reported`,
  `resets`). `status` is `allowed`, `allowed_warning` or `rejected`. `unifiedWindows` holds each window that was
  reported (`five_hour`, `seven_day`, ...) with its `utilization`, a fraction of the window's limit, and its reset
  time. `null` until a turn has reported limits, and always on an API key, which has no windows.
- `own`: the mind's consumption over `last_hour`, `last_24h` and `last_7d`: `turns`, `cost_usd`, and the tokens
  `input`, `output`, `cache_read`, `cache_write`.
- `days`: `turns`, `cost_usd` and `output` tokens for each of the last 14 days with turns (days of the owner's
  time zone, which the kernel gives its modules; so are the ISO times).
- `alerts`: the alerts that are set.

`cost_usd` is what the tokens would cost at list price; a subscription is not billed by it, an API key is. Codex tells
no cost: on it `cost_usd` is always 0, and an alert on consumption has to be set on tokens (`"own": "output"`). The
limits of a ChatGPT subscription come in the same shape, their windows named by their length. When the
turns go from one to the other, the limits reported before are dropped; on an API key, alerts on a window never ring
(set one on `own` `cost_usd` instead). The node learns only
what the mind's node reports: the limits are as of the last turn that reported them, and they count everything
that uses the subscription, not only this mind.

When a limit refuses the agent (`status` `rejected`), the kernel itself rests until the rejected window resets
before it tries again (it keeps the same report); the alert `status` waits for the mind with the rest.

A `set` signal is one of:

- `{"id": "week", "window": "seven_day", "above": 0.8}`: the utilization of a window reaches 0.8.
- `{"id": "day", "own": "cost_usd", "hours": 24, "above": 20}`: the mind's own consumption over the last 24 hours
  reaches 20. `own` is `cost_usd`, `turns`, `input`, `output`, `cache_read` or `cache_write`; `hours` defaults to 24.
- `{"id": "week", "cancel": true}`: cancel.

An alert rings once when its value reaches `above`: an `alert` signal with the alert and its `value`. It rings
again only after the value has fallen below `above` (a window was reset, or the hours have passed). Alerts are
checked when the mind's node reports and when the node is asked. Besides the alerts that are set, an `alert` with
`"id": "status"` is sent whenever the provider's `status` changes.

Settings (`[modules.resource]`): `port`, `alerts` (alerts to set at the first start, in the form of `set` signals).
Turns, the last limits and the alerts are kept in the data directory.
