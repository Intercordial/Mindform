"""Small edits of a definition, for the design environment's short form of `propose` (docs/design/R2.md §6).

A short proposal (add / remove / tune / bind / a new organizer policy) is turned
into a new program: the entry's result is wrapped in one `extend(...)`, or, when
it already is `extend(operator(me), ...)`, merged into that call in the order
`extend` applies them (remove, add, tune, bind, then the organizer). The other
defs are kept as they are.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Any

from mindform.definition.syntax import ENTRY, DefinitionError, parse


@dataclass
class Edit:
    add: list[tuple[str, str]] = field(default_factory=list)  # (functor, instance name)
    remove: list[str] = field(default_factory=list)
    tune: dict[str, Any] = field(default_factory=dict)  # "instance.parameter" -> value
    bind: dict[str, str] = field(default_factory=dict)  # "instance.interface" -> provider
    organizer: str | None = None  # a blob reference ("sha256:...") for the new policy

    def empty(self) -> bool:
        return not (self.add or self.remove or self.tune or self.bind or self.organizer)


ORDER = ("remove", "add", "tune", "bind", "organizer", "harness", "llm", "params")


def apply_edit(source: str, e: Edit) -> str:
    """The canonical program of `source` with the edit applied. Raises DefinitionError."""
    from mindform.module import check_name

    for functor, name in e.add:
        for what, value in (("functor", functor), ("instance", name)):
            try:
                check_name(what, value)
            except ValueError as exc:
                raise DefinitionError(str(exc)) from None
    try:
        return _apply(source, e)
    except (SyntaxError, RecursionError, ValueError) as exc:
        if isinstance(exc, DefinitionError):
            raise
        raise DefinitionError(f"the change cannot be written into your definition: {exc}") from None


def _apply(source: str, e: Edit) -> str:
    tree = ast.parse(parse(source).source)
    entry = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == ENTRY)
    ret = entry.body[-1]
    assert isinstance(ret, ast.Return) and ret.value is not None
    me = entry.args.args[0].arg
    call = ret.value
    if not _is_extend_of_operator(call, me):
        call = ast.Call(ast.Name("extend", ast.Load()), [call], [])
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    _merge(kw, e)
    call.keywords = [ast.keyword(k, kw[k]) for k in ORDER if k in kw] + [
        ast.keyword(k, v) for k, v in kw.items() if k not in ORDER
    ]
    ret.value = call
    ast.fix_missing_locations(tree)
    return parse(ast.unparse(tree)).source


def _is_extend_of_operator(node: ast.expr, me: str) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "extend"):
        return False
    if len(node.args) != 1:
        return False
    a = node.args[0]
    return (
        isinstance(a, ast.Call)
        and isinstance(a.func, ast.Name)
        and a.func.id == "operator"
        and len(a.args) == 1
        and isinstance(a.args[0], ast.Name)
        and a.args[0].id == me
    )


def _label(node: ast.expr) -> str | None:
    """The instance name of an application written in a list (`library()`, `social(name='social_b')`)."""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        for k in node.keywords:
            if k.arg == "name" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str):
                return k.value.value
        return node.func.id
    return None


def _strings(node: ast.expr | None) -> list[str]:
    if node is None:
        return []
    if not isinstance(node, ast.List) or not all(
        isinstance(x, ast.Constant) and isinstance(x.value, str) for x in node.elts
    ):
        raise DefinitionError("remove= in the current definition is not a list of names; write the change in full")
    return [x.value for x in node.elts]  # type: ignore[union-attr]


def _dict(node: ast.expr | None) -> dict[str, ast.expr]:
    if node is None:
        return {}
    if not isinstance(node, ast.Dict) or not all(isinstance(k, ast.Constant) for k in node.keys):
        raise DefinitionError("the current definition's extend(...) is not plain; write the change in full")
    return {k.value: v for k, v in zip(node.keys, node.values, strict=True)}  # type: ignore[union-attr]


def _lit(v: Any) -> ast.expr:
    return ast.parse(repr(v), mode="eval").body


def _merge(kw: dict[str, ast.expr], e: Edit) -> None:
    add = list(kw["add"].elts) if isinstance(kw.get("add"), ast.List) else []
    if "add" in kw and not isinstance(kw["add"], ast.List):
        raise DefinitionError("add= in the current definition is not a list; write the change in full")
    remove = _strings(kw.get("remove"))
    for name in e.remove:
        kept = [x for x in add if _label(x) != name]
        if len(kept) < len(add):
            add = kept  # taking back an addition
        elif name not in remove:
            remove.append(name)
    for functor, name in e.add:
        if name in remove:
            remove.remove(name)  # taking back a removal
            continue
        if any(_label(x) == name for x in add):
            continue
        app = f"{functor}()" if functor == name else f"{functor}(name={name!r})"
        add.append(ast.parse(app, mode="eval").body)
    tune = _dict(kw.get("tune"))
    tune.update({k: _lit(v) for k, v in e.tune.items()})
    bind = _dict(kw.get("bind"))
    bind.update({k: _lit(v) for k, v in e.bind.items()})
    for key, value in (("remove", remove), ("add", add)):
        if value:
            kw[key] = ast.List([_lit(x) if isinstance(x, str) else x for x in value], ast.Load())
        else:
            kw.pop(key, None)
    for key, table in (("tune", tune), ("bind", bind)):
        if table:
            kw[key] = ast.Dict([ast.Constant(k) for k in sorted(table)], [table[k] for k in sorted(table)])
        else:
            kw.pop(key, None)
    if e.organizer is not None:
        kw["organizer"] = ast.parse(f"organizer(policy=blob({e.organizer!r}))", mode="eval").body
