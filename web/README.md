# Mindform world viewer

The browser view of the studio where the minds live: a three.js scene with VRM
characters, driven over WebSocket by the world environment
(`docs/design/world-protocol.md`). The viewer only renders and forwards what
the human types; the server owns the world state.

## Setup

```sh
cd web
npm install
bash scripts/fetch-placeholder.sh   # pixiv sample model -> ../assets/models/placeholder.vrm
```

Put the real character models at `assets/models/{sora,yui,nana}.vrm` (not in
git). Any model that is missing falls back to the placeholder, with tinted hair
and a note in the corner.

## Run with the mock world server

```sh
cd web && npm run build && cd ..
uv run python scripts/world_mock.py          # http://127.0.0.1:8770
```

The mock serves `web/dist`, `/models/*` and `/ws`, and loops a scripted scene.
If you type in the chat box, Sora answers. Options: `--port`, `--host`
(default 127.0.0.1), `--daylight 0..1` (default: the local clock), `--speed 2`.

## Develop

Keep the mock (or the real world server) running on port 8770, then:

```sh
cd web && npm run dev                       # http://127.0.0.1:5173
```

Vite serves `/models/*` from `assets/models` and proxies `/ws` to
`MINDFORM_WORLD` (default `http://127.0.0.1:8770`). `npm run build` type-checks,
then bundles; `npm run preview` serves the build.

## URL parameters

| param | effect |
|---|---|
| `ws=ws://host:port/ws` | world server URL (default: same origin `/ws`) |
| `name=...` | your name in `hello` (remembered) |
| `daylight=0..1` | fix the time of day (testing) |
| `offline` | don't connect; show the default cast at their spawn points |
| `stats` | FPS and draw calls |
| `focus=sora&dist=2&az=36&fy=-0.2` | close-up on one character (pose checks) |

`pet.html?id=yui&bg=none` previews one character on a transparent page, the way
the Electron desktop pet will.

## Layout

- `src/character/`: reusable character layer (VRM loading, idle, walk, look,
  gestures, expressions, placeholder mouth movement, speech bubbles and status
  tags). It does not depend on the room.
- `src/world/`: the procedural studio (furniture, lighting, window sky,
  computer screen), navigation, and `WorldView`, which maps protocol messages
  onto characters.
- `src/net/world-client.ts`: WebSocket client with reconnect and backoff.
- `src/ui/`: top bar, chat and transcript.
- `../world/studio.json`: room layout shared with the server.

Characters are © the rights holder, used under the characters' license;
the page shows the required credit.
