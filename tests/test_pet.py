"""The pet module: its side toward the Mindform, its side toward the faces, and the skin between them."""

import asyncio
import base64
import json
import os
import struct
import tempfile
import unittest
import urllib.parse
import zlib
from pathlib import Path

import websockets

from test_modules import ModuleCase, load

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


def face_node(name="face"):
    """A face: a node with the ports README.md gives it. What it receives is in `node.got`, as (input, data)."""
    node = Node(
        name,
        inputs=[Port("state", ["application/json"]), Port("say", ["text/plain"]), Port("express", ["text/plain"]), Port("skin", ["application/json"])],
        outputs=[Port("text", ["text/plain"]), Port("touch", ["application/json"])],
    )
    node.got = []
    node.on_hello = lambda conn: conn.patch_same_name()
    node.on_signal = lambda conn, input_id, signal, meta: node.got.append((input_id, signal.data))
    node.seen = lambda input_id: [data for name, data in node.got if name == input_id]
    return node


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

    def test_the_manifest_is_checked(self):
        self.refused("format", lambda spec: spec.update(format=2))
        self.refused("format", lambda spec: spec.pop("format"))
        self.refused("cell", lambda spec: spec.update(cell=[4]))
        self.refused("scale", lambda spec: spec.update(scale=1.5))
        self.refused("touch", lambda spec: spec.update(touch=[1, 2, 3]))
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


class PetCase(ModuleCase):
    """The module with a skin of its own in a body of its own. `self.peer` stands for the Mindform's node."""

    module = "pet"
    key = KEY

    async def start_module(self):
        if not hasattr(self, "home"):
            self.home = Path(tempfile.mkdtemp(prefix="mindform-pet-"))
            self.folder = self.home / "modules" / "pet" / "skin"
            write_skin(self.folder)
        self.face_port = self.port + 1000
        self.config = {"face_listen": f"127.0.0.1:{self.face_port}", "skin": "modules/pet/skin", "poll_seconds": 0.1, "settle_seconds": 0.2}
        self.secrets = {"PET_KEY": self.key, "MINDFORM_HOME": str(self.home)}
        await super().start_module()

    def url(self, key=KEY):
        return f"ws://127.0.0.1:{self.face_port}/?key={urllib.parse.quote(key, safe='')}"

    async def face(self, url=None, name="face"):
        """Connect a face, and wait until it is patched in both directions."""
        node = face_node(name)
        node.dial(url or self.url())
        self.addAsyncCleanup(node.close)

        def patched():
            conn = next(iter(node.conns), None)
            return conn and sum(accepted for _, _, accepted in conn.subscribed.values()) == 4 and conn.subscribers("text") and conn.subscribers("touch")

        await self.until(patched)
        return node

    @staticmethod
    def seen(node, input_id):
        return node.seen(input_id)

    def state(self, status, **more):
        self.peer.send("state", jsonsig({"status": status, "since": 1.5, "heard": 0, "pending": 0, **more}))


class Pet(PetCase):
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

    async def test_each_side_has_only_its_own_ports(self):
        face = await self.face()
        toward_face = next(iter(face.conns))
        self.assertEqual(toward_face.peer_id, "pet")
        self.assertEqual((sorted(toward_face.peer_inputs), sorted(toward_face.peer_outputs)), (["text", "touch"], ["express", "say", "skin", "state"]))
        self.assertEqual({name for name, port in toward_face.peer_outputs.items() if port.retain}, {"skin", "state"})
        toward_mind = next(iter(self.peer.conns))
        self.assertEqual(toward_mind.peer_id, "pet")
        self.assertEqual((sorted(toward_mind.peer_inputs), sorted(toward_mind.peer_outputs)), (["express", "say", "state"], ["error", "faces", "text", "touch"]))
        self.assertEqual({name for name, port in toward_mind.peer_outputs.items() if port.retain}, {"faces"})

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

    async def test_the_mindform_hears_which_faces_are_connected(self):
        await asyncio.sleep(0.5)
        self.assertEqual(self.of("faces"), [])  # nothing to tell before the first face
        desk = await self.face(name="pet-face")
        await self.until(lambda: self.of("faces"))
        self.assertEqual(self.of("faces"), [{"count": 1, "faces": ["pet-face"]}])
        laptop = await self.face(name="pet-laptop")
        await self.until(lambda: len(self.of("faces")) == 2)
        self.assertEqual(self.of("faces")[1], {"count": 2, "faces": ["pet-face", "pet-laptop"]})
        await laptop.close()
        again = await self.face(name="pet-laptop")  # a face that comes back at once has not gone
        await asyncio.sleep(0.6)
        self.assertEqual(len(self.of("faces")), 2)
        await again.close()
        await desk.close()
        await self.until(lambda: len(self.of("faces")) == 3)
        self.assertEqual(self.of("faces")[2], {"count": 0, "faces": []})
        flags = [(signal.flush, bool(signal.time)) for name, signal in self.got if name == "faces"]
        self.assertEqual(flags, [(True, True)] * 3)
        await self.peer.close()  # a Mindform that connects later hears how it is now
        self.got.clear()
        late = await self.face(name="pet-face")
        await asyncio.sleep(0.5)
        self.peer.dial(f"ws://127.0.0.1:{self.port}")
        await self.until(lambda: self.of("faces"))
        self.assertEqual(self.of("faces"), [{"count": 1, "faces": ["pet-face"]}])
        await late.close()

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
        self.assertEqual(error["request"], {"skin": "modules/pet/skin"})
        self.assertRegex(error["error"], r'the pet keeps the skin it had.*"states" must have "idle"')
        (self.home / "secret.png").write_bytes(png(4, 3))
        spec = manifest()
        spec["states"]["awake"]["file"] = "../../../secret.png"  # out of the folder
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
