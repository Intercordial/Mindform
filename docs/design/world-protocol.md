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


## R1 additions: attention and barge-in (spec [V-5], [V-6])

The owner may keep the microphone on (hands-free) and is assumed to wear
headphones. Backward compatible: old clients send no `mode` (push-to-talk) and
ignore `speech_cut`.

Client → server:

| type | fields | meaning |
|---|---|---|
| `voice` | + `mode?: "ptt"\|"handsfree"` (default `"ptt"`) | how the segment was heard. Push-to-talk speech that names nobody goes to the mind in an ongoing conversation, else the host; hands-free speech that names nobody goes to the mind in an ongoing conversation, else nobody (every mind overhears it). Segments merged into one utterance count as hands-free only if all of them were |
| `barge_in` | — | hands-free with headphones: the owner started talking while speech audio was playing (the viewer has already stopped its own playback) |

Server → client:

| type | fields | meaning |
|---|---|---|
| `speech_cut` | `agent` | the line this character was saying was cut by the owner (barge-in): stop its speech audio (playing and queued) |

On `barge_in` the server takes the last `say` whose floor window (the line plus
the pause after it) contains the present; if there is none, nothing happens.
Otherwise it gives the rest of that floor back (unless another line is already
queued behind it), broadcasts `speech_cut`, and the next owner speech that
reaches that mind carries `note_for_mind` in its payload: "I was interrupted
while saying «…»; they may not have heard the rest." (the line clipped to 60
characters; once; only within two minutes of the cut). A line of the same mind
that was already waiting for the floor is not said; its `world.say` action
fails with "not said: …".

A mind is engaged when the owner addresses it (by voice, or typed: typed speech
that names nobody goes to the host and engages it) and stays engaged for 75 s
(`World(attention_window_s=…)`) after the last exchange: the owner speaking to
it, or its own `say`. The logic is `mindform.attention.Attention` (pure, clock
injected).

The viewer setting `headphones` (localStorage `mf.headphones`, default on):
with it on, hands-free keeps what it hears while her speech plays (there is no
echo to drop) and the owner talking over speech sends `barge_in`; with it off,
segments heard while speech audio played are dropped as probable echo, as
before.
