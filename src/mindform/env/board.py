"""Board module: a project board shared by the minds of one house.

Minds put ideas and projects on the board, take them up and note progress, so
long-running work (a song written together, a garden habit) outlives a single
wake and gives the minds reasons to talk to each other. The board is one JSON
file (var/shared/board.json); writes are atomic under a file lock. Minds in the
same process notice each other's changes on a non-waking stream. The open
items (titles only) are also offered as a context segment, `module:board/open`,
which an organizer policy may place. Its titles are written by others (partners,
the owner), so it is declared dynamic [O-8]: it never enters the cached system
prompt, and a continued session sees it again only when it changes.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

from mindform.env.base import ActionError, ActionSpec, Module, SegmentDecl, schema
from mindform.llm.base import Tier
from mindform.organizer import one_line
from mindform.perception import StreamSpec, Trust

STATUSES = ("idea", "doing", "done", "dropped")
OPEN = ("idea", "doing")
MAX_ITEMS = 200
MAX_TITLE, MAX_DETAIL, MAX_NOTE = 120, 1000, 500
MAX_NOTES_PER_ITEM = 30
SHOWN_IN_OBSERVE = 5
SHOWN_IN_SEGMENT = 30


def _valid(item: Any) -> bool:
    return (
        isinstance(item, dict)
        and all(isinstance(item.get(k), str) for k in ("id", "title", "by"))
        and item.get("status") in STATUSES
        and all(isinstance(item.get(k), int | float) for k in ("created", "updated"))
        and isinstance(item.get("notes", []), list)
        and all(isinstance(n, dict) and isinstance(n.get("text"), str) for n in item.get("notes", []))
    )


def _clip(text: str, n: int) -> str:
    return " ".join(str(text).split())[:n]


class BoardEnv(Module):
    name = "board"
    _peers: ClassVar[dict[Path, set[BoardEnv]]] = {}

    def __init__(self, path: Path, agent: str, display: str | None = None) -> None:
        super().__init__()
        self.path = path
        self.agent = agent
        self.display = display or agent

    # ---- signature ----------------------------------------------------------
    def streams(self) -> list[StreamSpec]:
        return [StreamSpec("changes", overflow="keep_all:30", wake=False, description="others changed the board")]

    def actions(self) -> list[ActionSpec]:
        return [
            ActionSpec(
                "list",
                "Show the board: open items (idea, doing) by default, or one status, or 'all'.",
                schema({"status": {"type": "string", "enum": ["open", "all", *STATUSES]}}, required=[]),
                self._list,
            ),
            ActionSpec(
                "add",
                "Put a new idea or project on the board (it starts as 'idea').",
                schema({"title": {"type": "string"}, "detail": {"type": "string"}}, required=["title"]),
                self._add,
            ),
            ActionSpec(
                "update",
                "Change an item's status and/or add a progress note (e.g. 'doing' when you take it up).",
                schema(
                    {
                        "id": {"type": "string"},
                        "status": {"type": "string", "enum": list(STATUSES)},
                        "note": {"type": "string"},
                    },
                    required=["id"],
                ),  # fmt: skip
                self._update,
            ),
        ]

    def instructions(self) -> str:
        return (
            "The project board is shared by everyone in the house (your partners and your owner can read it). "
            "Use it for things that take more than one wake: ideas, projects you work on together, plans. "
            "board__add a new idea, board__update it to 'doing' when you take it up, add short progress notes, "
            "and mark it 'done' (or 'dropped') at the end. Changes by others arrive as board.changes."
        )

    def observe(self) -> str | None:
        items = [i for i in self._load() if i["status"] in OPEN]
        if not items:
            return None
        items.sort(key=lambda i: (i["status"] != "doing", -i["updated"]))
        shown = "; ".join(self._line(i) for i in items[:SHOWN_IN_OBSERVE])
        more = f" (+{len(items) - SHOWN_IN_OBSERVE} more)" if len(items) > SHOWN_IN_OBSERVE else ""
        return f"Project board, {len(items)} open: {shown}{more}."

    def segments(self) -> list[SegmentDecl]:
        # titles written by others: dynamic only [O-8]
        return [SegmentDecl("open", Tier.DYNAMIC, "the open items on the project board (titles only)", self._open)]

    def _open(self) -> str | None:
        """Deterministic all the same: ids, statuses and titles only (no times, notes or authors), doing before
        idea, oldest first, so a continued session gets it as a delta only when the open items change."""
        items = [i for i in self._load() if i["status"] in OPEN]
        if not items:
            return None
        items.sort(key=lambda i: (i["status"] != "doing", i["created"], i["id"]))
        lines = [f"- {i['id']} [{i['status']}] «{one_line(i['title'], MAX_TITLE)}»" for i in items[:SHOWN_IN_SEGMENT]]
        if len(items) > SHOWN_IN_SEGMENT:
            lines.append(f"(+{len(items) - SHOWN_IN_SEGMENT} more; board__list shows them)")
        return "\n".join(lines)

    # ---- lifecycle -----------------------------------------------------------
    async def start(self, ctx) -> None:
        await super().start(ctx)
        self._peers.setdefault(self.path, set()).add(self)

    async def stop(self) -> None:
        self._peers.get(self.path, set()).discard(self)

    # ---- storage ----------------------------------------------------------------
    def _load(self) -> list[dict[str, Any]]:
        """The items; anything damaged (unreadable file, malformed items) is left out rather than failing."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return []
        items = data.get("items") if isinstance(data, dict) else None
        return [i for i in items if _valid(i)] if isinstance(items, list) else []

    @contextlib.contextmanager
    def _locked(self) -> Iterator[list[dict[str, Any]]]:
        """Read-modify-write under an exclusive lock; the file is replaced atomically."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            items = self._load()
            yield items
            if len(items) > MAX_ITEMS:  # forget the oldest finished items first
                closed = sorted((i for i in items if i["status"] not in OPEN), key=lambda i: i["updated"])
                drop = {id(i) for i in closed[: len(items) - MAX_ITEMS]}
                items[:] = [i for i in items if id(i) not in drop]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    def _line(self, item: dict[str, Any]) -> str:
        last = item["notes"][-1]["text"] if item.get("notes") else ""
        tail = f" — last note: «{_clip(last, 80)}»" if last else ""
        return f"{item['id']} [{item['status']}] «{item['title']}» by {item['by']}{tail}"

    def _tell_others(self, text: str) -> None:
        for peer in self._peers.get(self.path, set()):
            if peer is not self and peer.ctx is not None:
                peer.emit("changes", "event", {"text": text}, trust=Trust.SYSTEM)

    # ---- actions --------------------------------------------------------------------
    async def _list(self, args: dict[str, Any]) -> str:
        which = args.get("status") or "open"
        items = self._load()
        if which == "open":
            items = [i for i in items if i["status"] in OPEN]
        elif which != "all":
            items = [i for i in items if i["status"] == which]
        if not items:
            return "the board is empty" if which == "all" else f"no {which} items on the board"
        out = []
        for i in sorted(items, key=lambda i: i["created"]):
            out.append(self._line(i))
            if i.get("detail"):
                out.append(f"    «{_clip(i['detail'], 300)}»")
        return "\n".join(out)

    async def _add(self, args: dict[str, Any]) -> str:
        title = _clip(args.get("title", ""), MAX_TITLE)
        if not title:
            raise ActionError("title is empty")
        now = time.time()
        with self._locked() as items:
            if len(items) >= MAX_ITEMS and all(i["status"] in OPEN for i in items):
                raise ActionError(f"the board is full ({MAX_ITEMS} open items); finish or drop some first")
            n = max((int(i["id"][1:]) for i in items if i["id"][1:].isdigit()), default=0) + 1
            item = {"id": f"b{n}", "title": title, "detail": str(args.get("detail") or "")[:MAX_DETAIL].strip(),
                    "status": "idea", "by": self.agent, "notes": [], "created": now, "updated": now}  # fmt: skip
            items.append(item)
        self._tell_others(f"{self.display} put «{title}» on the board ({item['id']})")
        return f"added {item['id']}: «{title}»"

    async def _update(self, args: dict[str, Any]) -> str:
        status = args.get("status") or None
        note = str(args.get("note") or "").strip()[:MAX_NOTE]
        if not status and not note:
            raise ActionError("give a new status, a note, or both")
        if status and status not in STATUSES:
            raise ActionError(f"unknown status {status!r}; statuses: {', '.join(STATUSES)}")
        with self._locked() as items:
            item = next((i for i in items if i["id"] == args.get("id")), None)
            if item is None:
                raise ActionError(f"no board item {args.get('id')!r}; board__list shows the ids")
            if status:
                item["status"] = status
            if note:
                item["notes"] = [*item.get("notes", []), {"by": self.agent, "ts": time.time(), "text": note}][
                    -MAX_NOTES_PER_ITEM:
                ]
            item["updated"] = time.time()
        what = " and ".join(x for x in (f"marked it {status}" if status else "", "added a note" if note else "") if x)
        self._tell_others(f"{self.display} {what} on «{item['title']}» ({item['id']})")
        return f"{item['id']}: {what}"
