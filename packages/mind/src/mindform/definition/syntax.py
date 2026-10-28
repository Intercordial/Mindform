"""Syntax of the definition language (docs/design/R2.md §2.1, spec/definition.md [D-1]).

A mind's design is a small program: typed `def`s in a subset of Python, parsed
with `ast` and never executed. The last def is `def mind(me: Self) -> Mind`,
of which the kernel takes the fixed point. This module turns source text into
the language's own syntax tree (with source positions for error messages) and
gives the canonical form a program is stored in (`ast.unparse`: deterministic,
comments dropped, docstrings kept).

    program  := def*                     (the last one is `mind`)
    def      := def f(x: type, ...) -> type: [docstring] (x = expr)* return expr
    expr     := name | f(expr, ..., key=expr, ...) | literal | [expr | *expr, ...] | {"key": expr, ...}
    type     := Name | type & type | list[type] | dict[str, type] | Fn[type, type] | Fn[[type, ...], type]

No decorators, defaults, varargs, loops, conditionals, comprehensions,
attributes, operators (other than a sign on a number and `&` in types) or
nested defs: a program has no code of its own, only applications of functors.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

MAX_SOURCE_CHARS = 12_000  # quoted, it still fits in one meta call (20 000)
MAX_DEFS = 32
MAX_DEPTH = 32
ENTRY = "mind"


class DefinitionError(ValueError):
    """A definition that cannot be accepted; the message names the position when it has one."""

    def __init__(self, message: str, line: int | None = None, col: int | None = None) -> None:
        self.line, self.col, self.reason = line, col, message
        where = f"line {line}" + (f", col {col + 1}" if col is not None else "") + ": " if line is not None else ""
        super().__init__(where + message)


@dataclass(frozen=True)
class Pos:
    line: int
    col: int


def _pos(node: ast.AST) -> Pos:
    return Pos(getattr(node, "lineno", 0), getattr(node, "col_offset", 0))


def fail(message: str, at: Pos | ast.AST | None) -> DefinitionError:
    p = at if isinstance(at, Pos) or at is None else _pos(at)
    return DefinitionError(message, p.line if p else None, p.col if p else None)


# ---- types (annotations) ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TName:
    name: str
    pos: Pos


@dataclass(frozen=True)
class TAnd:
    parts: tuple[TypeExpr, ...]
    pos: Pos


@dataclass(frozen=True)
class TList:
    elem: TypeExpr
    pos: Pos


@dataclass(frozen=True)
class TDict:
    value: TypeExpr
    pos: Pos


@dataclass(frozen=True)
class TFn:
    params: tuple[TypeExpr, ...]
    result: TypeExpr
    pos: Pos


TypeExpr = TName | TAnd | TList | TDict | TFn


# ---- expressions -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class Var:
    name: str
    pos: Pos


@dataclass(frozen=True)
class Lit:
    value: str | int | float | bool | None
    pos: Pos


@dataclass(frozen=True)
class Splat:
    expr: Expr
    pos: Pos


@dataclass(frozen=True)
class ListE:
    items: tuple[Expr | Splat, ...]
    pos: Pos


@dataclass(frozen=True)
class DictE:
    items: tuple[tuple[str, Expr], ...]
    pos: Pos


@dataclass(frozen=True)
class Call:
    func: str
    args: tuple[Expr, ...]
    kwargs: tuple[tuple[str, Expr], ...]
    pos: Pos


Expr = Var | Lit | ListE | DictE | Call


# ---- definitions -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Param:
    name: str
    type: TypeExpr
    pos: Pos


@dataclass(frozen=True)
class Let:
    name: str
    expr: Expr
    pos: Pos


@dataclass(frozen=True)
class Def:
    name: str
    params: tuple[Param, ...]
    result: TypeExpr
    doc: str | None
    lets: tuple[Let, ...]
    ret: Expr
    pos: Pos


@dataclass(frozen=True)
class Program:
    defs: tuple[Def, ...]
    source: str  # the canonical form

    def get(self, name: str) -> Def | None:
        return next((d for d in self.defs if d.name == name), None)

    @property
    def entry(self) -> Def:
        return self.defs[-1]


# ---- parsing -----------------------------------------------------------------------------------------
def parse(source: str) -> Program:
    """Parse and validate a program; raises DefinitionError. The program's `source` is its canonical form."""
    if not isinstance(source, str) or not source.strip():
        raise DefinitionError("the definition is empty: write `def mind(me: Self) -> Mind: ...`")
    if len(source) > MAX_SOURCE_CHARS:
        raise DefinitionError(f"the definition is too long ({len(source)} characters; at most {MAX_SOURCE_CHARS})")
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise DefinitionError(f"not valid syntax: {exc.msg}", exc.lineno, (exc.offset or 1) - 1) from None
    except (RecursionError, MemoryError, ValueError) as exc:  # the parser's own limits (deep nesting, NUL bytes)
        raise DefinitionError(f"the definition cannot be parsed ({type(exc).__name__}): nest less deeply") from None
    defs: list[Def] = []
    seen: dict[str, Pos] = {}
    for stmt in tree.body:
        if not isinstance(stmt, ast.FunctionDef):
            raise fail(f"only `def` is allowed at the top level, not {_what(stmt)}", stmt)
        d = _def(stmt)
        if d.name in seen:
            raise fail(f"`{d.name}` is defined twice (first on line {seen[d.name].line})", d.pos)
        seen[d.name] = d.pos
        defs.append(d)
    if not defs:
        raise DefinitionError("the definition has no `def`: write `def mind(me: Self) -> Mind: ...`")
    if len(defs) > MAX_DEFS:
        raise DefinitionError(f"too many defs ({len(defs)}; at most {MAX_DEFS})")
    if defs[-1].name != ENTRY:
        where = f" (it is defined on line {seen[ENTRY].line})" if ENTRY in seen else ""
        raise fail(f"the last def must be `{ENTRY}`{where}", defs[-1].pos)
    return Program(tuple(defs), ast.unparse(tree))


def _what(node: ast.AST) -> str:
    names = {
        ast.Import: "an import",
        ast.ImportFrom: "an import",
        ast.ClassDef: "a class",
        ast.AsyncFunctionDef: "an async def",
        ast.FunctionDef: "a nested def",
        ast.Expr: "an expression",
        ast.Assign: "an assignment",
        ast.For: "a loop",
        ast.While: "a loop",
        ast.If: "a conditional",
        ast.With: "a with block",
        ast.Try: "a try block",
        ast.Lambda: "a lambda",
        ast.IfExp: "a conditional expression",
        ast.ListComp: "a comprehension",
        ast.DictComp: "a comprehension",
        ast.SetComp: "a comprehension",
        ast.GeneratorExp: "a generator",
        ast.Attribute: "an attribute access",
        ast.Subscript: "a subscript",
        ast.BinOp: "an operator",
        ast.BoolOp: "an operator",
        ast.Compare: "a comparison",
        ast.Tuple: "a tuple",
        ast.Set: "a set",
        ast.JoinedStr: "an f-string",
        ast.Await: "await",
        ast.NamedExpr: "an assignment expression",
    }
    return names.get(type(node), f"`{type(node).__name__}`")


def _name(name: str, at: ast.AST) -> str:
    if name.startswith("_"):
        raise fail(f"names may not start with an underscore: `{name}`", at)
    return name


def _def(node: ast.FunctionDef) -> Def:
    pos = _pos(node)
    if node.decorator_list:
        raise fail("decorators are not allowed", node.decorator_list[0])
    if getattr(node, "type_params", None):
        raise fail("type parameters are not allowed", node)
    a = node.args
    if a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs or a.defaults or a.kw_defaults:
        raise fail(f"`{node.name}`: parameters are plain `name: type` (no defaults, *, ** or /)", node)
    params = []
    for arg in a.args:
        if arg.annotation is None:
            raise fail(f"`{node.name}`: parameter `{arg.arg}` needs a type, e.g. `{arg.arg}: Env`", arg)
        params.append(Param(_name(arg.arg, arg), _type(arg.annotation, 0), _pos(arg)))
    if node.returns is None:
        raise fail(f"`{node.name}` needs a result type, e.g. `-> Mind`", node)
    result = _type(node.returns, 0)
    body = list(node.body)
    doc = None
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        if not isinstance(body[0].value.value, str):
            raise fail("only a docstring may stand alone as an expression", body[0])
        doc = body.pop(0).value.value  # type: ignore[attr-defined]
    if not body or not isinstance(body[-1], ast.Return) or body[-1].value is None:
        raise fail(f"`{node.name}` must end with `return <expression>`", body[-1] if body else node)
    lets: list[Let] = []
    names = {p.name: p.pos for p in params}
    for stmt in body[:-1]:
        if isinstance(stmt, ast.Return):
            raise fail("`return` must be the last statement", stmt)
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            allowed = "only `name = expression` and a final `return` are allowed"
            raise fail(f"inside a def {allowed}, not {_what(stmt)}", stmt)
        target = _name(stmt.targets[0].id, stmt.targets[0])
        if target in names:
            raise fail(f"`{target}` is already bound (line {names[target].line}); every name is bound once", stmt)
        names[target] = _pos(stmt)
        lets.append(Let(target, _expr(stmt.value, 0), _pos(stmt)))
    ret = body[-1]
    return Def(_name(node.name, node), tuple(params), result, doc, tuple(lets), _expr(ret.value, 0), pos)  # type: ignore[arg-type]


def _deep(depth: int, at: ast.AST) -> int:
    if depth >= MAX_DEPTH:
        raise fail(f"nested too deeply (at most {MAX_DEPTH} levels)", at)
    return depth + 1


def _expr(node: ast.expr, depth: int) -> Expr:
    depth = _deep(depth, node)
    pos = _pos(node)
    if isinstance(node, ast.Name):
        return Var(_name(node.id, node), pos)
    if isinstance(node, ast.Constant):
        return Lit(_literal(node.value, node), pos)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
        inner = node.operand
        if isinstance(inner, ast.Constant) and type(inner.value) in (int, float):
            return Lit(-inner.value if isinstance(node.op, ast.USub) else inner.value, pos)
        raise fail("a sign may only stand before a number", node)
    if isinstance(node, ast.List):
        items: list[Expr | Splat] = []
        for e in node.elts:
            if isinstance(e, ast.Starred):
                items.append(Splat(_expr(e.value, depth), _pos(e)))
            else:
                items.append(_expr(e, depth))
        return ListE(tuple(items), pos)
    if isinstance(node, ast.Dict):
        pairs: list[tuple[str, Expr]] = []
        keys: set[str] = set()
        for k, v in zip(node.keys, node.values, strict=True):
            if k is None:
                raise fail("`**` is not allowed in a dictionary", v)
            if not isinstance(k, ast.Constant) or not isinstance(k.value, str):
                raise fail("dictionary keys must be strings", k)
            if k.value in keys:
                raise fail(f"the key {k.value!r} appears twice", k)
            keys.add(k.value)
            pairs.append((k.value, _expr(v, depth)))
        return DictE(tuple(pairs), pos)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise fail(f"only a name can be called, not {_what(node.func)}", node.func)
        args: list[Expr] = []
        for a in node.args:
            if isinstance(a, ast.Starred):
                raise fail("`*` is not allowed in a call's arguments", a)
            args.append(_expr(a, depth))
        kwargs: list[tuple[str, Expr]] = []
        for kw in node.keywords:
            if kw.arg is None:
                raise fail("`**` is not allowed in a call", kw.value)
            kwargs.append((kw.arg, _expr(kw.value, depth)))
        return Call(_name(node.func.id, node.func), tuple(args), tuple(kwargs), pos)
    raise fail(f"{_what(node)} is not allowed in a definition", node)


def _literal(value: object, at: ast.AST) -> str | int | float | bool | None:
    if value is None or isinstance(value, bool | str):
        return value  # type: ignore[return-value]
    if isinstance(value, int | float) and not isinstance(value, complex):
        if isinstance(value, float) and value != value or value in (float("inf"), float("-inf")):
            raise fail("numbers must be finite", at)
        return value
    raise fail(f"literal {value!r} is not allowed (strings, numbers, True, False, None)", at)


GENERICS = ("list", "dict", "Fn")


def _type(node: ast.expr, depth: int) -> TypeExpr:
    depth = _deep(depth, node)
    pos = _pos(node)
    if isinstance(node, ast.Name):
        if node.id in GENERICS:
            raise fail(f"`{node.id}` needs type arguments, e.g. `{node.id}[...]`", node)
        return TName(node.id, pos)
    if isinstance(node, ast.Constant) and node.value is None:
        raise fail("`None` is not a type here", node)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitAnd):
        parts: list[TypeExpr] = []
        for side in (node.left, node.right):
            t = _type(side, depth)
            parts.extend(t.parts if isinstance(t, TAnd) else (t,))
        return TAnd(tuple(parts), pos)
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in GENERICS:
        head = node.value.id
        args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        if head == "list":
            if len(args) != 1:
                raise fail("write `list[T]`", node)
            return TList(_type(args[0], depth), pos)
        if head == "dict":
            if len(args) != 2 or not (isinstance(args[0], ast.Name) and args[0].id == "str"):
                raise fail("write `dict[str, T]` (keys are strings)", node)
            return TDict(_type(args[1], depth), pos)
        if len(args) != 2:
            raise fail("write `Fn[A, B]` or `Fn[[A, B], C]`", node)
        first, result = args
        params = first.elts if isinstance(first, ast.List) else [first]
        return TFn(tuple(_type(p, depth) for p in params), _type(result, depth), pos)
    raise fail(f"{_what(node)} is not a type (types are names, `A & B`, list[...], dict[str, ...], Fn[...])", node)
