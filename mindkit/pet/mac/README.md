# The Mindform desktop pet

> On the Mac this app is replaced by the native one in `../macos/` (Swift and AppKit, built with the Command Line
> Tools), which also walks the pet, lets the owner pick it up, and can look at the screen or through the camera when
> the owner allows it. This one is kept for reference and still works; its page is the phone's face.

A small transparent window on the macOS desktop that shows a Mindform: its state, what it says, the expressions it
makes, the letters it leaves you. You can type to it and pet it. It is a *face* of the pet module; the contract between the two is
`mindkit/pet/module/README.md`.

Each face is at a *place* (this Mac, a phone…), and the Mindform is at one place at a time. Where it is, the pet is
drawn; at any other place the window shows what is there while it is not (the skin's `away`: its empty chair) with
a note, “在 phone 那边” and 呼唤, and the menu-bar item says where it is (“Aki 在 phone”) and offers 呼唤 too. As it
goes and comes the skin's `leave` and `arrive` play. Where it is, 送走 in the menus sends it away. (A skin without
`away` shows nothing where the Mindform is not, as before.)

The app is a Tauri 2 shell (`src-tauri/`) around a plain web page (no framework, no build step). The page is the
whole pet and also runs in an ordinary browser, which is how it is developed and tested. It lives with the module,
in `../module/web/` (`frontendDist` in `tauri.conf.json`): the module serves the same page to a phone's browser
(see the module's README, "A phone's browser"), so it goes wherever the module is installed.

```
../module/web/  the pet: index.html, style.css and ES modules
  main.js       wires everything together
  patchbay.js   the Patchbay node: one connection, kept alive, re-made with backoff
  skin.js       reads the `skin` signal; keeps the last skin (IndexedDB)
  sprite.js     draws: state, expression, reaction; frames, timing, sharp pixels
  bubble.js     the speech bubble; the conversation record (what was said and typed, kept in local storage)
  letters.js    the letters: the envelope, the list, the letter being read; what was opened
  store.js      what is kept in IndexedDB: the skin, the letters
  gesture.js    click, petting, dragging, the menu button
  ui.js         the line to type in, the menu, the settings, the record's panel
  settings.js   address, key, place, scale (local storage; the query string in a browser)
  host.js       the only file that knows about Tauri; does nothing harmful in a browser
src-tauri/      the app: one window, a menu-bar item, five small commands (src/main.rs)
dev/            a fake pet module, a test skin, the tests, the Linux checks (their containers mount mindkit/pet)
```

## On the Mac

Needed once: Xcode's command line tools (`xcode-select --install`), Rust 1.90 or newer (`rustup update`; install
from <https://rustup.rs>), Node 22 or newer.

```sh
cd mindkit/pet/mac
npm install
npm run app          # development: builds the Rust side and opens the pet (tauri dev)
npm run build        # the app: src-tauri/target/release/bundle/macos/Mindform Pet.app
```

`npm run tauri -- <anything>` passes through to the Tauri CLI (`npm run tauri -- build --bundles dmg` for a disk
image, `npm run tauri -- build --target universal-apple-darwin` for Intel and Apple silicon in one). The app is not
signed with a developer identity; one you built yourself runs on your own Mac. Copy `Mindform Pet.app` to
`/Applications` before turning on "launch at login", which records where the app is.

`PET_DEVTOOLS=1 npm run app` opens the web inspector with the pet (development builds only).

### The address and the key

The pet module must have `PET_KEY` among its secrets and its `face_listen` published to an address the Mac can
reach (`[modules.pet]` in the Mindform's settings; see the module's README).

On first launch the settings open by themselves. Later: the menu-bar item (the small face) or a right-click on the
pet, then 设置…. Enter the address (`ws://host:8716/`; an address pasted with `?key=…` in it is taken apart) and
the key, and save. 位置 is the name of the place this pet is at: empty for this Mac's name (`hostname`, made into a
name: `Alices-MacBook-Pro.local` is `alices-macbook-pro`), or a name of your own such as `mbp` (letters, digits
and `. _ : -`). The Mindform sees it (`pet@mbp`) and goes by it. Both are kept in the webview's local storage (`~/Library/WebKit/org.intercordial.mindform.pet`),
in plain form. The page never prints the key and never shows it; the web inspector's own line about a failed
connection does show the address with the key in it, because the contract puts the key in the address.

A page cannot see why a WebSocket handshake failed, so a wrong key and an unreachable server look the same. After
three failures with an address that has never worked, the settings open and say so.

`npm run app` and the built app keep separate settings (their pages have different origins).

### Using it

| | |
|---|---|
| Click the pet | a line to type in; Enter sends it, Escape puts it away |
| Press on the head and rub | petting; one `touch` goes out when you stop |
| Press elsewhere on the pet and move | moves the pet; the place is remembered |
| Right-click the pet, or the menu-bar item | settings, the conversation record (对话记录), the letters (信件), reconnect, quit |
| Pointer on the bubble | it stays; × closes it; long speech scrolls |
| Click the envelope by the pet | the oldest letter not yet read; ‹ goes to all the letters, × or Escape puts it away |
| 呼唤 by the empty chair, in the menu-bar item, or in the right-click menu, when the Mindform is elsewhere | asks it to come here; it decides. The button says 呼唤中… and rings spread from the chair until it comes; after a minute without it, 她没有回应 for a moment. Clicking again meanwhile sends nothing |
| 送走 in the right-click menu or the menu-bar item, where the Mindform is | sends it away from here: it plays `leave` and is at no place; this place does not bring it back by itself (it comes when it goes, after a 呼唤 say) |

## In a browser, against the fake module

```sh
npm install
npm run dev
# open the address it prints: http://127.0.0.1:8715/?url=ws://127.0.0.1:8716/&key=dev
```

Type commands at the terminal (or `curl -d 'say 你好' http://127.0.0.1:8715/control`): `state awake`,
`say TEXT`, `long`, `letter TITLE`, `letters`, `express happy`, `go PLACE`, `places`, `skin dev/skin-alt`, `drop`,
`down`, `up`, `freeze`, `thaw`, `log`; `help` lists them. A page is at the place `browser`; open a second one with
`&place=phone` in its address and `go phone` to see the Mindform move. `npm run dev -- --skin ../../../body/look` shows the real art.
In the address: `&bg=%23223344` sets the backdrop, `&scale=3` the size, `&log` sends the page's warnings to the
terminal. The dashed outline is where the app's window would end.

## Checks

| Command | What it does |
|---|---|
| `npm test` | The page in headless Chrome against the fake module: 25 tests of everything the pet does (places, the look where it is not, 呼唤 and 送走 included), and 3 without a browser of `presence.js` (`dev/unit.mjs`), and of what the page asks of the window in the app (the real `window.__TAURI__` script on a fake of what lies under it; every command is checked against `capabilities/default.json`). Screenshots go to `dev/shots/`. `PET_BROWSER=webkit` or `chromium` picks another browser. |
| `npm run test:webkit` | The same in WebKit, the engine of the app's webview, in Playwright's container. |
| `npm run test:real` | The page against the real module `mindkit/pet/module/node.py` with the look of a new body, `dev/real-mindform.py` standing in for the Mindform and its kernel (needs `uv`). |
| `npm run check` | `cargo check` in a container, for Linux and for `aarch64-apple-darwin`: the second type-checks the macOS-only code without a Mac. It also validates `tauri.conf.json` and the capability file. |
| `npm run smoke` | Builds the app for Linux, runs it without a screen against the fake module, moves the pointer over it and clicks it, and prints what the page reported. |

The last three need Docker (or `uv`) and are for the Linux machine; `npm test` runs anywhere with Chrome
(`PET_BROWSER=chromium` after `npx playwright-core install chromium` otherwise).
`npm run skin` and `npm run icons` regenerate the test skins and the placeholder icons
(`npm run tauri -- icon art.png` makes the bundle icons from real art; `src-tauri/icons/tray.png` is the menu-bar
icon, black on transparent).

## How it works

- **One window**, sized from the skin: `cell × scale` at the bottom, 260 px of room above for the bubble, the line
  to type in, the menu and the panels, at least 300 px wide. The window keeps this size; nothing is resized when
  the bubble appears, so the pet never jumps.
- **Clicks go through the empty part.** A transparent window still takes clicks on its transparent pixels. The
  page asks the Rust side where the cursor is (25 times a second while it is near, 7 times otherwise) and, while
  the cursor is over a part of the window where nothing is drawn (including the transparent pixels of the pet's own
  cell), tells the window to ignore the cursor. With a panel open the whole window is solid. Can be turned off in
  the settings.
- **Dragging** asks the system to move the window (`startDragging`). If pointer movement keeps arriving, the
  system did not take the drag, and the page moves the window itself.
- **The connection** is re-made for ever, after 1 s, 2 s, 4 s … up to 30 s. A connection that died silently
  (sleep, a network that went away) is noticed: after 15 s of silence the page subscribes to an output the module
  does not have, which the module must answer with `ended`; no answer in 10 s and the connection is dropped. After
  sleep, or when the network returns, it checks at once.
- **The skin** is kept by its hash, so the pet appears at once on launch and stays while offline. Before any skin
  has arrived a grey placeholder is drawn. A skin that cannot be read changes nothing.
- **The conversation record** (对话记录 in the menu): what the Mindform said in the bubble and what the owner typed
  to it, each with the time and who said it (the Mindform's name, or 我), the newest at the bottom; new words are
  added while it is open. The newest 200 are kept in the webview's local storage, next to the settings, and survive a
  restart. 清空 empties it after a second click. The record is this app's own: it holds only what arrived while the
  app was running (the module keeps no history), and another face, or `npm run app`, has its own.
- **One place at a time.** The page says its place in its hello (`x-place`). The module's `presence` says where
  the Mindform is; where that is not this place, it plays the skin's `leave` once and then draws `away` (its empty
  chair) with a note pinned at the skin's `note` point: where it is (在 phone 那边, or 不在) and 呼唤. The envelope
  fades out, what was open is put away, letters cannot be opened, and a click on the chair opens nothing (a
  right-click gives the menu: 呼唤, the settings, the record). The window takes clicks on the chair and the note
  only, as on the pet. Where it comes, `arrive` plays once, then its state, and the module hands over what it was
  saying and its expression (an expression that arrives before the skin waits for it). A skin without `away` (or
  `arrive`, `leave`) behaves as before: the pet fades out (0.6 s) and the window lets every click through (the
  settings and the record still open from the menu-bar item, and then the window takes the clicks); it fades in as
  it comes. Whether the Mindform was elsewhere is remembered: the app starts as it was last. While there is no
  connection the page stays as it was: elsewhere it shows the chair (or nothing), here the pet offline.
- **呼唤 and 送走.** 呼唤 sends `call` once and waits up to a minute for the Mindform to come (`presence.js`, the
  `Caller`): 呼唤中… on the button and in the menu-bar item, rings around the chair; 她没有回应 for four seconds if it
  has not come; a click meanwhile sends nothing. 送走 (only in the menus, where the Mindform is, so that no stray
  click sends it away) sends `send_off`; the module takes the Mindform away from this place.
- **Letters** are for what is longer than a bubble. The kernel keeps them, and the module passes them all on, with which are read;
  while one is not read, an envelope stands by the pet's feet (it hops when a letter comes, and nothing else
  happens: no bubble, no panel, no focus taken). Clicking it opens the oldest unread letter in a panel that may take
  the whole window and scrolls; ‹ lists all the letters, the newest first, and any can be opened again. Each letter
  that comes is also an entry in the conversation record (信 and its title), which opens it. Opening a letter sends
  `read`; one opened while there is no connection is remembered and told when the module is back. The last list of
  letters is kept (IndexedDB), so they can be read offline and on the next launch. The body is shown with
  Markdown's headings, lists, quotes, code and bold, made into elements here; nothing in it is taken as markup.
- **What the Mindform says is text**, never markup: it only becomes text nodes. The app's Content-Security-Policy
  (in `tauri.conf.json`; the dev server sends the same one) allows scripts from the app only.
- While the Mindform is offline (no connection, or the module says so), what you type stays in the line with a
  note, and petting still plays but sends nothing: the module would drop both.

## Not tried on a real Mac

Everything above was checked on Linux: the page in Chrome and WebKit, the Rust side compiled for both systems and
run on Linux. What only a Mac can show, most likely to need attention first:

1. **Transparency.** `transparent: true` with `macOSPrivateApi: true` should give a clear window with no shadow.
   If the window comes up white or grey, that is where to look.
2. **Dragging.** Whether `startDragging`, asked for after the pointer has already moved, takes the drag. If not,
   the fallback moves the window from the page, which works but may lag behind the pointer a little.
3. **Click-through.** The cursor arithmetic follows how tao reports positions on macOS today (see `cursor` in
   `src/main.rs`); with two displays of different scale it is worth a look. If clicks land wrong, turn off
   空白处让鼠标点穿 in the settings (the menu-bar item always reaches them).
4. **Typing.** The window takes the keyboard when the line opens (`setFocus`). The app is an accessory (no Dock
   icon), and whether its window becomes key at once, and Chinese input methods compose properly in it, is untested;
   the Enter that confirms a composition is ignored in both of the ways browsers report it.
5. **Clicking the pet takes focus** from the app you were in, as any window does. See below.
6. **`ws://` to a host name.** `Info.plist` lifts App Transport Security so that a plain `ws://` address works for
   a name and not only for an IP address. Untested; `wss://` or an IP address avoids the question.
7. **Launch at login** (the autostart plugin, a LaunchAgent): compiled and wired, never run.
8. **Full-screen apps.** The pet is on every Space but will probably not show over a full-screen app.
9. **The top of the screen.** The window is taller than the pet; dragged to the very top, the bubble is off-screen.
10. The menu-bar icon (a template image) and the tooltip on the pet: cosmetic.

## What a better version would need

- A non-activating panel (`NSPanel`) instead of a window, so that petting does not take focus from the app in
  front, and the pet can float over full-screen apps. That is native code, or the `tauri-nspanel` plugin.
- A global mouse monitor on the Rust side instead of asking for the cursor on a timer.
- The bubble in a window of its own, so the pet's window can be exactly the pet and sit anywhere on the screen.
- The key in the Keychain.

## Documentation relied on

- The configuration schema, <https://schema.tauri.app/config/2>: window options, `macOSPrivateApi` (it says: a
  no-op from Tauri 2.12.1, the APIs are always on; set here anyway together with the `macos-private-api` feature),
  `security.csp`, `bundle`, the `Info.plist` next to the configuration being merged in.
- <https://v2.tauri.app/learn/system-tray/>, <https://v2.tauri.app/learn/window-customization/> (the permission
  for `startDragging`), <https://v2.tauri.app/plugin/autostart/>, <https://v2.tauri.app/security/csp/>,
  <https://v2.tauri.app/start/prerequisites/>.
- The sources that `cargo` fetched: `tauri 2.12.7` (`scripts/bundle.global.js` for the names under
  `window.__TAURI__`), `tao 0.37.3` (macOS: how `cursor_position`, `outer_position` and `drag_window` behave),
  `tauri-plugin-autostart 2.7.0` (its commands and permissions). Versions are pinned by `src-tauri/Cargo.lock`.
