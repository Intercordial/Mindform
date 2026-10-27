"""Self module: the mind's access to its own ontology files.

All paths are relative to the ontology root and confined to it. Some files are
read-only: identity, the design versions (genome/), and since R2
`organizer.toml`, which mirrors the organizer policy of the design in effect —
the policy is part of the mind's definition and changes only through the design
environment (`design.propose(organizer=...)`). Changing the soul or the charter
also asks the kernel's context module (optional `context@1`) for a
reorganization, so a running conversation does not carry the old ones.
"""

from __future__ import annotations

from typing import Any

from mindform.env.base import ActionError, ActionSpec, Env, schema
from mindform.env.context import NEEDS_CONTEXT, ask_reorganize
from mindform.ontology import ORGANIZER_PATH, Ontology, OntologyError
from mindform.organizer import PolicyError, diary_path, parse_policy
from mindform.perception import StreamSpec

MAX_READ = 20000
REORGANIZE_ON = ("self/soul.md", "self/charter.md", ORGANIZER_PATH)  # writes that change who the mind is


class SelfEnv(Env):
    name = "self"
    requires = (NEEDS_CONTEXT,)

    def __init__(self, ontology: Ontology) -> None:
        super().__init__()
        self.ontology = ontology

    def streams(self) -> list[StreamSpec]:
        return [
            StreamSpec("changed", overflow="keep_all:20", wake=False,
                       description="your modules or your design changed (applied at this wake)")
        ]  # fmt: skip

    def actions(self) -> list[ActionSpec]:
        path = {"type": "string", "description": "path relative to your ontology root"}
        return [
            ActionSpec("read", "Read one of your files.", schema({"path": path}), self._read),
            ActionSpec(
                "write",
                "Create or overwrite one of your files.",
                schema({"path": path, "content": {"type": "string"}}),
                self._write,
            ),
            ActionSpec(
                "append",
                "Append text to one of your files (creates it if missing).",
                schema({"path": path, "content": {"type": "string"}}),
                self._append,
            ),
            ActionSpec(
                "list", "List a directory of your ontology ('' for the root).", schema({"path": path}), self._list
            ),
            ActionSpec(
                "search",
                "Search your files for a word or phrase (case-insensitive).",
                schema({"query": {"type": "string"}}),
                self._search,
            ),
            ActionSpec(
                "write_diary",
                "Append a timestamped entry to today's diary.",
                schema({"entry": {"type": "string"}}),
                self._write_diary,
            ),
            ActionSpec("delete", "Delete one of your files (not directories).", schema({"path": path}), self._delete),
        ]

    def instructions(self) -> str:
        return (
            "Your ontology is your own file tree: self/ (identity is read-only; soul, charter, mood, secret are "
            "yours to edit), memory/MEMORY.md (index), memory/notes/ (notes), memory/episodic/ (diary, written "
            "with self.write_diary), and organizer.toml (how your context is assembled; read-only here: it is "
            "part of your design, change it with design.propose(organizer=...)). Paths are relative to the "
            "ontology root."
        )

    def observe(self) -> str:
        assert self.ctx is not None
        notes = len(self.ontology.files("memory/notes/**/*.md"))
        today = diary_path(self.ctx.clock.local())
        text = self.ontology.read_or(today)
        last = None
        for line in text.splitlines():
            if line.startswith("## "):
                last = line[3:].strip()
        diary = f"last diary entry today at {last}" if last else "no diary entry yet today"
        return f"{notes} memory notes; {diary}."

    # ---- handlers -------------------------------------------------------------
    def _guard(self, fn, *a):
        try:
            return fn(*a)
        except OntologyError as exc:
            raise ActionError(str(exc)) from None

    def _read(self, args: dict[str, Any]) -> str:
        text = self._guard(self.ontology.read, args["path"])
        if len(text) > MAX_READ:
            return text[:MAX_READ] + f"\n…(truncated; {len(text)} chars)"
        return text

    def _check_organizer(self, rel: str, content: str) -> str:
        if self._guard(self.ontology.same_path, rel, ORGANIZER_PATH):
            try:
                parse_policy(content)
                hint = "propose it with design.propose(organizer=<the whole new policy>, reason=...)"
            except PolicyError as exc:
                hint = f"the text is not a valid policy either ({exc})"
            raise ActionError(
                "organizer.toml is read-only: your organizer policy is part of your design (your definition); "
                f"{hint}. File unchanged."
            )
        return ""

    def _write(self, args: dict[str, Any]) -> str:
        rel, content = args["path"], args["content"]
        note = self._check_organizer(rel, content)
        self._guard(self.ontology.write, rel, content)
        self._changed(rel)
        return f"wrote {rel} ({len(content)} chars){note}"

    def _append(self, args: dict[str, Any]) -> str:
        rel, content = args["path"], args["content"]
        if self._guard(self.ontology.same_path, rel, ORGANIZER_PATH):
            current = self.ontology.read_or(ORGANIZER_PATH)
            self._check_organizer(rel, current + content)
        self._guard(self.ontology.append, rel, content)
        self._changed(rel)
        return f"appended {len(content)} chars to {rel}"

    def _changed(self, rel: str) -> None:
        if self.ontology.same_path(rel, *REORGANIZE_ON):
            ask_reorganize(self, f"{rel} changed")

    def _list(self, args: dict[str, Any]) -> str:
        items = self._guard(self.ontology.list, args.get("path", ""))
        return "\n".join(items) or "(empty)"

    def _search(self, args: dict[str, Any]) -> str:
        q = (args.get("query") or "").strip().lower()
        if not q:
            raise ActionError("query is empty")
        hits = []
        for p in self.ontology.files("**/*"):
            if p.suffix not in (".md", ".toml", ".txt"):
                continue
            for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if q in line.lower():
                    hits.append(f"{self.ontology.relpath(p)}:{i}: {line.strip()[:200]}")
                    if len(hits) >= 50:
                        return "\n".join(hits) + "\n…(more hits omitted)"
        return "\n".join(hits) or "no matches"

    def _write_diary(self, args: dict[str, Any]) -> str:
        assert self.ctx is not None
        entry = (args.get("entry") or "").strip()
        if not entry:
            raise ActionError("entry is empty")
        now = self.ctx.clock.local()
        rel = diary_path(now)
        header = "" if self.ontology.read_or(rel) else f"# {now:%Y-%m-%d %A}\n\n"
        self._guard(self.ontology.append, rel, f"{header}## {now:%H:%M}\n\n{entry}\n\n")
        return f"diary entry added to {rel}"

    def _delete(self, args: dict[str, Any]) -> str:
        rel = args["path"]
        p = self._guard(self.ontology.resolve, rel)
        if self.ontology.is_readonly(rel) or self.ontology.same_path(rel, ORGANIZER_PATH):
            raise ActionError(f"{rel} cannot be deleted")
        if not p.is_file():
            raise ActionError(f"no such file: {rel}")
        p.unlink()
        self._changed(rel)
        return f"deleted {rel}"
