"""M8: the built-in functor catalog, the assembly's instance table and the genome's static composition check."""

import tomllib

import pytest
import tomli_w

from mindform.assembly import (
    BUILTINS,
    KNOWN_ENVS,
    AssemblyEnvFactory,
    binds_of,
    build_envs,
    functor_of,
    instances_of,
)
from mindform.config import MindConfig
from mindform.env.base import ENV
from mindform.env.compose import CompositionError
from mindform.env.identity import IDENTITY
from mindform.env.social import SocialEnv
from mindform.genome import Genome, GenomeError
from mindform.module import Requirement


def _config(home, **envs) -> MindConfig:
    data = tomllib.loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = envs
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    return MindConfig.load(home.config_path)


def test_builtin_catalog_lists_every_environment_with_its_type():
    assert set(BUILTINS.ids("env")) == KNOWN_ENVS and KNOWN_ENVS < set(BUILTINS.ids())
    assert "design" in KNOWN_ENVS and "social" in KNOWN_ENVS
    kernel_members = {"organizer", "native", "meta", "fake", "anthropic", "deepseek", "router", "harness"}
    assert set(BUILTINS.ids()) - KNOWN_ENVS == kernel_members
    assert BUILTINS.ids("codec") == ["meta", "native"] and BUILTINS.ids("llm") == ["anthropic", "deepseek", "fake"]
    assert BUILTINS.get("social").type() == ((Requirement("identity", 1),), (ENV,))
    assert BUILTINS.get("identity").type() == ((), (ENV, IDENTITY))
    assert BUILTINS.get("time").config == ("heartbeat_seconds", "heartbeat_min", "active_every")
    for fid in BUILTINS.ids("env"):
        assert BUILTINS.get(fid).kind == "env" and ENV in BUILTINS.get(fid).cls.provides
    for fid in kernel_members:
        assert BUILTINS.get(fid).kind != "env" and ENV not in BUILTINS.get(fid).cls.provides


def test_instance_table_and_binds_from_config(home):
    config = _config(
        home,
        enabled=["time", "user", "self", "identity", "social", "social_b"],
        instances={"social_b": {"functor": "social", "relay": "ws://127.0.0.1:1/relay", "allow_unverified": True}},
        bind={"social_b": {"identity": "identity"}},
    )
    assert functor_of(config, "social_b") == ("social", {"relay": "ws://127.0.0.1:1/relay", "allow_unverified": True})
    assert functor_of(config, "social") == ("social", {})
    assert instances_of(config, config.envs)["social_b"] == "social"
    assert binds_of(config) == {("social_b", "identity"): "identity"}
    factory = AssemblyEnvFactory(home, config)
    assert "social_b" in factory.names and "time" in factory.names
    a = factory.args("social_b")
    assert a.functor == "social" and a.get("relay") == "ws://127.0.0.1:1/relay" and a.get("contacts") is None
    with pytest.raises(ValueError, match="not available"):
        factory("nonsense")


def test_functors_are_generative_and_identity_is_an_ordinary_member(home):
    config = _config(
        home,
        enabled=["time", "user", "self", "identity", "social", "social_b"],
        instances={"social_b": {"functor": "social", "relay": "ws://127.0.0.1:1/relay"}},
        bind={"social_b": {"identity": "identity"}},
    )
    factory = AssemblyEnvFactory(home, config)
    assert factory("identity") is not factory("identity")  # no singleton
    comp = build_envs(home, config, factory=factory)
    names = [m.name for m in comp.modules]
    assert names.index("identity") < names.index("social") < names.index("social_b")
    social, social_b, ident = comp.get("social"), comp.get("social_b"), comp.get("identity")
    assert isinstance(social_b, SocialEnv) and social_b.name == "social_b"
    assert social.identity is ident and social_b.identity is ident  # shared by reference
    assert social.codec.name == "sealed" and social_b.codec.name == "sealed"
    assert social_b.relay_url == "ws://127.0.0.1:1/relay" and social_b.relay_url != social.relay_url
    assert "social_b.send" in comp.actions() and "social_b.message" in comp.streams()
    assert social.name == "social"  # the first instance of the same functor keeps its default name


def test_social_without_identity_does_not_compose(home):
    config = _config(home, enabled=["time", "user", "self", "social"])
    with pytest.raises(CompositionError, match="identity"):
        build_envs(home, config)


def test_genome_static_check_refuses_social_without_identity():
    enabled, available = ["time", "user", "self", "design"], ["social", "identity", "board"]
    with pytest.raises(GenomeError, match="requires identity"):
        Genome(envs_added=("social",)).checked(enabled, available, {}, catalog=BUILTINS)
    ok = Genome(envs_added=("identity", "social", "board")).checked(enabled, available, {}, catalog=BUILTINS)
    assert ok.envs_added == ("identity", "social", "board")
    # without a catalog nothing changes (the M6 behaviour)
    Genome(envs_added=("social",)).checked(enabled, available, {})
    # renamed instances and explicit binds take part; unknown names (extra modules) are left out
    plan = {"social_b": "social"}
    with pytest.raises(GenomeError, match="requires identity"):
        Genome().checked([*enabled, "social_b", "extra"], [], {}, catalog=BUILTINS, instances=plan)
    Genome().checked(
        [*enabled, "identity", "social_b"], [], {}, catalog=BUILTINS, instances=plan,
        binds={("social_b", "identity"): "identity"},
    )  # fmt: skip
    with pytest.raises(GenomeError, match="not in the composition"):
        Genome().checked(
            [*enabled, "identity", "social_b"], [], {}, catalog=BUILTINS, instances=plan,
            binds={("social_b", "identity"): "identity_b"},
        )  # fmt: skip


def test_the_offline_profile_answers_the_terminal_and_the_owners_window():
    """`--profile test` (the fake backend) echoes the owner: typed in the terminal (answered there) or said in the
    owner's window (answered in the plot); other minds' speech is not echoed (two fake minds would never stop)."""
    from types import SimpleNamespace

    from mindform.assembly import _echo_policy

    def reply(*lines: str):
        seg = SimpleNamespace(content="\n".join(lines))
        return _echo_policy(SimpleNamespace(first_step=True, latest=lambda key: seg))

    terminal = "[10:00:00] user.message from Yingte (owner): «你好»"
    window = "[10:00:01] xirang.speech from Yingte (owner): «天野，你好呀»"
    voice = "[10:00:02] voice.utterance from Yingte (owner): «听得到吗»"
    yui = "[10:00:03] xirang.speech from 白石结衣 (known): «Sora, look»"
    assert reply(terminal).calls == [("user__say", {"text": "(fake backend) 我听到了：你好"})]
    assert reply(terminal, window).calls == [("xirang__say", {"text": "(fake backend) 我听到了：天野，你好呀"})]
    assert reply(voice).calls == [("xirang__say", {"text": "(fake backend) 我听到了：听得到吗"})]
    assert reply(yui).calls == [] and reply(window, yui).calls[0][0] == "xirang__say"
