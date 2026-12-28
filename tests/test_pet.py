"""The pet module: its side toward the Mindform, its side toward the faces, and the skin between them."""

import asyncio
import base64
import json
import os
import struct
import tempfile
import time
import unittest
import urllib.parse
import zlib
from pathlib import Path

import websockets

from test_modules import ModuleCase, load, settings

import invites
import nostr
from patchbay import Node, Port, jsonsig, text

MIND = nostr.generate_key()  # the Mindform's key: the gate signs invitations with it; the pet has its public half alone
KEY = "s3cret+key/=="  # with characters that a URL encodes


def png(width, height, colour=(200, 80, 120, 255), padding=0):
    """A PNG of one colour, written by hand. `padding` appends that many bytes after the image."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + bytes(colour) * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"") + os.urandom(padding)


def manifest():
    return {
        "format": 1,
        "name": "测试",
        "cell": [4, 3],
        "scale": 4,
        "touch": [1, 0, 2, 2],
        "states": {"idle": {"file": "idle.png", "frames": 2, "fps": 6}, "awake": {"file": "awake.png"}},
        "expressions": {
            "happy": {"file": "happy.png", "frames": 3, "seconds": 2, "doc": "开心"},
            "shy": {"file": "awake.png"},
        },
        "reactions": {"petted@dreaming": {"file": "sub/petted.png", "frames": 2, "durations": [80, 120], "loop": False}},
    }


def write_skin(folder, spec=None, **files):
    """Write a skin folder: `skin.json` and the images of the fixture; `files` adds or replaces files."""
    folder = Path(folder)
    (folder / "sub").mkdir(parents=True, exist_ok=True)
    images = {"idle.png": png(8, 3), "awake.png": png(4, 3), "happy.png": png(12, 3), "sub/petted.png": png(8, 3), **files}
    for name, blob in images.items():
        (folder / name).write_bytes(blob)
    (folder / "skin.json").write_text(json.dumps(manifest() if spec is None else spec, ensure_ascii=False, indent=2))


FACE_INPUTS = ("state", "say", "express", "skin", "letters", "presence")
ABLE_INPUTS = ("move", "look", "see")  # what a face that can walk and look (the Mac app) takes besides
AWAY = ["presence", "skin"]  # what a face where the Mindform is not holds: where it is, and its look
OFFERED_AWAY = ["digest", "presence", "skin"]  # and is offered: the fingerprints of the look and the letters besides
FACE_OUTPUTS = ("text", "touch", "read", "call", "send_off", "where", "sight")
MOBILE_INPUTS = ("digest", "said", "see", "locate", "tap")  # what a phone's app takes besides (no move, no look)
MOBILE_OUTPUTS = ("show", "location")
DESK_OUTPUTS = ("heard", "company")  # what a face with several guests (the Mac app) gives besides


def face_inputs(able=False, mobile=False):
    return tuple(dict.fromkeys(FACE_INPUTS + (ABLE_INPUTS if able else ()) + (MOBILE_INPUTS if mobile else ())))


def face_node(name="face", place=None, able=False, mobile=False, carried=False, expires=None, desk=False):
    """A face: a node with the ports README.md gives it, at `place` (none said: its node ID is its place); `able`:
    one that can also walk and take pictures (move, look, see); `mobile`: a phone's app (digest, said, see, locate,
    tap; show, location), `carried` in his pocket when it is not open; `desk`: a desktop with several guests (heard,
    company). What it receives is in `node.got`, as (input, data)."""
    hello = {"x-place": place} if place is not None else {}
    if carried:
        hello["x-carried"] = True
    if expires is not None:
        hello["x-expires"] = expires
    node = Node(
        name,
        inputs=[Port(port, ["text/plain" if port in ("say", "express") else "application/json"]) for port in face_inputs(able, mobile)],
        outputs=[Port(port, ["text/plain" if port == "text" else "application/json"]) for port in FACE_OUTPUTS + (MOBILE_OUTPUTS if mobile else ()) + (DESK_OUTPUTS if desk else ())],
        hello_extra=hello or None,
    )
    node.got = []
    node.on_hello = lambda conn: conn.patch_same_name()
    node.on_signal = lambda conn, input_id, signal, meta: node.got.append((input_id, signal.data))
    node.seen = lambda input_id: [data for name, data in node.got if name == input_id]
    return node


def offered(node):
    """The outputs of the module a face is offered now."""
    conn = next(iter(node.conns), None)
    return sorted(conn.peer_outputs) if conn else []


def held(node):
    """The outputs of the module a face holds an accepted subscription to."""
    conn = next(iter(node.conns), None)
    return sorted(output for output, _, accepted in conn.subscribed.values() if accepted) if conn else []

class Skin(unittest.TestCase):
    """Reading and checking a skin folder, without the module's process."""

    def setUp(self):
        self.pet = load("pet")
        self.home = Path(tempfile.mkdtemp(prefix="mindform-skin-"))
        self.folder = self.home / "skin"
        write_skin(self.folder)

    def refused(self, pattern, change=None, **files):
        spec = manifest()
        if change:
            change(spec)
        write_skin(self.folder, spec, **files)
        with self.assertRaisesRegex(self.pet.SkinError, pattern):
            self.pet.read_skin(self.folder)

    def test_the_signal_holds_the_manifest_and_every_file_it_names(self):
        (self.folder / "notes.txt").write_text("not named by the manifest")
        skin = self.pet.read_skin(self.folder)
        self.assertEqual(skin["manifest"], manifest())
        self.assertEqual(sorted(skin["files"]), ["awake.png", "happy.png", "idle.png", "sub/petted.png"])
        self.assertEqual(base64.b64decode(skin["files"]["idle.png"]), (self.folder / "idle.png").read_bytes())
        self.assertRegex(skin["hash"], r"^[0-9a-f]{64}$")

    def test_the_hash_follows_the_content(self):
        first = self.pet.read_skin(self.folder)["hash"]
        (self.folder / "skin.json").write_text(json.dumps(manifest(), ensure_ascii=True, sort_keys=True))  # the same, written differently
        self.assertEqual(self.pet.read_skin(self.folder)["hash"], first)
        (self.folder / "idle.png").write_bytes(png(8, 3, colour=(0, 0, 0, 255)))
        second = self.pet.read_skin(self.folder)["hash"]
        self.assertNotEqual(second, first)
        spec = manifest()
        spec["states"]["idle"]["fps"] = 7
        write_skin(self.folder, spec, **{"idle.png": png(8, 3, colour=(0, 0, 0, 255))})
        self.assertNotIn(self.pet.read_skin(self.folder)["hash"], (first, second))

    def test_the_states_of_presence_and_the_note_are_optional(self):
        spec = manifest()
        spec["note"] = [2, 1]
        spec["states"].update(away={"file": "awake.png"}, arrive={"file": "idle.png", "frames": 2, "loop": False}, leave={"file": "idle.png", "frames": 2, "loop": False})
        write_skin(self.folder, spec)
        self.assertEqual(sorted(self.pet.read_skin(self.folder)["manifest"]["states"]), ["arrive", "awake", "away", "idle", "leave"])

    def test_the_manifest_is_checked(self):
        self.refused("format", lambda spec: spec.update(format=2))
        self.refused("format", lambda spec: spec.pop("format"))
        self.refused("cell", lambda spec: spec.update(cell=[4]))
        self.refused("scale", lambda spec: spec.update(scale=1.5))
        self.refused("touch", lambda spec: spec.update(touch=[1, 2, 3]))
        self.refused("note", lambda spec: spec.update(note=[1, "top"]))
        self.refused("idle", lambda spec: spec["states"].pop("idle"))
        self.refused("states", lambda spec: spec.update(states=[]))
        self.refused("frames", lambda spec: spec["states"]["idle"].update(frames=0))
        self.refused("durations", lambda spec: spec["reactions"]["petted@dreaming"].update(durations=[80]))
        self.refused("file", lambda spec: spec["expressions"].update(sad={"frames": 2}))
        self.refused("name of an expression", lambda spec: spec["expressions"].update(none={"file": "awake.png"}))
        (self.folder / "skin.json").write_text("{ not json")
        with self.assertRaisesRegex(self.pet.SkinError, "skin.json cannot be read"):
            self.pet.read_skin(self.folder)
        with self.assertRaisesRegex(self.pet.SkinError, "skin.json cannot be read"):
            self.pet.read_skin(self.home / "nowhere")

    def test_the_images_are_checked(self):
        (self.folder / "happy.png").unlink()
        with self.assertRaisesRegex(self.pet.SkinError, "happy.png' cannot be read"):
            self.pet.read_skin(self.folder)
        self.refused("not a PNG", **{"awake.png": b"GIF89a" + bytes(40)})
        self.refused("idle.png' is 12x3 pixels; 2 frames of 4x3 make 8x3", **{"idle.png": png(12, 3)})
        self.refused("awake.png' is 4x4 pixels", **{"awake.png": png(4, 4)})

    def test_a_file_outside_the_folder_is_refused(self):
        (self.home / "secret.png").write_bytes(png(4, 3))
        self.refused("not inside the skin folder", lambda spec: spec["states"]["awake"].update(file="../secret.png"))
        self.refused("not inside the skin folder", lambda spec: spec["states"]["awake"].update(file="sub/../../secret.png"))
        self.refused("not inside the skin folder", lambda spec: spec["states"]["awake"].update(file=str(self.home / "secret.png")))
        (self.folder / "link.png").symlink_to(self.home / "secret.png")
        self.refused("not inside the skin folder", lambda spec: spec["states"]["awake"].update(file="link.png"))
        self.refused("cannot be read", lambda spec: spec["states"]["awake"].update(file="a\0b.png"))

    def test_a_skin_over_the_limit_is_refused(self):
        write_skin(self.folder, **{"idle.png": png(8, 3, padding=5 * 1024 * 1024)})
        self.assertLess(len(json.dumps(self.pet.read_skin(self.folder))), self.pet.SKIN_LIMIT)
        self.refused("8 MiB", **{"idle.png": png(8, 3, padding=7 * 1024 * 1024)})  # 7 MiB are more than 8 MiB in base64

    def test_the_documentation_of_express_lists_the_expressions(self):
        doc = self.pet.express_doc(self.pet.read_skin(self.folder))
        self.assertIn("happy (开心), shy;", doc)
        self.assertIn("`none`", doc)
        self.assertIn("has none", self.pet.express_doc(None))

    def test_offline_carries_the_configured_name(self):
        (self.home / "mindform.toml").write_text('[mind]\nname = "Aki"\n')
        os.environ["MINDFORM_HOME"] = str(self.home)
        self.addCleanup(os.environ.pop, "MINDFORM_HOME")

        async def state():
            pet = self.pet.Pet(0, str(self.home), {})
            pet.offline()
            return pet.faces.retained["state"].data

        self.assertEqual(asyncio.run(state()), {"status": "offline", "name": "Aki"})
        (self.home / "mindform.toml").unlink()
        self.assertEqual(asyncio.run(state()), {"status": "offline", "name": ""})


    def test_the_page_is_served_from_its_folder_and_nothing_else(self):
        web = self.home / "web"
        (web / "sub").mkdir(parents=True)
        (web / "index.html").write_text("<!doctype html>")
        (web / "main.js").write_text("export {};")
        (web / "sub" / "a.css").write_text("p {}")
        (web / "notes.txt").write_text("not a type of the page")
        (web / ".hidden.js").write_text("hidden")
        (self.home / "secret.js").write_text("outside")
        (web / "link.js").symlink_to(self.home / "secret.js")
        status, headers, body = self.pet.page("/?key=abc&place=phone", web)
        self.assertEqual((status, body, dict(headers)["Content-Type"]), (200, b"<!doctype html>", "text/html; charset=utf-8"))
        self.assertIn("default-src 'self'", dict(headers)["Content-Security-Policy"])
        self.assertEqual(self.pet.page("/main.js", web)[2], b"export {};")
        self.assertEqual(self.pet.page("/sub/a.css", web)[0], 200)
        for path in ("/notes.txt", "/.hidden.js", "/../secret.js", "/sub/../../secret.js", "/%2e%2e/secret.js", "/link.js", "/nothing.js", "/sub", "/a%00.js"):
            self.assertEqual(self.pet.page(path, web)[0], 404, path)
        self.assertTrue((self.pet.WEB / "index.html").is_file())  # the module carries the page of a face

    def test_letters_from_the_kernel_are_checked(self):
        good = {"id": "a", "title": "信", "body": "正文", "time": 1.5, "read": None, "extra": "dropped"}
        bad = [{**good, "id": "b c"}, {**good, "title": 5}, {**good, "time": "now"}, {**good, "read": "yes"}, {**good, "body": None}, "letter", None]
        shown = self.pet.shown_letters({"letters": [good, *bad, {**good, "id": "b", "read": 2}]})
        self.assertEqual(shown, [{"id": "a", "title": "信", "body": "正文", "time": 1.5, "read": None}, {"id": "b", "title": "信", "body": "正文", "time": 1.5, "read": 2}])
        for data in ([good], {"letters": "none"}, None, "letters"):
            self.assertIsNone(self.pet.shown_letters(data))

    def test_reading_time_follows_the_face(self):
        self.assertEqual(self.pet.reading_time("嗯"), 3.5)
        self.assertAlmostEqual(self.pet.reading_time("长" * 100), 14.5)
        self.assertEqual(self.pet.reading_time("长" * 1000), 40.0)



class PetCase(ModuleCase):
    """The module with a skin of its own in a body of its own. `self.peer` stands for the Mindform's node."""

    module = "pet"
    key = KEY

    async def start_module(self):
        if not hasattr(self, "home"):
            self.home = Path(tempfile.mkdtemp(prefix="mindform-pet-"))
            self.folder = self.home / "look"
            write_skin(self.folder)
        self.face_port = self.port + 1000
        self.config = {"face_listen": f"127.0.0.1:{self.face_port}", "skin": "look", "poll_seconds": 0.1, "settle_seconds": 0.2, **self.config}
        self.secrets = {**self.secrets, "PET_KEY": self.key, "MINDFORM_HOME": str(self.home)}
        await super().start_module()

    def url(self, key=KEY):
        return f"ws://127.0.0.1:{self.face_port}/?key={urllib.parse.quote(key, safe='')}"

    async def asyncSetUp(self):
        self.open_faces = []
        await super().asyncSetUp()

    async def asyncTearDown(self):
        # The faces hang up while the module still runs: a face's connection that is closing when its node is
        # closed swallows the cancellation (websockets' close), and its node would keep redialling.
        for node in self.open_faces:
            await node.close()
        await super().asyncTearDown()

    async def face(self, url=None, name="face", place=None, here=True, able=False, mobile=False, carried=False, expires=None, desk=False):
        """Connect a face, and wait until it is patched in both directions: where the Mindform is, it holds a
        subscription to every output of the module; elsewhere, to `presence` and `skin` (and `digest`) alone."""
        node = face_node(name, place, able, mobile, carried, expires, desk)
        node.dial(url or self.url())
        self.open_faces.append(node)

        def patched():
            conn = next(iter(node.conns), None)
            if conn is None or not all(conn.subscribers(port) for port in ("text", "touch", "read", "call")):
                return False
            away = sorted(AWAY + (["digest"] if mobile else []))
            return bool(node.seen("presence")) and held(node) == (sorted(face_inputs(able, mobile)) if here else away)

        await self.until(patched)
        return node

    @staticmethod
    def seen(node, input_id):
        return node.seen(input_id)

    def state(self, status, **more):
        self.peer.send("state", jsonsig({"status": status, "since": 1.5, "heard": 0, "pending": 0, **more}))

class Pet(PetCase):
    pet = load("pet")  # for where its page is

    async def refused(self, url):
        with self.assertRaises(websockets.exceptions.InvalidHandshake) as caught:
            async with websockets.connect(url, subprotocols=["patchbay.v1"]):
                pass
        refusal = caught.exception  # websockets before 14 gives the status; later versions give the response
        return refusal.status_code if hasattr(refusal, "status_code") else refusal.response.status_code

    @settings(config={"fail_limit": 0})  # many wrong keys from one address: here nobody waits for them (see Door)
    async def test_the_handshake_needs_the_key(self):
        base = f"ws://127.0.0.1:{self.face_port}"
        for url in (base, f"{base}/", f"{base}/?key=", f"{base}/?key=wrong", f"{base}/?other={KEY}", self.url(KEY[:-1]), self.url(KEY + "x"), self.url() + "&key=wrong"):
            self.assertEqual(await self.refused(url), 401, url)
        for url in (self.url(), f"{base}/?key={KEY}", f"{base}/any/path?a=b&key={urllib.parse.quote_plus(KEY)}"):  # encoded, raw, as a form
            async with websockets.connect(url, subprotocols=["patchbay.v1"], origin="tauri://localhost") as ws:  # any Origin, with the key
                hello = json.loads(await ws.recv())
                self.assertEqual((hello["op"], hello["id"]), ("hello", "pet"))
        self.assertIsNone(self.proc.poll())

    async def test_the_page_of_a_face_is_served_on_the_same_address(self):
        import urllib.request

        def get(path):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.face_port}{path}", timeout=5) as answer:
                    return answer.status, answer.headers, answer.read()
            except urllib.error.HTTPError as error:
                return error.code, error.headers, error.read()

        status, headers, body = await asyncio.to_thread(get, "/?place=phone")  # no key needed for the page itself
        self.assertEqual(status, 200)
        self.assertEqual(body, (self.pet.WEB / "index.html").read_bytes())
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("connect-src 'self' ws: wss:", headers["Content-Security-Policy"])
        self.assertEqual((await asyncio.to_thread(get, "/main.js"))[0], 200)
        self.assertEqual((await asyncio.to_thread(get, "/../node.py"))[0], 404)
        self.assertEqual((await asyncio.to_thread(get, "/node.py"))[0], 404)
        face = await self.face(place="phone")  # a face connects as ever, with the key
        self.assertEqual(face.seen("presence")[-1]["here"], "phone")

    async def test_each_side_has_only_its_own_ports(self):
        face = await self.face(place="mac")
        toward_face = next(iter(face.conns))
        self.assertEqual(toward_face.peer_id, "pet")
        self.assertEqual(
            (sorted(toward_face.peer_inputs), sorted(toward_face.peer_outputs)),
            (sorted(FACE_OUTPUTS + MOBILE_OUTPUTS + DESK_OUTPUTS), sorted(set(FACE_INPUTS + ABLE_INPUTS + MOBILE_INPUTS))),
        )
        self.assertEqual({name for name, port in toward_face.peer_outputs.items() if port.retain}, {"digest", "letters", "presence", "said", "skin", "state"})
        elsewhere = await self.face(place="phone", here=False)  # the Mindform is at mac: the phone is offered presence and the look
        self.assertEqual(offered(elsewhere), OFFERED_AWAY)
        toward_mind = next(iter(self.peer.conns))
        self.assertEqual(toward_mind.peer_id, "pet")
        self.assertEqual(
            (sorted(toward_mind.peer_inputs), sorted(toward_mind.peer_outputs)),
            (["embodied", "express", "go", "guests", "invite", "letters", "locate", "look", "move", "say", "see", "state", "tap", "tell"],
             ["call", "company", "error", "guests", "heard", "joined", "location", "places", "read", "sent_off", "sight", "text", "touch", "where"]),
        )
        self.assertEqual(toward_mind.peer_outputs["text"].types, ["text/plain", "application/json"])  # the owner's words; a guest's, with who
        self.assertEqual({name for name, port in toward_mind.peer_outputs.items() if port.retain}, {"company", "places", "where"})

    async def test_a_face_receives_the_retained_skin_and_state(self):
        early = await self.face()
        await self.until(lambda: self.seen(early, "skin") and self.seen(early, "state"))
        self.assertEqual(self.seen(early, "state"), [{"status": "offline", "name": ""}])  # the Mindform has reported no state yet
        skin = self.seen(early, "skin")[0]
        self.assertEqual(sorted(skin), ["files", "hash", "manifest"])
        self.assertEqual(skin["manifest"], manifest())
        self.assertEqual(base64.b64decode(skin["files"]["sub/petted.png"]), (self.folder / "sub" / "petted.png").read_bytes())
        self.state("awake")
        await self.until(lambda: len(self.seen(early, "state")) == 2)
        self.assertEqual(self.seen(early, "state")[1], {"status": "awake", "since": 1.5, "heard": 0, "pending": 0, "name": "tester"})
        late = await self.face()
        await self.until(lambda: self.seen(late, "skin") and self.seen(late, "state"))
        self.assertEqual(self.seen(late, "state"), [{"status": "awake", "since": 1.5, "heard": 0, "pending": 0, "name": "tester"}])
        self.assertEqual(self.seen(late, "skin")[0]["hash"], skin["hash"])

    async def test_offline_when_the_mindform_disconnects(self):
        face = await self.face()
        self.state("dreaming")
        await self.until(lambda: self.seen(face, "state")[-1]["status"] == "dreaming")
        await self.peer.close()
        await self.until(lambda: self.seen(face, "state")[-1] == {"status": "offline", "name": "tester"})  # the name it last had
        late = await self.face()
        await self.until(lambda: self.seen(late, "state"))
        self.assertEqual(self.seen(late, "state"), [{"status": "offline", "name": "tester"}])
        self.peer.dial(f"ws://127.0.0.1:{self.port}")
        await self.until(self.patched)
        self.state("idle")
        await self.until(lambda: self.seen(face, "state")[-1]["status"] == "idle")
        self.assertEqual([state["status"] for state in self.seen(face, "state")], ["offline", "dreaming", "offline", "idle"])

    async def test_a_mind_that_cannot_think_is_shown_so(self):
        face = await self.face()
        trouble = {"kind": "network", "since": "2026-12-03T09:00:00+08:00", "failures": 3, "error": "Connection error."}
        self.state("unwell", trouble=trouble)
        await self.until(lambda: self.seen(face, "state") and self.seen(face, "state")[-1]["status"] == "unwell")
        self.assertEqual(self.seen(face, "state")[-1]["trouble"], trouble)  # the faces say why
        self.state("idle")
        await self.until(lambda: self.seen(face, "state")[-1]["status"] == "idle")
        self.assertNotIn("trouble", self.seen(face, "state")[-1])

    async def test_say_and_expressions_reach_every_face(self):
        one, two = await self.face(), await self.face()
        self.peer.send("say", text("你好"))
        self.peer.send("say", text("  "))
        self.peer.send("say", text("长" * 300))  # longer than say_limit (280): cut
        for name in ("happy", "angry", " shy\n", "", "none"):
            self.peer.send("express", text(name))
        self.peer.send("state", jsonsig({"status": 5}))  # not a state
        self.peer.send("state", jsonsig("idle"))
        await self.until(lambda: all(len(self.seen(face, "say")) == 2 and len(self.seen(face, "express")) == 3 for face in (one, two)))
        await self.until(lambda: len(self.of("error")) == 2)
        await asyncio.sleep(0.2)
        for face in (one, two):
            self.assertEqual(self.seen(face, "say"), ["你好", "长" * 279 + "…"])
            self.assertEqual(self.seen(face, "express"), ["happy", "shy", "none"])  # an expression the skin lacks reaches no face
            self.assertEqual(len(self.seen(face, "state")), 1)
        angry, empty = self.of("error")
        self.assertEqual(angry["request"], "angry")
        self.assertEqual(angry["error"], "the skin has no expression 'angry'; it has: happy, shy")
        self.assertEqual(empty["request"], "")

    async def test_text_and_touch_reach_the_mindform(self):
        face = await self.face()
        face.send("text", text("  在吗？\n"))
        face.send("touch", jsonsig({"kind": "pet", "seconds": 2.4, "x": 12, "note": "extra keys are dropped"}))
        await self.until(lambda: self.of("text") and self.of("touch"))
        self.assertEqual((self.of("text"), self.of("touch")), (["在吗？"], [{"kind": "pet", "seconds": 2.4}]))
        self.assertTrue(all(signal.time for _, signal in self.got))
        face.send("text", text("长" * 5000))
        await self.until(lambda: len(self.of("text")) == 2)
        self.assertEqual(self.of("text")[1], "长" * 4000 + "\n… (cut; the whole text has 5000 characters)")

    async def test_malformed_signals_of_a_face_do_not_reach_the_mindform(self):
        face = await self.face()
        for bad in (text(""), text(" \n\t"), jsonsig({"text": "not a string"}), jsonsig(5)):
            face.send("text", bad)
        bad_touches = ({"kind": "pet"}, {"seconds": 1}, {"kind": "pet", "seconds": "long"}, {"kind": "pet", "seconds": True}, {"kind": "pet", "seconds": -1},
                       {"kind": "", "seconds": 1}, {"kind": "p" * 33, "seconds": 1}, {"kind": 7, "seconds": 1}, "pet", ["pet", 1], None)  # fmt: skip
        for bad in bad_touches:
            face.send("touch", jsonsig(bad))
        face.send("touch", text("pet"))
        face.send("text", text("最后一句"))  # the signals of one subscription arrive in order: everything before these two was seen
        face.send("touch", jsonsig({"kind": "poke", "seconds": 0}))
        await self.until(lambda: self.of("text") and self.of("touch"))
        await asyncio.sleep(0.2)
        self.assertEqual((self.of("text"), self.of("touch")), (["最后一句"], [{"kind": "poke", "seconds": 0}]))
        self.assertEqual(self.of("error"), [])
        self.assertIsNone(self.proc.poll())

    async def test_a_change_of_the_skin_reaches_the_faces_and_the_documentation(self):
        face = await self.face()
        await self.until(lambda: self.seen(face, "skin"))
        express = lambda: next(iter(self.peer.conns)).peer_inputs["express"].doc  # noqa: E731  what `pb ports` shows
        await self.until(lambda: "happy (开心), shy;" in express())
        self.peer.send("express", text("wink"))
        await self.until(lambda: self.of("error"))
        spec = manifest()
        spec["expressions"]["wink"] = {"file": "wink.png", "doc": "眨眼"}
        write_skin(self.folder, spec, **{"wink.png": png(4, 3, colour=(1, 2, 3, 255))})
        await self.until(lambda: len(self.seen(face, "skin")) == 2)
        old, new = self.seen(face, "skin")
        self.assertNotEqual(new["hash"], old["hash"])
        self.assertEqual(new["manifest"], spec)
        self.assertEqual(sorted(new["files"]), ["awake.png", "happy.png", "idle.png", "sub/petted.png", "wink.png"])
        await self.until(lambda: "happy (开心), shy, wink (眨眼);" in express())
        await self.until(self.patched)  # the new description ended no subscription
        self.peer.send("express", text("wink"))
        await self.until(lambda: self.seen(face, "express") == ["wink"])
        (self.folder / "idle.png").write_bytes(png(8, 3, colour=(9, 9, 9, 255)))  # an image alone
        await self.until(lambda: len(self.seen(face, "skin")) == 3)
        self.assertNotIn(self.seen(face, "skin")[2]["hash"], (old["hash"], new["hash"]))
        late = await self.face()
        await self.until(lambda: self.seen(late, "skin"))
        self.assertEqual([skin["hash"] for skin in self.seen(late, "skin")], [self.seen(face, "skin")[2]["hash"]])  # only the latest is retained
        self.assertEqual(len(self.of("error")), 1)

    async def test_an_invalid_skin_keeps_the_last_good_one(self):
        face = await self.face()
        await self.until(lambda: self.seen(face, "skin"))
        good = self.seen(face, "skin")[0]["hash"]
        spec = manifest()
        del spec["states"]["idle"]
        write_skin(self.folder, spec)
        await self.until(lambda: len(self.of("error")) == 1)
        error = self.of("error")[0]
        self.assertEqual(error["request"], {"skin": "look"})
        self.assertRegex(error["error"], r'the pet keeps the skin it had.*"states" must have "idle"')
        (self.home / "secret.png").write_bytes(png(4, 3))
        spec = manifest()
        spec["states"]["awake"]["file"] = "../secret.png"  # out of the folder
        write_skin(self.folder, spec)
        await self.until(lambda: len(self.of("error")) == 2)
        self.assertIn("not inside the skin folder", self.of("error")[1]["error"])
        (self.folder / "notes.txt").write_text("the folder changes, the fault stays the same")
        await asyncio.sleep(0.5)
        self.assertEqual(len(self.of("error")), 2)  # the same fault is told once
        late = await self.face()
        await self.until(lambda: self.seen(late, "skin"))
        self.assertEqual([skin["hash"] for skin in self.seen(face, "skin") + self.seen(late, "skin")], [good, good])
        self.peer.send("express", text("happy"))  # the skin it had still counts
        await self.until(lambda: self.seen(face, "express") == ["happy"])
        write_skin(self.folder)  # put right again: the same skin, nothing to send
        self.peer.send("express", text("shy"))
        await self.until(lambda: self.seen(face, "express") == ["happy", "shy"])
        await asyncio.sleep(0.5)
        self.assertEqual((len(self.seen(face, "skin")), len(self.of("error"))), (1, 2))
        self.assertIsNone(self.proc.poll())

    async def test_a_skin_that_is_bad_from_the_start(self):
        await self.stop_module()
        (self.folder / "skin.json").write_text("{ not json")
        self.got.clear()
        await self.start_module()
        face = await self.face()
        await self.until(lambda: self.of("error") and self.seen(face, "state"))  # the fault waits for the Mindform to listen
        self.assertIn("the pet has no skin", self.of("error")[0]["error"])
        self.peer.send("express", text("happy"))
        await self.until(lambda: len(self.of("error")) == 2)
        self.assertIn("it has no expressions", self.of("error")[1]["error"])
        self.assertEqual(self.seen(face, "skin"), [])
        write_skin(self.folder)
        await self.until(lambda: self.seen(face, "skin"))
        self.assertEqual(self.seen(face, "skin")[0]["manifest"], manifest())
        self.assertEqual(len(self.of("error")), 2)


class Places(PetCase):
    """One place at a time: the faces say where they are; the Mindform is drawn and touched at one place only."""

    def places(self):
        return self.of("places")

    async def two_places(self):
        """A face at mac, where the Mindform is, and one at the phone; once the Mindform has heard of both."""
        desk = await self.face(name="pet-face", place="mac")
        phone = await self.face(name="pet-face", place="phone", here=False)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 2)
        return desk, phone

    async def test_the_first_place_to_come_is_where_the_mindform_is(self):
        await asyncio.sleep(0.5)
        self.assertEqual(self.places(), [])  # nothing to tell before the first face
        desk, phone = await self.two_places()
        self.assertEqual(desk.seen("presence")[-1], {"here": "mac", "name": ""})
        self.state("awake")
        await self.until(lambda: phone.seen("presence")[-1] == {"here": "mac", "name": "tester"})  # the Mindform's name
        report = self.places()[-1]
        self.assertEqual((report["here"], [p["place"] for p in report["places"]]), ("mac", ["mac", "phone"]))
        self.assertTrue(all(sorted(p) == ["place", "since"] and 0 < p["since"] <= time.time() for p in report["places"]))

        # only where the Mindform is: its state, its words and expressions, its look
        self.peer.send("say", text("你好"))
        self.peer.send("express", text("happy"))
        await self.until(lambda: desk.seen("say") == ["你好"] and desk.seen("express") == ["happy"] and desk.seen("state")[-1]["status"] == "awake")
        await asyncio.sleep(0.2)
        self.assertEqual({name for name, _ in phone.got}, {"presence", "skin"})  # the look, to draw the place it is not at
        self.assertEqual(offered(phone), OFFERED_AWAY)

        # and only there is it touched: elsewhere it is not there to be touched
        phone.send("text", text("从手机"))
        phone.send("touch", jsonsig({"kind": "pet", "seconds": 1}))
        desk.send("text", text("从桌面"))
        await self.until(lambda: self.of("text"))
        await asyncio.sleep(0.2)
        self.assertEqual((self.of("text"), self.of("touch")), (["从桌面"], []))

    async def test_a_face_without_a_place_is_at_its_node_id(self):
        face = await self.face(name="pet-face", place="not a name")
        await self.until(lambda: self.places())
        self.assertEqual(self.places()[-1]["here"], "pet-face")
        self.assertEqual(face.seen("presence")[-1]["here"], "pet-face")

    async def test_go_moves_the_mindform_and_what_it_was_showing(self):
        desk, phone = await self.two_places()
        letter = {"id": "l1", "title": "信", "body": "正文", "time": 1.5, "read": None}
        self.state("awake")
        self.peer.send("letters", jsonsig({"letters": [letter]}))
        self.peer.send("say", text("我在桌面上"))
        self.peer.send("express", text("happy"))
        await self.until(lambda: desk.seen("say") and desk.seen("express") and desk.seen("letters"))
        reports = len(self.places())

        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: len(self.places()) == reports + 1)
        self.assertEqual(self.places()[-1]["here"], "phone")  # at once: the kernel waits for it
        await self.until(lambda: held(phone) == sorted(FACE_INPUTS) and phone.seen("say") and phone.seen("express"))
        self.assertEqual(phone.seen("say"), ["我在桌面上"])  # still in a bubble: it goes along
        self.assertEqual(phone.seen("express"), ["happy"])  # still on the face: it goes along
        self.assertEqual(phone.seen("state")[-1]["status"], "awake")
        self.assertEqual(phone.seen("letters")[-1]["letters"], [letter])
        self.assertEqual(phone.seen("skin")[-1]["hash"], desk.seen("skin")[-1]["hash"])
        self.assertEqual(phone.seen("presence")[-1]["here"], "phone")
        await self.until(lambda: held(desk) == AWAY and desk.seen("presence")[-1]["here"] == "phone")
        self.assertEqual(offered(desk), OFFERED_AWAY)

        desk.send("text", text("桌面"))
        phone.send("text", text("手机"))
        await self.until(lambda: self.of("text"))
        await asyncio.sleep(0.2)
        self.assertEqual(self.of("text"), ["手机"])

        self.peer.send("go", jsonsig({"place": "phone"}))  # where it is already: told at once all the same
        await self.until(lambda: len(self.places()) == reports + 2)
        for bad in ({"place": "watch"}, {"place": "a b"}, {}, "phone"):
            self.peer.send("go", jsonsig(bad))
        await self.until(lambda: len(self.of("error")) == 4)
        self.assertEqual(self.of("error")[0], {"error": "there is no place 'watch' (the places: mac, phone)", "request": {"place": "watch"}, "places": ["mac", "phone"]})
        self.assertTrue(all("go" in error["error"] for error in self.of("error")[1:]))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.places()), reports + 2)

    async def test_the_places_settle_and_a_place_left_is_left_for_the_mindform_to_decide(self):
        desk = await self.face(place="mac")
        await self.until(lambda: self.places())
        self.assertEqual([p["place"] for p in self.places()[0]["places"]], ["mac"])
        phone = await self.face(place="phone", here=False)
        await self.until(lambda: len(self.places()) == 2)
        await desk.close()
        desk = await self.face(place="mac")  # a face that comes back at once has not gone
        await asyncio.sleep(0.6)
        self.assertEqual(len(self.places()), 2)

        await desk.close()  # no face at mac for settle_seconds: the Mindform is at no place, and stays so
        await self.until(lambda: len(self.places()) == 3)
        self.assertEqual(self.places()[2]["here"], None)
        self.assertEqual([p["place"] for p in self.places()[2]["places"]], ["phone"])
        await self.until(lambda: phone.seen("presence")[-1]["here"] is None)
        await asyncio.sleep(0.4)
        self.assertEqual(held(phone), AWAY)  # the phone was there already: it is not chosen

        laptop = await self.face(place="laptop")  # the first face to come where the Mindform is nowhere
        await self.until(lambda: len(self.places()) == 4)
        self.assertEqual(self.places()[3]["here"], "laptop")
        self.assertEqual(laptop.seen("presence")[-1]["here"], "laptop")
        self.assertEqual([(signal.flush, bool(signal.time)) for name, signal in self.got if name == "places"], [(True, True)] * 4)

        await self.peer.close()  # a Mindform that connects later hears how it is now
        self.got.clear()
        self.peer.dial(f"ws://127.0.0.1:{self.port}")
        await self.until(lambda: self.places())
        self.assertEqual([self.places()[0]["here"], [p["place"] for p in self.places()[0]["places"]]], ["laptop", ["laptop", "phone"]])

    async def test_a_call_from_elsewhere_is_a_clue(self):
        desk, phone = await self.two_places()
        phone.send("call", jsonsig({}))
        phone.send("call", jsonsig({}))  # again at once: not passed on
        desk.send("call", jsonsig({}))  # from where the Mindform is: nowhere to come to
        await self.until(lambda: self.of("call"))
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("call"), [{"place": "phone"}])
        self.assertEqual(desk.seen("presence")[-1]["here"], "mac")  # the module does not move the Mindform
        desk.send("touch", jsonsig({"kind": "pet", "seconds": 1}))
        await self.until(lambda: self.of("touch"))
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: self.places()[-1]["here"] == "phone")
        contact = {p["place"]: p.get("last_contact") for p in self.places()[-1]["places"]}
        self.assertTrue(0 < contact["phone"] <= contact["mac"] <= time.time())

    @settings(config={"settle_seconds": 1})
    async def test_a_place_that_comes_and_goes_before_it_settles_is_never_told_of(self):
        desk = await self.face(place="mac")
        await self.until(lambda: self.places())
        reports = len(self.places())
        blink = await self.face(place="mac-darkwake", here=False)  # a Mac that wakes in the dark, for less than settle_seconds
        await blink.close()
        await asyncio.sleep(2.5)  # past both the settle of its coming and that of its going
        self.assertEqual(len(self.places()), reports)  # neither "here" nor "gone": it never woke the Mindform
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["mac"])
        self.peer.send("go", jsonsig({"place": "mac-darkwake"}))  # and it is no place to go to
        await self.until(lambda: self.of("error"))
        self.assertEqual(self.of("error")[0]["places"], ["mac"])
        phone = await self.face(place="phone", here=False)  # a place that stays is told of as ever
        await self.until(lambda: len(self.places()) == reports + 1, seconds=3)
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["mac", "phone"])
        self.assertTrue(desk.conns and phone.conns)

    async def test_a_place_that_has_just_come_can_be_gone_to_and_one_that_calls_is_reported_at_once(self):
        self.config = {**self.config, "settle_seconds": 3}
        await self.stop_module()
        self.got.clear()
        await self.start_module()
        desk = await self.face(place="pet-face")
        await self.until(lambda: self.places())  # the first report waits 2 seconds at most
        renamed = await self.face(place="MAC", here=False)  # the owner renamed the place: a new face, and settle_seconds to wait
        await asyncio.sleep(0.3)
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["pet-face"])
        renamed.send("call", jsonsig({}))
        await self.until(lambda: self.of("call"))
        self.assertEqual(self.of("call"), [{"place": "MAC"}])
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["MAC", "pet-face"])  # with the call, not 3 s later
        await desk.close()  # the old name: gone after settle_seconds, as ever
        self.peer.send("go", jsonsig({"place": "MAC"}))
        await self.until(lambda: self.places()[-1]["here"] == "MAC")
        await self.until(lambda: [p["place"] for p in self.places()[-1]["places"]] == ["MAC"], seconds=6)
        self.assertEqual(self.of("error"), [])

    async def test_sent_off_from_where_it_is(self):
        desk, phone = await self.two_places()
        self.state("awake")
        phone.send("send_off", jsonsig({}))  # from where it is not: nothing to send away
        await asyncio.sleep(0.3)
        self.assertEqual((self.of("sent_off"), self.places()[-1]["here"]), ([], "mac"))
        reports = len(self.places())
        desk.send("send_off", jsonsig({}))
        await self.until(lambda: self.of("sent_off"))
        self.assertEqual(self.of("sent_off"), [{"place": "mac", "by": "owner"}])
        self.assertEqual(self.places()[reports]["here"], None)  # at once, before the send-off
        await self.until(lambda: desk.seen("presence")[-1]["here"] is None and phone.seen("presence")[-1]["here"] is None)
        await self.until(lambda: held(desk) == AWAY)
        self.assertEqual(json.loads((Path(self.data) / "sent-off.json").read_text()), {"place": "mac"})

        # a face that comes back to that place does not bring it back; one at another place does
        await desk.close()
        desk = await self.face(place="mac", here=False)
        await asyncio.sleep(0.5)
        self.assertEqual((desk.seen("presence")[-1]["here"], self.places()[-1]["here"]), (None, None))
        # nor after the module restarts (the phone is closed: it would be the first to come, at another place)
        await phone.close()
        await desk.close()
        await self.stop_module()
        self.got.clear()
        await self.start_module()
        desk = await self.face(place="mac", here=False)
        await self.until(lambda: self.places())
        self.assertEqual(self.places()[-1]["here"], None)
        desk.send("call", jsonsig({}))  # it is called back there: the Mindform decides
        await self.until(lambda: self.of("call"))
        self.assertEqual(self.places()[-1]["here"], None)
        self.peer.send("go", jsonsig({"place": "mac"}))
        await self.until(lambda: self.places()[-1]["here"] == "mac")
        self.assertFalse((Path(self.data) / "sent-off.json").exists())  # it has come back: forgotten

    async def test_after_a_send_off_another_place_that_comes_brings_it(self):
        desk = await self.face(place="mac")
        await self.until(lambda: self.places())
        desk.send("send_off", jsonsig({}))
        await self.until(lambda: self.of("sent_off"))
        phone = await self.face(place="phone")  # the first face to come, at another place
        await self.until(lambda: self.places()[-1]["here"] == "phone")
        self.assertEqual(phone.seen("presence")[-1]["here"], "phone")
        self.assertFalse((Path(self.data) / "sent-off.json").exists())

    async def test_a_module_that_stops_tells_the_faces_the_mindform_has_left(self):
        face = await self.face(place="mac")
        await self.peer.close()
        began = time.monotonic()
        self.proc.terminate()
        await self.until(lambda: self.proc.poll() is not None)  # the face answers the close meanwhile
        self.assertLess(time.monotonic() - began, 2)
        self.assertIsNone(face.seen("presence")[-1]["here"])

    async def test_while_the_mindform_is_in_another_body_the_faces_say_where_and_can_call(self):
        desk = await self.face(place="mac")
        await self.until(lambda: self.places() and self.places()[-1]["here"] == "mac")
        self.peer.send("embodied", jsonsig({"body": "pet", "place": "mac"}))  # it is here: nothing
        self.peer.send("embodied", jsonsig({"body": "studio", "place": None}))
        await self.until(lambda: desk.seen("presence")[-1]["here"] == "studio")
        self.assertEqual(self.places()[-1]["here"], None)
        self.peer.send("embodied", jsonsig({"body": "studio", "place": "mac"}))
        await self.until(lambda: desk.seen("presence")[-1]["here"] == "studio@mac")  # not `mac`: the desk would take it for its own
        self.peer.send("embodied", jsonsig({"body": "studio", "place": "r_1", "name": "舞蹈房"}))
        await self.until(lambda: desk.seen("presence")[-1]["here"] == "舞蹈房")
        await self.until(lambda: held(desk) == sorted(AWAY))
        phone = await self.face(place="phone", here=False)  # the first face at a new place does not bring it
        await asyncio.sleep(0.4)
        self.assertEqual((phone.seen("presence")[-1]["here"], self.places()[-1]["here"]), ("舞蹈房", None))
        desk.send("text", text("在吗"))
        desk.send("call", jsonsig({}))
        await self.until(lambda: self.of("call"))
        self.assertEqual((self.of("call")[0], self.of("text")), ({"place": "mac"}, []))
        self.peer.send("embodied", jsonsig({"body": "pet", "place": None}))
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: phone.seen("presence")[-1]["here"] == "phone")
        await asyncio.sleep(1.2)
        self.assertEqual(self.places()[-1]["here"], "phone")

    async def test_the_mindform_comes_back_to_the_body_without_naming_a_place(self):
        desk = await self.face(place="mac")
        await self.face(place="phone", here=False)
        await self.until(lambda: self.places())
        desk.send("touch", jsonsig({"kind": "pet", "seconds": 1}))
        await self.until(lambda: self.of("touch"))
        self.peer.send("embodied", jsonsig({"body": "studio", "place": "r_1"}))
        await self.until(lambda: self.places()[-1]["here"] is None)
        self.peer.send("embodied", jsonsig({"body": "pet", "place": None}))
        await self.until(lambda: self.places()[-1]["here"] == "mac")  # where the owner last was

    async def test_a_module_that_starts_while_the_mindform_is_in_another_body(self):
        desk = await self.face(place="mac", here=False)
        await self.until(lambda: self.places())
        self.assertEqual((desk.seen("presence")[-1]["here"], self.places()[-1]["here"]), ("studio", None))
        self.assertNotIn("mac", [presence["here"] for presence in desk.seen("presence")])

    test_a_module_that_starts_while_the_mindform_is_in_another_body.secrets = {"MINDFORM_MODULE": "pet", "MINDFORM_BODY": "studio"}


class Letters(PetCase):
    """The letters are the kernel's: the module gives them to the place where the Mindform is, and tells the kernel
    when one is opened."""

    LETTER = {"id": "l1", "title": "一封信", "body": "正文", "time": 1.5, "read": None}

    @staticmethod
    def letters(face):
        """The letters as the face has them now: the last `letters` signal."""
        return face.seen("letters")[-1]["letters"] if face.seen("letters") else None

    async def test_the_letters_reach_the_place_where_the_mindform_is(self):
        desk = await self.face(place="mac")
        phone = await self.face(place="phone", here=False)
        await asyncio.sleep(0.3)
        self.assertEqual(desk.seen("letters"), [])  # none before the kernel's: a face keeps the ones it had
        letters = [self.LETTER, {**self.LETTER, "id": "l2", "read": 5.0}]
        self.peer.send("letters", jsonsig({"letters": [*letters, {"id": "not one"}]}))
        await self.until(lambda: self.letters(desk))
        self.assertEqual(self.letters(desk), letters)
        self.peer.send("letters", jsonsig("not letters"))
        await asyncio.sleep(0.3)
        self.assertEqual((len(desk.seen("letters")), phone.seen("letters")), (1, []))
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: self.letters(phone) == letters)  # they go along
        late = await self.face(place="phone")
        await self.until(lambda: self.letters(late) == letters)
        self.assertEqual(list(Path(self.data).iterdir()), [])  # nothing of them is kept here

    async def test_the_kernel_hears_once_that_a_letter_was_opened(self):
        desk, other = await self.face(place="mac"), await self.face(place="mac")
        phone = await self.face(place="phone", here=False)
        second = {**self.LETTER, "id": "l2", "title": "第二封"}
        self.peer.send("letters", jsonsig({"letters": [self.LETTER, second]}))
        await self.until(lambda: self.letters(desk) and self.letters(other))
        desk.send("read", jsonsig({"id": "nobody"}))  # not a letter that is kept
        for face in (desk, desk, other, phone):
            face.send("read", jsonsig({"id": "l1"}))
        phone.send("read", jsonsig({"id": "l2"}))  # opened from what the phone kept: opened all the same
        await self.until(lambda: len(self.of("read")) == 2)
        await asyncio.sleep(0.3)
        first, read = self.of("read")
        self.assertEqual(sorted(first), ["id", "time", "title"])
        self.assertEqual([(first["id"], first["title"]), (read["id"], read["title"])], [("l1", "一封信"), ("l2", "第二封")])
        self.assertTrue(0 < first["time"] <= read["time"] <= time.time())

        self.peer.send("letters", jsonsig({"letters": [{**self.LETTER, "read": first["time"]}, {**second, "read": read["time"]}]}))  # noted
        await self.until(lambda: self.letters(desk)[0]["read"])
        desk.send("read", jsonsig({"id": "l1"}))
        replaced = {**self.LETTER, "title": "一封信（改）", "time": 2.5}  # the same id: another letter, not read
        self.peer.send("letters", jsonsig({"letters": [replaced]}))
        await self.until(lambda: self.letters(desk) == [replaced])
        desk.send("read", jsonsig({"id": "l1"}))
        await self.until(lambda: len(self.of("read")) == 3)
        self.assertEqual(self.of("read")[2]["title"], "一封信（改）")
        for data in ({"letter": "l1"}, {"id": 5}, "l1", None):  # a malformed `read` from a face
            desk.send("read", jsonsig(data))
        desk.send("read", text("l1"))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.of("read")), 3)
        self.assertIsNone(self.proc.poll())

    async def test_a_letter_opened_before_the_kernel_gives_the_letters(self):
        face = await self.face(place="mac")
        face.send("read", jsonsig({"id": "l1"}))  # from what the face kept, before the module has the letters
        face.send("read", jsonsig({"id": "gone"}))
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("read"), [])
        self.peer.send("letters", jsonsig({"letters": [self.LETTER]}))
        await self.until(lambda: self.of("read"))
        await asyncio.sleep(0.3)
        self.assertEqual([read["id"] for read in self.of("read")], ["l1"])

    async def test_a_letter_opened_while_the_kernel_is_away_is_told_when_it_returns(self):
        face = await self.face(place="mac")
        self.peer.send("letters", jsonsig({"letters": [self.LETTER]}))
        await self.until(lambda: self.letters(face))
        await self.peer.close()
        face.send("read", jsonsig({"id": "l1"}))
        await asyncio.sleep(0.3)
        self.got.clear()
        self.peer.dial(f"ws://127.0.0.1:{self.port}")
        await self.until(lambda: self.of("read"))
        await asyncio.sleep(0.4)
        self.assertEqual([read["id"] for read in self.of("read")], ["l1"])


JPEG_BLOB = b"\xff\xd8\xff\xe0" + b"\0" * 60 + b"\xff\xd9"  # enough of a JPEG for the module, which only looks at its start


class Screen(PetCase):
    """Where the pet is on the screen, walking there, and the pictures the owner allows: the Mac app can, a phone's
    page cannot; the module passes requests to the faces where the Mindform is and keeps what comes back."""

    config = {"where_seconds": 0.5, "sight_wait_seconds": 1, "sight_keep": 2}
    SCREEN = {"id": "1", "name": "Built-in", "frame": {"x": 0, "y": 0, "w": 1512, "h": 982}, "visible": {"x": 0, "y": 38, "w": 1512, "h": 944}}

    def where(self, x, y, by="drag"):
        return {"x": x, "y": y, "w": 224, "h": 224, "screen": self.SCREEN, "screens": [self.SCREEN], "by": by}

    async def test_move_goes_to_a_face_that_can_and_where_comes_back(self):
        desk = await self.face(place="mac", able=True)
        for request in ({"x": 10, "y": 20.5}, {"dx": -40, "dy": 0}, {"to": "left"}):
            self.peer.send("move", jsonsig(request))
        await self.until(lambda: len(desk.seen("move")) == 3)
        self.assertEqual(desk.seen("move"), [{"x": 10, "y": 20.5}, {"dx": -40, "dy": 0}, {"to": "left"}])
        for bad in ({"to": "up"}, {"x": 1}, {"x": "1", "y": 2}, {"x": 1, "y": 2, "dx": 3}, {"x": True, "y": 0}, "left", None):
            self.peer.send("move", jsonsig(bad))
        await self.until(lambda: len(self.of("error")) == 7)
        self.assertTrue(all("`move` takes" in error["error"] for error in self.of("error")))
        self.assertEqual(len(desk.seen("move")), 3)

        desk.send("where", jsonsig(self.where(10, 20.5, by="move")))
        await self.until(lambda: self.of("where"))
        self.assertEqual(self.of("where"), [{"place": "mac", **self.where(10, 20.5, by="move")}])
        self.assertTrue([signal for name, signal in self.got if name == "where"][0].flush)  # a state: only the latest counts
        desk.send("where", jsonsig(self.where(10, 20.5, by="screens")))  # the same place: nothing to tell
        desk.send("where", jsonsig(self.where(300, 400)))  # too soon after the last: it waits, and the newest goes
        desk.send("where", jsonsig(self.where(310, 410)))
        desk.send("where", jsonsig({"x": 1, "y": 2}))  # malformed: dropped
        await asyncio.sleep(0.2)
        self.assertEqual(len(self.of("where")), 1)
        await self.until(lambda: len(self.of("where")) == 2)
        await asyncio.sleep(0.6)
        self.assertEqual([(w["x"], w["by"]) for w in self.of("where")], [(10, "move"), (310, "drag")])

    async def test_where_does_not_wake_the_mindform_for_the_menu_bar(self):
        desk = await self.face(place="mac", able=True)
        desk.send("where", jsonsig(self.where(10, 20, by="connect")))
        await self.until(lambda: self.of("where"))
        await asyncio.sleep(0.6)  # past where_seconds
        flicker = {**self.SCREEN, "visible": {**self.SCREEN["visible"], "h": 945}}  # a waking Mac: the menu bar shows and hides
        desk.send("where", jsonsig({**self.where(10, 20, by="screens"), "screen": flicker, "screens": [flicker]}))
        await asyncio.sleep(0.8)
        self.assertEqual(len(self.of("where")), 1)  # neither `by` nor the visible area is a change
        moved = {**self.SCREEN, "frame": {**self.SCREEN["frame"], "w": 1920}}  # another screen size is
        desk.send("where", jsonsig({**self.where(10, 20, by="screens"), "screen": moved, "screens": [moved]}))
        await self.until(lambda: len(self.of("where")) == 2)
        self.assertEqual(self.of("where")[1]["screen"]["frame"]["w"], 1920)

    async def test_tucking_in_at_an_edge_is_a_move_and_where_says_where(self):
        desk = await self.face(place="mac", able=True)
        for request in ({"peek": "left"}, {"peek": "right"}, {"peek": "top"}, {"peek": False}):
            self.peer.send("move", jsonsig(request))
        await self.until(lambda: len(desk.seen("move")) == 4)
        self.assertEqual(desk.seen("move"), [{"peek": "left"}, {"peek": "right"}, {"peek": "top"}, {"peek": False}])
        for bad in ({"peek": "bottom"}, {"peek": True}, {"peek": None}, {"peek": "left", "to": "left"}, {"peek": 1}):
            self.peer.send("move", jsonsig(bad))
        await self.until(lambda: len(self.of("error")) == 5)
        self.assertTrue(all("{\"peek\": \"left\" | \"right\" | \"top\" | false}" in e["error"] for e in self.of("error")))
        self.assertEqual(len(desk.seen("move")), 4)

        tucked = dict(self.where(-40, 300, by="move"), peek="left")
        desk.send("where", jsonsig(tucked))
        await self.until(lambda: self.of("where"))
        self.assertEqual(self.of("where"), [{"place": "mac", **tucked}])  # its own move: at once
        desk.send("where", jsonsig(dict(tucked, peek="sideways")))  # malformed: dropped
        desk.send("where", jsonsig(dict(tucked, peek=None, by="drag")))  # out at the same place: a change, in its time
        await self.until(lambda: len(self.of("where")) == 2)
        self.assertEqual([(w["peek"], w["by"]) for w in self.of("where")], [("left", "move"), (None, "drag")])

    async def test_a_face_that_cannot_and_a_place_that_is_not_here(self):
        phone = await self.face(place="phone")  # a phone's page: it takes no move, look or see
        desk = await self.face(place="mac", here=False, able=True)
        self.peer.send("move", jsonsig({"to": "center"}))
        self.peer.send("look", jsonsig({}))
        self.peer.send("see", jsonsig({}))
        await self.until(lambda: len(self.of("error")) == 3)
        self.assertEqual([e["error"] for e in self.of("error")], [
            "no face at phone can move you (a phone's page cannot)",
            "no face at phone can look at the screen (a phone's page cannot)",
            "no face at phone can see through a camera (a phone's page cannot)",
        ])  # fmt: skip
        self.assertEqual([e["request"] for e in self.of("error")[1:]], [{"look": {}}, {"see": {}}])
        self.assertEqual((desk.seen("move"), desk.seen("look")), ([], []))  # elsewhere: not there to walk or look
        desk.send("where", jsonsig(self.where(1, 2)))  # nor to be told of
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("where"), [])

        phone.send("send_off", jsonsig({}))
        await self.until(lambda: self.places() and self.places()[-1]["here"] is None)
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: len(self.of("error")) == 4)
        self.assertIn("you are at no place", self.of("error")[3]["error"])

    def places(self):
        return self.of("places")

    async def test_look_and_see_are_answered_with_a_file_or_the_reason(self):
        desk = await self.face(place="mac", able=True)
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: desk.seen("look"))
        asked = desk.seen("look")[0]
        self.assertRegex(asked["id"], r"^look\d+$")
        desk.send("sight", jsonsig({"id": asked["id"], "kind": "screen", "jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 1600, "h": 1000}))
        await self.until(lambda: self.of("sight"))
        sight = self.of("sight")[0]
        self.assertEqual((sight["kind"], sight["w"], sight["h"], sight["place"]), ("screen", 1600, 1000, "mac"))
        self.assertTrue(0 < sight["at"] <= time.time())
        path = Path(sight["path"])
        self.assertEqual((path.parent, path.suffix, path.read_bytes()), (Path(self.data) / "sight", ".jpg", JPEG_BLOB))

        # the owner has not allowed the camera: the face says so, and the Mindform hears it
        self.peer.send("see", jsonsig({}))
        await self.until(lambda: desk.seen("see"))
        desk.send("sight", jsonsig({"id": desk.seen("see")[0]["id"], "kind": "camera", "error": "the owner has not allowed the camera (允许看摄像头 is off)"}))
        await self.until(lambda: self.of("error"))
        self.assertEqual(self.of("error")[0], {"error": "the owner has not allowed the camera (允许看摄像头 is off)", "request": {"see": {}}})

        # an answer nobody asked for, one that is not a JPEG, and no answer at all
        desk.send("sight", jsonsig({"id": asked["id"], "kind": "screen", "jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 1, "h": 1}))
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: len(desk.seen("look")) == 2)
        desk.send("sight", jsonsig({"id": desk.seen("look")[1]["id"], "jpeg": base64.b64encode(b"GIF89a").decode(), "w": 1, "h": 1}))
        await self.until(lambda: len(self.of("error")) == 2)
        self.assertEqual(self.of("error")[1]["error"], "the face sent a picture that is not a JPEG of its size")
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: len(self.of("error")) == 3, seconds=3)  # sight_wait_seconds: 1
        self.assertEqual(self.of("error")[2], {"error": "no picture came from the face at mac within 1 seconds", "request": {"look": {}}})
        self.assertEqual(len(self.of("sight")), 1)

        # only the newest `sight_keep` pictures are kept
        for _ in range(3):
            self.peer.send("see", jsonsig({}))
            await self.until(lambda: len(desk.seen("see")) == 2 + _)
            desk.send("sight", jsonsig({"id": desk.seen("see")[-1]["id"], "kind": "camera", "jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 1280, "h": 720}))
            await self.until(lambda: len(self.of("sight")) == 2 + _)
            await asyncio.sleep(0.01)
        kept = sorted(p.name for p in (Path(self.data) / "sight").iterdir())
        self.assertEqual(len(kept), 2)
        self.assertTrue(all(name.startswith("camera-") for name in kept))
        self.assertEqual({Path(s["path"]).name for s in self.of("sight")[-2:]}, set(kept))


class Desk(PetCase):
    """A face that is a desktop with several Mindforms on it (the Mac app): what another guest says comes to the
    Mindform as `heard`, who else is there as `company`; only from the place where it is."""

    config = {"where_seconds": 0.5}

    @staticmethod
    def other(name, x=10, here=True):
        return {"name": name, "here": here, "x": x, "y": 20, "w": 224, "h": 224}

    async def test_what_another_guest_says_is_heard_where_the_mindform_is(self):
        mac = await self.face(name="pet-face", place="mac", desk=True)
        phone = await self.face(name="pet-face", place="phone", here=False, desk=True)
        await self.until(lambda: self.of("places") and len(self.of("places")[-1]["places"]) == 2)
        mac.send("heard", jsonsig({"from": " Aki ", "text": " 早上好 "}))
        await self.until(lambda: self.of("heard"))
        self.assertEqual(self.of("heard"), [{"place": "mac", "from": "Aki", "text": "早上好"}])
        self.assertFalse([signal for name, signal in self.got if name == "heard"][0].flush)  # each one counts
        phone.send("heard", jsonsig({"from": "Aki", "text": "elsewhere"}))  # not where the Mindform is: dropped
        for bad in ({"from": "Aki"}, {"text": "who?"}, {"from": "", "text": "x"}, {"paused": True}, "Aki: hi"):
            mac.send("heard", jsonsig(bad))
        mac.send("heard", jsonsig({"from": "A" * 100, "text": "长" * (5000)}))
        await self.until(lambda: len(self.of("heard")) == 2)
        await asyncio.sleep(0.3)
        long = self.of("heard")[1]
        self.assertEqual((len(long["from"]), len(long["text"]), long["text"][-1]), (64, 4000, "…"))
        self.assertEqual(len(self.of("heard")), 2)
        self.assertEqual(self.of("text"), [])  # what a guest says is not the owner's

    async def test_company_tells_who_else_is_on_the_desktop(self):
        mac = await self.face(name="pet-face", place="mac", desk=True)
        await self.until(lambda: self.of("places"))
        mac.send("company", jsonsig({"others": []}))  # alone on the desktop: nothing to wake the Mindform for
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("company"), [])

        mac.send("company", jsonsig({"others": [self.other("Aki")]}))  # someone came: at once
        await self.until(lambda: self.of("company"))
        self.assertEqual(self.of("company"), [{"place": "mac", "others": [self.other("Aki")]}])
        self.assertTrue([signal for name, signal in self.got if name == "company"][0].flush)  # a state: only the latest counts
        mac.send("company", jsonsig({"others": [self.other("Aki")]}))  # the same: nothing
        mac.send("company", jsonsig({"others": [self.other("Aki", x=300)]}))  # only where she stands: it waits,
        mac.send("company", jsonsig({"others": [self.other("Aki", x=310)]}))  # and the newest goes
        for bad in ({"others": [{"name": "Aki", "here": 1, "x": 0, "y": 0, "w": 1, "h": 1}]}, {"others": [{"here": True, "x": 0, "y": 0, "w": 1, "h": 1}]},
                    {"others": [{"name": "Aki", "here": True, "x": 0}]}, {"others": "Aki"}, {"others": [self.other("x")] * 33}, []):
            mac.send("company", jsonsig(bad))
        await asyncio.sleep(0.2)
        self.assertEqual(len(self.of("company")), 1)
        await self.until(lambda: len(self.of("company")) == 2)
        self.assertEqual(self.of("company")[1]["others"][0]["x"], 310)
        await asyncio.sleep(0.6)
        self.assertEqual(len(self.of("company")), 2)

        mac.send("company", jsonsig({"others": [self.other("Aki", x=310, here=False)]}))  # she went elsewhere: at once
        await self.until(lambda: len(self.of("company")) == 3)
        mac.send("company", jsonsig({"others": [self.other("Aki", x=310, here=False), self.other("Mio", x=600)]}))  # another came
        await self.until(lambda: len(self.of("company")) == 4)
        mac.send("company", jsonsig({"others": []}))  # they left: that is told too
        await self.until(lambda: len(self.of("company")) == 5)
        self.assertEqual(self.of("company")[-1], {"place": "mac", "others": []})

    async def test_company_from_where_the_mindform_is_not_is_dropped(self):
        await self.face(name="pet-face", place="mac", desk=True)
        phone = await self.face(name="pet-face", place="phone", here=False, desk=True)
        await self.until(lambda: self.of("places") and len(self.of("places")[-1]["places"]) == 2)
        phone.send("company", jsonsig({"others": [self.other("Aki")]}))
        await asyncio.sleep(0.4)
        self.assertEqual(self.of("company"), [])

    async def test_a_face_without_them_is_served_as_before(self):
        face = await self.face(name="pet-face", place="mac")  # an older face, or the phone's: no heard, no company
        self.state("awake")
        face.send("text", text("hello"))
        await self.until(lambda: self.of("text"))
        self.assertEqual((self.of("heard"), self.of("company")), ([], []))


class Mobile(PetCase):
    """The place he carries (a phone, a watch): in his pocket when it is not open; what she said there while it was;
    and HTTP for what cannot keep a WebSocket open: a glance, the skin, one act."""

    PHOTO = {"jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 1280, "h": 960}

    def places(self):
        return self.of("places")

    def entry(self, place, report=None):
        report = report or self.places()[-1]
        return next((p for p in report["places"] if p["place"] == place), None)

    async def http(self, method, path, body=None, headers=None, key=KEY, by="header"):
        """A request on face_listen: (status, headers, body), the body decoded when it is JSON. The key goes in
        `Authorization` (by="header") or in the query (by="query"); key=None sends none."""
        import urllib.request

        url, sent = f"http://127.0.0.1:{self.face_port}{path}", dict(headers or {})
        if key is not None and by == "header":
            sent["Authorization"] = f"Bearer {key}"
        elif key is not None:
            url += ("&" if "?" in path else "?") + "key=" + urllib.parse.quote(key, safe="")
        data = body if isinstance(body, bytes) else None if body is None else json.dumps(body).encode()

        def call():
            request = urllib.request.Request(url, data=data, method=method, headers=sent)
            try:
                with urllib.request.urlopen(request, timeout=40) as answer:
                    return answer.status, answer.headers, answer.read()
            except urllib.error.HTTPError as error:
                return error.code, error.headers, error.read()

        status, answer, raw = await asyncio.to_thread(call)
        if raw and (answer.get("Content-Type") or "").startswith("application/json"):
            raw = json.loads(raw)
        return status, answer, raw

    async def glance(self, query="", **kw):
        status, headers, data = await self.http("GET", "/glance" + (f"?{query}" if query else ""), **kw)
        self.assertEqual(status, 200, data)
        self.assertEqual(headers["ETag"], f'"{data["etag"]}"')
        return data

    async def act(self, place, input_id, data=None, status=200):
        body = {"place": place, "input": input_id, **({"data": data} if data is not None else {})}
        got, _, answer = await self.http("POST", "/act", body)
        self.assertEqual(got, status, answer)
        return answer

    @settings(config={"settle_seconds": 0.3})
    async def test_a_carried_place_is_in_the_pocket_when_its_faces_leave(self):
        phone = await self.face(place="phone", mobile=True, carried=True, expires=1767225600)  # the first: she is here
        desk = await self.face(place="mac", here=False)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 2)
        self.assertEqual((self.places()[-1]["here"], self.entry("phone").get("expires")), ("phone", 1767225600))
        self.assertNotIn("pocket", self.entry("phone"))
        await phone.close()  # the app goes into the background: its connection ends
        await self.until(lambda: "pocket" in self.entry("phone"))
        report = self.places()[-1]
        self.assertEqual(report["here"], "phone")  # she is still there: in his pocket
        self.assertTrue(time.time() - 1 < self.entry("phone")["pocket"] <= time.time())
        self.assertNotIn("pocket", self.entry("mac"))
        self.assertEqual(desk.seen("presence")[-1]["here"], "phone")
        self.peer.send("go", jsonsig({"place": "mac"}))
        await self.until(lambda: self.places()[-1]["here"] == "mac")
        self.peer.send("go", jsonsig({"place": "phone"}))  # a place in the pocket can be gone to
        await self.until(lambda: self.places()[-1]["here"] == "phone")
        self.assertEqual(self.entry("phone")["pocket"], report["places"][1]["pocket"])  # still since then
        self.peer.send("see", jsonsig({}))
        await self.until(lambda: self.of("error"))
        self.assertEqual(self.of("error")[0]["error"], "phone is in his pocket: nothing there can see through a camera until he takes it out")
        await desk.close()  # a face that is not carried: its place goes, as ever
        await self.until(lambda: self.entry("mac") is None)
        self.assertEqual(len(self.of("error")), 1)

    @settings(config={"pocket_seconds": 1.5})
    async def test_a_place_in_the_pocket_goes_after_pocket_seconds_unless_glanced_at(self):
        desk = await self.face(place="mac")
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 2)
        await phone.close()
        await self.until(lambda: "pocket" in self.entry("phone"))
        for _ in range(3):  # a widget, a watch: each glance is a word from the place
            await asyncio.sleep(0.8)
            self.assertIn("pocket", await self.glance("place=phone"))
        self.assertIsNotNone(self.entry("phone"))  # 2.4 seconds in the pocket: kept by the glances
        await self.until(lambda: self.entry("phone") is None, seconds=4)  # then nothing for pocket_seconds: gone
        self.assertEqual(self.places()[-1]["here"], "mac")
        glance = await self.glance("place=phone")  # a glance does not bring it back
        self.assertEqual((glance["since"], "pocket" in glance), (None, False))
        await asyncio.sleep(0.4)
        self.assertIsNone(self.entry("phone"))
        self.assertTrue(desk.conns)

    @settings(config={"settle_seconds": 1})
    async def test_out_of_the_pocket_and_back_is_told_only_when_it_stays(self):
        await self.face(place="mac")
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 2, seconds=4)
        await phone.close()
        await self.until(lambda: "pocket" in self.entry("phone"), seconds=3)
        reports, pocket = len(self.places()), self.entry("phone")["pocket"]
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)  # he takes it out for a look
        await phone.close()  # and puts it back
        await asyncio.sleep(2.5)
        self.assertEqual(len(self.places()), reports)  # it woke no one
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)  # out for good
        await self.until(lambda: len(self.places()) == reports + 1, seconds=3)
        self.assertNotIn("pocket", self.entry("phone"))
        await asyncio.sleep(1.3)
        self.assertEqual(len(self.places()), reports + 1)
        await phone.close()
        await self.until(lambda: len(self.places()) == reports + 2, seconds=3)
        self.assertGreater(self.entry("phone")["pocket"], pocket)  # in the pocket again, since now

    async def test_said_holds_what_was_said_at_the_place_and_waits_in_the_pocket(self):
        desk = await self.face(place="mac", mobile=True)
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 2)
        texts = lambda face: [w["text"] for w in face.seen("said")[-1]["said"]] if face.seen("said") else None  # noqa: E731
        self.peer.send("say", text("在桌上说的"))
        await self.until(lambda: texts(desk) == ["在桌上说的"])
        self.assertEqual(phone.seen("said"), [])  # only where she is
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: texts(phone) == [])  # what was said at mac is not said at the phone
        self.peer.send("say", text("一"))
        self.peer.send("say", text("二"))
        await self.until(lambda: texts(phone) == ["一", "二"])
        await phone.close()
        await self.until(lambda: "pocket" in self.entry("phone"))
        self.peer.send("say", text("三"))  # in his pocket: nobody hears it now
        await asyncio.sleep(0.2)
        phone = await self.face(place="phone", mobile=True, carried=True)  # he takes it out: she said …
        await self.until(lambda: texts(phone) == ["一", "二", "三"])
        said = phone.seen("said")[-1]["said"]
        self.assertTrue(all(0 < a["time"] <= b["time"] <= time.time() for a, b in zip(said, said[1:])))
        self.assertEqual([w["text"] for w in (await self.glance("place=phone"))["said"]], ["一", "二", "三"])
        self.peer.send("go", jsonsig({"place": "mac"}))
        await self.until(lambda: texts(desk) == ["在桌上说的"] and len(desk.seen("said")) >= 2)
        kept = json.loads((Path(self.data) / "said.json").read_text())  # across a restart of the module
        self.assertEqual({place: [w["text"] for w in words] for place, words in kept.items()}, {"mac": ["在桌上说的"], "phone": ["一", "二", "三"]})

    async def test_a_glance_elsewhere_says_only_where_she_is(self):
        desk = await self.face(place="mac")
        await self.until(lambda: self.places() and desk.seen("skin"))
        self.state("awake")
        letter = {"id": "l1", "title": "一封信", "body": "正文", "time": 1.5, "read": None}
        self.peer.send("letters", jsonsig({"letters": [letter, {**letter, "id": "l0", "read": 1.0}]}))
        self.peer.send("say", text("你好"))
        await self.until(lambda: desk.seen("letters") and desk.seen("state")[-1]["status"] == "awake")
        glance = await self.glance("place=phone")
        self.assertEqual(sorted(glance), ["etag", "here", "name", "place", "since", "skin"])
        self.assertEqual((glance["here"], glance["place"], glance["since"], glance["name"]), ("mac", "phone", None, "tester"))
        self.assertEqual(glance["skin"], desk.seen("skin")[-1]["hash"])
        here = await self.glance("place=mac")  # where she is: a little of what the face there shows
        self.assertEqual(here["state"]["status"], "awake")
        self.assertEqual([w["text"] for w in here["said"]], ["你好"])
        self.assertEqual(here["letters"], {"unread": 1, "latest": {"id": "l1", "title": "一封信", "time": 1.5}})
        self.assertEqual(sorted(await self.glance()), ["etag", "here", "name", "skin"])
        await asyncio.sleep(0.4)
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["mac"])  # it brought no place
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: self.of("error"))
        self.assertIn("there is no place 'phone'", self.of("error")[0]["error"])

        desk.send("send_off", jsonsig({}))  # she is at no place: a glance does not bring her
        await self.until(lambda: self.places()[-1]["here"] is None)
        self.assertIsNone((await self.glance("place=phone"))["here"])
        await asyncio.sleep(0.4)
        self.assertEqual((self.places()[-1]["here"], [p["place"] for p in self.places()[-1]["places"]]), (None, ["mac"]))

    async def test_a_glance_waits_for_a_change(self):
        await self.face(place="mac")
        await self.until(lambda: self.places())
        first = await self.glance("place=mac")
        started = time.monotonic()
        same = await self.glance(f"place=mac&wait=0.6&etag={first['etag']}")  # nothing changes: it answers when wait is up
        self.assertGreaterEqual(time.monotonic() - started, 0.5)
        self.assertEqual(same["etag"], first["etag"])
        self.assertEqual((await self.glance(f"place=mac&wait=5&etag=other"))["etag"], first["etag"])  # differs already: at once
        started = time.monotonic()
        waiting = asyncio.create_task(self.glance(f"place=mac&wait=25&etag={first['etag']}"))
        await asyncio.sleep(0.4)
        self.peer.send("say", text("变了"))
        changed = await waiting
        self.assertLess(time.monotonic() - started, 5)
        self.assertNotEqual(changed["etag"], first["etag"])
        self.assertEqual(changed["said"][-1]["text"], "变了")
        for query in ("place=a%20b", "wait=soon", "wait=-1", "wait=nan"):
            self.assertEqual((await self.http("GET", f"/glance?{query}"))[0], 400, query)

    async def test_an_act_is_a_face_for_one_input(self):
        desk = await self.face(place="mac")
        await self.until(lambda: self.places())
        self.assertEqual(await self.act("phone", "call", {}), {"passed": True, "here": "mac"})  # from a widget: never told of
        await self.until(lambda: self.of("call"))
        names = [name for name, _ in self.got]
        told = [signal.data for name, signal in self.got[: names.index("call")] if name == "places"][-1]
        self.assertEqual([p["place"] for p in told["places"]], ["mac", "phone"])  # told of the place before the call
        self.assertIn("pocket", self.entry("phone", told))  # which is in his pocket: the widget came and went
        self.assertEqual(self.of("call"), [{"place": "phone"}])
        self.assertFalse((await self.act("phone", "call", {}))["passed"])  # again within 10 seconds

        dropped = await self.act("phone", "text", "在吗")  # a shortcut: she is not at the phone
        self.assertEqual((dropped["passed"], dropped["here"]), (False, "mac"))
        self.assertIn("where the Mindform is not", dropped["why"])
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: self.places()[-1]["here"] == "phone")
        self.assertEqual(await self.act("phone", "text", " 在吗 "), {"passed": True, "here": "phone"})
        self.assertTrue((await self.act("phone", "touch", {"kind": "pet", "seconds": 1}))["passed"])
        self.assertTrue((await self.act("phone", "show", {**self.PHOTO, "note": "看房"}))["passed"])
        await self.until(lambda: self.of("text") and self.of("touch") and self.of("sight"))
        self.assertEqual((self.of("text"), self.of("touch")), (["在吗"], [{"kind": "pet", "seconds": 1}]))
        self.assertEqual({k: self.of("sight")[0][k] for k in ("kind", "by", "note", "place")}, {"kind": "photo", "by": "owner", "note": "看房", "place": "phone"})
        self.assertTrue((await self.act("phone", "send_off"))["passed"])
        await self.until(lambda: self.of("sent_off"))
        self.assertEqual(self.places()[-1]["here"], None)
        self.assertTrue(desk.conns)

        for body in ({"place": "phone", "input": "where", "data": {}}, {"place": "a b", "input": "call"}, {"place": "phone", "input": "text", "data": ""},
                     {"place": "phone", "input": "touch", "data": "pet"}, {"place": "phone", "input": "show", "data": {"jpeg": 5, "w": 1, "h": 1}}, ["phone"]):  # fmt: skip
            self.assertEqual((await self.http("POST", "/act", body))[0], 400, body)
        self.assertEqual((await self.http("POST", "/act", b"{not json"))[0], 400)
        self.assertEqual((await self.http("GET", "/act"))[0], 405)
        self.assertEqual((await self.http("POST", "/glance", {}))[0], 405)
        self.assertEqual((await self.http("POST", "/index.html", {}))[0], 405)

    async def test_an_act_where_she_is_nowhere_brings_her_as_a_face_would(self):
        self.assertEqual(await self.act("phone", "call", {}), {"passed": False, "here": "phone", "why": "a call from phone, where the Mindform is, is dropped"})
        await self.until(lambda: self.places())
        self.assertEqual(self.places()[-1]["here"], "phone")
        self.assertIn("pocket", self.entry("phone"))

    @settings(config={"fail_limit": 0})  # many wrong keys from one address: here nobody waits for them (see Door)
    async def test_the_key_in_a_header_or_in_the_address(self):
        for path, method, body in (("/glance?place=phone", "GET", None), ("/skin", "GET", None), ("/act", "POST", {"place": "phone", "input": "call"})):
            self.assertEqual((await self.http(method, path, body, key=None))[0], 401, path)
            self.assertEqual((await self.http(method, path, body, key="wrong"))[0], 401, path)
            self.assertEqual((await self.http(method, path, body, key="wrong", by="query"))[0], 401, path)
            self.assertEqual((await self.http(method, path, body, headers={"Authorization": f"Basic {KEY}"}, key=None))[0], 401, path)
        self.assertEqual(self.of("call"), [])
        self.assertEqual((await self.http("GET", "/glance?place=phone"))[0], 200)
        self.assertEqual((await self.http("GET", "/glance?place=phone", by="query"))[0], 200)
        self.assertEqual((await self.http("GET", "/glance", headers={"Authorization": f"bearer  {KEY} "}, key=None))[0], 200)
        self.assertEqual((await self.http("GET", "/aki/glance?place=phone"))[0], 200)  # behind a proxy that keeps its prefix

        legacy = int(websockets.__version__.split(".")[0]) < 14
        def connect(key):  # noqa: E306
            kw = {"extra_headers" if legacy else "additional_headers": {"Authorization": f"Bearer {key}"}}
            return websockets.connect(f"ws://127.0.0.1:{self.face_port}/", subprotocols=["patchbay.v1"], **kw)

        async with connect(KEY) as ws:  # the handshake too: no key in the address
            self.assertEqual(json.loads(await ws.recv())["op"], "hello")
        with self.assertRaises(websockets.exceptions.InvalidHandshake):
            async with connect("wrong"):
                pass

    async def test_the_skin_over_http_by_its_hash(self):
        face = await self.face(place="mac")
        await self.until(lambda: face.seen("skin"))
        skin = face.seen("skin")[-1]
        status, headers, body = await self.http("GET", "/skin")
        self.assertEqual((status, headers["ETag"], body), (200, f'"{skin["hash"]}"', skin))
        status, headers, body = await self.http("GET", "/skin", headers={"If-None-Match": f'"{skin["hash"]}"'})
        self.assertEqual((status, headers["ETag"], body), (304, f'"{skin["hash"]}"', b""))
        self.assertEqual((await self.http("GET", "/skin", headers={"If-None-Match": '"other"'}))[0], 200)

    async def test_the_digest_lets_a_face_keep_its_skin_and_letters(self):
        face = await self.face(place="mac", mobile=True)
        await self.until(lambda: face.seen("digest") and face.seen("digest")[-1]["skin"] and face.seen("skin"))
        self.assertEqual(face.seen("digest")[-1], {"skin": face.seen("skin")[-1]["hash"], "letters": None})
        letter = {"id": "l1", "title": "信", "body": "正文", "time": 1.5, "read": None}
        self.peer.send("letters", jsonsig({"letters": [letter]}))
        await self.until(lambda: face.seen("digest")[-1]["letters"] and face.seen("letters"))
        self.assertEqual(face.seen("letters")[-1], {"letters": [letter], "hash": face.seen("digest")[-1]["letters"]})
        # one at a time: `letters` is a state (`flush`), and of two queued for the face only the latter is sent
        self.peer.send("letters", jsonsig({"letters": [letter]}))  # the same letters: the same fingerprint
        await self.until(lambda: len(face.seen("letters")) == 2)
        self.assertEqual(face.seen("letters")[1]["hash"], face.seen("letters")[0]["hash"])
        self.peer.send("letters", jsonsig({"letters": [{**letter, "read": 2.0}]}))
        await self.until(lambda: len(face.seen("letters")) == 3)
        self.assertNotEqual(face.seen("letters")[2]["hash"], face.seen("letters")[0]["hash"])
        elsewhere = await self.face(place="phone", mobile=True, here=False)  # every face has it
        await self.until(lambda: elsewhere.seen("digest") == face.seen("digest")[-1:])

    async def test_show_from_where_she_is(self):
        desk = await self.face(place="mac", mobile=True)
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)
        phone.send("show", jsonsig(self.PHOTO))  # from where she is not: she is not there to see it
        desk.send("show", jsonsig({**self.PHOTO, "jpeg": base64.b64encode(b"GIF89a").decode()}))  # not a JPEG
        desk.send("show", jsonsig({**self.PHOTO, "note": "  看这个\n 流星  "}))
        await self.until(lambda: self.of("sight"))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.of("sight")), 1)
        sight = self.of("sight")[0]
        self.assertEqual({k: v for k, v in sight.items() if k not in ("path", "at")}, {"kind": "photo", "by": "owner", "note": "看这个 流星", "w": 1280, "h": 960, "place": "mac"})
        self.assertEqual(Path(sight["path"]).read_bytes(), JPEG_BLOB)
        self.assertTrue(Path(sight["path"]).name.startswith("photo-"))
        self.assertEqual(self.of("error"), [])
        self.assertTrue(0 < self.entry("mac", await self.until_places())["last_contact"] <= time.time())

    async def until_places(self):
        self.peer.send("go", jsonsig({"place": self.places()[-1]["here"]}))  # told at once, with last_contact
        count = len(self.places())
        await self.until(lambda: len(self.places()) > count)
        return self.places()[-1]

    async def test_locate_tap_and_the_cameras_of_a_phone(self):
        await self.face(place="mac", able=True)  # the Mac: no location, no touch
        phone = await self.face(place="phone", mobile=True, carried=True, here=False)
        self.peer.send("locate", jsonsig({}))
        self.peer.send("tap", jsonsig({}))
        await self.until(lambda: len(self.of("error")) == 2)
        self.assertEqual(self.of("error")[0], {"error": "no face at mac can tell where it is (only a phone can)", "request": {"locate": {}}})
        self.assertIn("no face at mac can touch him", self.of("error")[1]["error"])
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: held(phone) == sorted(face_inputs(mobile=True)))

        self.peer.send("locate", jsonsig({}))
        await self.until(lambda: phone.seen("locate"))
        asked = phone.seen("locate")[0]
        self.assertEqual(sorted(asked), ["id"])
        phone.send("location", jsonsig({"id": asked["id"], "lat": 35.65858, "lon": 139.74543, "accuracy": 3000.4, "area": " 東京都\n港区 "}))
        await self.until(lambda: self.of("location"))
        location = self.of("location")[0]
        self.assertEqual({k: v for k, v in location.items() if k != "at"}, {"place": "phone", "lat": 35.66, "lon": 139.75, "accuracy": 3000, "area": "東京都 港区"})
        self.assertTrue(0 < location["at"] <= time.time())
        self.peer.send("locate", jsonsig({}))
        await self.until(lambda: len(phone.seen("locate")) == 2)
        phone.send("location", jsonsig({"id": phone.seen("locate")[1]["id"], "error": "the owner has not allowed it (允许知道大概位置 is off)"}))
        self.peer.send("locate", jsonsig({}))
        await self.until(lambda: len(phone.seen("locate")) == 3)
        phone.send("sight", jsonsig({"id": phone.seen("locate")[2]["id"], "kind": "camera", "error": "a picture is not a location"}))
        phone.send("location", jsonsig({"id": phone.seen("locate")[2]["id"], "lat": 91, "lon": 0, "accuracy": 1}))
        await self.until(lambda: len(self.of("error")) == 4)
        self.assertEqual([e["error"] for e in self.of("error")[2:]], ["the owner has not allowed it (允许知道大概位置 is off)", "the face sent a location that is not {lat, lon, accuracy}"])
        self.assertEqual(len(self.of("location")), 1)

        for data in ({}, {"pattern": "double"}, {"pattern": "hard"}, {"pattern": "light", "x": 1}, "light"):
            self.peer.send("tap", jsonsig(data))
        await self.until(lambda: len(phone.seen("tap")) == 2 and len(self.of("error")) == 7)
        self.assertEqual(phone.seen("tap"), [{"pattern": "light"}, {"pattern": "double"}])
        self.assertTrue(all("`tap` takes" in e["error"] for e in self.of("error")[4:]))

        for data in ({"facing": "front"}, {}, {"facing": "up"}):
            self.peer.send("see", jsonsig(data))
        await self.until(lambda: len(phone.seen("see")) == 2 and len(self.of("error")) == 8)
        self.assertEqual([sorted(asked.items())[0] for asked in phone.seen("see")], [("facing", "front"), ("id", phone.seen("see")[1]["id"])])
        self.assertEqual(self.of("error")[7], {"error": '`see` takes {} or {"facing": "back" | "front"}', "request": {"see": {"facing": "up"}}})


class Guests(PetCase):
    """The people the Mindform invited itself: each with a key of their own, redeemed on the page `/join`; shown
    the Mindform wherever it is, and heard from their own places; and what only the owner does."""

    http = Mobile.http
    config = {"npub": nostr.npub(nostr.public_key(MIND))}

    def places(self):
        return self.of("places")

    async def invite(self, tier="acquaintance", uses=1, days=7, name="", via="", key=MIND, whole=False):
        """An invitation as the gate makes one: signed with the Mindform's key and entered in the register of the
        body. -> (its payload, its token: the short form of the page's link, or the whole `mindgate-invite://`)."""
        payload, token = invites.make_invite(key, "wss://relay.example", "aki", name, int(time.time() + days * 86400), uses)
        invites.Register(self.home).add(payload, tier, name, via)
        return payload, token if whole else invites.short_of(payload)

    async def join(self, token, name=None, status=200):
        body = {"token": token, **({"name": name} if name is not None else {})}
        got, headers, answer = await self.http("POST", "/join", body, key=None)
        self.assertEqual(got, status, answer)
        return answer

    async def guest(self, name="ann", tier="friend"):
        """Someone joins by an invitation: the key they were given."""
        _, token = await self.invite(tier=tier)
        return (await self.join(token, name))["key"]

    async def guest_face(self, key, name="page", able=False, place=None):
        """A face that holds a guest's key, patched: it is offered the Mindform's state and words wherever it is."""
        node = face_node(name, place, able)
        node.dial(self.url(key))
        self.open_faces.append(node)
        wanted = sorted(["express", "presence", "say", "skin", "state"])
        await self.until(lambda: node.conns and all(next(iter(node.conns)).subscribers(port) for port in ("text", "touch", "call")) and all(port in held(node) for port in wanted))
        return node

    async def test_an_invitation_is_redeemed_on_the_page_for_a_key_of_ones_own(self):
        made, token = await self.invite(tier="friend", via="bob")
        self.assertRegex(token, r"^[A-Za-z0-9_-]{43}\.[A-Za-z0-9_-]{86}$")  # the short form: the id and the signature

        status, headers, body = await self.http("GET", "/join", key=None)  # the page, without a key: the token is not sent to get it
        self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertEqual(body, (load("pet").WEB / "join.html").read_bytes())
        self.assertEqual((await self.http("GET", "/aki/join", key=None))[0], 200)  # behind a proxy that keeps its prefix
        self.assertEqual((await self.http("GET", "/join.js", key=None))[0], 200)

        about = await self.join(token)  # looked at: nothing is used
        self.assertEqual((about["mindform"], about["tier"], about["expires"], about["via"]), ("", "friend", made["expires_at"], "bob"))
        self.assertRegex(about["skin"], r"^[0-9a-f]{64}$")
        status, _, skin = await self.http("GET", "/skin", key=token)  # the invitation shows the look of the one who invites
        self.assertEqual((status, skin["hash"]), (200, about["skin"]))
        self.assertEqual((await self.http("GET", "/glance", key=token))[0], 401)  # and nothing else
        self.assertEqual(self.of("joined"), [])
        self.assertEqual(invites.Register(self.home).read()[made["id"]]["used"], 0)

        for name in ("", "   ", "owner", "Owner", "x" * 33, "a\x00b", 5):
            self.assertEqual((await self.join(token, name, status=400))["field"], "name", name)
        answer = await self.join(token, "  安  ann ")
        self.assertEqual((answer["who"], answer["tier"], answer["mindform"]), ("安 ann", "friend", ""))
        self.assertRegex(answer["place"], r"^guest:[0-9a-f]{8}$")  # a name that cannot be part of the name of a place
        self.assertRegex(answer["key"], r"^g1\.[A-Za-z0-9_-]{43}$")
        await self.until(lambda: self.of("joined"))
        self.assertEqual(self.of("joined"), [{"who": "安 ann", "tier": "friend", "invite": made["id"], "place": answer["place"], "via": "bob"}])
        self.assertEqual((await self.join(token, "bob", status=403))["reason"], "used up")  # one use

        entry = invites.Register(self.home).read()[made["id"]]  # the use is in the register the gate reads too
        self.assertEqual((entry["used"], [(b["who"], b["where"]) for b in entry["by"]]), (1, [("安 ann", "web")]))
        kept = json.loads((Path(self.data) / "guests.json").read_text())  # the key itself is nowhere on disk
        self.assertEqual(sorted(kept["guests"]["安 ann"]), ["by", "created", "hash", "place", "tier", "via"])
        self.assertEqual((kept["guests"]["安 ann"]["by"], kept["guests"]["安 ann"]["via"]), (f"invite:{made['id']}", "bob"))
        for file in [*Path(self.data).iterdir(), *invites.Register(self.home).folder.iterdir()]:
            if file.is_file():
                self.assertNotIn(answer["key"], file.read_text(errors="replace"), file.name)
                self.assertNotIn(made["sig"], file.read_text(errors="replace"), file.name)  # nor is the invitation: the register keeps no signature
                self.assertEqual(file.stat().st_mode & 0o077, 0, file.name)

        face = await self.guest_face(answer["key"])  # the key works, as the key of a face
        self.assertEqual(face.seen("presence")[-1]["here"], None)

        whole, long = await self.invite(tier="acquaintance", whole=True)  # the whole token, as a Nostr client is given it, opens the page too
        self.assertTrue(long.startswith("mindgate-invite://"))
        self.assertEqual((await self.join(long, "cy"))["tier"], "acquaintance")

    async def test_the_module_has_no_key_of_the_mindform_and_makes_no_invitation(self):
        environ = Path(f"/proc/{self.proc.pid}/environ").read_bytes()
        self.assertNotIn(b"MINDFORM_NSEC", environ)
        self.assertNotIn(nostr.nsec(MIND).encode(), environ)
        self.assertFalse((Path(self.data) / "invite.key").exists())
        self.peer.send("invite", jsonsig({"tier": "friend"}))  # what made one before: the Mindform is told where they are made
        await self.until(lambda: self.of("error"))
        self.assertIn("pb emit gate card", self.of("error")[-1]["error"])
        self.assertEqual(self.of("error")[-1]["request"], {"invite": {"tier": "friend"}})
        self.assertEqual(invites.Register(self.home).read(), {})
        self.assertNotIn("invite", self.peer.conns and next(iter(self.peer.conns)).peer_outputs)

    @settings(config={"fail_limit": 0})
    async def test_invitations_that_invite_no_one(self):
        made, token = await self.invite()
        head, sig = token.split(".")
        other = nostr.generate_key()  # another key signs the same invitation: its signature is not the Mindform's
        forged = invites.short_of({**made, "sig": nostr.schnorr_sign(other, invites.invite_digest(made)).hex()})
        elsewhere, _ = invites.make_invite(other, "", "eve", "", made["expires_at"], 1)  # a whole token of another key, for an id of ours
        whole = invites.token_of({**elsewhere, "id": made["id"]})
        resigned = {**made, "issuer_npub": nostr.npub(nostr.public_key(other)), "max_uses": 50}
        resigned["sig"] = nostr.schnorr_sign(other, invites.invite_digest(resigned)).hex()  # well signed, by someone else, for our id
        unknown, _ = invites.make_invite(MIND, "", "aki", "", made["expires_at"], 1)  # ours, but never entered in the register
        for bad in (forged, whole, invites.token_of(resigned), invites.short_of(unknown), invites.token_of(unknown), f"{head}.{sig[:-2]}AA", head, f"{head}.", made["id"], "", "nonsense", "x" * 5000):
            self.assertEqual((await self.http("POST", "/join", {"token": bad, "name": "ann"}, key=None))[0] in (403, 413), True, bad[:40])
        self.assertEqual((await self.join(forged, "ann", status=403))["reason"], "unknown")
        self.assertEqual(invites.Register(self.home).read()[made["id"]]["used"], 0)
        self.assertEqual((await self.http("POST", "/join", {"name": "ann"}, key=None))[0], 400)
        self.assertEqual((await self.http("POST", "/join", b"{not json", key=None))[0], 400)
        self.assertEqual((await self.http("POST", "/join", b"x" * 5000, key=None))[0], 413)
        self.assertEqual((await self.http("PUT", "/join", {}, key=None))[0], 405)

        invites.Register(self.home).revoke(made["id"][:6])  # taken back, as the gate does
        self.assertEqual((await self.join(token, status=403))["reason"], "revoked")
        self.assertEqual((await self.join(token, "ann", status=403))["reason"], "revoked")

        _, short = await self.invite(days=1.2 / 86400)
        await asyncio.sleep(1.3)
        self.assertEqual((await self.join(short, "ann", status=403))["reason"], "expired")

        _, twice = await self.invite(uses=2, tier="friend")
        await self.join(twice, "ann")
        self.assertEqual((await self.join(twice, "ANN", status=409))["field"], "name")  # taken, whatever the case: not used up by it
        await self.join(twice, "bob")
        self.assertEqual((await self.join(twice, "cy", status=403))["reason"], "used up")
        self.assertEqual([j["who"] for j in self.of("joined")], ["ann", "bob"])

        fixed, named = await self.invite(name="dee", tier="friend")  # an invitation for one person, by name
        self.assertEqual((await self.join(named))["name"], "dee")
        self.assertEqual((await self.join(named, "someone else"))["who"], "dee")

        master, owners = await self.invite(tier="master")  # the owner's: redeemed over Nostr with the owner's signature, on no page
        self.assertEqual((await self.join(owners, "eve", status=403))["reason"], "unknown")

        self.peer.send("guests", jsonsig({"list": True}))
        await self.until(lambda: self.of("guests") and self.of("guests")[-1]["event"] == "list")
        listed = self.of("guests")[-1]["invites"]
        self.assertEqual([i["state"] for i in listed], ["revoked", "expired", "used up", "used up", "open"])
        self.assertEqual([(b["who"], b["where"]) for b in listed[2]["by"]], [("ann", "web"), ("bob", "web")])
        self.assertTrue(all("payload" not in i for i in listed))
        self.assertEqual(self.of("joined")[-1]["who"], "dee")
        self.assertEqual(len(self.of("joined")), 3)

    async def test_a_guest_is_heard_from_their_own_place_and_hears_the_mindform(self):
        desk = await self.face(place="mac")  # the owner's: the Mindform is here
        phone = await self.face(place="phone", here=False)  # the owner's, elsewhere
        ann = await self.guest_face(await self.guest("ann"), place="mac")  # whatever place it says: it is at ann's
        self.assertEqual(offered(ann), ["digest", "express", "presence", "say", "skin", "state"])  # no letters, nothing to walk or look with
        self.assertEqual(ann.seen("presence")[-1]["here"], "mac")
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 3)
        report = self.places()[-1]
        self.assertEqual(report["here"], "mac")
        self.assertEqual([(p["place"], p.get("who"), p.get("tier")) for p in report["places"]], [("guest:ann", "ann", "friend"), ("mac", None, None), ("phone", None, None)])

        self.state("idle")
        self.peer.send("say", text("大家好"))
        self.peer.send("express", text("happy"))
        await self.until(lambda: ann.seen("say") == ["大家好"] and ann.seen("express") == ["happy"] and desk.seen("say") == ["大家好"])
        self.assertEqual(ann.seen("state")[-1]["status"], "idle")
        self.assertEqual(phone.seen("say"), [])  # the owner's face elsewhere: as before

        ann.send("text", text(" 你好呀 "))
        ann.send("touch", jsonsig({"kind": "pet", "seconds": 1.5}))
        phone.send("text", text("from the owner's phone"))  # dropped, as before: the Mindform is not there
        desk.send("text", text("主人说"))
        await self.until(lambda: len(self.of("text")) == 2 and self.of("touch"))
        texts = [(signal.type, signal.data) for name, signal in self.got if name == "text"]
        self.assertEqual(texts, [("application/json", {"text": "你好呀", "place": "guest:ann", "who": "ann", "tier": "friend"}), ("text/plain", "主人说")])
        self.assertEqual(self.of("touch"), [{"kind": "pet", "seconds": 1.5, "place": "guest:ann", "who": "ann", "tier": "friend"}])
        ann.send("call", jsonsig({}))
        await self.until(lambda: self.of("call"))
        self.assertEqual(self.of("call"), [{"place": "guest:ann", "who": "ann", "tier": "friend"}])

        # to one alone
        bob = await self.guest_face(await self.guest("bob", tier="acquaintance"), name="bobs")
        self.peer.send("tell", jsonsig({"to": "ann", "text": "只对你说"}))
        self.peer.send("tell", jsonsig({"to": "owner", "text": "只对主人说"}))
        await self.until(lambda: ann.seen("say")[-1] == "只对你说" and desk.seen("say")[-1] == "只对主人说")
        await asyncio.sleep(0.2)
        self.assertEqual((bob.seen("say"), ann.seen("say"), desk.seen("say")), ([], ["大家好", "只对你说"], ["大家好", "只对主人说"]))
        for bad in ({"to": "cy", "text": "x"}, {"to": "ann"}, {"text": "x"}):
            before = len(self.of("error"))
            self.peer.send("tell", jsonsig(bad))
            await self.until(lambda: len(self.of("error")) > before)
        await bob.close()
        before = len(self.of("error"))
        self.peer.send("tell", jsonsig({"to": "bob", "text": "在吗"}))
        await self.until(lambda: len(self.of("error")) > before)
        self.assertIn("nobody heard", self.of("error")[-1]["error"])

    async def test_a_guest_does_not_bring_the_mindform_and_is_gone_to_for_looking(self):
        key = await self.guest("ann")
        ann = await self.guest_face(key, able=True)
        await self.until(lambda: self.places())
        self.assertEqual(self.places()[-1]["here"], None)  # a guest's face does not bring it: nobody's desk is taken
        self.assertEqual(ann.seen("presence")[-1]["here"], None)
        self.state("awake")
        ann.send("text", text("在吗"))  # and still she sees it and talks to it
        self.peer.send("say", text("在"))
        await self.until(lambda: self.of("text") and ann.seen("say") == ["在"])
        self.assertEqual(self.of("text")[-1]["who"], "ann")
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: self.of("error"))
        self.assertIn("no place", self.of("error")[-1]["error"])

        self.peer.send("go", jsonsig({"place": "guest:ann"}))  # it goes there: to walk and to look, where her face can and she allows
        await self.until(lambda: self.places()[-1]["here"] == "guest:ann")
        await self.until(lambda: "look" in held(ann) and "see" in held(ann) and "move" in held(ann))
        self.assertEqual(offered(ann), ["digest", "express", "look", "move", "presence", "said", "say", "see", "skin", "state"])  # never the letters
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: ann.seen("look"))
        ann.send("sight", jsonsig({"id": ann.seen("look")[-1]["id"], "kind": "screen", "jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 4, "h": 3}))
        await self.until(lambda: self.of("sight"))
        self.assertEqual((self.of("sight")[-1]["kind"], self.of("sight")[-1]["place"]), ("screen", "guest:ann"))

        # only the owner sends it away; the letters and showing a photo are the owner's too
        ann.send("send_off", jsonsig({}))
        ann.send("read", jsonsig({"id": "l1"}))
        ann.send("show", jsonsig({"jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 4, "h": 3}))
        ann.send("text", text("还在"))
        await self.until(lambda: len(self.of("text")) == 2)
        await asyncio.sleep(0.3)
        self.assertEqual((self.places()[-1]["here"], self.of("sent_off"), len(self.of("sight"))), ("guest:ann", [], 1))

        owner = await self.face(place="mac", here=False)  # the owner's face comes: the Mindform is where it went
        self.assertEqual(owner.seen("presence")[-1]["here"], "guest:ann")
        await ann.close()  # her place goes with her face, and the Mindform is at no place
        await self.until(lambda: self.places()[-1]["here"] is None)

    async def test_over_http_a_guest_has_the_look_and_nothing_more(self):
        key = await self.guest("ann")
        self.assertEqual((await self.http("GET", "/skin", key=key))[0], 200)
        self.assertEqual((await self.http("GET", "/skin", key=key, by="query"))[0], 200)
        self.assertEqual((await self.http("GET", "/glance?place=guest:ann", key=key))[0], 403)
        self.assertEqual((await self.http("POST", "/act", {"place": "mac", "input": "send_off"}, key=key))[0], 403)
        self.assertEqual((await self.http("POST", "/act", {"place": "mac", "input": "text", "data": "x"}, key=key))[0], 403)
        self.assertEqual((self.of("text"), self.places()), ([], []))
        with self.assertRaises(Exception):  # the owner's face does not take a guest's place
            await asyncio.wait_for(self.face(place="guest:ann"), 1.5)

    async def test_the_mindform_takes_a_key_back_and_changes_a_tier(self):
        key, other = await self.guest("ann", tier="acquaintance"), await self.guest("bob")
        ann, bob = await self.guest_face(key), await self.guest_face(other, name="bobs")
        self.peer.send("guests", jsonsig({"list": True}))
        await self.until(lambda: self.of("guests"))
        listed = self.of("guests")[-1]
        self.assertEqual(listed["event"], "list")
        self.assertEqual([(g["name"], g["tier"], g["place"], g["connected"]) for g in listed["guests"]], [("ann", "acquaintance", "guest:ann", 1), ("bob", "friend", "guest:bob", 1)])
        self.assertTrue(all("hash" not in g and g["by"].startswith("invite:") and g["created"] <= time.time() for g in listed["guests"]))
        self.assertEqual(len(listed["invites"]), 2)

        self.peer.send("guests", jsonsig({"tier": "friend", "name": "ann"}))
        await self.until(lambda: self.of("guests")[-1] == {"event": "tier", "name": "ann", "tier": "friend"})
        ann.send("text", text("hi"))
        await self.until(lambda: self.of("text"))
        self.assertEqual(self.of("text")[-1]["tier"], "friend")

        self.peer.send("guests", jsonsig({"revoke": "ann"}))
        await self.until(lambda: self.of("guests")[-1] == {"event": "revoked", "name": "ann"})
        await self.until(lambda: not any(not conn.closed and conn.peer_id for conn in ann.conns))  # disconnected at once
        await ann.close()
        base = f"ws://127.0.0.1:{self.face_port}"
        for _ in range(8):  # the key is refused from now on; it was a real one, so it is not counted as a guess
            self.assertEqual(await Pet.refused(self, self.url(key)), 401)
        self.assertEqual((await self.http("GET", "/skin", key=key))[0], 401)
        self.assertEqual((await self.http("GET", "/skin", key=other))[0], 200)  # nobody waits
        bob.send("text", text("still here"))
        await self.until(lambda: len(self.of("text")) == 2)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 1)
        self.assertEqual(self.places()[-1]["places"][0]["who"], "bob")

        for bad in ({"revoke": "ann"}, {"tier": "master", "name": "bob"}, {"tier": "friend", "name": "nobody"}, {}, {"list": False}):
            before = len(self.of("error"))
            self.peer.send("guests", jsonsig(bad))
            await self.until(lambda: len(self.of("error")) > before)
            self.assertEqual(self.of("error")[-1]["request"], {"guests": bad})

        await self.stop_module()  # the guests are kept across a restart of the module
        await self.start_module()
        again = await self.guest_face(other, name="bobs")
        again.send("text", text("back"))
        await self.until(lambda: self.of("text") and self.of("text")[-1]["text"] == "back")
        self.assertEqual(await Pet.refused(self, self.url(key)), 401)

    async def test_a_guest_who_sends_too_much_is_not_passed_on(self):
        ann = await self.guest_face(await self.guest("ann"))
        for index in range(40):
            ann.send("text", text(f"line {index}"))
        await self.until(lambda: len(self.of("text")) >= 30)
        await asyncio.sleep(0.4)
        self.assertEqual([t["text"] for t in self.of("text")], [f"line {index}" for index in range(30)])


class Door(PetCase):
    """Wrong keys are counted by where they come from; behind a proxy, by what the proxy says."""

    http = Mobile.http

    async def wrong(self, times, **headers):
        for _ in range(times):
            self.assertEqual((await self.http("GET", "/skin", key="wrong", headers=headers))[0], 401)

    @settings(config={"fail_limit": 3})
    async def test_wrong_keys_make_an_address_wait_twice_as_long_each_time(self):
        self.assertEqual((await self.http("GET", "/skin", key=None))[0], 401)  # no key at all is no guess
        self.assertEqual((await self.http("GET", "/index.html", key=None))[0], 200)
        await self.wrong(2)
        self.assertEqual((await self.http("GET", "/skin"))[0], 200)  # under the limit nobody waits
        await self.wrong(1)  # the third
        status, headers, body = await self.http("GET", "/skin")  # the right key waits too: who is behind an address is not known
        self.assertEqual((status, headers["Retry-After"], body["retry_after"]), (429, "1", 1))
        self.assertEqual(await Pet.refused(self, self.url()), 429)  # a face's handshake as well
        self.assertEqual((await self.http("POST", "/join", {"token": "v1.x.y"}, key=None))[0], 429)
        self.assertEqual((await self.http("POST", "/act", {"place": "phone", "input": "call"}))[0], 429)
        self.assertEqual((await self.http("GET", "/index.html", key=None))[0], 200)  # the page itself holds no secret
        self.assertEqual((await self.http("GET", "/join", key=None))[0], 200)
        await asyncio.sleep(1.1)
        self.assertEqual((await self.http("GET", "/skin"))[0], 200)
        face = await self.face(place="mac")
        self.assertEqual(face.seen("presence")[-1]["here"], "mac")
        self.assertEqual(await Pet.refused(self, self.url("wrong")), 401)  # the fourth: two seconds
        status, headers, _ = await self.http("GET", "/skin")
        self.assertEqual((status, headers["Retry-After"]), (429, "2"))
        face.send("text", text("still connected"))  # who is connected stays
        await self.until(lambda: self.of("text") == ["still connected"])

    @settings(config={"fail_limit": 2, "fail_seconds": 1})
    async def test_an_invitation_that_is_not_ours_is_a_wrong_key_and_the_wait_has_an_end(self):
        for _ in range(2):
            self.assertEqual((await self.http("POST", "/join", {"token": "v1.abcdefghijkl.AAAAAAAAAAAAAAAAAAAA", "name": "ann"}, key=None))[0], 403)
        self.assertEqual((await self.http("POST", "/join", {"token": "v1.abcdefghijkl.AAAAAAAAAAAAAAAAAAAA"}, key=None))[0], 429)
        for _ in range(3):  # however many more: never longer than fail_seconds
            await asyncio.sleep(1.1)
            await self.wrong(1)
            self.assertEqual((await self.http("GET", "/skin"))[1]["Retry-After"], "1")
        await asyncio.sleep(1.1)
        self.assertEqual((await self.http("GET", "/skin"))[0], 200)

    @settings(config={"fail_limit": 2, "trusted_proxies": ["127.0.0.0/8", "10.0.0.1", "not an address"]})
    async def test_behind_a_trusted_proxy_the_address_is_what_it_forwards(self):
        await self.wrong(2, **{"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "203.0.113.9"}))[0], 429)
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "198.51.100.7"}))[0], 200)  # someone else
        self.assertEqual((await self.http("GET", "/skin"))[0], 200)  # the proxy itself
        # what the client wrote before the proxy's own entry is not believed: the last address that is not a proxy counts
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "198.51.100.7, 203.0.113.9"}))[0], 429)
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "203.0.113.9, 198.51.100.7"}))[0], 200)
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "198.51.100.7, 203.0.113.9, 10.0.0.1"}))[0], 429)  # through two of ours
        await self.face(place="mac")  # a handshake without the header: the proxy's own address, which does not wait
        # IPv6: a host has a whole /64
        await self.wrong(2, **{"X-Forwarded-For": "2001:db8:1:2::1"})
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "2001:db8:1:2:ffff::9"}))[0], 429)
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "2001:db8:1:3::1"}))[0], 200)

    @settings(config={"fail_limit": 2})
    async def test_without_trusted_proxies_the_header_is_not_believed(self):
        await self.wrong(2, **{"X-Forwarded-For": "203.0.113.9"})  # anyone can write the header
        self.assertEqual((await self.http("GET", "/skin", headers={"X-Forwarded-For": "198.51.100.7"}))[0], 429)
        self.assertEqual((await self.http("GET", "/skin"))[0], 429)


class PetWithoutKey(PetCase):
    key = ""

    async def test_no_listener_for_faces_without_the_key(self):
        await asyncio.sleep(0.3)
        for url in (f"ws://127.0.0.1:{self.face_port}/", f"ws://127.0.0.1:{self.face_port}/?key="):
            with self.assertRaises(OSError):
                async with websockets.connect(url, subprotocols=["patchbay.v1"]):
                    pass
        self.peer.send("express", text("angry"))  # the side toward the Mindform works all the same
        await self.until(lambda: self.of("error"))
        self.assertIsNone(self.proc.poll())


if __name__ == "__main__":
    unittest.main()
