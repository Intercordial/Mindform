# World protocol (draft, for M4)

The 3D world view is a thin client. The Python world environment module (M4)
owns the world model and runs a WebSocket server; browsers (and later the
Electron desktop pet) connect as viewers. All messages are JSON objects with a
`type` field, sent over one WebSocket at `/ws`.

## Layout data

The room is described by a data file (`world/studio.json`), read by both the
server and the client:

```json
{
  "id": "studio",
  "title": "Sora's studio",
  "zones":   [{"id": "desk", "label": "Computer desk", "pos": [x, 0, z], "face": [x, y, z]}],
  "objects": [{"id": "computer", "label": "Computer", "zone": "desk", "kind": "computer", "state": {}}],
  "spawn":   {"sora": "desk", "yui": "sofa", "nana": "bookshelf"}
}
```

Zone ids are what minds use in `world.move_to(zone)`. Zones: `desk` (computer),
`window`, `bookshelf`, `keyboard` (keyboard instrument), `sofa`, `center`.

## Server → client

| type | fields | meaning |
|---|---|---|
| `snapshot` | `layout`, `agents: [{id, name, model, zone, expression, status}]`, `objects: [{id, state}]`, `time: {iso, daylight: 0..1}` | full state on connect |
| `move` | `agent`, `to` (zone id) | walk to a zone |
| `look` | `agent`, `target` (zone/object/agent id or `"viewer"`) | turn head/body toward target |
| `say` | `agent`, `text`, `id` | speech bubble (and later TTS audio) |
| `emote` | `agent`, `expression` (`neutral\|happy\|sad\|angry\|surprised\|relaxed`), `gesture` (`none\|wave\|nod\|shake_head\|think\|bow\|cheer`) | facial expression and/or gesture |
| `status` | `agent`, `status` (`idle\|thinking\|speaking\|sleeping\|working`) | shown as an indicator; `working` when using the computer |
| `object` | `id`, `state` | object state change (e.g. computer screen text, window daylight) |
| `user_said` | `text`, `from` | echo of a viewer's message |
| `time` | `iso`, `daylight` | periodic time update (window lighting) |

## Client → server

| type | fields | meaning |
|---|---|---|
| `hello` | `role: "viewer"`, `name` | first message |
| `user_say` | `text` | the human speaks in the room |

Later (M5): audio and vision frames on separate binary channels.

## M5 additions: voice, vision, desktop pet

Voice recognition runs in the browser (Azure Speech JS SDK) with a short-lived
token issued by the server; the subscription key never leaves the server.
Speech synthesis runs on the server (Azure TTS REST) and is played by viewers.

HTTP:

| endpoint | meaning |
|---|---|
| `GET /voice/config` | `{"enabled": bool, "region": str, "token": str, "expires_in": s, "lang": "zh-CN", "phrases": [names…]}` (token valid ~10 min; `phrases` are recognition hints; `enabled=false` and no token when Azure is not configured) |
| `GET /audio/<id>.mp3` | synthesized speech, kept for a few minutes |

Client → server (in addition to `hello`, `user_say`):

| type | fields | meaning |
|---|---|---|
| `voice` | `text`, `final: true`, `lang?`, `offset_ms?` | one recognized utterance segment from the owner's microphone (only finals are sent) |
| `audio_on` | `enabled: bool` | this viewer wants synthesized speech (TTS) |
| `glance` | `source: "camera"\|"screen"`, `image: "data:image/jpeg;base64,..."` | the owner shows the minds one frame (button "让她看看"); JPEG, PNG or WebP, ≤4096 px a side, the whole data URL ≤1.5 MB; at most one every 3 s |
| `watch` | `enabled: bool` | start/stop continuous observation |
| `watch_frame` | `image` | one frame of continuous observation (sent ~every 30 s while enabled; at most one every 10 s is accepted) |

Server → client (in addition to the M4 messages):

| type | fields | meaning |
|---|---|---|
| `say` | + `audio?: "/audio/<id>.mp3"`, `duration_ms?` | the bubble's speech audio (only when some viewer has audio on) |
| `heard` | `text`, `from` | the owner's recognized speech, as it was passed to the minds |
| `watching` | `enabled: bool` | continuous observation state, so every viewer shows it (also sent to a viewer whose request could not be honoured); it ends when the viewer that turned it on leaves |
| `error` | `error` | a request could not be honoured (e.g. a glance that was rate-limited or not an image) |

The `snapshot` also carries `transcript` (the last ≤40 `say` / `user_said` / `heard` items with `ts`) and
`watching`. Messages are limited to 2 MB. Viewers must be same-origin (the `Origin` header is checked); when the
server binds beyond localhost, every request needs `?token=…` once (turned into an httponly cookie). If several
viewers have audio on, each plays the speech.

Desktop pet: `pet.html?agent=sora&ws=ws://localhost:8770/ws` renders one
character from the same protocol (status, bubbles, speech audio with lip sync)
and offers push-to-talk and the glance button.

## M6 additions: areas, uses, instruments, ambient

See docs/design/M6.md §1 and §3. In short: the layout has `areas` and every zone
and object an `area`; zones may have an `instrument` (`piano`, `koto`); objects
may have `uses` (`{id, label, set?, event?}`). New server messages: `play`
(`agent`, `instrument`, `bpm`, `notes: [{t, d, midi}]` in beats, `duration_ms`,
`title`, `id`), `ambient` (`area`, `effect`, `text`); `say` may carry `tone`;
`object` may carry `event` (e.g. `feed`) and the acting `agent`; gestures add
`clap`, `stretch`, `dance`, `shy`, `laugh`. `watch_frame` is accepted every 3 s,
so the client can send a fresh frame with each thing the owner says.


## XR additions: the owner in person (WebXR)

See docs/design/XR.md §5–6 and spec/presence.md. A viewer in immersive mode
(WebXR, e.g. Vision Pro) reports the owner's head and deixis; the server turns
it into semantic perceptions for the minds' `presence` modules and into the
addressing of the owner's speech. Older servers ignore these message types.

Client → server:

| type | fields | meaning |
|---|---|---|
| `presence` | `xr: true`, `area` (area id), `pos: [x, y, z]` (head, metres, world space), `yaw` (radians, `atan2(fx, fz)`), `facing` (agent id or `null`) | the owner's head while immersed; sent on change (moved > 0.25 m, turned > 15°, `facing` or `area` changed), at most 4/s, a keep-alive every 5 s, and again after a reconnect |
| `presence` | `xr: false` | the owner left immersion |
| `point` | `target` (object id of the layout or agent id) | a pinch on a thing or a character ("this one"); travels as a note with the next thing said within 10 s |
| `gesture` | `kind: "wave"`, `to` (agent id or `null`) | a recognised hand gesture (only with hand tracking, `?hands=1`); `null`: whoever the owner faces, else the nearest in the area |
| `voice` | + `to?` (agent id), `by?: "pinch" \| "facing"` | the addressee of this segment and how the client chose it (pinch-and-hold on a character, or the character the head faced) |
| `xr_debug` | `event` (1–64 chars), `data` (any JSON) | telemetry from `?debug=1` pages; `event: "hello"` marks the connection as a debug page |

Server → client:

| type | fields | meaning |
|---|---|---|
| `heard` | + `to: [agent ids]` | the minds the utterance was addressed to (decided before it is broadcast); the snapshot transcript's `heard` items carry it too |
| `reload` | — | a new viewer build (`web/dist/index.html` changed); sent only to debug pages |

Rules on the server:

- **One body.** The first connection that sends a valid `presence` with
  `xr: true` owns the owner's body; others are ignored until it ends (that
  connection sends `xr: false`, disconnects, sends no valid `presence` for
  15 s, or the server stops). A silent owner is noticed even while its socket
  still looks open (a half-open connection after a network drop), so the
  page's next connection can take the body back. Only the owning connection
  may `point`, `gesture` or give `voice` hints.
- **Validation.** Numbers must be finite with |v| ≤ 100, `pos` exactly three
  numbers, `area` a known area id, `target` / `to` known ids (at most 64
  characters); an unknown `facing` counts as `null`. Anything malformed
  (including invalid JSON) is dropped; it never closes the connection.
- **Rate limits** (token buckets per connection, tokens per second / burst):
  `presence` 8 / 16 (`xr: false` is never limited), `point` 2 / 4, `gesture`
  2 / 4, `xr_debug` 5 / 30. Excess messages are dropped silently.
- **Addressing** of the owner's speech (typed or spoken; typed text has no
  hints): pinch target ∪ names, else names, else the faced character, else
  (with a body) the nearest character in the owner's area, else the host.
  An utterance made of several segments takes the strongest hint (the last
  pinch, else the last facing). Without a body every hint is ignored.
- **Presence perceptions** (`presence.near`, `presence.attention`,
  `presence.gesture`) carry no coordinates: arrival, leaving and area changes
  (stable for 1 s, naming the nearest zone of the area: "near" it within 2 m,
  else "a few metres from" it) go to every mind; close (≤ 1.8 m) / away
  (> 2.6 m), looking at a mind (facing it ≥ 2 s, at most every 30 s) and
  gestures (at most every 20 s per mind; the only ones that wake) go to the
  mind concerned.
- **Telemetry** is appended to `runs/xr/<YYYY-MM-DD>.jsonl` as
  `{ts, viewer, event, data}` (`viewer`: a short random id per connection;
  `data` over 16 KB has its long strings clipped, to 4096 characters, then
  2048, … down to 64, until it fits, else it is replaced by
  `{"truncated": true, "bytes": n}`; at most 50 MB per day and 12.5 MB per
  viewer per day, with a warning in the server log the first time either is
  reached; day files older than 14 days are deleted; known secrets
  redacted). It is never forwarded to minds or other viewers. While a debug
  page is connected the server polls `index.html` every 2 s and sends
  `reload` once a changed build has settled.
