"""Builds a runnable Mind from its home directory and operator config."""

from __future__ import annotations

import logging
from collections.abc import Callable

from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.base import Env
from mindform.env.compose import Composite
from mindform.env.computer import ComputerEnv
from mindform.env.identity import IdentityEnv
from mindform.env.self import SelfEnv
from mindform.env.social import SocialEnv, contacts_from_config
from mindform.env.time import TimeEnv
from mindform.env.user import Frontend, UserEnv
from mindform.env.vision import GlanceEnv, WatchEnv
from mindform.env.voice import VoiceEnv
from mindform.env.world import WorldEnv
from mindform.identity import Signer, directory_from_minds, ensure_identity
from mindform.journal import Journal
from mindform.llm.base import LLMBackend
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.mind import Mind, Router
from mindform.ontology import MindHome
from mindform.world import World


def make_backend(spec: str) -> LLMBackend:
    """ "fake" | "deepseek:<model>" | "anthropic:<model>"."""
    kind, _, model = spec.partition(":")
    if kind == "fake":
        return FakeBackend(_echo_policy)
    if kind == "deepseek":
        from mindform.llm.deepseek import DeepSeekBackend

        return DeepSeekBackend(model or "deepseek-flash")
    if kind == "anthropic":
        from mindform.llm.anthropic import AnthropicBackend

        return AnthropicBackend(model or "claude-sonnet-5-5")
    raise ValueError(f"unknown backend spec {spec!r}")


def _echo_policy(req) -> FakeReply:
    """Offline stand-in: echo the owner's last message once per wake."""
    if req.turns:
        return FakeReply()
    text = req.segments[-1].content if req.segments else ""
    last = [line for line in text.splitlines() if "user.message" in line]
    if last:
        msg = last[-1].split("«", 1)[-1].rsplit("»", 1)[0]
        return FakeReply(calls=[("user__say", {"text": f"(fake backend) 我听到了：{msg}"})])
    return FakeReply()


log = logging.getLogger("mindform.assembly")

EnvFactory = Callable[[MindHome, MindConfig], Env]
DEFAULT_RELAY = "ws://127.0.0.1:8771/relay"


def build_envs(
    home: MindHome,
    config: MindConfig,
    *,
    frontends: list[Frontend] | None = None,
    heartbeat_seconds: float | None = None,
    extra: list[Env] | None = None,
    relay_url: str | None = None,
    world: World | None = None,
) -> Composite:
    modules: list[Env] = []
    identity: IdentityEnv | None = None
    if "identity" in config.envs:
        ensure_identity(home.keystore_dir, home.ontology.root / "self" / "identity.toml")
        policy = config.get("identity.policy", {"social": "auto", "relay": "auto", "*": "ask"})
        identity = IdentityEnv(
            Signer.load(home.keystore_dir, policy), config.name, directory_from_minds(home.path.parent)
        )
    for name in config.envs:
        if name == "time":
            hb = (
                heartbeat_seconds if heartbeat_seconds is not None else float(config.get("time.heartbeat_seconds", 600))
            )
            modules.append(TimeEnv(heartbeat_seconds=hb))
        elif name == "user":
            modules.append(
                UserEnv(config.owner, config.display_name, frontends or [], config.get("owner_language", "Chinese"))
            )
        elif name == "self":
            modules.append(SelfEnv(home.ontology))
        elif name == "world":
            if world is None:  # the shared studio only exists under `mindform up`; run without it otherwise
                log.info("%s: no shared world in this run; the world environment is left out", config.name)
                continue
            aliases = tuple(config.get("world.aliases", []))
            modules.append(WorldEnv(world, config.name, config.display_name, aliases, config.get("voice", {})))
        elif name in ("voice", "glance", "watch"):
            if world is None:
                log.info("%s: no shared world in this run; the %s environment is left out", config.name, name)
                continue
            cls = {"voice": VoiceEnv, "glance": GlanceEnv, "watch": WatchEnv}[name]
            modules.append(cls(world, config.name))
        elif name == "computer":
            modules.append(
                ComputerEnv(
                    config.name,
                    home.path / "sandbox" / "workspace",
                    network=bool(config.get("computer.network", False)),
                    memory=str(config.get("computer.memory", "512m")),
                    cpus=str(config.get("computer.cpus", "1")),
                )
            )
        elif name == "identity":
            assert identity is not None
            modules.append(identity)
        elif name == "social":
            modules.append(
                SocialEnv(
                    config.name,
                    relay_url or config.get("social.relay", DEFAULT_RELAY),
                    contacts_from_config(config.get("social.contacts")),
                    identity=identity,
                    allow_unverified=bool(config.get("social.allow_unverified", False)),
                )
            )
        else:
            raise ValueError(f"environment {name!r} is not available in this build")
    modules.extend(extra or [])
    return Composite(modules)


def build_mind(
    home: MindHome,
    *,
    profile: str | None = None,
    frontends: list[Frontend] | None = None,
    backends: dict[str, LLMBackend] | None = None,
    clock: Clock | None = None,
    heartbeat_seconds: float | None = None,
    journal: Journal | None = None,
    ledger=None,
    extra_envs: list[Env] | None = None,
    relay_url: str | None = None,
    without: list[str] | None = None,
    world: World | None = None,
) -> Mind:
    config = MindConfig.load(home.config_path)
    if without:
        config.data.setdefault("envs", {})["enabled"] = [e for e in config.envs if e not in without]
    env = build_envs(
        home,
        config,
        frontends=frontends,
        heartbeat_seconds=heartbeat_seconds,
        extra=extra_envs,
        relay_url=relay_url,
        world=world,
    )
    if backends is None:
        cache: dict[str, LLMBackend] = {}
        backends = {}
        for route in ("interactive", "background"):
            spec = config.route_backend(route, profile)
            backends[route] = cache.setdefault(spec, make_backend(spec))
    mind = Mind(
        home, config, env, Router(backends), clock=clock or Clock(config.timezone), journal=journal, ledger=ledger
    )
    if (w := env.get("world")) is not None:
        w.attach(mind.events)  # mirror thinking / computer use into the shared world
    return mind
