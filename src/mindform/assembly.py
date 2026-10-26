"""Builds a runnable Mind from its home directory and operator config."""

from __future__ import annotations

import logging

from mindform.clock import Clock
from mindform.config import MindConfig
from mindform.env.base import Env
from mindform.env.board import BoardEnv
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
from mindform.genome import KERNEL, Genome, GenomeError, GenomeStore
from mindform.identity import DEFAULT_POLICY, Signer, directory_from_minds, ensure_identity
from mindform.journal import Journal
from mindform.llm.base import LLMBackend
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.mind import EnvFactory, Mind, Router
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
    """Offline stand-in: echo the owner's last message once per activation (also in a continued session)."""
    if not req.first_step:
        return FakeReply()
    seg = req.latest("perceptions")
    text = seg.content if seg else ""
    last = [line for line in text.splitlines() if "user.message" in line]
    if last:
        msg = last[-1].split("«", 1)[-1].rsplit("»", 1)[0]
        return FakeReply(calls=[("user__say", {"text": f"(fake backend) 我听到了：{msg}"})])
    return FakeReply()


log = logging.getLogger("mindform.assembly")

DEFAULT_RELAY = "ws://127.0.0.1:8771/relay"

KNOWN_ENVS = frozenset(
    {"time", "user", "self", "identity", "social", "computer", "world", "voice", "glance", "watch", "board",
     "library", "claude_code", "design"}
)  # fmt: skip


class AssemblyEnvFactory(EnvFactory):
    """Builds a mind's environment modules by name, at birth of the composition and when hot-plugging."""

    names = KNOWN_ENVS

    def __init__(
        self,
        home: MindHome,
        config: MindConfig,
        *,
        frontends: list[Frontend] | None = None,
        heartbeat_seconds: float | None = None,
        relay_url: str | None = None,
        world: World | None = None,
    ) -> None:
        self.home = home
        self.config = config
        self.frontends = frontends or []
        self.heartbeat_seconds = heartbeat_seconds
        self.relay_url = relay_url
        self.world = world
        self.mind: Mind | None = None  # set once the mind exists (the design environment acts on it)
        self._identity: IdentityEnv | None = None

    def identity(self) -> IdentityEnv:
        if self._identity is None:
            home, config = self.home, self.config
            ensure_identity(home.keystore_dir, home.ontology.root / "self" / "identity.toml")
            policy = config.get("identity.policy", DEFAULT_POLICY)
            self._identity = IdentityEnv(
                Signer.load(home.keystore_dir, policy), config.name, directory_from_minds(home.path.parent)
            )
        return self._identity

    def __call__(self, name: str) -> Env | None:
        home, config, world = self.home, self.config, self.world
        if name == "time":
            hb = self.heartbeat_seconds
            hb = hb if hb is not None else float(config.get("time.heartbeat_seconds", 600))
            return TimeEnv(
                heartbeat_seconds=hb,
                heartbeat_min=float(config.get("time.heartbeat_min", 300)),
                active_every=int(config.get("time.active_every", 3)),
            )
        if name == "user":
            return UserEnv(config.owner, config.display_name, self.frontends, config.get("owner_language", "Chinese"))
        if name == "self":
            return SelfEnv(home.ontology)
        if name in ("world", "voice", "glance", "watch"):
            if world is None:  # the shared studio only exists under `mindform up`; run without it otherwise
                log.info("%s: no shared world in this run; the %s environment is left out", config.name, name)
                return None
            if name == "world":
                aliases = tuple(config.get("world.aliases", []))
                return WorldEnv(world, config.name, config.display_name, aliases, config.get("voice", {}))
            cls = {"voice": VoiceEnv, "glance": GlanceEnv, "watch": WatchEnv}[name]
            return cls(world, config.name)
        if name == "computer":
            return ComputerEnv(
                config.name,
                home.path / "sandbox" / "workspace",
                network=bool(config.get("computer.network", False)),
                memory=str(config.get("computer.memory", "512m")),
                cpus=str(config.get("computer.cpus", "1")),
            )
        if name == "identity":
            return self.identity()
        if name == "social":
            return SocialEnv(
                config.name,
                self.relay_url or config.get("social.relay", DEFAULT_RELAY),
                contacts_from_config(config.get("social.contacts")),
                identity=self.identity() if "identity" in config.envs else None,
                allow_unverified=bool(config.get("social.allow_unverified", False)),
            )
        if name == "board":
            return BoardEnv(home.path.parent.parent / "shared" / "board.json", config.name, config.display_name)
        if name == "library":
            from mindform.env.library import LibraryEnv

            return LibraryEnv()
        if name == "claude_code":
            import shutil

            from mindform.env.claude_code import ClaudeCodeEnv

            binary = str(config.get("claude_code.binary", "claude"))
            if shutil.which(binary) is None:
                log.info("%s: the claude command is not installed; claude_code is left out", config.name)
                return None
            return ClaudeCodeEnv(
                home.path / "claude_code",
                config.display_name,
                binary=binary,
                model=str(config.get("claude_code.model", "sonnet")),
                per_hour=int(config.get("claude_code.per_hour", 6)),
                timeout_s=float(config.get("claude_code.timeout_s", 900)),
                max_turns=int(config.get("claude_code.max_turns", 40)),
                web=bool(config.get("claude_code.web", True)),
            )
        if name == "design":
            from mindform.env.design import DesignEnv

            return DesignEnv(lambda: self.mind)
        if name in KERNEL:  # the mind adds its kernel modules itself, whatever the config lists
            return None
        raise ValueError(f"environment {name!r} is not available in this build")


def build_envs(
    home: MindHome,
    config: MindConfig,
    *,
    frontends: list[Frontend] | None = None,
    heartbeat_seconds: float | None = None,
    extra: list[Env] | None = None,
    relay_url: str | None = None,
    world: World | None = None,
    factory: AssemblyEnvFactory | None = None,
    names: list[str] | None = None,
) -> Composite:
    factory = factory or AssemblyEnvFactory(
        home, config, frontends=frontends, heartbeat_seconds=heartbeat_seconds, relay_url=relay_url, world=world
    )
    modules = [m for name in (names if names is not None else config.envs) if (m := factory(name)) is not None]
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
    factory = AssemblyEnvFactory(
        home, config, frontends=frontends, heartbeat_seconds=heartbeat_seconds, relay_url=relay_url, world=world
    )
    try:
        genome = GenomeStore(home.ontology.root).current()
    except (GenomeError, ValueError):
        genome = Genome()  # the mind reports it; the operator's design applies
    available = [e for e in config.get("envs.available", []) if e not in (without or [])]
    env = build_envs(
        home, config, extra=extra_envs, factory=factory, names=genome.effective_envs(config.envs, available)
    )
    if backends is None:
        cache: dict[str, LLMBackend] = {}
        backends = {}
        for route in ("interactive", "background"):
            spec = config.route_backend(route, profile)
            backends[route] = cache.setdefault(spec, make_backend(spec))
    mind = Mind(
        home,
        config,
        env,
        Router(backends),
        clock=clock or Clock(config.timezone),
        journal=journal,
        ledger=ledger,
        env_factory=factory,
        without=without,
    )
    factory.mind = mind
    return mind
