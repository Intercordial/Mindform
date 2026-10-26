"""Wire encodings of environment actions ("codecs").

Inside Mindform an action call is always deep: a qualified name "env.action"
plus a JSON object of arguments, checked against the action's JSON schema. A
codec decides how calls travel over the provider's tool-use interface:

- `native` (the shallow embedding): one provider tool per action, named
  `env__action`, whose input schema is the action's schema.
- `meta` (the deep embedding): one constant tool `call(code: str)`. The code is
  Python call syntax, `world.say(text="hi", tone="cheerful")`, one call per
  line; it is parsed with `ast` and only literal arguments are accepted. The
  signatures of all actions are rendered as Python-like stubs into one stable
  context segment, so plugging environments in or out changes that segment but
  never the tool array.

Both codecs decode a provider tool call into a list of `Call`s; the harness
type-checks every call with `schema_check` before running anything.
"""

from __future__ import annotations

import ast
import difflib
import json
import keyword
import math
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from mindform.env.base import WIRE_SEP, ActionSpec, from_wire, to_wire
from mindform.env.compose import Composite
from mindform.llm.base import Segment, Tier, ToolCall, ToolSpec
from mindform.module import Interface, Module
from mindform.schema_check import show, validate

META_TOOL = "call"
MAX_CALLS = 16
MAX_CODE_CHARS = 20_000
MAX_PROBLEMS = 8
SEGMENT_KEY = "actions"
NOTHING_RAN = "Nothing was executed."

# Keywords that strict tool use does not accept in input schemas; the native codec moves them into the
# description (the harness still enforces them with schema_check before running the action).
STRICT_UNSUPPORTED = (
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
)
_NESTED_ONE = ("items", "additionalProperties", "not")
_NESTED_MANY = ("anyOf", "allOf", "oneOf")
_NESTED_MAP = ("properties", "$defs", "definitions")


@dataclass(frozen=True)
class Call:
    """One action call in the internal (deep) representation."""

    name: str  # qualified, "env.action"
    args: dict[str, Any]


@dataclass(frozen=True)
class CodecError:
    """A provider tool call that could not be decoded; nothing of it is executed."""

    message: str


@dataclass(frozen=True)
class Outcome:
    """What happened to one decoded call: its result, or None when it was not executed."""

    call: Call
    content: str | None
    is_error: bool = False


@runtime_checkable
class Codec(Protocol):
    """A codec is a module of kind "codec" (the `codec v1` interface); a mind has one, named `codec`."""

    encoding: str  # "native" | "meta"

    def tools(self, env: Composite) -> list[ToolSpec]: ...

    def segments(self, env: Composite) -> list[Segment]: ...

    def decode(self, call: ToolCall, env: Composite | None = None) -> list[Call] | CodecError: ...

    def render_results(self, outcomes: list[Outcome]) -> str: ...

    def render_rejected(self, calls: list[Call], problems: list[tuple[int, str]]) -> str: ...


CODEC = Interface("codec", 1, Codec)


# ---- schema helpers ------------------------------------------------------------------------------------


def constraint_notes(schema: dict[str, Any]) -> list[str]:
    return [f"{k} {show(schema[k])}" for k in STRICT_UNSUPPORTED if k in schema]


def wire_schema(schema: Any) -> Any:
    """A copy of `schema` without the keywords strict tool use rejects; they are noted in the description."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k in STRICT_UNSUPPORTED:
            continue
        if k in _NESTED_MAP and isinstance(v, dict):
            out[k] = {name: wire_schema(s) for name, s in v.items()}
        elif k in _NESTED_ONE:
            out[k] = wire_schema(v)
        elif k in _NESTED_MANY and isinstance(v, list):
            out[k] = [wire_schema(s) for s in v]
        else:
            out[k] = v
    notes = constraint_notes(schema)
    if notes:
        desc = out.get("description")
        out["description"] = (f"{desc} " if desc else "") + f"({', '.join(notes)})"
    return out


def param_order(schema: dict[str, Any]) -> list[str]:
    """Parameter order of an action: required ones first, then optional ones, each in schema property order.

    This is the order the signature stubs show and the order positional arguments bind to."""
    props = schema.get("properties") or {}
    required = [n for n in schema.get("required") or [] if isinstance(n, str)]
    req_set = set(required)
    first = [n for n in props if n in req_set] + [n for n in required if n not in props]
    return first + [n for n in props if n not in req_set]


def _lit(v: Any) -> str:
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if v is None or isinstance(v, bool | int | float):
        return repr(v)
    return json.dumps(v, ensure_ascii=False, sort_keys=True)


_SCALARS = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "null": "None"}


def render_type(schema: Any) -> str:
    """A Python-like type for a JSON schema: str, int, Literal["a", "b"], list[str], {"k": int, "o"?: str}."""
    if not isinstance(schema, dict):
        return "Any"
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return f"Literal[{', '.join(_lit(v) for v in enum)}]"
    t = schema.get("type")
    names = [t] if isinstance(t, str) else [n for n in (t or []) if isinstance(n, str)]
    if not names:
        return "Any"
    parts: list[str] = []
    for n in names:
        if n in _SCALARS:
            part = _SCALARS[n]
        elif n == "array":
            part = f"list[{render_type(schema['items'])}]" if isinstance(schema.get("items"), dict) else "list"
        elif n == "object":
            props = schema.get("properties")
            if isinstance(props, dict) and props:
                req = set(schema.get("required") or [])
                fields = [f"{_lit(k)}{'' if k in req else '?'}: {render_type(v)}" for k, v in props.items()]
                part = "{" + ", ".join(fields) + "}"
            else:
                part = "dict"
        else:
            part = "Any"
        if part not in parts:
            parts.append(part)
    return " | ".join(parts)


def _py(name: str) -> str:
    """A name as written in meta code: Python keywords get a trailing underscore (`x.import_()`)."""
    return f"{name}_" if keyword.iskeyword(name) else name


def _unpy(name: str) -> str:
    return name[:-1] if name.endswith("_") and keyword.iskeyword(name[:-1]) else name


def signature(qualified: str, spec: ActionSpec) -> str:
    """The stub of one action: the signature line, then its description and parameter notes indented."""
    env, _, action = qualified.partition(".")
    props = spec.params.get("properties") or {}
    required = set(spec.params.get("required") or [])
    params = []
    docs = []
    for n in param_order(spec.params):
        p = props.get(n, {})
        params.append(f"{n}: {render_type(p)}" + ("" if n in required else " = ..."))
        note = " ".join(x for x in (p.get("description", "").strip(), _paren(constraint_notes(p))) if x)
        if note:
            docs.append(f"{n}: {note}")
    lines = [f"{_py(env)}.{_py(action)}({', '.join(params)}) -> str"]
    lines += [f"    {line}".rstrip() for line in spec.description.strip().splitlines()]
    lines += [f"    {d}" for d in docs]
    return "\n".join(lines)


def _paren(notes: list[str]) -> str:
    return f"({', '.join(notes)})" if notes else ""


# ---- native ----------------------------------------------------------------------------------------------


class NativeCodec(Module):
    """One provider tool per action (`env__action`); the shallow embedding."""

    kind = "codec"
    name = "codec"  # the instance name in a mind: a change of codec replaces this member
    provides = (CODEC,)
    encoding = "native"

    def tools(self, env: Composite) -> list[ToolSpec]:
        """Tools in deterministic (sorted) order, so the cached prefix stays stable."""
        return [
            ToolSpec(name=to_wire(q), description=spec.description, input_schema=wire_schema(spec.params))
            for q, (_, spec) in env.actions().items()
        ]

    def segments(self, env: Composite) -> list[Segment]:
        return []

    def decode(self, call: ToolCall, env: Composite | None = None) -> list[Call] | CodecError:
        return [Call(from_wire(call.name), dict(call.args))]

    def render_results(self, outcomes: list[Outcome]) -> str:
        return "\n".join(o.content or "" for o in outcomes)

    def render_rejected(self, calls: list[Call], problems: list[tuple[int, str]]) -> str:
        return "\n".join(msg for _, msg in problems) + ". Nothing was executed; fix the arguments and call again."


# ---- meta ------------------------------------------------------------------------------------------------

META_DESCRIPTION = f"""\
Run actions in your environments. `code` holds one or more calls in Python call syntax, one per line:
    world.say(text="Hello!", tone="cheerful")
    world.move_to("desk")
The actions and their signatures are listed under "Actions" in your instructions.
- Arguments must be literals: strings, numbers, true/false, null, lists and dicts (True/False/None work too). \
No variables, expressions, nested calls or f-strings.
- Positional arguments bind in the order of the signature. Parameters shown as `= ...` are optional: leave them \
out rather than writing `...`. Dict keys marked `?` are optional.
- All calls are type-checked first; if one is wrong, nothing runs. Then they run in order and the first failure \
stops the rest. You get one numbered result per call.
- A result is only visible after this tool returns: if a call needs another call's result, make it in your next \
turn.
- At most {MAX_CALLS} calls and {MAX_CODE_CHARS} characters per use."""

META_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"code": {"type": "string", "description": "the calls, one per line"}},
    "required": ["code"],
    "additionalProperties": False,
}

SEGMENT_HEADER = """\
# Actions

These are your actions. Use them through the `call` tool, e.g. `call(code='user.say(text="hi")')`. Where other \
notes name an action as a tool `env__action` (like `user__say`), write it as `env.action(...)` (like \
`user.say(...)`) inside `call`."""


class _Reject(Exception):
    def __init__(self, node: ast.AST | None, message: str) -> None:
        super().__init__(message)
        self.node = node
        self.message = message


class MetaCodec(Module):
    """One constant tool `call(code)` whose code is parsed and type-checked here; the deep embedding."""

    kind = "codec"
    name = "codec"
    provides = (CODEC,)
    encoding = "meta"

    def tools(self, env: Composite) -> list[ToolSpec]:
        return [ToolSpec(name=META_TOOL, description=META_DESCRIPTION, input_schema=META_SCHEMA)]

    def segments(self, env: Composite) -> list[Segment]:
        by_env: dict[str, list[str]] = {}
        for q, (_, spec) in env.actions().items():  # sorted by qualified name
            by_env.setdefault(q.partition(".")[0], []).append(signature(q, spec))
        parts = [SEGMENT_HEADER]
        for name, stubs in by_env.items():
            parts.append(f"## {name}\n\n" + "\n".join(stubs))
        if not by_env:
            parts.append("(no actions are available right now)")
        return [Segment(Tier.STABLE, SEGMENT_KEY, "\n\n".join(parts))]

    # ---- decoding ----------------------------------------------------------------------------------------
    def decode(self, call: ToolCall, env: Composite | None = None) -> list[Call] | CodecError:
        if call.name != META_TOOL:
            hint = f" — write `{from_wire(call.name)}(...)` inside its code" if WIRE_SEP in call.name else ""
            return CodecError(f"unknown tool {call.name!r}: the only tool is `{META_TOOL}`{hint}. {NOTHING_RAN}")
        errs = validate(META_SCHEMA, call.args)
        if errs:
            return CodecError(
                f"`{META_TOOL}` takes one argument, `code` (a string of calls): {'; '.join(errs)}. {NOTHING_RAN}"
            )
        actions = {q: spec for q, (_, spec) in env.actions().items()} if env is not None else None
        return parse_calls(call.args["code"], actions)

    def encode(self, calls: list[Call]) -> str:
        """Code for `calls` (keyword arguments, JSON literals); the inverse of decoding."""
        lines = []
        for c in calls:
            env, _, action = c.name.partition(".")
            args = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in c.args.items())
            lines.append(f"{_py(env)}.{_py(action)}({args})")
        return "\n".join(lines)

    # ---- results -----------------------------------------------------------------------------------------
    def render_results(self, outcomes: list[Outcome]) -> str:
        lines = []
        failed = 0
        for i, o in enumerate(outcomes, 1):
            if o.content is None:
                lines.append(f"[{i}] {o.call.name}: not executed (call {failed} failed)")
            elif o.is_error:
                failed = i
                lines.append(f"[{i}] {o.call.name} failed: {o.content}")
            else:
                lines.append(f"[{i}] {o.call.name}: {o.content}")
        return "\n".join(lines)

    def render_rejected(self, calls: list[Call], problems: list[tuple[int, str]]) -> str:
        n = len(calls)
        head = "Type check failed, so nothing was executed. Fix " + (
            "this call and send it again:" if n == 1 else f"these and send all {n} calls again:"
        )
        return "\n".join([head] + [f"[{i}] {msg}" for i, msg in problems])


def _strip_fence(code: str) -> str:
    text = code.strip()
    if text.startswith("```") and text.endswith("```") and len(text) >= 6:
        body = text[3:-3]
        return body.split("\n", 1)[1] if "\n" in body else body  # drop the ```python line
    return code


def parse_calls(code: str, actions: dict[str, ActionSpec] | None) -> list[Call] | CodecError:
    """Parse meta code into calls. With `actions`, names are checked and positional arguments bound."""
    if len(code) > MAX_CODE_CHARS:
        return CodecError(
            f"the code is {len(code)} characters long; at most {MAX_CODE_CHARS} are allowed. Nothing was executed."
        )
    code = _strip_fence(code)
    source = code.splitlines()
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        return CodecError(_syntax_message(exc, source))
    except (ValueError, RecursionError, MemoryError) as exc:  # pathological input
        return CodecError(f"the code could not be parsed ({type(exc).__name__}); write simple calls. {NOTHING_RAN}")
    if not tree.body:
        return CodecError('no calls found: write one call per line, like `world.say(text="hi")`. Nothing was executed.')
    if len(tree.body) > MAX_CALLS:
        return CodecError(
            f"{len(tree.body)} statements; at most {MAX_CALLS} calls per use are allowed — split them over several "
            "uses. Nothing was executed."
        )
    calls: list[Call] = []
    problems: list[str] = []
    for stmt in tree.body:
        try:
            calls.append(_call(stmt, actions))
        except _Reject as r:
            problems.append(_where(r.node or stmt, source) + r.message)
    if problems:
        shown = problems[:MAX_PROBLEMS] + (
            [f"(and {len(problems) - MAX_PROBLEMS} more problems)"] if len(problems) > MAX_PROBLEMS else []
        )
        return CodecError("\n".join(shown) + "\nNothing was executed; fix the code and call again.")
    return calls


def _where(node: ast.AST, source: list[str]) -> str:
    line = getattr(node, "lineno", 0)
    text = source[line - 1].strip() if 0 < line <= len(source) else ""
    text = text if len(text) <= 80 else text[:79] + "…"
    return f"line {line} `{text}`: " if text else f"line {line}: "


def _syntax_message(exc: SyntaxError, source: list[str]) -> str:
    line, col = exc.lineno or 0, exc.offset or 0
    parts = [f"syntax error at line {line}, column {col}: {exc.msg}"]
    if 0 < line <= len(source):
        text = source[line - 1]
        if len(text) <= 160:
            parts.append(f"  {line} | {text}\n  {' ' * len(str(line))} | {' ' * max(0, col - 1)}^")
    parts.append(
        "Write plain Python calls with literal arguments, one per line; escape quotes and newlines inside strings "
        '(\\" and \\n) or use triple quotes. Nothing was executed.'
    )
    return "\n".join(parts)


def _call(stmt: ast.stmt, actions: dict[str, ActionSpec] | None) -> Call:
    if not isinstance(stmt, ast.Expr):
        kind = type(stmt).__name__.lower()
        what = "assignments" if isinstance(stmt, ast.Assign | ast.AnnAssign | ast.AugAssign) else f"`{kind}`"
        raise _Reject(
            stmt,
            f"{what} are not allowed; write only calls like `env.action(...)`. A result is available after the tool "
            "returns, so use it in your next turn.",
        )
    node = stmt.value
    if not isinstance(node, ast.Call):
        raise _Reject(stmt, "only calls of the form `env.action(...)` are allowed here")
    func = node.func
    if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)):
        raise _Reject(stmt, 'call an action as `env.action(...)`, e.g. `world.say(text="hi")`')
    name = f"{_unpy(func.value.id)}.{_unpy(func.attr)}"
    spec = _lookup(name, actions, stmt) if actions is not None else None
    args: dict[str, Any] = {}
    positional = []
    for a in node.args:
        if isinstance(a, ast.Starred):
            raise _Reject(a, "`*args` is not allowed; pass each argument by name")
        positional.append(_literal(a))
    if positional:
        if spec is None:
            raise _Reject(stmt, "positional arguments need the action's signature; pass arguments by name")
        order = param_order(spec.params)
        if len(positional) > len(order):
            raise _Reject(
                stmt,
                f"{name} takes at most {len(order)} positional arguments ({', '.join(order) or 'none'}), "
                f"got {len(positional)}",
            )
        args.update(zip(order, positional, strict=False))
    for kw in node.keywords:
        if kw.arg is None:
            raise _Reject(kw.value, "`**kwargs` is not allowed; pass each argument by name")
        if kw.arg in args:
            raise _Reject(stmt, f"argument {kw.arg!r} is given twice")
        try:
            args[kw.arg] = _literal(kw.value)
        except _Reject as r:
            raise _Reject(r.node, f"argument {kw.arg!r}: {r.message}") from None
    return Call(name, args)


def _lookup(name: str, actions: dict[str, ActionSpec], stmt: ast.stmt) -> ActionSpec:
    spec = actions.get(name)
    if spec is not None:
        return spec
    env, _, action = name.partition(".")
    envs = sorted({q.partition(".")[0] for q in actions})
    if env not in envs:
        close = difflib.get_close_matches(name, list(actions), n=1, cutoff=0.6)
        hint = f"did you mean {close[0]}? " if close else ""
        raise _Reject(stmt, f"there is no environment {env!r}; {hint}environments: {', '.join(envs) or 'none'}")
    mine = sorted(q.partition(".")[2] for q in actions if q.startswith(f"{env}."))
    close = difflib.get_close_matches(action, mine, n=1, cutoff=0.6)
    hint = f"did you mean {env}.{close[0]}? " if close else ""
    raise _Reject(stmt, f"{env!r} has no action {action!r}; {hint}{env} actions: {', '.join(mine)}")


JSON_NAMES = {"true": True, "false": False, "null": None}


def _literal(node: ast.expr) -> Any:
    """Evaluate a literal argument; anything else is rejected with an explanation."""
    if isinstance(node, ast.Constant):
        v = node.value
        if v is Ellipsis:
            raise _Reject(node, "`...` only marks optional parameters in the signatures; leave the argument out")
        if isinstance(v, float) and not math.isfinite(v):
            raise _Reject(node, "numbers must be finite")
        if v is None or isinstance(v, str | bool | int | float):
            return v
        raise _Reject(node, f"{type(v).__name__} values are not supported; use a string, number, list or dict")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        inner = node.operand
        number = isinstance(inner, ast.Constant) and isinstance(inner.value, int | float)
        if number and not isinstance(inner.value, bool):
            if not math.isfinite(inner.value):
                raise _Reject(node, "numbers must be finite")
            return -inner.value if isinstance(node.op, ast.USub) else inner.value
        raise _Reject(node, "only numbers can have a sign")
    if isinstance(node, ast.List | ast.Tuple):
        return [_literal(e) for e in node.elts]
    if isinstance(node, ast.Dict):
        out: dict[str, Any] = {}
        for k, v in zip(node.keys, node.values, strict=True):
            if k is None:
                raise _Reject(v, "`**` inside a dict is not allowed; write the keys out")
            key = _literal(k)
            if not isinstance(key, str):
                raise _Reject(k, "dict keys must be strings")
            out[key] = _literal(v)
        return out
    if isinstance(node, ast.Name):
        if node.id in JSON_NAMES:
            return JSON_NAMES[node.id]
        raise _Reject(node, f"`{node.id}` is a name, not a value; arguments must be literals (put text in quotes)")
    if isinstance(node, ast.Attribute):
        raise _Reject(node, "attribute access is not allowed in arguments; pass a literal value")
    if isinstance(node, ast.Call):
        raise _Reject(node, "calls cannot be nested; make the inner call first and use its result in your next turn")
    if isinstance(node, ast.JoinedStr):
        raise _Reject(node, "f-strings are not allowed; write the finished text as a plain string")
    if isinstance(node, ast.Set):
        raise _Reject(node, "sets are not supported; use a list")
    if isinstance(node, ast.BinOp | ast.BoolOp | ast.Compare | ast.IfExp):
        raise _Reject(node, "expressions are not allowed in arguments; write the resulting value as a literal")
    raise _Reject(node, f"{type(node).__name__} is not a literal; arguments must be literals")


# ---- selection and context --------------------------------------------------------------------------------

CODECS: dict[str, type[NativeCodec] | type[MetaCodec]] = {"native": NativeCodec, "meta": MetaCodec}


def make_codec(encoding: str) -> Codec:
    cls = CODECS.get(encoding)
    if cls is None:
        raise ValueError(f"unknown tool codec {encoding!r}; expected one of {', '.join(CODECS)}")
    return cls()


def apply_codec(segments: list[Segment], env: Composite, codec: Codec) -> list[Segment]:
    """Insert the codec's segments at the end of the stable tier.

    The tier-end cache breakpoint (the TTL of the last stable segment) moves onto the last inserted segment,
    so the cached system prompt still ends where the stable tier ends."""
    extra = codec.segments(env)
    if not extra:
        return list(segments)
    stable = [i for i, s in enumerate(segments) if s.tier == Tier.STABLE]
    if not stable:
        return list(extra) + list(segments)
    last = stable[-1]
    head = list(segments[: last + 1])
    ttl = head[-1].cache_ttl
    if ttl:
        s = head[-1]
        head[-1] = Segment(s.tier, s.key, s.content, None, s.images)
        e = extra[-1]
        extra = [*extra[:-1], Segment(e.tier, e.key, e.content, ttl, e.images)]
    return head + list(extra) + list(segments[last + 1 :])
