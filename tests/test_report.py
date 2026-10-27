"""M8 [S-8] / M11 [S-14]: the composition report — `mindform modules` (schema 2), the house's /modules.json, the
page's fixture and the golden set of the static resolution."""

import json
import os
import re
import shutil
import tomllib
from pathlib import Path

import aiohttp
import pytest
import tomli_w
from aiohttp.test_utils import TestClient, TestServer

from mindform.assembly import BUILTINS, build_mind
from mindform.cli import main, modules_app
from mindform.config import MindConfig
from mindform.definition.store import INITIAL, INITIAL_REASON
from mindform.env.base import Env
from mindform.kernel import KERNEL_FUNCTOR
from mindform.module import Interface, Module, Requirement
from mindform.report import (
    ERROR_KINDS,
    check_plan,
    functor_id,
    golden_cases,
    golden_json,
    modules_page,
    plan_mind,
    plan_minds,
    render_text,
    report_house,
    report_mind,
    report_v2,
    to_json,
    xirang_standin,
)

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "testdata" / "modules_golden.json"
SAMPLE = ROOT / "testdata" / "modules_sample.json"
HELLO = ROOT / "testdata" / "packages" / "hello"
MIND_KEYS = {"composition", "plan", "definition", "definitions"}
ENABLED = ["time", "user", "self", "identity", "social", "social_b", "xirang", "voice", "design"]
KERNEL = ["kernel", "organizer", "codec", "llm", "router", "harness"]


def _configure(home, **envs) -> MindConfig:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {
        "enabled": ENABLED,
        "instances": {"social_b": {"functor": "social", "relay": "ws://127.0.0.1:1/relay"}},
        "bind": {"social_b": {"identity": "identity"}},
        **envs,
    }
    data.setdefault("llm", {})["profile"] = "test"
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    return MindConfig.load(home.config_path)


class Extra(Module):
    """A member no functor built (an operator's extra module)."""

    name = "extra"
    kind = "probe"
    provides = (Interface("probe", 1),)
    requires = (Requirement("identity", 1, optional=True), Requirement("env", 1, many=True))


@pytest.mark.spec("S-8")
def test_report_is_deterministic_and_complete(home):
    _configure(home)
    first = to_json(plan_mind(home, xirang=xirang_standin()))  # a deployment stands in: the house's composition
    assert first == to_json(plan_mind(home, xirang=xirang_standin()))
    data = json.loads(first)
    assert set(data) == {"catalog", "composition", "definition", "mind"} and data["mind"] == "testmind"
    comp = data["composition"]
    assert set(comp) == {"absent", "bindings", "instances", "order", "services"}
    assert comp["order"] == [i["name"] for i in comp["instances"]] and set(comp["order"]) == {*ENABLED, *KERNEL}
    order = comp["order"]
    assert order[-1] == "harness" and order.index("kernel") < order.index("design")  # dependency order
    assert order.index("identity") < order.index("social") < order.index("social_b")
    assert order.index("organizer") < order.index("harness") and order.index("llm") < order.index("router")
    assert comp["absent"] == [] and comp["services"] == ["xirang"]
    by_binding = {(b["instance"], b["interface"]): b["to"] for b in comp["bindings"]}
    assert by_binding[("social", "identity")] == "identity" and by_binding[("social_b", "identity")] == "identity"
    assert by_binding[("design", "mind")] == "kernel" and by_binding[("harness", "organizer")] == "organizer"
    assert by_binding[("harness", "kernel.services")] == "kernel"
    assert by_binding[("xirang", "kernel.events")] == "kernel" and by_binding[("xirang", "identity")] == "identity"
    assert by_binding[("harness", "env")] == sorted(ENABLED) and by_binding[("router", "llm")] == ["llm"]
    by_name = {i["name"]: i for i in comp["instances"]}
    assert by_name["social_b"]["functor"] == "social" and by_name["social"]["functor"] == "social"
    assert by_name["kernel"]["functor"] == "kernel" and by_name["kernel"]["kind"] == "kernel"
    assert by_name["llm"]["functor"] == "fake" and by_name["codec"]["functor"] == "meta"
    assert {by_name[n]["kind"] for n in KERNEL} == set(KERNEL)
    assert {a["name"] for a in by_name["xirang"]["actions"]} >= {"say", "emote", "travel", "claim"}
    assert {s["name"] for s in by_name["voice"]["streams"]} and by_name["time"]["tunables"]
    assert [f["id"] for f in data["catalog"]] == sorted([*BUILTINS.ids(), "kernel"])
    kernel = next(f for f in data["catalog"] if f["id"] == "kernel")
    assert kernel["kind"] == "kernel" and kernel["cls"].endswith(KERNEL_FUNCTOR.cls.__qualname__)
    social = next(f for f in data["catalog"] if f["id"] == "social")
    assert social["requires"] == [{"name": "identity", "version": 1, "optional": False, "many": False}]
    assert [i["name"] for i in social["provides"]] == ["env"]
    assert social["config"] == sorted(BUILTINS.get("social").config)
    harness = next(f for f in data["catalog"] if f["id"] == "harness")
    assert {r["name"] for r in harness["requires"]} >= {"kernel.services", "organizer", "codec", "router", "env"}
    assert data["definition"] == {
        "version": 0, "reason": INITIAL_REASON, "source": INITIAL, "pending": None, "tunables": {}, "codec": "meta"
    }  # fmt: skip
    assert by_name["kernel"]["version"] == 1  # the kernel's module version
    assert '"ts":' not in first and '"id": "p-' not in first  # no timestamps, no perception ids


def test_absent_members_and_extras(home):
    _configure(home)
    data = plan_mind(home)  # no Xirang deployment: its environments are planned but absent
    assert data["composition"]["absent"] == ["voice", "xirang"] and data["composition"]["services"] == []
    assert "xirang" not in data["composition"]["order"]
    mind = build_mind(home, extra_envs=[Extra()])
    data = report_mind(mind)
    inst = {i["name"]: i for i in data["composition"]["instances"]}
    assert inst["extra"]["functor"] is None and inst["extra"]["cls"].endswith("test_report.Extra")
    assert functor_id(BUILTINS, mind.composition.get("kernel")) == "kernel"  # not in the plan: by its class
    bindings = data["composition"]["bindings"]
    assert {"instance": "extra", "interface": "identity", "to": "identity"} in bindings
    envs = next(b["to"] for b in bindings if b["instance"] == "extra" and b["interface"] == "env")
    assert envs == sorted(e for e in ENABLED if e not in ("voice", "xirang"))
    text = render_text(data)
    assert "identity? -> identity" in text and "env* -> " in text and "absent (planned" in text
    assert "kernel       kernel" in text and "catalog (" in text


@pytest.mark.spec("S-8")
def test_cli_modules_is_byte_identical_across_runs(home, capsys):
    _configure(home)
    assert main(["modules", "testmind", "--json"]) == 0
    first = capsys.readouterr().out
    assert main(["modules", "testmind", "--json"]) == 0
    assert capsys.readouterr().out == first
    data = json.loads(first)
    assert data["schema"] == 2 and list(data["minds"]) == ["testmind"] and first == to_json(data)  # sorted, indented
    mind = data["minds"]["testmind"]
    assert set(mind) == MIND_KEYS and set(mind["composition"]["order"]) == {*ENABLED, *KERNEL}
    assert main(["modules", "testmind", "--no-world"]) == 0
    text = capsys.readouterr().out
    assert "social_b" in text and "requires -> bound to" in text and "services: none" in text
    assert "design history: v0" in text and "design v0" in text and "catalog (" in text
    assert main(["modules", "nobody"]) == 1
    assert main(["modules", "--json"]) == 0  # no names: every mind under var/minds
    assert list(json.loads(capsys.readouterr().out)["minds"]) == ["testmind"]
    shutil.rmtree(home.path)
    assert main(["modules"]) == 1


async def test_house_serves_the_live_report(home, journal, ledger, monkeypatch):
    from mindform.house import House
    from mindform.llm.fake import FakeBackend

    _configure(home)
    be = FakeBackend()
    house = House(
        [home],
        relay_port=0,
        heartbeat_seconds=0,
        ledger=ledger,
        world_port=0,
        registry_port=0,
        plot_port=0,
        backends={home.name: {"interactive": be, "background": be}},
    )
    await house.start()
    try:
        base = f"http://127.0.0.1:{house.gateway.port}"
        async with aiohttp.ClientSession() as s:
            r = await s.get(base + "/modules.json")
            assert r.status == 200
            data = await r.json()
            assert data["schema"] == 2 and list(data["minds"]) == ["testmind"]
            assert set(data) == {"schema", "catalog", "packages", "services", "minds"}
            assert data == json.loads(json.dumps(report_v2(house.catalog, house.minds)))
            mind = data["minds"]["testmind"]
            assert set(mind) == MIND_KEYS and set(mind["composition"]["order"]) == {*ENABLED, *KERNEL}
            assert "xirang" in mind["composition"]["services"] and "relay" in mind["composition"]["services"]
            assert "xirang" in data["services"] and "relay" in data["services"]
            assert mind["composition"] == report_mind(house.minds["testmind"])["composition"]
            assert [g["version"] for g in mind["definitions"]] == [0]
            assert (await s.get(base + "/modules.json", headers={"Origin": "https://evil.example"})).status == 403
            page = await s.get(base + "/modules")  # web/dist/modules.html: the single-file build
            text = await page.text()
            assert page.status == 200 and "<html" in text.lower() and "The module tool is not built" not in text
            monkeypatch.setattr("mindform.report.REPO_ROOT", home.path)  # review C7: not built yet
            page = await s.get(base + "/modules")
            assert page.status == 200 and "The module tool is not built" in (await page.text())
    finally:
        await house.stop()


def test_the_sample_fixture_matches_the_prefab():
    """testdata/modules_sample.json is `mindform modules sora --json --profile test` of a fresh sora (schema 2);
    the tool's file picker and the published artifact read it."""
    sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
    assert sample["schema"] == 2 and set(sample) == {"schema", "catalog", "packages", "services", "minds"}
    assert list(sample["minds"]) == ["sora"] and set(sample["minds"]["sora"]) == MIND_KEYS
    d = sample["minds"]["sora"]["definition"]
    assert d["version"] == 0 and d["source"] == INITIAL and d["pending"] is None and d["codec"] == "meta"
    assert [f["id"] for f in sample["catalog"]] == sorted([*BUILTINS.ids(), "kernel"])
    assert all(f["origin"] == "builtin" and "package" not in f for f in sample["catalog"])
    assert sample["packages"] == [] and sample["services"] == ["xirang"]
    prefab = tomllib.loads((ROOT / "prefab" / "sora" / "mind.extra.toml").read_text(encoding="utf-8"))
    comp = sample["minds"]["sora"]["composition"]
    assert set(comp["order"]) | set(comp["absent"]) == {*prefab["envs"]["enabled"], *KERNEL}  # claude_code: absent?
    assert all(isinstance(i["actions"], list) for i in comp["instances"] if i["kind"] == "env")
    env_functors = {i["functor"] for i in comp["instances"] if i["kind"] == "env"}
    assert all(issubclass(BUILTINS.get(f).cls, Env) for f in env_functors)
    assert next(i for i in comp["instances"] if i["name"] == "llm")["functor"] == "fake"
    plan = sample["minds"]["sora"]["plan"]
    assert set(plan["instances"]) == set(comp["order"]) | set(comp["absent"])
    assert plan["instances"]["kernel"] == "kernel"
    assert [g["version"] for g in sample["minds"]["sora"]["definitions"]] == [0]


# ---- schema 2 (design M11 §1.1, [S-14]) ---------------------------------------------------------------------
@pytest.mark.spec("S-14")
def test_report_v2_shape_packages_and_design_history(home, tmp_path, monkeypatch):
    modules = tmp_path / "modules"
    modules.mkdir()
    shutil.copytree(HELLO, modules / "hello")
    shutil.copytree(ROOT / "testdata" / "packages" / "greedy", modules / "greedy")
    monkeypatch.setenv("MINDFORM_MODULES", str(modules))
    _configure(home, available=["board", "hello", "library"])
    mind = build_mind(home, xirang=xirang_standin())
    mind.designer.adopt(
        "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[board()])", "a board to plan on"
    )
    mind.designer.adopt(
        "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[board(), hello()])", "say hello"
    )
    first = to_json(plan_minds([home], xirang=xirang_standin()))
    assert first == to_json(plan_minds([home], xirang=xirang_standin()))  # byte-identical
    data = json.loads(first)
    assert set(data) == {"schema", "catalog", "packages", "services", "minds"} and data["schema"] == 2
    assert data["services"] == ["xirang"] and list(data["minds"]) == ["testmind"]
    # the catalog carries origins; a package's functor names its package
    by_id = {f["id"]: f for f in data["catalog"]}
    assert by_id["board"]["origin"] == "builtin" and "package" not in by_id["board"]
    assert by_id["hello"]["origin"] == str(modules / "hello") and by_id["hello"]["package"] == "hello"
    assert set(by_id["hello"]) == {"id", "kind", "cls", "requires", "provides", "config", "origin", "package"}
    # the packages: one loaded, one refused, both with the design's fields
    pk = {p["id"]: p for p in data["packages"]}
    assert set(pk["hello"]) == {"id", "version", "kind", "entry", "description", "author", "licence", "capabilities",
                                "allowed", "origin", "host", "ok", "reason"}  # fmt: skip
    assert pk["hello"]["ok"] is True and pk["hello"]["version"] == "0.1.0"
    assert pk["hello"]["host"] == {"out_of_process": False, "trust": "system"}
    assert pk["greedy"]["ok"] is False and "not allowed" in pk["greedy"]["reason"]
    assert pk["greedy"]["capabilities"] == ["network"] and pk["greedy"]["allowed"] == []
    # the mind: composition (schema 1), the static plan with binds, the design in effect, the history
    m = data["minds"]["testmind"]
    assert set(m) == MIND_KEYS and set(m["composition"]) == {"absent", "bindings", "instances", "order", "services"}
    assert m["definition"]["version"] == 2 and m["definition"]["codec"] == "meta"
    assert set(m["definition"]) == {"version", "reason", "source", "pending", "tunables", "codec"}
    assert "add=[board(), hello()]" in m["definition"]["source"] and m["definition"]["reason"] == "say hello"
    assert set(m["plan"]) == {"instances", "binds"} and m["plan"]["binds"] == {"social_b.identity": "identity"}
    assert m["plan"]["instances"]["kernel"] == "kernel" and m["plan"]["instances"]["codec"] == "meta"
    assert m["plan"]["instances"]["hello"] == "hello" and m["plan"]["instances"]["social_b"] == "social"
    assert set(m["plan"]["instances"]) == set(m["composition"]["order"])
    assert [g["version"] for g in m["definitions"]] == [0, 1, 2]
    assert all(set(g) == {"version", "reason", "plan", "error"} for g in m["definitions"])
    v0, v1, v2 = m["definitions"]
    assert v0["reason"] == INITIAL_REASON and v0["error"] is None
    assert "board" not in v0["plan"]["instances"] and v0["plan"]["instances"]["codec"] == "meta"
    assert v1["plan"]["instances"]["board"] == "board" and "hello" not in v1["plan"]["instances"]
    assert v2["plan"] == m["plan"] and v2["reason"] == "say hello"
    # every stored plan checks out client-side the way the engine will do it
    cat = mind.catalog
    for g in m["definitions"]:
        typed = {n: cat.get(f) if f in cat else KERNEL_FUNCTOR for n, f in g["plan"]["instances"].items()}
        binds = {tuple(k.split(".", 1)): v for k, v in g["plan"]["binds"].items()}
        assert check_plan(typed, binds)["ok"]
    # a version whose functor is gone (the package unloaded) is reported, not fatal: the report shows the stage
    # the mind would fall back to ([G-4]) and stores nothing (read-only)
    monkeypatch.setenv("MINDFORM_MODULES", str(tmp_path / "none"))
    data = plan_minds([home])
    m = data["minds"]["testmind"]
    assert m["definition"]["version"] == 1 and "board" in m["plan"]["instances"]  # v2 no longer evaluates
    assert mind.designer.store.versions() == [1, 2]  # nothing stored by the report
    bad = next(g for g in m["definitions"] if g["version"] == 2)
    assert bad["plan"] is None and "hello" in bad["error"] and bad["reason"] == "say hello"
    assert next(g for g in m["definitions"] if g["version"] == 1)["error"] is None
    text = render_text(data)
    assert "design history: v0, v1, v2 (DefinitionError" in text and "packages" not in text


@pytest.mark.spec("S-14")
def test_plan_minds_reports_a_mind_that_does_not_build_in_its_place(home, tmp_path, capsys, monkeypatch):
    """Review R1: a mind whose configuration names an unknown functor is `{"error": ...}` in the report, the other
    minds are reported, and `mindform modules` exits 0 with the error in the output."""
    from mindform.ontology import birth

    _configure(home, enabled=[*ENABLED, "nonesuch"])
    other = birth(
        "other", prefab="testmind", owner="Tester", root=home.path.parent, prefab_root=ROOT / "testdata" / "prefab"
    )
    data = plan_minds([home, other], xirang=xirang_standin())
    assert set(data["minds"]) == {"testmind", "other"} and set(data["minds"]["other"]) == MIND_KEYS
    assert (
        set(data["minds"]["testmind"]) == {"error"}
        and "unknown functor" in data["minds"]["testmind"]["error"]
        and "nonesuch" in data["minds"]["testmind"]["error"]
    )
    assert data["services"] == ["xirang"]  # from the mind that built
    assert "mind: testmind  error: DefinitionError" in render_text(data)
    assert main(["modules", "testmind", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "unknown functor" in out["minds"]["testmind"]["error"] and "nonesuch" in out["minds"]["testmind"]["error"]
    assert main(["modules", "testmind"]) == 0
    assert "error: DefinitionError" in capsys.readouterr().out


def test_report_house_isolates_a_failing_mind(home):
    _configure(home)
    mind = build_mind(home)

    class Broken:
        name = "broken"

        @property
        def catalog(self):
            raise RuntimeError("no plan")

    data = report_house(mind.catalog, {"testmind": mind, "broken": Broken()})
    assert data["minds"]["broken"] == {"error": "RuntimeError: no plan"}
    assert set(data["minds"]["testmind"]) == MIND_KEYS
    assert "error: RuntimeError" in render_text(data)


async def test_modules_open_serves_the_page_behind_a_token(home, monkeypatch):
    _configure(home)
    data = plan_minds([home])
    async with TestClient(TestServer(modules_app(data, "secret-token"))) as c:
        assert (await c.get("/modules.json")).status == 403
        assert (await c.get("/modules.json", params={"token": "wrong"})).status == 403
        r = await c.get("/modules.json", params={"token": "secret-token"})
        assert r.status == 200 and (await r.json())["schema"] == 2 and "mindform_modules" in r.cookies
        assert (await c.get("/modules.json")).status == 200  # the cookie
        page = await c.get("/modules", params={"token": "secret-token"})
        text = await page.text()
        assert page.status == 200 and "<html" in text.lower() and "The module tool is not built" not in text
        assert not re.search(r'<(script|link)\b[^>]*\b(src|href)="', text)  # a single file: no external requests
        bad = await c.get("/", headers={"Origin": "https://evil.example"}, params={"token": "secret-token"})
        assert bad.status == 403
        # review B6: the Origin is the whole origin, not a suffix of the host
        here = f"http://{c.host}:{c.port}"
        assert (await c.get("/", headers={"Origin": here}, params={"token": "secret-token"})).status == 200
        for origin in (f"http://evil{c.host}:{c.port}", f"https://{c.host}:{c.port}", f"http://{c.host}:{c.port}/x"):
            assert (await c.get("/", headers={"Origin": origin}, params={"token": "secret-token"})).status == 403, (
                origin
            )
    # review C7: without the build, a note on how to build it (not the unbuilt Vite entry)
    monkeypatch.setattr("mindform.report.REPO_ROOT", home.path)
    assert modules_page() is None
    async with TestClient(TestServer(modules_app(data, "secret-token"))) as c:
        page = await c.get("/modules", params={"token": "secret-token"})
        text = await page.text()
        assert page.status == 200 and "The module tool is not built" in text and "npm run build:modules" in text
        assert "modules.json" in text


# ---- the golden set (design M11 §1.2) ----------------------------------------------------------------------
@pytest.mark.spec("S-14")
def test_golden_set_on_disk_is_the_generated_one():
    """`testdata/modules_golden.json` is generated from Python; regenerate deliberately with
    MINDFORM_UPDATE_GOLDEN=1 (the TypeScript engine's tests read the same file)."""
    generated = golden_json()
    if os.environ.get("MINDFORM_UPDATE_GOLDEN") == "1":
        GOLDEN.write_text(generated, encoding="utf-8")
    assert GOLDEN.read_text(encoding="utf-8") == generated, "regenerate: MINDFORM_UPDATE_GOLDEN=1 uv run pytest"
    assert generated == golden_json()  # deterministic


@pytest.mark.spec("S-14")
def test_golden_set_covers_every_error_kind_and_the_binding_forms():
    cases = {c["name"]: c for c in golden_cases()}
    assert len(cases) == len(golden_cases())  # unique names
    kinds = {c["expected"]["error_kind"] for c in cases.values() if not c["expected"]["ok"]}
    assert kinds == set(ERROR_KINDS) == {"name", "reserved", "missing", "ambiguous", "version", "bind", "cycle"}
    for c in cases.values():
        assert set(c) == {"name", "catalog", "plan", "expected"} and set(c["plan"]) == {"instances", "binds"}
        assert {f["id"] for f in c["catalog"]} == set(c["plan"]["instances"].values())
        e = c["expected"]
        assert set(e) == ({"ok", "order", "bindings"} if e["ok"] else {"ok", "error_kind", "message"})
    many = cases["many_sorted_by_name"]["expected"]["bindings"]
    assert many["harness.env"] == ["alpha", "mid", "zeta"] and many["router.llm"] == ["llm"]
    assert cases["many_empty"]["expected"]["bindings"]["harness.env"] == []
    assert cases["optional_absent"]["expected"]["bindings"]["maybe_social.identity"] is None
    assert cases["explicit_bind_disambiguates"]["expected"]["bindings"]["social.identity"] == "id_b"
    assert cases["explicit_bind_disambiguates"]["plan"]["binds"] == {"social.identity": "id_b"}
    assert cases["kernel_interfaces"]["expected"]["bindings"]["design.mind"] == "kernel"
    assert cases["simple_dependency"]["expected"]["order"] == ["identity", "social"]
    assert cases["version_mismatch_ignored_when_another_fits"]["expected"]["ok"]
    assert cases["reserved_names_for_their_kinds"]["expected"]["ok"]
    assert cases["first_error_is_the_bind"]["expected"]["error_kind"] == "bind"
    assert cases["first_error_by_instance_name"]["expected"]["message"].startswith("module 'social'")
    assert cases["self_provider_is_not_a_candidate"]["expected"]["error_kind"] == "missing"
    assert cases["wrong_version_in_many"]["expected"]["error_kind"] == "version"
    # the expected results are what the reference implementation says, functor for functor
    social = next(f for f in cases["simple_dependency"]["catalog"] if f["id"] == "social")
    assert social["requires"] == [{"name": "identity", "version": 1, "optional": False, "many": False}]
