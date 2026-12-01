# pet

The desktop pet module. It shows the Mindform on the owner's desktop: what state it is in, what it says and which
expression it makes; and it brings back what the owner types to the pet and how the owner pets it.

It has two sides. Toward the Mindform it is a module like the others. Toward the desktop it accepts *faces*: programs
that draw the pet (the macOS app in `apps/pet/` of the Mindform repository). A face is a Patchbay node too. The look of
the pet, its *skin*, is part of the body (`modules/pet/skin/`); the module sends it to every face, so a face draws
whichever Mindform it is connected to.

```
Mindform node ── 127.0.0.1:<port> ── pet module ── <face_listen>/?key=… ── face (one or more)
```

## Toward the Mindform

The node `pet`, listening on `127.0.0.1:<port>`.

| Port | Direction | Type | Content |
|---|---|---|---|
| `state` | input | `application/json` | The Mindform's state (its output of the same name). |
| `say` | input | `text/plain` | What the Mindform says (its output of the same name). Shown in a speech bubble; text longer than `say_limit` is cut. |
| `express` | input | `text/plain` | The name of an expression of the skin: the pet shows it for a few seconds. `none` ends the one showing. The port's `x-doc` lists the names the skin has. |
| `text` | output | `text/plain` | What the owner typed to the pet. |
| `touch` | output | `application/json` | The owner touched the pet: `{"kind": "pet", "seconds": 2.4}`. One signal for one gesture, sent when it ends. `kind` is `pet` (stroking the head); other kinds may come later. |
| `faces` | output, `retain` | `application/json` | The faces connected now: `{"count": 1, "faces": ["pet-face"]}`, the node ID of each. Sent when a face has come or gone and the faces have then stayed the same for `settle_seconds`: a face that reconnects at once has not gone. Nothing is sent before the first face connects. A face that is connected shows the pet; it does not say that the owner is looking. |
| `error` | output | `application/json` | A request that could not be carried out: `{"error", "request"}` (an expression the skin does not have; a skin that cannot be read). |

### Speaking through the pet

The bubble is what someone sitting at the owner's desktop sees of the Mindform, so what reaches `say` should be
speech, not a work log:

- in the Mindform's own voice and in the owner's language;
- short: a sentence or two — a greeting, a short report ("done", "a letter came from …"), a reminder;
- no working notes, reasoning, file paths or long lists: details go where they can be read at leisure (mail, chat),
  and the bubble may point there.

The Mindform's kernel decides what it sends to `say`; the kernel of this body sends only the last words of each turn.
The module only enforces the length.

## Toward a face

The node `pet` again, listening on `face_listen`. A face connects to `ws://<host>:<port>/?key=<PET_KEY>` with the
subprotocol `patchbay.v1`. A handshake without the right key is refused with HTTP 401; any `Origin` is accepted with
it. Without the secret `PET_KEY` the module does not listen for faces at all. Any number of faces may be connected.

| Port | Direction | Type | Content |
|---|---|---|---|
| `state` | output, `retain` | `application/json` | The Mindform's state as it arrived: `{"status": "idle" \| "awake" \| "dreaming" \| "birth", "since", …}`, with `"name"` added: the Mindform's node ID. While the Mindform's node is not connected to the module: `{"status": "offline", "name": …}`. |
| `say` | output | `text/plain` | What the Mindform says. |
| `express` | output | `text/plain` | The expression to show, or `none`. Only names the skin has are passed on. |
| `skin` | output, `retain` | `application/json` | The skin, whole (see below). Sent again whenever the files change. |
| `text` | input | `text/plain` | What the owner typed. Passed on to the Mindform. |
| `touch` | input | `application/json` | A gesture, as above. Passed on to the Mindform. |

A face subscribes each of its inputs to the output of the same name, as modules and the console do. The app's node ID
is `pet-face`. A face shows the
state `offline` by itself while it has no connection to the module.

## The skin

A skin is a folder: `skin.json` and the image files it names. Each animation is one PNG, a horizontal strip of
frames of the same size, with transparency.

```json
{
  "format": 1,
  "name": "Aki",
  "cell": [48, 48],
  "scale": 4,
  "touch": [10, 2, 28, 20],
  "bubble": [24, 0],
  "states": {
    "idle":     {"file": "idle.png", "frames": 8, "fps": 6},
    "awake":    {"file": "awake.png", "frames": 6, "fps": 8},
    "dreaming": {"file": "dreaming.png", "frames": 4, "fps": 2},
    "offline":  {"file": "offline.png", "frames": 1}
  },
  "expressions": {
    "happy": {"file": "happy.png", "frames": 4, "fps": 8, "seconds": 4, "doc": "开心"}
  },
  "reactions": {
    "petted":          {"file": "petted.png", "frames": 4, "fps": 8},
    "petted@dreaming": {"file": "petted-dreaming.png", "frames": 4, "fps": 4},
    "talk":            {"file": "talk.png", "frames": 4, "fps": 8}
  }
}
```

| Key | Content |
|---|---|
| `format` | `1`. |
| `name` | A name for the skin. |
| `cell` | Width and height of one frame, in image pixels. |
| `scale` | The suggested size of an image pixel on the screen, an integer. Faces scale without smoothing. |
| `touch` | `[x, y, w, h]` in image pixels: where stroking counts as petting (the head). Optional; default: the whole cell. |
| `bubble` | `[x, y]` in image pixels: the point the speech bubble points at. Optional; default: top centre. |
| `states` | An animation for each state: `idle`, `awake`, `dreaming`, `birth`, `offline`. `idle` is required; a state that is missing is drawn as `idle`. |
| `expressions` | An animation for each expression the Mindform can make. Its `seconds` (default 4) is how long it shows before the pet returns to its state; its `doc` is a few words for the Mindform about when it fits. |
| `reactions` | What the face plays by itself, without the Mindform: `petted` while the owner is stroking, `talk` for a moment when the Mindform says something. `name@status` is the variant for one state and is preferred over `name` in that state. All optional. |

An animation:

| Key | Content |
|---|---|
| `file` | The image, relative to the skin folder. Its width is `frames` × the cell width. |
| `frames` | The number of frames. Default 1. |
| `fps` | Frames per second. Default 8. |
| `durations` | Instead of `fps`: the time of each frame in milliseconds, one number per frame. |
| `loop` | Default `true`. With `false` the animation runs once and stays on its last frame. |

What a face draws is one animation at a time: the reaction while one plays; otherwise the expression while one
shows; otherwise the animation of the state.

The signal on `skin`:

```json
{"hash": "<sha256>", "manifest": { …skin.json… }, "files": {"idle.png": "<base64>", …}}
```

`files` holds every image the manifest names, and nothing else. `hash` changes when the manifest or an image changes;
a face may keep a skin by its hash. A skin larger than 8 MiB in this form is refused (`error`).

The module checks a skin before it sends it: `format`, `cell`, `scale` and the state `idle` are present; every image
is a PNG inside the skin folder, `frames` × the cell width wide and the cell height high; no expression is named
`none`. It looks at the folder every few seconds and reads it again when its files have changed. A skin that fails
the check is reported on `error`, and the faces keep the skin they had.

## Settings

`[modules.pet]`: `enabled`, `port`, `face_listen` (where faces connect, inside the container, e.g. `0.0.0.0:8716`),
`publish` (the host address the boot tool publishes `face_listen` on, e.g. `127.0.0.1:8716`; empty: not published),
`skin` (the skin folder, relative to the body; default `modules/pet/skin`), `poll_seconds` (how often the module
looks at the skin folder; default 3), `settle_seconds` (how long the faces must stay the same before the Mindform is
told of a change; default 2), `say_limit` (the longest text the bubble shows, in characters; longer text is cut
with "…"; 0: no limit; default 280), `secrets = ["PET_KEY"]`.
