"""The card of a Mindform, and one invitation redeemed on either side: the QR code and the pictures, the signed
kind 0, the gate's `card`, and a gate and a pet that share the register of invitations of one body."""

import asyncio
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zlib
from pathlib import Path

from test_gate import Client, GateRelayCase, free_port
from test_modules import LIB, REPO, module_path

import card as cards
import invites
import nostr
import qrcodegen

# "HELLO WORLD" in byte mode, version 1, level Q (the encoder raises M to it: it fits), mask 7. The same matrix
# comes out of python-qrcode 7.4.2 for that version, level and mask (compared when this test was written).
HELLO_WORLD = """
#######.#..#..#######
#.....#..#....#.....#
#.###.#.#..#..#.###.#
#.###.#.#.##..#.###.#
#.###.#..##.#.#.###.#
#.....#.##.#..#.....#
#######.#.#.#.#######
........#.###........
.#.#.####..#####.##.#
..####...#....##...#.
.#..#.##.#.##..#.##.#
#.###..#.####.#.##.##
.#.##.#.#.##.####.#..
........##..#...#.#..
#######.##.#..######.
#.....#.#####..#....#
#.###.#..#..###...##.
#.###.#.#.#....######
#.###.#...#.#.#.#.#.#
#.....#.#.##.#.......
#######...#.#..#.###.
""".split()


def chunks(png):
    """The chunks of a PNG: [(kind, data)], each with its checksum checked."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    at, found = 8, []
    while at < len(png):
        length, kind = struct.unpack(">I4s", png[at : at + 8])
        data = png[at + 8 : at + 8 + length]
        assert struct.unpack(">I", png[at + 8 + length : at + 12 + length])[0] == zlib.crc32(kind + data) & 0xFFFFFFFF
        found.append((kind, data))
        at += 12 + length
    return found


class Codes(unittest.TestCase):
    def test_reed_solomon_and_a_known_matrix(self):
        # the worked example of the QR tutorials: HELLO WORLD at 1-M, its 16 data codewords and their 10 of correction
        data = bytes([32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17])
        divisor = qrcodegen.QrCode._reed_solomon_compute_divisor(10)
        self.assertEqual(list(qrcodegen.QrCode._reed_solomon_compute_remainder(data, divisor)), [196, 35, 39, 119, 235, 215, 231, 226, 93, 23])
        code = cards.qr("HELLO WORLD")
        self.assertEqual((code.get_version(), code.get_mask(), code.get_size(), code.get_error_correction_level()), (1, 7, 21, qrcodegen.QrCode.Ecc.QUARTILE))
        self.assertEqual(cards.qr_matrix(code), HELLO_WORLD)

    def test_a_link_fits_a_small_code_and_a_whole_token_a_larger_one(self):
        payload, token = invites.make_invite(nostr.generate_key(), "wss://relay.example.org", "aki", "bob", int(time.time()) + 60, 1)
        link = f"https://pet.example.org/join#{invites.short_of(payload)}"
        short, whole = cards.qr(link), cards.qr(token)
        self.assertLessEqual(short.get_version(), 9)  # 53 modules a side: a phone reads it off a screen
        self.assertGreater(whole.get_version(), short.get_version())
        with self.assertRaises(qrcodegen.DataTooLongError):
            cards.qr("x" * 3000)

    def test_the_png_of_a_code(self):
        code = cards.qr("https://pet.example.org/card")
        png = cards.qr_png(code, scale=4, border=4)
        (kind, header), *rest = chunks(png)
        side = (code.get_size() + 8) * 4
        self.assertEqual((kind, struct.unpack(">IIBBBBB", header)), (b"IHDR", (side, side, 1, 0, 0, 0, 0)))  # one bit of grey a pixel
        self.assertEqual([k for k, _ in rest], [b"IDAT", b"IEND"])
        raw = zlib.decompress(rest[0][1])
        stride = 1 + (side + 7) // 8
        self.assertEqual(len(raw), side * stride)
        pixel = lambda x, y: not raw[y * stride + 1 + x // 8] >> (7 - x % 8) & 1  # noqa: E731  (dark: the bit is 0)
        for y in range(code.get_size()):
            for x in range(code.get_size()):
                self.assertEqual(pixel((x + 4) * 4 + 1, (y + 4) * 4 + 2), code.get_module(x, y), (x, y))
        self.assertFalse(any(pixel(x, 5) for x in range(side)))  # the quiet zone

    def test_a_png_is_read_back_whatever_its_filters(self):
        rows = [bytes((x * 7 + y * 13 + c * 5) % 256 for x in range(9) for c in range(4)) for y in range(6)]
        self.assertEqual(cards.png_read(cards.png_write(9, 6, rows)), (9, 6, rows))

        def filtered(kind, y):  # a line as a PNG encoder would write it with this filter
            line, before, out = rows[y], rows[y - 1] if y else bytes(36), bytearray()
            for i, value in enumerate(line):
                left, up, corner = line[i - 4] if i >= 4 else 0, before[i], before[i - 4] if i >= 4 else 0
                p = left + up - corner
                paeth = left if abs(p - left) <= abs(p - up) and abs(p - left) <= abs(p - corner) else up if abs(p - up) <= abs(p - corner) else corner
                out.append((value - [0, left, up, (left + up) // 2, paeth][kind]) & 255)
            return bytes([kind]) + bytes(out)

        raw = b"".join(filtered(kind, y) for y, kind in enumerate([0, 1, 2, 3, 4, 4]))
        png = cards.PNG_HEAD + cards._chunk(b"IHDR", struct.pack(">IIBBBBB", 9, 6, 8, 6, 0, 0, 0)) + cards._chunk(b"IDAT", zlib.compress(raw)) + cards._chunk(b"IEND", b"")
        self.assertEqual(cards.png_read(png), (9, 6, rows))
        for bad in (b"not a png", png[:40], cards.png_write(9, 6, [b"\x00" * 9] * 6, colour=0)):
            with self.assertRaises((ValueError, zlib.error)):
                cards.png_read(bad)

    def test_the_avatar_is_the_first_frame_of_idle(self):
        look = REPO / "body" / "look"
        skin = json.loads((look / "skin.json").read_text())
        avatar = cards.avatar(look)
        width, height, rows = cards.png_read(avatar)
        cell = skin["cell"]
        factor = width // cell[0]
        self.assertEqual((width, height, factor), (cell[0] * factor, cell[1] * factor, cards.AVATAR_SIZE // max(cell)))
        _, _, sheet = cards.png_read((look / skin["states"]["idle"]["file"]).read_bytes())
        for x, y in ((0, 0), (cell[0] // 2, cell[1] // 2), (cell[0] - 1, cell[1] - 1), (20, 40)):
            self.assertEqual(rows[y * factor + 1][(x * factor + 1) * 4 :][:4], sheet[y][x * 4 :][:4])
        self.assertTrue(any(any(row) for row in rows))
        with self.assertRaises((ValueError, OSError)):
            cards.avatar(tempfile.mkdtemp(prefix="mindform-no-look-"))


class Card(unittest.TestCase):
    def setUp(self):
        self.sk, self.owner = nostr.generate_key(), nostr.generate_key()
        self.fields = {"name": "aki", "about": "a slime <&>", "url": "https://pet.example.org", "harness": "mindform/claude-code", "model": "opus",
                       "owner": nostr.npub(nostr.public_key(self.owner)), "version": "0.1.0", "picture_sha256": "ab" * 32}  # fmt: skip
        self.card = {"profile": cards.profile(self.sk, **self.fields), "delegation": nostr.delegation(self.owner, nostr.public_key(self.sk))}

    def test_a_card_says_who_and_whose_to_anyone(self):
        event = self.card["profile"]
        self.assertEqual((event["kind"], event["pubkey"], event["tags"]), (0, nostr.public_key(self.sk), []))
        self.assertTrue(nostr.verify_event(event))  # as any Nostr tool verifies it
        content = json.loads(event["content"])
        self.assertEqual((content["name"], content["about"], content["picture"], content["website"]), ("aki", "a slime <&>", "https://pet.example.org/avatar.png", "https://pet.example.org"))
        self.assertEqual(content["mindform"], {"harness": "mindform/claude-code", "model": "opus", "owner": self.fields["owner"], "version": "0.1.0", "picture_sha256": "ab" * 32})
        proven = cards.verify(self.card)
        self.assertEqual((proven["mindform"], proven["owner"], proven["delegation"]["scopes"]), (nostr.public_key(self.sk), nostr.public_key(self.owner), ["chat"]))
        nowhere = json.loads(cards.profile(self.sk, **{**self.fields, "url": ""})["content"])
        self.assertTrue("picture" not in nowhere and "website" not in nowhere)

    def test_a_card_that_was_changed_or_is_someone_elses(self):
        event = self.card["profile"]
        for field in ("name", "model", "owner"):
            content = json.loads(event["content"])
            target = content if field == "name" else content["mindform"]
            target[field] = "bob" if field != "owner" else nostr.npub(nostr.public_key(nostr.generate_key()))
            with self.assertRaisesRegex(nostr.Invalid, "not a signed kind 0", msg=field):
                cards.verify({**self.card, "profile": {**event, "content": json.dumps(content, ensure_ascii=False, separators=(",", ":"))}})
        eve = nostr.generate_key()
        with self.assertRaisesRegex(nostr.Invalid, "another owner"):  # signed anew, claiming an owner whose certificate it has not
            cards.verify({"profile": cards.profile(self.sk, **{**self.fields, "owner": nostr.npub(nostr.public_key(eve))}), "delegation": self.card["delegation"]})
        with self.assertRaisesRegex(nostr.Invalid, "another key"):  # someone else's kind 0 with our certificate
            cards.verify({"profile": cards.profile(eve, **self.fields), "delegation": self.card["delegation"]})
        with self.assertRaisesRegex(nostr.Invalid, "revoked"):
            cards.verify(self.card, revocations=[nostr.revocation(self.owner, nostr.public_key(self.sk))])
        with self.assertRaisesRegex(nostr.Invalid, "expired"):
            cards.verify(self.card, now=time.time() + 400 * 86400)
        self.assertEqual(cards.verify({"profile": event, "delegation": None})["owner"], None)  # no certificate: whose it is, is not proven

    def test_the_svg_and_the_text(self):
        import xml.dom.minidom

        content, npub = json.loads(self.card["profile"]["content"]), nostr.npub(nostr.public_key(self.sk))
        svg = cards.svg(content, npub, "https://pet.example.org/card", cards.avatar(REPO / "body" / "look"), "相识的邀请")
        tree = xml.dom.minidom.parseString(svg)
        texts = [node.firstChild.data for node in tree.getElementsByTagName("text")]
        self.assertEqual(texts[0], "aki")
        self.assertIn("a slime <&>", texts)
        self.assertIn("mindform/claude-code · opus", texts)
        self.assertTrue(tree.getElementsByTagName("image")[0].getAttribute("href").startswith("data:image/png;base64,iVBOR"))
        self.assertGreater(len(tree.getElementsByTagName("path")[0].getAttribute("d")), 500)
        # what is too long for the left of the card is cut there, and nothing is drawn under the QR code
        long = {**content, "about": "一个很安静的 Mindform，" * 4, "name": "a name much longer than a card has room for"}
        tree = xml.dom.minidom.parseString(cards.svg(long, npub, "https://pet.example.org/card", None, "相识的邀请 · 经 " + "ann" * 16))
        texts = [node.firstChild.data for node in tree.getElementsByTagName("text")]
        self.assertTrue(texts[0].startswith("a name") and texts[0].endswith("…") and len(texts[0]) < 20, texts[0])
        self.assertTrue(texts[2].startswith("一个很安静的") and texts[2].endswith("…") and len(texts[2]) < len(long["about"]), texts[2])
        self.assertTrue(texts[-1].endswith("…"), texts[-1])
        self.assertEqual(texts[1], f"Mindform · {npub[:9]}…{npub[-4:]}")
        self.assertEqual(tree.getElementsByTagName("text")[0].parentNode.getAttribute("clip-path"), "url(#left)")
        self.assertEqual(cards.fit("短的", 14, 100), "短的")
        text = cards.describe(content, npub, "https://pet.example.org/join#x.y", "friend", {"uses": 1, "expires": int(time.time()) + 86400}, "mindgate-invite://abc")
        for part in ("aki", npub, self.fields["owner"], "https://pet.example.org/card", "https://pet.example.org/join#x.y", "mindgate-invite://abc", "朋友"):
            self.assertIn(part, text)


class CardCase(GateRelayCase):
    """A relay, gates on it, and what a body has around its gate."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.owner = nostr.generate_key()

    async def aki(self, **config):
        aki = await self.mind("aki", owner=nostr.npub(nostr.public_key(self.owner)), config={"tick_seconds": 0.3, **config})
        return aki

    def body(self, mind, look=True, **settings):
        """What a body has around its gate: a look, the owner's certificate, mindform.toml."""
        if look and not (mind.home / "look").exists():
            os.symlink(REPO / "body" / "look", mind.home / "look")
        (mind.identity / "delegation.json").write_text(json.dumps(nostr.delegation(self.owner, mind.pk)))
        lines = ['[mind]', f'name = "{settings.get("name", "aki")}"', '[agent]', 'substrate = "claude-code"', f'model = "{settings.get("model", "opus")}"']
        if "public_url" in settings:
            lines += ["[modules.pet]", f'public_url = "{settings["public_url"]}"']
        (mind.home / "mindform.toml").write_text("\n".join(lines) + "\n")

    async def published(self, pk):
        client = await Client.connect(self.url)
        got, _ = await client.req({"kinds": [0], "authors": [pk]})
        await client.ws.close()
        return got

    async def made(self, mind, request):
        before = len(mind.of("card"))
        mind.emit("card", request)
        await self.until(lambda: len(mind.of("card")) > before, 10, f"no card; got {mind.got}")
        return mind.of("card")[-1]


class GateCard(CardCase):
    """The gate makes the card, publishes its kind 0, and hands out cards with invitations."""

    async def test_the_card_is_signed_published_and_follows_what_it_says(self):
        from test_gate import Mind

        aki = Mind(self, "aki", self.url, owner=nostr.npub(nostr.public_key(self.owner)), config={"tick_seconds": 0.3, "name": ""})
        self.body(aki, public_url="https://pet.example.org/")
        self.minds.append(await aki.start())
        await self.connected(aki)
        await self.until(lambda: (aki.home / ".mindform" / "social" / "card.json").exists())
        card = json.loads((aki.home / ".mindform" / "social" / "card.json").read_text())
        proven = cards.verify(card)  # offline: the kind 0 is the key's, and the key is the owner's Mindform
        self.assertEqual((proven["mindform"], proven["owner"]), (aki.pk, nostr.public_key(self.owner)))
        content = proven["content"]
        avatar = (aki.home / ".mindform" / "social" / "avatar.png").read_bytes()
        self.assertEqual((content["name"], content["picture"], content["website"]), ("aki", "https://pet.example.org/avatar.png", "https://pet.example.org"))
        self.assertEqual(content["mindform"], {"harness": "mindform/claude-code", "model": "opus", "owner": nostr.npub(nostr.public_key(self.owner)),
                                               "version": "0.1.0", "picture_sha256": cards.sha256(avatar)})  # fmt: skip
        self.assertEqual(avatar, cards.avatar(REPO / "body" / "look"))
        for _ in range(100):
            got = await self.published(aki.pk)
            if got:
                break
            await asyncio.sleep(0.05)
        self.assertEqual(got, [card["profile"]])  # on its relay, for anyone to read

        self.body(aki, public_url="https://pet.example.org/", name="aki the second", model="sonnet")  # it changed its name and its model
        for _ in range(100):
            got = await self.published(aki.pk)
            if got and got[0]["id"] != card["profile"]["id"]:
                break
            await asyncio.sleep(0.1)
        changed = json.loads(got[0]["content"])
        self.assertEqual((len(got), changed["name"], changed["mindform"]["model"]), (1, "aki the second", "sonnet"))  # replaced, as a kind 0 is
        self.assertEqual(json.loads((aki.home / ".mindform" / "social" / "card.json").read_text())["profile"], got[0])
        await asyncio.sleep(0.8)  # and it is not signed again while it says the same
        self.assertEqual((await self.published(aki.pk))[0]["id"], got[0]["id"])
        await aki.stop()
        self.minds.remove(aki)
        self.minds.append(await aki.start())
        await self.connected(aki)
        await asyncio.sleep(0.5)
        self.assertEqual((await self.published(aki.pk))[0]["id"], got[0]["id"])  # nor after a restart

    async def test_cards_at_three_levels_and_none_for_a_master(self):
        from test_gate import Mind

        aki = Mind(self, "aki", self.url, owner=nostr.npub(nostr.public_key(self.owner)), config={"name": ""})
        self.body(aki, public_url="https://pet.example.org")
        self.minds.append(await aki.start())
        await self.connected(aki)

        public = await self.made(aki, {"make": {"level": "public"}})
        self.assertEqual((public["level"], public["link"], "invite" in public, "note" in public), ("public", "https://pet.example.org/card", False, False))
        self.assertIn(aki.npub, public["text"])
        self.assertIn(nostr.npub(nostr.public_key(self.owner)), public["text"])
        svg, png = Path(public["svg"]).read_text(), Path(public["qr"]).read_bytes()
        self.assertTrue(svg.startswith("<svg ") and "data:image/png;base64," in svg and ">aki<" in svg)
        self.assertEqual(png[:8] + png[12:16], b"\x89PNG\r\n\x1a\nIHDR")
        self.assertEqual(invites.Register(aki.home).read(), {})  # a public card invites no one

        friend = await self.made(aki, {"make": {"level": "friend", "name": "bob"}})
        invite = friend["invite"]
        self.assertEqual((friend["level"], invite["tier"], invite["uses"]), ("friend", "friend", 1))
        self.assertAlmostEqual(invite["expires"] - time.time(), 7 * 86400, delta=10)
        payload = invites.read_invite(invite["token"])  # the token is the gate's own: MindGate's, signed with the Mindform's key
        self.assertEqual((payload["id"], payload["issuer_npub"], payload["redeemer_label_hint"]), (invite["id"], aki.npub, "bob"))
        self.assertEqual(friend["link"], f"https://pet.example.org/join#{invites.short_of(payload)}")
        self.assertEqual(invites.Register(aki.home).find(friend["link"].partition("#")[2], aki.pk)[0], invite["id"])
        self.assertIn(friend["link"], friend["text"])
        self.assertIn(invite["token"], friend["text"])
        self.assertNotEqual(friend["svg"], public["svg"])

        passed_on = await self.made(aki, {"make": {"level": "acquaintance", "via": "bob", "days": 30}})
        self.assertEqual((passed_on["invite"]["tier"], passed_on["invite"]["uses"], passed_on["invite"]["via"]), ("acquaintance", 5, "bob"))
        entry = invites.Register(aki.home).read()[passed_on["invite"]["id"]]
        self.assertEqual((entry["tier"], entry["uses"], entry["via"]), ("acquaintance", 5, "bob"))
        self.assertIn("经 bob", passed_on["text"])

        shown = await self.made(aki, {"show": True})
        self.assertEqual((shown["level"], shown["link"]), ("public", "https://pet.example.org/card"))
        self.assertEqual(cards.verify({"profile": shown["profile"], "delegation": shown["delegation"]})["owner"], nostr.public_key(self.owner))

        for bad, why in (({"make": {"level": "master"}}, "mindform identity"), ({"make": {"level": "owner"}}, "level is one of"), ({"make": {"level": "friend", "via": "bob"}}, "acquaintances"),
                         ({"make": {"level": "friend", "uses": 0}}, "uses is 1 to"), ({"make": {"level": "friend", "days": 4000}}, "uses is 1 to"),
                         ({"make": {"level": "public", "uses": 3}}, "invites no one"), ({}, "one of")):  # fmt: skip
            before = len(aki.of("error"))
            aki.emit("card", bad)
            await self.until(lambda: len(aki.of("error")) > before, 10, f"no error for {bad}")
            self.assertIn(why, aki.of("error")[-1]["error"], bad)
        self.assertEqual(len(invites.Register(aki.home).read()), 2)

    async def test_without_an_address_a_card_says_so(self):
        aki = await self.aki()
        await self.connected(aki)
        public = await self.made(aki, {"make": {"level": "public"}})
        self.assertEqual(public["link"], f"nostr:{aki.npub}")
        self.assertIn("public_url", public["note"])
        friend = await self.made(aki, {"make": {"level": "friend"}})
        self.assertEqual(friend["link"], friend["invite"]["token"])  # the token alone: for a Nostr client
        self.assertIn("mindgate-invite://", friend["note"])
        self.assertEqual(cards.verify(json.loads((aki.home / ".mindform" / "social" / "card.json").read_text()))["owner"], None)  # no certificate here
        self.assertFalse((aki.home / ".mindform" / "social" / "avatar.png").exists())  # nor a look


class Pet:
    """The pet module of the same body as a gate, in its own process, with nothing of the Mindform's key."""

    def __init__(self, home, npub):
        self.home, self.port, self.face_port = Path(home), free_port(), free_port()
        self.config = {"face_listen": f"127.0.0.1:{self.face_port}", "skin": "look", "fail_limit": 0, "npub": npub}
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("MINDFORM_")}
        self.env.update(PYTHONPATH=str(LIB), MINDFORM_HOME=str(self.home), PET_KEY="the owner's")

    def start(self):
        self.log = open(self.home / "pet.log", "w")
        argv = [sys.executable, str(module_path("pet") / "node.py"), "--port", str(self.port), "--data", str(self.home / "pet-data"), "--config", json.dumps(self.config)]
        self.proc = subprocess.Popen(argv, env=self.env, stdout=self.log, stderr=subprocess.STDOUT)
        return self

    def stop(self):
        self.proc.terminate()
        self.proc.wait(5)
        self.log.close()

    def request(self, method, path, body=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.face_port}{path}", data=None if body is None else json.dumps(body).encode(), method=method,
                                         headers={"Content-Type": "application/json"})  # fmt: skip
        try:
            with urllib.request.urlopen(request, timeout=5) as answer:
                return answer.status, answer.read(), dict(answer.headers)
        except urllib.error.HTTPError as error:
            return error.code, error.read(), dict(error.headers)

    async def join(self, token, name=None):
        status, body, _ = await asyncio.to_thread(self.request, "POST", "/join", {"token": token, **({"name": name} if name else {})})
        return status, json.loads(body)

    async def get(self, path):
        return await asyncio.to_thread(self.request, "GET", path)


class OneInvitation(CardCase):
    """A gate and a pet of one body: an invitation is redeemed over Nostr or on the page, and counted once."""

    async def both(self):
        from test_gate import Mind

        aki = Mind(self, "aki", self.url, owner=nostr.npub(nostr.public_key(self.owner)), config={"name": ""})
        self.body(aki, public_url="https://pet.example.org")
        self.minds.append(await aki.start())
        pet = Pet(aki.home, aki.npub).start()
        self.addCleanup(pet.stop)
        for _ in range(200):  # until it listens: the ports of the gates that follow are picked among the free ones
            try:
                if (await pet.get("/join"))[0] == 200:
                    break
            except OSError:
                await asyncio.sleep(0.05)
        else:
            self.fail("the pet does not listen")
        mio, third = await self.mind("mio"), await self.mind("third")
        await self.connected(aki, mio, third)
        return aki, pet, mio, third

    async def card(self, aki, level="friend", **spec):
        made = await self.made(aki, {"make": {"level": level, **spec}})
        return made["invite"], made["link"].partition("#")[2]

    async def refused(self, aki, invite, by, reason):
        return await aki.wait("invite", lambda d: d["event"] == "refused" and d["id"] == invite["id"] and d["from"] == by.npub and d["reason"] == reason)

    async def test_redeemed_on_the_page_it_is_used_up_over_nostr_and_the_other_way(self):
        aki, pet, mio, third = await self.both()
        invite, token = await self.card(aki)
        self.assertEqual((await pet.join(token))[1]["tier"], "friend")  # looked at
        status, answer = await pet.join(token, "ann")
        self.assertEqual((status, answer["who"], answer["tier"]), (200, "ann", "friend"))
        mio.emit("invite", {"redeem": invite["token"]})  # the same invitation, over Nostr: its one use is gone
        await self.refused(aki, invite, mio, "used up")

        other, page = await self.card(aki, "acquaintance", uses=2, via="ann")
        mio.emit("invite", {"redeem": other["token"]})
        joined = await aki.wait("invite", lambda d: d["event"] == "joined")
        self.assertEqual((joined["from"], joined["tier"], joined["via"], joined["where"]), (mio.npub, "acquaintance", "ann", "nostr"))
        self.assertEqual((await pet.join(page, "bob"))[0], 200)  # the second use, on the page
        self.assertEqual(await pet.join(page, "cy"), (403, {"error": "this invitation is used up", "reason": "used up"}))
        self.assertEqual((await pet.join(other["token"], "cy"))[1]["reason"], "used up")  # the whole token on the page: the same invitation
        third.emit("invite", {"redeem": other["token"]})
        await self.refused(aki, other, third, "used up")

        aki.emit("invite", {"list": True})  # where each use came from, and through whom
        listed = {i["id"]: i for i in (await aki.wait("invite", lambda d: d["event"] == "list"))["invites"]}
        self.assertEqual([(b["who"], b["where"]) for b in listed[invite["id"]]["by"]], [("ann", "web")])
        self.assertEqual(([(b["who"], b["where"]) for b in listed[other["id"]]["by"]], listed[other["id"]]["via"], listed[other["id"]]["state"]),
                         ([(mio.npub, "nostr"), ("bob", "web")], "ann", "used up"))  # fmt: skip
        guests = json.loads((aki.home / "pet-data" / "guests.json").read_text())["guests"]
        self.assertEqual((guests["bob"]["by"], guests["bob"]["via"], guests["ann"]["by"]), (f"invite:{other['id']}", "ann", f"invite:{invite['id']}"))
        aki.emit("contact", {"list": True})
        contact = next(c for c in (await aki.wait("contacts", lambda d: "changed" not in d))["contacts"] if c["npub"] == mio.npub)
        self.assertEqual((contact["tier"], contact["invite"], contact["via"]), ("acquaintance", other["id"], "ann"))

    async def test_taken_back_or_run_out_it_invites_no_one_on_either_side(self):
        aki, pet, mio, third = await self.both()
        invite, token = await self.card(aki, uses=3)
        aki.emit("invite", {"revoke": invite["id"][:12]})
        await aki.wait("invite", lambda d: d["event"] == "revoked")
        self.assertEqual((await pet.join(token, "ann"))[1]["reason"], "revoked")
        mio.emit("invite", {"redeem": invite["token"]})
        await self.refused(aki, invite, mio, "revoked")

        brief, page = await self.card(aki, uses=3, days=2 / 86400)
        await asyncio.sleep(2.1)
        self.assertEqual((await pet.join(page, "ann"))[1]["reason"], "expired")
        client = await Client.connect(self.url)  # over Nostr, by a client that does not look at the date itself
        content = json.dumps({"v": 1, "invite_id": brief["id"], "redeemer_relay": self.url, "redeemer_label_hint": ""})
        await client.ask(["EVENT", nostr.wrap(third.sk, aki.pk, nostr.rumor(third.pk, 25001, content, [["p", aki.pk]]))])
        await self.refused(aki, brief, third, "expired")
        self.assertEqual(invites.Register(aki.home).read()[brief["id"]]["used"], 0)
        self.assertEqual(json.loads((aki.home / "pet-data" / "guests.json").read_text())["guests"] if (aki.home / "pet-data" / "guests.json").exists() else {}, {})

    async def test_the_page_takes_only_what_the_mindforms_key_signed(self):
        aki, pet, mio, third = await self.both()
        invite, token = await self.card(aki)
        entry = invites.Register(aki.home).read()[invite["id"]]["payload"]
        eve = nostr.generate_key()
        forged = invites.short_of({**entry, "sig": nostr.schnorr_sign(eve, invites.invite_digest(entry)).hex()})  # the right id, another key's signature
        theirs = {**entry, "issuer_npub": nostr.npub(nostr.public_key(eve))}
        theirs["sig"] = nostr.schnorr_sign(eve, invites.invite_digest(theirs)).hex()  # a token well signed by its own issuer, who is not this Mindform
        mios, _ = invites.make_invite(mio.sk, self.url, "mio", "", int(time.time()) + 600, 1)  # another gate's invitation
        for bad in (forged, invites.token_of(theirs), invites.token_of(mios), invites.short_of(mios), invite["id"]):
            self.assertEqual(await pet.join(bad, "eve"), (403, {"error": "this is not an invitation of this pet", "reason": "unknown"}))
        self.assertEqual(invites.Register(aki.home).read()[invite["id"]]["used"], 0)
        self.assertEqual((await pet.join(token, "ann"))[0], 200)

        # the pet holds nothing of the Mindform's key: not in its environment, its settings or its files
        environ = Path(f"/proc/{pet.proc.pid}/environ").read_bytes()
        self.assertNotIn(b"MINDFORM_NSEC", environ)
        self.assertNotIn(nostr.nsec(aki.sk).encode(), environ)
        for file in [*(aki.home / "pet-data").rglob("*"), *(aki.home / ".mindform" / "social").rglob("*")]:
            if file.is_file():
                self.assertNotIn(nostr.nsec(aki.sk).encode(), file.read_bytes(), file.name)
                self.assertNotIn(aki.sk.encode(), file.read_bytes(), file.name)
        import tomllib

        defaults = tomllib.loads((module_path("pet") / "defaults.toml").read_text())["modules"]["pet"]
        self.assertEqual(defaults["secrets"], ["PET_KEY"])  # what the kernel hands the module
        source = (module_path("pet") / "node.py").read_text()
        self.assertTrue("MINDFORM_NSEC" not in source and "schnorr_sign" not in source and "make_invite" not in source)

    async def test_the_page_shows_the_card_the_gate_made(self):
        aki, pet, mio, third = await self.both()
        status, body, headers = await pet.get("/card.json")
        self.assertEqual((status, headers["Content-Type"]), (200, "application/json"))
        proven = cards.verify(json.loads(body))
        self.assertEqual((proven["mindform"], proven["owner"], proven["content"]["name"]), (aki.pk, nostr.public_key(self.owner), "aki"))
        status, avatar, headers = await pet.get("/avatar.png")
        self.assertEqual((status, headers["Content-Type"], cards.sha256(avatar)), (200, "image/png", proven["content"]["mindform"]["picture_sha256"]))
        status, page, headers = await pet.get("/card")  # the page, for anyone: no key
        self.assertEqual((status, headers["Content-Type"], page), (200, "text/html; charset=utf-8", (module_path("pet") / "web" / "card.html").read_bytes()))
        self.assertEqual((await pet.get("/card.js"))[0], 200)
        self.assertEqual((await asyncio.to_thread(pet.request, "POST", "/card.json", {}))[0], 405)
        (aki.home / ".mindform" / "social" / "card.json").unlink()  # a body without a gate has no card
        self.assertEqual((await pet.get("/card.json"))[0], 404)


if __name__ == "__main__":
    unittest.main()
