"""Attention: whom something the owner says is for (spec [V-5]).

With the microphone always on (hands-free), most of what the owner says is not
meant for the minds, and waking a mind costs an LLM call. So a mind is woken
only when it is named, or as a follow-up inside a conversation it is engaged
in: a mind becomes engaged when the owner addresses it, and stays engaged for a
window after the last exchange (the owner talking to it, or it answering).
Push-to-talk is a deliberate act, so there unaddressed speech still goes to the
host mind.

Pure logic, no I/O; the clock is injected (`now` returns seconds, e.g.
`time.monotonic`), so it can be tested with a fake clock and moved into another
server process unchanged.
"""

from __future__ import annotations

from collections.abc import Callable

ENGAGEMENT_WINDOW_S = 75.0


class Attention:
    def __init__(self, now: Callable[[], float], window_s: float = ENGAGEMENT_WINDOW_S) -> None:
        self.now = now
        self.window_s = window_s
        self._engaged: dict[str, float] = {}  # mind -> when its engagement was last refreshed (insertion = order named)

    def route(self, *, addressed: list[str], host: str | None, hands_free: bool) -> list[str]:
        """Who an owner utterance is for. Named minds -> them (they become engaged, the others not); else the mind
        engaged most recently, if within the window -> [it]; else push-to-talk -> [host] (engaged); hands-free -> []
        (nobody: every mind overhears)."""
        named = list(dict.fromkeys(addressed))
        if named:
            self.addressed(named)
            return named
        current = self.engaged()
        if current is not None:
            self._engaged[current] = self.now()  # the conversation goes on
            return [current]
        if host is not None and not hands_free:
            self.addressed([host])
            return [host]
        return []

    def addressed(self, agent_ids: list[str]) -> None:
        """The owner addressed these minds (by voice or typed): they are engaged now, the others no longer."""
        if agent_ids:
            t = self.now()
            self._engaged = dict.fromkeys(agent_ids, t)

    def spoke(self, agent_id: str) -> None:
        """A mind said something: it refreshes its engagement if it has one (it never starts one)."""
        if agent_id in self._live():
            self._engaged[agent_id] = self.now()

    def engaged(self) -> str | None:
        """The mind engaged most recently, if its window has not run out (ties: the one named first)."""
        live = self._live()
        if not live:
            return None
        return max(live, key=live.__getitem__)

    def _live(self) -> dict[str, float]:
        t = self.now()
        self._engaged = {a: at for a, at in self._engaged.items() if t - at < self.window_s}
        return self._engaged
