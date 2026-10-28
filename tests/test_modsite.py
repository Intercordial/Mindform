"""M11 §10 [S-15]: the module site — routes and shapes, SSE on a change of a mind's files, the house source
(merge, degradation), `/api/check` against Python, the guard, the static export."""

import asyncio
import json
import re
import tomllib
from pathlib import Path

import pytest
import tomli_w
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from mindform.cli import main, modules_site_parser
from mindform.clock import ManualClock
from mindform.guard import Guard
from mindform.kernel import KERNEL_FUNCTOR
from mindform.modsite import API_DOCS, HomeSource, HouseSource, Site, embed, export, make_app
from mindform.paths import minds_dir, modules_dir
from mindform.report import check_plan, golden_cases, modules_page
from tests.test_report import ENABLED, _configure

ROOT = Path(__file__).resolve().parents[1]
URL_RE = re.compile(r"https?://[^\s\"'<>`()]+")
XML_NAMESPACES = ("http://www.w3.org/", "https://www.w3.org/")
FAKE_PAGE = (
    '<!doctype html>\n<html lang="en"><head><meta charset="utf-8"><title>Mindform Modules</title>\n'
    '<script type="module">const r = document.getElementById("report");</script></head>\n'
    '<body class="app"><div id="app"><svg xmlns="http://www.w3.org/2000/svg"></svg></div></body></html>\n'
)


def enable(home, *names: str) -> None:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"]["enabled"] = [*data["envs"]["enabled"], *names]
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")


def home_source(**kw) -> HomeSource:
    return HomeSource(minds_dir(), modules_dir(), world=False, **kw)


async def sse_event(resp, kinds=("report", "source", "ping"), timeout: float = 5.0) -> tuple[str, dict]:
    """The next SSE event of one of `kinds` on an open /events response."""
    async with asyncio.timeout(timeout):
        while True:
            line = (await resp.content.readline()).decode().rstrip("\n")
            if line.startswith("event: ") and line[7:] in kinds:
                data = (await resp.content.readline()).decode().rstrip("\n")
                assert data.startswith("data: ")
                return line[7:], json.loads(data[6:])


async def until(cond, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not cond():
            await asyncio.sleep(0.02)


# ---- routes and shapes --------------------------------------------------------------------------------------
async def test_routes_and_json_shapes(home, monkeypatch):
    _configure(home)
    monkeypatch.setattr("mindform.report.REPO_ROOT", home.path)  # no built page: the placeholder
    site = Site(home_source())
    async with TestClient(TestServer(make_app(site))) as c:
        await site.start()
        try:
            for path in ("/", "/m/testmind", "/diff", "/modules"):
                r = await c.get(path)
                text = await r.text()
                assert r.status == 200 and "text/html" in r.headers["Content-Type"] and "not built" in text, path
                assert r.headers["X-Frame-Options"] == "DENY"
            r = await c.get("/modules.json")
            data = await r.json()
            assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
            assert set(data) == {"schema", "catalog", "packages", "services", "minds", "seq", "sources"}
            assert data["schema"] == 2 and data["seq"] == 1 and list(data["minds"]) == ["testmind"]
            m = data["minds"]["testmind"]
            assert set(m) == {"composition", "plan", "definition", "definitions", "source"} and m["source"] == "home"
            assert data["sources"] == {
                "home": {"minds_dir": str(minds_dir()), "modules_dir": str(modules_dir()), "ok": True, "error": None},
                "house": None,
            }
            assert await (await c.get("/api/report")).json() == data
            one = await (await c.get("/modules.json", params={"mind": "testmind"})).json()
            assert one == data
            assert (await c.get("/modules.json", params={"mind": "nobody"})).status == 404
            cat = await (await c.get("/api/catalog")).json()
            assert set(cat) == {"seq", "catalog"} and cat["catalog"] == data["catalog"] and cat["seq"] == 1
            pk = await (await c.get("/api/packages")).json()
            assert set(pk) == {"seq", "packages"} and pk["packages"] == data["packages"]
            health = await (await c.get("/health")).json()
            assert health == {"ok": True, "seq": 1, "sources": data["sources"]}
            docs = await c.get("/api/docs")
            assert docs.status == 200 and docs.headers["Content-Type"].startswith("text/markdown")
            assert await docs.text() == API_DOCS and "/api/check" in API_DOCS
            assert (await c.get("/nothing")).status == 404
        finally:
            await site.stop()


async def test_a_mind_that_does_not_build_stays_in_place(home):
    _configure(home, enabled=[*ENABLED, "nonesuch"])
    site = Site(home_source())
    await site.start()
    data = site.report()
    assert data["minds"]["testmind"]["source"] == "home" and "error" in data["minds"]["testmind"]
    assert data["sources"]["home"]["ok"]
    await site.stop()


# ---- SSE: a change of the files is pushed --------------------------------------------------------------------
async def test_events_push_a_report_after_a_config_change(home):
    _configure(home)
    clock = ManualClock()
    site = Site(home_source(interval=2.0), clock=clock)
    async with TestClient(TestServer(make_app(site))) as c:
        await site.start()
        try:
            before = await (await c.get("/modules.json")).json()
            assert "board" not in before["minds"]["testmind"]["plan"]["instances"] and before["seq"] == 1
            stream = await c.get("/events")
            assert stream.status == 200 and stream.headers["Content-Type"].startswith("text/event-stream")
            assert stream.headers["Cache-Control"] == "no-cache"
            assert (await stream.content.readline()) == b"retry: 2000\n"
            assert await sse_event(stream) == ("report", {"seq": 1})  # on connecting: the seq so far
            await clock.advance(2.0)  # a poll: nothing changed
            enable(home, "board")
            await clock.advance(2.0)  # the poll sees mind.toml: the report is recomputed and pushed
            assert await sse_event(stream) == ("report", {"seq": 2})
            after = await (await c.get("/modules.json")).json()
            assert after["seq"] == 2 and after["minds"]["testmind"]["plan"]["instances"]["board"] == "board"
            await clock.advance(2.0)  # nothing changed: no push
            await clock.advance(15.0)  # the keep-alive
            assert await sse_event(stream) == ("ping", {})
            stream.close()
        finally:
            await site.stop()


async def test_the_design_store_and_the_modules_dir_are_watched(home, tmp_path):
    _configure(home)
    source = home_source()
    assert source.refresh() and not source.refresh()
    (home.ontology.root / "genome").mkdir(exist_ok=True)
    (home.ontology.root / "genome" / "note").write_text("x", encoding="utf-8")
    assert source.stamp() != source._stamp  # a design store change is seen (the report may be the same)
    source.refresh()
    modules_dir().mkdir(parents=True, exist_ok=True)
    (modules_dir() / "pkg").mkdir()
    (modules_dir() / "pkg" / "module.toml").write_text("not = 'a manifest'\n", encoding="utf-8")
    assert source.refresh()  # the broken package appears in `packages`
    assert any(p["id"] == "pkg" or not p["ok"] for p in source.data["packages"])


# ---- the house source ---------------------------------------------------------------------------------------
def house_app(state: dict) -> web.Application:
    async def modules_json(request: web.Request) -> web.Response:
        state["hits"] += 1
        if request.query.get("token") != "house-token":
            raise web.HTTPForbidden(text="token")
        if state["down"]:
            raise web.HTTPInternalServerError(text="down")
        return web.json_response(state["report"])

    app = web.Application()
    app.router.add_get("/modules.json", modules_json)
    return app


async def test_house_minds_override_home_minds_and_degrade(home):
    _configure(home)
    live = {
        "schema": 2,
        "catalog": [
            {
                "id": "zz_live_only",
                "kind": "env",
                "cls": "x.Y",
                "requires": [],
                "provides": [],
                "config": [],
                "origin": "package",
                "package": "zz",
            }
        ],  # fmt: skip
        "packages": [],
        "services": ["relay"],
        "minds": {
            "testmind": {
                "composition": {},
                "plan": {"instances": {}, "binds": {}},
                "definition": {"version": 7},
                "definitions": [],
            },  # fmt: skip
            "sora": {"composition": {}, "plan": {"instances": {}, "binds": {}}, "definition": {}, "definitions": []},
        },
    }
    state = {"hits": 0, "down": False, "report": live}
    house = TestServer(house_app(state))
    await house.start_server()
    clock = ManualClock()
    url = f"http://127.0.0.1:{house.port}/?token=house-token"
    source = HouseSource(url, interval=5.0)
    assert source.url == f"http://127.0.0.1:{house.port}/modules.json" and source.token == "house-token"
    assert source.state() == {"url": source.url, "ok": False, "error": "not fetched yet"}  # the token is not shown
    site = Site(home_source(), source, clock=clock)
    async with TestClient(TestServer(make_app(site))) as c:
        await site.start()
        try:
            stream = await c.get("/events")
            await until(lambda: source.ok)
            assert await sse_event(stream) == ("report", {"seq": 1})  # on connecting
            assert await sse_event(stream) == ("report", {"seq": 2})
            kind, payload = await sse_event(stream)  # both sources: the page keeps the one it is not told of
            assert kind == "source" and payload["house"] == {"url": source.url, "ok": True, "error": None}
            assert payload["home"]["ok"] is True and payload["home"]["error"] is None
            data = await (await c.get("/modules.json")).json()
            assert list(data["minds"]) == ["sora", "testmind"]
            assert data["minds"]["sora"]["source"] == "house"
            assert data["minds"]["testmind"]["source"] == "house"  # the running composition wins
            assert data["minds"]["testmind"]["definition"] == {"version": 7}
            assert data["catalog"][-1]["id"] == "zz_live_only" and "relay" in data["services"]
            assert [f["id"] for f in data["catalog"]] == sorted(f["id"] for f in data["catalog"])
            assert data["sources"]["house"] == {"url": source.url, "ok": True, "error": None}
            # the house goes away: its minds leave, the home mind is back, the page is told
            state["down"] = True
            hits = state["hits"]
            await clock.advance(5.0)
            await until(lambda: state["hits"] > hits and not source.ok)
            assert await sse_event(stream) == ("report", {"seq": 3})
            kind, payload = await sse_event(stream)
            assert kind == "source" and payload["house"]["ok"] is False and "HTTP 500" in payload["house"]["error"]
            data = await (await c.get("/modules.json")).json()
            assert list(data["minds"]) == ["testmind"] and data["minds"]["testmind"]["source"] == "home"
            assert data["minds"]["testmind"]["definition"]["version"] == 0
            health = await (await c.get("/health")).json()
            assert health["sources"]["house"]["ok"] is False
            # and comes back
            state["down"] = False
            await clock.advance(5.0)
            await until(lambda: source.ok)
            assert await sse_event(stream) == ("report", {"seq": 4})
            stream.close()
        finally:
            await site.stop()
    await house.close()


async def test_house_source_refuses_what_is_not_a_report():
    async def junk(request: web.Request) -> web.Response:
        return web.json_response({"schema": 1, "composition": {}})

    app = web.Application()
    app.router.add_get("/modules.json", junk)
    server = TestServer(app)
    await server.start_server()
    source = HouseSource(f"http://127.0.0.1:{server.port}")
    assert await source.fetch() == (True, False) and not source.ok and "not a schema 2 report" in source.error
    await source.close()
    await server.close()
    unreachable = HouseSource("http://127.0.0.1:1", timeout=1.0)
    assert await unreachable.fetch() == (True, False) and unreachable.data is None and unreachable.error
    await unreachable.close()


async def test_a_house_report_larger_than_one_chunk_is_read_whole(monkeypatch):
    """A real house's report is hundreds of KB: it arrives in several chunks and is read to the end; the size
    limit still holds for the whole body."""
    big = {"schema": 2, "catalog": [], "packages": [], "services": [],
           "minds": {"sora": {"composition": {}, "plan": {"instances": {}, "binds": {}}, "definition": {},
                              "definitions": [], "pad": "x" * 600_000}}}  # fmt: skip
    state = {"hits": 0, "down": False, "report": big}
    server = TestServer(house_app(state))
    await server.start_server()
    source = HouseSource(f"http://127.0.0.1:{server.port}/?token=house-token")
    assert await source.fetch() == (True, True) and source.ok and source.data == big
    monkeypatch.setattr("mindform.modsite.MAX_HOUSE_BYTES", 300_000)
    assert await source.fetch() == (True, True) and not source.ok and "over the size limit" in source.error
    await source.close()
    await server.close()


async def test_a_failing_home_poll_keeps_the_site_up_and_says_so(home, monkeypatch):
    """An unreadable mind directory for a while: the poll goes on, and the page is told of the home source's
    state both ways."""
    _configure(home)
    clock = ManualClock()
    site = Site(home_source(interval=2.0), clock=clock)
    async with TestClient(TestServer(make_app(site))) as c:
        await site.start()
        try:
            stream = await c.get("/events")
            assert await sse_event(stream) == ("report", {"seq": 1})
            real = site.home.stamp

            def unreadable():
                raise PermissionError("minds")

            monkeypatch.setattr(site.home, "stamp", unreadable)
            await clock.advance(2.0)
            kind, payload = await sse_event(stream, ("source",))
            assert payload["home"]["ok"] is False and "PermissionError" in payload["home"]["error"]
            monkeypatch.setattr(site.home, "stamp", real)
            await clock.advance(2.0)
            kind, payload = await sse_event(stream, ("source",))
            assert payload["home"] == {**payload["home"], "ok": True, "error": None}
            assert all(not t.done() for t in site._tasks), "the polls are still running"
            stream.close()
        finally:
            await site.stop()


def test_a_close_reaches_a_subscriber_that_fell_behind():
    site = Site(home_source(), clock=ManualClock())
    q = site.subscribe()
    for _ in range(q.maxsize + 5):
        site.publish("ping", {})
    site.publish("close", None)
    items = [q.get_nowait() for _ in range(q.qsize())]
    assert items[-1] == ("close", None) and len(items) == q.maxsize


# ---- /api/check agrees with Python [S-15] -------------------------------------------------------------------
@pytest.mark.spec("S-15")
async def test_api_check_is_the_static_check(home):
    _configure(home)
    site = Site(home_source())
    cat = site.catalog
    async with TestClient(TestServer(make_app(site))) as c:
        await site.start()
        try:
            # the mind's own plan: what the wake boundary composes, in the composition's order
            m = site.report()["minds"]["testmind"]
            r = await c.post("/api/check", json={"plan": m["plan"]})
            result = await r.json()
            members = m["composition"]["order"]  # the plan's absent members (no Xirang here) are typed, not built
            assert r.status == 200 and result["ok"] and [n for n in result["order"] if n in members] == members
            assert set(result["order"]) == set(m["plan"]["instances"]) > set(members)
            assert result["bindings"]["social_b.identity"] == "identity"
            # every golden case whose functors the house catalog has, verbatim what Python says
            checked = 0
            for case in golden_cases():
                instances = case["plan"]["instances"]
                if not all(f in cat or f == "kernel" for f in instances.values()):
                    continue
                typed = {n: cat.get(f) if f in cat else KERNEL_FUNCTOR for n, f in sorted(instances.items())}
                binds = {tuple(k.split(".", 1)): v for k, v in case["plan"]["binds"].items()}
                expected = check_plan(typed, binds)
                r = await c.post("/api/check", json={"plan": case["plan"]})
                assert r.status == 200 and await r.json() == expected, case["name"]
                checked += 1
            assert checked >= 8
            assert (await (await c.post("/api/check", json={"plan": golden_cases()[0]["plan"]})).json()) == (
                golden_cases()[0]["expected"]
            )  # kernel_only
            # the builtins alone, an unknown functor, malformed bodies
            r = await c.post("/api/check", json={"plan": {"instances": {"kernel": "kernel"}}, "catalog": "builtin"})
            assert (await r.json())["ok"]
            r = await c.post("/api/check", json={"plan": {"instances": {"a": "nope"}}})
            assert await r.json() == {
                "ok": False, "error_kind": "unknown", "message": "unknown functor 'nope' for instance 'a'"
            }  # fmt: skip
            for body in ("nope", "[]", '{"plan": []}', '{"plan": {"instances": {"a": 1}}}',
                         '{"plan": {"instances": {}, "binds": {"nodot": "x"}}}',
                         '{"plan": {"instances": {}}, "catalog": "mine"}'):  # fmt: skip
                r = await c.post("/api/check", data=body)
                assert r.status == 400, body
            # the check runs on the event loop: a plan is bounded (a mind has ~15 instances), nesting too
            many = {"plan": {"instances": {f"s{i}": "social" for i in range(257)}}}
            r = await c.post("/api/check", json=many)
            assert r.status == 400 and "at most 256 instances" in await r.text()
            deep = await c.post("/api/check", data="[" * 200_000 + "]" * 200_000)
            assert deep.status == 400
            big = await c.post("/api/check", data=b'{"plan": {"instances": {"a": "' + b"x" * (1024 * 1024) + b'"}}}')
            assert big.status == 413
            # nothing was instantiated or written: the design store has no new version
            assert site.report()["minds"]["testmind"]["definition"]["version"] == 0
        finally:
            await site.stop()


# ---- the guard [S-15] ---------------------------------------------------------------------------------------
@pytest.mark.spec("S-15")
async def test_loopback_is_open_and_beyond_it_the_guard_holds(home, monkeypatch):
    _configure(home)
    monkeypatch.setattr("mindform.report.REPO_ROOT", home.path)
    site = Site(home_source())
    await site.start()
    try:
        open_guard = Guard("127.0.0.1", (), None, where="the module site")
        async with TestClient(TestServer(make_app(site, open_guard))) as c:
            assert (await c.get("/modules.json")).status == 200  # no token on loopback
            here = f"http://{c.host}:{c.port}"
            assert (await c.get("/health", headers={"Origin": here})).status == 200
            assert (await c.get("/health", headers={"Origin": "https://evil.example"})).status == 403
            assert (await c.get("/health", headers={"Host": "evil.example"})).status == 403  # no DNS rebinding
        closed = Guard("0.0.0.0", (), "secret-token", where="the module site", printed_by="`mindform modules serve`")
        assert closed.needs_token
        async with TestClient(TestServer(make_app(site, closed))) as c:
            r = await c.get("/modules.json")
            assert r.status == 403 and "mindform modules serve" in await r.text()
            assert (await c.get("/modules.json", params={"token": "wrong"})).status == 403
            assert (await c.post("/api/check", json={"plan": {"instances": {}}})).status == 403
            r = await c.get("/modules.json", params={"token": "secret-token"})
            assert r.status == 200 and (await r.json())["schema"] == 2 and "mindform_token" in r.cookies
            assert (await c.get("/modules.json")).status == 200  # the cookie
            page = await c.get("/m/testmind", params={"token": "secret-token"})
            assert page.status == 200 and "The module tool is not built" in await page.text()
            here = f"http://{c.host}:{c.port}"
            assert (await c.get("/", headers={"Origin": here}, params={"token": "secret-token"})).status == 200
            for origin in ("https://evil.example", f"http://evil{c.host}:{c.port}", f"http://{c.host}:1{c.port}"):
                r = await c.get("/", headers={"Origin": origin}, params={"token": "secret-token"})
                assert r.status == 403, origin
    finally:
        await site.stop()


# ---- the static export [S-15] -------------------------------------------------------------------------------
@pytest.mark.spec("S-15")
def test_export_is_self_contained(home, tmp_path, monkeypatch):
    _configure(home)
    page = tmp_path / "modules.html"
    page.write_text(FAKE_PAGE, encoding="utf-8")
    site = Site(home_source())
    site.home.refresh()
    report = site.report()
    report["minds"]["testmind"]["definition"]["source"] = "</script><script>alert(1)</script>"  # an evil value
    out = tmp_path / "site"
    written = export(report, out, page=page)
    assert [p.relative_to(out).as_posix() for p in written] == ["index.html", "report.json", "m/testmind.html"]
    for p in written:
        text = p.read_text(encoding="utf-8")
        assert not {u for u in URL_RE.findall(text) if not u.startswith(XML_NAMESPACES)}, p  # no external request
        assert p.suffix != ".html" or "<script>alert" not in text  # the value is in the JSON, not in the markup
    html = (out / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<script id="report" type="application/json">(.*?)</script>', html, re.S)
    assert m and html.index('<body class="app">') < m.start()
    embedded = json.loads(m.group(1))
    assert "<" not in m.group(1) and "\\u003c" in m.group(1)
    assert set(embedded) == {"schema", "catalog", "packages", "services", "minds"}  # no seq / sources offline
    assert embedded["minds"]["testmind"]["source"] == "home"
    assert embedded["minds"]["testmind"]["definition"]["source"] == "</script><script>alert(1)</script>"
    assert json.loads((out / "report.json").read_text(encoding="utf-8")) == embedded
    one = (out / "m" / "testmind.html").read_text(encoding="utf-8")
    m1 = re.search(r'<script id="report" type="application/json">(.*?)</script>', one, re.S)
    assert m1 and list(json.loads(m1.group(1))["minds"]) == ["testmind"]
    with pytest.raises(KeyError):
        export(report, out, ["nobody"], page=page)
    with pytest.raises(ValueError):
        embed("<html><head></head></html>", report)
    monkeypatch.setattr("mindform.report.REPO_ROOT", tmp_path / "unbuilt")
    with pytest.raises(FileNotFoundError):
        export(report, out)


def test_cli_export_and_the_parsers(home, tmp_path, monkeypatch, capsys):
    _configure(home)
    root = tmp_path / "repo"
    (root / "web" / "dist").mkdir(parents=True)
    (root / "web" / "dist" / "modules.html").write_text(FAKE_PAGE, encoding="utf-8")
    monkeypatch.setattr("mindform.report.REPO_ROOT", root)
    out = tmp_path / "out"
    assert main(["modules", "export", "--out", str(out), "testmind", "--no-world", "--profile", "test"]) == 0
    assert "wrote 3 files" in capsys.readouterr().out
    assert (out / "index.html").exists() and (out / "m" / "testmind.html").exists() and (out / "report.json").exists()
    assert main(["modules", "export", "--out", str(out), "nobody"]) == 1
    assert "nobody" in capsys.readouterr().err
    monkeypatch.setattr("mindform.report.REPO_ROOT", tmp_path / "unbuilt")
    assert main(["modules", "export", "--out", str(out)]) == 1
    assert "npm run build:modules" in capsys.readouterr().err
    a = modules_site_parser("serve").parse_args(["--house", "http://127.0.0.1:8770?token=t", "sora"])
    assert a.host == "127.0.0.1" and a.port == 8780 and a.names == ["sora"] and not a.open and not a.tailscale
    with pytest.raises(SystemExit):
        modules_site_parser("export").parse_args([])  # --out is required
    assert main(["modules", "testmind", "--json"]) == 0  # the report command is as it was
    assert json.loads(capsys.readouterr().out)["schema"] == 2


async def test_the_built_page_if_present_makes_no_external_request():
    page = modules_page()
    if page is None:
        pytest.skip("web/dist/modules.html is not built")
    text = page.read_text(encoding="utf-8")
    assert not re.search(r'<(script|link)\b[^>]*\b(src|href)="', text)
    assert "<body" in text  # `embed` puts the report at the start of the body
