#!/usr/bin/env python3
"""The pet module: the Mindform on the owner's desktop. One process, two Patchbay nodes, both named `pet`.

It is a body of MindKit (mindkit/README.md): the Mindform is in it or not, and within it at one place at a time.
A place is where faces show the pet: the owner's Mac, a phone. Each face says at which place it is; the Mindform is
drawn only at the place where it is (`here`), and the faces elsewhere know it is elsewhere. While it is in another body
the module runs on (`standby`): the Mindform is at no place here, and the faces show where it is and can call it.

Toward the Mindform, on 127.0.0.1:<port>:

    in  state     application/json   the Mindform's state (its output of the same name)
    in  say       text/plain         what the Mindform says
    in  express   text/plain         the name of an expression of the skin, or `none`
    in  letters   application/json   the kernel's letters, all of them: {"letters": [{"id", "title", "body", "time", "read"}]}
    in  go        application/json   {"place"}: be at another place of this body
    in  embodied  application/json   {"body", "place", "name"?}: which body the Mindform is in, from the kernel
    in  move      application/json   {"x", "y"} | {"dx", "dy"} | {"to": "left" | "right" | "center" | "bottom"}: walk there;
                                     {"peek": "left" | "right" | "top"}: tuck in at that edge; {"peek": false}: come out
    in  look      application/json   {}: one picture of the screen the pet is on, if the owner allows it
    in  see       application/json   {} | {"facing": "back" | "front"}: one picture from the camera, if the owner allows it
    in  locate    application/json   {}: where the place is, roughly, if the owner allows it
    in  tap       application/json   {} | {"pattern": "light" | "double" | "long"}: a touch on his wrist or in his hand
    in  tell      application/json   {"to": "owner" | a guest's name, "text"}: say it to that one alone
    in  guests    application/json   {"list": true} | {"revoke": name} | {"tier", "name"}: the guests, answered on `guests`
    in  invite    application/json   no longer made here: answered on `error` with where they are made (the gate's
                                     `card` and `invite`)
    out text      text/plain         what the owner typed to the pet, where the Mindform is; from a guest, wherever
                  application/json   the guest is: {"text", "place", "who", "tier"}
    out touch     application/json   the owner touched the pet, where the Mindform is: {"kind": "pet", "seconds": 2.4}
    out places    application/json   retained: {"here", "places": [{"place", "since", "last_contact"?, "pocket"?, "expires"?}]}
    out call      application/json   someone at a place where the Mindform is not asks it to come: {"place"}
    out sent_off  application/json   the owner sent the Mindform away from the place where it was: {"place", "by": "owner"}
    out read      application/json   the owner opened a letter for the first time: {"id", "title", "time"}
    out where     application/json   retained: where the pet is on the screen: {"place", "screen", "x", "y", "w", "h", "screens",
                                     "peek", "by"}
    out sight     application/json   a picture taken for `look` or `see`, or one the owner showed (`kind` "photo", "by": "owner",
                                     "note"?), kept in the data folder: {"kind", "path", "w", "h", "at", "place"}
    out location  application/json   the answer to `locate`: {"place", "lat", "lon", "accuracy", "area"?, "at"}, two decimals
    out heard     application/json   another Mindform on the same desktop said something, where the Mindform is:
                                     {"place", "from", "text"}
    out company   application/json   retained: who else is on the same desktop, where the Mindform is:
                                     {"place", "others": [{"name", "here", "x", "y", "w", "h"}]}
    out guests    application/json   the answer to `guests`: {"event": "list" | "revoked" | "tier", ...}
    out joined    application/json   someone redeemed an invitation and is a guest now: {"who", "tier", "invite", "place",
                                     "via"?}
    out error     application/json   a request that could not be carried out: {"error", "request"}

Toward the faces, the programs that draw the pet, on `face_listen`, for a handshake that carries the key. A face
names its place in its hello (`"x-place"`); without one, its node ID is its place.

    out presence  application/json   retained, to every face: {"here": place | null, "name"}; in another body, `here` is
                                     what that place is called, or `body@place`: never the name of a place here
    out skin      application/json   retained, to every face: {"hash", "manifest", "files"}, the skin folder whole
    out digest    application/json   retained, to every face: {"skin": hash | null, "letters": hash | null}: subscribe to
                                     `skin` and `letters` only when they differ from what the face keeps
    out state     application/json   retained: the Mindform's state with its "name"; {"status": "offline", "name"}
                                     while the Mindform's node is not connected
    out say       text/plain         what the Mindform says
    out express   text/plain         a name the skin has, or `none`
    out letters   application/json   retained: {"letters": [...], "hash"}, as the kernel gave them
    out said      application/json   retained: {"said": [{"text", "time"}]}: the last words said at this place, oldest first
    out move      application/json   where to walk: as the Mindform's `move`
    out look      application/json   {"id"}: take one picture of the screen (a face may refuse: the owner's switch)
    out see       application/json   {"id", "facing"?}: take one picture from the camera (likewise)
    out locate    application/json   {"id"}: say where the device is, roughly (likewise)
    out tap       application/json   {"pattern"}: touch him (a face subscribes only while the owner allows it)
    in  text      text/plain         passed on to the Mindform, from the place where it is
    in  touch     application/json   passed on to the Mindform, from the place where it is
    in  read      application/json   {"id"}: the owner opened a letter
    in  call      application/json   anything: "come here", from a place where the Mindform is not
    in  send_off  application/json   anything: "go away from here", from the place where the Mindform is
    in  where     application/json   where the pet is on the screen, from the place where the Mindform is
    in  sight     application/json   the answer to `look` or `see`: {"id", "kind", "jpeg", "w", "h"} or {"id", "kind", "error"}
    in  show      application/json   {"jpeg", "w", "h", "note"?}: the owner shows the Mindform a photo, from where it is
    in  location  application/json   the answer to `locate`: {"id", "lat", "lon", "accuracy", "area"?} or {"id", "error"}
    in  heard     application/json   {"from", "text"}: another guest of the face said something
    in  company   application/json   {"others": [{"name", "here", "x", "y", "w", "h"}]}: the other guests of the face

A face that is carried (a phone, a watch) says `"x-carried": true` in its hello: when the last face at its place has
gone for settle_seconds, the place is not gone but in the owner's pocket, and stays a place until `pocket_seconds`
pass without a word from it. `"x-expires"` (Unix time) is when the app of a face stops opening; `places` carries it.

Only the faces at the place where the Mindform is are offered state, say, express, letters, move, look and see: each face is
described to with the outputs that are its own (Patchbay lets a node describe itself per connection), and a face
that is somewhere else has `presence` and `skin` alone (the skin draws what is there while the Mindform is not:
its state `away`, and `arrive` and `leave` as it comes and goes). A guest's face is offered state, say and express
wherever the Mindform is, never the letters, and move, look and see where the Mindform is at the guest's place.

A face that can (the Mac app) subscribes to `move`, `look` and `see`; one that cannot (a phone's browser) does not,
and the Mindform hears so on `error`. Looking at the screen and through the camera are the owner's to allow, on the
face, and off until allowed: the face answers a request it may not carry out with an error. A picture comes to the
module once, on request, never as a stream; the module keeps it as a file in its data folder (`sight/`, the newest
`sight_keep`) and tells the Mindform its path: the image never goes through the kernel as a signal.

A face can be a desktop with several Mindforms on it (the Mac app: each connection is a guest). What another guest
says reaches the Mindform as `heard`, and who else is there as `company`; both only from the place where the
Mindform is, as `text` and `touch`. A change of who is there (or of who is here) is passed on at once, a change of
where they stand at most once in `where_seconds`, as `where`. Guests may talk as long as they like: nothing counts
their words, and a Mindform need not answer.

A place the owner sent the Mindform away from (`send_off`) is not where the first face to come brings it: it comes
back there when it goes there itself. The module keeps that place in its data folder, across a restart.

On the same address the module serves the page of a face (`web/`, the page the Mac app shows) to a browser: any
request that is not a WebSocket handshake is for a file of it. Opened as `http(s)://<address>/?key=…&place=phone`,
it connects back to where it came from: a phone's browser is a face too. And three requests for what cannot keep a
WebSocket open (a watch, a widget, a shortcut), with the key: `GET /glance` (where the Mindform is, at a glance; a
long poll with `wait`), `GET /skin` (the skin, by its hash) and `POST /act` (one input, as a carried face that comes
and goes at once). Every request comes to a small HTTP front on `face_listen`; a WebSocket handshake goes through it
to the node's server, which listens on 127.0.0.1 only.

The key comes from the environment variable PET_KEY, in `Authorization: Bearer <key>` or `?key=`; without it the
module does not listen for faces. That key is the owner's. Besides it the module admits the keys of guests: people
the Mindform invited itself (the gate's `card` and `invite`), each with a key of their own that the page `/join` gave
them for the invitation, kept here as a hash (`guests.json` in the data folder). An invitation is the gate's signed
token: this module holds no key of the Mindform's, verifies the token with the Mindform's public key, and counts its
use in the register the modules share (lib/invites.py). A guest's face is at the guest's own place
(`guest:<name>`), is shown the Mindform wherever the Mindform is, and what the guest types and how the guest pets it
reach the Mindform from there, with `who` and `tier`; only the owner sends it away, reads its letters, glances and
acts over HTTP. Keys that fail are counted by the address they come from: after `fail_limit` of them that address
waits, each time twice as long (HTTP 429); behind a reverse proxy the address is the one `X-Forwarded-For` gives,
believed only from the proxies named in `trusted_proxies`. The skin is
a folder of the body, described in README.md; the module reads it again whenever its files change. The letters are
the kernel's: the module keeps nothing of them on disk.
"""

import argparse
import datetime
import asyncio
import base64
import hashlib
import hmac
import http
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import signal
import struct
import time
import tomllib
import unicodedata
import urllib.parse
from pathlib import Path, PurePosixPath

import invites
import nostr
import otlp
import patchbay
from patchbay import Node, Port, jsonsig, text

log = logging.getLogger("pet")

SKIN_LIMIT = 8 * 1024 * 1024  # the data of a `skin` signal, as JSON
TEXT_LIMIT = 4000  # characters of one `text`
NAME = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")  # the name of a place; the id of a letter (the kernel's rule for both)
CALL_GAP = 10  # seconds: a call from a place this soon after the last one passed on from there is not passed on
FIRST_SETTLE = 2  # seconds: the first report of the places since the module started waits no longer than this
HAND_OVER = 5  # seconds the faces of a new place have to subscribe again before what was showing is handed to them
COME_IN = 1  # seconds in which the kernel may still name a place, when the Mindform comes back to this body
SENT_FROM = "sent-off.json"  # in the data folder: the place the Mindform was sent away from, while it is at no place
EARLY_READS = 100  # letters opened before the kernel's letters are known, kept until they are
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
SIGHT_LIMIT = 12 * 1024 * 1024  # bytes of one picture from a face
SIGHT_WAIT = 90  # seconds a face has to answer `look` or `see` (the first time, the system asks the owner for permission)
SIGHTS = "sight"  # in the data folder: the pictures taken for the Mindform
WHERE_GAP = 300.0  # a drag by the owner or a change of screen: at most one wake-up in five minutes
OTHERS = 32  # guests of a face, besides the Mindform, that `company` tells of
TOWARD = ("left", "right", "center", "bottom")  # where `move` can walk to by name
EDGES = ("left", "right", "top")  # the edges of the screen the pet can tuck in at (`move` {"peek"}, `where` "peek")
SIGHT_KINDS = {"look": "screen", "see": "camera"}
WEB = Path(__file__).resolve().parent / "web"  # the page of a face, served to a browser on face_listen
WEB_TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".png": "image/png", ".json": "application/json"}
WEB_CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; connect-src 'self' ws: wss:"  # what the page may load and connect to
POCKET = 43200.0  # seconds a carried place stays without a word from it (`pocket_seconds`): twelve hours
SAID = "said.json"  # in the data folder: what the Mindform said at each place, the last SAID_KEEP within SAID_SECONDS
SAID_KEEP = 20
SAID_SECONDS = 24 * 3600
GLANCE_SAID = 5  # the last words a glance carries
GLANCE_WAIT = 30.0  # seconds a glance waits at most for a change (`wait`)
PATTERNS = ("light", "double", "long")  # how the Mindform can touch him (`tap`)
FACINGS = ("back", "front")  # the cameras of a phone (`see` {"facing"})
NOTE_LIMIT = 500  # characters of the note the owner adds to a photo
AREA_LIMIT = 100  # characters of the name of an area (`location`)
ACTS = ("text", "touch", "call", "send_off", "read", "show")  # the inputs of a face that `POST /act` can give
HEAD_LIMIT = 16 * 1024  # bytes of the head of an HTTP request
HEAD_WAIT = 20.0  # seconds a client has to send the head of its request
BODY_LIMIT = SIGHT_LIMIT * 4 // 3 + 64 * 1024  # bytes of the body of `POST /act`: a photo, in base64, and the rest
BODY_WAIT = 300.0  # seconds a client has to send that body (a photo on a slow line)
OWNER = "owner"  # who holds the key PET_KEY; no guest has this name
TIERS = ("acquaintance", "friend")  # what a guest can be; the owner is not a tier the Mindform gives
GUESTS = "guests.json"  # in the data folder: the guests, each with the hash of their key, and the hashes of keys taken back
GATE = "invitations are made by the gate, which has the Mindform's key: `pb emit gate card '{\"make\": {\"level\": \"friend\"}}'` (a card with a link to the page /join) or gate's `invite`; they are listed and taken back there too"
CARD_FILES = {"/card.json": ("card.json", "application/json"), "/avatar.png": ("avatar.png", "image/png")}  # of the folder the gate keeps the card in
VERIFIED = 256  # tokens whose signature was checked, remembered: a page asks three times with the same one
GUEST_PLACE = "guest:"  # the place of a guest's faces: guest:<name>
GUEST_NAME = 32  # characters of a guest's name
GUEST_RATE = (30, 60.0)  # what one guest may send (text, touch, call) in so many seconds; more is dropped
REVOKED_KEEP = 1000  # hashes of keys taken back that are remembered: such a key is refused, not counted as a guess
JOIN_LIMIT = 4096  # bytes of the body of `POST /join`
JOIN_WAIT = 20.0  # seconds a client has to send it
FAIL_LIMIT = 5  # wrong keys from one address before it has to wait (`fail_limit`; 0: never)
FAIL_MAX = 300.0  # seconds it waits at most (`fail_seconds`): everyone behind that address waits with it
FAIL_FORGET = 3600.0  # seconds after its last wrong key an address is forgotten
FAIL_KEEP = 10000  # addresses remembered


# ----------------------------------------------------------------------------------------------------- the skin


class SkinError(Exception):
    """The skin folder breaks a rule of README.md."""


def number(value, integer=False):
    return not isinstance(value, bool) and isinstance(value, int if integer else (int, float)) and math.isfinite(value)


def positive(value, integer=False):
    return number(value, integer) and value > 0


def numbers(value, count):
    return isinstance(value, list) and len(value) == count and all(number(n) for n in value)


def check_animation(where, animation):
    if not isinstance(animation, dict) or not isinstance(animation.get("file"), str) or not animation["file"]:
        raise SkinError(f'{where}: an animation is an object with "file"')
    frames = animation.get("frames", 1)
    if not positive(frames, integer=True):
        raise SkinError(f'{where}: "frames" must be a positive integer')
    for key in ("fps", "seconds"):
        if key in animation and not positive(animation[key]):
            raise SkinError(f'{where}: "{key}" must be a positive number')
    durations = animation.get("durations")
    if durations is not None and not (isinstance(durations, list) and len(durations) == frames and all(positive(d) for d in durations)):
        raise SkinError(f'{where}: "durations" must be one time in milliseconds for each frame')
    if "loop" in animation and not isinstance(animation["loop"], bool):
        raise SkinError(f'{where}: "loop" must be true or false')
    if "doc" in animation and not isinstance(animation["doc"], str):
        raise SkinError(f'{where}: "doc" must be a string')


def read_skin(folder):
    """The skin in `folder` as the data of a `skin` signal: {"hash", "manifest", "files"}. Raises SkinError."""
    folder = Path(folder)
    try:
        manifest = json.loads((folder / "skin.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SkinError(f"skin.json cannot be read: {exc}") from None
    if not isinstance(manifest, dict) or isinstance(manifest.get("format"), bool) or manifest.get("format") != 1:
        raise SkinError('skin.json: "format" must be 1')
    cell = manifest.get("cell")
    if not (isinstance(cell, list) and len(cell) == 2 and all(positive(n, integer=True) for n in cell)):
        raise SkinError('skin.json: "cell" must be the width and height of a frame in pixels')
    if not positive(manifest.get("scale"), integer=True):
        raise SkinError('skin.json: "scale" must be a positive integer')
    if "name" in manifest and not isinstance(manifest["name"], str):
        raise SkinError('skin.json: "name" must be a string')
    for key, count in (("touch", 4), ("bubble", 2), ("note", 2)):
        if key in manifest and not numbers(manifest[key], count):
            raise SkinError(f'skin.json: "{key}" must be {count} numbers')
    animations = []
    for group in ("states", "expressions", "reactions"):
        table = manifest.get(group, {})
        if not isinstance(table, dict):
            raise SkinError(f'skin.json: "{group}" must be an object')
        for name, animation in table.items():
            check_animation(f"{group}.{name}", animation)
            animations.append((f"{group}.{name}", animation))
    if "idle" not in manifest.get("states", {}):
        raise SkinError('skin.json: "states" must have "idle"')
    for name in manifest.get("expressions", {}):
        if not name or name == "none" or name != name.strip() or len(name) > 64 or not name.isprintable():
            raise SkinError(f"expressions: {name!r} cannot be the name of an expression")

    root, blobs, size = folder.resolve(), {}, 0
    for where, animation in animations:
        name = animation["file"]
        if name not in blobs:
            try:
                path = (root / name).resolve()
                if PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or not path.is_relative_to(root):
                    raise SkinError(f"{where}: the file {name!r} is not inside the skin folder")
                size += path.stat().st_size
                if size * 4 / 3 > SKIN_LIMIT:
                    raise SkinError(f"the skin is larger than {SKIN_LIMIT} bytes (8 MiB) as a signal")
                blobs[name] = path.read_bytes()
            except (OSError, ValueError) as exc:
                raise SkinError(f"{where}: the file {name!r} cannot be read: {getattr(exc, 'strerror', None) or exc}") from None
        blob = blobs[name]
        if len(blob) < 24 or blob[:8] != PNG or blob[12:16] != b"IHDR":
            raise SkinError(f"{where}: the file {name!r} is not a PNG")
        width, height = struct.unpack(">II", blob[16:24])
        frames = animation.get("frames", 1)
        if (width, height) != (frames * cell[0], cell[1]):
            raise SkinError(
                f"{where}: the file {name!r} is {width}x{height} pixels; "
                f"{frames} frame{'s' if frames > 1 else ''} of {cell[0]}x{cell[1]} make {frames * cell[0]}x{cell[1]}"
            )

    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode())
    for name in sorted(blobs):
        digest.update(f"\0{name}\0{len(blobs[name])}\0".encode("utf-8", "surrogatepass") + blobs[name])
    skin = {
        "hash": digest.hexdigest(),
        "manifest": manifest,
        "files": {name: base64.b64encode(blob).decode("ascii") for name, blob in blobs.items()},
    }
    try:
        size = len(json.dumps(skin, ensure_ascii=False).encode())
    except UnicodeEncodeError:
        raise SkinError("skin.json: a string that is not Unicode text") from None
    if size > SKIN_LIMIT:
        raise SkinError(f"the skin is {size} bytes as a signal; the limit is {SKIN_LIMIT} (8 MiB)")
    return skin


def expressions(skin):
    return skin["manifest"].get("expressions", {}) if skin else {}


def express_doc(skin):
    """The line of documentation of the input `express`: the expressions the skin has."""
    listed = [name + (f" ({' '.join(a['doc'].split())})" if a.get("doc", "").strip() else "") for name, a in expressions(skin).items()]
    if not listed:
        return "the name of an expression of the skin; the skin has none"
    return f"the name of an expression of the skin, shown for a few seconds: {', '.join(listed)}; `none` ends the one showing"



def page(path, folder=WEB):
    """The answer to a request for a file of the page: (status, headers, body). Only files of the folder, of the
    types a page has; nothing else, and nothing hidden."""
    name = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
    parts = [part for part in PurePosixPath(name).parts if part != "/"] or ["index.html"]
    if any(part.startswith(".") or "\\" in part or "\0" in part for part in parts):
        return 404, [("Content-Type", "text/plain")], b"not found\n"
    try:
        root = Path(folder).resolve()
        file = root.joinpath(*parts).resolve()
        if not file.is_relative_to(root) or file.suffix not in WEB_TYPES or not file.is_file():
            return 404, [("Content-Type", "text/plain")], b"not found\n"
        body = file.read_bytes()
    except (OSError, ValueError):
        return 404, [("Content-Type", "text/plain")], b"not found\n"
    headers = [("Content-Type", WEB_TYPES[file.suffix]), ("Content-Security-Policy", WEB_CSP), ("Cache-Control", "no-cache"), ("X-Content-Type-Options", "nosniff")]
    return 200, headers, body


def parse_head(head):
    """The head of an HTTP request: (method, target, headers with lower-case names), or None."""
    lines = head.decode("latin-1").split("\r\n")
    request = lines[0].split(" ")
    if len(request) != 3 or not request[2].startswith("HTTP/1.") or not request[0].isalpha():
        return None
    headers = {}
    for line in lines[1:]:
        if line:
            name, colon, value = line.partition(":")
            if not colon or not name or name != name.strip():
                return None
            name = name.lower()
            if name == "x-forwarded-for" and name in headers:
                headers[name] += ", " + value.strip()  # several lines of it are one list
            else:
                headers.setdefault(name, value.strip())
    return request[0], request[1], headers


def reply(status, data, headers=()):
    """A JSON answer: (status, headers, body)."""
    body = json.dumps(data, ensure_ascii=False).encode()
    return status, [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-store"), *headers], body


def respond(writer, status, headers, body, head_only=False):
    """Write an HTTP answer; the connection closes after it."""
    lines = [f"HTTP/1.1 {status} {http.HTTPStatus(status).phrase}", *(f"{name}: {value}" for name, value in headers)]
    if status != 304:
        lines.append(f"Content-Length: {len(body)}")
    lines.append("Connection: close")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (b"" if head_only or status == 304 else body))


def reading_time(said):
    """How long a face keeps words in its bubble, in seconds (the face's `readingTime`): between 3.5 and 40."""
    return min(40.0, max(3.5, 1.5 + 0.13 * len(said)))


# ---------------------------------------------------------------------------------------- the screen and the eyes


def move_request(data):
    """The Mindform's `move` as it goes to a face: {"x", "y"}, {"dx", "dy"}, {"to"} or {"peek": edge | false}. None
    when it is none of them."""
    if not isinstance(data, dict):
        return None
    if set(data) == {"to"} and data["to"] in TOWARD:
        return {"to": data["to"]}
    if set(data) == {"peek"} and (data["peek"] in EDGES or data["peek"] is False):
        return {"peek": data["peek"]}
    for keys in (("x", "y"), ("dx", "dy")):
        if set(data) == set(keys) and all(number(data[k]) and abs(data[k]) <= 100000 for k in keys):
            return {k: data[k] for k in keys}
    return None


def rect(value):
    """A rectangle as a face says it: {"x", "y", "w", "h"}, numbers."""
    return isinstance(value, dict) and all(number(value.get(k)) for k in ("x", "y", "w", "h"))


def where_bare(shown):
    """A `where` as the Mindform compares it: `by` aside, and the screens without their visible areas, which change
    by a point when the menu bar or the Dock shows or hides (a Mac waking in the dark)."""
    plain = lambda screen: {k: v for k, v in screen.items() if k != "visible"} if isinstance(screen, dict) else screen  # noqa: E731
    bare = {k: v for k, v in shown.items() if k != "by"}
    if "screen" in bare:
        bare["screen"] = plain(bare["screen"])
    if isinstance(bare.get("screens"), list):
        bare["screens"] = [plain(screen) for screen in bare["screens"]]
    return bare


def where_of(data):
    """A face's `where`, checked: the pet's rectangle on the screen and the screens there are. None when malformed."""
    if not isinstance(data, dict) or not all(number(data.get(k)) for k in ("x", "y", "w", "h")):
        return None
    screens = data.get("screens", [])
    good = lambda screen: isinstance(screen, dict) and rect(screen.get("frame"))  # noqa: E731
    if not isinstance(screens, list) or len(screens) > 16 or not all(good(screen) for screen in screens):
        return None
    if "screen" in data and not good(data["screen"]):
        return None
    if "peek" in data and data["peek"] is not None and data["peek"] not in EDGES:
        return None
    shown = {k: data[k] for k in ("x", "y", "w", "h")}
    for key in ("screen", "screens", "peek"):
        if key in data:
            shown[key] = data[key]
    if isinstance(data.get("by"), str) and len(data["by"]) <= 16:
        shown["by"] = data["by"]
    return shown


def heard_of(data):
    """A face's `heard`, checked: {"from", "text"}, the name cut to 64 characters and the words to TEXT_LIMIT. None
    when malformed."""
    if not isinstance(data, dict):
        return None
    who, words = data.get("from"), data.get("text")
    if not (isinstance(who, str) and who.strip() and isinstance(words, str) and words.strip()):
        return None
    words = words.strip()
    if len(words) > TEXT_LIMIT:
        words = words[: TEXT_LIMIT - 1].rstrip() + "…"
    return {"from": who.strip()[:64], "text": words}


def company_of(data):
    """A face's `company`, checked: {"others": [{"name", "here", "x", "y", "w", "h"}]}, at most OTHERS. None when
    malformed."""
    others = data.get("others") if isinstance(data, dict) else None
    if not isinstance(others, list) or len(others) > OTHERS:
        return None
    good = lambda o: rect(o) and isinstance(o.get("name"), str) and o["name"].strip() and isinstance(o.get("here"), bool)  # noqa: E731
    if not all(good(other) for other in others):
        return None
    return {"others": [{"name": o["name"].strip()[:64], "here": o["here"], **{k: o[k] for k in ("x", "y", "w", "h")}} for o in others]}


def company_bare(company):
    """Who is there, and who of them is here: a change of it is told at once; one of where they stand waits."""
    return sorted((o["name"], o["here"]) for o in company["others"])


def save_sight(folder, kind, blob, keep, when):
    """Keep a picture in `folder` and the newest `keep` of them; the path of the new one."""
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.fromtimestamp(when).strftime("%Y%m%d-%H%M%S")
    path = folder / f"{kind}-{stamp}-{int(when * 1000) % 1000:03d}.jpg"
    path.write_bytes(blob)
    pictures = sorted(folder.glob("*.jpg"), key=lambda p: (p.stat().st_mtime, p.name))
    for old in pictures[: max(0, len(pictures) - max(1, keep))]:
        old.unlink(missing_ok=True)
    return path


# ------------------------------------------------------------------------------------------------- the letters


def shown_letters(data):
    """The kernel's `letters` as the letters a face is given: the well-formed ones, each {"id", "title", "body",
    "time", "read"}. None when the data is not {"letters": [...]}."""
    if not isinstance(data, dict) or not isinstance(data.get("letters"), list):
        return None
    good = []
    for letter in data["letters"]:
        if (
            isinstance(letter, dict)
            and isinstance(letter.get("id"), str)
            and NAME.match(letter["id"])
            and isinstance(letter.get("title"), str)
            and isinstance(letter.get("body"), str)
            and number(letter.get("time"))
            and (letter.get("read") is None or number(letter.get("read")))
        ):
            good.append({key: letter.get(key) for key in ("id", "title", "body", "time", "read")})
    return good


def key_of(letter):
    """A letter's identity: a letter replaced under the same id is another letter."""
    return f"{letter['id']}@{letter['time']}"


def fingerprint(value):
    """The sha256 of a JSON value, written one way: what `digest` compares."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


# --------------------------------------------------------------------------------------------- the carried place


def location_of(data):
    """A face's answer to `locate`, checked, as the Mindform hears it: {"lat", "lon", "accuracy", "area"?}, the
    coordinates to two decimals (about a kilometre). None when malformed."""
    lat, lon, accuracy = (data.get(k) for k in ("lat", "lon", "accuracy"))
    if not (number(lat) and number(lon) and -90 <= lat <= 90 and -180 <= lon <= 180 and number(accuracy) and accuracy >= 0):
        return None
    shown = {"lat": round(lat, 2), "lon": round(lon, 2), "accuracy": round(accuracy)}
    area = data.get("area")
    if isinstance(area, str) and area.strip():
        shown["area"] = " ".join(area.split())[:AREA_LIMIT]
    return shown


def kept_said(path, now):
    """What the Mindform said at each place, as kept in the data folder: {place: [{"text", "time"}]}."""
    try:
        kept = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    said = {}
    for place, words in kept.items() if isinstance(kept, dict) else ():
        if isinstance(place, str) and NAME.match(place) and isinstance(words, list):
            good = [{"text": w["text"], "time": w["time"]} for w in words if isinstance(w, dict) and isinstance(w.get("text"), str) and number(w.get("time"))]
            fresh = [w for w in good if w["time"] > now - SAID_SECONDS][-SAID_KEEP:]
            if fresh:
                said[place] = fresh
    return said


# --------------------------------------------------------------------------------------------------- the guests


def key_hash(key):
    """What is kept of a guest's key: its SHA-256 (the key is 256 random bits; nothing slower is needed)."""
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


def guest_name(value):
    """A name as a guest typed it, as the name of a guest: its spaces single, 1 to GUEST_NAME characters that
    print, not `owner`. None when it cannot be one."""
    if not isinstance(value, str):
        return None
    name = " ".join(unicodedata.normalize("NFC", value).split())
    if not name or len(name) > GUEST_NAME or not name.isprintable() or name.casefold() == OWNER:
        return None
    return name


def guest_place(name, taken=()):
    """The place of a guest's faces: `guest:<name>` when the name can be part of the name of a place, else
    `guest:<some of its hash>`; never one of `taken`."""
    place = GUEST_PLACE + name
    digest = hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()
    size = 8
    while not NAME.match(place) or place in taken:
        place, size = GUEST_PLACE + digest[:size], size + 4
    return place


def read_json(path, default):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    return data if isinstance(data, type(default)) else default


def write_json(path, data):
    """Keep `data` in a file only this user reads, whole or not at all."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    with open(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
    os.replace(partial, path)


# ------------------------------------------------------------------------------------------ where a request comes from


def networks(listed):
    """The addresses and networks of a setting (`trusted_proxies`): ["127.0.0.1", "172.17.0.0/16"]."""
    found = []
    for item in listed if isinstance(listed, list) else []:
        try:
            found.append(ipaddress.ip_network(item.strip(), strict=False))
        except (ValueError, AttributeError):
            log.warning("trusted_proxies: %r is not an address or a network", item)
    return found


def address(value):
    """An IP address as text (also `[::1]:port`-less, IPv4 written as IPv6), or None."""
    try:
        found = ipaddress.ip_address(value.strip().strip("[]"))
    except (ValueError, AttributeError):
        return None
    return found.ipv4_mapped or found if found.version == 6 else found


def client_of(peer, forwarded, trusted):
    """The address a request comes from. `peer` is who connected; when that is a proxy we trust, it is the last
    address of `X-Forwarded-For` that is not such a proxy itself (what our own proxies appended is true, what the
    client sent before it is not). From anyone else the header is not believed."""
    client = address(peer or "")
    if client is None or not any(client in net for net in trusted):
        return client
    for hop in reversed((forwarded or "").split(",")):
        hop = address(hop)
        if hop is None:
            break  # not an address: believe nothing further left
        client = hop
        if not any(hop in net for net in trusted):
            break
    return client


def source_of(client):
    """What failures are counted by: an IPv4 address, the /64 of an IPv6 address (one host has all of it)."""
    if client is None:
        return "unknown"
    return str(ipaddress.ip_network((client, 64), strict=False)) if client.version == 6 else str(client)


# --------------------------------------------------------------------------------------------------- the module


class Pet:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.data = Path(data)
        self.home = Path(os.environ.get("MINDFORM_HOME") or os.getcwd())  # the body
        self.folder = self.home / config.get("skin", "look")
        self.key = os.environ.get("PET_KEY", "")
        self.settle = float(config.get("settle_seconds", 2))
        self.pocket = float(config.get("pocket_seconds", POCKET))
        self.name = self.configured_name()  # the Mindform's node ID, as far as it is known
        self.source = None  # the connection the Mindform's state comes from
        self.skin = None  # the last good skin: the data of the `skin` signal
        self.seen = self.tried = None  # what the folder looked like: at the last look, and when it was last read
        self.fault, self.untold = None, False  # what is wrong with the folder, and whether the Mindform has to hear it

        # where the Mindform is
        self.place_of = {}  # a face's connection -> its place
        self.places = {}  # place -> {"since", "last_contact"?}: the places with a face, and those left less than settle_seconds ago
        self.leaving = {}  # place -> the timer that takes it away once it has had no face for settle_seconds
        self.here = None  # the place where the Mindform is, or None
        self.module = os.environ.get("MINDFORM_MODULE", "pet")  # the name of this module in the settings
        # Where the Mindform is while it is in another body (`standby`), as the faces show it; None: in this one.
        self.elsewhere = body if (body := os.environ.get("MINDFORM_BODY")) and body != self.module else None
        self.reported = None  # the last `places` the Mindform was sent
        self.settling = None  # the wait before the Mindform hears of a change of the places
        self.called = {}  # place -> when a call from there was last passed on
        self.sent_from = self.kept_sent_from()  # the place the owner sent the Mindform away from; not where a face brings it
        self.said = None  # (signal, until): the last words said, and until when a bubble would show them
        self.expressed = None  # (signal, until): the expression showing
        self.carried = set()  # the places a carried face has been at: in the pocket when left, not gone
        self.expiring = {}  # place -> the timer that takes a place in the pocket away after pocket_seconds without a word
        self.said_at = kept_said(self.data / SAID, time.time())  # place -> the last words said there: [{"text", "time"}]
        self.stirred = asyncio.Event()  # set (and replaced) whenever what a glance shows may have changed
        self.glances = 0  # glances waiting for a change
        self.inner = None  # the port of the node's own server for faces, on 127.0.0.1, behind the HTTP front
        self.skin_body = None  # (hash, bytes): the answer to `GET /skin`, made once per skin

        # the guests
        self.who_of = {}  # a face's connection -> who holds its key: OWNER, or the name of a guest
        kept = read_json(self.data / GUESTS, {})
        self.guests = {name: g for name, g in kept.get("guests", {}).items() if isinstance(g, dict) and isinstance(g.get("hash"), str)} if isinstance(kept.get("guests"), dict) else {}
        self.revoked = [h for h in kept.get("revoked", []) if isinstance(h, str)] if isinstance(kept.get("revoked"), list) else []
        self.guest_keys = {guest["hash"]: name for name, guest in self.guests.items()}  # the hash of a key -> whose it is
        self.register = invites.Register(self.home)  # the invitations: the gate enters them, this module notes their use
        self.verified = {}  # the hash of a token whose signature was checked -> the id of its invitation
        self.settings = (None, {})  # mindform.toml, as last read
        self.sent_by = {}  # a guest -> when each of the last things they sent came (GUEST_RATE)
        self.trusted = networks(config.get("trusted_proxies", []))
        self.fail_limit = int(config.get("fail_limit", FAIL_LIMIT))
        self.fail_max = float(config.get("fail_seconds", FAIL_MAX))
        self.fails = {}  # where requests come from -> {"count", "last", "until"}: the wrong keys from there

        # the letters
        self.letters = None  # as the kernel last gave them; None before it has
        self.reads = {}  # key_of(letter) -> {"data", "sent"}: opened on a face; the kernel has not yet said it is read
        self.early = {}  # letter id -> when: opened on a face before the kernel's letters were known

        # the screen and the eyes
        self.asked = {}  # request id -> {"port", "request", "place", "timer"}: a `look`, `see` or `locate` a face has to answer
        self.asks = 0
        self.where = None  # (data, when): the last `where` passed on to the Mindform
        self.where_next = None  # the `where` that waits for WHERE_GAP, and its timer
        self.company = None  # (data, when): the last `company` passed on to the Mindform
        self.company_next = None  # the `company` that waits for where_seconds, and its timer
        self.sights = self.data / SIGHTS

        self.mind = Node(
            config.get("id", "pet"),
            inputs=[
                Port("state", ["application/json"], doc="the mind's state (its output of the same name)"),
                Port("say", ["text/plain"], doc="what the mind says (its output of the same name): shown in a speech "
                     "bubble on the owner's desktop, for whoever is there to read. Speak, in your own voice, in the "
                     "owner's language; a sentence or two, a short report or reminder. Not your working notes; "
                     "details go by mail or chat. Longer text is cut"),
                Port("express", ["text/plain"], doc=express_doc(None)),
                Port("letters", ["application/json"], doc='the letters, all of them, as the kernel keeps them: '
                     '{"letters": [{"id", "title", "body", "time", "read"}]}. Write a letter with '
                     "`pb emit body letter '{\"title\", \"body\"}'`; the kernel keeps it and gives the letters here"),
                Port("embodied", ["application/json"], doc='where the Mindform is, from its kernel: {"body", "place", "name"?}; while it is in '
                     "another body this one stands by (`standby`): the faces show where it is, and can call it"),
                Port("go", ["application/json"], doc='{"place": "mac"}: be at another place of this body (one in '
                     "`places`). Use `pb go @mac`, which waits until you are there"),
                Port("move", ["application/json"], doc='walk on the screen where you are: {"x", "y"} (your top left, in points from the '
                     'top left of the main screen, as in `where`), {"dx", "dy"}, or {"to": "left" | "right" | "center" | "bottom"} '
                     "of the screen you are on. You walk there, kept inside the screen; `where` tells you where you ended. "
                     '{"peek": "left" | "right" | "top"}: go to that edge of the screen and tuck in behind it, only your head and '
                     'two hands showing; you pop out while the pointer is near you and slip back after. {"peek": false}: come out '
                     "and stay out; any other move comes out too. Only where a face can (the Mac app), else `error`"),
                Port("look", ["application/json"], doc="{}: one picture of the screen you are on, as `sight` (a file to read). Only if "
                     "the owner has turned on 允许看桌面 on that face (off by default), else `error`. Once per request, never a stream; "
                     "the owner sees an eye above your head while it is taken"),
                Port("see", ["application/json"], doc='{} or {"facing": "back" | "front"}: one picture from the camera of the face you '
                     "are at, as `sight` (a phone: `back` by default, what he looks at). Only if the owner has turned on "
                     "允许看摄像头 (off by default), and on a phone only while it is open in his hand, else `error`"),
                Port("locate", ["application/json"], doc="{}: where the place you are at is, roughly (a phone: to about a kilometre and "
                     "the district), as `location`. Only if the owner has turned on 允许知道大概位置 (off by default), else `error`. "
                     "Where he is is his: tell no one unless he wants you to"),
                Port("tap", ["application/json"], doc='{} or {"pattern": "light" | "double" | "long"}: touch him lightly: a tap on his '
                     "wrist (the watch) or in his hand (the phone). Only where a face can and the owner has turned on 允许她碰我, else `error`"),
                Port("tell", ["application/json"], doc='{"to": "owner" | a guest\'s name, "text"}: say it to that one alone, in a bubble on '
                     "their faces. What you `say` is heard at the place where you are and by every guest who is connected; "
                     "nobody connected by that name is an `error`"),
                Port("guests", ["application/json"], doc='your guests, the people you invited: {"list": true} (who they are, their tier, '
                     'whether they are connected; and the invitations); {"revoke": name}: take the key back, their faces are '
                     'disconnected at once; {"tier": "acquaintance" | "friend", "name"}: change the tier. Answered on `guests`'),
                Port("invite", ["application/json"], doc="invitations are not made here any more: " + GATE),
            ],
            outputs=[
                Port("text", ["text/plain", "application/json"], doc="what the owner typed to the pet, at the place where you are (text/plain); "
                     'what a guest typed, wherever the guest is: {"text", "place", "who": the guest\'s name, "tier"} (application/json). '
                     "A guest's words are a guest's, not the owner's"),
                Port("touch", ["application/json"], doc='the owner touched the pet, at the place where you are: {"kind": "pet", "seconds": 2.4}; '
                     'a guest did, wherever the guest is: with "place", "who" and "tier" besides'),
                Port("places", ["application/json"], retain=True, doc='where faces show you, and where you are: {"here": "mac" | null, '
                     '"places": [{"place", "since", "last_contact"?, "pocket"?, "expires"?, "who"?, "tier"?}]}; sent when it has stayed the same for a '
                     "while, and at once when you go. A place with `who` is a guest's (guest:<name>): the guest is connected, sees you "
                     "and can talk to you there without your going; going there is for walking and looking there. `pocket`: since when the place (his phone) has been in his pocket: you can be "
                     "there, and what you say there he reads when he takes it out, not before. `expires`: when the app there stops "
                     "opening until it is installed again"),
                Port("call", ["application/json"], doc='someone at a place where you are not asks you to come: {"place"}; a guest: with '
                     '"who" and "tier". Going is yours to decide'),
                Port("sent_off", ["application/json"], doc='the owner sent you away from the place where you were (送走): {"place", "by": "owner"}. '
                     "You are at no place now; you come back there when you go there"),
                Port("read", ["application/json"], doc='the owner opened a letter for the first time: {"id", "title", "time"}'),
                Port("where", ["application/json"], retain=True, doc='where you are on the screen, in points from the top left of the '
                     'main screen: {"place", "x", "y", "w", "h", "screen": {"id", "name", "frame", "visible"}, "screens": [...], '
                     '"peek": null | "left" | "right" | "top" (the edge you are tucked in at), "by": "connect" | "move" | "drag" | '
                     '"screens"}; after you walked (`move`), after the owner carried you (a drag), at most every few seconds'),
                Port("sight", ["application/json"], doc='a picture you asked for with `look` or `see`: {"kind": "screen" | "camera", "path", '
                     '"w", "h", "at", "place"}; or one the owner showed you: {"kind": "photo", "by": "owner", "note"?, …}. Read the JPEG '
                     "at `path`. The newest few are kept"),
                Port("location", ["application/json"], doc='where the place you are at is, as you asked with `locate`: {"place", "lat", "lon", '
                     '"accuracy" (metres), "area"? (the district, as the device names it), "at"}'),
                Port("heard", ["application/json"], doc='another Mindform on the same desktop as you (a guest of the same Mac app) said '
                     'something, which you hear: {"place", "from": its name, "text"}. Words the owner typed come on `text`, not here. '
                     "You need not answer; an answer you say is heard by them in turn, and every exchange spends the usage of both "
                     "of you: how long to talk is yours to judge"),
                Port("company", ["application/json"], retain=True, doc='who else is on the same desktop where you are: {"place", '
                     '"others": [{"name", "here": whether that Mindform is at this place (else its empty chair), "x", "y", "w", "h" '
                     "(where it stands, as in `where`)}]}. Sent when someone comes or goes, at most every few minutes when they only "
                     "move. Only names and places: what they say comes on `heard`"),
                Port("guests", ["application/json"], doc='the answer to `guests`: {"event": "list", "guests": [{"name", "tier", "created", '
                     '"by", "via"?, "where", "place", "connected"}], "invites": [...]} (`by`: invite:<id>, `via`: the friend who passed the card on; the '
                     'invitations are the register\'s, with who used each over Nostr too), {"event": "revoked", "name"} or {"event": "tier", "name", "tier"}'),
                Port("joined", ["application/json"], doc='someone opened an invitation of yours and is your guest now: {"who": the name they '
                     'chose, "tier", "invite": its id, "place", "via"?: the friend who passed it on}'),
                Port("error", ["application/json"], doc="an expression the skin does not have; a skin that cannot be read; a place there is not; "
                     "a move, look, see, locate or tap that could not be done (not allowed by the owner, no face that can); a tell, "
                     "guests or invite that could not be done"),
            ],
        )
        self.mind.on_hello = self.mind_hello
        self.mind.on_signal, self.mind.on_close = self.from_mind, self.mind_gone

        self.away = [
            Port("skin", ["application/json"], retain=True, doc='{"hash", "manifest", "files"}'),
            Port("presence", ["application/json"], retain=True, doc='where the mind is: {"here": place | null, "name"}'),
            Port("digest", ["application/json"], retain=True, doc='{"skin": hash | null, "letters": hash | null}: subscribe to `skin` '
                 "and `letters` only when they differ from what you keep"),
        ]
        self.present = [
            Port("state", ["application/json"], retain=True, doc='the mind\'s state with its "name"; {"status": "offline", "name"} without the mind'),
            Port("say", ["text/plain"], doc="what the mind says"),
            Port("express", ["text/plain"], doc="the expression to show, or `none`"),
            Port("letters", ["application/json"], retain=True, doc='{"letters": [{"id", "title", "body", "time", "read"}, …], "hash"}, the oldest first'),
            Port("said", ["application/json"], retain=True, doc='{"said": [{"text", "time"}, …]}: the last words the mind said at this place '
                 "(at most 20, of the last 24 hours), the oldest first"),
            Port("move", ["application/json"], doc='walk there: {"x", "y"} | {"dx", "dy"} | {"to": "left" | "right" | "center" | "bottom"}; '
                 'tuck in at an edge: {"peek": "left" | "right" | "top"}; come out: {"peek": false}'),
            Port("look", ["application/json"], doc='{"id"}: one picture of the screen, answered on `sight`, if the owner allows it'),
            Port("see", ["application/json"], doc='{"id", "facing"?}: one picture from the camera, answered on `sight`, if the owner allows it'),
            Port("locate", ["application/json"], doc='{"id"}: where the device is, roughly, answered on `location`, if the owner allows it'),
            Port("tap", ["application/json"], doc='{"pattern": "light" | "double" | "long"}: touch him; subscribe only while the owner allows it'),
            *self.away,
        ]
        # A guest's faces: the Mindform is shown to them wherever it is (state, say, express); where it is at their
        # place it can also walk and look there. The letters, where he is and touching him are the owner's.
        self.guest_beside = [port for port in self.present if port.id in ("state", "say", "express")] + self.away
        self.guest_here = [port for port in self.present if port.id not in ("letters", "locate", "tap")]
        self.faces = Node(
            config.get("id", "pet"),
            inputs=[
                Port("text", ["text/plain"], doc="what the owner typed"),
                Port("touch", ["application/json"], doc='a gesture: {"kind": "pet", "seconds": 2.4}'),
                Port("read", ["application/json"], doc='{"id"}: the owner opened a letter'),
                Port("call", ["application/json"], doc="someone here asks the mind to come"),
                Port("send_off", ["application/json"], doc="someone here sends the mind away from here"),
                Port("where", ["application/json"], doc='where the pet is: {"x", "y", "w", "h", "screen", "screens", "peek", "by"}'),
                Port("sight", ["application/json"], doc='{"id", "kind", "jpeg", "w", "h"} or {"id", "kind", "error"}: the answer to look or see'),
                Port("show", ["application/json"], doc='{"jpeg", "w", "h", "note"?}: the owner shows the mind a photo'),
                Port("location", ["application/json"], doc='{"id", "lat", "lon", "accuracy", "area"?} or {"id", "error"}: the answer to locate'),
                Port("heard", ["application/json"], doc='{"from", "text"}: another guest of this face said something'),
                Port("company", ["application/json"], doc='{"others": [{"name", "here", "x", "y", "w", "h"}]}: the other guests of this face'),
            ],
            outputs=self.present,
        )
        self.faces.on_hello = self.face_hello
        self.faces.on_signal = self.from_face
        self.faces.on_close = self.face_gone

    def configured_name(self):
        try:
            with open(self.home / "mindform.toml", "rb") as handle:
                name = tomllib.load(handle)["mind"]["name"]
            return name if isinstance(name, str) else ""
        except (OSError, ValueError, KeyError, TypeError):
            return ""

    def later(self, seconds, fn, *args):
        return asyncio.get_running_loop().call_later(seconds, fn, *args)

    # -- from the Mindform

    def from_mind(self, conn, input_id, signal, meta):
        data, now = signal.data, time.time()
        if input_id == "state":
            if isinstance(data, dict) and isinstance(data.get("status"), str):
                self.source = conn
                if conn.peer_id != self.name:
                    self.name = conn.peer_id
                    self.tell_presence()
                self.faces.send("state", jsonsig({**data, "name": self.name}, time=signal.time, flush=True))
                self.stir()
        elif input_id == "say":
            if isinstance(data, str) and data.strip():
                data, limit = data.strip(), int(self.config.get("say_limit", 280))
                if limit and len(data) > limit:
                    data = data[: limit - 1].rstrip() + "…"
                said = text(data, time=signal.time)
                self.said = (said, now + reading_time(data))
                self.faces.send("say", said)
                self.remember_said(data, signal.time or now)
        elif input_id == "express":
            name = data.strip() if isinstance(data, str) else None
            if name == "none" or (name and name in expressions(self.skin)):
                shown = text(name, time=signal.time)
                seconds = expressions(self.skin).get(name, {}).get("seconds", 4)
                self.expressed = None if name == "none" else (shown, now + seconds)
                self.faces.send("express", shown)
            else:
                has = ", ".join(expressions(self.skin))
                self.error(
                    f"the skin has no expression {name!r}; " + (f"it has: {has}" if has else "it has no expressions"),
                    data if isinstance(data, str) else {"type": signal.type},
                )
        elif input_id == "letters":
            self.take_letters(data)
        elif input_id == "go":
            self.go(data)
        elif input_id == "embodied":
            self.embodied(data)
        elif input_id == "move":
            self.move(data)
        elif input_id in SIGHT_KINDS:
            self.ask_sight(input_id, data)
        elif input_id == "locate":
            self.locate(data)
        elif input_id == "tap":
            self.tap(data)
        elif input_id == "tell":
            self.tell_one(data)
        elif input_id == "guests":
            self.manage_guests(data)
        elif input_id == "invite":
            self.error(GATE, {"invite": data if isinstance(data, dict) else {}})

    def embodied(self, data):
        """The kernel says which body the Mindform is in. While it is in another one this module may run on
        (`standby`): the Mindform is at none of the places here, the faces show where it is, and can call it."""
        body, place = (data.get("body"), data.get("place")) if isinstance(data, dict) else (None, None)
        if not isinstance(body, str) or not body:
            return
        if body == self.module:
            if self.elsewhere is not None:
                self.elsewhere = None
                self.tell_presence()
                self.later(COME_IN, self.come_in)
            return
        called, before = data.get("name"), self.elsewhere
        # never the name of a place here: the faces there would take it for their own
        self.elsewhere = called if isinstance(called, str) and called and not NAME.match(called) else f"{body}@{place}" if place else body
        if self.here is not None or before is None:
            log.info("the Mindform is in another body: %s", self.elsewhere)
            self.here = None
            self.arrange()
            self.report(force=True)
        else:
            self.tell_presence()

    def come_in(self):
        """The Mindform came to this body and to no place of it (`pb go pet`): the owner's place that is open and was
        last in touch, wherever it was sent away from."""
        open_places = {place for conn, place in self.place_of.items() if self.who_of.get(conn) == OWNER and not conn.closed}
        if self.elsewhere is None and self.here is None and open_places:
            place = max(sorted(open_places), key=lambda p: self.places.get(p, {}).get("last_contact") or 0)
            log.info("the Mindform comes in at %s", place)
            self.at(place)
            self.arrange()
            self.report(force=True)

    def mind_hello(self, conn):
        conn.patch_same_name()
        for read in self.reads.values():  # what went to a connection that was closing may be lost: tell it again
            read["sent"] = False

    def mind_gone(self, conn):
        if conn is self.source:
            self.source = None
            self.offline()

    def offline(self):
        self.faces.send("state", jsonsig({"status": "offline", "name": self.name}, time=time.time(), flush=True))
        self.stir()

    def stir(self):
        """What a glance shows may have changed: the glances that wait look again."""
        self.stirred.set()
        self.stirred = asyncio.Event()

    def error(self, message, request, **more):
        log.warning("%s", message)
        return self.mind.send("error", jsonsig({"error": message, "request": request, **more}, time=time.time()))

    # -- the faces

    @staticmethod
    def given(path, headers=None):
        """What a request gives as its key: in `Authorization: Bearer <key>` (what a native app sends: a key in the
        address ends up in the logs of a proxy), or as `?key=` in `path`, its path and query (read both ways: a
        `+` may stand for a space). Empty when it gives none; `""` for what can be no key (two of them)."""
        found = []
        scheme, _, token = ((headers.get("authorization") or "") if headers is not None else "").strip().partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            found.append(token.strip())
        keys = [part[4:] for part in urllib.parse.urlsplit(path).query.split("&") if part.startswith("key=")]
        if len(keys) == 1:
            found += [urllib.parse.unquote(keys[0]), urllib.parse.unquote_plus(keys[0])]
        elif keys:
            found.append("")
        return found

    def holder(self, path, headers=None):
        """Whose key a request carries: OWNER for PET_KEY, the name of a guest for a guest's, None for none or a
        wrong one."""
        for key in self.given(path, headers):
            if key and self.key and hmac.compare_digest(key.encode("utf-8", "replace"), self.key.encode()):
                return OWNER
            if key and (name := self.guest_keys.get(key_hash(key))) is not None:
                return name
        return None

    def admit(self, path, headers=None):
        """Does a request carry a key, the owner's or a guest's?"""
        return self.holder(path, headers) is not None

    def taken_back(self, path, headers=None):
        """Does a request carry a key that was a guest's and was taken back? It is refused, but it is no guess."""
        return any(key and key_hash(key) in self.revoked for key in self.given(path, headers))

    def holder_of(self, conn):
        """Whose key the handshake of a face's connection carried (websockets before 14 keeps the path and the
        headers on the connection, from 14 the request)."""
        request = getattr(conn.ws, "request", None)
        if request is not None:
            return self.holder(request.path, request.headers)
        return self.holder(getattr(conn.ws, "path", ""), getattr(conn.ws, "request_headers", None))

    def place_named(self, conn):
        """The place of a face: the `x-place` of its hello when it is the name of a place, else its node ID. A
        guest's face is at the guest's place, whatever it says."""
        guest = self.guests.get(self.who_of.get(conn))
        if guest is not None:
            return guest["place"]
        place = (getattr(conn, "peer_hello", None) or {}).get("x-place")
        return place if isinstance(place, str) and NAME.match(place) else conn.peer_id

    def hang_up(self, conn, why):
        log.info("the face %s is disconnected: %s", conn.peer_id, why)
        asyncio.get_running_loop().create_task(conn.ws.close(4001, why[:100]))

    def face_hello(self, conn):
        if conn not in self.who_of:
            who = self.holder_of(conn)
            if who is None:  # the key was a guest's and was taken back between the handshake and the hello
                return self.hang_up(conn, "no key")
            self.who_of[conn] = who
        who = self.who_of[conn]
        place, before = self.place_named(conn), self.place_of.get(conn)
        if who == OWNER and place.startswith(GUEST_PLACE):
            return self.hang_up(conn, f"{place} is the name of a guest's place")
        hello = getattr(conn, "peer_hello", None) or {}
        self.place_of[conn] = place
        if before is None:
            log.info("a face (%s) of %s is connected at %s; %d connected", conn.peer_id, who if who == OWNER else "a guest", place, len(self.faces.conns))
        conn.patch_same_name()
        if hello.get("x-carried") is True and who == OWNER:
            self.carried.add(place)  # a guest's place is not carried: it goes when its faces have
        self.arrive(place, bring=who == OWNER)
        expires = hello.get("x-expires")
        if number(expires) and expires > 0 and self.places[place].get("expires") != expires:
            self.places[place]["expires"] = expires  # the latest hello says it: an app installed again lasts longer
            self.changed()
        if before is not None and before != place:
            log.info("a face (%s) moved from %s to %s", conn.peer_id, before, place)
            self.vacated(before)
        self.arrange()

    def face_gone(self, conn):
        self.who_of.pop(conn, None)
        place = self.place_of.pop(conn, None)
        if place is None:  # it never said hello: a handshake that got through on a network that went away again
            return log.info("a connection that never became a face has gone (%s)", conn.ending())
        log.info("a face (%s) at %s has gone (%s); %d connected", conn.peer_id, place, conn.ending(), len(self.place_of))
        self.vacated(place)

    def arrange(self):
        """Describe to each face the outputs that are its own: all of them where the Mindform is, `presence` alone
        elsewhere. A face that is offered `state` and the others again subscribes again and receives the retained
        ones; a face that is no longer offered them has its subscriptions ended."""
        for conn in list(self.faces.conns):
            if conn.closed or conn not in self.place_of:
                continue
            here = self.place_of[conn] == self.here
            if self.who_of.get(conn) == OWNER:
                wanted = self.present if here else self.away
            else:
                wanted = self.guest_here if here else self.guest_beside
            if list(conn.outputs) != [port.id for port in wanted]:
                conn.describe(outputs=wanted)
        self.tell_presence()

    def tell_presence(self):
        presence = {"here": self.here or self.elsewhere, "name": self.name}
        last = self.faces.retained.get("presence")
        if last is None or last.data != presence:
            self.faces.send("presence", jsonsig(presence, time=time.time(), flush=True))
            self.stir()

    def from_face(self, conn, input_id, signal, meta):
        holder = self.who_of.get(conn)
        if holder is None or conn not in self.place_of:
            return  # a face that has not said hello, or one being disconnected
        self.take(self.place_of[conn], input_id, signal.data, f"the face {conn.peer_id}", None if holder == OWNER else holder)

    def take(self, place, input_id, data, who, guest=None):
        """Pass on what a face (or a `POST /act`) at `place` sends. It wakes the Mindform, so only what is
        well-formed goes on, and from the owner's faces the words and touches only of the place where the Mindform
        is: elsewhere the pet is not there to be touched. `guest` is the name of the guest whose face it is: a guest
        sees the pet wherever it is, so a guest's words and touches go on from the guest's own place, with who it is;
        and a guest does not send it away, open its letters, show it photos or speak for other Mindforms. None when it was taken; else why not,
        for the log and the answer to `/act`."""
        now = time.time()

        def dropped(why):
            log.warning("%s: %s", why, who) if why.startswith("malformed") else log.info("%s: %s", why, who)
            return why

        by = {}
        if guest is not None:
            if guest not in self.guests:
                return dropped("a guest whose key was taken back")
            if input_id in ("read", "send_off", "show", "heard", "company"):  # the last two: who else stands on a desk, and what
                return dropped(f"a {input_id} from a guest: that is the owner's to do")  # they say, is not a guest's to tell
            if input_id in ("text", "touch", "call"):
                count, seconds = GUEST_RATE
                recent = [when for when in self.sent_by.get(guest, []) if when > now - seconds]
                if len(recent) >= count:
                    return dropped(f"more than {count} from one guest in {seconds:g}s: a {input_id} is dropped")
                self.sent_by[guest] = recent + [now]
            by = {"place": place, "who": guest, "tier": self.guests[guest]["tier"]}

        if input_id == "read":
            if isinstance(data, dict) and isinstance(data.get("id"), str):
                return self.opened(data["id"], None)
            return dropped("malformed: a read is {\"id\"}")
        if input_id == "call":
            if place is None or place == self.here:
                return dropped(f"a call from {place}, where the Mindform is, is dropped")
            if now - self.called.get(place, 0) < CALL_GAP:
                return dropped(f"a call from {place} again within {CALL_GAP}s is dropped")
            self.called[place] = now
            self.contact(place, now)
            log.info("a call from %s", place)
            if self.reported is None or place not in [p["place"] for p in self.reported["places"]]:
                self.report()  # a place that calls can be gone to at once: the Mindform hears of it with the call
            if not self.mind.send("call", jsonsig({"place": place, **by}, time=now)):
                return dropped(f"the Mindform is not connected: a call from {place} is lost")
            return None
        if input_id == "send_off":
            if place is None or place != self.here:
                return dropped(f"a send-off from {place}, where the Mindform is not, is dropped")
            return self.send_off(place, now)
        if input_id == "sight":
            return self.took_sight(data, place, now)
        if input_id == "location":
            return self.took_location(data, place, now)
        if input_id == "where":
            if place is None or place != self.here:
                return dropped("a where from where the Mindform is not is dropped")
            shown = where_of(data)
            if shown is None:
                return dropped("malformed: a where is dropped")
            return self.tell_where({"place": place, **shown}, now)
        if place is None or (place != self.here and not (guest is not None and input_id in ("text", "touch"))):
            return dropped(f"a {input_id} from {place}, where the Mindform is not, is dropped")
        if input_id == "show":
            return self.shown(data, place, now, dropped)
        if input_id == "heard":
            heard = heard_of(data)
            if heard is None:
                return dropped('malformed: a heard is {"from", "text"}')
            if not self.mind.send("heard", jsonsig({"place": place, **heard}, time=now)):
                return dropped("the Mindform is not connected: a heard is lost")
            return None
        if input_id == "company":
            company = company_of(data)
            if company is None:
                return dropped('malformed: a company is {"others": [{"name", "here", "x", "y", "w", "h"}]}')
            return self.tell_company({"place": place, **company}, now)
        if input_id == "text" and isinstance(data, str) and data.strip():
            data = data.strip()
            if len(data) > TEXT_LIMIT:
                data = data[:TEXT_LIMIT] + f"\n… (cut; the whole text has {len(data)} characters)"
            passed = jsonsig({"text": data, **by}, time=now) if by else text(data, time=now)
        elif input_id == "touch" and isinstance(data, dict):
            kind, seconds = data.get("kind"), data.get("seconds")
            if not (isinstance(kind, str) and 0 < len(kind) <= 32 and number(seconds) and seconds >= 0):
                return dropped('malformed: a touch is {"kind", "seconds"}')
            passed = jsonsig({"kind": kind, "seconds": seconds, **by}, time=now)
        else:
            return dropped(f"malformed: a {input_id} is dropped")
        self.contact(place, now)
        if not self.mind.send(input_id, passed):
            return dropped(f"the Mindform is not connected: a {input_id} is lost")
        return None

    def contact(self, place, when):
        if place in self.places:
            self.places[place]["last_contact"] = when

    # -- the guests

    def keep_guests(self):
        try:
            write_json(self.data / GUESTS, {"guests": self.guests, "revoked": self.revoked})
        except OSError as exc:
            log.warning("the guests are not kept: %s", exc)

    def faces_of(self, who):
        return [conn for conn, holder in self.who_of.items() if holder == who and not conn.closed and conn in self.place_of]

    def tell_one(self, data):
        """`tell`: words for one person alone, in a bubble on their faces: a guest's, wherever they are, or the
        owner's where the Mindform is. Not kept in `said`."""
        to, words = (data.get("to"), data.get("text")) if isinstance(data, dict) else (None, None)
        if not (isinstance(to, str) and isinstance(words, str) and words.strip()):
            return self.error('`tell` takes {"to": "owner" | a guest\'s name, "text"}', {"tell": data if isinstance(data, (dict, str)) else {}})
        request = {"tell": {"to": to}}
        if to != OWNER and to not in self.guests:
            return self.error(f"there is no guest {to!r} (the guests: {', '.join(sorted(self.guests)) or 'none'})", request)
        words, limit = words.strip(), int(self.config.get("say_limit", 280))
        if limit and len(words) > limit:
            words = words[: limit - 1].rstrip() + "…"
        heard = sum(conn.send("say", text(words, time=time.time())) for conn in self.faces_of(to))
        if not heard:
            where = "at the place where you are" if to == OWNER else "now"
            return self.error(f"{to} has no face connected {where}: nobody heard it", request)

    def guests_list(self):
        listed = []
        for name, guest in sorted(self.guests.items()):
            more = {"via": guest["via"]} if guest.get("via") else {}
            listed.append({"name": name, **{k: guest.get(k) for k in ("tier", "created", "by", "place")}, **more, "where": "web", "connected": len(self.faces_of(name))})
        return listed

    def invites_list(self):
        return self.register.listing()

    def manage_guests(self, data):
        """`guests`: list them, take a key back, change a tier. A key taken back stops working at once: the faces
        that hold it are disconnected, and it is remembered (as a hash) as one that was real."""
        request, now = {"guests": data if isinstance(data, dict) else {}}, time.time()
        if not isinstance(data, dict):
            return self.error('`guests` takes {"list": true}, {"revoke": name} or {"tier", "name"}', request)
        if "revoke" in data:
            name = data["revoke"]
            guest = self.guests.pop(name, None) if isinstance(name, str) else None
            if guest is None:
                return self.error(f"there is no guest {name!r} (the guests: {', '.join(sorted(self.guests)) or 'none'})", request)
            self.guest_keys.pop(guest["hash"], None)
            self.revoked = (self.revoked + [guest["hash"]])[-REVOKED_KEEP:]
            self.sent_by.pop(name, None)
            self.keep_guests()
            for conn, holder in list(self.who_of.items()):
                if holder == name:
                    del self.who_of[conn]  # nothing more is taken from it: the name may be another guest's by then
                    self.hang_up(conn, "the key was taken back")
            log.info("a guest's key is taken back (%s)", guest.get("tier"))
            return self.mind.send("guests", jsonsig({"event": "revoked", "name": name}, time=now))
        if "tier" in data or "name" in data:
            name, tier = data.get("name"), data.get("tier")
            if tier not in TIERS:
                return self.error(f"a guest's tier is one of {', '.join(TIERS)} (the owner's is not yours to give)", request)
            if not isinstance(name, str) or name not in self.guests:
                return self.error(f"there is no guest {name!r} (the guests: {', '.join(sorted(self.guests)) or 'none'})", request)
            if self.guests[name]["tier"] != tier:
                self.guests[name]["tier"] = tier
                self.keep_guests()
                if self.told(self.guests[name]["place"]):
                    self.report()
            return self.mind.send("guests", jsonsig({"event": "tier", "name": name, "tier": tier}, time=now))
        if data.get("list") is True:
            return self.mind.send("guests", jsonsig({"event": "list", "guests": self.guests_list(), "invites": self.invites_list()}, time=now))
        return self.error('`guests` takes {"list": true}, {"revoke": name} or {"tier", "name"}', request)

    def name_taken(self, name):
        return name.casefold() in {taken.casefold() for taken in self.guests} | {OWNER, self.name.casefold()}

    def mind_key(self):
        """The Mindform's public key in hex, or None: `npub` of the module's settings, else `[mind] npub` of
        mindform.toml (read again when the file changes). The public key is all this module has of it."""
        given = self.config.get("npub")
        if not given:
            try:
                file = self.home / "mindform.toml"
                mtime = file.stat().st_mtime
                if self.settings[0] != mtime:
                    with open(file, "rb") as handle:
                        self.settings = (mtime, tomllib.load(handle))
                given = self.settings[1].get("mind", {}).get("npub")
            except (OSError, tomllib.TOMLDecodeError, AttributeError):
                given = None
        try:
            return nostr.pubkey_hex(given) if isinstance(given, str) and given else None
        except ValueError:
            return None

    def invited(self, token):
        """(id, invitation, why not): the invitation a token is for. `id` is None for a token that is not one of
        ours (a guess): not a token, not signed by the Mindform's key, not in the register, or an invitation to
        what no page gives. Else it is ours, and `why not` says why it invites no one now."""
        issuer = self.mind_key()
        if issuer is None or not isinstance(token, str) or not token:
            return None, None, "unknown"
        mark = hashlib.sha256(issuer.encode() + token.encode("utf-8", "replace")).digest()
        invite_id = self.verified.get(mark)
        if invite_id is None:
            invite_id, invite = self.register.find(token, issuer)  # the signature is checked here, with the public key
            if invite_id is None:
                return None, None, "unknown"
            if len(self.verified) >= VERIFIED:
                self.verified.pop(next(iter(self.verified)))
            self.verified[mark] = invite_id
        else:
            invite = self.register.read().get(invite_id)
        if invite is None or invite.get("tier") not in TIERS:  # a master's is redeemed over Nostr, with the owner's signature
            return None, None, "unknown"
        return invite_id, invite, invites.why_not(invite)

    def join(self, invite_id, name):
        """Redeem an invitation: the one who has it is a guest from now, by `name`, with a key of their own, which
        is given once and kept here as a hash. The Mindform hears `joined`. Raises invites.Refused when the
        invitation was used up, taken back or ran out in the meantime (the gate redeems the same ones)."""
        key, now = "g1." + secrets.token_urlsafe(32), time.time()
        invite = self.register.use(invite_id, name, "web", now, allow=lambda entry: None if entry.get("tier") in TIERS else "unknown invitation")
        place = guest_place(name, {guest["place"] for guest in self.guests.values()})
        via = {"via": invite["via"]} if invite.get("via") else {}
        self.guests[name] = {"hash": key_hash(key), "tier": invite["tier"], "created": now, "by": f"invite:{invite_id}", **via, "place": place}
        self.guest_keys[self.guests[name]["hash"]] = name
        self.keep_guests()
        log.info("an invitation %s was redeemed: a guest more (%s), %d in all", invite_id[:12], invite["tier"], len(self.guests))
        if not self.mind.send("joined", jsonsig({"who": name, "tier": invite["tier"], "invite": invite_id, "place": place, **via}, time=now)):
            log.warning("the Mindform is not connected: it will see the guest in `guests`")
        return {"key": key, "who": name, "tier": invite["tier"], "place": place, "mindform": self.name}

    # -- wrong keys

    def barred(self, source):
        """Seconds a source of requests still has to wait after its wrong keys; 0 when it need not."""
        entry = self.fails.get(source)
        return max(0.0, entry["until"] - time.time()) if entry else 0.0

    def failed(self, source):
        """A wrong key from a source. From the `fail_limit`th on it waits: a second, and twice as long for each one
        more, at most `fail_seconds`. A source is forgotten FAIL_FORGET after its last one."""
        if self.fail_limit <= 0:
            return
        now = time.time()
        entry = self.fails.get(source)
        if entry is None or now - entry["last"] > FAIL_FORGET:
            if len(self.fails) >= FAIL_KEEP:
                self.fails = {s: e for s, e in self.fails.items() if now - e["last"] <= FAIL_FORGET and e["until"] > now}
            entry = self.fails[source] = {"count": 0, "last": now, "until": 0.0}
        entry["count"] += 1
        entry["last"] = now
        over = entry["count"] - self.fail_limit
        if over >= 0:
            entry["until"] = now + min(self.fail_max, 2.0 ** min(over, 32))
            log.warning("%d wrong keys from %s: it waits %.0fs", entry["count"], source, entry["until"] - now)

    def comes_from(self, writer, headers):
        peer = writer.get_extra_info("peername")
        return source_of(client_of(peer[0] if peer else None, headers.get("x-forwarded-for"), self.trusted))

    def refuse(self, source, target, headers):
        """A request without a key that is good: count it when it is a guess (a key was given, and it never was a
        guest's, nor is it an invitation of ours that is over)."""
        given = self.given(target, headers)
        if given and not self.taken_back(target, headers) and not any(self.invited(key)[0] for key in given):
            self.failed(source)

    # -- the places

    def arrive(self, place, bring=True):
        """A face is at a place. A place that is new comes; where the Mindform is nowhere, it is here now (`bring`:
        a face of the owner's brings it, a guest's does not: the guest sees it anyway). A place in the pocket is
        taken out (told once it has stayed so for settle_seconds)."""
        for timers in (self.leaving, self.expiring):
            timer = timers.pop(place, None)
            if timer is not None:
                timer.cancel()
        changed = False
        if place not in self.places:
            self.places[place] = {"since": time.time()}
            changed = True
        elif "pocket" in self.places[place]:
            changed = True
        if self.here is None and self.elsewhere is None and place != self.sent_from and bring:
            self.at(place)
            log.info("the Mindform is at %s, the first place to come", place)
            changed = True
        if changed:
            self.changed()

    def vacated(self, place):
        """A face left a place. When the place has had no face for settle_seconds, it goes; or, when a carried face
        was there, it is in the pocket."""
        if place in self.place_of.values() or place in self.leaving or place not in self.places:
            return
        if place in self.carried:
            if not self.told(place):
                self.places[place]["pocket"] = time.time()  # never told of as open: it is told of in the pocket
            self.leaving[place] = self.later(self.settle, self.left, place)
            return
        if self.settling and self.reported is not None and not self.told(place):
            # It came and went before the Mindform heard of it (a Mac in DarkWake): it goes at once, quietly, and the
            # pending report waits settle_seconds again, so it does not tell of a place that is no longer there.
            self.places.pop(place, None)
            log.info("the place %s came and went before it settled", place)
            if self.here == place:
                self.here = None
                self.arrange()
            self.changed()
            return
        self.leaving[place] = self.later(self.settle, self.left, place)

    def told(self, place):
        """Has the Mindform been told of the place?"""
        return self.reported is not None and any(p["place"] == place for p in self.reported["places"])

    def left(self, place):
        """A place has had no face for settle_seconds."""
        self.leaving.pop(place, None)
        if place in self.place_of.values() or place not in self.places:
            return
        if place in self.carried:
            return self.pocketed(place)
        self.gone(place)

    def pocketed(self, place):
        """A carried place has had no face for settle_seconds: it is in the owner's pocket. It stays a place, and
        the Mindform can be there, until pocket_seconds pass without a word from it."""
        info = self.places[place]
        info["pocket"] = info.get("pocket") or time.time()  # the time told already, if it was
        self.keep_pocket(place)
        log.info("the place %s is in the pocket", place)
        self.report()  # it has waited settle_seconds already

    def keep_pocket(self, place):
        """A word from a place in the pocket (or its going there): it stays pocket_seconds more."""
        timer = self.expiring.pop(place, None)
        if timer is not None:
            timer.cancel()
        self.expiring[place] = self.later(self.pocket, self.gone, place)

    def heard_from(self, place):
        """A glance or an act at a place: a place in the pocket stays pocket_seconds more."""
        if place in self.expiring and place not in self.place_of.values() and place not in self.leaving:
            self.keep_pocket(place)

    def gone(self, place):
        self.leaving.pop(place, None)
        timer = self.expiring.pop(place, None)
        if timer is not None:
            timer.cancel()
        if place in self.place_of.values() or self.places.pop(place, None) is None:
            return
        self.carried.discard(place)
        log.info("the place %s has gone", place)
        if self.here == place:
            self.here = None
            log.info("the Mindform is at no place")
            self.arrange()
        self.report()  # it has waited settle_seconds (or pocket_seconds) already

    def go(self, data):
        place = data.get("place") if isinstance(data, dict) else None
        if not isinstance(place, str) or not NAME.match(place):
            return self.error('`go` takes {"place": "<name of a place>"}', data if isinstance(data, (dict, str)) else {"type": type(data).__name__})
        if place not in self.places:
            there = ", ".join(sorted(self.places)) or "none"
            return self.error(f"there is no place {place!r} (the places: {there})", data, places=sorted(self.places))
        if place != self.here:
            log.info("the Mindform goes from %s to %s", self.here, place)
            self.at(place)
            self.arrange()
            self.hand_over(place)
        self.report(force=True)  # at once: the kernel waits for it

    def at(self, place):
        """The Mindform is at a place now, in this body. A place it was sent away from is forgotten: it has come back. The faces
        there receive what it said there (call `arrange` next: the faces where it was are no longer offered it)."""
        self.here, self.elsewhere = place, None
        self.faces.retained["said"] = jsonsig(self.said_data(place), time=time.time(), flush=True)
        if self.sent_from is not None:
            self.keep_sent_from(None)

    def act(self, place, input_id, data):
        """`POST /act`: a carried face comes to `place`, gives one input and goes, under the rules of a face: the
        place comes (in the pocket, as it is left at once), the Mindform is brought there when it is at no place,
        and the input counts only where it may. A place in the pocket stays pocket_seconds more. None when the input
        was taken; else why not."""
        now = time.time()
        self.carried.add(place)
        changed = False
        if place not in self.places:
            self.places[place] = {"since": now, "pocket": now}
            log.info("the place %s has come, in the pocket", place)
            changed = True
        if place not in self.place_of.values() and place not in self.leaving:
            self.keep_pocket(place)
        if self.here is None and self.elsewhere is None and place != self.sent_from:
            self.at(place)
            self.arrange()
            log.info("the Mindform is at %s, the first place to come", place)
            changed = True
        if changed:
            self.changed()
        return self.take(place, input_id, data, f"an act at {place}")

    def send_off(self, place, now):
        """The owner sends the Mindform away from the place where it is: it is at no place, the faces there see it
        leave, and the Mindform hears it, with where it was, at once. The first face to come does not bring it back
        here; only its own `go` does."""
        log.info("the Mindform is sent away from %s", place)
        self.contact(place, now)
        self.here = None
        self.keep_sent_from(place)
        self.arrange()
        self.report(force=True)
        if not self.mind.send("sent_off", jsonsig({"place": place, "by": "owner"}, time=now)):
            log.warning("the Mindform is not connected: it will hear on `places` that it is at no place")

    def kept_sent_from(self):
        try:
            place = json.loads((self.data / SENT_FROM).read_text(encoding="utf-8")).get("place")
            return place if isinstance(place, str) and NAME.match(place) else None
        except (OSError, ValueError, AttributeError):
            return None

    def keep_sent_from(self, place):
        self.sent_from = place
        path = self.data / SENT_FROM
        try:
            if place is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(json.dumps({"place": place}), encoding="utf-8")
        except OSError as exc:
            log.warning("where the Mindform was sent away from is not kept: %s", exc)

    def hand_over(self, place):
        """What was showing goes along: the last words while still in a bubble, the expression still on the face."""
        now = time.time()
        said = [self.said[0]] if self.said and self.said[1] > now else []
        expressed = self.expressed[0] if self.expressed and self.expressed[1] > now else None
        if said or expressed:
            for conn, at in list(self.place_of.items()):
                if at == place:
                    asyncio.get_running_loop().create_task(self.hand_to(conn, said, expressed))

    async def hand_to(self, conn, said, expressed):
        for _ in range(int(HAND_OVER / 0.05)):  # the face subscribes again once it hears it is here
            if conn.closed or self.place_of.get(conn) != self.here:
                return
            if conn.subscribers("say") and conn.subscribers("express"):
                break
            await asyncio.sleep(0.05)
        for signal in said:
            conn.send("say", signal)
        if expressed:
            conn.send("express", expressed)

    def pocket_of(self, place):
        """Since when a place has been in the pocket, or None: a place with a face is open."""
        info = self.places.get(place)
        return None if info is None or place in self.place_of.values() else info.get("pocket")

    def places_data(self):
        listed = []
        for place, info in sorted(self.places.items()):
            entry = {"place": place, **{k: v for k, v in info.items() if k != "pocket"}}
            if self.pocket_of(place) is not None:
                entry["pocket"] = info["pocket"]
            if place.startswith(GUEST_PLACE):
                name = next((n for n, guest in self.guests.items() if guest["place"] == place), None)
                if name is not None:
                    entry.update(who=name, tier=self.guests[name]["tier"])
            listed.append(entry)
        return {"here": self.here, "places": listed}

    def changed(self):
        """The places or where the Mindform is changed because a face came. The Mindform hears of it once they have
        stayed the same for settle_seconds: a face that comes for a moment (a Mac in DarkWake) does not wake it."""
        if self.settling:
            self.settling.cancel()
        wait = self.settle if self.reported is not None else min(self.settle, FIRST_SETTLE)
        self.settling = self.later(wait, self.report)
        self.stir()

    def report(self, force=False):
        if self.settling:
            self.settling.cancel()
            self.settling = None
        self.stir()
        data = self.places_data()
        for entry in data["places"]:
            if "pocket" not in entry:  # told as open: its next time in the pocket starts afresh
                self.places[entry["place"]].pop("pocket", None)
        bare = lambda d: (d["here"], [tuple(p.get(k) for k in ("place", "since", "pocket", "expires", "tier")) for p in d["places"]])  # noqa: E731  without last_contact
        if not force and self.reported is not None and bare(data) == bare(self.reported):
            return
        self.reported = data
        log.info("places: here %s; %s", data["here"], ", ".join(p["place"] + (" (pocket)" if "pocket" in p else "") for p in data["places"]) or "none")
        self.mind.send("places", jsonsig(data, time=time.time(), flush=True))

    # -- what the Mindform said

    def said_data(self, place):
        cutoff = time.time() - SAID_SECONDS
        return {"said": [words for words in self.said_at.get(place, []) if words["time"] > cutoff]}

    def remember_said(self, words, when):
        """The Mindform said something where it is: the faces there have it on `said`, also those that were not
        connected when it was said (a phone in his pocket), until it is one of the 20 last or a day old."""
        if self.here is None:
            return
        place, cutoff = self.here, when - SAID_SECONDS
        kept = [w for w in self.said_at.get(place, []) if w["time"] > cutoff] + [{"text": words, "time": when}]
        self.said_at[place] = kept[-SAID_KEEP:]
        self.faces.send("said", jsonsig(self.said_data(place), time=when, flush=True))
        self.stir()
        try:
            (self.data / SAID).write_text(json.dumps(self.said_at, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            log.warning("what the Mindform said is not kept: %s", exc)

    # -- the screen and the eyes

    def unable(self, what, hint):
        """Why no face where the Mindform is can do something: none there can, or the place is in his pocket."""
        if self.pocket_of(self.here) is not None:
            return f"{self.here} is in his pocket: nothing there can {what} until he takes it out"
        return f"no face at {self.here} can {what} ({hint})"

    def able(self, output):
        """The faces where the Mindform is that can carry out `output` (move, look, see, locate, tap): those subscribed
        to it."""
        return [conn for conn, at in self.place_of.items() if at == self.here and not conn.closed and conn.subscribers(output)]

    def move(self, data):
        """Walk on the screen: the faces where the Mindform is do it, and say `where` when it has got there."""
        request = move_request(data)
        if request is None:
            shown = data if isinstance(data, (dict, str)) else {"type": type(data).__name__}
            return self.error('`move` takes {"x", "y"}, {"dx", "dy"}, {"to": "left" | "right" | "center" | "bottom"} or '
                              '{"peek": "left" | "right" | "top" | false}', shown)
        if self.here is None:
            return self.error("you are at no place: there is nowhere to walk", data)
        faces = self.able("move")
        if not faces:
            return self.error(self.unable("move you", "a phone's page cannot"), data)
        for conn in faces:
            conn.send("move", jsonsig(request, time=time.time()))

    def ask_sight(self, port, data):
        """`look` or `see`: ask the faces where the Mindform is for one picture. The first answer counts; a face
        whose owner has not allowed it answers with the reason."""
        what = "look at the screen" if port == "look" else "see through a camera"
        request = {port: data if isinstance(data, dict) else {}}
        if data is not None and not isinstance(data, dict):
            return self.error(f"`{port}` takes {{}}" + (' or {"facing": "back" | "front"}' if port == "see" else ""), request)
        asked = {}
        if port == "see" and isinstance(data, dict) and "facing" in data:
            if data["facing"] not in FACINGS:
                return self.error('`see` takes {} or {"facing": "back" | "front"}', request)
            asked["facing"] = data["facing"]
        if self.here is None:
            return self.error(f"you are at no place: there is nothing to {what} with", request)
        faces = self.able(port)
        if not faces:
            return self.error(self.unable(what, "a phone's page cannot"), request)
        waiting = sum(1 for a in self.asked.values() if a["port"] in SIGHT_KINDS)
        if waiting >= 4:
            return self.error(f"still waiting for {waiting} pictures; ask again when they have come", request)
        self.ask(port, request, faces, asked)

    def ask(self, port, request, faces, data):
        """Ask the faces for an answer (a picture, a location) that comes back with the id; the first counts."""
        self.asks += 1
        rid, now = f"{port}{self.asks}", time.time()
        wait = float(self.config.get("sight_wait_seconds", SIGHT_WAIT))
        self.asked[rid] = {"port": port, "request": request, "place": self.here, "timer": self.later(wait, self.unanswered, rid, wait)}
        for conn in faces:
            conn.send(port, jsonsig({"id": rid, **data}, time=now))

    def locate(self, data):
        """`locate`: ask the faces where the Mindform is where the device is, roughly. The owner allows it on the
        face (off until then); a face that may not answers with the reason."""
        request = {"locate": data if isinstance(data, dict) else {}}
        if data is not None and not isinstance(data, dict):
            return self.error("`locate` takes {}", request)
        if self.here is None:
            return self.error("you are at no place: there is nothing to locate", request)
        faces = self.able("locate")
        if not faces:
            return self.error(self.unable("tell where it is", "only a phone can"), request)
        if sum(1 for a in self.asked.values() if a["port"] == "locate") >= 4:
            return self.error("still waiting for 4 locations; ask again when they have come", request)
        self.ask("locate", request, faces, {})

    def took_location(self, data, place, now):
        """A face's answer to `locate`: the place, roughly, to the Mindform."""
        asked = self.asked.get(data.get("id")) if isinstance(data, dict) and isinstance(data.get("id"), str) else None
        if asked is None or asked["port"] != "locate":
            return log.info("a location nobody waits for (from %s) is dropped", place)
        del self.asked[data["id"]]
        asked["timer"].cancel()
        if isinstance(data.get("error"), str):
            return self.error(data["error"].strip()[:500] or "the face did not say where it is", asked["request"])
        shown = location_of(data)
        if shown is None:
            return self.error("the face sent a location that is not {lat, lon, accuracy}", asked["request"])
        log.info("a location from %s (%s)", asked["place"], shown.get("area", "no area"))
        if not self.mind.send("location", jsonsig({"place": asked["place"], **shown, "at": now}, time=now)):
            log.warning("the Mindform is not connected: a location is lost")

    def tap(self, data):
        """`tap`: the Mindform touches him, through the faces where it is that may (a face subscribes to `tap` only
        while the owner allows it: 允许她碰我)."""
        pattern = data.get("pattern", "light") if isinstance(data, dict) else None
        if not isinstance(data, dict) or set(data) - {"pattern"} or pattern not in PATTERNS:
            shown = data if isinstance(data, (dict, str)) else {"type": type(data).__name__}
            return self.error('`tap` takes {} or {"pattern": "light" | "double" | "long"}', {"tap": shown})
        if self.here is None:
            return self.error("you are at no place: there is no one to touch", {"tap": data})
        faces = self.able("tap")
        if not faces:
            return self.error(self.unable("touch him", "only a phone or a watch can, and only while the owner allows it: 允许她碰我"), {"tap": data})
        for conn in faces:
            conn.send("tap", jsonsig({"pattern": pattern}, time=time.time()))

    def shown(self, data, place, now, dropped):
        """The owner shows the Mindform a photo, from where it is: kept like a picture it took, told as `sight` with
        `"kind": "photo"` and `"by": "owner"`. It did not ask; no switch of the owner's is in the way: he gives it."""
        width, height = (data.get("w"), data.get("h")) if isinstance(data, dict) else (None, None)
        try:
            blob = base64.b64decode(data.get("jpeg", ""), validate=True) if isinstance(data, dict) and isinstance(data.get("jpeg"), str) else b""
        except ValueError:
            blob = b""
        if not blob.startswith(JPEG) or len(blob) > SIGHT_LIMIT or not (positive(width, True) and positive(height, True)):
            return dropped("malformed: a photo to show is a JPEG of its size")
        note = data.get("note")
        note = " ".join(note.split())[:NOTE_LIMIT] if isinstance(note, str) and note.strip() else None
        try:
            path = save_sight(self.sights, "photo", blob, int(self.config.get("sight_keep", 20)), now)
        except OSError as exc:
            return dropped(f"the photo could not be kept: {exc}")
        log.info("a photo (%dx%d, %d bytes) shown at %s: %s", width, height, len(blob), place, path)
        self.contact(place, now)
        sight = {"kind": "photo", "path": str(path), "w": width, "h": height, "at": now, "place": place, "by": "owner", **({"note": note} if note else {})}
        if not self.mind.send("sight", jsonsig(sight, time=now)):
            return dropped(f"the Mindform is not connected: the photo {path} is kept, unannounced")
        return None

    def unanswered(self, rid, wait):
        asked = self.asked.pop(rid, None)
        if asked:
            what = "location" if asked["port"] == "locate" else "picture"
            self.error(f"no {what} came from the face at {asked['place']} within {wait:g} seconds", asked["request"])

    def took_sight(self, data, place, now):
        """A face's answer to `look` or `see`: the picture goes into the data folder, its path to the Mindform."""
        asked = self.asked.get(data.get("id")) if isinstance(data, dict) and isinstance(data.get("id"), str) else None
        if asked is None or asked["port"] not in SIGHT_KINDS:
            return log.info("a picture nobody waits for (from %s) is dropped", place)
        del self.asked[data["id"]]
        asked["timer"].cancel()
        if isinstance(data.get("error"), str):
            return self.error(data["error"].strip()[:500] or "the face did not take the picture", asked["request"])
        width, height = data.get("w"), data.get("h")
        try:
            blob = base64.b64decode(data.get("jpeg", ""), validate=True) if isinstance(data.get("jpeg"), str) else b""
        except ValueError:
            blob = b""
        if not blob.startswith(JPEG) or len(blob) > SIGHT_LIMIT or not (positive(width, True) and positive(height, True)):
            return self.error("the face sent a picture that is not a JPEG of its size", asked["request"])
        kind = SIGHT_KINDS[asked["port"]]
        try:
            path = save_sight(self.sights, kind, blob, int(self.config.get("sight_keep", 20)), now)
        except OSError as exc:
            return self.error(f"the picture could not be kept: {exc}", asked["request"])
        log.info("a picture (%s, %dx%d, %d bytes) from %s: %s", kind, width, height, len(blob), place, path)
        sight = {"kind": kind, "path": str(path), "w": width, "h": height, "at": now, "place": asked["place"]}
        if not self.mind.send("sight", jsonsig(sight, time=now)):
            log.warning("the Mindform is not connected: the picture %s is kept, unannounced", path)

    def tell_where(self, shown, now):
        """Pass on where the pet is: when it differs from what the Mindform was last told (`by` aside), at most once
        in `where_seconds`; the last one always arrives."""
        if self.where_next:
            self.where_next.cancel()
            self.where_next = None
        if self.where and where_bare(self.where[0]) == where_bare(shown):
            return
        gap = float(self.config.get("where_seconds", WHERE_GAP))
        wait = self.where[1] + gap - now if self.where else 0
        if shown.get("by") == "move":
            wait = 0  # the Mindform asked to walk: it hears where it got to at once
        if wait <= 0:
            self.pass_where(shown)
        else:
            self.where_next = self.later(wait, self.pass_where, shown)

    def pass_where(self, shown):
        self.where_next = None
        self.where = (shown, time.time())
        self.mind.send("where", jsonsig(shown, time=time.time(), flush=True))

    def tell_company(self, company, now):
        """Pass on who else is on the desktop: at once when someone came or went or is here or not (or the place is
        another), the places where they stand at most once in `where_seconds` (the last always arrives), nothing when
        nothing changed. A face alone on its desktop tells of no one: that does not wake the Mindform, unless it was
        told of someone."""
        if self.company_next:
            self.company_next.cancel()
            self.company_next = None
        last = self.company[0] if self.company else None
        if last == company or (last is None and not company["others"]):
            return None
        wait = 0
        if last is not None and last["place"] == company["place"] and company_bare(last) == company_bare(company):
            wait = self.company[1] + float(self.config.get("where_seconds", WHERE_GAP)) - now
        if wait <= 0:
            self.pass_company(company)
        else:
            self.company_next = self.later(wait, self.pass_company, company)
        return None

    def pass_company(self, company):
        self.company_next = None
        self.company = (company, time.time())
        self.mind.send("company", jsonsig(company, time=time.time(), flush=True))

    # -- the letters

    def take_letters(self, data):
        letters = shown_letters(data)
        if letters is None:
            return log.warning("letters that are not {letters: [...]} are dropped: %.200r", data)
        self.letters = letters
        unread = {key_of(letter) for letter in letters if letter["read"] is None}
        self.reads = {key: read for key, read in self.reads.items() if key in unread}  # what the kernel has noted goes
        self.faces.send("letters", jsonsig({"letters": letters, "hash": fingerprint(letters)}, time=time.time(), flush=True))
        self.tell_digest()
        early, self.early = self.early, {}
        for letter_id, when in early.items():
            self.opened(letter_id, None, when)

    def tell_digest(self):
        """The fingerprints of the skin and the letters, to every face: a face that keeps them subscribes to `skin`
        and `letters` only when they differ (a phone on a slow line reconnects many times a day)."""
        digest = {"skin": self.skin["hash"] if self.skin else None, "letters": fingerprint(self.letters) if self.letters is not None else None}
        last = self.faces.retained.get("digest")
        if last is None or last.data != digest:
            self.faces.send("digest", jsonsig(digest, time=time.time(), flush=True))
        self.stir()

    def opened(self, letter_id, conn, when=None):
        """A face says the owner opened a letter. The kernel is told once, for the first opening; it notes it and
        tells the Mindform."""
        when = when or time.time()
        if self.letters is None:  # the kernel's letters are not here yet: the face had them from before
            if len(self.early) < EARLY_READS:
                self.early.setdefault(letter_id[:64], when)
            return
        letter = next((letter for letter in self.letters if letter["id"] == letter_id), None)
        if letter is None:
            return log.warning("a face opened a letter that is not kept: %r", letter_id[:64])
        if letter["read"] is not None or key_of(letter) in self.reads:
            return
        self.reads[key_of(letter)] = {"data": {"id": letter["id"], "title": letter["title"], "time": when}, "sent": False}
        self.stir()
        self.tell_reads()

    def tell_reads(self):
        """Tell the kernel which letters were opened, as soon as it listens."""
        for read in self.reads.values():
            if not read["sent"] and self.mind.send("read", jsonsig(read["data"], time=time.time())):
                read["sent"] = True

    # -- the skin

    def look(self):
        """What the skin folder looks like without reading it: the size and the time of change of every file."""
        found = []
        try:
            for path in sorted(self.folder.rglob("*")):
                info = path.stat()
                found.append((str(path.relative_to(self.folder)), info.st_size, info.st_mtime_ns))
        except OSError as exc:
            found.append(str(exc))
        return found

    def load(self):
        """Read the skin. A good one that differs from the present one goes to the faces; a bad one changes nothing."""
        try:
            skin = read_skin(self.folder)
        except SkinError as exc:
            if str(exc) != self.fault:  # the same fault is told once
                self.fault, self.untold = str(exc), True
            return log.warning("the skin in %s is not taken: %s", self.folder, exc)
        self.fault, self.untold = None, False
        if self.skin and skin["hash"] == self.skin["hash"]:
            return
        self.skin = skin
        log.info("the skin %s (%s), %d files", skin["manifest"].get("name", ""), skin["hash"][:12], len(skin["files"]))
        self.faces.send("skin", jsonsig(skin, time=time.time(), flush=True))
        self.tell_digest()
        port = Port("express", ["text/plain"], doc=express_doc(skin))
        if port.doc != self.mind.inputs["express"].doc:  # the Mindform sees in `pb ports` what it can express
            self.mind.inputs["express"] = port
            for conn in self.mind.conns:
                conn.describe(inputs=list(self.mind.inputs.values()))

    def tell(self):
        """Tell the Mindform what is wrong with the skin, as soon as it listens."""
        if self.untold:
            kept = "the pet keeps the skin it had" if self.skin else "the pet has no skin"
            request = {"skin": self.config.get("skin", "look")}
            if self.error(f"the skin cannot be used ({kept}): {self.fault}", request):
                self.untold = False

    async def watch(self):
        """Read the skin at the start, and whenever the folder has changed and then stayed the same for one
        interval: a change of several files is read when it is complete."""
        interval = self.config.get("poll_seconds", 3)
        while True:
            look = self.look()
            if look != self.tried and (look == self.seen or self.tried is None):
                self.tried = look
                self.load()
            self.seen = look
            self.tell()
            self.tell_reads()
            await asyncio.sleep(interval)

    async def gate(self, first, second):
        """Before a handshake on the node's own server: a WebSocket handshake needs the key (else HTTP 401); any other
        request (none comes through the front) is for a file of the page. websockets before 14 passes (path,
        headers), from 14 (connection, request)."""
        legacy = isinstance(first, str)
        path, headers = (first, second) if legacy else (second.path, second.headers)
        if headers.get("Upgrade", "").lower() == "websocket":
            if self.admit(path, headers):
                return None
            status, answer, body = 401, [("Content-Type", "text/plain")], b"unauthorized\n"
        else:
            status, answer, body = page(path)
        if legacy:
            return http.HTTPStatus(status), answer, body
        from websockets.datastructures import Headers
        from websockets.http11 import Response

        return Response(status, http.HTTPStatus(status).phrase, Headers(answer), body)

    async def listen_faces(self, host, port):
        """Listen for faces on face_listen: an HTTP front answers the page, `/glance`, `/skin` and `/act` itself, and
        passes a WebSocket handshake through to the node's own server on 127.0.0.1 (websockets answers only GET, and
        only within the time of a handshake: a POST and a long poll are the front's). The server reaches into the
        node (patchbay's `listen` knows only a handshake to admit or refuse); should that ever fail, faces are still
        listened for, with the key in the address only."""
        try:
            import websockets

            server = await websockets.serve(
                self.faces._serve, "127.0.0.1", 0, subprotocols=[patchbay.SUBPROTOCOL], origins=None,
                process_request=self.gate, max_size=patchbay.MAX_SIZE, ping_interval=10, ping_timeout=20,
            )  # fmt: skip
            self.faces._servers.append(server)
            self.inner = server.sockets[0].getsockname()[1]
        except (AttributeError, TypeError) as exc:
            log.warning("the node's server for faces is the plain one (%s)", exc)
            self.inner = await self.faces.listen("127.0.0.1", 0, origins=None, admit=self.admit)
        self.front = await asyncio.start_server(self.serve_http, host, port, limit=HEAD_LIMIT)

    # -- HTTP: the front on face_listen

    async def serve_http(self, reader, writer):
        """One request on face_listen: a WebSocket handshake goes through to the node's server; anything else is
        answered here, and the connection closed."""
        try:
            try:
                head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_WAIT)
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ValueError):
                return
            request = parse_head(head)
            if request is None:
                return respond(writer, 400, [("Content-Type", "text/plain")], b"bad request\n")
            method, target, headers = request
            source = self.comes_from(writer, headers)
            if headers.get("upgrade", "").lower() == "websocket":
                if wait := self.barred(source):
                    respond(writer, 429, [("Content-Type", "text/plain"), ("Retry-After", str(math.ceil(wait)))], b"too many wrong keys\n")
                elif self.holder(target, headers) is None:
                    self.refuse(source, target, headers)
                    respond(writer, 401, [("Content-Type", "text/plain")], b"unauthorized\n")
                else:
                    return await self.tunnel(head, reader, writer)
                return await writer.drain()
            status, answer, body = await self.answer(method, target, headers, reader, writer, source)
            respond(writer, status, answer, body, head_only=method == "HEAD")
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        except Exception:
            log.exception("an HTTP request on face_listen")
        finally:
            writer.close()

    async def tunnel(self, head, reader, writer):
        """Pass a WebSocket connection through to the node's server, both ways, until either end closes."""
        try:
            up_reader, up_writer = await asyncio.open_connection("127.0.0.1", self.inner)
        except OSError as exc:
            return log.warning("the node's server for faces cannot be reached: %s", exc)
        up_writer.write(head)

        async def pump(source, sink):
            try:
                while chunk := await source.read(65536):
                    sink.write(chunk)
                    await sink.drain()
            except (ConnectionError, OSError):
                pass
            finally:
                sink.close()

        await asyncio.gather(pump(reader, up_writer), pump(up_reader, writer))

    async def answer(self, method, target, headers, reader, writer, source="unknown"):
        """(status, headers, body) for a request that is not a handshake: the three with the key, joining, else the
        page. A glance and an act are the owner's; the skin is also a guest's, and theirs who holds an invitation."""
        path = "/" + PurePosixPath(urllib.parse.urlsplit(target).path).name  # behind a proxy that keeps its prefix: /aki/glance
        if path in ("/glance", "/skin", "/act") or (path == "/join" and method == "POST"):
            if wait := self.barred(source):
                return reply(429, {"error": "too many wrong keys from this address", "retry_after": math.ceil(wait)}, [("Retry-After", str(math.ceil(wait)))])
        if path == "/join":
            if method == "POST":
                return await self.http_join(headers, reader, writer, source)
            if method not in ("GET", "HEAD"):
                return 405, [("Content-Type", "text/plain"), ("Allow", "GET, HEAD, POST")], b"method not allowed\n"
            return page("/join.html")
        if path == "/card" or path in CARD_FILES:  # the Mindform's card is public: who it is and whose, signed
            if method not in ("GET", "HEAD"):
                return 405, [("Content-Type", "text/plain"), ("Allow", "GET, HEAD")], b"method not allowed\n"
            return page("/card.html") if path == "/card" else self.card_file(*CARD_FILES[path])
        if path in ("/glance", "/skin", "/act"):
            who = self.holder(target, headers)
            if who is None and path == "/skin" and any(self.invited(token)[2] is None for token in self.given(target, headers)[:1]):
                who = "invited"  # the page `/join` shows whom the invitation is from
            if who is None:
                self.refuse(source, target, headers)
                return reply(401, {"error": "unauthorized"})
            if who != OWNER and path != "/skin":
                return reply(403, {"error": f"`{path}` is the owner's"})
            if path == "/act":
                if method != "POST":
                    return reply(405, {"error": "`/act` takes POST"}, [("Allow", "POST")])
                return await self.http_act(headers, reader, writer)
            if method not in ("GET", "HEAD"):
                return reply(405, {"error": f"`{path}` takes GET"}, [("Allow", "GET, HEAD")])
            if path == "/glance":
                return await self.http_glance(urllib.parse.parse_qs(urllib.parse.urlsplit(target).query))
            return self.http_skin(headers)
        if method not in ("GET", "HEAD"):
            return 405, [("Content-Type", "text/plain"), ("Allow", "GET, HEAD")], b"method not allowed\n"
        return page(target)

    def glance(self, place=None):
        """Where the Mindform is, at a glance, for one place: what a face elsewhere knows (where it is) and, where it
        is, a little of what a face there shows. Its `etag` changes whenever it does."""
        data = {"name": self.name, "here": self.here or self.elsewhere, "skin": self.skin["hash"] if self.skin else None}
        if place is not None:
            info = self.places.get(place)
            data.update(place=place, since=info["since"] if info else None)
            if self.pocket_of(place) is not None:
                data["pocket"] = self.pocket_of(place)
            if place == self.here:
                state = self.faces.retained.get("state")
                data["state"] = state.data if state else None
                data["said"] = self.said_data(place)["said"][-GLANCE_SAID:]
                data["letters"] = self.letters_glance()
        data["etag"] = fingerprint(data)[:16]
        return data

    def letters_glance(self):
        """{"unread", "latest"}: how many letters are not read yet, and the newest of them ({"id", "title", "time"} or
        null); null before the kernel has given the letters."""
        if self.letters is None:
            return None
        unread = [letter for letter in self.letters if letter["read"] is None and key_of(letter) not in self.reads]
        latest = {k: unread[-1][k] for k in ("id", "title", "time")} if unread else None
        return {"unread": len(unread), "latest": latest}

    async def http_glance(self, query):
        """`GET /glance?place=phone[&wait=25&etag=…]`. With `etag` and `wait`, a long poll: the answer comes when the
        glance differs from `etag`, or after `wait` seconds (at most 30). A glance is not a face: it brings no
        place and does not bring the Mindform; a place in the pocket that is glanced at stays pocket_seconds more."""
        one = lambda name: (query.get(name) or [None])[-1]  # noqa: E731
        place, etag = one("place"), one("etag")
        if place is not None and not NAME.match(place):
            return reply(400, {"error": "`place` is the name of a place: 1 to 64 of A-Z a-z 0-9 . _ : -"})
        try:
            wait = float(one("wait") or 0)
        except ValueError:
            wait = math.nan
        if not math.isfinite(wait) or wait < 0:
            return reply(400, {"error": "`wait` is a number of seconds, at most 30"})
        if place is not None:
            self.heard_from(place)
        data, loop = self.glance(place), asyncio.get_running_loop()
        deadline = loop.time() + min(wait, GLANCE_WAIT)
        while etag and data["etag"] == etag and (left := deadline - loop.time()) > 0:
            try:
                await asyncio.wait_for(self.stirred.wait(), left)
            except asyncio.TimeoutError:
                pass
            data = self.glance(place)
        return reply(200, data, [("ETag", f'"{data["etag"]}"')])

    def http_skin(self, headers):
        """`GET /skin`: the data of the `skin` signal; its ETag is the hash, and 304 when `If-None-Match` has it."""
        if not self.skin:
            return reply(404, {"error": "there is no skin yet"})
        tag = self.skin["hash"]
        if self.skin_body is None or self.skin_body[0] != tag:
            self.skin_body = (tag, json.dumps(self.skin, ensure_ascii=False).encode())
        asked = [t.strip().removeprefix("W/").strip('"') for t in headers.get("if-none-match", "").split(",")]
        if tag in asked or "*" in asked:
            return 304, [("ETag", f'"{tag}"')], b""
        return 200, [("Content-Type", "application/json; charset=utf-8"), ("ETag", f'"{tag}"'), ("Cache-Control", "no-cache")], self.skin_body[1]

    async def http_act(self, headers, reader, writer):
        """`POST /act` {"place", "input", "data"}: a face for one input (see `act`). The answer says whether the
        input was taken, `{"passed", "here", "why"?}`; a request that is not well-formed is 400."""
        length = headers.get("content-length", "")
        if not length.isdigit():
            return reply(411, {"error": "a POST needs Content-Length"})
        if int(length) > BODY_LIMIT:
            return reply(413, {"error": f"the body is larger than {BODY_LIMIT} bytes"})
        if headers.get("expect", "").lower() == "100-continue":
            writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        try:
            body = await asyncio.wait_for(reader.readexactly(int(length)), BODY_WAIT)
            request = json.loads(body)
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            return reply(400, {"error": "the body did not come whole"})
        except ValueError:
            return reply(400, {"error": 'the body is JSON: {"place", "input", "data"}'})
        if not isinstance(request, dict):
            return reply(400, {"error": 'the body is JSON: {"place", "input", "data"}'})
        place, input_id, data = request.get("place"), request.get("input"), request.get("data", {})
        if not isinstance(place, str) or not NAME.match(place):
            return reply(400, {"error": "`place` is the name of a place: 1 to 64 of A-Z a-z 0-9 . _ : -"})
        if input_id not in ACTS:
            return reply(400, {"error": f"`input` is one of {', '.join(ACTS)}"})
        photo = isinstance(data, dict) and isinstance(data.get("jpeg"), str) and positive(data.get("w"), True) and positive(data.get("h"), True)
        if (
            (input_id == "text" and not (isinstance(data, str) and data.strip()))
            or (input_id in ("touch", "read") and not isinstance(data, dict))
            or (input_id == "show" and not photo)
        ):
            return reply(400, {"error": f"malformed: `data` of a {input_id}"})
        why = self.act(place, input_id, data)
        if why is not None and why.startswith("malformed"):
            return reply(400, {"error": why, "here": self.here})
        return reply(200, {"passed": why is None, "here": self.here, **({"why": why} if why else {})})

    def card_file(self, name, kind):
        """A file of the card the gate made, from the folder the modules share; 404 without a gate."""
        try:
            body = (self.register.folder / name).read_bytes()
        except OSError:
            return reply(404, {"error": "this Mindform has no card (its gate makes it)"})
        return 200, [("Content-Type", kind), ("Cache-Control", "no-cache"), ("X-Content-Type-Options", "nosniff"), ("Access-Control-Allow-Origin", "*")], body

    async def http_join(self, headers, reader, writer, source):
        """`POST /join` {"token", "name"?}: without `name`, what the invitation is (whose, which tier, the name it
        fixes); with it, redeem it: the answer has the guest's key, once. A token that is not ours is a wrong key."""
        length = headers.get("content-length", "")
        if not length.isdigit():
            return reply(411, {"error": "a POST needs Content-Length"})
        if int(length) > JOIN_LIMIT:
            return reply(413, {"error": f"the body is larger than {JOIN_LIMIT} bytes"})
        if headers.get("expect", "").lower() == "100-continue":
            writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        try:
            request = json.loads(await asyncio.wait_for(reader.readexactly(int(length)), JOIN_WAIT))
        except (asyncio.IncompleteReadError, asyncio.TimeoutError):
            return reply(400, {"error": "the body did not come whole"})
        except ValueError:
            request = None
        if not isinstance(request, dict) or not isinstance(request.get("token"), str):
            return reply(400, {"error": 'the body is JSON: {"token", "name"?}'})
        invite_id, invite, why = self.invited(request["token"])
        if invite_id is None:
            self.failed(source)
            return reply(403, {"error": "this is not an invitation of this pet", "reason": "unknown"})
        if why is not None:
            return reply(403, {"error": f"this invitation is {why}", "reason": why})
        fixed = guest_name(invite.get("name")) if invite.get("uses") == 1 else None  # an invitation for one person, by name
        about = {"mindform": self.name, "tier": invite["tier"], "expires": invite["expires"], **({"name": fixed} if fixed else {}), **({"via": invite["via"]} if invite.get("via") else {})}
        if "name" not in request:
            return reply(200, {**about, "skin": self.skin["hash"] if self.skin else None})
        name = fixed or guest_name(request["name"])
        if name is None:
            return reply(400, {"error": f"a name is 1 to {GUEST_NAME} characters, and not `{OWNER}`", "field": "name"})
        if self.name_taken(name):
            return reply(409, {"error": "someone here has that name already", "field": "name"})
        try:
            return reply(200, self.join(invite_id, name))
        except invites.Refused as exc:  # used over Nostr, or taken back, since it was looked at
            return reply(403, {"error": f"this invitation is {exc.reason}", "reason": exc.reason})
        except OSError as exc:
            log.error("the register of invitations cannot be written: %s", exc)
            return reply(503, {"error": "the invitation could not be noted; try again"})

    async def run(self):
        stopping = asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stopping.set)
        self.offline()
        self.tell_presence()
        self.tell_digest()
        await self.mind.listen("127.0.0.1", self.port)
        if self.key:
            host, _, port = self.config.get("face_listen", "0.0.0.0:8716").rpartition(":")
            await self.listen_faces(host.strip("[]") or "0.0.0.0", int(port))
            log.info("listening for faces on %s:%s", host, port)
        else:
            log.warning("the secret PET_KEY is not set: not listening for faces")
        watching = asyncio.create_task(self.watch())
        await stopping.wait()
        # Stopped (the Mindform went to another body, or the module restarts): the faces hear that the Mindform is
        # at no place, and fade out instead of showing it offline.
        watching.cancel()
        log.info("stopping: the faces hear that the Mindform has left")
        self.here = self.elsewhere = None
        self.arrange()
        await asyncio.sleep(0.1)
        # Each face answers the close once it has read what came before it: a face a quarter of a second away still
        # hears the last word (the kernel gives a module 5 seconds to end).
        closing = [asyncio.ensure_future(conn.ws.close(1001, "the module stops")) for conn in self.place_of if not conn.closed]
        if closing:
            await asyncio.wait(closing, timeout=3)
        logging.shutdown()
        os._exit(0)  # not through asyncio.run's end: it would wait for every open connection's closing handshake


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("pet")  # its logs go to the owner's telemetry too, when the kernel has it on
    asyncio.run(Pet(args.port, args.data, json.loads(args.config)).run())
