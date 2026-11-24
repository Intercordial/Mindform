"""The words the kernel says to the agent: the identity layer of a session, and the text of each turn.

The templates are the files in `kernel/prompts/`; `{name}` fields are filled in here.
"""

from __future__ import annotations

import base64
import json
import time
from datetime import datetime
from pathlib import Path

PROMPTS = Path(__file__).parent / "prompts"
WEEKDAYS = "一二三四五六日"
IDENTITY_LIMIT = 60_000


def template(file, /, **fields):
    text = (PROMPTS / f"{file}.md").read_text()
    for key, value in fields.items():
        text = text.replace("{" + key + "}", str(value))
    return text.strip() + "\n"


def identity(home, born):
    """The identity layer: every file of `creed/identity/`, in name order. Before birth, the seed."""
    parts = []
    folder = Path(home) / "creed" / "identity"
    for path in sorted(folder.glob("*.md")):
        if born and path.name == "seed.md" and len(list(folder.glob("*.md"))) > 1:
            continue
        body = path.read_text().strip()
        if body:
            parts.append(f"## {path.relative_to(home)}\n\n{body}")
    text = template("identity").rstrip() + "\n\n" + "\n\n".join(parts) + "\n"
    return text[:IDENTITY_LIMIT]


def ago(seconds):
    seconds = int(seconds)
    if seconds < 90:
        return f"{seconds} 秒"
    if seconds < 5400:
        return f"{seconds // 60} 分钟"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} 小时"
    return f"{seconds // 86400} 天"


def since(iso):
    if not iso:
        return None
    return time.time() - datetime.fromisoformat(iso).timestamp()


def header(now, state, console_present, context_limit):
    """The first line of every turn: the time, and how long since the last turn and the last dream."""
    parts = [f"{now:%Y-%m-%d %H:%M} 周{WEEKDAYS[now.weekday()]}"]
    last_turn, last_dream = since(state["last_turn"]), since(state["last_dream"])
    if last_turn is not None:
        parts.append(f"距上次醒着 {ago(last_turn)}")
    parts.append(f"距上次做梦 {ago(last_dream)}" if last_dream is not None else "还没有做过梦")
    session = state["session"] or {}
    if session.get("context_tokens"):
        parts.append(f"上下文 {session['context_tokens'] // 1000}k/{context_limit // 1000}k")
    parts.append("控制台有人" if console_present else "控制台没有人")
    return "[" + " · ".join(parts) + "]"


def render_signal(home, item, owner_addresses, zone):
    """One pending signal, as the agent reads it."""
    when = datetime.fromtimestamp(item.get("time") or item["received"], zone)
    data, kind = item.get("data"), item.get("type", "")
    who = ""
    sender = data.get("sender") if isinstance(data, dict) else None
    if item["node"] == "console" or (isinstance(sender, str) and sender.lower() in owner_addresses):
        who = " · 来自主人"
    elif sender:
        who = " · 来自他人"
    line = f"── {item['node']}/{item['output']}{who} · {when:%m-%d %H:%M:%S}"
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
        body = f"（{kind}，{path.stat().st_size} 字节，已存到 {path.relative_to(home)}）"
    return f"{line}\n{body}"


def morning(home, state):
    """What a new session is told first: the last entry of the timeline, and what the memory holds."""
    home = Path(home)
    lines = [template("morning" if state["dreams"] else "firstwake", dreams=state["dreams"]).rstrip()]
    entries = sorted((home / "creed" / "episodic").rglob("*.md"))
    entries = [path for path in entries if path.name != "README.md"]
    if entries:
        last = entries[-1]
        lines.append(f"\n### 时间线的最后一页：{last.relative_to(home)}\n\n{last.read_text().strip()[-6000:]}")
    for layer, title in (("semantic", "语义记忆"), ("procedural", "程序记忆")):
        files = [p for p in sorted((home / "creed" / layer).rglob("*.md")) if p.name != "README.md"]
        if files:
            listing = "\n".join(f"- {p.relative_to(home)}：{_first_line(p)}" for p in files)
            lines.append(f"\n### {title}里有\n\n{listing}")
    return "\n".join(lines) + "\n"


def _first_line(path):
    for line in path.read_text().splitlines():
        line = line.strip().lstrip("#").strip()
        if line and not line.startswith("<!--"):
            return line[:80]
    return ""
