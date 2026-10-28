"""The plot server's permission decisions against the Lean golden table [X-7], [X-8], [X-15], [X-19]..[X-22],
[X-26]..[X-28].

`spec/lean/Mindform/Xirang/Plot.lean` is normative; `testdata/lean_golden/plot_golden.json` is the table it computed
(`lake exe golden`): a small world on one plot (its information, the registry's facts, the sessions) and a scripted
sequence of (session, action) rows with the outcome `Plot.run` gives each, the clock driven by the rows' times. This
test builds that world on a real `PlotServer` (`xirang_tests.fixtures.xirang_world`) and replays every row through
the plot protocol, comparing the server's answer (the error code, or none) with the golden's.

Keys: the golden names keys ("holder", "agent", ...); they are mapped onto deterministic test keys (the steward is
the deployment's owner). Signatures: the golden's `valid_sig` stand-in means "signed by the named key" and is
replaced by a real signature (elements by their author, grants by the holder, kinds by their author, actions by the
session); `forged_sig` (well formed, never verifying) is sent as it is.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from xirang import plotinfo, protocol, vocab
from xirang.plotclient import PlotError, PlotRefused
from xirang.protocol import make_action, sign_action
from xirang_tests.fixtures import Conn, Participant, XirangWorld, participant, xirang_world

GOLDEN = next(
    p / "testdata" / "lean_golden" / "plot_golden.json"
    for p in Path(__file__).resolve().parents
    if (p / "testdata" / "lean_golden").is_dir()
)
KEY_FIELDS = frozenset({"to", "key", "author", "by", "holder", "agent", "operator"})
REQUEST = {"enter": "enter", "leave": "leave", "say": "act", "use": "act", "play": "act", "build": "act"}
KIND_BASE = {
    "label": "A plot kind",
    "params": {"type": "object"},
    "state": {"type": "object"},
    "initial": {},
    "bbox": [1, 1, 1],
    "script": "function onUse(state, input, ctx) { return {state: {}, events: [{text: 'ok'}]}; }",
}


def golden() -> dict[str, Any]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


class Keys:
    """The golden's symbolic keys as real participants."""

    def __init__(self, w: XirangWorld, names: list[str]) -> None:
        self.who: dict[str, Participant] = {n: (w.owner if n == "steward" else participant(f"lean-{n}")) for n in names}
        self.key = {n: p.key for n, p in self.who.items()}

    def fix(self, value: Any) -> Any:
        """The value with every key name in a key field replaced by the real key."""
        if isinstance(value, dict):
            return {
                k: (self.key.get(v, v) if k in KEY_FIELDS and isinstance(v, str) else self.fix(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.fix(v) for v in value]
        return value

    def name_of(self, key: str) -> str:
        return next(n for n, k in self.key.items() if k == key)


class Signer:
    """Replaces the golden's `valid_sig` stand-in by real signatures of the named keys."""

    def __init__(self, g: dict[str, Any], keys: Keys, plot: tuple[int, int]) -> None:
        self.valid, self.keys, self.plot = g["valid_sig"], keys, plot

    async def element(self, el: dict[str, Any]) -> dict[str, Any]:
        el = self.keys.fix(el)
        if el["sig"] != self.valid:
            return el
        author = self.keys.who[self.keys.name_of(el["author"])]
        return await plotinfo.sign_element(author.scoped("element"), {k: v for k, v in el.items() if k != "sig"})

    async def grant(self, g: dict[str, Any]) -> dict[str, Any]:
        g = self.keys.fix(g)
        if g["sig"] != self.valid:
            return g
        holder = self.keys.who["holder"]
        return await plotinfo.make_grant(holder.holder, g["to"], g["region"], g["rights"], g["plot"])

    async def kind(self, k: dict[str, Any]) -> dict[str, Any]:
        k = self.keys.fix(k)
        kind = {**KIND_BASE, "id": k["id"], "uses": [
            {"id": u["id"], "label": u["id"], "args": {"type": "object"}, "who": u["who"]} for u in k["uses"]
        ]}  # fmt: skip
        if k.get("instrument"):
            kind["instrument"] = "piano"
        author = self.keys.who[self.keys.name_of(k["author"])]
        return await vocab.sign_kind(author.scoped("kind"), kind)

    async def definition(self, d: dict[str, Any]) -> dict[str, Any]:
        signed = await self.element({**d, "id": "x", "pos": [0, 0, 0], "yaw": 0, "area": "x", "by": d["author"]})
        return {**plotinfo.definition(signed), "sig": signed["sig"]}

    async def op(self, op: dict[str, Any]) -> dict[str, Any]:
        op = copy.deepcopy(op)
        if op["op"] == "place":
            op["element"] = await self.element(op["element"])
        elif op["op"] == "params":
            op["definition"] = await self.definition(op["definition"])
        elif op["op"] == "grant":
            op["grant"] = await self.grant(op["grant"])
        elif op["op"] == "kind":
            op["kind"] = await self.kind(op["kind"])
        return self.keys.fix(op)


async def template(g: dict[str, Any], signer: Signer) -> dict[str, Any]:
    """The golden's plot information as a seed template (the server signs the elements with the holder's key)."""
    info = g["info"]
    return {
        "title": "The Lean plot",
        "utc_offset": 0,
        "spawn": info["spawn"],
        "areas": [{"id": a["id"], "label": a["label"]} for a in info["areas"]],
        "floors": info["floors"],
        "zones": [{k: v for k, v in z.items() if k != "by"} for z in info["zones"]],
        "elements": [
            {k: v for k, v in signer.keys.fix(el).items() if k not in ("author", "sig")} for el in info["elements"]
        ],
        "kinds": [await signer.kind(k) for k in info["kinds"]],
        "assets": [],
        "grants": [await signer.grant(gr) for gr in info["grants"]],
    }


async def setup(w: XirangWorld, g: dict[str, Any], keys: Keys, signer: Signer, plot: tuple[int, int]) -> None:
    """The golden's world: the holder's plot seeded from the golden, the certifications, the sanctions, the clock."""
    holder = keys.who["holder"]
    await w.submit(holder.land, "claim", plot=list(plot), endpoint=w.server.endpoint)
    w.server.host(holder.hosting)
    await w.server.sync()
    assert await w.server.seed(plot, await template(g, signer), holder.holder)
    for a in g["facts"]["agents"]:
        assert a["operator"] == "holder"
        days = (a["expires"] - g["t0"]) // 86400
        cert = await w.certify(holder, keys.who[a["agent"]], days=days)
        assert cert["expires"] == a["expires"]
    for name in g["facts"]["suspended"]:
        await w.submit(w.owner.steward, "suspend", target={"key": keys.key[name]}, reason="abuse")
    await w.publish_denylist(2, keys=[keys.key[n] for n in g["facts"]["denylisted"]])
    await w.clock.advance(g["now0"] - w.clock.now())
    await w.server.sync()


async def open_sessions(w: XirangWorld, g: dict[str, Any], keys: Keys) -> dict[str, Conn]:
    conns: dict[str, Conn] = {}
    for s in g["sessions"]:
        who = keys.who[s["key"]]
        cert = who.cert if s["cert"] is not None else None
        if s["cert"] is not None:
            assert cert is not None and cert["expires"] == s["cert"]["expires"]
        try:
            conns[s["name"]] = await w.connect(who, cert=cert, name=s["name"])
            outcome = "welcome"
        except PlotRefused as e:
            outcome = e.code
        assert outcome == s["outcome"], s["name"]
    return conns


async def replay_row(
    row: dict[str, Any], conn: Conn, signer: Signer, forged: str, sent: list[dict[str, Any]]
) -> str | None:
    """Send the row's action; the server's error code, or None."""
    a = row["action"]
    t, plot = a["type"], a["plot"]
    client = conn.client
    try:
        if row["replay_of"] is not None:
            await client.request(REQUEST[t], action=sent[row["replay_of"]])
        elif t == "move":
            await client.move(plot, zone=a["zone"], pos=a["pos"])
        elif t == "emote":
            await client.emote(plot, expression=a["expression"], gesture=a["gesture"])
        else:
            fields = {k: v for k, v in a.items() if k not in protocol.COMMON}
            if t == "enter":
                fields = {"at": a["at"], **({"window": True} if a["window"] else {})}
            elif t == "build":
                fields = {"ops": [await signer.op(op) for op in a["ops"]]}
            ts = protocol.now_ms(client.clock.now()) + (a["ts"] - row["time"] * 1000)
            action = await sign_action(client.signer, make_action(t, plot, ts=ts, **fields))
            if a["sig"] == forged:
                action["sig"] = forged
            sent.append(action)
            await client.request(REQUEST[t], action=action)
    except PlotError as e:
        return e.code
    finally:
        if row["replay_of"] is not None or t in ("move", "emote"):
            sent.append({})
    return None


def test_constants_match_lean():
    g = golden()
    c = g["constants"]
    assert c["errors"] == list(protocol.ERRORS)
    assert c["expressions"] == list(protocol.EXPRESSIONS)
    assert c["gestures"] == list(protocol.GESTURES)
    from xirang.plotserver import HOLDER_ONLY_OPS, MAX_PRESENCES, REACH_M

    assert set(c["holder_only_ops"]) == set(HOLDER_ONLY_OPS)
    assert c["ts_window_s"] == protocol.TS_WINDOW_S
    assert c["max_visitor_line_ms"] == protocol.MAX_VISITOR_LINE_MS
    assert c["min_duration_ms"] == protocol.MIN_DURATION_MS
    assert c["max_text"] == protocol.MAX_TEXT
    assert c["max_ops"] == protocol.MAX_OPS
    assert c["reach_m"] == REACH_M
    assert c["max_presences"] == MAX_PRESENCES
    assert c["max_cert_s"] == protocol.MAX_CERT_DAYS * 86400
    for row in g["rows"]:
        if row["action"]["type"] == "say":
            text = row["action"]["text"]
            assert protocol.max_duration_ms(text) == max(2 * max(1800, 1000 + len(text) * 1000 // 7), 3000) + 5000


@pytest.mark.spec("X-7")
@pytest.mark.spec("X-8")
@pytest.mark.spec("X-15")
@pytest.mark.spec("X-19")
@pytest.mark.spec("X-20")
@pytest.mark.spec("X-21")
@pytest.mark.spec("X-22")
@pytest.mark.spec("X-26")
@pytest.mark.spec("X-27")
@pytest.mark.spec("X-28")
async def test_decisions_match_lean_row_by_row(tmp_path):
    g = golden()
    plot = (g["plot"][0], g["plot"][1])
    async with xirang_world(tmp_path, minds=(), seeded=False) as w:
        keys = Keys(w, g["keys"])
        signer = Signer(g, keys, plot)
        await setup(w, g, keys, signer, plot)
        conns = await open_sessions(w, g, keys)
        sent: list[dict[str, Any]] = []
        assert len(g["rows"]) >= 90
        for i, row in enumerate(g["rows"]):
            await w.clock.advance(row["time"] - w.clock.now())
            code = await replay_row(row, conns[row["session"]], signer, g["forged_sig"], sent)
            assert code == row["result"], (i, row["note"], code)
        await w.settle()
        rt = w.server.served[plot]
        final = g["final"]
        assert sorted(el["id"] for el in rt.info["elements"]) == final["elements"]
        assert sorted(el["id"] for el in rt.info["elements"] if not plotinfo.attributed(el)) == final["unattributed"]
        assert sorted(z["id"] for z in rt.info["zones"]) == final["zones"]
        assert sorted(a["id"] for a in rt.info["areas"]) == final["areas"]
        assert sorted(k["id"] for k in rt.info["kinds"]) == final["kinds"]
        assert sorted(keys.name_of(gr["to"]) for gr in rt.grants) == final["grants_to"]
        assert sorted(keys.name_of(k) for k in rt.bans) == final["bans"]
        assert (
            sorted(
                ({"key": keys.name_of(p.key), "window": p.window, "zone": p.zone} for p in rt.presences.values()),
                key=lambda p: p["key"],
            )
            == final["presences"]
        )
