"""The context organizer: synthesizes a mind's context for each wake.

The policy is data (`organizer.toml` in the mind's ontology), so a mind can
rewrite how its own context is assembled. The output is a list of segments
ordered stable -> semi -> dynamic, with cache breakpoints at tier ends.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from mindform.clock import Clock
from mindform.env.base import NAME_RE, WIRE_SEP, allowed_in
from mindform.env.compose import EMPTY, Composite
from mindform.history import History
from mindform.journal import Journal, redact
from mindform.llm.base import EffortTurn, LLMParams, Segment, Tier, ToolSpec, Turn, UserTurn, ordered
from mindform.module import Interface, Module, Requirement
from mindform.ontology import ORGANIZER_PATH, Ontology
from mindform.paths import assets_dir
from mindform.perception import Modality, Perception
from mindform.session import Session, SessionPolicy, reorganize_reason, segment_digest

log = logging.getLogger("mindform.organizer")

ORGANIZER = Interface("organizer", 1)

SOURCE_KINDS = ("asset", "file", "glob", "module", "diary", "history", "recall", "wake")
SOURCES = {
    "asset:constitution",
    "module:instructions",
    "module:observe",
    "diary:recent",
    "diary:today",
    "history:recent",
    "recall:notes",
    "wake:perceptions",
}
# Legacy source names (from when modules were called environments), normalized when a policy is parsed.
SOURCE_ALIASES = {"env:instructions": "module:instructions", "env:observe": "module:observe"}
TTLS = (None, "5m", "1h")
# Sources whose content changes every wake or comes from outside: never in the system prompt.
DYNAMIC_ONLY = {"wake:perceptions", "module:observe", "recall:notes", "diary:today"}
NOT_STABLE = {"history:recent"}
INT_PARAMS = {"min", "max", "days", "limit"}
# Providers allow four breakpoints per request. A one-shot activation uses the fourth as the tool loop's moving
# breakpoint. A conversation session needs two (an anchor before the current activation and the moving one), so
# from its second request on the Anthropic backend drops one of the first user message's breakpoints (a 5m one,
# else the earliest; the anchor's cache entry covers that prefix within the session).
MAX_BREAKPOINTS = 3
MAX_IMAGES = 3
STALE_FRAME_S = 180
CONSTITUTION = "asset:constitution"
PERCEPTIONS = "wake:perceptions"
SESSION_FLAGS = ("enabled", "new_day", "flush")
SESSION_BOUNDS = {"idle_minutes": (1, 1440), "max_tokens": (8000, 400000)}
INTERRUPT_TITLE = "New while I was acting"
MEANWHILE_KEY = "meanwhile"
MEANWHILE_TITLE = "While I was away from this conversation (my other wakes)"
MEANWHILE_MAX = 20  # at most this many other wakes are told


class PolicyError(ValueError):
    pass


class SourceSkipped(Exception):
    """A source that cannot be placed this wake (e.g. a module segment in a tier it does not allow): the segment is
    left out and the mind is told in the organizer note."""


def module_segment(source: str) -> tuple[str, str] | None:
    """`module:<module>/<segment>` -> (module, segment); None if `source` is not of that form."""
    kind, _, arg = source.partition(":")
    module, slash, segment = arg.partition("/")
    if kind != "module" or not slash:
        return None
    for name in (module, segment):
        if not NAME_RE.match(name) or WIRE_SEP in name:
            return None
    return module, segment


@dataclass(frozen=True)
class SegmentSpec:
    key: str
    tier: Tier
    source: str
    title: str | None = None
    max_chars: int | None = None
    truncate: str = "head"  # keep the head ("head") or the tail ("tail") when truncating
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Policy:
    version: int
    stable_ttl: str | None
    semi_ttl: str | None
    segments: tuple[SegmentSpec, ...]
    warnings: tuple[str, ...] = ()
    session: SessionPolicy = SessionPolicy()

    @property
    def perceptions_key(self) -> str:
        """The key of the segment that carries the perceptions (every policy has one)."""
        return next(sp.key for sp in self.segments if sp.source == PERCEPTIONS)


def parse_session(raw: Any) -> SessionPolicy:
    """The `[session]` table: absent means the defaults (sessions on). Raises PolicyError."""
    if raw is None:
        return SessionPolicy()
    if not isinstance(raw, dict):
        raise PolicyError("[session] must be a table")
    for k, v in raw.items():
        if k in SESSION_FLAGS:
            if not isinstance(v, bool):
                raise PolicyError(f"session.{k} must be true or false")
        elif k in SESSION_BOUNDS:
            lo, hi = SESSION_BOUNDS[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise PolicyError(f"session.{k} must be an integer from {lo} to {hi}")
        else:
            known = ", ".join((*SESSION_FLAGS, *SESSION_BOUNDS))
            raise PolicyError(f"session.{k} is not a setting (known: {known})")
    return SessionPolicy(**raw)


def parse_policy(text: str) -> Policy:
    """Parse and validate an organizer policy. Raises PolicyError."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PolicyError(f"invalid TOML: {exc}") from exc
    cache = data.get("cache", {}) or {}
    stable_ttl, semi_ttl = cache.get("stable_ttl"), cache.get("semi_ttl")
    for name, ttl in (("stable_ttl", stable_ttl), ("semi_ttl", semi_ttl)):
        if ttl not in TTLS:
            raise PolicyError(f"cache.{name} must be one of 5m, 1h or absent")
    if stable_ttl == "5m" and semi_ttl == "1h":
        raise PolicyError("a 1h cache breakpoint cannot follow a 5m one (stable_ttl=5m, semi_ttl=1h)")
    raw = data.get("segments")
    if not isinstance(raw, list) or not raw:
        raise PolicyError("policy needs a non-empty [[segments]] list")
    specs: list[SegmentSpec] = []
    keys: set[str] = set()
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            raise PolicyError(f"segment #{i} is not a table")
        key, tier, source = s.get("key"), s.get("tier"), s.get("source")
        source = SOURCE_ALIASES.get(source, source) if isinstance(source, str) else source
        if not key or not isinstance(key, str):
            raise PolicyError(f"segment #{i} has no key")
        if key in keys:
            raise PolicyError(f"duplicate segment key {key!r}")
        keys.add(key)
        try:
            tier_v = Tier(tier)
        except ValueError:
            raise PolicyError(f"segment {key!r}: tier must be stable, semi or dynamic") from None
        if not isinstance(source, str) or not _valid_source(source):
            raise PolicyError(f"segment {key!r}: unknown source {source!r}")
        mc = s.get("max_chars")
        if mc is not None and (not isinstance(mc, int) or mc <= 0):
            raise PolicyError(f"segment {key!r}: max_chars must be a positive integer")
        bp = s.get("breakpoint")
        if bp not in TTLS:
            raise PolicyError(f"segment {key!r}: breakpoint must be 5m or 1h")
        trunc = s.get("truncate", "head")
        if trunc not in ("head", "tail"):
            raise PolicyError(f"segment {key!r}: truncate must be head or tail")
        params = {k: v for k, v in s.items() if k not in ("key", "tier", "source", "title", "max_chars", "truncate")}
        for k in INT_PARAMS & params.keys():
            if not isinstance(params[k], int) or isinstance(params[k], bool) or params[k] <= 0:
                raise PolicyError(f"segment {key!r}: {k} must be a positive integer")
        if source == "history:recent" and params.get("min", 12) > params.get("max", 24):
            raise PolicyError(f"segment {key!r}: min must not exceed max")
        title = s.get("title")
        if title is not None and not isinstance(title, str):
            raise PolicyError(f"segment {key!r}: title must be a string")
        if source in DYNAMIC_ONLY and tier_v != Tier.DYNAMIC:
            raise PolicyError(f"segment {key!r}: {source} changes every wake and must be in the dynamic tier")
        if source in NOT_STABLE and tier_v == Tier.STABLE:
            raise PolicyError(f"segment {key!r}: {source} cannot be in the stable tier")
        if bp and tier_v == Tier.DYNAMIC:
            raise PolicyError(f"segment {key!r}: dynamic segments cannot carry a cache breakpoint")
        specs.append(SegmentSpec(key, tier_v, source, s.get("title"), mc, trunc, params))
    if not any(sp.source == PERCEPTIONS for sp in specs):
        raise PolicyError("policy must include a segment with source wake:perceptions")
    warnings: list[str] = []
    const = [sp for sp in specs if sp.source == CONSTITUTION]
    rest = [sp for sp in specs if sp.source != CONSTITUTION]
    if not const:
        warnings.append("asset:constitution was missing; it is always included first")
        const = [SegmentSpec("constitution", Tier.STABLE, CONSTITUTION)]
    elif specs[0].source != CONSTITUTION or const[0].tier != Tier.STABLE or len(const) > 1:
        warnings.append("asset:constitution must be the first stable segment; it was moved there")
    first = SegmentSpec(const[0].key, Tier.STABLE, CONSTITUTION)
    session = parse_session(data.get("session"))
    return Policy(int(data.get("version", 1)), stable_ttl, semi_ttl, (first, *rest), tuple(warnings), session)


def _valid_source(source: str) -> bool:
    if source in SOURCES or module_segment(source) is not None:
        return True
    kind, _, arg = source.partition(":")
    return kind in ("file", "glob") and bool(arg.strip())


def default_policy() -> Policy:
    return parse_policy((assets_dir() / "organizer.default.toml").read_text(encoding="utf-8"))


@dataclass
class WakeInput:
    wake_id: str
    perceptions: list[Perception]
    coalesced: dict[str, int] = field(default_factory=dict)  # stream -> perceptions merged away by overflow policy
    dropped: dict[str, int] = field(default_factory=dict)  # stream -> perceptions lost to overflow
    triggers: list[Perception] | None = None  # the perceptions that caused this wake (None: all of them)

    @property
    def causes(self) -> list[Perception]:
        """What woke the mind, as opposed to what was merely queued meanwhile: the basis of provenance checks."""
        return self.perceptions if self.triggers is None else self.triggers


class Organizer(Module):
    """A module of kind "organizer" over the kernel's services (ontology, history, clock) and all environments
    (`env*`). Built directly, `Organizer(ontology, env, history, clock)` takes what the bindings would give it."""

    kind = "organizer"
    name = "organizer"
    provides = (ORGANIZER,)
    requires = (Requirement("kernel.services", 1), Requirement("env", 1, many=True))

    def __init__(
        self,
        ontology: Ontology | None = None,
        env: Composite | None = None,
        history: History | None = None,
        clock: Clock | None = None,
    ) -> None:
        super().__init__()
        self.ontology: Ontology = ontology  # type: ignore[assignment]  # None until bound to a kernel
        self.env: Composite = env if env is not None else EMPTY
        self.history: History = history  # type: ignore[assignment]
        self.clock: Clock = clock  # type: ignore[assignment]
        self._last_good: Policy | None = None
        self.policy_problem: str | None = None
        # stable/semi segment key -> {"digest", "renders", "changes"}: how often each cached segment changes
        self.churn: dict[str, dict[str, Any]] = {}
        self.session: Session | None = None  # the conversation session (interactive route), in memory only
        self.reorganize_requested: str | None = None  # set through context@1; the next conversation starts anew
        self._journal: Journal | None = None

    def bind(self, name: str, provider: Module | list[Module] | None) -> None:
        super().bind(name, provider)
        if name == "kernel.services" and provider is not None:
            self.ontology, self.history, self.clock = provider.ontology, provider.history, provider.clock  # type: ignore[attr-defined]
            self._journal = provider.journal  # type: ignore[attr-defined]
        elif name == "env":
            self.env = Composite.view(provider if isinstance(provider, list) else [])

    # ---- reorganization requests (what the kernel's context@1 forwards) ----------
    def request_reorganize(self, reason: str) -> None:
        """Ask for a fresh context: the next conversational activation reorganizes instead of continuing."""
        self.reorganize_requested = reason
        if self._journal is not None:
            self._journal.event("reorganize_requested", reason=reason)

    def session_info(self) -> dict[str, Any] | None:
        return self.session.info() if self.session is not None else None

    # ---- conversation sessions (docs/design/R1.md section 4) ------------------------
    def begin_activation(
        self,
        fresh: list[Segment],
        policy: Policy,
        *,
        backend: str,
        encoding: str,
        tools: list[ToolSpec],
        params: LLMParams,
        now: float,
        flush: bool = False,
    ) -> tuple[Session, str | None, dict[str, Any]]:
        """The session a conversation activation runs in, why it is new (None: continued), and the run_wake
        arguments for it. `fresh` is the context organized just now (after the codec); `backend` is the model's
        label. A flush continues the current session whatever its size."""
        fresh_session = Session.begin(
            backend=backend,
            codec=encoding,
            params=params,
            segments=fresh,
            tools=tools,
            policy_text=self.ontology.read_or(ORGANIZER_PATH),
            day=self.clock.local(now).date().isoformat(),
            now=now,
        )
        current = self.session
        reason = None
        if not (flush and current is not None):
            reason = reorganize_reason(current, fresh_session, policy.session, self.reorganize_requested)
        if reason is not None or current is None:
            self.session = fresh_session
            self.reorganize_requested = None
            return fresh_session, reason, {"anchor": True}
        first: list[Turn] = []
        if not flush and params.effort and params.effort != current.current_effort:
            first.append(EffortTurn(params.effort))  # e.g. typed after spoken: the cached prefix stays valid
            current.current_effort = params.effort
        meanwhile = self.meanwhile(current.last_active)
        first.append(UserTurn(session_delta(fresh, policy, current.shown, meanwhile)))
        run = {"segments": current.segments, "params": current.pin(params), "prefix": current.turns, "first": first}
        return current, None, {**run, "anchor": True}

    def end_session(self) -> None:
        """Conversation sessions are off (the policy says so): drop any session."""
        self.session = None

    # ---- policy ------------------------------------------------------------
    def policy(self) -> Policy:
        self.policy_problem = None
        try:
            pol = parse_policy(self.ontology.read(ORGANIZER_PATH))
        except Exception as exc:  # noqa: BLE001 - any failure falls back
            fallback = self._last_good or default_policy()
            self.policy_problem = f"organizer.toml could not be used ({exc}); using the last good policy"
            log.warning(self.policy_problem)
            return fallback
        if pol.warnings:
            self.policy_problem = "; ".join(pol.warnings)
        self._last_good = pol
        return pol

    @property
    def last_policy(self) -> Policy | None:
        """The policy in force at the last organization (None before the first); reading it has no side effects."""
        return self._last_good

    # ---- synthesis -----------------------------------------------------------
    def organize(self, wake: WakeInput, policy: Policy | None = None, *, count: bool | None = None) -> list[Segment]:
        """The context of a wake (`policy` overrides organizer.toml, e.g. for a dry run of a new design). Churn is
        counted for the mind's own wakes: by default only when no policy is passed (a dry run passes one)."""
        pol = policy or self.policy()
        count = policy is None if count is None else count
        built: list[tuple[SegmentSpec, str]] = []
        problems: list[str] = []
        for spec in pol.segments:
            try:
                body = self._source(spec, wake)
            except SourceSkipped as exc:
                problems.append(f"segment {spec.key} was left out: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 - one broken source must not break the wake
                log.warning("segment %s failed: %s", spec.key, exc)
                problems.append(f"segment {spec.key} could not be built ({type(exc).__name__}: {exc})")
                continue
            start = len(built)
            if isinstance(body, list):  # multi-part source: one segment per part, title on the first
                for i, (sub, text) in enumerate(body):
                    sub_spec = SegmentSpec(f"{spec.key}/{sub}", spec.tier, spec.source)
                    head = f"# {spec.title}\n\n" if spec.title and i == 0 else ""
                    built.append((sub_spec, head + text.rstrip("\n")))
            elif body is not None and body.strip():
                body = _truncate(body.rstrip("\n"), spec.max_chars, spec.truncate)
                content = f"# {spec.title}\n\n{body}" if spec.title else body
                built.append((spec, content))
            if count and spec.tier != Tier.DYNAMIC:
                self._count(spec.key, [content for _, content in built[start:]])
        if self.policy_problem or problems:
            text = "; ".join(([self.policy_problem] if self.policy_problem else []) + problems)
            note = SegmentSpec("organizer_note", Tier.DYNAMIC, "wake:perceptions")
            built.insert(len(built) - 1 if built else 0, (note, f"# Note about my organizer\n\n{text}"))
        built = [(spec, redact(content)) for spec, content in built]
        images = self._images(wake)
        segs = ordered(
            [
                Segment(
                    spec.tier,
                    spec.key,
                    content,
                    spec.params.get("breakpoint"),
                    images if spec.source == PERCEPTIONS and spec.key != "organizer_note" else (),
                )
                for spec, content in built
            ]
        )
        return _place_breakpoints(segs, pol)

    def _count(self, key: str, contents: list[str]) -> None:
        """Churn of a cached segment (all parts of a multi-part one together; absent counts as empty)."""
        digest = hashlib.sha256("\x00".join(contents).encode("utf-8")).hexdigest()[:16]
        entry = self.churn.get(key)
        if entry is None:
            self.churn[key] = {"digest": digest, "renders": 1, "changes": 0}
            return
        entry["renders"] += 1
        if entry["digest"] != digest:
            entry["digest"] = digest
            entry["changes"] += 1

    def _module_segment(self, spec: SegmentSpec, module: str, name: str) -> str | None:
        """A segment a module declares; skipped silently while the module is not attached (hot-plug)."""
        m = self.env.get(module)
        if m is None:
            return None
        decl = next((d for d in m.segments() if d.name == name), None)
        if decl is None:
            have = ", ".join(d.name for d in m.segments()) or "none"
            raise SourceSkipped(f"module {module} has no segment {name!r} (its segments: {have})")
        if not allowed_in(decl.tier, spec.tier):
            raise SourceSkipped(
                f"{module}/{name} may only be placed in the {decl.tier} tier or a less stable one, not {spec.tier}"
            )
        out = decl.render()
        if out is not None and not isinstance(out, str):
            raise TypeError(f"{module}/{name} rendered {type(out).__name__}, not text")
        return out

    def interruption(self, wake: WakeInput, policy: Policy | None = None) -> Segment:
        """Perceptions delivered in the middle of an activation: one dynamic segment with the key (and length cap)
        of the policy's perceptions segment, so `LLMRequest.latest` finds the newest perceptions."""
        pol = policy or self._last_good or default_policy()
        spec = next(sp for sp in pol.segments if sp.source == PERCEPTIONS)
        body = _truncate(self._perceptions(wake, since="while I was acting"), spec.max_chars, spec.truncate)
        return Segment(Tier.DYNAMIC, spec.key, redact(f"# {INTERRUPT_TITLE}\n\n{body}"), None, self._images(wake))

    def meanwhile(self, since: float) -> Segment | None:
        """My other (non-conversation) wakes that started at or after `since`, for a session's next activation."""
        eps = [ep for ep in self.history.all() if ep["started"] >= since and ep.get("route") != "interactive"]
        if not eps:
            return None
        shown = eps[-MEANWHILE_MAX:]
        lines = [f"({len(eps) - len(shown)} earlier wakes not shown)"] if len(eps) > len(shown) else []
        lines += [render_episode(ep, self.clock) for ep in shown]
        return Segment(Tier.DYNAMIC, MEANWHILE_KEY, redact(f"# {MEANWHILE_TITLE}\n\n" + "\n".join(lines)))

    def _images(self, wake: WakeInput) -> tuple[dict[str, str], ...]:
        """Pictures carried by this wake's perceptions (newest last, at most MAX_IMAGES), as image blocks."""
        out = []
        now = self.clock.now()
        for p in wake.perceptions:
            path = p.payload.get("image_path")
            if p.modality != Modality.IMAGE or not path:
                continue
            if p.stream == "frame" and now - p.ts > STALE_FRAME_S:  # an old observation frame is described, not shown
                continue
            try:
                data = Path(path).read_bytes()
            except OSError:
                continue
            out.append(
                {"media_type": p.payload.get("media_type", "image/jpeg"), "data": base64.b64encode(data).decode()}
            )
        return tuple(out[-MAX_IMAGES:])

    def _source(self, spec: SegmentSpec, wake: WakeInput) -> str | list[tuple[str, str]] | None:
        src = spec.source
        kind, _, arg = src.partition(":")
        if src == CONSTITUTION:
            return (assets_dir() / "constitution.md").read_text(encoding="utf-8")
        if kind == "file":
            return self.ontology.read_or(arg)
        if kind == "glob":
            parts = []
            limit = int(spec.params.get("limit", 50))
            for p in self.ontology.files(arg)[:limit]:
                parts.append(f"## {self.ontology.relpath(p)}\n\n{p.read_text(encoding='utf-8').rstrip()}")
            return "\n\n".join(parts)
        if src == "module:instructions":
            return "\n\n".join(f"## {name}\n\n{text.strip()}" for name, text in self.env.instructions())
        if src == "module:observe":
            return "\n\n".join(f"## {name}\n\n{text.strip()}" for name, text in self.env.observe())
        if (ms := module_segment(src)) is not None:
            return self._module_segment(spec, *ms)
        if src == "diary:recent":
            return self._diary_recent(int(spec.params.get("days", 3)))
        if src == "diary:today":
            return self.ontology.read_or(diary_path(self.clock.local()))
        if src == "history:recent":
            return self._history(int(spec.params.get("min", 12)), int(spec.params.get("max", 24)))
        if src == "recall:notes":
            return self._recall(wake, int(spec.params.get("limit", 3)))
        if src == PERCEPTIONS:
            return self._perceptions(wake)
        raise PolicyError(f"unknown source {src}")

    def _diary_recent(self, days: int) -> str:
        today = self.clock.local().date()
        files = [p for p in self.ontology.files("memory/episodic/**/*.md") if p.stem < today.isoformat()]
        parts = [f"## {p.stem}\n\n{p.read_text(encoding='utf-8').rstrip()}" for p in files[-days:]]
        return "\n\n".join(parts)

    def _history(self, lo: int, hi: int) -> list[tuple[str, str]]:
        """One part per episode, in an anchored window: between `lo` and `hi` episodes are shown and the window
        start only moves in jumps of (hi - lo), so most wakes merely append one part. Together with absolute
        timestamps this keeps the earlier parts byte-identical, which makes the history incrementally cacheable."""
        eps = self.history.all()
        n = len(eps)
        step = max(1, hi - lo)
        start = max(0, ((n - lo) // step) * step) if n > lo else 0
        return [(ep["wake_id"], render_episode(ep, self.clock)) for ep in eps[start:]]

    def _recall(self, wake: WakeInput, limit: int) -> str:
        query = " ".join(p.text for p in wake.perceptions if p.text)[:2000]
        terms = set(sorted(query_terms(query))[:60])
        if not terms:
            return ""
        scored = []
        for p in self.ontology.files("memory/notes/**/*.md"):
            text = p.read_text(encoding="utf-8")
            low = text.lower()
            score = sum(1 for t in terms if t in low)
            if score:
                scored.append((-score, self.ontology.relpath(p), text))
        scored.sort()
        return "\n\n".join(f"## {rel}\n\n{_truncate(text.rstrip(), 1500, 'head')}" for _, rel, text in scored[:limit])

    def _perceptions(self, wake: WakeInput, since: str = "since my last wake") -> str:
        n = len(wake.perceptions)
        out = [f"{n} perception{'s' if n != 1 else ''} {since}:"]
        for p in sorted(wake.perceptions, key=lambda p: p.ts):
            out.append("- " + render_perception(p, self.clock))
        for stream, k in sorted(wake.coalesced.items()):
            if k:
                out.append(f"({stream}: {k} more merged into the latest one while I was busy)")
        for stream, k in sorted(wake.dropped.items()):
            if k:
                out.append(f"(warning: {k} {stream} perceptions were dropped because the buffer was full)")
        return "\n".join(out)


def session_delta(
    fresh: list[Segment], policy: Policy, shown: dict[str, str], meanwhile: Segment | None = None
) -> list[Segment]:
    """What a session's next activation is told (the content of its UserTurn), in policy order: the dynamic segments
    of `fresh` whose content changed since they were last shown (`shown` is updated), the perceptions always, and
    `meanwhile` (my other wakes) right before them. Stable and semi segments are never re-sent."""
    key = policy.perceptions_key
    out: list[Segment] = []
    for seg in fresh:
        if seg.tier != Tier.DYNAMIC:
            continue
        if seg.key == key:
            out += [meanwhile, seg] if meanwhile else [seg]
            meanwhile = None
            continue
        d = segment_digest(seg)
        if shown.get(seg.key) != d:
            shown[seg.key] = d
            out.append(seg)
    return out + ([meanwhile] if meanwhile else [])


# ---- rendering helpers ---------------------------------------------------------


def diary_path(day: datetime) -> str:
    return f"memory/episodic/{day:%Y}/{day:%m}/{day:%Y-%m-%d}.md"


TRUSTED = ("owner", "system")
QUOTE_OPEN, QUOTE_CLOSE = "«", "»"
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def one_line(text: str, limit: int) -> str:
    """Collapse text to a single line (newlines shown as ⏎), drop control characters and quote marks, cap length."""
    text = _CTRL.sub(" ", str(text)).replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ⏎ ")
    text = text.replace(QUOTE_OPEN, "‹").replace(QUOTE_CLOSE, "›")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def quoted(text: str, trust: str, limit_trusted: int = 8000, limit_other: int = 2000) -> str:
    """Render perception text as quoted single-line data, so it can never pose as another perception line."""
    return QUOTE_OPEN + one_line(text, limit_trusted if trust in TRUSTED else limit_other) + QUOTE_CLOSE


def render_perception(p: Perception, clock: Clock) -> str:
    t = clock.local(p.ts).strftime("%H:%M:%S")
    who = p.payload.get("sender_name") or p.payload.get("sender")
    origin = f"from {one_line(who, 40)} ({p.trust})" if who else f"({p.trust})"
    body = p.text or json.dumps({k: v for k, v in p.payload.items() if k != "text"}, ensure_ascii=False, sort_keys=True)
    extra = p.payload.get("note_for_mind")
    if p.stream == "frame" and clock.now() - p.ts > STALE_FRAME_S:
        extra = f"this frame is {int((clock.now() - p.ts) // 60)} minutes old and is not shown; it is not the present"
    line = f"[{t}] {p.source}.{p.stream} {origin}: {quoted(body, str(p.trust))}"
    return line + (f" — {one_line(extra, 300)}" if extra else "")


def _clip(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def render_episode(ep: dict[str, Any], clock: Clock) -> str:
    """Render one past wake. Must be deterministic (no relative times): it sits in a cached prefix."""
    t = clock.local(ep["started"]).strftime("%Y-%m-%d %H:%M")
    streams: dict[str, int] = {}
    for p in ep["perceptions"]:
        q = f"{p['source']}.{p['stream']}"
        streams[q] = streams.get(q, 0) + 1
    woke = ", ".join(f"{q}×{k}" if k > 1 else q for q, k in sorted(streams.items()))
    lines = [f"- {t} · woke by {woke or 'nothing'} ({ep['route']})"]
    for p in ep["perceptions"]:
        text = p["payload"].get("text")
        if text and p["stream"] != "heartbeat":
            who = one_line(p["payload"].get("sender_name") or p["payload"].get("sender") or p["source"], 40)
            body = QUOTE_OPEN + one_line(_clip(text, 300), 300) + QUOTE_CLOSE
            note = p["payload"].get("note_for_mind")  # e.g. what the owner pointed at while saying it (R-4)
            body += f" — {one_line(_clip(note, 240), 240)}" if note else ""
            lines.append(f"    · {who} ({p['trust']}) via {p['source']}.{p['stream']}: {body}")
    for th in ep.get("thoughts", [])[:1]:
        if th.strip():
            lines.append(f"    · I thought: {_clip(th, 160)}")
    for a in ep["actions"]:
        args = a["args"]
        spoken = args.get("text") or args.get("entry")
        if spoken:
            desc = _clip(spoken, 400)
        else:
            shown = {k: (_clip(v, 60) if isinstance(v, str) else v) for k, v in args.items() if k != "content"}
            desc = json.dumps(shown, ensure_ascii=False, sort_keys=True)
        status = f" (failed: {_clip(a['result'], 120)})" if a.get("is_error") else ""
        lines.append(f"    · I did {a['name']}: {desc}{status}")
    if ep.get("error"):
        lines.append(f"    · (this wake ended with an error: {_clip(ep['error'], 160)})")
    return "\n".join(lines)


_ASCII_WORD = re.compile(r"[a-z0-9][a-z0-9_\-]{2,}")
_CJK = re.compile(r"[぀-ヿ㐀-鿿豈-﫿]+")
_STOP = {"the", "and", "you", "for", "are", "this", "that", "what", "with", "have"}


def query_terms(text: str) -> set[str]:
    low = text.lower()
    terms = {w for w in _ASCII_WORD.findall(low) if w not in _STOP}
    for run in _CJK.findall(low):
        if len(run) == 1:
            continue
        terms.update(run[i : i + 2] for i in range(len(run) - 1))
    return terms


def _truncate(text: str, max_chars: int | None, mode: str) -> str:
    if not max_chars or len(text) <= max_chars:
        return text
    if mode == "tail":
        return "…(earlier part omitted)\n" + text[-max_chars:]
    return text[:max_chars] + "\n…(rest omitted)"


def _place_breakpoints(segs: list[Segment], pol: Policy) -> list[Segment]:
    """Add tier-end breakpoints (from [cache]) to explicit per-segment ones, keeping at most MAX_BREAKPOINTS (one
    of the provider's four is left for the tool loop). A 1h breakpoint may not follow a 5m one, so after the first
    5m every later breakpoint is downgraded to 5m."""
    last_idx: dict[Tier, int] = {}
    for i, s in enumerate(segs):
        last_idx[s.tier] = i
    ttls = [s.cache_ttl if s.tier != Tier.DYNAMIC else None for s in segs]
    for tier, ttl in ((Tier.STABLE, pol.stable_ttl), (Tier.SEMI, pol.semi_ttl)):
        if ttl and tier in last_idx and not ttls[last_idx[tier]]:
            ttls[last_idx[tier]] = ttl
    tier_ends = {last_idx[t] for t in (Tier.STABLE, Tier.SEMI) if t in last_idx}
    marked = [i for i, t in enumerate(ttls) if t]
    for i in [i for i in marked if i not in tier_ends][: max(0, len(marked) - MAX_BREAKPOINTS)]:
        ttls[i] = None
    seen_5m = False
    out = []
    for s, ttl in zip(segs, ttls, strict=True):
        if ttl == "5m":
            seen_5m = True
        elif ttl == "1h" and seen_5m:
            ttl = "5m"
        out.append(Segment(s.tier, s.key, s.content, ttl, s.images))
    return out
