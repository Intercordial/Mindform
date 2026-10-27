"""R2: the design space of one mind — a definition's plan as the member table the mind builds."""

import tomllib

import tomli_w

from mindform.assembly import BUILTINS, build_mind
from mindform.definition.runtime import DesignSpace
from mindform.definition.store import INITIAL
from mindform.kernel import KERNEL_INTERFACES, Kernel


def space(mind) -> DesignSpace:
    kernel = [(i.name, i.version) for i in Kernel.provides]
    return DesignSpace(
        BUILTINS,
        mind.config,
        lambda name, functor, overrides: mind._args(name, functor, overrides, mind.config),
        kernel,
        profile=mind.profile,
    )


def test_the_initial_definition_composes_exactly_the_operators_m8_plan(home):
    mind = build_mind(home, profile="test", heartbeat_seconds=0)
    s = space(mind)
    checked = s.check(INITIAL, strict=True)
    table, binds = s.table(checked.run)
    m8 = {n: (a.functor, a.overrides) for n, a in mind._plan().items()}
    assert table == m8
    assert binds == {}
    assert KERNEL_INTERFACES  # the kernel's interfaces are known to the types


def test_the_prefab_and_an_instance_table_compose_as_in_m8(tmp_path):
    from mindform.ontology import birth

    h = birth("sora", owner="Tester", root=tmp_path / "minds")
    data = tomllib.loads(h.config_path.read_text(encoding="utf-8"))
    data["envs"]["enabled"] = ["social_b", *data["envs"]["enabled"]]
    data["envs"]["instances"] = {"social_b": {"functor": "social", "relay": "ws://127.0.0.1:1/relay"}}
    data["envs"]["bind"] = {"social_b": {"identity": "identity"}}
    h.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    for profile in ("test", "demo"):
        mind = build_mind(h, profile=profile, heartbeat_seconds=0)
        s = space(mind)
        table, binds = s.table(s.check(INITIAL, strict=True).run)
        assert table == {n: (a.functor, a.overrides) for n, a in mind._plan().items()}, profile
        assert binds == {("social_b", "identity"): "identity"} == mind.binds
