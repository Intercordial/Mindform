"""The house-level services the Xirang environment is built from (design M7 §20).

`mindform up` runs a registry node, a plot server and the owner's window (the Gateway) beside the minds; the
`xirang` functor takes them from `Services.xirang` as constants (they are not modules of a mind). Without a
deployment `Services.xirang` is None and minds run without the environment [X-43].
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from mindform.xirang.plotserver import PlotServer

# (mind, its agent certificate, the mind's consent signature) -> the house submits the `certify` record
Certify = Callable[[str, dict[str, Any], str], Awaitable[None]]


class GatewayHooks(Protocol):
    """What the environment uses of the owner's window (the Gateway provides more; design M7 §20)."""

    voices: dict[str, Any]  # mind -> its voice module, registered by the voice environment while it runs

    def attach_mind(self, name: str, env: Any) -> None: ...

    def detach_mind(self, name: str) -> None: ...

    async def speak_audio(self, agent: str, text: str, tone: str | None) -> tuple[str, int] | None: ...


@dataclass
class XirangDeps:
    registry_url: str
    world: str  # world id (the genesis digest prefix)
    owner_key: str
    owner_name: str
    certs: dict[str, dict[str, Any]] = field(default_factory=dict)  # mind -> agent certificate by the owner
    certify: Certify | None = None
    host: PlotServer | None = None  # the house's plot server: serves the minds' own plots (§7.6)
    gateway: GatewayHooks | None = None  # the owner's window (§8); None in tests without a viewer
    home: tuple[int, int] = (0, 0)  # the default home plot of the house's minds
    minds: tuple[str, ...] = ()  # the house's minds in order: the main mind without a Gateway is the first (§7.5)
