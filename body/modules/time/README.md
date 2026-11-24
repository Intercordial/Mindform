# time

The time module. A Patchbay node.

| Port | Direction | Type | Content |
|---|---|---|---|
| `tick` | output | `application/json` | A heartbeat every `heartbeat_minutes`: `{"heartbeat": n, "now": "<ISO time>"}`. Sent with `flush`. |
| `alarm` | output | `application/json` | An alarm that is due: `{"id", "note", "at", "now"}`. |
| `set` | input | `application/json` | Sets or cancels an alarm. |

A `set` signal is one of:

- `{"id": "tea", "in": 600, "note": "..."}`: ring in 600 seconds.
- `{"id": "morning", "at": "2026-11-25T07:00:00+01:00", "note": "...", "repeat": "daily"}`: ring at a time.
  `repeat` is optional: `hourly`, `daily` or `weekly`.
- `{"id": "tea", "cancel": true}`: cancel.

Setting an alarm with an existing `id` replaces it. Alarms are kept in `alarms.json` in the data directory and
survive a restart; an alarm that came due while nobody was subscribed rings as soon as somebody is.

Settings (`[modules.time]`): `port`, `heartbeat_minutes`.
