"""M7 legacy names (design M7 §10, §20): the M6 environment `world` is `xirang`. Old mind.toml files and stored
genomes are migrated when they are read, so they plan exactly as new ones, a running mind replans them as a no-op
and hot-plug does not churn."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Callable
from typing import Any

import pytest
import tomli_w

from mindform.assembly import BUILTINS, build_mind
from mindform.catalog import Catalog, binds_of, functor_of, instances_of
from mindform.config import MindConfig, migrate
from mindform.env.xirang import XirangEnv
from mindform.genome import Genome, GenomeStore
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.xirang.deps import XirangDeps
from tests.xirang.fixtures import HOUSE, xirang_world

LEGACY = ["time", "user", "self", "identity", "world", "design"]


def edit_config(home, fn: Callable[[dict[str, Any]], None]) -> None:
    """Edit mind.toml in place with a visibly later mtime (a change within one mtime tick still counts)."""
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    fn(data)
    before = home.config_path.stat().st_mtime
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    os.utime(home.config_path, (before + 5, before + 5))


def legacy(data: dict[str, Any]) -> None:
    data["envs"] = {"enabled": LEGACY, "available": ["world", "computer"]}
    data["world"] = {"aliases": ["测试", "Testy"]}


class SpyCatalog(Catalog):
    def __init__(self, base: Catalog) -> None:
        super().__init__(base.get(i) for i in base.ids())
        self.applied: list[str] = []

    def apply(self, id, args):
        self.applied.append(args.name)
        return super().apply(id, args)


def make(home, journal, ledger, **kw: Any):
    be = FakeBackend(lambda req: FakeReply(text="(rest)"))
    return build_mind(home, backends={"interactive": be, "background": be}, heartbeat_seconds=0, journal=journal,
                      ledger=ledger, **kw)  # fmt: skip


def test_mind_toml_names_are_migrated_when_loaded():
    raw = {
        "name": "t",
        "envs": {
            "enabled": ["time", "world", "xirang"],  # both: one instance
            "available": ["world"],
            "instances": {"world": {"functor": "world", "zone": "desk"}, "body2": {"functor": "world"}},
            "bind": {"world": {"identity": "identity"}, "social_b": {"identity": "world"}},
        },
        "world": {"aliases": ["a"], "zone": "sofa"},
        "xirang": {"zone": "desk"},  # the new section wins over the old one
    }
    config = MindConfig(raw)
    assert config.envs == ["time", "xirang"] and config.get("envs.available") == ["xirang"]
    assert config.get("envs.instances") == {"xirang": {"functor": "xirang", "zone": "desk"},
                                            "body2": {"functor": "xirang"}}  # fmt: skip
    assert instances_of(config, ["xirang", "body2"]) == {"xirang": "xirang", "body2": "xirang"}
    assert binds_of(config) == {("xirang", "identity"): "identity", ("social_b", "identity"): "xirang"}
    assert config.get("xirang") == {"aliases": ["a"], "zone": "desk"}
    assert raw["envs"]["enabled"] == ["time", "world", "xirang"]  # the given table is not modified
    assert "xirang" not in raw["envs"]["instances"]
    assert migrate({"name": "t"}) == {"name": "t"}


def test_an_instance_of_another_functor_keeps_a_legacy_name():
    config = MindConfig({"name": "t", "envs": {"enabled": ["world"], "instances": {"world": {"functor": "social"}},
                                               "bind": {"world": {"identity": "identity"}}}})  # fmt: skip
    assert config.envs == ["world"] and instances_of(config, ["world"]) == {"world": "social"}
    assert binds_of(config) == {("world", "identity"): "identity"}


def test_malformed_tables_are_left_for_their_readers():
    config = MindConfig({"name": "t", "envs": {"instances": {"world": "social"}, "bind": {"design": "kernel"}}})
    with pytest.raises(ValueError, match="expected a table with a 'functor' key"):
        functor_of(config, "xirang")
    with pytest.raises(ValueError, match=r"\[envs.bind\] design"):
        binds_of(config)
    assert MindConfig({"name": "t", "envs": {"enabled": "world"}}).get("envs.enabled") == "world"
    odd = MindConfig({"name": "t", "envs": {"enabled": [["world"], "world"], "bind": {"social": {"identity": ["x"]}}}})
    assert odd.get("envs.enabled") == [["world"], "xirang"]  # (unhashable entries are not a TypeError here)
    with pytest.raises(ValueError, match=r"\[envs.bind\] social.identity"):
        binds_of(odd)
    assert MindConfig({"name": "t", "world": "studio", "xirang": 3}).get("xirang") == 3


def test_stored_genomes_are_migrated_when_read(tmp_path):
    text = 'version = 2\ncodec = "native"\nreason = "r"\n[envs]\nadded = ["world"]\nremoved = []\n[tunables]\n'
    text += '"world.x" = 1\n"time.heartbeat" = 2\n'
    g = Genome.from_toml(text)
    assert g.envs_added == ("xirang",) and g.tunables == {"xirang.x": 1, "time.heartbeat": 2}
    assert Genome.from_toml(g.to_toml()) == g
    assert Genome(envs_removed=("world", "xirang")).envs_removed == ("xirang",)
    assert g.effective_envs(["time"], ["xirang"]) == ["time", "xirang"]
    store = GenomeStore(tmp_path)
    store.dir.mkdir(parents=True)
    (store.dir / "v1.toml").write_text(text, encoding="utf-8")
    (store.dir / "current").write_text("1", encoding="utf-8")
    assert store.current().envs_added == ("xirang",)


@pytest.mark.spec("X-43")
async def test_a_legacy_config_replans_as_a_no_op_without_a_deployment(home, journal, ledger):
    edit_config(home, legacy)
    mind = make(home, journal, ledger)
    assert mind.plan()["xirang"] == "xirang" and "world" not in mind.plan()
    assert mind.composition.get("xirang") is None  # no deployment in this run: left out, the mind runs
    await mind.start()
    try:
        spy = SpyCatalog(mind.catalog)
        mind.catalog = spy
        assert await mind.replan() == [] and spy.applied == []
    finally:
        await mind.stop()
    without = make(home, journal, ledger, without=["world"])  # the operator's exclusion by the old name
    assert "xirang" not in without.plan()


@pytest.mark.spec("E-9")
@pytest.mark.spec("S-7")
async def test_a_legacy_config_and_genome_do_not_churn_a_running_body(home, journal, ledger, tmp_path):
    edit_config(home, legacy)
    store = GenomeStore(home.ontology.root)  # a design stored before M7
    store.dir.mkdir(parents=True, exist_ok=True)
    (store.dir / "v1.toml").write_text('version = 1\nreason = "old"\n[envs]\nadded = ["world"]\nremoved = []\n')
    (store.dir / "current").write_text("1")
    async with xirang_world(tmp_path / "xirang") as w:
        deps = XirangDeps(w.node.url, w.world, w.owner.key, "Tester", host=w.server)
        mind = make(home, journal, ledger, clock=w.clock, xirang=deps)
        body = mind.composition.get("xirang")
        assert isinstance(body, XirangEnv) and body.aliases == ("测试", "Testy")
        await mind.start()
        try:
            assert body.online and body.plot == HOUSE
            members = {m.name: m for m in mind.composition.modules}
            spy = SpyCatalog(mind.catalog)
            mind.catalog = spy
            assert await mind.replan() == []
            edit_config(home, lambda d: None)  # the operator saves the old file again
            assert await mind.replan() == [] and spy.applied == []
            assert {m.name: m for m in mind.composition.modules} == members and body.online
        finally:
            await mind.stop()
        assert not body.online


def test_the_catalog_has_no_world_functor():
    assert "world" not in BUILTINS and "xirang" in BUILTINS.ids("env")
