# The face page: development server and tests

The page in `../module/web/` is the pet's face in a browser (a phone opens it from the module's `face_listen`, see
the module's README, "A phone's browser"). This folder is how it is developed and tested: a fake pet module
(`fakepet.mjs`), a server for the page and the fake (`server.mjs`), test skins (`skin/`, `skin-alt/`, written by
`make-skin.mjs`), and the tests. It is not part of the module: nothing here is installed into a body or the image.

Needed: Node 22 or newer; for the browser tests Chrome, or Playwright's Chromium
(`npx playwright-core install chromium`, then `PET_BROWSER=chromium`), or Docker for `npm run test:webkit`.

## In a browser, against the fake module

```sh
npm install
npm run dev
# open the address it prints: http://127.0.0.1:8715/?url=ws://127.0.0.1:8716/&key=dev
```

Type commands at the terminal (or `curl -d 'say 你好' http://127.0.0.1:8715/control`): `state awake`,
`say TEXT`, `long`, `letter TITLE`, `letters`, `express happy`, `go PLACE`, `places`, `skin skin-alt`, `drop`,
`down`, `up`, `freeze`, `thaw`, `log`; `help` lists them. A page is at the place `browser`; open a second one with
`&place=phone` in its address and `go phone` to see the Mindform move. `npm run dev -- --skin ../../../body/look`
shows the real art. In the address: `&bg=%23223344` sets the backdrop, `&scale=3` the size, `&log` sends the
page's warnings to the terminal.

## Checks

| Command | What it does |
|---|---|
| `npm test` | The page in a headless browser against the fake module: everything the pet does (places, the look where it is not, 呼唤 and 送走 included), and, without a browser, `presence.js` (`unit.mjs`). The page is held to the Content-Security-Policy the module serves it with. Screenshots go to `shots/` (`PET_SHOTS=0`: none). `PET_BROWSER=chrome` (default), `chromium` or `webkit` picks the browser. |
| `npm run test:webkit` | The same in WebKit, in Playwright's container (Docker). |
| `npm run test:real` | The page against the real module `../module/node.py` with the look of a new body, `real-mindform.py` standing in for the Mindform and its kernel (needs `uv`). |
| `npm run test:join` | An invitation redeemed in a browser, against the real module, which serves the pages itself: `/join#<token>`, a name, the pet as a guest sees it, the key taken back (needs `uv`, or a `python3` that has `websockets`). |

`npm run skin` writes the test skins again. Each animation of `skin/` has its own body colour, so a test can tell
from one pixel which animation is on the canvas.
