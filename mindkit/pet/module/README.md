# pet

The desktop pet module. It shows the Mindform on the owner's desktop: what state it is in, what it says and which
expression it makes, and the letters it leaves there; and it brings back what the owner types to the pet, how the
owner pets it and which letters the owner has read.

It is the side in the body of the desktop pet of MindKit, `mindkit/pet/` of the Mindform repository: a body the
Mindform can be in (see `mindkit/README.md`; the design is `docs/Embodiment.md`). `mindform kit add pet` installs
it, and it keeps the contract every body keeps.

It has two sides. Toward the Mindform it is a module like the others. Toward the desktop it accepts *faces*: programs
that draw the pet (the macOS app in `mindkit/pet/macos/` of the Mindform repository, Swift; a phone's browser). A face is a Patchbay node too.
What the pet looks like, its *skin*, is the Mindform's look, a folder of the body (`look/`), not part of this
module: the Mindform takes it into whichever body it is in.

Each face is at a **place** (the owner's Mac, a phone). The Mindform is at one place at a time: only the faces there
draw it, and only there can it be touched or typed to. The faces elsewhere draw the place it is not at (the
skin's `away`: an empty chair), say where it is, and can call it over (呼唤); going is the Mindform's to decide.
At the place where it is, the owner can send it away (送走).

```
Mindform node ── 127.0.0.1:<port> ── pet module ── <face_listen>/?key=… ── face at mac   (the Mindform is here)
                                                                        ├─ face at phone (it knows it is at mac)
                                                                        └─ GET /glance, POST /act (a watch, a widget)
```

Besides the owner, the Mindform can have **guests**: people it invited itself, each with a key of their own. A
guest sees the Mindform and talks to it from a page of their own, wherever the Mindform is; see [Guests](#guests).

A place can be **carried** (a phone, a watch): when it is not open, it is in the owner's pocket, and the Mindform
can still be there; what it says there waits for him to take it out (see [Places](#places)). The design of the
phone and the watch is `docs/Mobile.md`.

## Toward the Mindform

The node `pet`, listening on `127.0.0.1:<port>`.

| Port | Direction | Type | Content |
|---|---|---|---|
| `state` | input | `application/json` | The Mindform's state (its output of the same name). |
| `say` | input | `text/plain` | What the Mindform says (its output of the same name). Shown in a speech bubble; text longer than `say_limit` is cut. |
| `express` | input | `text/plain` | The name of an expression of the skin: the pet shows it for a few seconds. `none` ends the one showing. The port's `x-doc` lists the names the skin has. |
| `letters` | input | `application/json` | The letters, all of them, from the kernel, which keeps them: `{"letters": [{"id", "title", "body", "time", "read"}]}`, the oldest first. See [Letters](#letters). |
| `embodied` | input | `application/json` | From the kernel, retained: `{"body", "place", "name"?}`, the body the Mindform is in. In another one than this, this body stands by; see [Places](#places). |
| `go` | input | `application/json` | `{"place": "mac"}`: be at another place of this body: one with a face, or left less than `settle_seconds` ago, whether `places` has told of it yet or not. A place there is not is an `error` with the places there are. See [Places](#places). |
| `move` | input | `application/json` | Walk on the screen where the Mindform is: `{"x", "y"}` (its top left, in points from the top left of the main screen, as in `where`), `{"dx", "dy"}`, or `{"to": "left" \| "right" \| "center" \| "bottom"}` of the screen it is on. The face walks it there (the skin's `walk`) inside the visible part of the screen, and answers with `where`. `{"peek": "left" \| "right" \| "top"}`: it goes to that edge of the screen and tucks in behind it (the skin's `peek`); `{"peek": false}`: it comes out and stays out. See [The screen and the eyes](#the-screen-and-the-eyes). |
| `look` | input | `application/json` | `{}`: one picture of the screen the pet is on, answered on `sight`; only if the owner has allowed it on that face, else `error`. |
| `see` | input | `application/json` | `{}` or `{"facing": "back" \| "front"}`: one picture from the camera of the face where the Mindform is, answered on `sight`; only if the owner has allowed it, else `error`. A phone takes `back` when `facing` is not given, and cannot while it is in the pocket. |
| `locate` | input | `application/json` | `{}`: where the place where the Mindform is is, roughly, answered on `location`; only if the owner has allowed it on that face (允许知道大概位置, off by default), else `error`. See [The carried place](#the-carried-place). |
| `tap` | input | `application/json` | `{}` or `{"pattern": "light" \| "double" \| "long"}` (`light` by default): touch the owner lightly, a tap on the wrist or in the hand, through the faces where the Mindform is that take it (a face takes it only while the owner allows it: 允许她碰我); else `error`. |
| `tell` | input | `application/json` | `{"to": "owner" \| "<a guest's name>", "text"}`: say it to that one alone: a bubble on that guest's faces, or on the owner's where the Mindform is. Nobody connected by that name is an `error`. See [Guests](#guests). |
| `guests` | input | `application/json` | `{"list": true}`, `{"revoke": "ann"}` or `{"tier": "friend", "name": "ann"}`: the guests; answered on `guests`. |
| `invite` | input | `application/json` | Invitations are not made here any more: whatever is sent is answered on `error` with where they are made (the gate's `card` and `invite`). |
| `text` | output | `text/plain`, `application/json` | What the owner typed to the pet, at the place where the Mindform is: `text/plain`, the words. What a guest typed, wherever the guest is: `application/json`, `{"text", "place": "guest:ann", "who": "ann", "tier": "friend"}`. |
| `touch` | output | `application/json` | The owner touched the pet, at the place where the Mindform is: `{"kind": "pet", "seconds": 2.4}`. One signal for one gesture, sent when it ends. `kind` is `pet` (stroking the head); other kinds may come later. A guest's touch, from wherever the guest is, has `"place"`, `"who"` and `"tier"` besides. |
| `places` | output, `retain` | `application/json` | Where faces show the Mindform and where it is: `{"here": "mac" \| null, "places": [{"place", "since", "last_contact"?, "pocket"?, "expires"?, "who"?, "tier"?}]}`. See [Places](#places); an entry with `who` is a guest's place. |
| `call` | output | `application/json` | `{"place": "phone"}`: someone at a place where the Mindform is not asked it to come (呼唤 on the face). The module does not move it. From a guest: `{"place", "who", "tier"}`. |
| `sent_off` | output | `application/json` | `{"place": "mac", "by": "owner"}`: someone at the place where the Mindform was sent it away (送走 on the face). It is at no place now; see [Places](#places). The kernel tells the Mindform as a move, `kernel/embodied` with `"by": "owner"` and `"sent_off": true`. |
| `read` | output | `application/json` | The owner opened a letter for the first time: `{"id", "title", "time"}`, `time` when it was opened. |
| `where` | output, `retain` | `application/json` | Where the pet is on the screen: `{"place", "x", "y", "w", "h", "screen", "screens", "peek", "by"}`, sent with `flush`. See [The screen and the eyes](#the-screen-and-the-eyes). |
| `sight` | output | `application/json` | A picture asked for with `look` or `see`: `{"kind": "screen" \| "camera", "path", "w", "h", "at", "place"}`; or a photo the owner showed the Mindform (`show` on a face): `{"kind": "photo", "by": "owner", "note"?, "path", "w", "h", "at", "place"}`. The JPEG is a file at `path`, in the module's data folder; the signal carries only the path. |
| `location` | output | `application/json` | The answer to `locate`: `{"place", "lat", "lon", "accuracy", "area"?, "at"}`. WGS-84, to two decimals (about a kilometre); `accuracy` in metres; `area` the district as the device names it ("東京都港区"). |
| `heard` | output | `application/json` | Another Mindform on the same desktop (a guest of the same Mac app) said something: `{"place", "from": "Aki", "text"}`; See [Several on one desktop](#several-on-one-desktop). |
| `company` | output, `retain` | `application/json` | Who else is on the same desktop: `{"place", "others": [{"name", "here", "x", "y", "w", "h"}]}`, sent with `flush`. See [Several on one desktop](#several-on-one-desktop). |
| `guests` | output | `application/json` | The answer to `guests`: `{"event": "list", "guests": [{"name", "tier", "created", "by", "via"?, "where": "web", "place", "connected"}], "invites": [...]}` (the invitations are the shared register's: each with who used it, over Nostr or on the page, and through whom), `{"event": "revoked", "name"}`, `{"event": "tier", "name", "tier"}`. |
| `joined` | output | `application/json` | Someone redeemed an invitation and is a guest now: `{"who": "ann", "tier": "friend", "invite": "<id>", "place": "guest:ann", "via"?: "<the friend who passed the card on>"}`. |
| `error` | output | `application/json` | A request that could not be carried out: `{"error", "request"}` (a `tell`, `guests` or `invite` that could not be done; an expression the skin does not have; a skin that cannot be read; a `go` to a place there is not, which also has `"places"`, those there are: the kernel answers `pb go` with it; a `move`, `look`, `see`, `locate` or `tap` no face could carry out (also because the place is in the pocket), or that the owner has not allowed, with `request` `{"look": {}}` and so on). |

The kernel sends `letters` and `go`, and takes `places` and `read` (see the kernel's "身体" in `docs/Design.md`):
the Mindform writes a letter with `pb emit body letter`, and moves with `pb go @phone`.

### Speaking through the pet

The bubble is what someone sitting at the owner's desktop sees of the Mindform, so what reaches `say` should be
speech, not a work log:

- in the Mindform's own voice and in the owner's language;
- short: a sentence or two — a greeting, a short report ("done", "a letter came from …"), a reminder;
- no working notes, reasoning, file paths or long lists: details go where they can be read at leisure (mail, chat),
  and the bubble may point there.

What reaches `say` is what the Mindform says with `pb say`; what its agent writes is its own thinking, and is not
sent. The module only enforces the length.

### Places

A face says at which place it is when it connects (see [Toward a face](#toward-a-face)). A place is there while a
face at it is connected, and for `settle_seconds` after the last one left: a face that reconnects at once has not
gone. Several faces may be at one place; they all show the Mindform when it is there.

- **Here** is the one place where the Mindform is. When it is at no place (the module has just started, or the
  place where it was has been without a face for `settle_seconds`), the first face that connects brings it there,
  so that someone sees it, unless that is the place it was sent away from (below). After that the module never moves it by itself: a place where it was that goes away
  leaves it at no place (`here` is `null`), even with faces elsewhere; the Mindform decides where to go.
- **`go`** `{"place"}` moves it to another place there is: one with a face, or one left less than `settle_seconds`
  ago, whether `places` has told of it yet or not (a face that has just come, after its place was renamed, can be
  gone to at once; the kernel asks the module rather than its last `places`). The faces where it was fade out; those of the new place
  fade in and receive the state, the skin and the letters, and what was showing goes along: the last words said,
  while a bubble would still show them (3.5 to 40 seconds by their length, as a face does), and the expression
  still on the face.
- **In another body.** With `standby = true` (the default) the module runs on while the Mindform is in another body,
  and hears from the kernel on `embodied` which one: `{"body": "studio", "place": "r_1", "name": "舞蹈房"}`. `here` is
  `null` on `places`; the faces' `presence` says what that place is called (`name`, else `studio@r_1`: never the name
  of a place here), so they draw `away` with where it is, and 呼唤 reaches the Mindform as `call`. No face that
  connects brings it here. When it comes back, `go` names the place, or it is at the owner's place last in touch.
- **`places`** tells the Mindform of the places, where it is, and since when each place has been there; for a
  place where someone touched or typed to it or called it, `last_contact` is the last time. It is sent when the
  places or `here` have changed and then stayed the same for `settle_seconds` (a Mac that wakes for a moment in its
  sleep does not wake the Mindform), except: at once after a `go` (also to where it is already: the kernel waits
  for it), and the first one since the module started after at most 2 seconds (so that the kernel can bring the
  Mindform back to the place it had). A place gone and `here` becoming `null` are sent as they happen: they have
  waited `settle_seconds` already. `last_contact` alone changing sends nothing; it is as it was when `places` was
  sent. Nothing is sent before the first face connects.
- **`call`**: a face where the Mindform is not can ask it to come. The module passes it on, at most once in 10
  seconds from one place, and nothing from the place where it is. A call from a place `places` has not told of yet
  sends `places` at once, before the call, so that the Mindform knows the place it is called to.
- **Sent off** (`send_off` from a face where the Mindform is; from elsewhere it is dropped): the Mindform leaves
  that place. `here` becomes `null` (the faces play `leave`), `places` is sent at once, and then `sent_off`
  `{"place", "by": "owner"}`. The place it was sent away from is kept in the data folder (`sent-off.json`, across a
  restart of the module): a face that connects there does not bring the Mindform back, while one that connects
  elsewhere still does. It comes back there when it goes there (`go`, after a call, say). The record is cleared
  whenever the Mindform is at a place again.
- Only the faces where the Mindform is are offered `state`, `say`, `express`, `letters`, `move`, `look` and `see`,
  and only their `text`, `touch`, `where`, `heard` and `company` are passed on: elsewhere it is not there to be seen or touched.
  (So for the faces with the owner's key. A guest's face is another matter: see [Guests](#guests).) Every face is offered `skin`:
  where the Mindform is not, the face draws the skin's `away`, and `arrive` and `leave` as it comes and goes. `read` counts from any face (a
  face may have opened a letter it kept from before).
- **Carried** places (a face that says `"x-carried": true` in its hello has been there: the phone's app, the
  watch) do not go when their faces have gone for `settle_seconds`: they are **in the pocket**. A place in the
  pocket is still a place: `go` goes there, and the Mindform stays there; its entry in `places` has `pocket`, since
  when (the time it was first told so). It goes, as other places go, after `pocket_seconds` (default 43200, twelve
  hours) without a word from it: a face connecting there, a `POST /act` there, a `GET /glance` of it. Taking it
  out of the pocket (a face connects) and putting it back are told like a place coming and going, once they have
  stayed so for `settle_seconds`: the owner looking at his phone for a moment wakes no one. A place in the pocket
  never brings the Mindform there by itself (it is not a face connecting), and a sent-off place stays sent-off.
- What the Mindform says while its place is in the pocket reaches the faces there when they connect again (`said`,
  below); without a push service, nothing wakes the phone: he reads it when he takes it out.
- **`expires`**: a face may say in its hello when its app stops opening (`"x-expires"`, Unix time: an app signed with
  a free account lasts seven days); the entry of its place carries what the latest hello said, so that the
  Mindform can remind the owner to install it again. A change of it is told like other changes.
- A place that came and went before the Mindform was ever told of it (a Mac in DarkWake shorter than
  `settle_seconds`) goes at once, quietly: no `places` tells of it. Not a carried one: it is in the pocket.
- When the module is stopped (the Mindform went to another body, or the module restarts), it first tells the faces
  that the Mindform is at no place, so that they play `leave` (or fade out) instead of showing it offline.

This replaces the output `faces` of before (`{"count", "faces"}`): `places` says the same and more, and one signal
wakes the Mindform once.

### Guests

The key `PET_KEY` is the owner's: whoever holds it is the owner, at every face. A pet that many people come to (a
team's) needs to know who is talking, and must not hand everyone the owner's key. So the Mindform has **guests**:
people it invited itself. Whom to invite is the Mindform's to decide, as whom to write to is; the owner sets up
nothing for it but the address (`public_url`). (These are not the guests of a Mac desktop, the other Mindforms
there: see [Several on one desktop](#several-on-one-desktop).)

- **An invitation** is the gate's to make, not this module's: `pb emit gate card '{"make": {"level": "friend"}}'`
  (a card with a link and a QR code) or gate's `invite`. The link is `<public_url>/join#<token>`; the Mindform gives
  it to the person by whatever way it talks to them. The token is after `#`, which a browser sends to no server: it
  is in no proxy's log. A name given with a one-use invitation fixes the guest's name. Listing and taking back are
  the gate's too (`invite` `{"list": true}`, `{"revoke": id}`): who joined by an invitation taken back stays.
  A Mindform without the gate (no key of its own) cannot invite anyone to the page.
- **The token** is the gate's `mindgate-invite://` invitation, signed with the Mindform's Nostr key: the same one a
  Nostr client redeems to become a contact. The page's link carries its short form, `<id>.<signature>` (base64url,
  130 characters); the whole token works as well. **This module has no key of the Mindform's**: it listens on the
  public internet, and the kernel hands it `PET_KEY` alone. It verifies the signature with the public key (`npub`
  of its settings, else `[mind] npub`), looks the invitation up in the register the modules of a body share
  (`.mindform/social/invites.json`), and notes the use there under the file's lock: uses, expiry and taking back
  are counted once for both ways of redeeming. A token signed by any other key, or one the register does not know,
  is a wrong key.
- **Joining**: the page `/join` (part of `web/`: `join.html`) reads the token, asks the module what the invitation
  is (`POST /join` `{"token"}`: `{"mindform", "tier", "expires", "name"?, "via"?, "skin"}`), shows the Mindform's name,
  look and card (`card.json`: whose Mindform it is, what it is made of), and takes a name: 1 to 32 characters, not `owner`, not the Mindform's, not one a guest has (whatever the
  case). `POST /join` `{"token", "name"}` redeems it: the module makes a key (256 random bits, `g1.…`), keeps its
  SHA-256 in `guests.json` (`{"hash", "tier", "created", "by": "invite:<id>", "via"?, "place"}` by name; the key itself is
  nowhere on disk), and gives it once in the answer (`{"key", "who", "tier", "place", "mindform"}`). The page keeps
  it in the browser (local storage, where the pet's page keeps its settings) and opens the pet's page. The
  Mindform hears `joined`. Refusals: 403 `{"error", "reason": "unknown" | "expired" | "used up" | "revoked"}` (`unknown`: not a token, not signed by the Mindform's key, not in the register, or the owner's invitation to be a master, which no page redeems), 400
  for a name that cannot be one, 409 for one that is taken (`"field": "name"`; the invitation is not used up).
- **A guest's face** connects like any face, with the guest's key. It is at the guest's own place, whatever it
  says in its hello: `guest:<name>`, or `guest:<8 or more hex digits>` when the name cannot be part of the name of
  a place. All faces of one guest are at that one place.
- **A guest is not bound to "one place at a time".** The owner's desk is one desk, and the pet stands on it or
  not; a guest's page is a window to the pet, and there is no sense in the pet leaving a team to visit one of
  them. So a guest's face is offered `state`, `say` and `express` wherever the Mindform is, and the guest's `text`
  and `touch` are passed on from the guest's own place, with `place`, `who` and `tier`. What the Mindform says
  (`say`) is heard where it is and by every guest connected: it is one pet, speaking aloud. Words for one person
  alone go by `tell`.
- **Where the Mindform is** (`here`) still is one place, and still says where it is drawn *for the owner* and where
  it walks and looks. A guest's place is in `places` (with `who` and `tier`) while a face of the guest is
  connected, so `places` says who is there; a guest's face never brings the Mindform to its place (`here` stays
  `null` with guests alone: the Mindform is seen by them all the same), and a guest's place is never carried. The
  Mindform may `go` there: then that guest's faces are also offered `said`, `move`, `look` and `see`, and it can
  walk on that screen and look at it or through that camera, under the switches of that face, as at the owner's.
  `presence` says the same to everyone; a face that holds a guest's key draws the Mindform whatever `here` is (the
  page does when its settings have `guest`).
- **What only the owner does**: send the Mindform away (`send_off` from a guest's face is dropped: `sent_off`
  always is the owner's doing), open its letters (a guest's face is not offered `letters`, and its `read` is
  dropped), show it a photo (`show`), be located or tapped (`locate`, `tap`), say who else is on a desktop and
  what they said (`company`, `heard`: a guest could speak in another's name), and everything over HTTP but the
  skin: `GET /glance` and `POST /act` answer a guest's key with 403.
- **`call`** from a guest's face is passed on with `who` and `tier`, when the Mindform is not at that place.
- **Tiers** are `acquaintance` and `friend`; the module passes the tier on with every signal and does not treat
  them differently: what a friend may ask that an acquaintance may not is the Mindform's to judge. The owner is
  not a tier the Mindform can give.
- **Managing them** (`guests`): `{"list": true}` (also the invitations, each with its `state`: `open`, `used up`,
  `expired`, `revoked`); `{"tier", "name"}`; `{"revoke": name}`: the key stops working at once, the faces that
  hold it are disconnected (close code 4001), and the name is free again. The module remembers the hashes of the
  last 1000 keys taken back, so that such a key is refused without being counted as a guess (below).
- One guest's `text`, `touch` and `call` are passed on at most 30 in a minute; more are dropped. Each wakes the
  Mindform and spends its usage: a guest who does this is one to take the key back from.
- A guest's words are a guest's: the Mindform treats what they ask as it treats a stranger's letter, by its own
  judgment, and never as the owner's.

### The card

The Mindform's card says who it is and whose: its own signed Nostr kind 0 and the owner's certificate, made by the
gate (`body/modules/gate/README.md`, “名片”) and kept in `.mindform/social/`. This module shows it, to anyone:

- `GET /card`: the page (`web/card.html`): the picture, the name, the owner's key, what it runs on.
- `GET /card.json`: `{"profile", "delegation", "npub", "relays"}`, the two events as they were signed. The page does
  not verify them; whoever wants to, does, with any Nostr tool.
- `GET /avatar.png`: the picture the card names (the first frame of the look's `idle`, enlarged).

The page `/join` shows the same card above an invitation, before anything is redeemed. Without a gate there is no
card, and the three answer 404.

### Several on one desktop

A face can be a desktop with several Mindforms on it, each a connection of its own to its own module (the Mac app:
each connection is a guest; see `mindkit/pet/macos/README.md`). What the owner types there goes to every guest whose
Mindform is there, each on its own `text`, as before. Two outputs of such a face are new, and the module passes
them on only from the place where the Mindform is, as `text` and `touch`:

- **`heard`**: what another guest said (its bubble), `{"from", "text"}` from the face, passed on with the place;
  `from` is the other Mindform's name, cut to 64 characters, `text` cut to 4000. Nothing counts or stops the
  guests' words: how long to talk is each Mindform's to judge. Each one is a signal of its own (not retained): it
  wakes the Mindform, which need not answer.
- **`company`** (retained, with `flush`): `{"others": [{"name", "here", "x", "y", "w", "h"}]}` from the face, at most
  32, passed on with the place: the other guests that are connected, whether each one's Mindform is there (`here`;
  else its empty chair), and where it stands, in points from the top left of the main screen as in `where`. A change
  of who is there or of who of them is here (or of the place) is passed on at once; a change only of where they stand
  at most once in `where_seconds`, the newest always arriving; nothing when nothing changed. A face alone on its
  desktop says `{"others": []}`: that is passed on only when the Mindform was told of someone before (since the
  module started).

A face without these outputs (the phone's app, the page, an older Mac app) is served as before.

### The screen and the eyes

A face that can (the Mac app) tells where the pet stands on the screen, walks it when asked, and takes a picture of
the screen or from the camera when asked and when the owner allows it. A face that cannot (a phone's page) does not
take `move`, `look` or `see`, and the Mindform hears on `error` that no face where it is can. Only the faces where
the Mindform is are asked, and only their `where` is passed on.

- **`where`** (retained, with `flush`): `{"place", "x", "y", "w", "h", "screen": {"id", "name", "frame", "visible",
  "scale"}, "screens": [...], "peek", "by"}`. The rectangle is the pet's picture (not its window), in points, counted from
  the top left of the main screen, downwards; a screen's `frame` and `visible` (without the menu bar and the Dock)
  are `{"x", "y", "w", "h"}` the same way. `peek` is the edge it is tucked in at, `"left"`, `"right"` or `"top"`, or
  `null`; then the rectangle is where it is tucked in, partly off the screen (a face that cannot tuck in leaves it
  out). `by` says why it was sent: `connect`, `arrive`, `move` (the answer to a
  `move`, once it has got there), `drag` (the owner carried it), `screens` (the screens changed). The module passes
  it on when it differs from the last one passed on (`by` aside, and the screens' `visible` areas, which change by a
  point while the menu bar of a waking Mac shows and hides), at most once in `where_seconds` (default 300; one that follows the Mindform's own `move` is passed on at once); the
  newest one waiting is sent when that time is up. Each one wakes the Mindform (a `places` wakes it only when `here` changed: the kernel holds the others for its next turn).
- **`move`**: the face computes where that is, keeps the pet inside the visible part of the screen it ends on (a
  point on another screen goes there), and walks it there at a steady pace (at most 8 seconds), drawn with the
  skin's `walk`, mirrored when it goes left. Being picked up by the owner stops the walk.
- **Tucked in at an edge** (`move` `{"peek": "left" | "right" | "top"}`): the face walks the pet to that edge of the
  visible part of its screen (below the menu bar for `top`) and tucks it in: only the skin's `peek` shows, half its
  head and two hands gripping the edge, flush with it (mirrored for the right edge; `peek_top` for the top). It hides
  there only while the Mindform rests (`idle`, `dreaming`, offline): when the Mindform works (`awake`, `birth`) or
  speaks (`say`), or the pointer comes near, it pops out (`pop`, `pop_top`) and is the pet as usual; a few seconds
  after the Mindform rests again, the bubble has gone and the pointer has gone, it slips back in. `where` keeps
  saying the edge it lives at while it is out. The owner tucks it in by carrying it against an edge and letting go there, and takes it
  out by carrying it away. `{"peek": false}`, or any other `move`, brings it out to stay. It stays tucked in across a
  restart of the face. A skin without `peek` is tucked in as its `idle`, mostly off the screen.
- **`look`** and **`see`**: the module asks the faces where the Mindform is with `{"id"}` on the output of the same
  name; the first answer on `sight` counts: `{"id", "kind", "jpeg": "<base64>", "w", "h"}`, or `{"id", "kind",
  "error"}`. A face takes a picture only if the owner has turned on 允许看桌面 (the screen) or 允许看摄像头 (the camera)
  on it: both are off until the owner turns them on, and a face asked while one is off answers with an error that
  says so. One picture per request, never a stream; while it is taken, an eye shows above the pet's head. The
  screen is the one the pet is on, without the pet's own windows (the other guests of a desktop are in it), at most 1600 pixels on its long edge; the camera's
  picture at most 1280. A face that has not answered after `sight_wait_seconds` (default 90: the first time, macOS
  asks the owner for permission) is an `error`; at most four pictures are waited for at once.
- The module keeps each picture in its data folder, `sight/<kind>-<time>.jpg`, the newest `sight_keep` (default 20),
  and tells the Mindform the path on `sight`: the image does not go through the kernel as a signal. The Mindform
  reads the file when it wants to see it. With `[telemetry]` on, what the Mindform reads (the picture, as the result
  of reading the file) is recorded and sent to the owner's telemetry like everything else it does.

### Letters

What is longer than a sentence or two, and is for the owner to read at leisure, can be a letter. The face shows that a
letter has come without interrupting (an envelope by the pet); the owner opens it when they like, and it stays there
to be read again. The Mindform hears on `read` when a letter was first opened; that is all it hears: not whether it
was read to the end.

The letters are the kernel's: it keeps them (`.mindform/letters.json`), takes each new one from the Mindform
(`pb emit body letter '{"id"?, "title", "body"}'`), and gives them all, with which are read, on `letters`, again
whenever one comes or is read, and to whichever body the Mindform is in. The module keeps nothing of them on disk.
It passes the letters, as they came, to the faces where the Mindform is (letters that are not well-formed are left
out), and nothing before the kernel has given them: a face keeps the ones it had.

A face says `read` when the owner opens a letter. The module tells the kernel on `read` once for each letter as it
is (a letter replaced under the same id is another letter), until the kernel's `letters` say it is read; the kernel
notes it and tells the Mindform, once. A `read` that comes while the kernel is not connected is told when it is (and one
the kernel has not confirmed is told again when it connects again); one that comes before the kernel has given the
letters waits for them.

The pet before MindKit kept the letters itself, in `letters.json` in its data directory. The kernel takes that file
over the first time it starts without letters of its own; the module leaves it where it is.

## The carried place

A phone (and a watch, the other face of the same place by default) is with the owner wherever he goes; its app is
connected only while it is open. See [Places](#places) for the pocket, and `docs/Mobile.md` for the design.

- **`locate`**: the module asks the faces where the Mindform is that subscribe to `locate` with `{"id"}`; the first
  answer on `location` counts: `{"id", "lat", "lon", "accuracy", "area"?}`, or `{"id", "error"}` (the owner has not
  turned on 允许知道大概位置; iOS does not allow it with the app in the background). The module rounds the
  coordinates to two decimals and tells the Mindform on `location`. One answer per request, never a stream; the same
  wait as for a picture (`sight_wait_seconds`). Where the owner is is his: the Mindform tells no one.
- **`tap`**: `{"pattern"}` to the faces where the Mindform is that subscribe to `tap`. A face subscribes only while
  the owner allows it (允许她碰我), so the Mindform hears on `error` both that no face can and that it is not allowed.
- **`see` `{"facing"}`**: passed to the face as `{"id", "facing"}`; a phone looks through the back camera without it.
- **`show`**: the owner shows the Mindform a photo from the face where it is (拍给她看, 选一张给她看), with a note if
  he likes: `{"jpeg": "<base64>", "w", "h", "note"?}`. It is kept like a picture (`sight/photo-<time>.jpg`) and
  told on `sight` with `"kind": "photo"` and `"by": "owner"`. It was not asked for and no switch is in the way: he
  gives it. From elsewhere it is dropped, as `text` is.

## Toward a face

The node `pet` again, listening on `face_listen`. A face connects to `ws://<host>:<port>/?key=<PET_KEY>` with the
subprotocol `patchbay.v1`, or without `?key=` and with the header `Authorization: Bearer <PET_KEY>` (a native app
sends the header: a key in the address ends up in the logs of a reverse proxy). A handshake without the right key is
refused with HTTP 401; any `Origin` is accepted with it. Without the secret `PET_KEY` the module does not listen for
faces at all. Any number of faces may be connected. The key is the owner's, or a guest's (see [Guests](#guests)):
the tables below are for a face with the owner's key; a guest's face is offered `state`, `say`, `express`, `skin`,
`presence` and `digest` wherever the Mindform is, and `said`, `move`, `look` and `see` besides where it is at the
guest's place.

**Wrong keys** are counted by the address they come from (an IPv4 address; the /64 of an IPv6 address). After
`fail_limit` of them (default 5) that address waits: one second, and twice as long for each one more, at most
`fail_seconds` (default 300); while it waits, every request from it that carries a key (a handshake, `/glance`,
`/skin`, `/act`, `POST /join`) is answered 429 with `Retry-After`, the right key too: who is behind an address is
not known, and a guess that is let through when it is right is not slowed down. The files of the page are served
all the same. A token that is no invitation of ours counts as a wrong key; a request with no key at all, a key that
was a guest's and was taken back, and an invitation of ours that is over do not: they are no guesses. An address is
forgotten an hour after its last wrong key. `fail_limit = 0` turns the counting off. Everyone behind one address
(an office, and every client of a reverse proxy that is not named in `trusted_proxies`, below) waits together:
that is why the wait is short.

Every connection on `face_listen` first reaches a small HTTP front in the module: it answers the page and the three
requests below itself, and passes a WebSocket handshake through, byte for byte, to the node's own server, which
listens on 127.0.0.1 only (websockets answers only GET, and only within the time of a handshake).

A face names its place in its `hello`, with the attribute `"x-place"`: 1 to 64 of `A-Z a-z 0-9 . _ : -` (the
owner's choice; the app's default is the device's name, a browser's `browser`). A face whose hello has no such
name is at the place named by its node ID. A face that says `hello` again with another place has moved there.
A carried face says `"x-carried": true` (see [Places](#places)); a face whose app stops opening at some time says
when, `"x-expires": <Unix time>`.

The module describes itself to each face with the outputs that are that face's own (Patchbay lets a node describe
itself per connection): to the faces where the Mindform is, every output below; to the others, `presence`,
`skin` and `digest`.
When the Mindform comes or goes, the module says `hello` again with the new outputs: a face that is offered `state`
and the rest again subscribes again and receives the retained ones; a face that is no longer offered them has its
subscriptions ended.

| Port | Direction | Type | Content |
|---|---|---|---|
| `presence` | output, `retain` | `application/json` | Where the Mindform is: `{"here": "mac" \| null, "name": "Aki"}`, to every face. A face whose place is `here` draws the Mindform; any other draws the skin's `away` (nothing, when the skin has none), says where it is, and may offer to call it. `name` is the Mindform's node ID. |
| `state` | output, `retain` | `application/json` | The Mindform's state as it arrived: `{"status": "idle" \| "awake" \| "dreaming" \| "birth" \| "unwell", "since", …}` (while `unwell`, `"trouble": {"kind", "since", "error", "resting_until"?}`: why it cannot think, and, resting for the subscription's limit, until when, in the owner's time: the faces show 想不了事情（用量到了上限，歇到 15:01）), with `"name"` added: the Mindform's node ID. While the Mindform's node is not connected to the module: `{"status": "offline", "name": …}`. |
| `say` | output | `text/plain` | What the Mindform says. |
| `express` | output | `text/plain` | The expression to show, or `none`. Only names the skin has are passed on. |
| `skin` | output, `retain` | `application/json` | The skin, whole (see below), to every face. Sent again whenever the files change. |
| `digest` | output, `retain` | `application/json` | `{"skin": "<hash>" \| null, "letters": "<hash>" \| null}`, to every face: the `hash` of the skin (as in `skin`, and the ETag of `GET /skin`) and that of the letters (as in `letters`); `null` before there is a skin, before the kernel has given the letters. A face that keeps the skin and the letters subscribes to `digest` first and to `skin` or `letters` only when its hash differs from the one it keeps (a missing or `null` hash differs): on a slow line the skin is many seconds, and a phone reconnects many times a day. |
| `letters` | output, `retain` | `application/json` | The letters, whole, the oldest first: `{"letters": [{"id", "title", "body", "time", "read"}, …], "hash"}`. `time` is when the letter came, `read` when it was first opened, or `null`; `hash` is the one `digest` gives (opaque: keep it with the letters). Sent again whenever the kernel gives them. |
| `said` | output, `retain` | `application/json` | `{"said": [{"text", "time"}, …]}`: what the Mindform said **at this place**, the last 20 of the last 24 hours, the oldest first; `time` in Unix seconds. Sent with each new one, and to the faces of a place the Mindform comes to. A face that was not connected (a phone in the pocket) has what it missed when it connects again; words said at another place are not in it. The module keeps it in `said.json` in its data folder. |
| `move` | output | `application/json` | Where to walk, as the Mindform's `move` (checked). Only a face that can subscribes. |
| `look`, `see` | output | `application/json` | `{"id"}`: take one picture of the screen (`look`) or from the camera (`see`; `{"id", "facing": "back" \| "front"}` when the Mindform said which), if the owner allows it, and answer on `sight`. |
| `locate` | output | `application/json` | `{"id"}`: say where the device is, roughly, if the owner allows it, and answer on `location`. Only a face that can subscribes. |
| `tap` | output | `application/json` | `{"pattern": "light" \| "double" \| "long"}`: touch the owner (a haptic). Subscribe only while the owner allows it (允许她碰我). |
| `text` | input | `text/plain` | What the owner typed. Passed on to the Mindform from the place where it is. |
| `touch` | input | `application/json` | A gesture, as above. Passed on to the Mindform from the place where it is. |
| `read` | input | `application/json` | `{"id"}`: the owner opened a letter. The first time counts; the module tells the kernel. An `id` that is not a letter is ignored. |
| `call` | input | `application/json` | Anything (`{}`): someone here asks the Mindform to come (呼唤). Passed on as `call` with the place, from a place where it is not. |
| `send_off` | input | `application/json` | Anything (`{}`): someone here sends the Mindform away (送走). From the place where it is only; see [Places](#places). |
| `where` | input | `application/json` | `{"x", "y", "w", "h", "screen"?, "screens"?, "by"?}`: where the pet is on the screen; from the place where the Mindform is only. |
| `sight` | input | `application/json` | The answer to `look` or `see`: `{"id", "kind", "jpeg", "w", "h"}` (a JPEG, base64) or `{"id", "kind", "error"}`. |
| `show` | input | `application/json` | `{"jpeg": "<base64>", "w", "h", "note"?}`: the owner shows the Mindform a photo; from the place where it is only. |
| `location` | input | `application/json` | The answer to `locate`: `{"id", "lat", "lon", "accuracy", "area"?}` or `{"id", "error"}`. |
| `heard` | input | `application/json` | `{"from", "text"}`: another guest of a desktop said something; from the place where the Mindform is only. See [Several on one desktop](#several-on-one-desktop). |
| `company` | input | `application/json` | `{"others": [{"name", "here", "x", "y", "w", "h"}]}`: the other guests of a desktop; from the place where the Mindform is only. |

A face subscribes each of its inputs to the output of the same name, as modules and the console do. The app's node ID
is `pet-face`. A face shows the state `offline` by itself while it has no connection to the module, unless the
Mindform was last somewhere else: then it stays as it was, showing nothing of it.

### A phone's browser

The page of a face is part of this module: `web/` (index.html, style.css and ES modules). So it is installed with the module (`kit add`), upgraded
with it (`mindform upgrade` merges `modules/pet/web/` like the rest of the module), and in the image. Its development
server, a fake of this module and its tests are in `mindkit/pet/web-dev/` of the repository (not installed).

On `face_listen` the module answers a request that is not a WebSocket handshake with a file of `web/`: `/` is
`index.html`; only files of the folder, of the types a page has (`.html`, `.js`, `.css`, `.png`, `.json`), none
hidden; anything else is 404. They are sent with a Content-Security-Policy (scripts from the page only) and
`Cache-Control: no-cache`. The page holds no secret, so it is served without the key; the handshake still needs
it. Opened as

    http(s)://<address of face_listen>/?key=<PET_KEY>&place=phone

the page connects back to where it came from (`ws(s)://` the same host) as a face at the place `phone`. (A guest
does not open it so: `/join#<token>` gives the guest a key and keeps it; from then on the plain address is the
guest's face.) A tap is a
click, pressing on the head and moving is petting; there is no right-click menu on a touch screen (a long press
gives it in some browsers, not in Safari), so the settings are reached only while the Mindform is elsewhere (the
line at the bottom of the page, or its corner when the skin has `away`), and 送走 perhaps not at all from a phone. The page does not walk the pet or take pictures: it does
not take `move`, `look` or `see`, and the Mindform hears on `error` that no face there can. The address and the key in
the query are not stored by the page. To reach it from a phone, publish `face_listen` where the phone can reach it,
best behind TLS (a reverse proxy on the host): the key is in the address.

### HTTP: a glance, the skin, one act

What cannot keep a WebSocket open (a watch, a widget, a background refresh, a shortcut) asks over HTTP, on
`face_listen`, with the key (`Authorization: Bearer <PET_KEY>`, or `?key=`; else 401 `{"error": "unauthorized"}`).
The paths count by their last part, so that a reverse proxy may keep a prefix: `wss://h/aki/` is a face at
`https://h/aki/glance`. Answers are JSON (`application/json; charset=utf-8`) and close the connection. A glance is not
a face: it does not make a place come and does not bring the Mindform anywhere; looking is not being there.

`GET /glance?place=phone[&wait=25&etag=…]`:

```json
{"name": "Aki", "here": "phone", "place": "phone", "since": 1764660000.5, "pocket": 1764663000.1,
 "skin": "<hash>", "etag": "3f2a…",
 "state": {"status": "idle", "since": …, "name": "Aki"},
 "said": [{"text": "我在你口袋里", "time": 1764663100.2}],
 "letters": {"unread": 1, "latest": {"id": "l1", "title": "一封信", "time": 1764662000.0}}}
```

- Always `name`, `here` (a place or `null`), `skin` (the hash, or `null`) and `etag`. With `place`: `place`,
  `since` (when the place came; `null` when there is no such place now), and `pocket` when it is in the pocket.
- Only when `here` is `place`: `state` (as the faces have it, or `null`), `said` (the last 5 of `said`) and
  `letters` (`unread`: letters not read and not opened on a face; `latest`: the newest of those, or `null`;
  `null` instead of the object before the kernel has given the letters). Elsewhere a glance says where it is, as a
  face elsewhere knows, and nothing more.
- `etag` (also the `ETag` header, quoted) changes whenever the answer does. With `etag` and `wait` (seconds, at most
  30) it is a long poll: the answer comes as soon as it differs from `etag`, or when `wait` is up, then with the
  same `etag` (status 200 either way). Without `etag` it comes at once.
- A glance of a place in the pocket is a word from it: it stays `pocket_seconds` more.
- 400 for a `place` that is not the name of a place or a `wait` that is not a number of seconds.

`GET /skin`: the data of the `skin` signal, `{"hash", "manifest", "files"}`, with `ETag: "<hash>"`;
`If-None-Match` with that hash (quoted or not, `W/` or not) is answered 304 without a body. 404 before there is a skin.

`POST /join` with `{"token", "name"?}`, without a key: what an invitation is, or redeem it; `GET /join` is the page
that does both. See [Guests](#guests). `GET /card` is the page of the Mindform's card, `GET /card.json` the card
itself (`{"profile": its signed kind 0, "delegation": the owner's certificate, "npub", "relays"}`) and
`GET /avatar.png` its picture: public, without a key, and 404 for a Mindform whose gate made none. See
[The card](#the-card). `GET /skin` also takes an open invitation as its key (`Authorization: Bearer
<token>`), so that the page can show who invites; `/glance` and `/act` are the owner's (a guest's key: 403).

`POST /act` with `{"place", "input", "data"}` (`Content-Length` needed; a photo fits): one input, as a carried face
at `place` that connects, sends it and leaves at once. `input` is `text` (`data` a string), `touch`
(`{"kind", "seconds"}`), `call`, `send_off` (`data` may be left out: `{}`), `read` (`{"id"}`) or `show` (a photo,
as above). The rules are a face's: the place comes if it was not there (in the pocket, since it is left at once;
the Mindform is told before a `call` from it), the Mindform is brought there when it is at no place (unless it
was sent away from there), a `text` from where it is not is dropped; a place in the pocket stays `pocket_seconds`
more. The answer, 200: `{"passed": true, "here"}` when the input was passed on (or noted, for `read`), else
`{"passed": false, "here", "why"}` (`why` in English, for the log: "a text from phone, where the Mindform is not,
is dropped"; a call again within 10 seconds; the Mindform's node not connected). 400 `{"error"}` for a body that
is not well-formed (the input's `data` too); 405 for another method; 411 without `Content-Length`; 413 above about
16 MiB.

## Behind a reverse proxy, on the public internet

`face_listen` speaks plain HTTP and WebSocket. To let people elsewhere reach the pet (guests, the owner's phone),
put a reverse proxy that ends TLS in front of it, and nothing else:

- **Publish `face_listen` on the host's loopback or a private address only**: `publish = "127.0.0.1:8716"`, never
  `0.0.0.0`. The proxy is the one door.
- **Name the proxy in `trusted_proxies`**, as the module sees it. The module runs in a container: a proxy on the
  host reaches it through Docker, so its address there is the gateway of the container's network (often
  `172.17.0.1`; `docker network inspect bridge` says), not `127.0.0.1`. Only from an address in this list is
  `X-Forwarded-For` believed, and of it the last address that is not itself in the list: what the client wrote
  before the proxy's own entry is not. Without it every client has the proxy's address, and five wrong keys from
  anyone make everyone wait.
- **Set `public_url`** to the address people open (`https://pet.example.org`, or with a path): invitations link to
  `<public_url>/join`.
- **Keep the query out of the proxy's log.** A browser cannot send a header with a WebSocket handshake, so the page
  connects with `?key=…`: over TLS nobody on the way reads it, but the proxy would write it down. Invitations are
  not in any address the proxy sees (they are after `#`).

nginx, for `https://pet.example.org/`:

```nginx
# in http { }: a log line without the query string ($uri is the path alone; $request and $request_uri have the key)
log_format pet '$remote_addr [$time_local] "$request_method $uri $server_protocol" $status $body_bytes_sent';
map $http_upgrade $connection_upgrade { default upgrade; '' close; }

server {
    listen 443 ssl;
    server_name pet.example.org;
    ssl_certificate     /etc/letsencrypt/live/pet.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/pet.example.org/privkey.pem;

    access_log /var/log/nginx/pet.access.log pet;
    add_header Strict-Transport-Security "max-age=31536000" always;
    add_header Referrer-Policy "no-referrer" always;
    client_max_body_size 20m;             # a photo to `POST /act`

    location / {
        proxy_pass http://127.0.0.1:8716; # where `publish` put face_listen
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 75s;           # longer than the 30 s a glance waits and the 10 s between pings
        proxy_buffering off;
    }
}
```

and in `mindform.toml`:

```toml
[modules.pet]
publish = "127.0.0.1:8716"
public_url = "https://pet.example.org"
trusted_proxies = ["172.17.0.1"]
```

Under a path (`location /aki/ { proxy_pass http://127.0.0.1:8716/; }`, `public_url = "https://example.org/aki"`)
everything works the same: the module counts paths by their last part, and the pages ask beside themselves.

What this does not do: the owner's key is still one key, the same at every face of the owner's, and a wrong key is
only slowed down, by address. Whoever holds a guest's key is that guest: a key is as private as the browser it is
kept in.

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
  "note": [24, 18],
  "states": {
    "idle":     {"file": "idle.png", "frames": 8, "fps": 6},
    "awake":    {"file": "awake.png", "frames": 6, "fps": 8},
    "dreaming": {"file": "dreaming.png", "frames": 4, "fps": 2},
    "offline":  {"file": "offline.png", "frames": 1},
    "away":     {"file": "away.png", "frames": 4, "fps": 2},
    "arrive":   {"file": "arrive.png", "frames": 7, "fps": 6, "loop": false},
    "leave":    {"file": "leave.png", "frames": 8, "fps": 6, "loop": false}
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
| `touch` | `[x, y, w, h]` in image pixels: where stroking counts as petting (the head). On the Mac it also divides her: a press there pets, a press elsewhere on her carries her, and the pointer shows which. Optional; default: the whole cell (on the Mac: a click anywhere pets, a drag anywhere carries). |
| `bubble` | `[x, y]` in image pixels: the point the speech bubble points at. Optional; default: top centre. |
| `note` | `[x, y]` in image pixels: where a face, at a place where the Mindform is not, pins the line that says where it is (在 mac 那边; 不在), the bottom centre of the line. Optional; default: `bubble`. |
| `states` | An animation for each state: `idle`, `awake`, `dreaming`, `birth`, `offline`. `idle` is required; a state that is missing is drawn as `idle`. And, all optional, what a face draws at a place where the Mindform is not and as it comes and goes: `away` (what is there while it is not: an empty chair), `arrive` (played once when it comes to this place, then its state) and `leave` (played once when it goes, then `away`); give `arrive` and `leave` `"loop": false`. A skin without `away` shows nothing where the Mindform is not; one without `arrive` or `leave` fades in or out instead. Also optional, for a face that moves the pet (the Mac app): `lifted` (while the owner carries it: picked up by the collar, feet off the ground), `land` (played once when it is set down; `"loop": false`) and `walk` (walking, facing right: a face mirrors it to walk left). A skin without them shows what it would show otherwise. And for being tucked in at an edge of the screen: `peek` (looping: half the head and two hands gripping the left edge, which is the first column drawn in the cell; a face mirrors it for the right edge and places the cell so that what is drawn is flush with the edge), `peek_top` (the same below the top edge: the first row drawn), and `pop` and `pop_top` (`"loop": false`: jumping out, from the peek to standing as in `idle`; a face plays them where the pet stands once out, and backwards to tuck in). Without `peek` (`peek_top`) a face tucks in `idle`, mostly off the screen; without `pop` it slides. |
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

The look a body is born with (`look/`) is the default: a slime, a round mint jelly with two dot eyes, drawn by
`skin-src/make.py` from `skin-src/slime.py`. The wizard of the boot tool replaces it with one drawn from the
appearance the owner gave, when there is one. From then on the look is the Mindform's own, like its identity:
`mindform upgrade` never merges the repository's look into a body, and `mindform repair` and the launcher's
roll-back leave it. (Before MindKit the look was in this module, `modules/pet/skin/`; `mindform upgrade` moves it
to `look/` unchanged.)

A skin for a new Mindform is drawn from a description of how it looks, by `skin-src/generate.py`:

```
python3 modules/pet/skin-src/generate.py --spec spec.json --out look --preview preview.png
python3 modules/pet/skin-src/generate.py --description "蓝色短发, maid outfit, メガネ" --print-spec
```

`--spec` is JSON or TOML (hair, eyes, skin, outfit, accessories, proportion, what it holds while awake);
`--description` reads English, Chinese or Japanese words into one and `--print-spec` shows the whole spec it ends
with; `--image` takes the colours from a PNG. The folder written has every state, expression and reaction of the
default skin, and `spec.json`, the spec it was drawn from. The same spec gives the same bytes; exit status 2 means the input
could not be used, with the reason on stderr. See `skin-src/README.md`.

The module checks a skin before it sends it: `format`, `cell`, `scale` and the state `idle` are present; every image
is a PNG inside the skin folder, `frames` × the cell width wide and the cell height high; no expression is named
`none`. It looks at the folder every few seconds and reads it again when its files have changed. A skin that fails
the check is reported on `error`, and the faces keep the skin they had.

## Settings

`[modules.pet]` (`kit add pet` writes it from `defaults.toml`): `enabled`, `embodiment = true` (it is a body of
MindKit), `standby` (it runs on while the Mindform is in another body, see [Places](#places); without it the kernel
stops it then, and the faces show nothing but that they are offline), `port`, `face_listen` (where faces connect, inside the container, e.g. `0.0.0.0:8716`), `publish` (the host
address the boot tool publishes `face_listen` on, e.g. `127.0.0.1:8716`; empty: not published), `skin` (the skin
folder, relative to the body; default `look`), `poll_seconds` (how often the module looks at the skin folder;
default 3), `settle_seconds` (how long a place stays after its last face left, and how long the places must stay the
same before the Mindform is told of a change; default 2), `say_limit` (the longest text the bubble shows, in
characters; longer text is cut with "…"; 0: no limit; default 280), `where_seconds` (how often at most `where` is
passed on; default 5), `sight_keep` (how many pictures are kept in `sight/`; default 20), `sight_wait_seconds` (how
long a face has to answer `look`, `see` or `locate`; default 90), `pocket_seconds` (how long a carried place stays in
the pocket without a word from it; default 43200, twelve hours), `public_url` (the address people elsewhere reach
the pet at, `https://…`: the gate's cards and invitations link to `<public_url>/card` and `<public_url>/join`; empty:
the card names no address), `npub` (the Mindform's public key, which invitations are verified with; default
`[mind] npub` of `mindform.toml`), `trusted_proxies` (the reverse proxies whose `X-Forwarded-For` is believed, addresses or networks as the module
sees them; default none), `fail_limit` (wrong keys from one address before it waits; default 5; 0: never),
`fail_seconds` (the longest it waits; default 300), `secrets = ["PET_KEY"]`.

In the data folder the module keeps, besides what is said above: `guests.json` (the guests, each with the hash of
their key; the hashes of keys taken back), readable by the body's user only. Deleting `guests.json` takes every
guest's key back. The invitations are not here: they are in the register of the body, `.mindform/social/invites.json`
(`lib/invites.py`), which the gate writes and this module notes each use in. (`invites.json` and `invite.key` of an
earlier version, in the data folder, are no longer read: the invitations they stood for are over.)
