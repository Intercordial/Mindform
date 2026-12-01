#!/usr/bin/env python3
"""The pet module: the Mindform on the owner's desktop. One process, two Patchbay nodes, both named `pet`.

Toward the Mindform, on 127.0.0.1:<port>:

    in  state     application/json   the Mindform's state (its output of the same name)
    in  say       text/plain         what the Mindform says
    in  express   text/plain         the name of an expression of the skin, or `none`
    out text      text/plain         what the owner typed to the pet
    out touch     application/json   the owner touched the pet: {"kind": "pet", "seconds": 2.4}
    out faces     application/json   retained: the faces connected now: {"count": 1, "faces": ["pet-face"]}
    out error     application/json   a request that could not be carried out: {"error", "request"}

Toward the faces, the programs that draw the pet, on `face_listen`, for a handshake that carries the key:

    out state     application/json   retained: the Mindform's state with its "name"; {"status": "offline", "name"}
                                     while the Mindform's node is not connected
    out say       text/plain         what the Mindform says
    out express   text/plain         a name the skin has, or `none`
    out skin      application/json   retained: {"hash", "manifest", "files"}, the skin folder whole
    in  text      text/plain         passed on to the Mindform
    in  touch     application/json   passed on to the Mindform

The key comes from the environment variable PET_KEY; without it the module does not listen for faces. The skin is
a folder of the body, described in README.md; the module reads it again whenever its files change.
"""

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import math
import os
import struct
import time
import tomllib
import urllib.parse
from pathlib import Path, PurePosixPath

import otlp
from patchbay import Node, Port, jsonsig, text

log = logging.getLogger("pet")

SKIN_LIMIT = 8 * 1024 * 1024  # the data of a `skin` signal, as JSON
TEXT_LIMIT = 4000  # characters of one `text`
PNG = b"\x89PNG\r\n\x1a\n"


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
    for key, count in (("touch", 4), ("bubble", 2)):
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


# --------------------------------------------------------------------------------------------------- the module


class Pet:
    def __init__(self, port, data, config):
        self.port, self.config = port, config
        self.home = Path(os.environ.get("MINDFORM_HOME") or os.getcwd())  # the body
        self.folder = self.home / config.get("skin", "modules/pet/skin")
        self.key = os.environ.get("PET_KEY", "")
        self.name = self.configured_name()  # the Mindform's node ID, as far as it is known
        self.source = None  # the connection the Mindform's state comes from
        self.skin = None  # the last good skin: the data of the `skin` signal
        self.seen = self.tried = None  # what the folder looked like: at the last look, and when it was last read
        self.fault, self.untold = None, False  # what is wrong with the folder, and whether the Mindform has to hear it
        self.told, self.settling = [], None  # the faces the Mindform was last told of, and the wait before telling it again
        self.mind = Node(
            config.get("id", "pet"),
            inputs=[
                Port("state", ["application/json"], doc="the mind's state (its output of the same name)"),
                Port("say", ["text/plain"], doc="what the mind says (its output of the same name): shown in a speech "
                     "bubble on the owner's desktop, for whoever is there to read. Speak, in your own voice, in the "
                     "owner's language; a sentence or two, a short report or reminder. Not your working notes; "
                     "details go by mail or chat. Longer text is cut"),
                Port("express", ["text/plain"], doc=express_doc(None)),
            ],
            outputs=[
                Port("text", ["text/plain"], doc="what the owner typed to the pet"),
                Port("touch", ["application/json"], doc='the owner touched the pet: {"kind": "pet", "seconds": 2.4}'),
                Port("faces", ["application/json"], retain=True, doc='the faces (the programs showing the pet) connected now: {"count": 1, "faces": ["pet-face"]}'),
                Port("error", ["application/json"], doc="an expression the skin does not have; a skin that cannot be read"),
            ],
        )
        self.mind.on_hello = lambda conn: conn.patch_same_name()
        self.mind.on_signal, self.mind.on_close = self.from_mind, self.mind_gone
        self.faces = Node(
            config.get("id", "pet"),
            inputs=[
                Port("text", ["text/plain"], doc="what the owner typed"),
                Port("touch", ["application/json"], doc='a gesture: {"kind": "pet", "seconds": 2.4}'),
            ],
            outputs=[
                Port("state", ["application/json"], retain=True, doc='the mind\'s state with its "name"; {"status": "offline", "name"} without the mind'),
                Port("say", ["text/plain"], doc="what the mind says"),
                Port("express", ["text/plain"], doc="the expression to show, or `none`"),
                Port("skin", ["application/json"], retain=True, doc='{"hash", "manifest", "files"}'),
            ],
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

    # -- toward the faces

    def from_mind(self, conn, input_id, signal, meta):
        data = signal.data
        if input_id == "state":
            if isinstance(data, dict) and isinstance(data.get("status"), str):
                self.source, self.name = conn, conn.peer_id
                self.faces.send("state", jsonsig({**data, "name": self.name}, time=signal.time, flush=True))
        elif input_id == "say":
            if isinstance(data, str) and data.strip():
                data, limit = data.strip(), int(self.config.get("say_limit", 280))
                if limit and len(data) > limit:
                    data = data[: limit - 1].rstrip() + "…"
                self.faces.send("say", text(data, time=signal.time))
        elif input_id == "express":
            name = data.strip() if isinstance(data, str) else None
            if name == "none" or (name and name in expressions(self.skin)):
                self.faces.send("express", text(name, time=signal.time))
            else:
                has = ", ".join(expressions(self.skin))
                self.error(
                    f"the skin has no expression {name!r}; " + (f"it has: {has}" if has else "it has no expressions"),
                    data if isinstance(data, str) else {"type": signal.type},
                )

    def mind_gone(self, conn):
        if conn is self.source:
            self.source = None
            self.offline()

    def offline(self):
        self.faces.send("state", jsonsig({"status": "offline", "name": self.name}, time=time.time(), flush=True))

    def admit(self, path):
        """Does a handshake carry the key? `path` is the path and query of its request."""
        given = [part[4:] for part in urllib.parse.urlsplit(path).query.split("&") if part.startswith("key=")]
        if len(given) != 1:
            return False
        key = self.key.encode()
        plain = hmac.compare_digest(urllib.parse.unquote(given[0]).encode(), key)
        form = hmac.compare_digest(urllib.parse.unquote_plus(given[0]).encode(), key)  # a `+` that stands for a space
        return plain or form

    def face_hello(self, conn):
        if not conn.subscribed:
            log.info("the face %s is connected; %d connected", conn.peer_id, len(self.faces.conns))
        conn.patch_same_name()
        self.faces_changed()

    def face_gone(self, conn):
        log.info("the face %s has gone; %d connected", conn.peer_id, len(self.faces.conns))
        self.faces_changed()

    # -- toward the Mindform

    def faces_changed(self):
        """A face came or went. The Mindform hears of it once the faces have stayed the same for a moment: a face
        that reconnects at once has not gone."""
        if self.settling:
            self.settling.cancel()
        self.settling = asyncio.get_running_loop().call_later(self.config.get("settle_seconds", 2), self.tell_faces)

    def tell_faces(self):
        self.settling = None
        present = sorted(conn.peer_id for conn in self.faces.conns if conn.peer_id)
        if present != self.told:
            self.told = present
            self.mind.send("faces", jsonsig({"count": len(present), "faces": present}, time=time.time(), flush=True))

    def from_face(self, conn, input_id, signal, meta):
        """Pass on what a face sends. It wakes the Mindform, so only what is well-formed goes on."""
        data = signal.data
        if input_id == "text" and isinstance(data, str) and data.strip():
            data = data.strip()
            if len(data) > TEXT_LIMIT:
                data = data[:TEXT_LIMIT] + f"\n… (cut; the whole text has {len(data)} characters)"
            passed = text(data, time=time.time())
        elif input_id == "touch" and isinstance(data, dict):
            kind, seconds = data.get("kind"), data.get("seconds")
            if not (isinstance(kind, str) and 0 < len(kind) <= 32 and number(seconds) and seconds >= 0):
                return log.warning("a malformed touch from the face %s is dropped", conn.peer_id)
            passed = jsonsig({"kind": kind, "seconds": seconds}, time=time.time())
        else:
            return log.warning("a malformed %s from the face %s is dropped", input_id, conn.peer_id)
        if not self.mind.send(input_id, passed):
            log.warning("the Mindform is not connected: a %s from the face %s is lost", input_id, conn.peer_id)

    def error(self, message, request):
        log.warning("%s", message)
        return self.mind.send("error", jsonsig({"error": message, "request": request}, time=time.time()))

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
        port = Port("express", ["text/plain"], doc=express_doc(skin))
        if port.doc != self.mind.inputs["express"].doc:  # the Mindform sees in `pb ports` what it can express
            self.mind.inputs["express"] = port
            for conn in self.mind.conns:
                conn.describe(inputs=list(self.mind.inputs.values()))

    def tell(self):
        """Tell the Mindform what is wrong with the skin, as soon as it listens."""
        if self.untold:
            kept = "the pet keeps the skin it had" if self.skin else "the pet has no skin"
            request = {"skin": self.config.get("skin", "modules/pet/skin")}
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
            await asyncio.sleep(interval)

    async def run(self):
        self.offline()
        await self.mind.listen("127.0.0.1", self.port)
        if self.key:
            host, _, port = self.config.get("face_listen", "0.0.0.0:8716").rpartition(":")
            await self.faces.listen(host.strip("[]") or "0.0.0.0", int(port), origins=None, admit=self.admit)
            log.info("listening for faces on %s:%s", host, port)
        else:
            log.warning("the secret PET_KEY is not set: not listening for faces")
        await self.watch()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--config", default="{}")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    otlp.attach("pet")  # its logs go to the owner's telemetry too, when the kernel has it on
    asyncio.run(Pet(args.port, args.data, json.loads(args.config)).run())
