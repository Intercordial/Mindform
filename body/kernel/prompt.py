"""What the kernel says to the agent.

The words are the templates in `kernel/prompts/`. The kernel supplies only facts about the environment: a field
`{a.b}` in a template is replaced by the fact of that name. The facts are the settings of `mindform.toml` (for
example `{owner.name}`) and what `Mind.facts` adds (the time, the session, the connected nodes). A field that
names no fact is left as it is.

The kernel puts no memory into a prompt. What the mind remembers is in its files, and it reads them itself.
"""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path

PROMPTS = Path(__file__).parent / "prompts"
FIELD = re.compile(r"\{([a-z_]+(?:\.[a-z_0-9]+)*)\}")


def render(name, facts):
    """The template `name`, with its fields filled from the facts."""

    def fill(match):
        value = facts
        for key in match.group(1).split("."):
            if not isinstance(value, dict) or key not in value:
                return match.group(0)
            value = value[key]
        if isinstance(value, list):
            return ", ".join(str(item) for item in value)
        if isinstance(value, dict):
            return json.dumps(value, ensure_ascii=False)
        return str(value)

    return FIELD.sub(fill, (PROMPTS / f"{name}.md").read_text()).strip() + "\n"


def system(home, facts):
    """What a session carries in its system prompt: the template `system`, then every file of the identity
    layer `creed/identity/`, in name order."""
    parts = [render("system", facts).rstrip()]
    for path in sorted((Path(home) / "creed" / "identity").glob("*.md")):
        body = path.read_text().strip()
        if body:
            parts.append(f"## {path.relative_to(home)}\n\n{body}")
    return "\n\n".join(parts) + "\n"


def span(seconds):
    """How long ago, compactly: 45s ago, 12m ago, 5h12m ago, 3d4h ago; `never` for None."""
    if seconds is None:
        return "never"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s ago"
    if seconds < 3600:
        return f"{seconds // 60}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h{seconds % 3600 // 60}m ago"
    return f"{seconds // 86400}d{seconds % 86400 // 3600}h ago"


def signal(home, item, facts, when):
    """One pending signal, as the template `signal` shows it: where it came from, when, and its data."""
    data, kind = item.get("data"), item.get("type", "")
    major = kind.split("/")[0].strip().lower()
    if isinstance(data, str) and major == "text":
        body = data
    elif "json" in kind:
        body = json.dumps(data, ensure_ascii=False, indent=2)
    else:
        folder = Path(home) / "workspace" / "received"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{when:%Y%m%d-%H%M%S}-{item['node']}-{item['output']}.bin"
        path.write_bytes(base64.b64decode(data))
        body = f"({kind}, {path.stat().st_size} bytes, saved to {path.relative_to(home)})"
    fields = {"node": item["node"], "output": item["output"], "type": kind, "time": f"{when:%m-%d %H:%M:%S}", "data": body}
    # a signal the agent read in a turn that failed: the template `again` says so, in the header
    fields["again"] = " " + render("again", facts).strip() if item.get("shown") and (PROMPTS / "again.md").exists() else ""
    return render("signal", {**facts, **fields})
