# Mindform Pet for macOS (Swift)

The Mindform on the macOS desktop: a face of the pet module, native (Swift and AppKit), built with the Command Line
Tools alone. The contract between the two is `mindkit/pet/module/README.md`. It replaces an earlier Tauri app
(no longer in the repository); a phone keeps using the page the module serves.

What it does, as the Tauri app did: connects with the address, the key and the place from its settings, and
reconnects for ever; draws the skin's states, expressions and reactions frame by frame, scaled without smoothing;
the speech bubble above the head; the envelope at the feet while a letter is unread, and the letters (信件) with
Markdown's headings, lists, quotes, code and bold; typing to the Mindform; the conversation record (对话记录); where
the Mindform is elsewhere, the skin's `away` with the note 「在 X 那边」/「不在」 and 呼唤 (呼唤中…, rings around the
chair, 「她没有回应」 after a minute), `arrive` and `leave` as it comes and goes; 送走 where it is; the menu-bar item;
launch at login; the settings window.

It is a desktop where several Mindforms can stand (see [Guests](#guests)): each connection is a guest, with
everything below of her own.

And what is new:

| | |
|---|---|
| Press on her head (the skin's `touch`) | petting, however the pointer moves meanwhile: one `touch` `{"kind": "pet", "seconds"}` (how long the press lasted), and the skin's `petted`. A skin without `touch`: a click anywhere on her |
| Press and drag on the rest of her | carries her (the skin's `lifted`: picked up by the collar, feet dangling); `land` plays once when she is set down, inside the visible part of the screen; then `where` |
| The pointer near her | round buttons fade in beside her: 说话 (a line to type in, to every guest here; Enter sends, Escape puts it away), 信 (the letters), 记录 (the conversation record: what she and the owner said), 送走 (one click sends her away at once), 设置; where she is not, 呼唤 and 设置; they fade out when it leaves |
| The pointer over her | a pointing hand over her head, an open hand over the rest of her, a closed hand while carrying her (set also while another app is active) |
| The pointer on a transparent pixel | goes through to what is underneath (the alpha of the frame being shown) |
| Right-click on her, or her line in the menu-bar item | her menu: 呼唤 or 送走, 说话…, 信件, 对话记录, 允许看桌面, 允许看摄像头, 设置…, 重新连接, 请她离开… |
| The menu-bar item | the guests (each line says where she is; her menu beside it), 添加住客…, 登录时启动, 退出 |
| `move` from the Mindform | she walks there (the skin's `walk`, mirrored to the left), not a jump, inside the visible part of the screen; then `where` |
| Set down against an edge, or `move` `{"peek": "left" \| "right" \| "top"}` | she tucks herself in at that edge of the screen (躲在边上), but only while the Mindform rests: only half her head and two hands gripping the edge show (the skin's `peek`). When the Mindform works or speaks she pops out (`pop`) and stays out; the pointer near her and she pops out too, with the buttons; a few seconds after all that is over she slips back in. Carried away from the edge, `{"peek": false}` or another `move`: she stays out |
| `look` / `see` from the Mindform | one picture of the screen she is on (without her own windows, with the other guests; long edge ≤ 1600 px) or from the camera (≤ 1280 px), JPEG, answered on `sight`, **only if 允许看桌面 / 允许看摄像头 is on** (both off by default; in the settings and the menu-bar item); an eye shows above her head for about two seconds |

Everything she is is a panel that never takes the focus, on every Space and over full-screen apps; the bubble and the
line to type in are small windows of their own that go where she goes.

## Guests

The app is a playground (docs/Embodiment.md, 一张桌面，几位住客): every connection is a guest, a Mindform on this
desktop, and each has her own address, key, place, size, skin, letters, record, edge and spot, and her own pair of
switches to look (允许看桌面, 允许看摄像头: allowing one guest is not allowing the others). Each is her own windows: the pet, the bubble, the line to type in, and
her letters, record and settings (with several guests their titles carry her name).

- **Adding**: 添加住客… in the menu-bar item: a new guest stands left of the others, and her settings open.
- **Leaving**: 请她离开… in her menu, after the owner says yes: her connection is closed, and her settings and folder
  here are deleted. Her Mindform is not touched (its module sees a face go); she can be added again.
- **Touching is hers, speaking is to all**: stroking, carrying, 送走 and 呼唤 are for the guest under the hand. What the
  owner types to any guest goes to every guest whose Mindform is here (not an empty chair), each on her own `text`,
  and into each one's record; the line to type in says 对 大家 说… when there are several. What a guest says (her
  bubble) goes to the others here on `heard` `{"from": her name, "text"}`; her name is her Mindform's as the module
  gives it (`state`, `presence`), else the skin's. A guest at another place (her chair) hears neither.
- **Not talking on for ever**: after 8 words passed between guests in a row with no word or touch of the owner's (on
  any guest), nothing more is passed on, and every guest here hears `heard` `{"paused": true}` once; the owner's next
  word, stroke or carry lets them talk again. The count is PetCore's `Relay` (tested in `PetCoreTests`, OneDesktop).
- **Company**: each guest here is told on `company` who else is on the desktop: `{"others": [{"name", "here", "x",
  "y", "w", "h"}]}`, the other guests that are connected, whether each one's Mindform is here, and where each stands
  (as in `where`). It is sent when it changes (someone added, removed, connected, here or not, renamed, set down or
  walked); the module passes on a change only of where they stand at most every `where_seconds`.
- **Looking**: a picture of the screen leaves out the windows of the guest who looks; the other guests are in it,
  as anything else on the desktop. macOS allows the screen and the camera to the whole app, so each guest's switches
  are the real gate.
- **The old settings**: an app from before there were guests had one connection; on the first launch its settings
  (user defaults without a prefix) and its files (in the folder itself) become the first guest's, and nothing looks
  different. The log says `the settings and files there were are the first guest's now`.

## Build and install (no Xcode)

Needed once: the Command Line Tools (`xcode-select --install`), macOS 14 or newer.

```sh
cd mindkit/pet/macos
scripts/bundle.sh             # swift build -c release, then .build/Mindform Pet.app, signed ad hoc
scripts/bundle.sh --install   # and copy it to "/Applications/Mindform Pet (Swift).app"
scripts/test.sh               # the tests of PetCore, in ../core (Swift Testing)
open "/Applications/Mindform Pet (Swift).app"
```

`bundle.sh` writes `Info.plist` (`LSUIElement`: no Dock icon; `NSCameraUsageDescription` and
`NSScreenCaptureUsageDescription`: what macOS shows when it asks; App Transport Security lifted for `ws://` to a
host name) and signs the bundle ad hoc with the hardened runtime and the camera entitlement. An ad hoc signature
runs on the Mac it was built on. **Each build is a new signature**: macOS asks again for the screen and the camera
the first time after it, and the older entry stays in System Settings › Privacy & Security until removed.

Its identifier is `org.intercordial.mindform.pet.swift`, so it does not share settings with the earlier Tauri app;
quit that one, if you still have it (or set another 位置), before using this one at the same place. Turn on 登录时启动 only once it is in
`/Applications`: it registers the app where it is (`SMAppService`; macOS may ask the owner to approve it in System
Settings › General › Login Items).

## Settings

On first launch the settings open by themselves, as they do for a guest just added or any guest without an address
(later: 设置 beside her, her menu in the menu-bar item, or a right-click). 地址:
`ws://host:8716/` (an address pasted with `?key=…` is taken apart); 密钥: the module's `PET_KEY`; 位置: the name of
this place, empty for the Mac's name (`Alices-MacBook-Pro.local` is `alices-macbook-pro`); 大小: the skin's scale
or another; 空白处让鼠标点穿; 登录时启动; 允许看桌面; 允许看摄像头.

Each guest's settings are hers. They are kept in the user defaults (`defaults read org.intercordial.mindform.pet.swift`),
each key prefixed `guest.<id>.` (`guests` lists the ids in order), the key in plain form, as the Tauri app kept it in
its webview's storage. 登录时启动 is the app's. Each guest's last skin, letters and record are in
`~/Library/Application Support/Mindform Pet (Swift)/guests/<id>/`, so she appears at once on launch and the letters
can be read offline.

The skin and the letters are fetched only when the module's `digest` (`{"skin", "letters"}`) says they are not the
ones kept: a reconnection does not bring the whole skin again (the log says `the skin is the one kept (…); not
fetched again`). The module's `said` (what the Mindform said here lately) fills in the record with what was said
while the app was not connected. A module without `digest` and `said` is served as before.

## The screen and the eyes

- `where` goes to the module after connecting, after she arrives, after a walk, after she is set down, and when the
  screens change: `{"x", "y", "w", "h", "screen": {"id", "name", "frame", "visible", "scale"}, "screens", "by"}`, in
  points from the top left of the main screen. The module passes on only what changed, at most every few seconds.
- `move` is computed here: `{"x", "y"}` (her top left), `{"dx", "dy"}`, `{"to": "left" | "right" | "center" |
  "bottom"}` of the screen she is on; the end is kept inside the visible part of the screen it is on. She walks at
  `Geometry.walkPace` (440 points a second; it was 160), a little faster far, at most 8 seconds, and the skin's `walk`
  plays `walkPace / walkGait` (2.75) times as fast as it is drawn, so her feet keep up. Picking her up stops the walk.
- Tucked in at an edge (`peek`): see below. `where` has `"peek": null | "left" | "right" | "top"`, and while she
  lives at an edge its rectangle is where she is tucked in (partly off the screen), even while she is out for the
  pointer.
- `look`: ScreenCaptureKit, one screenshot (`SCScreenshotManager`) of the display she is on, without this app's
  windows. The first time, macOS asks the owner (Screen & System Audio Recording); until it is allowed, the answer
  is an error that says so. `see`: AVFoundation, a capture session that runs until it has a settled frame (the tenth,
  or 1.5 s) and stops: the camera's light is on for about that long. The first time macOS asks (Camera).
- With a switch off, the answer is `{"id", "kind", "error": "the owner has not allowed …"}`: the module tells the
  Mindform on `error`. Nothing is taken without a request, and nothing is kept on the Mac.
- The pictures go to the module and are kept there as files (see its README); with the Mindform's telemetry on, what
  it reads is recorded too.

## Tucked in at an edge (躲在边上)

She can live at the left, right or top edge of the visible part of a screen (below the menu bar, beside the Dock):

- **In**: the owner carries her against an edge and lets go (what `idle` draws of her reaches the edge, or comes
  within 6 points of it; the edge she is furthest over), or the Mindform sends `move` `{"peek": edge}` (she walks to
  where she stands at that edge, then tucks in; `where` with `by: move` once she is in). She tucks in with the skin's
  `pop` played backwards while she slides into place.
- **Tucked in** the window is placed so that what the skin's `peek` draws (all its frames together: the first
  column drawn is the edge) is flush with the edge, and the rest of the window is beyond it; the pet is clipped to the
  visible part of the screen, so nothing shows on a screen next to it. The right edge is `peek` mirrored; the top
  edge is `peek_top` (the head below the edge, a hand on each side). A skin without them shows its `idle`, mostly off
  the screen: two fifths of it at a side, its lowest third at the top. The pointer counts as near within 30 points of
  what shows; the envelope sits beside it and the bubble points at it.
- **Only while resting**: she hides at her edge only while the Mindform rests (`idle`, `dreaming`, `offline`). When
  it works (`awake`, `birth`) or speaks (a `say`: while the bubble shows), she pops out and stays out at her edge,
  pointer or not; set down against an edge or sent there by `move` `{"peek"}` while it works, she stands out there
  and tucks in once it rests.
- **Out**: the Mindform works or speaks, the pointer comes near (after it has once been away: set down at an edge,
  she does not pop out under the hand that put her there), or a click on her: she plays `pop` (`pop_top`) as she
  slides out to where she stands at that edge, and is the pet as usual, buttons and all. Three seconds after the
  Mindform rests again, the bubble has gone, the pointer has gone and the buttons have faded, with nothing going on
  (no walk, no passage, the line to type in closed), she tucks in again.
- **Leaving**: carried away from the edge, `{"peek": false}` or any other `move` (she pops out first): she lives at
  no edge. When the Mindform goes to another place she comes out at once (the chair stands where she stood).
- The edge is kept in the settings (`peek`, with `spot` where she stands out there): after a restart she is tucked
  in where she was.
- `Geometry` (PetCore) computes it (`outside`, `tucked`, `edge`, `shownWithout`), tested in `PetCoreTests` (Tucking).

## How it is made

```
Package.swift           depends on ../core (PetCore), by path
Sources/MindformPet/    the app
  Controller.swift      the desktop: the menu-bar item, adding and removing guests, the pointer over all of them,
                        what the owner types to all, `heard` and `company` between guests
  Guest.swift           one connection, everything of hers wired together (as web/main.js): her menu, walking,
                        tucking in, pictures
  PetWindow.swift       the panel, the pet (a layer, nearest-neighbour), the buttons, envelope, note, rings, eye; the pointer
  Bubble.swift          the speech bubble and the line to type in
  Panels.swift          the letters, the record, the settings, launch at login
  Capture.swift         ScreenCaptureKit and AVFoundation
  Store.swift           the guests, each one's settings (user defaults) and files; the old settings made the first guest's
scripts/                bundle.sh, test.sh, Info.plist, entitlements.plist

../core/                PetCore, its own package (macOS 14, iOS 17, watchOS 10): what can be tested without a
                        screen, shared with the iPhone and the Watch (docs/Mobile.md)
  Sources/PetCore/
    Patchbay.swift      the Patchbay node: one connection, kept alive (pings), re-made with backoff 1 s … 30 s
    Places.swift        address and key, the name of the place, passages, the note, 呼唤 (Caller), the letters
    Skin.swift          the `skin` signal into frames (CGImage) and the alpha of every pixel
    Animator.swift      which layer and frame to draw: carried (lifted), passage (arrive, leave, land, pop, and pop
                        backwards), walking, peeking (peek, peek_top), reaction, expression, state
    Geometry.swift      coordinates for the Mindform (top left, downwards), where `move` ends, how long a walk takes
                        and how fast (`walkPace`), where she is tucked in at an edge
    Glance.swift        the module over HTTP for what keeps no WebSocket (the Watch, widgets): `GET /glance` (and
                        its long poll), `GET /skin`, `POST /act`, async, the key in an `Authorization` header
    Cache.swift         what a face keeps: the skin, the letters, `said`, the last `presence`, the outbox
    Desk.swift          several guests on one desktop: `Relay` (how many words have passed between them),
                        `heard` and `company`
  Tests/PetCoreTests/   Swift Testing (the HTTP against a stubbed URLProtocol)
```

Click-through: the panel's `ignoresMouseEvents` follows the pointer (a global and a local mouse monitor, and a
timer five times a second): it takes the pointer over an opaque pixel of the frame being shown and over the
buttons, and lets it through elsewhere. With 空白处让鼠标点穿 off, the whole picture takes it.

Tests: XCTest comes only with Xcode; the Command Line Tools have Swift Testing (`Testing.framework`) but not its
Foundation overlay, so `scripts/test.sh` adds the framework path and turns off cross-import overlays.

`PET_DEBUG=/tmp/pet-debug.json` (`open --env PET_DEBUG=… "…app"`) writes what the pet is doing to that file every
second (never the key; the first guest at the top, every guest in `guests`, and the `relay`); a file `/tmp/pet-debug-do` naming `settings letters history ask` draws those windows into
`/tmp/pet-snap-<name>.png` without showing them. For development only.

## Not verified

Several guests (2026-12-04): built (debug and release) and PetCore's tests run on the owner's Mac; the move of the
old settings and files to the first guest was run in a separate home. Not yet run as the app: two guests on the
desktop, typing to all, `heard` and its pause, `company`, 添加住客… and 请她离开…, the first launch over the owner's
real settings.

Checked on the owner's Mac (macOS 26, Apple silicon) against a test module: it builds without warnings that matter,
connects, renders the skin crisply, walks (mirrored to the left), shows the chair, the note and `arrive`, the bubble,
the envelope, the hover buttons when the pointer came near, the letters and the record; `where`, `move`, `look`
(after the owner allowed screen recording), `read` and the switch-off errors reach the stand-in Mindform. Not driven
by a test (synthetic pointer events are not allowed from a remote shell): clicking, dragging and dropping, the
line to type in with an input method, the camera, launch at login, two displays.

Tucking in (2026-12-02), on the same Mac against the real module with a chibi figure's skin: `move` `{"peek"}` to each edge
walks her there and tucks her in flush with it (below the menu bar at the top), `{"peek": false}` and another
`move` bring her out, `where` carries `peek`, she comes back tucked in after a restart, and a skin without `peek`
is tucked in as its `idle`; the owner's own pointer popped her out and she slipped back in after it had gone. Not
driven by a test: setting her down against an edge (a drag).

Hiding only while resting (2026-12-03), on the same Mac with a chibi figure's skin, watched in the `PET_DEBUG` dump: tucked in
at the right edge while idle, a `say` popped her out, she stayed out while the bubble showed and tucked in again
about three seconds after it had gone. Not watched: the pop when a turn begins (`awake`), and set down against an
edge or sent there while she works (she should stand out there and tuck in once she rests).
