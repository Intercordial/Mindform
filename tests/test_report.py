"""M8 [S-8]: the composition report — `mindform modules`, the house's /modules.json and the page's fixture."""

import json
import tomllib
from pathlib import Path

import aiohttp
import pytest
import tomli_w

from mindform.assembly import BUILTINS, build_mind
from mindform.cli import main
from mindform.config import MindConfig
from mindform.definition.store import INITIAL, INITIAL_REASON
from mindform.env.base import Env
from mindform.kernel import KERNEL_FUNCTOR
from mindform.module import Interface, Module, Requirement
from mindform.report import functor_id, plan_mind, render_text, report_mind, to_json, xirang_standin

ROOT = Path(__file__).resolve().parents[1]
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
    assert set(data["composition"]["order"]) == {*ENABLED, *KERNEL} and first == to_json(data)  # sorted, indented
    assert main(["modules", "testmind", "--no-world"]) == 0
    text = capsys.readouterr().out
    assert "social_b" in text and "requires -> bound to" in text and "services: none" in text
    assert main(["modules", "nobody"]) == 1


async def test_house_serves_the_live_report(home, journal, ledger):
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
            assert list(data) == ["minds"] and list(data["minds"]) == ["testmind"]
            mind = data["minds"]["testmind"]
            assert mind == report_mind(house.minds["testmind"])
            assert set(mind["composition"]["order"]) == {*ENABLED, *KERNEL}
            assert "xirang" in mind["composition"]["services"] and "relay" in mind["composition"]["services"]
            assert (await s.get(base + "/modules.json", headers={"Origin": "https://evil.example"})).status == 403
            page = await s.get(base + "/modules")
            assert page.status == 200 and "<svg" in await page.text()
    finally:
        await house.stop()


def test_the_sample_fixture_matches_the_prefab():
    """testdata/modules_sample.json is `mindform modules sora --json --profile test` of a fresh sora; the page's
    file picker and the published artifact read it."""
    sample = json.loads((ROOT / "testdata" / "modules_sample.json").read_text(encoding="utf-8"))
    assert sample["mind"] == "sora" and set(sample) == {"catalog", "composition", "definition", "mind"}
    assert sample["definition"]["version"] == 0 and sample["definition"]["source"] == INITIAL
    assert [f["id"] for f in sample["catalog"]] == sorted([*BUILTINS.ids(), "kernel"])
    prefab = tomllib.loads((ROOT / "prefab" / "sora" / "mind.extra.toml").read_text(encoding="utf-8"))
    comp = sample["composition"]
    assert set(comp["order"]) | set(comp["absent"]) == {*prefab["envs"]["enabled"], *KERNEL}  # claude_code: absent?
    assert all(isinstance(i["actions"], list) for i in comp["instances"] if i["kind"] == "env")
    env_functors = {i["functor"] for i in comp["instances"] if i["kind"] == "env"}
    assert all(issubclass(BUILTINS.get(f).cls, Env) for f in env_functors)
    assert next(i for i in comp["instances"] if i["name"] == "llm")["functor"] == "fake"
