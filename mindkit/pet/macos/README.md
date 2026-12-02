# Mindform Pet for macOS (Swift)

The Mindform on the macOS desktop: a face of the pet module, native (Swift and AppKit), built with the Command Line
Tools alone. The contract between the two is `mindkit/pet/module/README.md`. It replaces the Tauri app of
`../mac/` on the Mac; a phone keeps using the page the module serves.

What it does, as the Tauri app did: connects with the address, the key and the place from its settings, and
reconnects for ever; draws the skin's states, expressions and reactions frame by frame, scaled without smoothing;
the speech bubble above the head; the envelope at the feet while a letter is unread, and the letters (信件) with
Markdown's headings, lists, quotes, code and bold; typing to the Mindform; the conversation record (对话记录); where
the Mindform is elsewhere, the skin's `away` with the note 「在 X 那边」/「不在」 and 呼唤 (呼唤中…, rings around the
chair, 「她没有回应」 after a minute), `arrive` and `leave` as it comes and goes; 送走 where it is; the menu-bar item;
launch at login; the settings window.

And what is new:

| | |
|---|---|
| Click on her | petting: one `touch` `{"kind": "pet", "seconds"}` (how long the press lasted), and the skin's `petted` |
| Press and drag | carries her (the skin's `lifted`: picked up by the collar, feet dangling); `land` plays once when she is set down, inside the visible part of the screen; then `where` |
| The pointer near her | round buttons fade in beside her: 说话 (a line to type in; Enter sends, Escape puts it away), 信, 呼唤 or 送走 (送走 asks for a second click), 设置; they fade out when it leaves |
| The pointer on a transparent pixel | goes through to what is underneath (the alpha of the frame being shown) |
| Right-click on her, or the menu-bar item | 呼唤 or 送走, 说话…, 信件, 对话记录, 允许看桌面, 允许看摄像头, 登录时启动, 设置…, 重新连接, 退出 |
| `move` from the Mindform | she walks there (the skin's `walk`, mirrored to the left), not a jump, inside the visible part of the screen; then `where` |
| `look` / `see` from the Mindform | one picture of the screen she is on (without her own windows; long edge ≤ 1600 px) or from the camera (≤ 1280 px), JPEG, answered on `sight`, **only if 允许看桌面 / 允许看摄像头 is on** (both off by default; in the settings and the menu-bar item); an eye shows above her head for about two seconds |

Everything she is is a panel that never takes the focus, on every Space and over full-screen apps; the bubble and the
line to type in are small windows of their own that go where she goes.

## Build and install (no Xcode)

Needed once: the Command Line Tools (`xcode-select --install`), macOS 14 or newer.

```sh
cd mindkit/pet/macos
scripts/bundle.sh             # swift build -c release, then .build/Mindform Pet.app, signed ad hoc
scripts/bundle.sh --install   # and copy it to "/Applications/Mindform Pet (Swift).app"
scripts/test.sh               # the tests of PetCore (Swift Testing)
open "/Applications/Mindform Pet (Swift).app"
```

`bundle.sh` writes `Info.plist` (`LSUIElement`: no Dock icon; `NSCameraUsageDescription` and
`NSScreenCaptureUsageDescription`: what macOS shows when it asks; App Transport Security lifted for `ws://` to a
host name) and signs the bundle ad hoc with the hardened runtime and the camera entitlement. An ad hoc signature
runs on the Mac it was built on. **Each build is a new signature**: macOS asks again for the screen and the camera
the first time after it, and the older entry stays in System Settings › Privacy & Security until removed.

Its identifier is `org.intercordial.mindform.pet.swift`, so it does not share settings with the Tauri app; quit that
one (or set another 位置) before using this one at the same place. Turn on 登录时启动 only once it is in
`/Applications`: it registers the app where it is (`SMAppService`; macOS may ask the owner to approve it in System
Settings › General › Login Items).

## Settings

On first launch the settings open by themselves (later: 设置 beside her, the menu-bar item, or a right-click). 地址:
`ws://host:8716/` (an address pasted with `?key=…` is taken apart); 密钥: the module's `PET_KEY`; 位置: the name of
this place, empty for the Mac's name (`Alices-MacBook-Pro.local` is `alices-macbook-pro`); 大小: the skin's scale
or another; 空白处让鼠标点穿; 登录时启动; 允许看桌面; 允许看摄像头.

They are kept in the user defaults (`defaults read org.intercordial.mindform.pet.swift`), the key in plain form, as the
Tauri app kept it in its webview's storage. The last skin, the letters and the record are in
`~/Library/Application Support/Mindform Pet (Swift)/`, so she appears at once on launch and the letters can be read
offline.

## The screen and the eyes

- `where` goes to the module after connecting, after she arrives, after a walk, after she is set down, and when the
  screens change: `{"x", "y", "w", "h", "screen": {"id", "name", "frame", "visible", "scale"}, "screens", "by"}`, in
  points from the top left of the main screen. The module passes on only what changed, at most every few seconds.
- `move` is computed here: `{"x", "y"}` (her top left), `{"dx", "dy"}`, `{"to": "left" | "right" | "center" |
  "bottom"}` of the screen she is on; the end is kept inside the visible part of the screen it is on. She walks at
  about 160 points a second, a little faster far, at most 8 seconds. Picking her up stops the walk.
- `look`: ScreenCaptureKit, one screenshot (`SCScreenshotManager`) of the display she is on, without this app's
  windows. The first time, macOS asks the owner (Screen & System Audio Recording); until it is allowed, the answer
  is an error that says so. `see`: AVFoundation, a capture session that runs until it has a settled frame (the tenth,
  or 1.5 s) and stops: the camera's light is on for about that long. The first time macOS asks (Camera).
- With a switch off, the answer is `{"id", "kind", "error": "the owner has not allowed …"}`: the module tells the
  Mindform on `error`. Nothing is taken without a request, and nothing is kept on the Mac.
- The pictures go to the module and are kept there as files (see its README); with the Mindform's telemetry on, what
  it reads is recorded too.

## How it is made

```
Package.swift
Sources/PetCore/        what can be tested without a screen
  Patchbay.swift        the Patchbay node: one connection, kept alive (pings), re-made with backoff 1 s … 30 s
  Places.swift          address and key, the name of the place, passages, the note, 呼唤 (Caller), the letters
  Skin.swift            the `skin` signal into frames (CGImage) and the alpha of every pixel
  Animator.swift        which layer and frame to draw: carried (lifted), passage (arrive, leave, land), walking,
                        reaction, expression, state
  Geometry.swift        coordinates for the Mindform (top left, downwards), where `move` ends, how long a walk takes
Sources/MindformPet/    the app
  Controller.swift      everything wired together (as web/main.js), the menus, walking, pictures
  PetWindow.swift       the panel, the pet (a layer, nearest-neighbour), the buttons, envelope, note, rings, eye; the pointer
  Bubble.swift          the speech bubble and the line to type in
  Panels.swift          the letters, the record, the settings, launch at login
  Capture.swift         ScreenCaptureKit and AVFoundation
  Store.swift           the settings (user defaults), the files kept
Tests/PetCoreTests/     Swift Testing
scripts/                bundle.sh, test.sh, Info.plist, entitlements.plist
```

Click-through: the panel's `ignoresMouseEvents` follows the pointer (a global and a local mouse monitor, and a
timer five times a second): it takes the pointer over an opaque pixel of the frame being shown and over the
buttons, and lets it through elsewhere. With 空白处让鼠标点穿 off, the whole picture takes it.

Tests: XCTest comes only with Xcode; the Command Line Tools have Swift Testing (`Testing.framework`) but not its
Foundation overlay, so `scripts/test.sh` adds the framework path and turns off cross-import overlays.

`PET_DEBUG=/tmp/pet-debug.json` (`open --env PET_DEBUG=… "…app"`) writes what the pet is doing to that file every
second (never the key); a file `/tmp/pet-debug-do` naming `settings letters history ask` draws those windows into
`/tmp/pet-snap-<name>.png` without showing them. For development only.

## Not verified

Checked on the owner's Mac (macOS 26, Apple silicon) against a test module: it builds without warnings that matter,
connects, renders the skin crisply, walks (mirrored to the left), shows the chair, the note and `arrive`, the bubble,
the envelope, the hover buttons when the pointer came near, the letters and the record; `where`, `move`, `look`
(after the owner allowed screen recording), `read` and the switch-off errors reach the stand-in Mindform. Not driven
by a test (synthetic pointer events are not allowed from a remote shell): clicking, dragging and dropping, the
line to type in with an input method, the camera, launch at login, two displays.
