"""Identity and the gate: the Nostr primitives against their official vectors, the owner's certificates, the relay,
and the gate module as a process, two Mindforms talking through a relay."""

import asyncio
import csv
import hashlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LIB = REPO / "body" / "lib"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(LIB))

import invites  # noqa: E402
import nostr  # noqa: E402
import websockets  # noqa: E402
from patchbay import Node, Port, jsonsig  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


relay_mod = load("mindform_relay", REPO / "system" / "relay" / "relay.py")
sys.path.insert(0, str(REPO / "body" / "modules" / "gate"))
gate_mod = load("gate_node", REPO / "body" / "modules" / "gate" / "node.py")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ------------------------------------------------------------------------------------------- primitives


class Vectors(unittest.TestCase):
    def test_bip340(self):
        """BIP-340's test vectors (bitcoin/bips, bip-0340/test-vectors.csv)."""
        with open(FIXTURES / "bip340.csv") as handle:
            rows = list(csv.DictReader(handle))
        self.assertGreater(len(rows), 15)
        for row in rows:
            pk, msg, sig = (bytes.fromhex(row[k]) for k in ("public key", "message", "signature"))
            if row["secret key"]:
                self.assertEqual(nostr.public_key(row["secret key"]).upper(), row["public key"])
                self.assertEqual(nostr.schnorr_sign(row["secret key"], msg, bytes.fromhex(row["aux_rand"])), sig, row["index"])
            self.assertEqual(nostr.schnorr_verify(pk, msg, sig), row["verification result"] == "TRUE", row["index"])

    def test_nip44(self):
        """NIP-44 v2's official vectors (paulmillr/nip44, nip44.vectors.json)."""
        vectors = json.loads((FIXTURES / "nip44.vectors.json").read_text())["v2"]
        valid, invalid = vectors["valid"], vectors["invalid"]
        for case in valid["get_conversation_key"]:
            self.assertEqual(nostr.conversation_key(case["sec1"], case["pub2"]).hex(), case["conversation_key"])
        for n, padded in valid["calc_padded_len"]:
            self.assertEqual(nostr.padded_length(n), padded)
        keys = valid["get_message_keys"]
        for case in keys["keys"]:
            got = nostr.message_keys(bytes.fromhex(keys["conversation_key"]), bytes.fromhex(case["nonce"]))
            self.assertEqual([k.hex() for k in got], [case["chacha_key"], case["chacha_nonce"], case["hmac_key"]])
        for case in valid["encrypt_decrypt"]:
            key = nostr.conversation_key(case["sec1"], nostr.public_key(case["sec2"]))
            self.assertEqual(key.hex(), case["conversation_key"])
            self.assertEqual(nostr.conversation_key(case["sec2"], nostr.public_key(case["sec1"])), key)
            self.assertEqual(nostr.nip44_encrypt(case["plaintext"], key, bytes.fromhex(case["nonce"])), case["payload"])
            self.assertEqual(nostr.nip44_decrypt(case["payload"], key), case["plaintext"])
        for case in valid["encrypt_decrypt_long_msg"]:
            text = case["pattern"] * case["repeat"]
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), case["plaintext_sha256"])
            payload = nostr.nip44_encrypt(text, bytes.fromhex(case["conversation_key"]), bytes.fromhex(case["nonce"]))
            self.assertEqual(hashlib.sha256(payload.encode()).hexdigest(), case["payload_sha256"])
            self.assertEqual(nostr.nip44_decrypt(payload, bytes.fromhex(case["conversation_key"])), text)
        for case in invalid["get_conversation_key"]:
            with self.assertRaises(ValueError, msg=case["note"]):
                nostr.conversation_key(case["sec1"], case["pub2"])
        for case in invalid["decrypt"]:
            with self.assertRaises(ValueError, msg=case["note"]):
                nostr.nip44_decrypt(case["payload"], bytes.fromhex(case["conversation_key"]))
        for length in invalid["encrypt_msg_lengths"]:
            with self.assertRaises(ValueError):
                nostr.nip44_encrypt("a" * length, bytes(32))

    def test_nip19(self):
        # NIP-19's own example
        self.assertEqual(nostr.npub("7e7e9c42a91bfef19fa929e5fda1b72e0ebc1a4c1141673e2794234d86addf4e"),
                         "npub10elfcs4fr0l0r8af98jlmgdh9c8tcxjvz9qkw038js35mp4dma8qzvjptg")  # fmt: skip
        self.assertEqual(nostr.nsec("67dea2ed018072d675f5415ecfaed7d2597555e202d85b3d65ea4e58d2d92ffa"),
                         "nsec1vl029mgpspedva04g90vltkh6fvh240zqtv9k0t9af8935ke9laqsnlfe5")  # fmt: skip
        sk = nostr.generate_key()
        self.assertEqual(nostr.decode_nsec(nostr.nsec(sk)).hex(), sk)
        pk = nostr.public_key(sk)
        self.assertEqual(nostr.pubkey_hex(nostr.npub(pk)), pk)
        self.assertEqual(nostr.pubkey_hex(pk.upper()), pk)
        typo = nostr.npub(pk)[:-1] + ("p" if nostr.npub(pk).endswith("q") else "q")  # another last letter: a bad checksum
        for bad in ("npub1xyz", typo, nostr.nsec(sk), "00" * 32, ""):
            with self.assertRaises(ValueError):
                nostr.pubkey_hex(bad)

    def test_events(self):
        sk = nostr.generate_key()
        event = nostr.sign_event(sk, 1, 'line\n"quoted" \\ 中文 \x01', [["t", "x"]])
        self.assertTrue(nostr.verify_event(event))
        self.assertIn('\\n\\"quoted\\" \\\\ 中文 \\u0001', nostr.serialize(event))  # NIP-01's escaping
        for change in ({"content": "other"}, {"created_at": event["created_at"] + 1}, {"tags": []}, {"sig": "00" * 64}):
            self.assertFalse(nostr.verify_event({**event, **change}))

    def test_gift_wrap_round_trip(self):
        alice, bob, eve = (nostr.generate_key() for _ in range(3))
        inner = nostr.rumor(nostr.public_key(alice), 14, "你好，Bob", [["p", nostr.public_key(bob)]])
        gift = nostr.wrap(alice, nostr.public_key(bob), inner)
        self.assertEqual(gift["kind"], 1059)
        self.assertNotEqual(gift["pubkey"], nostr.public_key(alice))  # a one-time key
        self.assertLessEqual(gift["created_at"], time.time())
        self.assertGreater(gift["created_at"], time.time() - 2 * 86400 - 5)
        opened = nostr.unwrap(bob, gift)
        self.assertEqual((opened["content"], opened["pubkey"], opened["id"]), ("你好，Bob", nostr.public_key(alice), inner["id"]))
        with self.assertRaisesRegex(ValueError, "not addressed"):
            nostr.unwrap(eve, gift)
        with self.assertRaisesRegex(ValueError, "not a gift wrap"):
            nostr.unwrap(bob, {**gift, "content": gift["content"][:-4] + "AAA="})

    def test_a_rumor_in_someone_elses_name_is_refused(self):
        """Eve seals a rumor that claims to be Alice's: the seal's signature is Eve's, so it does not open."""
        alice, bob, eve = (nostr.generate_key() for _ in range(3))
        forged = nostr.rumor(nostr.public_key(alice), 14, "I am Alice", [["p", nostr.public_key(bob)]])
        with self.assertRaisesRegex(ValueError, "not the sealer's"):
            nostr.unwrap(bob, nostr.wrap(eve, nostr.public_key(bob), forged))


# ---------------------------------------------------------------------------------------------- identity


class Identity(unittest.TestCase):
    def setUp(self):
        self.owner, self.mind, self.other = (nostr.generate_key() for _ in range(3))
        self.mind_pk, self.owner_pk = nostr.public_key(self.mind), nostr.public_key(self.owner)

    def test_a_certificate_verifies(self):
        cert = nostr.delegation(self.owner, self.mind_pk, ["chat", "schedule"], days=30)
        self.assertEqual(cert["kind"], nostr.KIND_DELEGATION)
        self.assertTrue(nostr.verify_event(cert))  # any Nostr tool can check the signature
        info = nostr.check_delegation(cert, self.mind_pk, self.owner_pk)
        self.assertEqual((info["owner"], info["mindform"], info["scopes"]), (self.owner_pk, self.mind_pk, ["chat", "schedule"]))
        body = json.loads(cert["content"])
        self.assertEqual(set(body), {"v", "mindform", "owner", "scopes", "issued", "expires"})
        self.assertEqual(body["mindform"], nostr.npub(self.mind_pk))
        self.assertEqual(nostr.tag(cert, "expiration"), str(body["expires"]))

    def test_expired_early_wrong_owner_wrong_key_and_tampered(self):
        cert = nostr.delegation(self.owner, self.mind_pk, days=1, issued=time.time() - 2 * 86400)
        with self.assertRaisesRegex(nostr.Invalid, "expired"):
            nostr.check_delegation(cert)
        with self.assertRaisesRegex(nostr.Invalid, "not valid yet"):
            nostr.check_delegation(nostr.delegation(self.owner, self.mind_pk, issued=time.time() + 3600))
        cert = nostr.delegation(self.owner, self.mind_pk)
        with self.assertRaisesRegex(nostr.Invalid, "another owner"):
            nostr.check_delegation(cert, owner_pk=nostr.public_key(self.other))
        with self.assertRaisesRegex(nostr.Invalid, "another key"):
            nostr.check_delegation(cert, mind_pk=nostr.public_key(self.other))
        body = json.loads(cert["content"])
        forged = nostr.sign_event(self.other, cert["kind"], cert["content"], cert["tags"], cert["created_at"])  # Eve signs Alice's words
        with self.assertRaisesRegex(nostr.Invalid, "contradicts"):
            nostr.check_delegation(forged)
        with self.assertRaisesRegex(nostr.Invalid, "not a signed"):
            nostr.check_delegation({**cert, "content": json.dumps({**body, "scopes": ["all"]})})

    def test_revocation(self):
        cert = nostr.delegation(self.owner, self.mind_pk, issued=time.time() - 60)
        revoked = nostr.revocation(self.owner, self.mind_pk, "lost the laptop")
        with self.assertRaisesRegex(nostr.Invalid, "revoked"):
            nostr.check_delegation(cert, revocations=[revoked])
        # a revocation by someone else, of another key, or before the certificate does not count
        nostr.check_delegation(cert, revocations=[nostr.revocation(self.other, self.mind_pk)])
        nostr.check_delegation(cert, revocations=[nostr.revocation(self.owner, nostr.public_key(self.other))])
        later = nostr.delegation(self.owner, self.mind_pk, issued=time.time() + 5)
        nostr.check_delegation(later, now=time.time() + 10, revocations=[revoked])

    def test_the_mind_is_told_both_keys(self):
        sys.path.insert(0, str(REPO / "body" / "kernel"))
        import prompt

        facts = {"mind": {"name": "aki", "npub": "npub1mind"}, "owner": {"name": "o", "timezone": "UTC", "addresses": [], "npub": "npub1owner"}}
        self.assertIn("你在 Nostr 上的公钥：npub1mind；主人的：npub1owner。", prompt.render("system", facts))

    def test_succession(self):
        new = nostr.generate_key()
        event = nostr.succession(self.mind, nostr.public_key(new))
        self.assertEqual(nostr.check_succession(event), (self.mind_pk, nostr.public_key(new)))
        with self.assertRaises(nostr.Invalid):
            nostr.check_succession(nostr.sign_event(self.other, event["kind"], event["content"], event["tags"]))


class Masters(unittest.TestCase):
    """The owner's grant that a key, or whoever redeems an invitation, is a master of one Mindform."""

    def setUp(self):
        self.owner, self.mind, self.ann, self.eve = (nostr.generate_key() for _ in range(4))
        self.owner_pk, self.mind_pk, self.ann_pk = (nostr.public_key(k) for k in (self.owner, self.mind, self.ann))

    def test_a_grant_verifies(self):
        grant = nostr.master_grant(self.owner, self.mind_pk, self.ann_pk, days=30)
        self.assertEqual((grant["kind"], nostr.tag(grant, "d"), nostr.tag(grant, "p")), (30571, f"{self.mind_pk}:{self.ann_pk}", self.mind_pk))
        info = nostr.check_master(grant, self.mind_pk, self.owner_pk)
        self.assertEqual((info["master"], info["invite"], info["expires"] - info["issued"]), (self.ann_pk, None, 30 * 86400))
        for_invite = nostr.master_grant(self.owner, self.mind_pk, invite="ab" * 32, days=7)
        self.assertEqual(nostr.check_master(for_invite, self.mind_pk, self.owner_pk)["invite"], "ab" * 32)

    def test_another_owner_another_mindform_expired_early_and_tampered(self):
        grant = nostr.master_grant(self.owner, self.mind_pk, self.ann_pk, days=30)
        now = time.time()
        for pattern, args, kw in (
            ("another owner", (grant, self.mind_pk, nostr.public_key(self.eve)), {}),
            ("another Mindform", (grant, nostr.public_key(self.eve), self.owner_pk), {}),
            ("expired", (grant, self.mind_pk, self.owner_pk), {"now": now + 31 * 86400}),
            ("not valid yet", (grant, self.mind_pk, self.owner_pk), {"now": now - 3600}),
            ("another owner", (nostr.master_grant(self.eve, self.mind_pk, self.ann_pk), self.mind_pk, self.owner_pk), {}),  # signed by someone else
            ("not a signed grant", ({**grant, "content": grant["content"].replace(nostr.npub(self.ann_pk), nostr.npub(nostr.public_key(self.eve)))}, self.mind_pk, self.owner_pk), {}),
            ("not a signed grant", (nostr.delegation(self.owner, self.mind_pk), self.mind_pk, self.owner_pk), {}),
        ):
            with self.assertRaisesRegex(nostr.Invalid, pattern):
                nostr.check_master(*args, **kw)
        # a grant whose content names another owner than its signer, or another key than its `d`
        body = json.loads(grant["content"])
        lying = nostr.sign_event(self.eve, 30571, json.dumps(body), grant["tags"], created_at=grant["created_at"])
        with self.assertRaisesRegex(nostr.Invalid, "contradicts"):
            nostr.check_master(lying, self.mind_pk, self.owner_pk)
        moved = nostr.sign_event(self.owner, 30571, json.dumps({**body, "master": nostr.npub(nostr.public_key(self.eve))}), grant["tags"], created_at=grant["created_at"])
        with self.assertRaisesRegex(nostr.Invalid, "contradicts"):
            nostr.check_master(moved, self.mind_pk, self.owner_pk)

    def test_withdrawal(self):
        grant = nostr.master_grant(self.owner, self.mind_pk, self.ann_pk, issued=time.time() - 100)
        at = grant["created_at"]
        check = lambda *events, **kw: nostr.check_master(grant, self.mind_pk, self.owner_pk, withdrawals=events, **kw)  # noqa: E731
        with self.assertRaisesRegex(nostr.Invalid, "withdrawn"):
            check(nostr.master_withdrawal(self.owner, self.mind_pk, self.ann_pk))
        with self.assertRaisesRegex(nostr.Invalid, "withdrawn"):
            check(nostr.revocation(self.owner, self.ann_pk, "lost"))  # the owner revoked the master's key
        check(nostr.master_withdrawal(self.owner, self.mind_pk, self.ann_pk, at=at - 1))  # an earlier one: the grant is newer
        check(nostr.master_withdrawal(self.eve, self.mind_pk, self.ann_pk))  # not the owner's
        check(nostr.master_withdrawal(self.owner, nostr.public_key(self.eve), self.ann_pk))  # for another Mindform
        check(nostr.master_withdrawal(self.owner, self.mind_pk, nostr.public_key(self.eve)))  # for another key
        check(nostr.master_withdrawal(self.owner, self.mind_pk, invite="ab" * 32))
        for_invite = nostr.master_grant(self.owner, self.mind_pk, invite="ab" * 32, issued=at)
        gone = nostr.master_withdrawal(self.owner, self.mind_pk, self.ann_pk)  # whoever redeemed it is withdrawn by key
        nostr.check_master(for_invite, self.mind_pk, self.owner_pk, withdrawals=[gone])
        with self.assertRaisesRegex(nostr.Invalid, "withdrawn"):
            nostr.check_master(for_invite, self.mind_pk, self.owner_pk, withdrawals=[gone], master_pk=self.ann_pk)
        with self.assertRaisesRegex(nostr.Invalid, "withdrawn"):
            nostr.check_master(for_invite, self.mind_pk, self.owner_pk, withdrawals=[nostr.master_withdrawal(self.owner, self.mind_pk, invite="ab" * 32)])


class Invites(unittest.TestCase):
    def test_the_register_counts_in_one_place(self):
        sk = nostr.generate_key()
        register = invites.Register(tempfile.mkdtemp(prefix="mindform-register-"))
        payload, token = invites.make_invite(sk, "wss://relay.example", "aki", "bob", int(time.time()) + 60, 2)
        register.add(payload, "friend", "bob", via="ann")
        self.assertNotIn(payload["sig"], register.path.read_text())  # who reads the register holds no invitation
        self.assertEqual(register.path.stat().st_mode & 0o077, 0)
        short = invites.short_of(payload)
        self.assertEqual((register.find(token)[0], register.find(short)[0], register.find(short, nostr.public_key(sk))[0]), (payload["id"],) * 3)
        self.assertEqual(register.find(short, nostr.public_key(nostr.generate_key())), (None, None))  # another Mindform's key
        self.assertEqual(register.find(short[:-2] + "AA"), (None, None))
        self.assertEqual(register.find(invites.token_of({**payload, "max_uses": 99})), (None, None))  # not what was signed
        self.assertEqual(register.use(payload["id"], "ann", "web")["used"], 1)
        other = invites.Register(register.folder.parent.parent)  # another process: the same file
        self.assertEqual(other.use(payload["id"], "npub1x", "nostr")["used"], 2)
        for who, where in (("cy", "web"), ("npub1y", "nostr")):
            with self.assertRaises(invites.Refused) as refused:
                register.use(payload["id"], who, where)
            self.assertEqual(refused.exception.reason, "used up")
        with self.assertRaises(invites.Refused) as refused:
            register.use(payload["id"], "npub1x", "nostr")
        self.assertEqual(refused.exception.reason, "already redeemed by this key")
        with self.assertRaises(invites.Refused) as refused:
            register.use("00" * 32, "cy", "web")
        self.assertEqual(refused.exception.reason, "unknown invitation")
        listed = register.listing()
        self.assertEqual((listed[0]["state"], listed[0]["via"], [(b["who"], b["where"]) for b in listed[0]["by"]]), ("used up", "ann", [("ann", "web"), ("npub1x", "nostr")]))
        self.assertNotIn("payload", listed[0])
        with self.assertRaises(ValueError):
            register.add(payload, "blocked")
        self.assertEqual(register.revoke(payload["id"][:8]), payload["id"])
        self.assertEqual(register.listing()[0]["state"], "revoked")
        with self.assertRaises(ValueError):
            register.revoke("")

    def test_tokens(self):
        sk = nostr.generate_key()
        payload, token = gate_mod.make_invite(sk, "wss://relay.example", "Aki <&>", "Bob", int(time.time()) + 60, 1)
        self.assertTrue(token.startswith("mindgate-invite://"))
        self.assertEqual(gate_mod.read_invite(token)["id"], payload["id"])
        expired, token2 = gate_mod.make_invite(sk, "", "", "", int(time.time()) - 1, 1)
        with self.assertRaisesRegex(ValueError, "expired"):
            gate_mod.read_invite(token2)
        import base64

        forged = {**payload, "max_uses": 0}
        token3 = "mindgate-invite://" + base64.urlsafe_b64encode(json.dumps(forged).encode()).decode().rstrip("=")
        with self.assertRaisesRegex(ValueError, "signature"):
            gate_mod.read_invite(token3)
        with self.assertRaisesRegex(ValueError, "not an invitation"):
            gate_mod.read_invite("mindgate-invite://bm9wZQ")

    def test_canonical_form_is_gos(self):
        self.assertEqual(gate_mod.go_json({"b": "<&>", "a": 1, "c": "中 "}), '{"a":1,"b":"\\u003c\\u0026\\u003e","c":"中\\u2028"}')


class BootIdentity(unittest.TestCase):
    """`mindform identity`: the owner's key on the host, the Mindform's in its secrets, the certificate between."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-identity-"))
        self.home, self.owner_file = self.tmp / "body", self.tmp / "keys" / "owner.nsec"
        self.env = dict(os.environ, HOME=str(self.tmp), MINDFORM_HOME=str(self.home), MINDFORM_OWNER_KEY=str(self.owner_file))
        (self.tmp / "seed.md").write_text("测试\n")
        self.boot("init", str(self.home), "--name", "testa", "--description", str(self.tmp / "seed.md"), "--owner", "o", "--timezone", "UTC")

    def boot(self, *argv, check=True, stdin=None):
        result = subprocess.run([sys.executable, str(REPO / "mindform"), *argv], env=self.env, capture_output=True, text=True, input=stdin or "")
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def secrets(self):
        lines = (self.home / ".mindform" / "secrets.env").read_text().splitlines()
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def settings(self):
        import tomllib

        return tomllib.loads((self.home / "mindform.toml").read_text())

    def cert(self):
        return json.loads((self.home / ".mindform" / "identity" / "delegation.json").read_text())

    def published(self):
        return [json.loads(p.read_text()) for p in sorted((self.home / ".mindform" / "identity" / "publish").glob("*.json"))]

    def test_init_delegate_rotate_revoke(self):
        out = self.boot("identity", "init").stdout
        sk, owner = nostr.decode_nsec(self.secrets()["MINDFORM_NSEC"]).hex(), nostr.decode_nsec(self.owner_file.read_text().strip()).hex()
        self.assertEqual(self.owner_file.stat().st_mode & 0o777, 0o600)
        self.assertFalse(str(self.owner_file).startswith(str(self.home)))
        settings = self.settings()
        self.assertEqual(settings["mind"]["npub"], nostr.npub(nostr.public_key(sk)))
        self.assertEqual(settings["owner"]["npub"], nostr.npub(nostr.public_key(owner)))
        self.assertEqual(settings["modules"]["gate"]["secrets"], ["MINDFORM_NSEC", "MINDFORM_NSEC_PREVIOUS"])
        self.assertEqual(self.secrets()["MINDFORM_NSEC_PREVIOUS"], "")
        info = nostr.check_delegation(self.cert(), nostr.public_key(sk), nostr.public_key(owner))
        self.assertEqual(info["scopes"], ["chat"])
        self.assertAlmostEqual(info["expires"] - info["issued"], 365 * 86400, delta=2)
        notices = "".join(p.read_text() for p in (self.home / ".mindform" / "notices").glob("*"))
        self.assertIn(settings["mind"]["npub"], notices)
        self.assertIn("this Mindform has a key already", self.boot("identity", "init", check=False).stderr)

        self.boot("identity", "delegate", "--scopes", "chat,schedule", "--days", "30")
        self.assertEqual(nostr.check_delegation(self.cert(), nostr.public_key(sk))["scopes"], ["chat", "schedule"])
        old_cert = self.cert()
        self.assertIn("certificate valid: scopes chat, schedule", self.boot("identity", "show").stdout)

        self.boot("identity", "rotate")
        new = nostr.decode_nsec(self.secrets()["MINDFORM_NSEC"]).hex()
        self.assertNotEqual(new, sk)
        self.assertEqual(self.secrets()["MINDFORM_NSEC_PREVIOUS"], nostr.nsec(sk))
        self.assertEqual(self.settings()["mind"]["npub"], nostr.npub(nostr.public_key(new)))
        self.assertEqual(nostr.check_delegation(self.cert(), nostr.public_key(new), nostr.public_key(owner))["scopes"], ["chat", "schedule"])
        succession = json.loads((self.home / ".mindform" / "identity" / "succession.json").read_text())
        self.assertEqual(nostr.check_succession(succession), (nostr.public_key(sk), nostr.public_key(new)))
        with self.assertRaisesRegex(nostr.Invalid, "revoked"):
            nostr.check_delegation(old_cert, revocations=self.published())
        shown = self.boot("identity", "show").stdout
        self.assertIn("rotated", shown)

        self.boot("identity", "revoke", "--reason", "lost")
        self.assertIn("certificate NOT valid: the key was revoked", self.boot("identity", "show").stdout)
        everything = out + shown + self.boot("identity", "show").stdout
        for key in (sk, new, owner):
            self.assertNotIn(key, everything)
            self.assertNotIn(nostr.nsec(key), everything)

    def masters(self):
        return [json.loads(p.read_text()) for p in sorted((self.home / ".mindform" / "identity" / "masters").glob("*.json"))]

    def test_masters_are_the_owners_to_make(self):
        self.boot("identity", "init")
        sk, owner = nostr.decode_nsec(self.secrets()["MINDFORM_NSEC"]).hex(), nostr.decode_nsec(self.owner_file.read_text().strip()).hex()
        mind_pk, owner_pk = nostr.public_key(sk), nostr.public_key(owner)
        ann, bob = nostr.public_key(nostr.generate_key()), nostr.generate_key()
        out = self.boot("identity", "grant-master", nostr.npub(ann), "--days", "30").stdout
        self.assertIn(nostr.npub(ann), out)
        (grant,) = self.masters()
        info = nostr.check_master(grant, mind_pk, owner_pk)
        self.assertEqual((info["master"], round((info["expires"] - info["issued"]) / 86400)), (ann, 30))
        self.assertEqual(list((self.home / ".mindform" / "identity" / "publish").glob("*master*")), [])  # who is a master is not published
        self.assertIn(f"master    {nostr.npub(ann)}", self.boot("identity", "show").stdout)
        for bad in ([], ["not-an-npub"], [nostr.npub(owner_pk)], [nostr.npub(mind_pk)]):
            self.assertNotEqual(self.boot("identity", "grant-master", *bad, check=False).returncode, 0, bad)
        self.owner_file.rename(self.owner_file.with_suffix(".away"))  # without the owner's key nobody is made a master
        self.assertIn("no owner key", self.boot("identity", "grant-master", nostr.npub(nostr.public_key(bob)), check=False).stderr)
        self.assertIn("no owner key", self.boot("identity", "invite-master", check=False).stderr)
        self.owner_file.with_suffix(".away").rename(self.owner_file)

        self.boot("identity", "revoke-master", nostr.npub(ann))
        events = self.masters()
        with self.assertRaisesRegex(nostr.Invalid, "withdrawn"):
            nostr.check_master(grant, mind_pk, owner_pk, withdrawals=events)
        self.assertIn("master    NOT valid (the grant was withdrawn)", self.boot("identity", "show").stdout)
        self.boot("identity", "grant-master", nostr.npub(ann))  # again, in the same second or not: it holds
        again = next(e for e in self.masters() if e["kind"] == 30571)
        self.assertEqual(nostr.check_master(again, mind_pk, owner_pk, now=again["created_at"], withdrawals=self.masters())["master"], ann)

        out = self.boot("identity", "invite-master", "--name", "bob").stdout
        token = next(line for line in out.splitlines() if line.startswith("mindgate-invite://"))
        payload = invites.read_invite(token)  # signed with the Mindform's key: any MindGate client redeems it
        self.assertEqual((payload["issuer_npub"], payload["max_uses"], payload["redeemer_label_hint"]), (nostr.npub(mind_pk), 1, "bob"))
        self.assertAlmostEqual(payload["expires_at"] - time.time(), 7 * 86400, delta=10)
        for_invite = next(e for e in self.masters() if e["kind"] == 30571 and "invite" in json.loads(e["content"]))
        self.assertEqual(nostr.check_master(for_invite, mind_pk, owner_pk, withdrawals=self.masters())["invite"], payload["id"])
        register = invites.Register(self.home)
        self.assertEqual((register.read()[payload["id"]]["tier"], register.find(token)[0]), ("master", payload["id"]))
        self.assertIn("whoever redeems invitation", self.boot("identity", "show").stdout)
        self.boot("identity", "revoke-master", payload["id"][:10])
        with self.assertRaisesRegex(nostr.Invalid, "withdrawn"):
            nostr.check_master(for_invite, mind_pk, owner_pk, withdrawals=self.masters())
        self.assertTrue(register.read()[payload["id"]]["revoked"])
        self.assertNotEqual(self.boot("identity", "revoke-master", "nothing", check=False).returncode, 0)

        self.boot("identity", "rotate")  # a master of the old key is one of the new
        new_pk = nostr.public_key(nostr.decode_nsec(self.secrets()["MINDFORM_NSEC"]).hex())
        carried = [e for e in self.masters() if e["kind"] == 30571 and nostr.tag(e, "p") == new_pk]
        self.assertEqual([nostr.check_master(e, new_pk, owner_pk, now=e["created_at"], withdrawals=self.masters())["master"] for e in carried], [ann])
        notices = "".join(p.read_text() for p in (self.home / ".mindform" / "notices").glob("*"))
        self.assertIn(f"made {nostr.npub(ann)} a master", notices)
        everything = out + self.boot("identity", "show").stdout + notices
        for key in (sk, owner):
            self.assertNotIn(key, everything)
            self.assertNotIn(nostr.nsec(key), everything)

    def test_an_imported_owner_key_and_no_owner_key(self):
        owner = nostr.generate_key()
        self.boot("identity", "init", "--import-owner", stdin=nostr.nsec(owner) + "\n")
        self.assertEqual(self.settings()["owner"]["npub"], nostr.npub(nostr.public_key(owner)))
        self.owner_file.unlink()
        self.assertIn("no owner key", self.boot("identity", "delegate", check=False).stderr)


# ------------------------------------------------------------------------------------------------- relay


class Client:
    def __init__(self, ws):
        self.ws = ws

    @classmethod
    async def connect(cls, url):
        client = cls(await websockets.connect(url))
        client.challenge = json.loads(await client.ws.recv())[1]
        return client

    async def ask(self, message):
        await self.ws.send(json.dumps(message))
        return json.loads(await asyncio.wait_for(self.ws.recv(), 5))

    async def auth(self, sk, url):
        return await self.ask(["AUTH", nostr.sign_event(sk, 22242, "", [["relay", url], ["challenge", self.challenge]])])

    async def req(self, *filters):
        await self.ws.send(json.dumps(["REQ", "s", *filters]))
        got = []
        while True:
            message = json.loads(await asyncio.wait_for(self.ws.recv(), 5))
            if message[0] != "EVENT":
                return got, message
            got.append(message[2])


class RelayTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="mindform-relay-"))
        self.alice, self.bob, self.eve = (nostr.generate_key() for _ in range(3))
        (self.folder / "policy.json").write_text(json.dumps({"members": [nostr.npub(nostr.public_key(k)) for k in (self.alice, self.bob)]}))
        self.relay = relay_mod.Relay(str(self.folder / "relay.db"), str(self.folder / "policy.json"))
        self.url = f"ws://127.0.0.1:{await self.relay.listen()}"

    async def asyncTearDown(self):
        await self.relay.close()

    async def test_members_policy_and_reading_wraps(self):
        bob_pk = nostr.public_key(self.bob)
        client = await Client.connect(self.url)
        gift = nostr.wrap(self.alice, bob_pk, nostr.rumor(nostr.public_key(self.alice), 14, "hi", [["p", bob_pk]]))
        self.assertEqual((await client.ask(["EVENT", gift]))[2], True)
        stranger = nostr.public_key(self.eve)
        refused = nostr.wrap(self.alice, stranger, nostr.rumor(nostr.public_key(self.alice), 14, "hi", [["p", stranger]]))
        self.assertEqual((await client.ask(["EVENT", refused]))[2:], [False, "blocked: not addressed to a member of this relay"])
        self.assertFalse((await client.ask(["EVENT", nostr.sign_event(self.eve, 10050, "")]))[2])  # not a member's
        self.assertFalse((await client.ask(["EVENT", nostr.sign_event(self.alice, 1, "a note")]))[2])  # not a kind it keeps
        self.assertEqual((await client.ask(["EVENT", {**gift, "content": "x"}]))[2:], [False, "invalid: bad id or signature"])
        # wraps are read by their recipient only
        got, end = await client.req({"kinds": [1059], "#p": [bob_pk]})
        self.assertEqual((got, end[0], end[2][:13]), ([], "CLOSED", "auth-required"))
        self.assertTrue((await client.auth(self.eve, self.url))[2])
        got, end = await client.req({"kinds": [1059], "#p": [bob_pk]})
        self.assertEqual((got, end[0]), ([], "CLOSED"))
        self.assertTrue((await client.auth(self.bob, self.url))[2])
        got, end = await client.req({"kinds": [1059], "#p": [bob_pk]})
        self.assertEqual(([e["id"] for e in got], end[0]), ([gift["id"]], "EOSE"))
        # a bad AUTH is refused
        bad = nostr.sign_event(self.bob, 22242, "", [["challenge", "other"]])
        self.assertFalse((await client.ask(["AUTH", bad]))[2])

    async def test_certificates_are_public_and_replaced(self):
        mind = nostr.public_key(self.bob)
        client = await Client.connect(self.url)
        first = nostr.delegation(self.alice, mind, issued=time.time() - 10)
        second = nostr.delegation(self.alice, mind, ["chat", "more"])
        self.assertTrue((await client.ask(["EVENT", first]))[2])
        self.assertTrue((await client.ask(["EVENT", second]))[2])
        got, end = await client.req({"kinds": [nostr.KIND_DELEGATION], "#d": [mind]})
        self.assertEqual([e["id"] for e in got], [second["id"]])
        self.assertEqual((await client.ask(["EVENT", first]))[3], "duplicate: already have it")

    async def test_live_events_and_nip11(self):
        bob_pk = nostr.public_key(self.bob)
        reader = await Client.connect(self.url)
        await reader.auth(self.bob, self.url)
        await reader.req({"kinds": [1059], "#p": [bob_pk]})
        writer = await Client.connect(self.url)
        gift = nostr.wrap(self.alice, bob_pk, nostr.rumor(nostr.public_key(self.alice), 14, "live", [["p", bob_pk]]))
        await writer.ask(["EVENT", gift])
        message = json.loads(await asyncio.wait_for(reader.ws.recv(), 5))
        self.assertEqual((message[0], message[2]["id"]), ("EVENT", gift["id"]))

        def info():
            import urllib.request

            request = urllib.request.Request(self.url.replace("ws:", "http:"), headers={"Accept": "application/nostr+json"})
            with urllib.request.urlopen(request, timeout=5) as reply:
                return json.load(reply)

        self.assertIn(42, (await asyncio.to_thread(info))["supported_nips"])


# ---------------------------------------------------------------------------------------------- the gate


class Mind:
    """A gate module in its own process, and a node standing for the Mindform it belongs to."""

    def __init__(self, test, name, relay, owner=None, sk=None, config=None, previous=None):
        self.test, self.name = test, name
        self.sk = sk or nostr.generate_key()
        self.pk = nostr.public_key(self.sk)
        self.npub = nostr.npub(self.pk)
        self.home = Path(tempfile.mkdtemp(prefix=f"mindform-gate-{name}-"))
        self.identity = self.home / "identity"
        (self.identity / "publish").mkdir(parents=True)
        self.port = free_port()
        self.config = {"relays": [relay], "owner": owner or "", "identity": str(self.identity), "name": name, "publish_timeout": 5, **(config or {})}
        self.previous = previous
        self.got = []

    async def start(self):
        env = dict(os.environ, PYTHONPATH=str(LIB), MINDFORM_HOME=str(self.home), MINDFORM_NSEC=nostr.nsec(self.sk))
        if self.previous:
            env["MINDFORM_NSEC_PREVIOUS"] = nostr.nsec(self.previous)
        self.log = open(self.home / "gate.log", "w")
        self.proc = subprocess.Popen(
            [sys.executable, str(REPO / "body" / "modules" / "gate" / "node.py"), "--port", str(self.port), "--data", str(self.home / "data"), "--config", json.dumps(self.config)],
            env=env, stdout=self.log, stderr=subprocess.STDOUT,
        )  # fmt: skip
        self.peer = Node(f"mind-{self.name}", inputs=[Port("sense", ["*/*"])])

        def on_hello(conn):
            mirror = [Port(p.id, p.types) for p in conn.peer_inputs.values()]
            if set(conn.outputs) != {p.id for p in mirror}:
                conn.describe(outputs=mirror)
            conn.patch_all("sense")

        self.peer.on_hello = on_hello
        self.peer.on_signal = lambda conn, input_id, signal, meta: self.got.append((meta["output"], signal.data))
        self.peer.dial(f"ws://127.0.0.1:{self.port}")
        await self.test.until(self.patched, 10)
        return self

    def patched(self):
        if not self.peer.conns:
            return False
        conn = next(iter(self.peer.conns))
        heard = {output for output, _, accepted in conn.subscribed.values() if accepted}
        return bool(conn.peer_inputs) and all(conn.subscribers(p) for p in conn.peer_inputs) and heard == set(conn.peer_outputs)

    async def stop(self):
        await self.peer.close()
        self.proc.terminate()
        self.proc.wait(5)
        self.log.close()

    def emit(self, port, data):
        self.test.assertTrue(self.peer.send(port, jsonsig(data)), f"{port} is not wired")

    def of(self, output):
        return [data for name, data in self.got if name == output]

    async def wait(self, output, condition=lambda d: True, seconds=10):
        await self.test.until(lambda: any(condition(d) for d in self.of(output)), seconds, f"{self.name}: no {output}; got {self.got}")
        return next(d for d in self.of(output) if condition(d))


class GateRelayCase(unittest.IsolatedAsyncioTestCase):
    """A relay, and gates started on it."""

    async def asyncSetUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="mindform-gate-relay-"))
        self.relay = relay_mod.Relay(str(self.folder / "relay.db"))
        self.url = f"ws://127.0.0.1:{await self.relay.listen()}"
        self.minds = []

    async def asyncTearDown(self):
        for mind in self.minds:
            await mind.stop()
        await self.relay.close()

    async def until(self, condition, seconds=10, message="timed out"):
        for _ in range(int(seconds / 0.05)):
            if condition():
                return
            await asyncio.sleep(0.05)
        self.fail(message)

    async def mind(self, name, **kw):
        mind = await Mind(self, name, self.url, **kw).start()
        self.minds.append(mind)
        return mind

    async def connected(self, *minds):
        """Every gate has subscribed at the relay."""
        await self.until(lambda: sum(1 for c in self.relay.clients.values() if c["subs"]) >= len(minds), 10, "the gates did not subscribe")

    async def befriend(self, a, b, tier="friend"):
        a.emit("contact", {"add": b.npub, "name": b.name, "tier": tier})
        await a.wait("contacts", lambda d: d.get("changed") == b.npub)


class GateCase(GateRelayCase):
    async def test_two_minds_talk_with_acks(self):
        aki, mio = await self.mind("aki"), await self.mind("mio")
        await self.connected(aki, mio)
        await self.befriend(aki, mio)
        await self.befriend(mio, aki)
        aki.emit("send", {"to": "mio", "text": "早上好，姐姐"})
        message = await mio.wait("message")
        self.assertEqual((message["from"], message["name"], message["tier"], message["type"], message["text"]), (aki.npub, "aki", "friend", "chat", "早上好，姐姐"))
        relayed = await aki.wait("ack", lambda d: d["status"] == "relayed")
        self.assertEqual((relayed["id"], relayed["relays"], relayed["name"]), (message["id"], [self.url], "mio"))
        stored = await aki.wait("ack", lambda d: d["status"] == "stored")
        self.assertEqual(stored["id"], message["id"])
        mio.emit("send", {"to": aki.npub, "text": "早", "ref": message["id"]})
        reply = await aki.wait("message")
        self.assertEqual((reply["text"], reply["ref"]), ("早", message["id"]))
        self.assertNotIn("delegation", reply)

    async def test_a_wrap_is_delivered_once(self):
        aki, mio = await self.mind("aki"), await self.mind("mio")
        await self.connected(aki, mio)
        await self.befriend(mio, aki)
        inner = nostr.rumor(aki.pk, 14, json.dumps({"v": 1, "type": "chat", "text": "once"}), [["p", mio.pk]])
        gift = nostr.wrap(aki.sk, mio.pk, inner)
        client = await Client.connect(self.url)
        await client.ask(["EVENT", gift])
        await client.ask(["EVENT", nostr.wrap(aki.sk, mio.pk, inner)])  # the same message in another wrap
        await mio.wait("message")
        await mio.stop()  # and again after a restart, from the relay's store
        self.minds.remove(mio)
        again = Mind(self, "mio", self.url, sk=mio.sk)
        again.home, again.identity, again.config = mio.home, mio.identity, mio.config
        await again.start()
        self.minds.append(again)
        await asyncio.sleep(2.5)
        self.assertEqual(len(mio.of("message")) + len(again.of("message")), 1)

    async def test_tiers(self):
        owner = nostr.generate_key()
        aki = await self.mind("aki", owner=nostr.npub(nostr.public_key(owner)))
        friend, acquaintance, stranger, blocked = (nostr.generate_key() for _ in range(4))
        await self.connected(aki)
        await self.befriend(aki, type("C", (), {"npub": nostr.npub(nostr.public_key(acquaintance)), "name": "aq"}), "acquaintance")
        aki.emit("contact", {"block": nostr.npub(nostr.public_key(blocked))})
        await aki.wait("contacts", lambda d: d.get("changed") == nostr.npub(nostr.public_key(blocked)))
        client = await Client.connect(self.url)

        async def say(sk, text, kind="chat", **more):
            envelope = {"v": 1, "type": kind, **({"text": text} if text else {}), **more}
            inner = nostr.rumor(nostr.public_key(sk), 14, json.dumps(envelope), [["p", aki.pk]])
            await client.ask(["EVENT", nostr.wrap(sk, aki.pk, inner)])
            return inner["id"]

        aki.emit("state", {"status": "idle"})
        await asyncio.sleep(0.3)
        await say(blocked, "let me in")
        await say(acquaintance, "about the bicycle")
        await say(stranger, "hello, I am a stranger")
        await say(friend, "drop that", kind="command", command={"name": "rm", "args": {}})
        command = await say(owner, "", kind="command", command={"name": "pace", "args": {"minutes": 45}})
        message = await aki.wait("message")
        self.assertEqual((message["tier"], message["type"], message["command"], message["id"]), ("master", "command", {"name": "pace", "args": {"minutes": 45}}, command))
        await asyncio.sleep(1)
        self.assertEqual(len(aki.of("message")), 1)  # the blocked, the acquaintance, the stranger and a non-master command wait or are gone
        self.assertEqual(aki.of("digest") + aki.of("strangers"), [])
        aki.emit("state", {"status": "awake"})  # awake anyway: what is quiet comes now
        digest = await aki.wait("digest")
        self.assertEqual([(m["text"], m["name"], m["tier"]) for m in digest["messages"]], [("about the bicycle", "aq", "acquaintance")])
        summary = await aki.wait("strangers")
        self.assertEqual([(s["from"], s["messages"], s["preview"]) for s in summary["senders"]], [(nostr.npub(nostr.public_key(stranger)), 1, "hello, I am a stranger")])
        await say(stranger, "are you there?")
        await asyncio.sleep(1)
        self.assertEqual(len(aki.of("strangers")), 1)  # once a day at most
        aki.emit("look", {"from": nostr.npub(nostr.public_key(stranger))})
        full = await aki.wait("strangers", lambda d: "messages" in d)
        self.assertEqual([m["text"] for m in full["messages"]], ["hello, I am a stranger", "are you there?"])
        aki.emit("contact", {"add": nostr.npub(nostr.public_key(stranger)), "name": "newcomer"})  # what they wrote is delivered now
        await self.until(lambda: len(aki.of("message")) == 3)
        self.assertEqual([(m["name"], m["tier"]) for m in aki.of("message")[1:]], [("newcomer", "friend")] * 2)

    async def test_certificates_and_a_sibling(self):
        owner = nostr.generate_key()
        owner_npub = nostr.npub(nostr.public_key(owner))
        aki, mio = await self.mind("aki", owner=owner_npub), await self.mind("mio", owner=owner_npub)
        (aki.identity / "delegation.json").write_text(json.dumps(nostr.delegation(owner, aki.pk, ["chat"])))
        await self.connected(aki, mio)
        aki.emit("send", {"to": mio.npub, "text": "我是同一个主人的"})
        message = await mio.wait("message")
        self.assertEqual(message["tier"], "friend")  # not a contact, but a Mindform of the same owner
        self.assertEqual(message["delegation"]["owner"], owner_npub)
        self.assertEqual(message["delegation"]["scopes"], ["chat"])
        # the owner revokes the key: the relay has it, and the other gate asks for it before it believes a certificate
        (aki.identity / "delegation.json").write_text(json.dumps(nostr.delegation(owner, aki.pk, ["chat"], issued=time.time() - 30)))
        client = await Client.connect(self.url)
        await client.ask(["EVENT", nostr.revocation(owner, aki.pk, "test")])
        third = await self.mind("third", owner=owner_npub)
        await self.connected(aki, mio, third)
        aki.emit("send", {"to": third.npub, "text": "还是我"})
        await asyncio.sleep(2)
        self.assertEqual(third.of("message"), [])  # not a sibling any more: a stranger
        third.emit("look", {})
        held = await third.wait("strangers", lambda d: "messages" in d)
        self.assertEqual(held["messages"][0]["delegation"]["error"], "the key was revoked")

    async def test_a_rotated_key_keeps_its_contact(self):
        owner = nostr.generate_key()
        old, new = nostr.generate_key(), nostr.generate_key()
        friend = await self.mind("friend")
        aki = await self.mind("aki", sk=old)
        (aki.identity / "delegation.json").write_text(json.dumps(nostr.delegation(owner, aki.pk)))
        await self.connected(friend, aki)
        await self.befriend(friend, aki, "acquaintance")
        aki.emit("send", {"to": friend.npub, "text": "old key"})
        friend.emit("state", {"status": "awake"})
        await friend.wait("digest")
        await aki.stop()
        self.minds.remove(aki)
        moved = Mind(self, "aki", self.url, sk=new, previous=old)
        moved.home, moved.identity, moved.config = aki.home, aki.identity, aki.config
        (aki.identity / "delegation.json").write_text(json.dumps(nostr.delegation(owner, nostr.public_key(new))))
        (aki.identity / "succession.json").write_text(json.dumps(nostr.succession(old, nostr.public_key(new))))
        await moved.start()
        self.minds.append(moved)
        await self.connected(friend, moved)
        moved.emit("send", {"to": friend.npub, "text": "new key"})
        contacts = await friend.wait("contacts", lambda d: d.get("succeeded") == nostr.npub(nostr.public_key(old)))
        self.assertEqual([(c["npub"], c["name"], c["tier"]) for c in contacts["contacts"]], [(moved.npub, "aki", "acquaintance")])
        digest = await friend.wait("digest", lambda d: d["messages"][0]["text"] == "new key")
        self.assertEqual(digest["messages"][0]["succeeded"], nostr.npub(nostr.public_key(old)))
        # and what is still sent to the old key is read
        friend.emit("contact", {"add": nostr.npub(nostr.public_key(old)), "name": "old"})
        await friend.wait("contacts", lambda d: d.get("changed") == nostr.npub(nostr.public_key(old)))
        moved.emit("contact", {"add": friend.npub, "name": "friend"})
        await moved.wait("contacts")
        friend.emit("send", {"to": "old", "text": "to the old key"})
        message = await moved.wait("message")
        self.assertEqual((message["text"], message["to"]), ("to the old key", nostr.npub(nostr.public_key(old))))

    async def test_invitations(self):
        aki, mio = await self.mind("aki"), await self.mind("mio")
        await self.connected(aki, mio)
        aki.emit("invite", {"create": {"name": "姐姐", "tier": "acquaintance", "uses": 1}})
        created = await aki.wait("invite", lambda d: d["event"] == "created")
        mio.emit("invite", {"redeem": created["token"]})
        redeemed = await mio.wait("invite", lambda d: d["event"] == "redeemed")
        self.assertEqual((redeemed["issuer"], redeemed["name"], redeemed["relays"]), (aki.npub, "aki", [self.url]))
        joined = await aki.wait("invite", lambda d: d["event"] == "joined")
        self.assertEqual((joined["from"], joined["name"], joined["tier"]), (mio.npub, "姐姐", "acquaintance"))
        aki.emit("contact", {"list": True})
        listed = await aki.wait("contacts", lambda d: "changed" not in d)
        self.assertEqual([(c["npub"], c["name"]) for c in listed["contacts"]], [(mio.npub, "姐姐")])
        third = await self.mind("third")
        await self.connected(aki, mio, third)
        third.emit("invite", {"redeem": created["token"]})  # used up
        refused = await aki.wait("invite", lambda d: d["event"] == "refused")
        self.assertEqual((refused["from"], refused["reason"]), (third.npub, "used up"))
        aki.emit("invite", {"revoke": created["id"][:10]})
        await aki.wait("invite", lambda d: d["event"] == "revoked")
        mio.emit("invite", {"redeem": "mindgate-invite://garbage"})
        error = await mio.wait("error")
        self.assertIn("not an invitation", error["error"])

    async def error_for(self, mind, port, request):
        before = len(mind.of("error"))
        mind.emit(port, request)
        await self.until(lambda: len(mind.of("error")) > before, 10, f"no error for {request}")
        self.assertEqual(mind.of("error")[-1]["request"], request)
        return mind.of("error")[-1]["error"]

    async def test_no_port_makes_a_master(self):
        aki, mio = await self.mind("aki"), await self.mind("mio")
        await self.connected(aki, mio)
        self.assertIn("mindform identity", await self.error_for(aki, "invite", {"create": {"tier": "master"}}))
        self.assertIn("mindform identity", await self.error_for(aki, "contact", {"add": mio.npub, "name": "mio", "tier": "master"}))
        await self.befriend(aki, mio)
        self.assertIn("mindform identity", await self.error_for(aki, "contact", {"set": "mio", "tier": "master"}))
        mio.emit("invite", {"create": {}})
        created = await mio.wait("invite", lambda d: d["event"] == "created")
        self.assertIn("mindform identity", await self.error_for(aki, "invite", {"redeem": created["token"], "tier": "master"}))
        self.assertIn("mindform identity", await self.error_for(aki, "card", {"make": {"level": "master"}}))
        self.assertIn("friend or acquaintance", await self.error_for(aki, "invite", {"create": {"tier": "blocked"}}))
        aki.emit("contact", {"list": True})
        listed = await aki.wait("contacts", lambda d: "changed" not in d)
        self.assertEqual([(c["name"], c["tier"]) for c in listed["contacts"]], [("mio", "friend")])
        self.assertEqual([i for i in invites.Register(aki.home).read().values() if i["tier"] == "master"], [])
        self.assertEqual(aki.of("invite"), [])

    def command(self, client, to, sk, name):
        """A command to a gate, from a key, as a client sends one: the id of its rumor."""
        envelope = {"v": 1, "type": "command", "command": {"name": name, "args": {}}}
        inner = nostr.rumor(nostr.public_key(sk), 14, json.dumps(envelope), [["p", to.pk]])
        return client.ask(["EVENT", nostr.wrap(sk, to.pk, inner)]), inner["id"]

    async def taken(self, client, to, sk, name):
        """Is a command from this key taken by the gate? Sent with one from the owner after it, which always is."""
        sent, _ = self.command(client, to, sk, name)
        await sent
        await asyncio.sleep(0.3)
        sent, _ = self.command(client, to, self.owner, f"after-{name}")
        await sent
        await to.wait("message", lambda d: d.get("command", {}).get("name") == f"after-{name}")
        return any(d.get("command", {}).get("name") == name and d["tier"] == "master" for d in to.of("message"))

    async def test_a_master_is_one_by_the_owners_signature(self):
        self.owner, ann, eve = (nostr.generate_key() for _ in range(3))
        aki = await self.mind("aki", owner=nostr.npub(nostr.public_key(self.owner)))
        await self.connected(aki)
        client = await Client.connect(self.url)
        ann_pk, masters = nostr.public_key(ann), aki.identity / "masters"
        masters.mkdir()
        await self.befriend(aki, type("C", (), {"npub": nostr.npub(ann_pk), "name": "ann"}))
        self.assertFalse(await self.taken(client, aki, ann, "one"))  # a friend's command is dropped

        # signed by someone else, or by the owner for another Mindform, or for another key: no master
        (masters / "master-eve.json").write_text(json.dumps(nostr.master_grant(eve, aki.pk, ann_pk)))
        (masters / "master-other.json").write_text(json.dumps(nostr.master_grant(self.owner, nostr.public_key(eve), ann_pk)))
        (masters / "master-bob.json").write_text(json.dumps(nostr.master_grant(self.owner, aki.pk, nostr.public_key(eve))))
        self.assertFalse(await self.taken(client, aki, ann, "two"))

        (masters / "master-ann.json").write_text(json.dumps(nostr.master_grant(self.owner, aki.pk, ann_pk, issued=time.time() - 5)))
        self.assertTrue(await self.taken(client, aki, ann, "three"))  # the owner's grant: at once, without a restart
        aki.emit("contact", {"list": True})
        listed = await aki.wait("contacts", lambda d: "changed" not in d)
        self.assertEqual([(c["name"], c["tier"]) for c in listed["contacts"]], [("ann", "master")])
        self.assertEqual(json.loads((aki.home / "data" / "state.json").read_text())["contacts"][ann_pk]["tier"], "friend")  # what is kept says friend

        (masters / "withdrawn-ann.json").write_text(json.dumps(nostr.master_withdrawal(self.owner, aki.pk, ann_pk)))
        self.assertFalse(await self.taken(client, aki, ann, "four"))  # withdrawn: no more
        (masters / "withdrawn-ann.json").unlink()
        self.assertTrue(await self.taken(client, aki, ann, "five"))
        (aki.identity / "publish" / "revocation-ann.json").write_text(json.dumps(nostr.revocation(self.owner, ann_pk, "lost")))
        self.assertFalse(await self.taken(client, aki, ann, "six"))  # the owner revoked the key itself

    async def test_a_contact_set_to_master_before_is_a_friend(self):
        self.owner, ann = nostr.generate_key(), nostr.generate_key()
        ann_pk = nostr.public_key(ann)
        aki = Mind(self, "aki", self.url, owner=nostr.npub(nostr.public_key(self.owner)))
        (aki.home / "data").mkdir()
        old = {"contacts": {ann_pk: {"name": "ann", "tier": "master", "relays": [], "added": 1}},
               "invites": {"ab" * 32: {"created": 5, "expires": 0, "uses": 3, "used": 1, "by": ["npub1x"], "tier": "master", "name": "", "revoked": False},
                           "cd" * 32: {"created": 6, "expires": 0, "uses": 1, "used": 0, "by": [], "tier": "acquaintance", "name": "bob", "revoked": True}}}  # fmt: skip
        (aki.home / "data" / "state.json").write_text(json.dumps(old))
        self.minds.append(await aki.start())
        await self.connected(aki)
        client = await Client.connect(self.url)
        self.assertFalse(await self.taken(client, aki, ann, "one"))
        aki.emit("contact", {"list": True})
        listed = await aki.wait("contacts", lambda d: "changed" not in d)
        self.assertEqual([(c["name"], c["tier"]) for c in listed["contacts"]], [("ann", "friend")])
        aki.emit("invite", {"list": True})
        moved = (await aki.wait("invite", lambda d: d["event"] == "list"))["invites"]
        self.assertEqual([(i["id"][:2], i["tier"], i["used"], i["state"], i["by"]) for i in moved],
                         [("ab", "friend", 1, "open", [{"who": "npub1x", "where": "nostr", "time": 0}]), ("cd", "acquaintance", 0, "revoked", [])])  # fmt: skip
        await aki.stop()
        self.minds.remove(aki)
        log = (aki.home / "gate.log").read_text()  # said once, with what the owner does about it
        self.assertEqual((log.count("friends now"), log.count("moved to the register")), (1, 1))
        self.assertIn("mindform identity grant-master", log)
        self.minds.append(await aki.start())  # read again: nothing is left to say
        await aki.stop()
        self.minds.remove(aki)
        log = (aki.home / "gate.log").read_text()
        self.assertNotIn("friends now", log)
        self.assertNotIn("moved to the register", log)

    async def test_the_owners_invitation_makes_a_master(self):
        self.owner = nostr.generate_key()
        aki, mio, third = await self.mind("aki", owner=nostr.npub(nostr.public_key(self.owner))), await self.mind("mio"), await self.mind("third")
        await self.connected(aki, mio, third)
        client = await Client.connect(self.url)
        masters, register = aki.identity / "masters", invites.Register(aki.home)
        masters.mkdir()

        def invitation(signed_by=None):  # as `mindform identity invite-master` makes one
            payload, token = invites.make_invite(aki.sk, self.url, "aki", "", int(time.time()) + 3600, 1)
            register.add(payload, "master")
            if signed_by:
                (masters / f"invite-{payload['id'][:12]}.json").write_text(json.dumps(nostr.master_grant(signed_by, aki.pk, invite=payload["id"], days=1, issued=time.time() - 5)))
            return payload, token

        forged, token = invitation()  # in the register as a master's, without the owner's signature: as if the Mindform had written it
        third.emit("invite", {"redeem": token})
        refused = await aki.wait("invite", lambda d: d["event"] == "refused")
        self.assertEqual((refused["from"], refused["reason"]), (third.npub, "not the owner's"))
        others, token = invitation(signed_by=nostr.generate_key())  # signed, by someone who is not the owner
        third.emit("invite", {"redeem": token})
        await aki.wait("invite", lambda d: d["event"] == "refused" and d["id"] == others["id"])
        self.assertFalse(await self.taken(client, aki, third.sk, "one"))

        payload, token = invitation(signed_by=self.owner)
        mio.emit("invite", {"redeem": token})
        joined = await aki.wait("invite", lambda d: d["event"] == "joined")
        self.assertEqual((joined["from"], joined["tier"], joined["where"]), (mio.npub, "master", "nostr"))
        self.assertTrue(await self.taken(client, aki, mio.sk, "two"))
        third.emit("invite", {"redeem": token})  # one use
        await aki.wait("invite", lambda d: d["event"] == "refused" and d["id"] == payload["id"] and d["reason"] == "used up")
        self.assertFalse(await self.taken(client, aki, third.sk, "three"))

        (masters / "withdrawn.json").write_text(json.dumps(nostr.master_withdrawal(self.owner, aki.pk, invite=payload["id"])))
        self.assertFalse(await self.taken(client, aki, mio.sk, "four"))  # the owner withdrew the invitation: who redeemed it is a friend
        aki.emit("contact", {"list": True})
        listed = await aki.wait("contacts", lambda d: "changed" not in d)
        self.assertEqual([(c["npub"], c["tier"]) for c in listed["contacts"] if c["npub"] == mio.npub], [(mio.npub, "friend")])

    async def test_a_plain_nip17_client(self):
        """A standard client sends plain text: it is delivered, and the answer goes back as plain text."""
        aki = await self.mind("aki")
        person = nostr.generate_key()
        await self.connected(aki)
        aki.emit("contact", {"add": nostr.npub(nostr.public_key(person)), "name": "person"})
        await aki.wait("contacts")
        client = await Client.connect(self.url)
        inner = nostr.rumor(nostr.public_key(person), 14, "just text", [["p", aki.pk]])
        await client.ask(["EVENT", nostr.wrap(person, aki.pk, inner)])
        self.assertEqual((await aki.wait("message"))["text"], "just text")
        aki.emit("send", {"to": "person", "text": "plain answer"})
        await aki.wait("ack", lambda d: d["status"] == "relayed")
        await client.auth(person, self.url)
        got, _ = await client.req({"kinds": [1059], "#p": [nostr.public_key(person)]})
        self.assertEqual([nostr.unwrap(person, g)["content"] for g in got], ["plain answer"])

    async def test_bad_requests_and_no_relay(self):
        aki = await self.mind("aki", config={"relays": ["ws://127.0.0.1:9"], "publish_timeout": 1})
        aki.emit("send", {"to": "nobody", "text": "x"})
        self.assertIn("not a public key", (await aki.wait("error"))["error"])
        aki.emit("send", {"to": nostr.npub(aki.pk), "text": ""})
        await aki.wait("error", lambda d: "non-empty" in d["error"])
        aki.emit("contact", {"add": nostr.npub(aki.pk), "tier": "boss"})
        await aki.wait("error", lambda d: "tier is one of" in d["error"])
        aki.emit("send", {"to": nostr.npub(nostr.public_key(nostr.generate_key())), "text": "into the void"})
        failed = await aki.wait("ack", lambda d: d["status"] == "failed")
        self.assertIn("ws://127.0.0.1:9", failed["error"])

    async def test_no_secret_reaches_the_mind(self):
        aki, mio = await self.mind("aki"), await self.mind("mio")
        await self.connected(aki, mio)
        await self.befriend(mio, aki)
        aki.emit("send", {"to": mio.npub, "text": "secret?"})
        await mio.wait("message")
        await aki.wait("ack", lambda d: d["status"] == "relayed")
        said = json.dumps(aki.got + mio.got)
        for sk in (aki.sk, mio.sk):
            self.assertNotIn(sk, said)
            self.assertNotIn(nostr.nsec(sk), said)
        self.assertNotIn(nostr.conversation_key(aki.sk, mio.pk).hex(), said)


@unittest.skipUnless(os.environ.get("MINDFORM_EIDOS"), "MINDFORM_EIDOS names an eidos binary (eidopsyche's MindGate)")
class MindGateInterop(GateRelayCase):
    """The gate module and eidopsyche's MindGate (`eidos gate`, Go, go-nostr) on one relay: invitations both
    ways, messages both ways, and acks. The binary is in eidopsyche's image: `docker create` an
    eidopsyche-mindform image, `docker cp` its /usr/local/bin/eidos (tested with v0.16.0)."""

    def eidos(self, *argv, check=True):
        result = subprocess.run([os.environ["MINDFORM_EIDOS"], *argv, "--state-dir", str(self.state)], env=self.env,
                                capture_output=True, text=True, timeout=30)  # fmt: skip
        if check and result.returncode:
            self.fail(f"eidos {argv}: {result.stdout}{result.stderr}")
        return result.stdout

    async def eventually(self, argv, text, seconds=15):
        for _ in range(int(seconds / 0.5)):
            out = await asyncio.to_thread(self.eidos, *argv, check=False)
            if text in out:
                return out
            await asyncio.sleep(0.5)
        self.fail(f"eidos {argv} never showed {text!r}: {out}")

    async def test_with_mindgate(self):
        home = Path(tempfile.mkdtemp(prefix="mindform-eidos-"))
        self.state, self.env = home / "gate", dict(os.environ, HOME=str(home), EIDOS_NO_UPDATE_CHECK="1")
        await asyncio.to_thread(self.eidos, "gate", "init", "--home", self.url, "--label", "alice")
        log = open(home / "daemon.log", "w")
        daemon = subprocess.Popen([os.environ["MINDFORM_EIDOS"], "gate", "daemon", "--state-dir", str(self.state)], env=self.env, stdout=log, stderr=log)
        self.addCleanup(lambda: (daemon.terminate(), daemon.wait(5), log.close()))
        alice = await self.eventually(("gate", "whoami"), "[connected]")
        alice = next(line.split()[1] for line in alice.splitlines() if line.startswith("Npub:"))
        aki = await self.mind("aki")
        await self.connected(aki)
        token = next(line for line in (await asyncio.to_thread(self.eidos, "gate", "invite", "create")).splitlines() if line.startswith("mindgate-invite://"))
        aki.emit("invite", {"redeem": token})
        redeemed = await aki.wait("invite", lambda d: d["event"] == "redeemed")
        self.assertEqual((redeemed["issuer"], redeemed["name"]), (alice, "alice"))
        await self.eventually(("gate", "contacts"), aki.npub[:20])
        await asyncio.to_thread(self.eidos, "gate", "send", aki.npub, "hello from MindGate")  # the relay runs in this loop
        message = await aki.wait("message", seconds=20)
        self.assertEqual((message["from"], message["name"], message["tier"], message["text"]), (alice, "alice", "friend", "hello from MindGate"))
        aki.emit("send", {"to": "alice", "text": "你好，来自 Mindform", "ref": message["id"]})
        await self.eventually(("gate", "inbox"), "你好，来自 Mindform", 20)
        stored = await aki.wait("ack", lambda d: d["status"] == "stored", 20)
        self.assertEqual(stored["to"], alice)
        await self.eventually(("gate", "outbox"), "✓✓", 20)  # our ack of its message
        aki.emit("invite", {"create": {"name": "alice-2"}})
        created = await aki.wait("invite", lambda d: d["event"] == "created")
        await asyncio.to_thread(self.eidos, "gate", "redeem", created["token"])
        joined = await aki.wait("invite", lambda d: d["event"] == "joined", 20)
        self.assertEqual(joined["from"], alice)


if __name__ == "__main__":
    unittest.main()
