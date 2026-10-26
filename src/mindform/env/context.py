"""Context module: the context organizer as a kernel module (interface `context@1`).

The mind adds this module to every composition itself (it is not in the
operator's module lists and the genome cannot remove it). Other modules may
require `context@1` (optionally) to ask for a reorganization of the mind's
context, e.g. after a change that the running conversation would otherwise
carry stale, or to read what the current session looks like.

The `reorganize` stream carries the note a mind gets right before its context
is reorganized (the flush), so it can save what lives only in the
conversation. The module has no actions and no instructions.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from mindform.env.base import Interface, Module, Requirement
from mindform.perception import StreamSpec


@runtime_checkable
class ContextService(Protocol):
    def request_reorganize(self, reason: str) -> None: ...

    def session_info(self) -> dict[str, Any] | None: ...  # id, activations, started, last_input_tokens, ...


CONTEXT = Interface("context", 1, ContextService)
NEEDS_CONTEXT = Requirement("context", 1, optional=True)  # how consumers ask for it


def ask_reorganize(module: Module, reason: str) -> bool:
    """For consumers of `context@1`: request a reorganization if a provider is bound (True if one was)."""
    service = module.bound.get(CONTEXT.name)
    if isinstance(service, ContextService):
        service.request_reorganize(reason)
        return True
    return False


class ContextModule(Module):
    name = "context"
    provides = (CONTEXT,)

    def __init__(self, service: ContextService) -> None:
        super().__init__()
        self.service = service

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("reorganize", overflow="latest", wake=False,
                       description="the note before my context is reorganized")
        ]  # fmt: skip

    # ---- context@1 ------------------------------------------------------------
    def request_reorganize(self, reason: str) -> None:
        self.service.request_reorganize(reason)

    def session_info(self) -> dict[str, Any] | None:
        return self.service.session_info()
