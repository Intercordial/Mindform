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

from patchbay import Node, Port, jsonsig, text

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
AWAY = ["presence", "skin"]  # what a face where the Mindform is not is offered: where it is, and its look
FACE_OUTPUTS = ("text", "touch", "read", "call", "send_off", "where", "sight")


def face_node(name="face", place=None, able=False):
    """A face: a node with the ports README.md gives it, at `place` (none said: its node ID is its place); `able`:
    one that can also walk and take pictures (move, look, see). What it receives is in `node.got`, as (input, data)."""
    node = Node(
        name,
        inputs=[Port(port, ["text/plain" if port in ("say", "express") else "application/json"]) for port in FACE_INPUTS + (ABLE_INPUTS if able else ())],
        outputs=[Port(port, ["text/plain" if port == "text" else "application/json"]) for port in FACE_OUTPUTS],
        hello_extra={"x-place": place} if place is not None else None,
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
        self.secrets = {"PET_KEY": self.key, "MINDFORM_HOME": str(self.home)}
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

    async def face(self, url=None, name="face", place=None, here=True, able=False):
        """Connect a face, and wait until it is patched in both directions: where the Mindform is, it holds a
        subscription to every output of the module; elsewhere, to `presence` alone."""
        node = face_node(name, place, able)
        node.dial(url or self.url())
        self.open_faces.append(node)

        def patched():
            conn = next(iter(node.conns), None)
            if conn is None or not all(conn.subscribers(port) for port in ("text", "touch", "read", "call")):
                return False
            inputs = FACE_INPUTS + (ABLE_INPUTS if able else ())
            return bool(node.seen("presence")) and held(node) == (sorted(inputs) if here else AWAY)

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
        face = await self.face(place="mbp")
        toward_face = next(iter(face.conns))
        self.assertEqual(toward_face.peer_id, "pet")
        self.assertEqual((sorted(toward_face.peer_inputs), sorted(toward_face.peer_outputs)), (sorted(FACE_OUTPUTS), sorted(FACE_INPUTS + ABLE_INPUTS)))
        self.assertEqual({name for name, port in toward_face.peer_outputs.items() if port.retain}, {"letters", "presence", "skin", "state"})
        elsewhere = await self.face(place="phone", here=False)  # the Mindform is at mbp: the phone is offered presence and the look
        self.assertEqual(offered(elsewhere), AWAY)
        toward_mind = next(iter(self.peer.conns))
        self.assertEqual(toward_mind.peer_id, "pet")
        self.assertEqual(
            (sorted(toward_mind.peer_inputs), sorted(toward_mind.peer_outputs)),
            (["express", "go", "letters", "look", "move", "say", "see", "state"], ["call", "error", "places", "read", "sent_off", "sight", "text", "touch", "where"]),
        )
        self.assertEqual({name for name, port in toward_mind.peer_outputs.items() if port.retain}, {"places", "where"})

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
        """A face at mbp, where the Mindform is, and one at the phone; once the Mindform has heard of both."""
        desk = await self.face(name="pet-face", place="mbp")
        phone = await self.face(name="pet-face", place="phone", here=False)
        await self.until(lambda: self.places() and len(self.places()[-1]["places"]) == 2)
        return desk, phone

    async def test_the_first_place_to_come_is_where_the_mindform_is(self):
        await asyncio.sleep(0.5)
        self.assertEqual(self.places(), [])  # nothing to tell before the first face
        desk, phone = await self.two_places()
        self.assertEqual(desk.seen("presence")[-1], {"here": "mbp", "name": ""})
        self.state("awake")
        await self.until(lambda: phone.seen("presence")[-1] == {"here": "mbp", "name": "tester"})  # the Mindform's name
        report = self.places()[-1]
        self.assertEqual((report["here"], [p["place"] for p in report["places"]]), ("mbp", ["mbp", "phone"]))
        self.assertTrue(all(sorted(p) == ["place", "since"] and 0 < p["since"] <= time.time() for p in report["places"]))

        # only where the Mindform is: its state, its words and expressions, its look
        self.peer.send("say", text("你好"))
        self.peer.send("express", text("happy"))
        await self.until(lambda: desk.seen("say") == ["你好"] and desk.seen("express") == ["happy"] and desk.seen("state")[-1]["status"] == "awake")
        await asyncio.sleep(0.2)
        self.assertEqual({name for name, _ in phone.got}, {"presence", "skin"})  # the look, to draw the place it is not at
        self.assertEqual(offered(phone), AWAY)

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
        self.assertEqual(phone.seen("letters")[-1], {"letters": [letter]})
        self.assertEqual(phone.seen("skin")[-1]["hash"], desk.seen("skin")[-1]["hash"])
        self.assertEqual(phone.seen("presence")[-1]["here"], "phone")
        await self.until(lambda: held(desk) == AWAY and desk.seen("presence")[-1]["here"] == "phone")
        self.assertEqual(offered(desk), AWAY)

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
        self.assertEqual(self.of("error")[0], {"error": "there is no place 'watch' (the places: mbp, phone)", "request": {"place": "watch"}, "places": ["mbp", "phone"]})
        self.assertTrue(all("go" in error["error"] for error in self.of("error")[1:]))
        await asyncio.sleep(0.3)
        self.assertEqual(len(self.places()), reports + 2)

    async def test_the_places_settle_and_a_place_left_is_left_for_the_mindform_to_decide(self):
        desk = await self.face(place="mbp")
        await self.until(lambda: self.places())
        self.assertEqual([p["place"] for p in self.places()[0]["places"]], ["mbp"])
        phone = await self.face(place="phone", here=False)
        await self.until(lambda: len(self.places()) == 2)
        await desk.close()
        desk = await self.face(place="mbp")  # a face that comes back at once has not gone
        await asyncio.sleep(0.6)
        self.assertEqual(len(self.places()), 2)

        await desk.close()  # no face at mbp for settle_seconds: the Mindform is at no place, and stays so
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
        self.assertEqual(desk.seen("presence")[-1]["here"], "mbp")  # the module does not move the Mindform
        desk.send("touch", jsonsig({"kind": "pet", "seconds": 1}))
        await self.until(lambda: self.of("touch"))
        self.peer.send("go", jsonsig({"place": "phone"}))
        await self.until(lambda: self.places()[-1]["here"] == "phone")
        contact = {p["place"]: p.get("last_contact") for p in self.places()[-1]["places"]}
        self.assertTrue(0 < contact["phone"] <= contact["mbp"] <= time.time())

    @settings(config={"settle_seconds": 1})
    async def test_a_place_that_comes_and_goes_before_it_settles_is_never_told_of(self):
        desk = await self.face(place="mbp")
        await self.until(lambda: self.places())
        reports = len(self.places())
        blink = await self.face(place="mbp-darkwake", here=False)  # a Mac that wakes in the dark, for less than settle_seconds
        await blink.close()
        await asyncio.sleep(2.5)  # past both the settle of its coming and that of its going
        self.assertEqual(len(self.places()), reports)  # neither "here" nor "gone": it never woke the Mindform
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["mbp"])
        self.peer.send("go", jsonsig({"place": "mbp-darkwake"}))  # and it is no place to go to
        await self.until(lambda: self.of("error"))
        self.assertEqual(self.of("error")[0]["places"], ["mbp"])
        phone = await self.face(place="phone", here=False)  # a place that stays is told of as ever
        await self.until(lambda: len(self.places()) == reports + 1, seconds=3)
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["mbp", "phone"])
        self.assertTrue(desk.conns and phone.conns)

    async def test_a_place_that_has_just_come_can_be_gone_to_and_one_that_calls_is_reported_at_once(self):
        self.config = {**self.config, "settle_seconds": 3}
        await self.stop_module()
        self.got.clear()
        await self.start_module()
        desk = await self.face(place="pet-face")
        await self.until(lambda: self.places())  # the first report waits 2 seconds at most
        renamed = await self.face(place="MBP", here=False)  # the owner renamed the place: a new face, and settle_seconds to wait
        await asyncio.sleep(0.3)
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["pet-face"])
        renamed.send("call", jsonsig({}))
        await self.until(lambda: self.of("call"))
        self.assertEqual(self.of("call"), [{"place": "MBP"}])
        self.assertEqual([p["place"] for p in self.places()[-1]["places"]], ["MBP", "pet-face"])  # with the call, not 3 s later
        await desk.close()  # the old name: gone after settle_seconds, as ever
        self.peer.send("go", jsonsig({"place": "MBP"}))
        await self.until(lambda: self.places()[-1]["here"] == "MBP")
        await self.until(lambda: [p["place"] for p in self.places()[-1]["places"]] == ["MBP"], seconds=6)
        self.assertEqual(self.of("error"), [])

    async def test_sent_off_from_where_it_is(self):
        desk, phone = await self.two_places()
        self.state("awake")
        phone.send("send_off", jsonsig({}))  # from where it is not: nothing to send away
        await asyncio.sleep(0.3)
        self.assertEqual((self.of("sent_off"), self.places()[-1]["here"]), ([], "mbp"))
        reports = len(self.places())
        desk.send("send_off", jsonsig({}))
        await self.until(lambda: self.of("sent_off"))
        self.assertEqual(self.of("sent_off"), [{"place": "mbp", "by": "owner"}])
        self.assertEqual(self.places()[reports]["here"], None)  # at once, before the send-off
        await self.until(lambda: desk.seen("presence")[-1]["here"] is None and phone.seen("presence")[-1]["here"] is None)
        await self.until(lambda: held(desk) == AWAY)
        self.assertEqual(json.loads((Path(self.data) / "sent-off.json").read_text()), {"place": "mbp"})

        # a face that comes back to that place does not bring it back; one at another place does
        await desk.close()
        desk = await self.face(place="mbp", here=False)
        await asyncio.sleep(0.5)
        self.assertEqual((desk.seen("presence")[-1]["here"], self.places()[-1]["here"]), (None, None))
        # nor after the module restarts (the phone is closed: it would be the first to come, at another place)
        await phone.close()
        await desk.close()
        await self.stop_module()
        self.got.clear()
        await self.start_module()
        desk = await self.face(place="mbp", here=False)
        await self.until(lambda: self.places())
        self.assertEqual(self.places()[-1]["here"], None)
        desk.send("call", jsonsig({}))  # it is called back there: the Mindform decides
        await self.until(lambda: self.of("call"))
        self.assertEqual(self.places()[-1]["here"], None)
        self.peer.send("go", jsonsig({"place": "mbp"}))
        await self.until(lambda: self.places()[-1]["here"] == "mbp")
        self.assertFalse((Path(self.data) / "sent-off.json").exists())  # it has come back: forgotten

    async def test_after_a_send_off_another_place_that_comes_brings_it(self):
        desk = await self.face(place="mbp")
        await self.until(lambda: self.places())
        desk.send("send_off", jsonsig({}))
        await self.until(lambda: self.of("sent_off"))
        phone = await self.face(place="phone")  # the first face to come, at another place
        await self.until(lambda: self.places()[-1]["here"] == "phone")
        self.assertEqual(phone.seen("presence")[-1]["here"], "phone")
        self.assertFalse((Path(self.data) / "sent-off.json").exists())

    async def test_a_module_that_stops_tells_the_faces_the_mindform_has_left(self):
        face = await self.face(place="mbp")
        await self.stop_module()
        await self.until(lambda: face.seen("presence")[-1]["here"] is None)


class Letters(PetCase):
    """The letters are the kernel's: the module gives them to the place where the Mindform is, and tells the kernel
    when one is opened."""

    LETTER = {"id": "l1", "title": "一封信", "body": "正文", "time": 1.5, "read": None}

    @staticmethod
    def letters(face):
        """The letters as the face has them now: the last `letters` signal."""
        return face.seen("letters")[-1]["letters"] if face.seen("letters") else None

    async def test_the_letters_reach_the_place_where_the_mindform_is(self):
        desk = await self.face(place="mbp")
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
        desk, other = await self.face(place="mbp"), await self.face(place="mbp")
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
        face = await self.face(place="mbp")
        face.send("read", jsonsig({"id": "l1"}))  # from what the face kept, before the module has the letters
        face.send("read", jsonsig({"id": "gone"}))
        await asyncio.sleep(0.3)
        self.assertEqual(self.of("read"), [])
        self.peer.send("letters", jsonsig({"letters": [self.LETTER]}))
        await self.until(lambda: self.of("read"))
        await asyncio.sleep(0.3)
        self.assertEqual([read["id"] for read in self.of("read")], ["l1"])

    async def test_a_letter_opened_while_the_kernel_is_away_is_told_when_it_returns(self):
        face = await self.face(place="mbp")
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
        desk = await self.face(place="mbp", able=True)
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
        self.assertEqual(self.of("where"), [{"place": "mbp", **self.where(10, 20.5, by="move")}])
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
        desk = await self.face(place="mbp", able=True)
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
        desk = await self.face(place="mbp", able=True)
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
        self.assertEqual(self.of("where"), [{"place": "mbp", **tucked}])  # its own move: at once
        desk.send("where", jsonsig(dict(tucked, peek="sideways")))  # malformed: dropped
        desk.send("where", jsonsig(dict(tucked, peek=None, by="drag")))  # out at the same place: a change, in its time
        await self.until(lambda: len(self.of("where")) == 2)
        self.assertEqual([(w["peek"], w["by"]) for w in self.of("where")], [("left", "move"), (None, "drag")])

    async def test_a_face_that_cannot_and_a_place_that_is_not_here(self):
        phone = await self.face(place="phone")  # a phone's page: it takes no move, look or see
        desk = await self.face(place="mbp", here=False, able=True)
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
        desk = await self.face(place="mbp", able=True)
        self.peer.send("look", jsonsig({}))
        await self.until(lambda: desk.seen("look"))
        asked = desk.seen("look")[0]
        self.assertRegex(asked["id"], r"^look\d+$")
        desk.send("sight", jsonsig({"id": asked["id"], "kind": "screen", "jpeg": base64.b64encode(JPEG_BLOB).decode(), "w": 1600, "h": 1000}))
        await self.until(lambda: self.of("sight"))
        sight = self.of("sight")[0]
        self.assertEqual((sight["kind"], sight["w"], sight["h"], sight["place"]), ("screen", 1600, 1000, "mbp"))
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
        self.assertEqual(self.of("error")[2], {"error": "no picture came from the face at mbp within 1 seconds", "request": {"look": {}}})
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
