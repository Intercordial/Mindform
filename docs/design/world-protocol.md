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
