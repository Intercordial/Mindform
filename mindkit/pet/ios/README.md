# The iPhone app

> **Experimental.** Not part of the first release and not supported: it may not build, it changes without
> notice, and nothing outside it depends on it. The first release has the Mac app (`../macos/`) and, on a phone, the
> page the module serves.

A face of the pet module on the owner's iPhone: the Mindform at the place `phone`, carried in his pocket. The design
is `docs/Mobile.md` of the Mindform repository; the protocol is the module's README (`../module/README.md`, "Toward a
face" and "HTTP: a glance, the skin, one act"). It shares PetCore (`../core`) with the Mac app.

This is the first cut of 第 1 阶段: pairing (a `mindform-pet://pair?…` link, or typed), drawing her from the skin
(kept, so a cold start shows her at once), the bubble, touch, typing, the letters and the record (with what she said
while the phone was closed, from `said`), the empty chair with 呼唤, and 送走 in two steps.

```
ios/
  MindformPet.xcodeproj   Xcode 16+ synchronized folders: files in Shared/ and Phone/ are in the app by being there
  Shared/                 SwiftUI for the iPhone and (later) the Watch: Stage (what is drawn now), Figure, bubble, note
  Phone/                  the app: Face (the face: Link, Glance, Cache), the screens, settings and the Keychain
  Config/                 Base.xcconfig (in git), Signing.example.xcconfig → Signing.xcconfig (yours, not in git)
```

Not yet (marked `TODO` in the code): scanning the QR code inside the app (the Camera app opens the link meanwhile),
background refresh and local notifications, 给她看 (`show`), the 「隐私」 page with its five switches (location,
camera, 听, 说出声, haptics), stroking across her head; the Watch app, widgets and shortcuts (第 2 阶段).

## In the simulator

Needs Xcode 16 or later (built with 27.2). No Apple ID, no `Signing.xcconfig`:

```sh
cd mindkit/pet/ios
xcodebuild -project MindformPet.xcodeproj -scheme MindformPet -configuration Debug \
  -destination 'platform=iOS Simulator,name=iPhone 18 Pro' -derivedDataPath build build
xcrun simctl boot 'iPhone 18 Pro'; open -a Simulator
xcrun simctl install booted build/Build/Products/Debug-iphonesimulator/MindformPet.app
xcrun simctl launch booted org.intercordial.mindform.unsigned.pet
```

Or open `MindformPet.xcodeproj` in Xcode and Run. Pair it by typing the address (as the Mac app has it, e.g.
`ws://100.x.y.z:8716/`) and the key, or with a link, `mindform-pet://pair?a=ws%3A%2F%2F100.x.y.z%3A8716%2F&k=<PET_KEY>&p=sim`.
`xcrun simctl openurl booted "<link>"` works, but iOS asks first ("在 Mindform 中打开?"), which a script cannot
answer. A debug build also takes the link from a file, once, and deletes it, which keeps the key off the command line:

```sh
D=$(xcrun simctl get_app_container booted org.intercordial.mindform.unsigned.pet data)
mkdir -p "$D/Documents" && print -r -- "<link>" > "$D/Documents/pair-link"   # then bring the app to the front
```

The simulator runs on the Mac, so it reaches what the Mac reaches (Tailscale). Name the place something other than
`phone` while testing (`p=sim`), so that the Mindform is not called to the phone it knows. Launched with
`-carried NO` (`xcrun simctl launch booted <id> -carried NO`) the app does not say it is carried: closed, its place
goes after `settle_seconds` instead of staying in the Mindform's pocket for `pocket_seconds` (twelve hours). A test
face that is open for less than `settle_seconds` is never told to the Mindform at all.

## On the iPhone, with a free Apple ID

A free account (a Personal Team) is enough. Its builds open for seven days.

1. Xcode › Settings › Accounts: add your Apple ID. You get a Personal Team.
2. `cp Config/Signing.example.xcconfig Config/Signing.xcconfig` and fill in `DEVELOPMENT_TEAM` (the team's ID: in
   Accounts, or in the target's Signing & Capabilities once you have picked the team there) and a `BUNDLE_PREFIX`
   only yours (e.g. `io.<your domain>.mindform`; the app is `<prefix>.pet`).
3. On the iPhone: Settings › Privacy & Security › Developer Mode, on (it restarts). Connect it to the Mac with a cable
   the first time; in Xcode › Window › Devices and Simulators tick "Connect via network" to do without it later.
4. In Xcode choose the scheme `MindformPet` and the iPhone, Run. The first time, on the iPhone: Settings › General ›
   VPN & Device Management, trust your developer certificate.
5. Pair: open the pairing link on the phone (scan its QR code with the Camera app), or type the address and the key.
   The phone reaches the module through Tailscale (the Tailscale app on the phone, the same tailnet). Use the host's
   MagicDNS name, `ws://<host>.<tailnet>.ts.net:8716/`, not its `100.x` address (see below).

### Tailscale: the name, not the address

Found in the iOS 27.2 simulator: App Transport Security lets the WebSocket go to `ws://100.x.y.z:8716/`, but refuses
plain HTTP to the same address (`-1022`), so `GET /glance` and `POST /act` fail there (the app still works over the
WebSocket alone, without the glance on coming back and without 呼唤 or a line sent again while disconnected).
`NSAllowsLocalNetworking` does not cover `100.64.0.0/10`, and ATS takes no exception for an IP address. The Info.plist
has one exception, for `ts.net`: with the MagicDNS name both work. A pairing link may give both (`a=` the name, `a=`
the address); the app tries them in order.

A tailnet address (`100.64.0.0/10` or `*.ts.net`) is reached directly, never through a proxy of the system: a Mac (or
a phone) with Clash or the like set as the HTTP proxy would send it there, and the proxy answers 502.

### Every week

A free account's signature lasts seven days; then the app does not open. Run it again from Xcode (step 4) within the
week: the pairing (the key is in the Keychain), the letters and the record stay. The app tells the module when its
signature ends (`x-expires` in its hello; the place's `expires` in `places`), so the Mindform can remind you the day
before. The settings page shows the date too.

## How it behaves

- **The key** is in the Keychain (this device only, after first unlock; not iCloud), never in the user defaults. The
  app sends it as `Authorization: Bearer …` on the WebSocket handshake and on every HTTP request, never in an address.
- **In front**: one WebSocket (`Link`), as the Mac app. **To the background**: it sends the reads that wait and closes
  the connection; the module keeps the place in his pocket (`"x-carried": true`). **Back in front**: it draws what it
  kept (skin, last presence, letters), asks `GET /glance` (where she is, in a few hundred bytes) and connects again;
  `digest` says whether the skin and the letters have to come again. A change of network nudges the connection;
  on cellular the handshake may take 20 seconds.
- **Without a connection**: what was known is drawn greyer, with "连不上 · 上次她在 X 那边（…前）". 呼唤, 送走 and a
  line sent again go as one `POST /act`; an answer of 200 with `"passed": false` is shown as not delivered. A line
  that did not reach her stays under the field, 没送到, until you tap it: never sent by itself.
- **Several addresses** (a pairing link may have more than one `a=`): tried in order, two failures each, the one that
  worked first next time.
