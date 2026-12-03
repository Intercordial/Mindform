# time

The time module. A Patchbay node.

| Port | Direction | Type | Content |
|---|---|---|---|
| `tick` | output | `application/json` | A heartbeat every `heartbeat_minutes`: `{"heartbeat": n, "now": "<ISO time>"}`. Sent with `flush`. |
| `alarm` | output | `application/json` | An alarm that is due: `{"id", "note", "at", "now"}`. One that rings more than a minute late (the computer slept, the module was down) adds `"late": true` and `"late_seconds"`; a repeating one also `"missed"`: how many more of its times passed meanwhile (it rings once, not once for each). |
| `set` | input | `application/json` | Sets or cancels an alarm. |
| `pace` | input | `application/json` | Sets how often the heartbeat comes. |

A `set` signal is one of:

- `{"id": "tea", "in": 600, "note": "..."}`: ring in 600 seconds.
- `{"id": "morning", "at": "2026-11-25T07:00:00+01:00", "note": "...", "repeat": "daily"}`: ring at a time.
  An `at` without an offset is the owner's time. `repeat` is optional: `hourly`, `daily` or `weekly`. A daily or
  weekly alarm keeps its time of day on the owner's clock: at seven over a change to or from summer time, and at
  seven in the owner's new time zone after `[owner] timezone` has changed.
- `{"id": "tea", "cancel": true}`: cancel.

Setting an alarm with an existing `id` replaces it. Alarms are kept in `alarms.json` in the data directory and
survive a restart; an alarm that came due while nobody was subscribed rings as soon as somebody is.

A `pace` signal is one of:

- `{"minutes": 45}`: a heartbeat every 45 minutes.
- `{"minutes": 45, "quiet": {"window": "23:00-07:00", "minutes": 180}}`: every 45 minutes, but every 180 inside the
  daily window (the owner's time).
- `{"reset": true}`: back to `heartbeat_minutes` of the settings.

The pace is kept in `pace.json` in the data directory and survives a restart; it overrides `heartbeat_minutes`.
A new pace counts from the last heartbeat: a heartbeat comes as soon as the new period since the last has passed.

Settings (`[modules.time]`): `port`, `heartbeat_minutes` (the pace until one is set).

Local time is the owner's: the kernel starts its modules with `TZ` set to `[owner] timezone` (and restarts them
when it changes), whatever the zone of the computer or the container. Every time the module reports (`now`, `at`) is
ISO 8601 with the offset.
