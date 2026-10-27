"""`context@1`: what modules may ask of the context organizer.

The kernel provides this interface (a fourth kernel interface, forwarded to the
organizer, which keeps the conversation session; the organizer cannot provide
it itself because it requires every environment). Other modules may require it
(optionally) to ask for a reorganization of the mind's context, e.g. after a
change that the running conversation session would otherwise carry stale, or to
read what the current session looks like. It is deliberately narrow: no access
to the policy, the transcript or the files.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from mindform.module import Interface, Module, Requirement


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
