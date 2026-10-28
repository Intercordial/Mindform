"""The module site (design M11 §10, [S-15]): `mindform modules serve` and `mindform modules export`.

A small read-only web server over the composition report (schema 2, [S-14]) of two sources: the minds at rest
under `var/minds/`, planned over the packages under `var/modules/` (`HomeSource`: the files are polled for
changes on the injected clock, every mind's plan recomputed when one of them changed), and optionally a
running house (`HouseSource`: its `/modules.json` fetched every few seconds; its minds are the live compositions,
so they win over the home entries of the same name; a house that cannot be reached degrades the report to the
home minds and says so). Changes are pushed to the page over SSE (`/events`). The API is data in, data out:
`POST /api/check` is the static check of a plan ([S-6], `report.check_plan`) and instantiates nothing.

Routes (`make_app`):

    GET  /  /m/<mind>  /diff  /modules   the app page (web/dist/modules.html; a note when it is not built)
    GET  /modules.json  /api/report      the report: schema 2 + `seq`, `sources`, each mind's `source`; ?mind=
    GET  /events                         SSE: `report` {seq} (also on connecting), `source` {home, house}, `ping`
    GET  /api/catalog  /api/packages     {seq, catalog} / {seq, packages}
    POST /api/check                      {plan: {instances, binds}, catalog?: "house" | "builtin"} -> check_plan
    GET  /api/docs                       this API, as Markdown
    GET  /health                         {ok, seq, sources}

Access beyond a loopback bind is behind the Gateway's guard (`mindform.guard`). `export` writes a static site:
every page embeds its report (`<script id="report" type="application/json">`, `<` escaped) and makes no request.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import aiohttp
from aiohttp import web

from mindform.catalog import Catalog
from mindform.clock import Clock
from mindform.definition.store import GENOME_DIR
from mindform.guard import Guard, not_framed
from mindform.kernel import KERNEL_FUNCTOR
from mindform.ontology import MindHome
from mindform.report import SCHEMA, check_plan, modules_page, modules_placeholder, plan_minds, to_json, xirang_standin

log = logging.getLogger("mindform.modsite")

POLL_S = 2.0  # how often the home files are looked at
HOUSE_POLL_S = 5.0  # how often a house's /modules.json is fetched
HOUSE_TIMEOUT_S = 5.0
PING_S = 15.0
MAX_CHECK_BYTES = 1024 * 1024  # a plan to check
MAX_CHECK_INSTANCES = 256  # instances and binds of a plan to check (the check runs on the loop; a mind has ~15)
MAX_CHECK_BINDS = 1024
MAX_HOUSE_BYTES = 16 * 1024 * 1024  # a house's report
QUEUE_SIZE = 64  # events a slow SSE client may fall behind by before it loses some
MIND_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
EMPTY: dict[str, Any] = {"schema": SCHEMA, "catalog": [], "packages": [], "services": [], "minds": {}}

API_DOCS = """\
# Mindform module site — API

Everything here is read-only and JSON (`Cache-Control: no-store`). Nothing instantiates a module.

- `GET /modules.json` (alias `GET /api/report`): the composition report, schema 2
  (`packages/kit/spec/module.md` [S-14]):
  `{schema, catalog, packages, services, minds, seq, sources}`. Each entry of `minds` carries a `source`:
  `"home"` (planned from the mind's files under var/minds) or `"house"` (the live composition of a running
  house, which wins over the home entry of the same name). `?mind=<name>` keeps one mind (404 if unknown).
  `seq` grows with every change of the report; `sources` is
  `{home: {minds_dir, modules_dir, ok, error}, house: {url, ok, error} | null}`.
- `GET /api/catalog` -> `{seq, catalog}`; `GET /api/packages` -> `{seq, packages}`: those parts of the report.
- `POST /api/check` with `{"plan": {"instances": {name: functor_id}, "binds": {"inst.iface": provider}},
  "catalog": "house" | "builtin"}` (body at most 1 MiB; `binds` and `catalog` optional, default the house
  catalog: builtins + packages). The static check of that plan ([S-6]), the same `Composite.check` /
  `Composite.resolve_plan` a wake boundary runs: `{"ok": true, "order": [...], "bindings": {"inst.iface":
  provider | [providers] | null}}` or `{"ok": false, "error_kind": "name" | "reserved" | "missing" |
  "ambiguous" | "version" | "bind" | "cycle" | "unknown", "message"}` (`unknown`: a functor id that is not in
  the catalog). 400 on a malformed body or a plan over 256 instances / 1024 binds.
- `GET /events`: server-sent events. `report` (data `{"seq": n}`: fetch the report again if `n` is not the seq
  last seen; one is sent on connecting, with the current seq), `source` (data `{"home": {minds_dir, modules_dir,
  ok, error}, "house": {url, ok, error} | null}`: a source came, went or failed), `ping` (every 15 s).
- `GET /health` -> `{ok, seq, sources}`.
- `GET /api/docs`: this text.

Beyond a loopback bind the site is behind the Gateway's guard: `?token=` once (then a cookie), same-origin
requests only, allowed host names.
"""


# ---- sources ---------------------------------------------------------------------------------------------
def _tree(root: Path) -> list[tuple[str, int, int]]:
    """(path, mtime_ns, size) of every file under `root` (dot entries and __pycache__ left out), sorted."""
    out: list[tuple[str, int, int]] = []
    if not root.is_dir():
        return out
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.name.startswith(".") or p.name == "__pycache__":
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            if p.is_dir():
                stack.append(p)
            else:
                out.append((str(p.relative_to(root)), st.st_mtime_ns, st.st_size))
    return sorted(out)


class HomeSource:
    """The minds at rest under `minds` (var/minds), planned the way `mindform up` builds them over the packages
    under `modules` (var/modules); `names` restricts to some of them. `refresh()` looks at the files a report
    depends on — each mind's `mind.toml` and design store (`ontology/genome/`), the modules directory — and
    recomputes the report (`plan_minds`, read-only: nothing is written) when one of them changed. A mind that
    does not build is reported in its place as `{"error": why}`; a failure of the whole computation keeps the
    last report and is told in `error`."""

    def __init__(
        self,
        minds: Path,
        modules: Path,
        *,
        names: Sequence[str] = (),
        profile: str | None = None,
        world: bool = True,
        interval: float = POLL_S,
    ) -> None:
        self.minds = Path(minds)
        self.modules = Path(modules)
        self.only = tuple(names)
        self.profile = profile
        self.world = world
        self.interval = interval
        self.data: dict[str, Any] | None = None
        self.catalog: Catalog | None = None
        self.error: str | None = None
        self._stamp: tuple[Any, ...] | None = None

    def names(self) -> list[str]:
        if not self.minds.is_dir():
            return []
        found = sorted(p.name for p in self.minds.iterdir() if MindHome(p).exists())
        return [n for n in found if n in self.only] if self.only else found

    def stamp(self) -> tuple[Any, ...]:
        items: list[Any] = []
        for name in self.names():
            home = MindHome(self.minds / name)
            try:
                st = home.config_path.stat()
                items.append((name, st.st_mtime_ns, st.st_size))
            except OSError:
                items.append((name, None, None))
            items.append((name, tuple(_tree(home.ontology.root / GENOME_DIR))))
        items.append(("modules", tuple(_tree(self.modules))))
        return tuple(items)

    def refresh(self) -> bool:
        """Recompute the report if the files changed (or nothing was computed yet); True when the report changed."""
        try:
            stamp = self.stamp()
        except OSError as exc:  # a mind directory unreadable for a while: told, and recomputed once it is readable
            self.error, self._stamp = f"{type(exc).__name__}: {exc}", None
            log.warning("the home files could not be looked at: %s", self.error)
            return False
        if stamp == self._stamp and self.data is not None:
            return False
        self._stamp = stamp
        try:
            data = self.plan()
        except Exception as exc:  # noqa: BLE001 - the site stays up with the last report
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("the home report could not be computed: %s", self.error)
            return False
        self.error = None
        if data == self.data:
            return False
        self.data = data
        return True

    def plan(self) -> dict[str, Any]:
        from mindform.house_catalog import catalog

        homes = [MindHome(self.minds / n) for n in self.names()]
        logs = [logging.getLogger(n) for n in ("mindform", "xirang")]
        levels = [log.level for log in logs]
        for log in logs:
            log.setLevel(logging.ERROR)  # the plans' notes (no Xirang deployment) are not for the server's log
        try:
            self.catalog = catalog(self.modules)
            return plan_minds(homes, profile=self.profile, xirang=xirang_standin() if self.world else None,
                              catalog=self.catalog)  # fmt: skip
        finally:
            for log, level in zip(logs, levels, strict=True):
                log.setLevel(level)


class HouseSource:
    """A running house's `/modules.json` (`mindform up`), fetched every `interval` seconds. `url` is the house
    (`http://127.0.0.1:8770`, or its `/modules.json`), `?token=` the window's token beyond localhost; the token
    is sent, never shown. `ok` / `error` say whether the last fetch worked; `data` is the last report, None while
    the house cannot be reached (its minds are then not live, so they leave the merged report)."""

    def __init__(self, url: str, *, interval: float = HOUSE_POLL_S, timeout: float = HOUSE_TIMEOUT_S) -> None:
        parts = urlsplit(url if "://" in url else f"http://{url}")
        self.token = parse_qs(parts.query).get("token", [None])[0]
        path = parts.path.rstrip("/")
        if not path.endswith("/modules.json"):
            path += "/modules.json"
        self.url = f"{parts.scheme}://{parts.netloc}{path}"
        self.interval = interval
        self.timeout = timeout
        self.ok = False
        self.error: str | None = "not fetched yet"
        self.data: dict[str, Any] | None = None
        self._session: aiohttp.ClientSession | None = None

    def state(self) -> dict[str, Any]:
        return {"url": self.url, "ok": self.ok, "error": self.error}

    async def fetch(self) -> tuple[bool, bool]:
        """One fetch: (the source's state changed, the report changed)."""
        was = (self.ok, self.error)
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout), cookie_jar=aiohttp.DummyCookieJar()
            )
        params = {"token": self.token} if self.token else None
        try:
            async with self._session.get(self.url, params=params) as r:
                if r.status != 200:
                    raise ValueError(f"HTTP {r.status}")
                raw = bytearray()  # read(n) returns what is buffered, not the whole body: read to the end
                async for chunk in r.content.iter_chunked(64 * 1024):
                    raw += chunk
                    if len(raw) > MAX_HOUSE_BYTES:
                        raise ValueError("the report is over the size limit")
                data = json.loads(raw)
                if (
                    not isinstance(data, dict)
                    or data.get("schema") != SCHEMA
                    or not isinstance(data.get("minds"), dict)
                ):
                    raise ValueError("not a schema 2 report")
        except (aiohttp.ClientError, TimeoutError, ValueError, RecursionError, OSError) as exc:
            self.ok, self.error = False, f"{type(exc).__name__}: {exc}"[:200]
            changed, self.data = self.data is not None, None
        else:
            changed, self.data = data != self.data, data
            self.ok, self.error = True, None
        return (self.ok, self.error) != was, changed

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


# ---- the site --------------------------------------------------------------------------------------------
class Site:
    """The sources merged into one report, a sequence number that grows with every change, and the subscribers
    (`/events`) told of changes. `start()` computes the first report and polls the sources on `clock`."""

    def __init__(self, home: HomeSource, house: HouseSource | None = None, *, clock: Clock | None = None) -> None:
        self.home = home
        self.house = house
        self.clock = clock or Clock()
        self.seq = 0
        self.subscribers: set[asyncio.Queue] = set()
        self._merged: dict[str, Any] | None = None
        self._tasks: list[asyncio.Task] = []

    # ---- events ----
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)

    def publish(self, event: str, data: dict[str, Any] | None) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait((event, data))
            except asyncio.QueueFull:  # the client is behind; it gets the next event (a `report` means "fetch again")
                if event == "close":  # but a client that fell behind is still let go at shutdown
                    q.get_nowait()
                    q.put_nowait((event, data))

    def bump(self) -> None:
        self.seq += 1
        self._merged = None
        self.publish("report", {"seq": self.seq})

    # ---- the report ----
    def sources(self) -> dict[str, Any]:
        return {
            "home": {
                "minds_dir": str(self.home.minds),
                "modules_dir": str(self.home.modules),
                "ok": self.home.error is None,
                "error": self.home.error,
            },
            "house": self.house.state() if self.house else None,
        }

    def report(self, mind: str | None = None) -> dict[str, Any]:
        """The merged report; with `mind`, only that mind (KeyError if there is none)."""
        if self._merged is None:
            self._merged = self._merge()
        data = {**self._merged, "seq": self.seq, "sources": self.sources()}
        if mind is not None:
            data["minds"] = {mind: data["minds"][mind]}
        return data

    def _merge(self) -> dict[str, Any]:
        home = self.home.data or EMPTY
        out: dict[str, Any] = {
            "schema": SCHEMA,
            "catalog": list(home["catalog"]),
            "packages": list(home["packages"]),
            "services": list(home["services"]),
            "minds": {n: {**m, "source": "home"} for n, m in home["minds"].items()},
        }
        live = self.house.data if self.house else None
        if live:
            for key in ("catalog", "packages"):  # the house may know functors the home does not: by id
                known = {f.get("id") for f in out[key]}
                out[key] = sorted(
                    out[key] + [f for f in live.get(key, []) if f.get("id") not in known], key=lambda f: f.get("id")
                )
            out["services"] = sorted(set(out["services"]) | set(live.get("services", [])))
            for n, m in live["minds"].items():
                out["minds"][n] = {**m, "source": "house"}
            out["minds"] = dict(sorted(out["minds"].items()))
        return out

    @property
    def catalog(self) -> Catalog:
        from mindform.house_catalog import catalog

        if self.home.catalog is None:
            self.home.catalog = catalog(self.home.modules)
        return self.home.catalog

    def check(self, instances: dict[str, str], binds: dict[str, str], which: str = "house") -> dict[str, Any]:
        """`report.check_plan` of a plan given as data, typed over the house catalog (builtins + packages) or the
        builtins alone; a functor id the catalog lacks is the `unknown` error kind (as in the page's engine)."""
        from mindform.house_catalog import BUILTINS

        cat = BUILTINS if which == "builtin" else self.catalog
        typed = {}
        for name, fid in sorted(instances.items()):
            if fid in cat:
                typed[name] = cat.get(fid)
            elif fid == "kernel":
                typed[name] = KERNEL_FUNCTOR  # built by the mind, not the catalog
            else:
                return {
                    "ok": False,
                    "error_kind": "unknown",
                    "message": f"unknown functor {fid!r} for instance {name!r}",
                }
        return check_plan(typed, {(k.split(".", 1)[0], k.split(".", 1)[1]): v for k, v in binds.items()})

    # ---- lifecycle ----
    async def start(self) -> None:
        if self.home.refresh():
            self.bump()
        self._tasks.append(asyncio.create_task(self._poll_home()))
        if self.house is not None:
            self._tasks.append(asyncio.create_task(self._poll_house()))
        self._tasks.append(asyncio.create_task(self._ping()))

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        for t in self._tasks:
            try:
                await t
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - stopping
                pass
        self._tasks.clear()
        if self.house is not None:
            await self.house.close()
        self.publish("close", None)

    async def _poll_home(self) -> None:
        while True:
            await self.clock.sleep(self.home.interval)
            was = self.home.error
            try:
                changed = self.home.refresh()
            except Exception as exc:  # noqa: BLE001 - the poll goes on (a mind directory may be unreadable a while)
                log.exception("the home files could not be looked at")
                self.home.error, changed = f"{type(exc).__name__}: {exc}"[:200], False
            if changed:
                self.bump()
            if self.home.error != was:
                self.publish("source", self.sources())

    async def _poll_house(self) -> None:
        assert self.house is not None
        while True:
            try:
                state_changed, data_changed = await self.house.fetch()
            except Exception:  # noqa: BLE001 - the poll goes on
                log.exception("house %s: the fetch failed", self.house.url)
                state_changed = data_changed = False
            if data_changed:
                self.bump()
            if state_changed:
                log.info("house %s: %s", self.house.url, "reachable" if self.house.ok else self.house.error)
                self.publish("source", self.sources())
            await self.clock.sleep(self.house.interval)

    async def _ping(self) -> None:
        while True:
            await self.clock.sleep(PING_S)
            self.publish("ping", {})


# ---- the web application ---------------------------------------------------------------------------------
def _json(data: Any, status: int = 200) -> web.Response:
    body = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return web.json_response(text=body, status=status, headers={"Cache-Control": "no-store"})


def _plan_of(body: Any) -> tuple[dict[str, str], dict[str, str], str]:
    """(instances, binds, catalog) of a `/api/check` body, or ValueError."""
    if not isinstance(body, dict) or not isinstance(body.get("plan"), dict):
        raise ValueError('the body is an object {"plan": {"instances": {...}, "binds": {...}}}')
    plan = body["plan"]
    instances, binds = plan.get("instances"), plan.get("binds", {})
    if not isinstance(instances, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in instances.items()
    ):
        raise ValueError("plan.instances maps instance names to functor ids (strings)")
    if not isinstance(binds, dict) or not all(
        isinstance(k, str) and "." in k and isinstance(v, str) for k, v in binds.items()
    ):
        raise ValueError('plan.binds maps "instance.interface" to a provider instance name (strings)')
    if len(instances) > MAX_CHECK_INSTANCES or len(binds) > MAX_CHECK_BINDS:
        raise ValueError(f"a plan has at most {MAX_CHECK_INSTANCES} instances and {MAX_CHECK_BINDS} binds")
    which = body.get("catalog", "house")
    if which not in ("house", "builtin"):
        raise ValueError('catalog is "house" (default: builtins + packages) or "builtin"')
    return instances, binds, which


def make_app(site: Site, guard: Guard | None = None) -> web.Application:
    """The site's routes (module docstring) behind `guard` (none: open, for a loopback bind)."""

    async def page(request: web.Request) -> web.StreamResponse:
        built = modules_page()
        if built is None:
            return web.Response(
                text=modules_placeholder(), content_type="text/html", headers={"Cache-Control": "no-store"}
            )
        return web.FileResponse(built, headers={"Cache-Control": "no-store"})

    async def report(request: web.Request) -> web.Response:
        mind = request.query.get("mind")
        try:
            return _json(site.report(mind))
        except KeyError:
            raise web.HTTPNotFound(text=f"no mind named {mind!r} in the report") from None

    async def part(request: web.Request) -> web.Response:
        key = request.match_info["part"]
        return _json({"seq": site.seq, key: site.report()[key]})

    async def check(request: web.Request) -> web.Response:
        try:
            body = json.loads(await request.read())
        except (ValueError, RecursionError):
            raise web.HTTPBadRequest(text="bad request: the body is not JSON") from None
        try:
            instances, binds, which = _plan_of(body)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=f"bad request: {exc}") from None
        return _json(site.check(instances, binds, which))

    async def docs(request: web.Request) -> web.Response:
        return web.Response(text=API_DOCS, content_type="text/markdown", headers={"Cache-Control": "no-store"})

    async def health(request: web.Request) -> web.Response:
        return _json({"ok": True, "seq": site.seq, "sources": site.sources()})

    async def events(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            }  # fmt: skip
        )
        await resp.prepare(request)
        q = site.subscribe()
        try:
            # a real event (an SSE comment never reaches the page): a change between the page's fetch and this
            # subscription is not lost
            await resp.write(f"retry: 2000\nevent: report\ndata: {json.dumps({'seq': site.seq})}\n\n".encode())
            while True:
                event, data = await q.get()
                if event == "close":
                    break
                await resp.write(f"event: {event}\ndata: {json.dumps(data, sort_keys=True)}\n\n".encode())
        except (ConnectionResetError, ConnectionError):
            pass  # the client went away
        finally:
            site.unsubscribe(q)
        return resp

    async def close_streams(app: web.Application) -> None:
        site.publish("close", None)

    app = web.Application(middlewares=[guard.middleware] if guard else [], client_max_size=MAX_CHECK_BYTES)
    app.on_response_prepare.append(not_framed)
    app.on_shutdown.append(close_streams)
    for path in ("/", "/modules", "/diff", "/m/{mind}"):
        app.router.add_get(path, page)
    app.router.add_get("/modules.json", report)
    app.router.add_get("/api/report", report)
    app.router.add_get("/api/{part:catalog|packages}", part)
    app.router.add_post("/api/check", check)
    app.router.add_get("/api/docs", docs)
    app.router.add_get("/health", health)
    app.router.add_get("/events", events)
    return app


async def run(
    site: Site,
    host: str = "127.0.0.1",
    port: int = 8780,
    *,
    guard: Guard | None = None,
    open_browser: bool = False,
    on_ready=None,
) -> None:
    """Serve until cancelled (Ctrl-C). `on_ready(url)` is called with the URL once bound (port 0: a free one)."""
    await site.start()
    runner = web.AppRunner(make_app(site, guard), access_log=None)
    await runner.setup()
    tcp = web.TCPSite(runner, host, port)
    await tcp.start()
    bound = tcp._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
    token = guard.token() if guard and guard.needs_token else None
    url = f"http://{f'[{host}]' if ':' in host else host}:{bound}/" + (f"?token={token}" if token else "")
    print(f"the module site is at {url}  (Ctrl-C to stop)", flush=True)
    if guard:
        for name in guard.allowed_hosts:
            print(f"via your proxy: https://{name}/?token={token}", flush=True)
    if open_browser:
        webbrowser.open(url)
    if on_ready is not None:
        on_ready(url)
    try:
        await asyncio.Event().wait()
    finally:
        await site.stop()
        await runner.cleanup()


# ---- the static export -----------------------------------------------------------------------------------
def embed(html: str, report: dict[str, Any], kind: str | None = None) -> str:
    """`html` (the built page) with `report` embedded as `<script id="report" type="application/json">` at the
    start of the body: every `<` of the JSON is written `\\u003c`, so no value can open or close a tag. `kind`
    ("index" or "mind") marks an exported page on the root element (`data-export`), which tells the page to
    link between the exported files instead of the site's routes."""
    body = re.search(r"<body\b[^>]*>", html)
    if body is None:
        raise ValueError("the page has no <body>")
    if kind is not None:
        if kind not in ("index", "mind"):
            raise ValueError(f"export kind must be 'index' or 'mind', not {kind!r}")
        root = re.search(r"<html\b[^>]*>", html)
        if root is None:
            raise ValueError("the page has no <html>")
        tag = root.group(0)[:-1] + f' data-export="{kind}">'
        html = html[: root.start()] + tag + html[root.end() :]
        body = re.search(r"<body\b[^>]*>", html)
        assert body is not None
    data = json.dumps(report, sort_keys=True, ensure_ascii=False).replace("<", "\\u003c")
    script = f'<script id="report" type="application/json">{data}</script>'
    return html[: body.end()] + "\n" + script + html[body.end() :]


def export(report: dict[str, Any], out: Path, names: Sequence[str] = (), *, page: Path | None = None) -> list[Path]:
    """Write a static site of `report` under `out`: `index.html` (every mind), `m/<mind>.html` (one mind, the
    catalog and packages with it) and `report.json`; `names` restricts the minds. Every page is the built page
    with its report embedded, self-contained (no request). The written paths, in order."""
    page = page or modules_page()
    if page is None:
        raise FileNotFoundError("web/dist/modules.html is not built: cd web && npm install && npm run build:modules")
    html = page.read_text(encoding="utf-8")
    minds = list(names) or sorted(report["minds"])
    for n in minds:
        if n not in report["minds"]:
            raise KeyError(f"no mind named {n!r} in the report")
        if not MIND_NAME_RE.match(n):
            raise ValueError(f"mind name {n!r} is not a file name")
    base = {k: v for k, v in report.items() if k not in ("seq", "sources")}
    full = {**base, "minds": {n: report["minds"][n] for n in minds}}
    out = Path(out)
    (out / "m").mkdir(parents=True, exist_ok=True)
    written = [out / "index.html", out / "report.json"]
    (out / "index.html").write_text(embed(html, full, "index"), encoding="utf-8")
    (out / "report.json").write_text(to_json(full), encoding="utf-8")
    for n in minds:
        path = out / "m" / f"{n}.html"
        path.write_text(embed(html, {**full, "minds": {n: full["minds"][n]}}, "mind"), encoding="utf-8")
        written.append(path)
    return written
