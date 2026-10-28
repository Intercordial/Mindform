"""The house's catalog: a mind's own environments (`assembly.BUILTINS`) and the demo's, which need the house's
Xirang deployment and the owner's window: `xirang` (the body), `voice`, `glance`, `watch` and `presence`.

Everything that builds the house's minds (`house.py`, the command line, the module tools, the acceptance
scripts) takes its catalog from here; without a deployment these five yield nothing and the mind runs without
them [X-43][E-5].
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from mindform import assembly
from mindform.catalog import Args, Catalog, Functor
from mindform.env.presence import PresenceEnv
from mindform.env.social import contacts_from_config
from mindform.env.vision import GlanceEnv, WatchEnv
from mindform.env.voice import VoiceEnv
from mindform.mind import Mind
from mindform.ontology import MindHome
from mindform.perception import Trust
from mindform.xirang import protocol
from mindform.xirang.deps import XirangDeps
from mindform.xirang.env import XirangEnv
from mindform.xirang.geometry import parse_plot

log = logging.getLogger("mindform.house_catalog")


def _no_xirang(a: Args) -> None:
    """Xirang (and the owner's window) only exist under `mindform up`; a run without them leaves these environments
    out, and the mind runs unchanged with the others [X-43][E-5]."""
    log.info("%s: no Xirang deployment in this run; the %s environment is left out", a.config.name, a.name)


def _gateway(a: Args) -> Any | None:
    deps = a.services.get("xirang")
    return deps.gateway if deps is not None else None


def _make_xirang(a: Args) -> XirangEnv | None:
    """The mind's body in Xirang over the house's deployment (`Services.xirang`); identity comes from the binding.
    A mind whose environments do not include `identity` (a legacy config with the M6 `world` but no identity)
    runs without it: the body needs the mind's key [X-43][E-5]."""
    deps: XirangDeps | None = a.services.get("xirang")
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


_DEMO = [
    Functor("xirang", XirangEnv, _make_xirang, config=("aliases", "avatar", "home", "zone")),
    Functor("voice", VoiceEnv, _make_voice),
    Functor("glance", GlanceEnv, _make_glance),
    Functor("watch", WatchEnv, _make_watch),
    Functor("presence", PresenceEnv, _make_presence),
]


def _with_demo(builtins: Catalog) -> Catalog:
    """The mind's builtins with the demo's functors after `social` (the order the reports list them in)."""
    out = []
    for f in builtins.functors():
        out.append(f)
        if f.id == "social":
            out.extend(_DEMO)
    return Catalog(out)


BUILTINS = _with_demo(assembly.BUILTINS)
KNOWN_ENVS = frozenset(BUILTINS.ids("env"))


def catalog(modules: Path | None = None, *, entry_points: bool = True) -> Catalog:
    """`assembly.catalog` over the house's builtins: what the house's minds are built from."""
    return assembly.catalog(modules, entry_points=entry_points, builtins=BUILTINS)


def build_mind(home: MindHome, *, xirang: XirangDeps | None = None, catalog: Catalog | None = None, **kw: Any) -> Mind:
    """`assembly.build_mind` with the house's catalog (default `catalog()`) and its Xirang deployment."""
    return assembly.build_mind(
        home, catalog=catalog if catalog is not None else _house_catalog(), services={"xirang": xirang}, **kw
    )


_house_catalog = catalog  # `build_mind` has a parameter of the same name
