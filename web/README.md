# Mindform world viewer

The owner's window onto Xirang: a three.js scene with VRM characters, driven
over WebSocket by the house's Gateway with the viewer protocol v2
(`docs/design/M7.md` §8.1). The viewer only renders and forwards what the
owner types; the plots and their state belong to the plot servers, and the
browser trusts its own house ([X-8]): signatures and the denylist are checked
there. Every message is still validated and bounded here (`src/protocol.ts`).

What it shows (design §9):

- **The 3x3 window** around the focus plot. Render coordinates have a fixed
  origin at the home plot (render = local - 64 + 128 (plot - home)), so Sora's
  house at (0, 0) sits exactly where the M6 house did.
- **Plots drawn by kind** (`src/world/kinds/`): one renderer per standard kind
  (`std/computer`, `std/tree`, ...); Sora's house is a site
  (`std/spring_garden@1` + `std/room@1`, `src/world/site.ts`) whose cherry,
  pond, lanterns and koto elements bind to the scene. A kind this viewer does
  not know is a box of its declared size with its label ([X-3]).
- **Neighbours** at low detail (no point lights or effects), shown in wide
  views: the **map** (all nine plots with their names; click one to move the
  window there) and open land. In the studio and garden views the house stays
  a floating island on the sky. Ruins are grey, unreachable plots muted, free
  land a bare board.
- **AI mark**: presences whose agent certificate verified show "AI" by their
  name, with the operator on hover ([X-7]). The owner's window presence is
  never drawn; a presence without an avatar is a generic figure.
- **Asset packages** ([X-30][X-31]): an element with an `asset` is drawn with
  that glb (GLTFLoader, fetched from the Gateway at
  `/assets/<i,j>/<package>/<path>`; size, magic and SHA-256 checked, nothing
  loaded from inside the model). `?assets=0` keeps to the vocabulary; that is
  also the low-power default.
- **Following**: when the house's primary mind walks into another plot, the
  window follows (sends `focus`), unless the map is open.
- **Bounded cost**: anyone may claim the land next door, and a valid plot may
  hold 4096 elements, so each plot has a detail budget (`plot-math.ts`
  `DRAWN_KINDS`, `PLOT_DRAW_BUDGET`, `PLOT_LIGHTS`): elements past it are
  drawn as generic boxes. Kinds are drawn by their own renderer only for the
  exact versions it knows (`std/computer@1`; a newer version is another kind,
  drawn generically). Name labels exist in the focus plot only (at most 128),
  sign faces are shared and capped, at most 12 characters besides this
  house's minds are drawn, and asset packages count against the per-plot
  limit before they are fetched.

## Setup

```sh
cd web
npm install
bash scripts/fetch-placeholder.sh   # pixiv sample model -> ../assets/models/placeholder.vrm
```

Put the real character models at `assets/models/{sora,yui,nana}.vrm` (not in
git). Any model that is missing falls back to the placeholder, with tinted hair
and a note in the corner.

## Module view (`modules.html`)

`web/modules.html` draws a mind's composition ([S-8]): the type layer
(interfaces as nodes, functors as arrows `requires -> provides`), the instance
layer (instances grouped kernel / env / interaction, bindings as edges, house
services outside the box) and the signature of the selected instance. One
file, no build, no network beyond the JSON it reads.

- Under `mindform up` it is served at `http://127.0.0.1:8770/modules` and reads
  the live `/modules.json` (every resident mind; the usual `?token=` applies).
- Offline: `uv run mindform modules sora --json --profile test > /tmp/sora.json`, then open the
  page with the **File** button, paste the JSON, or serve the repo
  (`python -m http.server 8000`) and open
  `http://127.0.0.1:8000/web/modules.html?src=/testdata/modules_sample.json`.
- As a site: `uv run mindform modules serve` serves the same file at `/` (home: mind cards, packages,
  catalog, sources), `/m/<mind>` (the board) and `/diff`; the page follows the server over SSE (`/events`)
  and shows the connection as the dot by the title (live / reconnecting / offline; click to pause). The state
  is in the URL (`?view=types&select=harness&mode=rests`, `/diff?a=sora@2&b=yui`); **Copy link** copies it.
  `mindform modules export --out dir` writes a static site from the same file (`index.html` + `m/<mind>.html`,
  reports embedded, relative links, state in the hash).
- URL parameters: `src`, `view=home|instances|types|packages|diff`, `select=<id>[,<id>]`,
  `mode=selection|rests|used`, `a`/`b` (diff: `<mind>`, `<mind>@<version>`, `<mind>@scenario`),
  `theme=light|dark` (default: the system's). Embedded pages (the artifact, an export) take the same keys in
  the hash.
- `src` must be same-origin (a path or the page's own origin): a report runs in the studio origin with
  the viewer's token, so one from elsewhere is refused with a message. Other sources go through the
  **File** button or paste. Every value of a report, numbers included, is escaped before it is drawn.

## Run with the mock Gateway

```sh
cd web && npm run build && cd ..
uv run python scripts/world_mock.py          # http://127.0.0.1:8770
```

The mock serves `web/dist`, `/models/*`, `/ws` (protocol v2), a demo asset
package and `/world/plot/<i,j>.json`, and loops a scripted scene over Sora's
house (0, 0) and the meadow (1, 0) that uses every message type: walking,
talking, element uses and ambient events, music, a build, and Sora walking out
of the east gate into the meadow and back. (-1, 0) is unreachable, (0, -1) a
ruin; the meadow has two kinds the viewer does not know, one with a glb. If you
type in the chat box, Sora answers. Options: `--port`, `--host` (default
127.0.0.1), `--daylight 0..1` (default: the local clock), `--speed 2`.

M5 in the mock: run it with `bash -ic '...'` so `AZURE_SPEECH_KEY` /
`AZURE_SPEECH_REGION` come from `~/.bashrc`; then `/voice/config` hands out a
real 10-minute Azure Speech token and the microphone works (without the keys,
or with `--no-voice`, the mic is hidden). Voice finals are merged and echoed as
`heard`. With audio on, every line carries a synthetic "babble" WAV (free,
offline; enough to check playback and lip sync); `--tts azure` uses the real
Azure voices instead. `--save-frames DIR` keeps the JPEGs received from
"让她看看" and "持续观察".

## Develop

Keep the mock (or the house's Gateway) running on port 8770, then:

```sh
cd web && npm run dev                       # http://127.0.0.1:5173
```

Vite serves `/models/*` from `assets/models` and proxies `/ws`, `/voice`,
`/audio`, `/world/plot` and the asset packages (`/assets/<i,j>/...`) to
`MINDFORM_WORLD` (default `http://127.0.0.1:8770`). `npm run build` type-checks,
then bundles; `npm run preview` serves the build; `npm test` type-checks the
unit tests (`test/tsconfig.json`), then runs them.

## URL parameters

| param | effect |
|---|---|
| `ws=wss://host/ws` | world server URL (default: same origin `/ws`); plain `ws://` only to localhost or the page's own host |
| `name=...` | your name in `hello` (remembered) |
| `daylight=0..1` | fix the time of day (testing) |
| `offline` | don't connect: Sora's house (`world/plots/house.json`) as (0, 0) and the meadow as (1, 0), with the default cast |
| `view=studio\|garden\|grounds\|map` | the first view at home (remembered afterwards) |
| `assets=0` / `assets=1` | vocabulary only / asset packages even in the low-power profile |
| `spawn=sora:engawa,yui:pond` | where the default cast stands (offline) |
| `lanterns=1`, `door=open` | the house's lanterns lit, its garden door open (offline) |
| `stats` | FPS and draw calls |
| `focus=sora&dist=2&az=36&fy=-0.2` | close-up on one character (pose checks) |
| `quality=high\|low` | force a render profile (phones and weak GPUs get `low` automatically) |
| `debug=1` | XR telemetry to the server (`runs/xr/`), the panel's debug page, `window.__mindformXR`; "VR 不可用" shown when WebXR is missing |
| `hands=1` | XR: request hand tracking (drawn hands, waving) |
| `xrscale=0.5..1` | XR framebuffer scale (default 0.85) |
| `headphones=0\|1` | remembered: headphones on (default) or open speakers; immersed, open speakers unless `1` |

`pet.html?agent=yui` is the desktop pet page (transparent; the Electron app in
`../pet/` loads it): one character from the same WebSocket. It finds her among
this house's minds (`mine`) by name, never by avatar alone (anyone may declare
any avatar); when she is in another plot than the window shows it says so
(不在这里).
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
  need a gesture). A `say` with `audio` plays through Web Audio, all lines in
  one queue, one after another (design §8); the bubble lasts as long as the audio and the VRM mouth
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
`immersive-vr` (https or localhost). Immersed, the owner stands in the focus
plot at 1:1 (the window does not follow a mind into another plot meanwhile):
look and pinch (or point a controller and pull the trigger) at the floor to
teleport, at a character to point at her (hold to talk to her), at an element
to point at it; a notebook panel shows the conversation and has the buttons.
The head goes to the server as `xr_pose` (plot-local metres), pinches as
`point {plot, target}`, the addressee of a line as `voice.to` / `voice.by`.
Design: `docs/design/XR.md`; user guide: `docs/GUIDE.md` §2c.

End-to-end test (headless Chromium with IWER emulating a Vision-Pro-like
headset): `e2e/xr.mjs --base <URL of a house started for the test> --out
<dir>`, run by the Python browser test (opt-in, `MINDFORM_BROWSER=1`), which
asserts on what the page, the server and the minds saw; screenshots go to
`runs/xr/shots/`. `--offline` runs it against `?offline` (any server of
`dist/` and the models; nothing is sent, the voice steps are skipped). Build
first (`npm run build`). Never run `e2e/xr.mjs` online against the live world
(`mindform up`, `scripts/up.sh`): it speaks, points and pinches as the owner,
so the minds would wake on words nobody said (paid calls) and remember them;
that is why it has no default `--base`. IWER and playwright-core are
devDependencies used only there (never imported from `src/`).

## Layout

- `src/character/`: reusable character layer (VRM loading, idle, walk, look,
  gestures, expressions, placeholder or audio-driven mouth movement, speech
  bubbles and status tags). It does not depend on the room.
- `src/world/`: `WorldView` (protocol messages onto plots and characters),
  `PlotView` (one plot: elements by area, floors, paths, its board on the map),
  `kinds/` (renderers by kind, the generic shape), `site.ts` with the house's
  procedural scene (garden, architecture, pond, studio shell, `plan.ts`),
  furniture, `lighting.ts` (sun and sky for every plot), navigation, and the
  asset loader.
- `src/net/world-client.ts`: WebSocket client with reconnect and backoff.
- `src/media/`: voice input (Azure Speech SDK), speech playback with lip sync,
  camera/screen frames and the controls shared by the studio and the pet.
- `src/ui/`: top bar, chat and transcript.
- `src/xr/`: the WebXR mode (session, rig, input and picking, in-world labels
  and panel, spatial audio, presence, telemetry); `e2e/xr.mjs` its browser test.
- `src/pet.ts`: the desktop pet page.
- `../world/plots/*.json`: the plot templates (offline mode, the mock).
- `test/`: unit tests for the protocol validation and the plot view's pure
  helpers (`src/world/plot-math.ts`: the plot grid, floors, generic shapes,
  the detail budget), run by `npm test` (type-checked first: Node's test
  runner only strips the types; modules that import three.js are checked in
  the browser).

Characters are © the rights holder, used under the characters' license;
the page shows the required credit.
