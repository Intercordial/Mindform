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

M5 in the mock: run it with `bash -ic '...'` so `AZURE_SPEECH_KEY` /
`AZURE_SPEECH_REGION` come from `~/.bashrc`; then `/voice/config` hands out a
real 10-minute Azure Speech token and the microphone works (without the keys,
or with `--no-voice`, the mic is hidden). Voice finals are merged and echoed as
`heard`. With audio on, every line carries a synthetic "babble" WAV (free,
offline; enough to check playback and lip sync); `--tts azure` uses the real
Azure voices instead. `--save-frames DIR` keeps the JPEGs received from
"让她看看" and "持续观察".

## Develop

Keep the mock (or the real world server) running on port 8770, then:

```sh
cd web && npm run dev                       # http://127.0.0.1:5173
```

Vite serves `/models/*` from `assets/models` and proxies `/ws`, `/voice` and
`/audio` to `MINDFORM_WORLD` (default `http://127.0.0.1:8770`). `npm run build` type-checks,
then bundles; `npm run preview` serves the build.

## URL parameters

| param | effect |
|---|---|
| `ws=wss://host/ws` | world server URL (default: same origin `/ws`); plain `ws://` only to localhost or the page's own host |
| `name=...` | your name in `hello` (remembered) |
| `daylight=0..1` | fix the time of day (testing) |
| `offline` | don't connect; show the default cast at their spawn points |
| `stats` | FPS and draw calls |
| `focus=sora&dist=2&az=36&fy=-0.2` | close-up on one character (pose checks) |
| `quality=high\|low` | force a render profile (phones and weak GPUs get `low` automatically) |
| `debug=1` | XR telemetry to the server (`runs/xr/`), the panel's debug page, `window.__mindformXR`; "VR 不可用" shown when WebXR is missing |
| `hands=1` | XR: request hand tracking (drawn hands, waving) |
| `xrscale=0.5..1` | XR framebuffer scale (default 0.85) |

`pet.html?agent=yui` is the desktop pet page (transparent; the Electron app in
`../pet/` loads it): one character from the same WebSocket, filtered by agent.
Add `ws=...` for another server, `bg=checker` to see the transparency in a
browser, `offline` to try it without a server (click her for sample lines).

## Voice, speech audio and vision (M5)

Controls under the chat box (and in the pet's toolbar):

- **Microphone** (in the composer): hold to talk. Speech recognition runs in
  the browser with the Azure Speech SDK and a short-lived token from
  `GET /voice/config` (refreshed before it expires; the key stays on the
  server). Interim text shows live over the input; only final segments are
  sent (`{"type":"voice","text","final":true,"lang"}`). The server's `heard`
  echo appears in the transcript with a microphone mark. The SDK is a separate
  chunk, loaded only when voice is enabled.
- **免提** (hands-free): continuous listening. Phrases that overlap her own
  speech audio are dropped (speaker echo).
- **声音**: speech audio on/off (`audio_on`; off until clicked, since browsers
  need a gesture). A `say` with `audio` plays through Web Audio, one queue per
  character; the bubble lasts as long as the audio and the VRM mouth
  (aa/ih/ou) follows an AnalyserNode instead of the typing placeholder.
- **让她看看**: one frame from the camera or the screen, at most 1280 px,
  JPEG ~0.8, under 1.5 MB, with a thumbnail in the transcript; at most one
  every 3 s (the server's limit).
- **持续观察**: a frame every 30 s from the chosen source until switched off;
  the server's `watching` state shows in every viewer; it stops when the page
  is hidden or closed.

Camera, microphone and screen need a secure context: `http://localhost`
(e.g. through an SSH port forward) or https.

## WebXR (Vision Pro, Quest, PC VR)

The "进入 VR" button in the top bar appears where the browser can do
`immersive-vr` (https or localhost). Immersed, the owner stands in the world at
1:1: look and pinch (or point a controller and pull the trigger) at the floor
to teleport, at a character to point at her (hold to talk to her), at an object
to point at it; a notebook panel shows the conversation and has the buttons.
Design: `docs/design/XR.md`; user guide: `docs/GUIDE.md` §2c.

End-to-end test (headless Chromium with IWER emulating a Vision-Pro-like
headset), from the repository root: `MINDFORM_BROWSER=1 uv run pytest -q
tests/test_xr_browser.py` (opt-in: a plain `uv run pytest` skips it, `-m
browser` selects it too). It starts an in-process world on a free port, whose
three minds only collect what they perceive, runs `e2e/xr.mjs --base <that
URL> --out <dir>` against it and asserts on what the page, the server and the
minds saw; screenshots go to `runs/xr/shots/`. Build first (`npm run build`):
the test fails when `dist/` is older than its sources. Never run `e2e/xr.mjs`
against the live world (`mindform up`, `scripts/up.sh`): it speaks, points
and pinches as the owner, so the minds would wake on words nobody said (paid
calls) and remember them; that is why it has no default `--base`. IWER and
playwright-core are devDependencies used only there (never imported from
`src/`).

## Layout

- `src/character/`: reusable character layer (VRM loading, idle, walk, look,
  gestures, expressions, placeholder or audio-driven mouth movement, speech
  bubbles and status tags). It does not depend on the room.
- `src/world/`: the procedural studio (furniture, lighting, window sky,
  computer screen), navigation, and `WorldView`, which maps protocol messages
  onto characters.
- `src/net/world-client.ts`: WebSocket client with reconnect and backoff.
- `src/media/`: voice input (Azure Speech SDK), speech playback with lip sync,
  camera/screen frames and the controls shared by the studio and the pet.
- `src/ui/`: top bar, chat and transcript.
- `src/xr/`: the WebXR mode (session, rig, input and picking, in-world labels
  and panel, spatial audio, presence, telemetry); `e2e/xr.mjs` its browser test.
- `src/pet.ts`: the desktop pet page.
- `../world/studio.json`: room layout shared with the server.

Characters are © the rights holder, used under the characters' license;
the page shows the required credit.
