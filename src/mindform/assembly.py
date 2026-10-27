"""Builds a runnable Mind from its home directory and operator config.

Every member of a mind but the kernel is a functor in the `BUILTINS` catalog
(one small maker each): the environments, the organizer, the codec (`meta`),
the LLM backends (`fake` / `anthropic` / `deepseek`), the router
and the harness. `mind.toml` names the environment instances (`[envs] enabled
/ available`, instance name = functor id by default), may declare renamed or
repeated instances (`[envs.instances]`) and explicit bindings (`[envs.bind]`),
and its `[llm]` routes yield the backend instances (one per distinct spec) and
the router's route table. The mind itself plans and applies them (`mind.py`).

`catalog()` is what a mind is built from: the builtins plus the module packages
loaded from the house's `var/modules/` and the installed entry points
(`packages.py`); a package that fails to load is reported and left out.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path
from typing import Any

from mindform.catalog import Args, Catalog, Functor, Services, binds_of, functor_of, instances_of
from mindform.clock import Clock
from mindform.codec import MetaCodec
from mindform.config import MindConfig
from mindform.definition.types import ParamSpec
from mindform.env.base import Env
from mindform.env.board import BoardEnv
from mindform.env.claude_code import ClaudeCodeEnv
from mindform.env.compose import Binds, Composite
from mindform.env.computer import ComputerEnv
from mindform.env.design import DesignEnv
from mindform.env.identity import IdentityEnv
from mindform.env.library import LibraryEnv
from mindform.env.presence import PresenceEnv
from mindform.env.self import SelfEnv
from mindform.env.social import SocialEnv, contacts_from_config
from mindform.env.time import TimeEnv
from mindform.env.user import Frontend, UserEnv
from mindform.env.vision import GlanceEnv, WatchEnv
from mindform.env.voice import VoiceEnv
from mindform.env.xirang import XirangEnv
from mindform.genome import env_names
from mindform.harness import Harness
from mindform.identity import DEFAULT_POLICY, Signer, directory_from_minds, ensure_identity
from mindform.journal import Journal
from mindform.llm.anthropic import AnthropicBackend
from mindform.llm.base import LLMBackend
from mindform.llm.deepseek import DeepSeekBackend
from mindform.llm.fake import FakeBackend, FakeReply
from mindform.llm.router import Router
from mindform.mind import Mind, apply_without
from mindform.module import Module
from mindform.ontology import MindHome
from mindform.organizer import Organizer
from mindform.paths import modules_dir
from mindform.perception import Trust
from mindform.xirang import protocol
from mindform.xirang.deps import XirangDeps
from mindform.xirang.geometry import parse_plot

__all__ = [
    "BUILTINS",
    "KNOWN_ENVS",
    "AssemblyEnvFactory",
    "binds_of",
    "build_envs",
    "build_mind",
    "catalog",
    "functor_of",
    "instances_of",
    "make_backend",
]

DEFAULT_ANTHROPIC = "claude-sonnet-5-5"
DEFAULT_DEEPSEEK = "deepseek-flash"


def make_backend(spec: str) -> LLMBackend:
    """ "fake" | "deepseek:<model>" | "anthropic:<model>"."""
    kind, _, model = spec.partition(":")
    if kind == "fake":
        return FakeBackend(_echo_policy)
    if kind == "deepseek":
        return DeepSeekBackend(model or DEFAULT_DEEPSEEK)
    if kind == "anthropic":
        return AnthropicBackend(model or DEFAULT_ANTHROPIC)
    raise ValueError(f"unknown backend spec {spec!r}")


def _echo_policy(req) -> FakeReply:
    """Offline stand-in: echo the owner's last words once per wake: the terminal's (`user.message`, answered there)
    or the owner's window's (owner speech on `xirang.speech` or `voice.utterance`, answered in the plot)."""
    if not req.first_step:
        return FakeReply()
    seg = req.latest("perceptions")
    text = seg.content if seg is not None else ""
    last = [line for line in text.splitlines() if "user.message" in line or _OWNER_SPEECH.search(line)]
    if last:
        msg = last[-1].split("«", 1)[-1].rsplit("»", 1)[0]
        tool = "user__say" if "user.message" in last[-1] else "xirang__say"
        return FakeReply(calls=[(tool, {"text": f"(fake backend) 我听到了：{msg}"})])
    return FakeReply()


# the owner's speech only (another mind's is not echoed: two fake minds would echo each other without end)
_OWNER_SPEECH = re.compile(r"\] (xirang\.speech|voice\.utterance) from .* \(owner\): «")


log = logging.getLogger("mindform.assembly")

DEFAULT_RELAY = "ws://127.0.0.1:8771/relay"


# ---- the environment functors ------------------------------------------------------------------
def _time_params(a: Args) -> dict[str, ParamSpec]:
    """time's tunables (M6), as parameters of its functor: the heartbeat and how often a daytime one is active."""
    hb = a.services.heartbeat_seconds
    hb = hb if hb is not None else float(a.get("heartbeat_seconds", 600))
    if hb <= 0:
        return {}  # heartbeats switched off by the operator: nothing to tune (a definition cannot switch them on)
    low = int(min(float(a.get("heartbeat_min", 300)), hb))
    active = int(a.get("active_every", 3))
    return {
        "heartbeat_seconds": ParamSpec("heartbeat_seconds", "int", int(hb), low, 3600,
                                       description="seconds between your heartbeats (free time)", tunable=True),
        "active_every": ParamSpec("active_every", "int", active, 0, 12 if active else 0,
                                  description="every n-th daytime heartbeat is an active one (0: never)",
                                  tunable=True),
    }  # fmt: skip


def _model_params(a: Args) -> dict[str, ParamSpec]:
    """An LLM backend's model; which models a route may use is the operator's white list (definition bounds)."""
    return {"model": ParamSpec("model", "str", a.get("model"), description="the provider's model id")}


def _organizer_params(a: Args) -> dict[str, ParamSpec]:
    return {"policy": ParamSpec("policy", "str", description="the organizer policy, as blob(\"sha256:...\")",
                                tunable=True, pattern=r"sha256:[0-9a-f]{64}")}  # fmt: skip


def _harness_params(a: Args) -> dict[str, ParamSpec]:
    """What a definition may set on the harness: each route's cost cap of one activation, only lower than the
    operator's (and above 0, which in the operator's settings means "no cap"), and a step limit."""
    from mindform.harness import ACTIVATION_BUDGET_USD

    out: dict[str, ParamSpec] = {}
    caps = {**ACTIVATION_BUDGET_USD, **(a.config.get("llm.activation_budget_usd") or {})}
    for route, cap in sorted(caps.items()):
        if cap:  # an operator without a cap gives no bound to lower from: not settable
            out[f"budget_{route}"] = ParamSpec(f"budget_{route}", "float", float(cap), 0.01, float(cap),
                                               description=f"cost cap of one {route} activation (USD)")  # fmt: skip
    top = a.config.get("llm.max_steps")
    out["max_steps"] = ParamSpec("max_steps", "int", top, 4, int(top) if top else 200,
                                 description="the most model steps in one activation")  # fmt: skip
    return out


def _make_harness(a: Args) -> Harness:
    budgets = {k.removeprefix("budget_"): float(v) for k, v in a.overrides.items() if k.startswith("budget_")}
    steps = a.overrides.get("max_steps")
    return Harness(budgets=budgets, max_steps=int(steps) if steps else None)


def _make_time(a: Args) -> TimeEnv:
    hb = a.services.heartbeat_seconds
    return TimeEnv(
        heartbeat_seconds=hb if hb is not None else float(a.get("heartbeat_seconds", 600)),
        heartbeat_min=float(a.get("heartbeat_min", 300)),
        active_every=int(a.get("active_every", 3)),
    )


def _make_user(a: Args) -> UserEnv:
    c = a.config
    return UserEnv(c.owner, c.display_name, a.services.frontends, c.get("owner_language", "Chinese"))


def _make_self(a: Args) -> SelfEnv:
    return SelfEnv(a.home.ontology)


def _make_identity(a: Args) -> IdentityEnv:
    home, config = a.home, a.config
    ensure_identity(home.keystore_dir, home.ontology.root / "self" / "identity.toml")
    policy = a.get("policy", DEFAULT_POLICY)
    return IdentityEnv(Signer.load(home.keystore_dir, policy), config.name, directory_from_minds(home.path.parent))


def _make_social(a: Args) -> SocialEnv:
    return SocialEnv(
        a.config.name,
        a.services.relay_url or a.get("relay", DEFAULT_RELAY),
        contacts_from_config(a.get("contacts")),
        allow_unverified=bool(a.get("allow_unverified", False)),
    )


def _no_xirang(a: Args) -> None:
    """Xirang (and the owner's window) only exist under `mindform up`; a run without them leaves these environments
    out, and the mind runs unchanged with the others [X-43][E-5]."""
    log.info("%s: no Xirang deployment in this run; the %s environment is left out", a.config.name, a.name)


def _gateway(a: Args) -> Any | None:
    deps = a.services.xirang
    return deps.gateway if deps is not None else None


def _make_xirang(a: Args) -> XirangEnv | None:
    """The mind's body in Xirang over the house's deployment (`Services.xirang`); identity comes from the binding.
    A mind whose environments do not include `identity` (a legacy config with the M6 `world` but no identity)
    runs without it: the body needs the mind's key [X-43][E-5]."""
    deps: XirangDeps | None = a.services.xirang
    if deps is None:
        return _no_xirang(a)
    if a.plan is not None and "identity" not in a.plan.values():
        log.info("%s: xirang needs the identity environment, which is not enabled; the %s environment is left out",
                 a.config.name, a.name)  # fmt: skip
        return None
    c = a.config
    me = c.name
    home = a.get("home")
    try:
        plot = parse_plot(str(home)) if home is not None else tuple(deps.home)
    except ValueError:
        raise ValueError(f"[xirang] home: not a plot {home!r} (write it as 'i,j')") from None
    avatar = a.get("avatar", f"char/{me}")
    contacts = contacts_from_config(c.get("social.contacts"))
    near = [x for x in contacts.values() if x.trust in (Trust.KNOWN, Trust.OWNER)]  # contacts are known at most
    gateway = deps.gateway

    def main() -> bool:  # the main mind takes owner speech addressed to nobody in particular (§7.5)
        pick = getattr(gateway, "main_mind", None)
        if callable(pick):
            return pick() == me
        return not deps.minds or deps.minds[0] == me

    return XirangEnv(
        me=me,
        display=c.display_name,
        registry_url=deps.registry_url,
        world=deps.world,
        owner_key=deps.owner_key,
        owner_name=deps.owner_name,
        aliases=tuple(str(x) for x in a.get("aliases", []) or []),
        avatar=avatar if protocol.valid_avatar(avatar) else None,
        home=plot,  # type: ignore[arg-type]
        zone=a.get("zone"),
        cert=deps.certs.get(me),
        certify=deps.certify,
        known={x.key: x.display for x in near if x.key},
        contacts={x.name: x.display for x in near if not x.key},  # keys from the identity's directory
        host=deps.host,
        gateway=gateway,
        main=main,
        voice=c.get("voice", {}),
    )


def _make_voice(a: Args) -> VoiceEnv | None:
    gateway = _gateway(a)
    return VoiceEnv(gateway, a.config.name) if gateway is not None else _no_xirang(a)


def _make_glance(a: Args) -> GlanceEnv | None:
    gateway = _gateway(a)
    return GlanceEnv(gateway, a.config.name) if gateway is not None else _no_xirang(a)


def _make_watch(a: Args) -> WatchEnv | None:
    gateway = _gateway(a)
    return WatchEnv(gateway, a.config.name) if gateway is not None else _no_xirang(a)


def _make_presence(a: Args) -> PresenceEnv | None:
    """The owner in person (XR) over the owner's window; it means something only to a mind with a body in Xirang,
    so a plan without the `xirang` environment yields nothing (spec R-1)."""
    gateway = _gateway(a)
    if gateway is None:
        return _no_xirang(a)
    if a.plan is not None and "xirang" not in a.plan.values():
        log.info("%s: presence needs the xirang environment (a body), which is not enabled; the %s environment is "
                 "left out", a.config.name, a.name)  # fmt: skip
        return None
    return PresenceEnv(gateway, a.config.name)


def _make_computer(a: Args) -> ComputerEnv:
    return ComputerEnv(
        a.config.name,
        a.home.path / "sandbox" / "workspace",
        network=bool(a.get("network", False)),
        memory=str(a.get("memory", "512m")),
        cpus=str(a.get("cpus", "1")),
    )


def _make_board(a: Args) -> BoardEnv:
    c = a.config
    return BoardEnv(a.home.path.parent.parent / "shared" / "board.json", c.name, c.display_name)


def _make_library(a: Args) -> LibraryEnv:
    return LibraryEnv()


def _make_claude_code(a: Args) -> ClaudeCodeEnv | None:
    binary = str(a.get("binary", "claude"))
    if shutil.which(binary) is None:
        log.info("%s: the claude command is not installed; claude_code is left out", a.config.name)
        return None
    return ClaudeCodeEnv(
        a.home.path / "claude_code",
        a.config.display_name,
        binary=binary,
        model=str(a.get("model", "sonnet")),
        per_hour=int(a.get("per_hour", 6)),
        timeout_s=float(a.get("timeout_s", 900)),
        max_turns=int(a.get("max_turns", 40)),
        web=bool(a.get("web", True)),
    )


def _make_design(a: Args) -> DesignEnv:
    return DesignEnv()


# ---- the kernel functors (the kernel itself is built by the mind) -----------------------------------
def _make_fake(a: Args) -> FakeBackend:
    return FakeBackend(_echo_policy)


def _make_anthropic(a: Args) -> AnthropicBackend:
    return AnthropicBackend(str(a.get("model") or DEFAULT_ANTHROPIC))


def _make_deepseek(a: Args) -> DeepSeekBackend:
    return DeepSeekBackend(str(a.get("model") or DEFAULT_DEEPSEEK))


def _make_router(a: Args) -> Router:
    return Router({str(route): str(inst) for route, inst in (a.get("routes") or {}).items()})


BUILTINS = Catalog(
    [
        Functor(
            "time",
            TimeEnv,
            _make_time,
            config=("heartbeat_seconds", "heartbeat_min", "active_every"),
            params=_time_params,
        ),  # fmt: skip
        Functor("user", UserEnv, _make_user, config=("owner", "display_name", "owner_language")),
        Functor("self", SelfEnv, _make_self),
        Functor("identity", IdentityEnv, _make_identity, config=("policy",)),
        Functor("social", SocialEnv, _make_social, config=("relay", "contacts", "allow_unverified")),
        Functor("xirang", XirangEnv, _make_xirang, config=("aliases", "avatar", "home", "zone")),
        Functor("voice", VoiceEnv, _make_voice),
        Functor("glance", GlanceEnv, _make_glance),
        Functor("watch", WatchEnv, _make_watch),
        Functor("presence", PresenceEnv, _make_presence),
        Functor("computer", ComputerEnv, _make_computer, config=("network", "memory", "cpus")),
        Functor("board", BoardEnv, _make_board),
        Functor("library", LibraryEnv, _make_library),
        Functor(
            "claude_code",
            ClaudeCodeEnv,
            _make_claude_code,
            config=("binary", "model", "per_hour", "timeout_s", "max_turns", "web"),
        ),  # fmt: skip
        Functor("design", DesignEnv, _make_design),
        Functor("organizer", Organizer, lambda a: Organizer(), kind="organizer", params=_organizer_params),
        Functor("meta", MetaCodec, lambda a: MetaCodec(), kind="codec"),
        Functor("fake", FakeBackend, _make_fake, kind="llm", params=_model_params),
        Functor("anthropic", AnthropicBackend, _make_anthropic, kind="llm", config=("model",), params=_model_params),
        Functor("deepseek", DeepSeekBackend, _make_deepseek, kind="llm", config=("model",), params=_model_params),
        Functor("router", Router, _make_router, kind="router", config=("routes",)),
        Functor("harness", Harness, _make_harness, kind="harness", params=_harness_params),
    ]
)

KNOWN_ENVS = frozenset(BUILTINS.ids("env"))


def catalog(modules: Path | None = None, *, entry_points: bool = True) -> Catalog:
    """The catalog a mind is built from: the builtins, then the installed entry points of group `mindform.modules`,
    then the packages under `modules` (default: the house's `var/modules/`, `MINDFORM_MODULES`); a later source
    never shadows an earlier id. The load reports are kept in `Catalog.reports` for `mindform module list` and
    the composition report."""
    from mindform.packages import module_entry_points, package_dirs

    cat = Catalog(BUILTINS.functors())
    sources: list[Any] = list(module_entry_points()) if entry_points else []
    sources.extend(package_dirs(modules if modules is not None else modules_dir()))
    cat.load(sources)
    return cat


_house_catalog = catalog  # `build_mind` has a parameter of the same name


class AssemblyEnvFactory:
    """Applies the catalog's environment functors for one mind outside a running `Mind` (reports, tests):
    `factory(name)` is `catalog.apply(functor of name, args)`."""

    catalog: Catalog = BUILTINS

    def __init__(
        self,
        home: MindHome,
        config: MindConfig,
        *,
        frontends: list[Frontend] | None = None,
        heartbeat_seconds: float | None = None,
        relay_url: str | None = None,
        xirang: XirangDeps | None = None,
        catalog: Catalog | None = None,
    ) -> None:
        self.home = home
        self.config = config
        self.catalog = catalog or BUILTINS
        self.services = Services(
            frontends=list(frontends or []),
            heartbeat_seconds=heartbeat_seconds,
            relay_url=relay_url,
            xirang=xirang,
        )

    @property
    def names(self) -> frozenset[str]:
        """The instance names this factory can build: the catalog's environments and the config's instances."""
        return frozenset(self.catalog.ids("env")) | frozenset(self.config.get("envs.instances") or {})

    def args(self, name: str) -> Args:
        functor, overrides = functor_of(self.config, name)
        return Args(name, self.config, self.home, self.services, functor=functor, overrides=overrides)

    def binds(self) -> Binds:
        return binds_of(self.config)

    def __call__(self, name: str) -> Env | None:
        if name not in self.names:
            raise ValueError(f"environment {name!r} is not available in this build")
        args = self.args(name)
        if args.functor not in self.catalog:
            raise ValueError(f"environment {name!r}: unknown functor {args.functor!r}")
        module = self.catalog.apply(args.functor, args)
        assert module is None or isinstance(module, Env)
        return module


def build_envs(
    home: MindHome,
    config: MindConfig,
    *,
    frontends: list[Frontend] | None = None,
    heartbeat_seconds: float | None = None,
    extra: list[Module] | None = None,
    relay_url: str | None = None,
    xirang: XirangDeps | None = None,
    factory: AssemblyEnvFactory | None = None,
    names: list[str] | None = None,
) -> Composite:
    """The environments of a config as a composition of their own (no kernel: an environment that requires one,
    like `design`, does not compose here; a mind's full composition is `build_mind(...).composition`)."""
    factory = factory or AssemblyEnvFactory(
        home, config, frontends=frontends, heartbeat_seconds=heartbeat_seconds, relay_url=relay_url, xirang=xirang
    )
    modules = [m for name in (names if names is not None else config.envs) if (m := factory(name)) is not None]
    modules.extend(extra or [])
    return Composite(modules, binds=factory.binds())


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
    extra_envs: list[Module] | None = None,
    relay_url: str | None = None,
    without: list[str] | None = None,
    xirang: XirangDeps | None = None,
    catalog: Catalog | None = None,
    read_only: bool = False,
) -> Mind:
    """A mind over its home: the configuration and current definition planned and applied from the catalog
    (default: `catalog()`, the builtins and the house's packages), with pre-built `backends` (route -> backend)
    and `extra_envs` as members that stay. `xirang` is the house's deployment (without one, the xirang, voice,
    glance and watch environments are left out). `read_only`: for reports (nothing is written to the stored
    design)."""
    config = MindConfig.load(home.config_path)
    without = env_names(list(without or []))  # legacy names, as in mind.toml
    apply_without(config, without)
    services = Services(
        frontends=list(frontends or []), heartbeat_seconds=heartbeat_seconds, relay_url=relay_url, xirang=xirang
    )
    return Mind(
        home,
        config,
        catalog=catalog if catalog is not None else _house_catalog(),
        services=services,
        clock=clock or Clock(config.timezone),
        journal=journal,
        ledger=ledger,
        backends=backends,
        extra=extra_envs,
        profile=profile,
        without=without,
        read_only=read_only,
    )
