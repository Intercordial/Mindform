#!/usr/bin/env python3
"""Send what a Mindform lived before its telemetry was on to the owner's telemetry, with the original times.

    python3 -I tools/backfill.py --home /mind --dry-run          # what would be sent: counts, time range, size
    python3 -I tools/backfill.py --home /mind                     # endpoint and token from the body's settings

Sources, all in the body:

    .mindform/logs/turns.jsonl      every turn: mindform.turn; the messages the kernel wrote (mindform.prompt) and the
                                    signals in them (mindform.signal, parsed back out of the prompt); the words said
                                    aloud (mindform.said: what `pb say` said; in a turn of before `pb say`, which
                                    has no `wrote`, the last piece the agent wrote)
    .mindform/claude/projects/      Claude Code's transcripts, the helpers' (subagents/) included: what the agent said
                                    (mindform.text), every tool call (mindform.tool_use) and what it returned
                                    (mindform.tool_result, long outputs read back from tool-results/), and the
                                    `pb emit`s among the calls (mindform.emit)

Thinking is not sent: it is not an exchange with the world, and the transcripts keep it.

The records use the event names and attributes of the kernel's live telemetry, with `backfill` set, and go to a
stream of their own (service.instance.id=backfill) in time order, so that Loki takes them whatever the live stream
holds. Running it again sends the same lines with the same times, which Loki drops as duplicates. Once the live
telemetry is on, give `--until` the time it began, or the turns since then are counted twice. Secrets from
`.mindform/secrets.env` are scrubbed as in the live telemetry.
"""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
import time
import tomllib
from collections import Counter
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIGNAL = re.compile(r"^── ([\w.-]+)/([\w.-]+) · (\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)$", re.M)
PERSISTED = re.compile(r"Full output saved to: (\S+)")


def stamp(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()


class Backfill:
    def __init__(self, home):
        self.home = Path(home)
        self.records = []  # (time, sequence, event, body, attrs, severity)
        self.sessions = []  # (start, end, id), from the transcripts

    def add(self, at, event, body, attrs, severity="INFO"):
        attrs = {k: v for k, v in attrs.items() if v is not None}
        self.records.append((at, len(self.records), event, body, {**attrs, "backfill": True}, severity))

    def session_at(self, at):
        for start, end, sid in self.sessions:
            if start - 5 <= at <= end + 5:
                return sid
        return None

    # -- the transcripts

    def transcripts(self):
        root = self.home / ".mindform" / "claude" / "projects"
        files = sorted(root.glob("*/*.jsonl")) + sorted(root.glob("*/*/subagents/*.jsonl"))
        for path in files:
            self.transcript(path, helper="subagents" in path.parts)

    def transcript(self, path, helper):
        tools, times, sid = {}, [], None
        with open(path, encoding="utf-8") as lines:
            for line in lines:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if entry.get("type") not in ("user", "assistant") or "timestamp" not in entry:
                    continue
                at, sid = stamp(entry["timestamp"]), entry.get("sessionId") or sid
                times.append(at)
                content = (entry.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue  # a message written to the agent: turns.jsonl has those, with the signals in them
                base = {"session.id": sid, "agent.helper": helper or None, "agent.agent_id": entry.get("agentId")}
                for block in content:
                    self.block(at, entry["type"], block, base, tools)
        if times and not helper and sid:
            self.sessions.append((min(times), max(times), sid))

    def block(self, at, role, block, base, tools):
        kind = block.get("type")
        if kind == "text" and block.get("text", "").strip():
            self.add(at, "mindform.text", block["text"], {**base, "agent.role": role})
        elif kind == "tool_use":
            tools[block.get("id")] = block
            attrs = {**base, "tool.name": block.get("name"), "tool.use_id": block.get("id")}
            self.add(at, "mindform.tool_use", json.dumps(block.get("input"), ensure_ascii=False), attrs)
        elif kind == "tool_result":
            content = block.get("content")
            if isinstance(content, list):
                content = "\n".join(c.get("text", "") if c.get("type") == "text" else json.dumps(c, ensure_ascii=False) for c in content)
            content = self.persisted(content or "")
            call = tools.get(block.get("tool_use_id")) or {}
            attrs = {**base, "tool.name": call.get("name"), "tool.use_id": block.get("tool_use_id"), "tool.is_error": bool(block.get("is_error"))}
            self.add(at, "mindform.tool_result", content, attrs, "ERROR" if block.get("is_error") else "INFO")
            if call.get("name") == "Bash":
                self.emits(at, (call.get("input") or {}).get("command", ""), content, base)

    def persisted(self, text):
        found = PERSISTED.search(text)
        if not found:
            return text
        given = found.group(1)
        candidates = [Path(given)]
        if "/.mindform/" in given:
            candidates.append(self.home / ".mindform" / given.split("/.mindform/", 1)[1])
        for path in candidates:
            if path.is_file():
                return path.read_text(errors="replace")
        return text

    def emits(self, at, command, result, base):
        """The `pb emit`s in a shell command, as far as the command shows them."""
        for found in re.finditer(r"\bpb\s+emit\s+([^\n;&|]*(?:'[^']*'|\"(?:[^\"\\]|\\.)*\")?[^\n;&|]*)", command):
            try:
                words = shlex.split(found.group(1))
            except ValueError:
                words = found.group(1).split()
            args = [w for w in words if not w.startswith("--")]
            if len(args) < 2:
                continue
            node, port = args[0], args[1]
            data = args[2] if len(args) > 2 else command  # from a file or standard input: the command shows how
            ok = f"sent to {node}/{port}" in result
            attrs = {**base, "emit.node": node, "emit.port": port, "emit.ok": ok, "emit.error": None if ok else result[:500]}
            self.add(at, "mindform.emit", data, attrs, "INFO" if ok else "WARN")

    # -- turns.jsonl

    def turns(self):
        path = self.home / ".mindform" / "logs" / "turns.jsonl"
        if not path.exists():
            return
        with open(path, encoding="utf-8") as lines:
            for line in lines:
                try:
                    turn = json.loads(line)
                except ValueError:
                    continue
                self.turn(turn)

    def turn(self, turn):
        end = datetime.fromisoformat(turn["time"]).timestamp()
        start = end - (turn.get("seconds") or 0)
        sid = self.session_at(start) or self.session_at(end)
        base = {"session.id": sid}
        kind = turn.get("kind", "awake")
        year = datetime.fromisoformat(turn["time"]).year
        for i, text in enumerate(turn.get("prompts") or []):
            at = start + i * 0.001
            self.add(at, "mindform.prompt", text, {**base, "prompt.kind": kind})
            for found, data in signals(text):
                node, output, month, day, hour, minute, second = found
                try:
                    when = datetime(year, int(month), int(day), int(hour), int(minute), int(second), tzinfo=datetime.fromisoformat(turn["time"]).tzinfo).timestamp()
                except ValueError:
                    when = at
                if when > end + 86400:  # a signal from December read in January
                    when = datetime.fromtimestamp(when).replace(year=year - 1).timestamp()
                self.add(when, "mindform.signal", data, {**base, "signal.node": node, "signal.output": output, "signal.parsed": True})
        if "wrote" in turn:  # since speaking is `pb say`: what the agent wrote, and apart from it what it said
            wrote, said = turn["wrote"] or [], turn.get("said") or []
        else:  # before: `said` held everything it wrote, and the last piece was said, unless in a dream
            wrote = turn.get("said") or []
            said = wrote[-1:] if turn.get("ok") and kind != "dream" else []
        tokens = {f"turn.tokens.{k}": v for k, v in (turn.get("tokens") or {}).items()}
        attrs = {**base, "turn.kind": kind, "turn.ok": turn.get("ok"), "turn.seconds": turn.get("seconds"), "turn.cost_usd": turn.get("cost_usd")}
        attrs.update({"turn.context_tokens": turn.get("context_tokens"), "turn.error": turn.get("error") or None, **tokens})
        attrs.update({"turn.prompts": len(turn.get("prompts") or []), "turn.wrote": len(wrote), "turn.said": len(said)})
        self.add(end, "mindform.turn", "\n\n".join(wrote), attrs, "INFO" if turn.get("ok") else "ERROR")
        for i, words in enumerate(said):  # when in the turn is not kept: in order, at its end
            self.add(end + 0.001 * (i + 1), "mindform.said", words, base)
        if not turn.get("ok"):
            self.add(end + 0.001, "mindform.failure", turn.get("error") or "", {**base, "failure.kind": "turn"}, "ERROR")

    def collect(self):
        self.transcripts()  # first: they tell which session a turn belonged to
        self.turns()
        self.records.sort(key=lambda r: (r[0], r[1]))
        return self.records


def signals(prompt):
    """The signals in a message the kernel wrote, as the template `signal` showed them: (header fields, data)."""
    found = list(SIGNAL.finditer(prompt))
    for i, match in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(prompt)
        yield match.groups(), prompt[match.end() :end].strip("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--home", default="/mind", type=Path, help="the body")
    parser.add_argument("--endpoint", help="default: telemetry.endpoint of the body's settings")
    parser.add_argument("--token-env", help="the secret that holds the token; default: telemetry.token_env")
    parser.add_argument("--dry-run", action="store_true", help="count what would be sent, send nothing")
    parser.add_argument("--until", help="only what happened before this ISO time: when the live telemetry began (its first mindform.boot)")
    parser.add_argument("--skip", type=int, default=0, help="leave out the first N events (to go on after a failure)")
    parser.add_argument("--batch", type=int, default=2000, help="records per request at most")
    parser.add_argument("--pause", type=float, default=1.5, help="seconds between requests (at most 4 MB each): Loki takes 4 MB/s per tenant by default")
    args = parser.parse_args()

    sys.path[:0] = [str(HERE.parent / "body" / "lib"), str(args.home / "lib")]
    import otlp

    with open(args.home / "mindform.toml", "rb") as handle:
        config = tomllib.load(handle)
    telemetry = config.get("telemetry", {})
    mind = config.get("mind", {}).get("name", "mind")
    secrets = otlp.load_secrets(args.home)

    found = Backfill(args.home).collect()
    if args.until:
        until = datetime.fromisoformat(args.until)
        until = (until if until.tzinfo else until.astimezone()).timestamp()
        found = [r for r in found if r[0] < until]
    found = found[args.skip :]
    scrub = otlp.Scrubber(secrets)
    out = []
    for at, _, event, body, attrs, severity in found:
        out.extend(otlp.records(event, body, attrs, at, severity, scrub))
    counts = Counter(r[2] for r in found)
    size = sum(len(json.dumps(r, ensure_ascii=False).encode()) for r in out)
    print(f"{len(found)} events, {len(out)} records, {size / 1e6:.1f} MB")
    for event, n in sorted(counts.items()):
        print(f"  {event:<24} {n}")
    if found:
        print(f"  from {datetime.fromtimestamp(found[0][0]):%Y-%m-%d %H:%M} to {datetime.fromtimestamp(found[-1][0]):%Y-%m-%d %H:%M}")
    if args.dry_run:
        return 0

    endpoint = args.endpoint or telemetry.get("endpoint")
    if not endpoint:
        sys.exit("no endpoint: give --endpoint or set telemetry.endpoint")
    token = secrets.get(args.token_env or telemetry.get("token_env") or "TELEMETRY_TOKEN", "")
    resource = {"service.name": "mindform", "service.namespace": mind, "service.instance.id": "backfill"}
    exporter = otlp.Exporter(endpoint, resource, token=token, scope="mindform.backfill", background=False)
    sent = 0
    for start in range(0, len(out), args.batch):
        batch = out[start : start + args.batch]
        for attempt in range(6):
            try:
                exporter.send(batch)
                break
            except Exception as exc:
                if attempt == 5 or isinstance(exc, otlp.Rejected):
                    sys.exit(f"stopped after {sent} of {len(out)} records: {exc}\ngo on with --skip {args.skip + events_in(out[:sent])}")
                time.sleep(2 ** attempt)
        sent += len(batch)
        print(f"\r{sent}/{len(out)}", end="", flush=True)
        time.sleep(args.pause)
    print("\ndone.")
    return 0


def events_in(records):
    """How many events the records begin (a long event is several records; going on from it sends it again whole)."""
    return sum(1 for r in records if not any(a["key"] == "chunk.index" and a["value"].get("intValue") != "0" for a in r["attributes"]))


if __name__ == "__main__":
    sys.exit(main())
