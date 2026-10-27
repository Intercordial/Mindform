"""Attention: whom something the owner says is for (spec [V-5]).

With the microphone always on (hands-free), most of what the owner says is not
meant for the minds, and waking a mind costs an LLM call. So a mind is woken
only when it is called by name, or as a follow-up inside a conversation it is
engaged in: a mind becomes engaged when the owner addresses it, and stays
engaged for a window after the owner last addressed it or it last spoke (an
unnamed follow-up does not extend it, so unrelated chatter cannot keep a
conversation open forever). Push-to-talk is a deliberate act, so there
unaddressed speech still goes to the host mind.

Whether a name is in an utterance (`called`) is stricter for hands-free speech:
common words contain short names ("未来几天" is "the next few days", "门铃" a
doorbell), so there a short name counts only where it is used to call someone.

Barge-in [V-6] (the owner talking over a mind's line) leaves the mind a
one-shot note, `interrupted_note`, carried by the next owner speech that reaches
it; the constants here are shared by the owner's window (gateway.py), the plot
server's floor and the Xirang environment.

Pure logic, no I/O; the clock is injected (`now` returns seconds, e.g.
`clock.now`), so it can be tested with a fake clock and moved into another
server process unchanged.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

ENGAGEMENT_WINDOW_S = 75.0
# a viewer naming the character it plays may cut its line this long after the floor moved on (fetch + decode lag)
BARGE_IN_SLACK_S = 2.0
INTERRUPTED_QUOTE_CHARS = 60
INTERRUPTED_NOTE = "I was interrupted while saying «{}»; they may not have heard the rest."
INTERRUPTED_NOTE_S = 120.0  # a cut line is mentioned with owner speech that follows within this time

# a pause after a name: what makes "小铃，…" / "…，小铃？" / "未来！" a call
PAUSE = frozenset("，,、！!？?。.…~～")
# a pause after which a clause follows ("对了小铃，你呢"); a full stop or a question mark ends the sentence instead
CLAUSE_PAUSE = frozenset("，,、！!~～")
# what may stand right before a name used as a call (besides the start of the text, a pause or a space)
INTERJECTIONS = frozenset("嘿喂哎诶欸嗨哟噢哦啊呀")
SECOND_PERSON = frozenset("你您")
POSSESSIVE = "的"  # "我们的未来，…" is "our future", not a call


def called(text: str, display: str, aliases: Iterable[str] = (), *, strict: bool = False) -> bool:
    """Is a mind (its display name and aliases) called by name in `text`?

    ASCII names match as whole words ("Yui", not "spring"). Other names match anywhere, except with `strict`
    (hands-free speech), where an alias other than the full display name counts only in a calling position:
    after the start of the text, a pause, a space or an interjection, and followed by a pause, a space, the end
    of the text or "你/您" ("小铃，…", "…，小铃？", "未来你好"); or, if it is longer than one character and not
    after "的", followed by a comma-like pause and more words ("对了小铃，你呢").
    """
    low = text.lower()
    full = display.strip().lower()
    for alias in dict.fromkeys(a.strip().lower() for a in (display, *aliases)):
        if not alias:
            continue
        if alias.isascii():
            if re.search(rf"(?<![a-z0-9_]){re.escape(alias)}(?![a-z0-9_])", low):
                return True
        elif not strict or alias == full:
            if alias in low:
                return True
        elif _calling(low, alias):
            return True
    return False


def interrupted_note(line: str) -> str:
    """The note for a mind whose `line` the owner talked over (the line clipped, on one line)."""
    said = " ".join(line.split())
    if len(said) > INTERRUPTED_QUOTE_CHARS:
        said = said[: INTERRUPTED_QUOTE_CHARS - 1] + "…"
    return INTERRUPTED_NOTE.format(said)


def _calling(text: str, alias: str) -> bool:
    i = text.find(alias)
    while i >= 0:
        before = text[i - 1] if i else ""
        end = i + len(alias)
        after = text[end] if end < len(text) else ""
        opens = not before or before.isspace() or before in PAUSE or before in INTERJECTIONS
        if opens and (not after or after.isspace() or after in PAUSE or after in SECOND_PERSON):
            return True
        more = text[end + 1 :].strip("".join(PAUSE)).strip()  # words after the pause
        if len(alias) > 1 and before != POSSESSIVE and (after.isspace() or after in CLAUSE_PAUSE) and more:
            return True
        i = text.find(alias, i + 1)
    return False


class Attention:
    def __init__(self, now: Callable[[], float], window_s: float = ENGAGEMENT_WINDOW_S) -> None:
        self.now = now
        self.window_s = window_s
        # mind -> when the owner last addressed it or it last spoke (insertion order = the order it was named in)
        self._engaged: dict[str, float] = {}

    def route(self, *, addressed: list[str], host: str | None, hands_free: bool) -> list[str]:
        """Who an owner utterance is for. Named minds -> them (they become engaged, the others not); else the mind
        engaged most recently, if within the window -> [it] (this does not extend the window); else push-to-talk ->
        [host] (engaged); hands-free -> [] (nobody: every mind overhears)."""
        named = list(dict.fromkeys(addressed))
        if named:
            self.addressed(named)
            return named
        current = self.engaged()
        if current is not None:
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
