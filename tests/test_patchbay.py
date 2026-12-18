"""The Patchbay library against the specification."""

import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "body" / "lib"))

import websockets  # noqa: E402

import patchbay  # noqa: E402
from patchbay import Node, Port, Signal, compatible, covers, jsonsig, matches, text  # noqa: E402


async def until(condition, seconds=3):
    for _ in range(int(seconds / 0.01)):
        if condition():
            return True
        await asyncio.sleep(0.01)
    return False


class Media(unittest.TestCase):
    def test_matches(self):
        self.assertTrue(matches("*/*", "audio/L16;rate=16000"))
        self.assertTrue(matches("audio/*", "audio/L16"))
        self.assertFalse(matches("audio/*", "text/plain"))
        self.assertTrue(matches("audio/L16", "audio/l16;rate=16000"))
        self.assertTrue(matches("audio/L16; rate = 16000", "AUDIO/L16;RATE=16000"))
        self.assertFalse(matches("audio/L16;rate=16000", "audio/L16"))
        self.assertFalse(matches("audio/L16;rate=16000", "audio/L16;rate=8000"))
        self.assertTrue(matches("audio/L16;rate=16000;channels=1", "audio/L16;channels=1;rate=16000"))

    def test_covers(self):
        self.assertTrue(covers("*/*", "text/*"))
        self.assertFalse(covers("text/*", "*/*"))
        self.assertTrue(covers("text/*", "text/plain;charset=utf-8"))
        self.assertTrue(covers("audio/L16", "audio/L16;rate=16000"))
        self.assertFalse(covers("audio/L16;rate=16000", "audio/L16"))
        self.assertFalse(covers("text/plain", "text/*"))

    def test_compatible(self):
        self.assertTrue(compatible(["audio/L16;rate=16000;channels=1"], ["audio/L16"]))
        self.assertTrue(compatible(["text/plain", "application/json"], ["text/*", "application/json"]))
        self.assertFalse(compatible(["text/plain", "image/png"], ["text/*"]))

    def test_malformed(self):
        for bad in ("text", "*/plain", "text/*;a=b", "text/plain;a", 5):
            self.assertIsNone(patchbay.parse_pattern(bad))
        self.assertIsNone(patchbay.parse_type("text/*"))

    def test_signal_encoding(self):
        self.assertEqual(Signal("image/png", b"\x00\x01\x02").wire()["data"], "AAEC")
        self.assertEqual(Signal.unwire({"type": "image/png", "data": "AAEC"}).data, b"\x00\x01\x02")
        self.assertEqual(Signal.unwire({"type": "application/ld+json", "data": {"a": 1}}).data, {"a": 1})
        self.assertIsNone(Signal.unwire({"type": "text/plain", "data": 5}))
        self.assertIsNone(Signal.unwire({"type": "text/*", "data": "x"}))
        self.assertIsNone(Signal.unwire({"type": "image/png", "data": "not base64!"}))


class Nodes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.nodes = []

    async def asyncTearDown(self):
        for node in self.nodes:
            await node.close()

    def node(self, *args, **kw):
        node = Node(*args, **kw)
        self.nodes.append(node)
        return node

    async def pair(self, pub_outputs, sub_inputs, patch=True):
        """A publisher that listens, and a subscriber that dials it and collects what it receives."""
        pub = self.node("pub", outputs=pub_outputs)
        sub = self.node("sub", inputs=sub_inputs)
        got = []
        sub.on_signal = lambda conn, input_id, signal, meta: got.append((input_id, signal, meta))
        if patch:
            sub.on_hello = lambda conn: conn.patch_same_name()
        port = await pub.listen()
        sub.dial(f"ws://127.0.0.1:{port}")
        self.assertTrue(await until(lambda: sub.conns and next(iter(sub.conns)).peer_id == "pub"))
        return pub, sub, got

    async def test_deliver_in_order(self):
        pub, sub, got = await self.pair([Port("x", ["text/plain"])], [Port("x", ["text/*"])])
        self.assertTrue(await until(lambda: any(c.subscribers("x") for c in pub.conns)))
        for index in range(20):
            pub.send("x", text(str(index), time=1.5))
        self.assertTrue(await until(lambda: len(got) == 20))
        self.assertEqual([signal.data for _, signal, _ in got], [str(i) for i in range(20)])
        self.assertEqual(got[0][1].time, 1.5)
        self.assertEqual(got[0][2]["output"], "x")

    async def test_send_without_subscriber_never_waits(self):
        pub = self.node("pub", outputs=[Port("x", ["text/plain"])])
        self.assertEqual(pub.send("x", text("nobody")), 0)

    async def test_queue_drops_oldest_and_counts(self):
        pub, sub, got = await self.pair([Port("x", ["text/plain"])], [Port("x", ["text/plain"])], patch=False)
        conn = next(iter(sub.conns))
        conn.subscribe("x", "x", queue=3)
        self.assertTrue(await until(lambda: any(c.subscribers("x") for c in pub.conns)))
        for index in range(10):  # no await between the sends: the writer cannot run, so the queue overflows
            pub.send("x", text(str(index)))
        self.assertTrue(await until(lambda: len(got) == 3))
        self.assertEqual([signal.data for _, signal, _ in got], ["7", "8", "9"])
        self.assertEqual(got[0][2]["dropped"], 7)
        self.assertEqual(got[1][2]["dropped"], 0)

    async def test_flush_discards_held(self):
        pub, sub, got = await self.pair([Port("x", ["text/plain"])], [Port("x", ["text/plain"])])
        self.assertTrue(await until(lambda: any(c.subscribers("x") for c in pub.conns)))
        pub.send("x", text("a"))
        pub.send("x", text("b"))
        pub.send("x", text("c", flush=True))
        self.assertTrue(await until(lambda: len(got) == 1))
        self.assertEqual(got[0][1].data, "c")
        self.assertTrue(got[0][1].flush)
        self.assertEqual(got[0][2]["dropped"], 0)

    async def test_retain(self):
        pub = self.node("pub", outputs=[Port("state", ["application/json"], retain=True)])
        pub.send("state", jsonsig({"n": 1}))
        pub.send("state", jsonsig({"n": 2}))
        sub = self.node("sub", inputs=[Port("state", ["application/json"])])
        got = []
        sub.on_signal = lambda conn, input_id, signal, meta: got.append(signal.data)
        sub.on_hello = lambda conn: conn.patch_same_name()
        sub.dial(f"ws://127.0.0.1:{await pub.listen()}")
        self.assertTrue(await until(lambda: got == [{"n": 2}]))

    async def test_refusals(self):
        pub, sub, got = await self.pair([Port("x", ["image/png"])], [Port("x", ["text/*"]), Port("y", ["*/*"])], patch=False)
        conn = next(iter(sub.conns))
        refused = conn.subscribe("x", "x")  # incompatible
        missing = conn.subscribe("nope", "y")  # no such output
        accepted = conn.subscribe("x", "y")
        self.assertTrue(await until(lambda: conn.subscribed.get(accepted, (0, 0, False))[2]))
        self.assertTrue(await until(lambda: refused not in conn.subscribed and missing not in conn.subscribed))
        self.assertIsNone(conn.subscribe("x", "y"))  # the same output and input twice

    async def test_hello_that_removes_a_port_ends_the_subscription(self):
        pub, sub, got = await self.pair([Port("x", ["text/plain"])], [Port("x", ["text/plain"])])
        conn = next(iter(sub.conns))
        self.assertTrue(await until(lambda: any(c.subscribers("x") for c in pub.conns)))
        next(iter(pub.conns)).describe(outputs=[])
        self.assertTrue(await until(lambda: not conn.subscribed))
        pub.send("x", text("late"))
        await asyncio.sleep(0.1)
        self.assertEqual(got, [])

    async def test_description_per_connection(self):
        pub = self.node("pub", outputs=[Port("x", ["text/plain"])])
        seen = {}

        def on_hello(conn):
            seen[conn.peer_id] = set(conn.peer_outputs)
            if conn.peer_id == "b" and "only-b" not in conn.outputs:
                conn.describe(outputs=[*conn.outputs.values(), Port("only-b", ["text/plain"])])

        pub.on_hello = on_hello
        port = await pub.listen()
        a, b = self.node("a"), self.node("b")
        a.dial(f"ws://127.0.0.1:{port}")
        b.dial(f"ws://127.0.0.1:{port}")
        self.assertTrue(await until(lambda: b.conns and "only-b" in next(iter(b.conns)).peer_outputs))
        self.assertEqual(set(next(iter(a.conns)).peer_outputs), {"x"})

    async def test_both_directions_on_one_connection(self):
        left = self.node("left", inputs=[Port("ping", ["text/plain"])], outputs=[Port("pong", ["text/plain"])])
        right = self.node("right", inputs=[Port("pong", ["text/plain"])], outputs=[Port("ping", ["text/plain"])])
        heard = []
        for node in (left, right):
            node.on_hello = lambda conn: conn.patch_same_name()
        left.on_signal = lambda conn, input_id, signal, meta: left.send("pong", text(signal.data + "!"))
        right.on_signal = lambda conn, input_id, signal, meta: heard.append(signal.data)
        right.dial(f"ws://127.0.0.1:{await left.listen()}")
        self.assertTrue(await until(lambda: any(c.subscribers("ping") for c in right.conns)))
        self.assertTrue(await until(lambda: any(c.subscribers("pong") for c in left.conns)))
        right.send("ping", text("hi"))
        self.assertTrue(await until(lambda: heard == ["hi!"]))

    async def raw(self, node):
        port = await node.listen()
        ws = await websockets.connect(f"ws://127.0.0.1:{port}", subprotocols=["patchbay.v1"])
        hello = json.loads(await ws.recv())
        self.assertEqual(hello["op"], "hello")
        return ws

    async def test_frames(self):
        node = self.node("pub", outputs=[Port("x", ["text/plain"])])
        ws = await self.raw(node)
        await ws.send(b"\x00")
        with self.assertRaises(websockets.exceptions.ConnectionClosed):
            await ws.recv()
        self.assertEqual(ws.close_code, 4003)
        ws = await self.raw(node)
        await ws.send("[1, 2]")
        with self.assertRaises(websockets.exceptions.ConnectionClosed):
            await ws.recv()
        self.assertEqual(ws.close_code, 4007)

    async def test_ending_says_who_closed_and_why(self):
        node = self.node("pub", outputs=[Port("x", ["text/plain"])])
        endings = []
        node.on_close = lambda conn: endings.append(conn.ending())
        ws = await self.raw(node)
        await ws.close(4000, "bye")
        self.assertTrue(await until(lambda: endings == ["closed by the peer (4000 bye)"]))
        ws = await self.raw(node)
        self.assertTrue(await until(lambda: node.conns))
        await next(iter(node.conns)).ws.close(1001)
        self.assertTrue(await until(lambda: endings[1:] == ["closed by us (1001)"]))
        ws = await self.raw(node)
        ws.transport.abort()  # the network went away: no close frame either way
        self.assertTrue(await until(lambda: endings[2:] == ["lost without a close"]))

    async def test_nothing_before_hello_and_unknown_ops_ignored(self):
        node = self.node("pub", outputs=[Port("x", ["text/plain"])])
        ws = await self.raw(node)
        await ws.send(json.dumps({"op": "subscribe", "sub": "early", "output": "x", "input": "in"}))
        await ws.send(json.dumps({"op": "x-unknown", "whatever": 1}))
        await ws.send(json.dumps({"op": "hello", "id": "raw", "inputs": [{"id": "in", "types": ["text/*"]}]}))
        await ws.send(json.dumps({"op": "subscribe", "sub": "s", "output": "x", "input": "in"}))
        self.assertEqual(json.loads(await ws.recv()), {"op": "subscribed", "sub": "s"})
        node.send("x", text("hello"))
        message = json.loads(await ws.recv())
        self.assertEqual(message["signal"], {"type": "text/plain", "data": "hello"})
        self.assertNotIn("dropped", message)
        await ws.send(json.dumps({"op": "unsubscribe", "sub": "s"}))
        await asyncio.sleep(0.05)
        self.assertEqual(node.send("x", text("gone")), 0)
        await ws.close()

    async def test_subprotocol_and_origin(self):
        node = self.node("pub")
        port = await node.listen()
        with self.assertRaises(Exception):
            await websockets.connect(f"ws://127.0.0.1:{port}", subprotocols=["patchbay.v1"], origin="https://evil.example")

    async def test_a_listener_may_admit_handshakes_by_their_path(self):
        node = self.node("pub")
        port = await node.listen(origins=None, admit=lambda path: path == "/door?word=friend")
        for path in ("", "/door", "/door?word=foe"):
            with self.assertRaises(websockets.exceptions.InvalidHandshake) as caught:
                await websockets.connect(f"ws://127.0.0.1:{port}{path}", subprotocols=["patchbay.v1"])
            refusal = caught.exception  # websockets before 14 gives the status; later versions give the response
            self.assertEqual(refusal.status_code if hasattr(refusal, "status_code") else refusal.response.status_code, 401)
        ws = await websockets.connect(f"ws://127.0.0.1:{port}/door?word=friend", subprotocols=["patchbay.v1"], origin="https://any.example")
        self.assertEqual(json.loads(await ws.recv())["id"], "pub")  # with `origins=None` every Origin is trusted
        await ws.close()


if __name__ == "__main__":
    unittest.main()
