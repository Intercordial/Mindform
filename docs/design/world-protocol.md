# World protocol (draft, for M4)

> **Historical.** This is the viewer protocol of the M4-M6 studio server (`World`, `world/studio.json`), kept as a
> record. Both were removed in M7, when the world became Xirang. The current protocols are in
> [M7.md](M7.md): §8.1, the viewer protocol v2 between the owner's window (the Gateway, `/ws`) and the browser or
> the pet, and §6, the plot protocol between plot servers and their clients. Do not implement against this file.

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

Since M7 this is the owner's window (`gateway.py`, viewer protocol v2): "the
server" below is the Gateway, `agent` is the browser's id of a character (its
key's fingerprint), `speech_cut` also carries `plot`, and only lines of the
house's own minds are cut. The floor lives on the plot server: the Gateway asks
it with the session request `cut {plot, key}` (allowed for the speaker's
operator only) to give the rest of the floor back and to drop the speaker's
waiting lines (they fail with `speech_cut`). "The host" is the primary mind.

Client → server:

| type | fields | meaning |
|---|---|---|
| `voice` | + `mode?: "ptt"\|"handsfree"` (default `"ptt"`) | how the segment was heard. Push-to-talk speech that names nobody goes to the mind in an ongoing conversation, else the host; hands-free speech that names nobody goes to the mind in an ongoing conversation, else nobody (every mind overhears it). Segments merged into one utterance count as hands-free only if all of them were; at most 40 segments wait to be merged, more are dropped |
| `barge_in` | `agent?` | hands-free with headphones: the owner started talking while speech audio of `agent` was playing (one message per character playing; the viewer has already stopped its own playback of them) |

Server → client:

| type | fields | meaning |
|---|---|---|
| `speech_cut` | `agent`, `plot` | the line this character was saying was cut by the owner (barge-in): stop its speech audio (playing and queued) |

On `barge_in` with a known `agent` the server takes that character's last `say`
if its floor window (the line plus the pause after it) plus 2 s of slack
contains the present: the viewer plays behind the server (download and decoding).
Without `agent` (or with an unknown one) it takes the last `say` whose floor
window contains the present. If there is none, nothing happens. Otherwise it
gives the rest of that floor back (unless another line is already
queued behind it), broadcasts `speech_cut`, and the next owner speech that
reaches that mind carries `note_for_mind` in its payload: "I was interrupted
while saying «…»; they may not have heard the rest." (the line clipped to 60
characters; once; only within two minutes of the cut). A line of the same mind
that was already waiting for the floor is not said; its `xirang.say` action
fails with "not said: …". A line can be cut only once its `say` has been sent,
so viewers never get `speech_cut` before the `say` it cuts, and the
`status: speaking` of a cut line is followed by the mind's own status.

A mind is engaged when the owner addresses it (by voice, or typed: typed speech
that names nobody goes to the host and engages it) and stays engaged for 75 s
(`Gateway(attention_window_s=…)`) after the owner last addressed it or its own
last `say`; unnamed follow-ups do not extend it. The logic is
`mindform.attention.Attention` (pure, clock injected).

Names (`attention.called`): Latin-letter names match whole words only
("Yui", not "spring"). In hands-free utterances a short name (any alias but the
full display name) counts only in a calling position — after the start, a
pause, a space or an interjection, and followed by a pause, a space, the end or
你/您 ("小铃，…", "…，小铃？", "未来你好"), or (longer than one character, not after
的) followed by a comma and more words ("对了小铃，你呢") — so "未来几天天气怎么样"
and "门铃" wake nobody. Push-to-talk, typed and mind-to-mind speech keep
matching names anywhere.

The viewer setting `headphones` (localStorage `mf.headphones`, default on):
with it on, hands-free keeps what it hears while her speech plays (there is no
echo to drop) and the owner talking over speech sends `barge_in`; with it off,
segments heard while speech audio played are dropped as probable echo, as
before.
