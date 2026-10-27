"""R2: the definition language — syntax, types, evaluation to a plan, the store (docs/design/R2.md §2–4, §9)."""

import json

import pytest

from mindform.definition.check import Globals, check
from mindform.definition.eval import evaluate, operator_from
from mindform.definition.store import INITIAL, DefinitionStore, blob_ref
from mindform.definition.syntax import DefinitionError, parse
from mindform.definition.types import FnParam, FnT, ListT, ModT, ParamSpec, sub
from mindform.module import Requirement

ENV = [("env", 1)]
# (id, kind, requires, provides): a small catalog shaped like the real one
ROWS = [
    ("time", "env", (), ENV),
    ("user", "env", (), ENV),
    ("self", "env", (), ENV),
    ("library", "env", (), ENV),
    ("board", "env", (), ENV),
    ("identity", "env", (), [("env", 1), ("identity", 1)]),
    ("social", "env", (Requirement("identity", 1),), ENV),
    ("xirang", "env", (Requirement("identity", 1), Requirement("kernel.events", 1, optional=True)), ENV),
    ("design", "env", (Requirement("mind", 1), Requirement("context", 1)), ENV),
    (
        "organizer",
        "organizer",
        (Requirement("kernel.services", 1), Requirement("env", 1, many=True)),
        [("organizer", 1)],
    ),
    ("meta", "codec", (), [("codec", 1)]),
    ("anthropic", "llm", (), [("llm", 1)]),
    ("fake", "llm", (), [("llm", 1)]),
    ("router", "router", (Requirement("llm", 1, many=True),), [("router", 1)]),
    (
        "harness",
        "harness",
        (Requirement("kernel.services", 1), Requirement("organizer", 1), Requirement("codec", 1)),
        [("harness", 1)],
    ),
]
KERNEL = [("kernel.events", 1), ("kernel.services", 1), ("context", 1), ("mind", 1)]
PARAMS = {
    "time": {
        "heartbeat_seconds": ParamSpec("heartbeat_seconds", "int", 600, 60, 3600, tunable=True),
        "active_every": ParamSpec("active_every", "int", 3, 0, 12, tunable=True),
    },
    "anthropic": {"model": ParamSpec("model", "str")},
    "organizer": {"policy": ParamSpec("policy", "str")},
}
G = Globals.build(ROWS, KERNEL, PARAMS)
OPERATOR = """
def mind(me: Self) -> Mind:
    return compose(
        envs=[time(), user(), self(), identity(), social(), design(me)],
        organizer=organizer(),
        harness=harness(),
        llm={"interactive": anthropic(model="claude-sonnet-5-5"), "background": anthropic(model="claude-haiku-5-5")},
    )
"""
OP = operator_from(check(parse(OPERATOR), G), G)
H = "sha256:" + "ab" * 32


def plan(src: str):
    return evaluate(check(parse(src), G), G, OP)


def refused(src: str) -> str:
    with pytest.raises(DefinitionError) as e:
        plan(src)
    return str(e.value)


HIGHER_ORDER = f"""
def with_id(f: Fn[Identity, Env], idn: Identity) -> list[Env]:
    \"\"\"The social environment and one more environment on the same identity.\"\"\"
    return [social(idn), f(idn)]

def mind(me: Self) -> Mind:
    idn = identity()
    return compose(
        envs=[time(heartbeat_seconds=900), user(), self(), library(), idn, *with_id(xirang, idn), design(me)],
        organizer=organizer(policy=blob("{H}")),
        harness=harness(),
        llm={{"interactive": anthropic(model="claude-sonnet-5-5"), "background": anthropic(model="claude-haiku-5-5")}},
    )
"""


# ---- syntax ------------------------------------------------------------------------------------------------
@pytest.mark.spec("D-1")
def test_canonical_form_is_deterministic_and_idempotent():
    a = parse(HIGHER_ORDER)
    b = parse(HIGHER_ORDER.replace("    return [social(idn), f(idn)]", "    return [social(idn), f(idn)]  # note"))
    assert a.source == b.source  # comments dropped, docstrings kept
    assert '"""The social environment' in a.source
    assert parse(a.source).source == a.source


@pytest.mark.spec("D-1")
@pytest.mark.parametrize(
    "src, says",
    [
        ("x = 1", "only `def` is allowed"),
        ("import os\ndef mind(me: Self) -> Mind:\n    return operator(me)", "an import"),
        ("def mind(me) -> Mind:\n    return operator(me)", "needs a type"),
        ("def mind(me: Mind):\n    return operator(me)", "needs a result type"),
        ("def f(a: Env) -> Env:\n    return a", "the last def must be `mind`"),
        ("def mind(me: Self) -> Mind:\n    for x in y:\n        pass\n    return me", "a loop"),
        ("def mind(me: Self) -> Mind:\n    return me if me else me", "a conditional expression"),
        ("def mind(me: Self) -> Mind:\n    return me.organizer", "an attribute access"),
        ("def mind(me: Self) -> Mind:\n    return (lambda: me)()", "only a name can be called"),
        ("def mind(me: Self) -> Mind:\n    return f(*xs)", "`*` is not allowed in a call"),
        ("def mind(me: Mind = 1) -> Mind:\n    return me", "no defaults"),
        ("def mind(me: Self) -> Mind:\n    a = 1\n    a = 2\n    return me", "every name is bound once"),
        ("def mind(me: Self) -> Mind:\n    def g(x: Env) -> Env:\n        return x\n    return me", "a nested def"),
        ("@d\ndef mind(me: Self) -> Mind:\n    return me", "decorators"),
        ("def mind(me: Self) -> Mind:\n    return __import__('os')", "underscore"),
        ("def mind(me: Self) -> Mind:\n    return {1: me}", "keys must be strings"),
        ("def mind(me: Mind) -> list:\n    return me", "needs type arguments"),
    ],
)
def test_syntax_outside_the_subset_is_refused_with_a_position(src, says):
    with pytest.raises(DefinitionError) as e:
        parse(src)
    assert says in str(e.value)
    assert str(e.value).startswith("line ")


def test_size_limits():
    with pytest.raises(DefinitionError, match="too long"):
        parse("def mind(me: Self) -> Mind:\n    return operator(me)\n" + "#" * 20_001)
    defs = "".join(f"def f{i}(m: Mind) -> Mind:\n    return m\n\n" for i in range(40))
    with pytest.raises(DefinitionError, match="too many defs"):
        parse(defs + "def mind(me: Self) -> Mind:\n    return operator(me)")


# ---- types -------------------------------------------------------------------------------------------------
@pytest.mark.spec("D-2")
def test_functor_types_derive_from_requires_and_provides():
    show = G.names.show
    assert show(G.functors["social"].fn()) == "Fn[[Identity?], Env]"  # omittable: resolved by interface
    assert show(G.functors["xirang"].fn()) == "Fn[[Identity?], Env]"  # the optional kernel.events is implicit
    assert show(G.functors["design"].fn()) == "Fn[[Self], Env]"  # the mind itself is explicit; context implicit
    assert show(G.functors["harness"].fn()) == "Fn[[], Harness]"  # kernel members' interfaces are implicit
    assert show(G.functors["organizer"].fn()) == "Fn[[], Organizer]"  # so is a `many` requirement
    assert show(G.functors["identity"].fn()) == "Fn[[], Identity & Env]"


@pytest.mark.spec("D-2")
def test_subtyping_width_variance():
    ident_env = ModT(frozenset({("identity", 1), ("env", 1)}))
    env = ModT(frozenset({("env", 1)}))
    ident = ModT(frozenset({("identity", 1)}))
    assert sub(ident_env, env) and sub(ident_env, ident) and not sub(env, ident_env)
    assert sub(ListT(ident_env), ListT(env))
    takes_ident = FnT((FnParam(ident),), env)
    takes_both = FnT((FnParam(ident_env),), env)
    assert sub(takes_ident, takes_both)  # contravariant in the parameter
    assert not sub(takes_both, takes_ident)
    assert sub(FnT((FnParam(ident),), ident_env), takes_ident)  # covariant in the result
    assert not sub(FnT((), env), takes_ident)  # a functor taking nothing is not one taking an identity


@pytest.mark.spec("D-2")
def test_higher_order_program_type_checks():
    c = check(parse(HIGHER_ORDER), G)
    assert G.names.show(c.types["with_id"]) == "Fn[[Fn[[Identity], Env], Identity], list[Env]]"
    assert G.names.show(c.types["mind"]) == "Fn[[Self], Mind]"


SHORT = 'def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[library()], tune={"time.active_every": 2})'


@pytest.mark.spec("D-2")
@pytest.mark.parametrize(
    "src, says",
    [
        (SHORT.replace("library()", 'social("x")'), "line 2, col 45: `social`(arg 1): expected Identity, got str"),
        (HIGHER_ORDER.replace("[social(idn), f(idn)]", "[idn, social(idn)]"), "returns list[Module]"),
        (HIGHER_ORDER.replace("with_id(xirang, idn)", "with_id(time, idn)"), "expected Fn[[Identity], Env]"),
        (SHORT.replace("library()", 'time(network="x")'), "`time` has no parameter `network` you can set"),
        (SHORT.replace("library()", 'time(heartbeat_seconds="x")'), "expected int, got str"),
        (SHORT.replace("library()", "design(library())"), "`design`(arg 1): expected Self, got Env"),
        (SHORT.replace("library()", "me"), "`me` is the mind itself and cannot be listed"),
        ("def mind(me: Env) -> Mind:\n    return operator(me)", "expected Self, got Env"),
        ("def mind(me: Mind) -> Env:\n    return library()", "the entry must read"),
        ("def mind(me: Self) -> Mind:\n    return compose(envs=[design(me)])", "`compose` needs organizer="),
        ("def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[gizmo()])", "unknown functor `gizmo`"),
        ("def mind(me: Self) -> Mind:\n    x: Gizmo = 1\n    return me", "inside a def only"),
        ("def f(m: Gizmo) -> Mind:\n    return m\n\ndef mind(me: Self) -> Mind:\n    return f(me)", "unknown type"),
        (SHORT.replace("library()", 'library(name="b", model=1)'), "no parameter `model`"),
        (SHORT.replace("operator(me), ", "operator(me), harness=organizer(), "), "expected Harness, got Organizer"),
    ],
)
def test_type_errors_name_the_position(src, says):
    with pytest.raises(DefinitionError) as e:
        check(parse(src), G)
    assert says in str(e.value)


@pytest.mark.spec("D-3")
def test_no_recursion():
    with pytest.raises(DefinitionError, match="cannot call itself"):
        check(parse("def f(m: Mind) -> Mind:\n    return f(m)\n\ndef mind(me: Self) -> Mind:\n    return f(me)"), G)
    later = "def f(m: Mind) -> Mind:\n    return g(m)\n\ndef g(m: Mind) -> Mind:\n    return m\n\n"
    with pytest.raises(DefinitionError, match="unknown functor `g`"):
        check(parse(later + "def mind(me: Self) -> Mind:\n    return f(me)"), G)
    with pytest.raises(DefinitionError, match="already a functor"):
        check(parse("def social(m: Mind) -> Mind:\n    return m\n\ndef mind(me: Self) -> Mind:\n    return me"), G)


# ---- evaluation ---------------------------------------------------------------------------------------------
@pytest.mark.spec("D-4")
def test_initial_design_is_the_operator_design():
    p = plan(INITIAL)
    assert p.envs() == ["design", "identity", "self", "social", "time", "user"]
    assert p.members["design"].binds == {"mind": "kernel"}
    assert p.routes == {"interactive": "llm_interactive", "background": "llm_background"}
    assert p.to_json() == plan("def mind(me: Self) -> Mind:\n    return extend(operator(me))").to_json()


@pytest.mark.spec("D-4")
def test_sharing_is_reference_and_application_is_generative():
    p = plan(HIGHER_ORDER)
    assert p.members["social"].binds == {"identity": "identity"}
    assert p.members["xirang"].binds == {"identity": "identity"}
    assert p.members["organizer"].args == {"policy": H}
    assert p.members["time"].args == {"heartbeat_seconds": 900}
    twice = HIGHER_ORDER.replace("*with_id(xirang, idn)", "*with_id(social, idn)")
    assert "two instances are named 'social'" in refused(twice)  # two applications, two instances
    named = twice.replace("return [social(idn), f(idn)]", 'return [social(idn), f(idn, name="social_b")]')
    p2 = plan(named)
    assert p2.members["social_b"].functor == "social" and p2.members["social_b"].binds == {"identity": "identity"}


@pytest.mark.spec("D-4")
def test_an_argument_joins_the_mind_and_implicit_requirements_stay_open():
    p = plan('def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[xirang(identity(name="id2"))])')
    assert p.members["xirang"].binds == {"identity": "id2"}
    assert "id2" in p.envs()  # the argument is a member though it was not listed
    assert plan(SHORT).members["library"].binds == {}  # social() in the operator design: resolved by interface later


@pytest.mark.spec("D-4")
def test_shared_llm_backend_is_one_member():
    src = HIGHER_ORDER.replace(
        'llm={"interactive": anthropic(model="claude-sonnet-5-5"), "background": anthropic(model="claude-haiku-5-5")}',
        'llm={"interactive": a, "background": a}',
    ).replace("    idn = identity()\n", '    idn = identity()\n    a = anthropic(model="claude-haiku-5-5")\n')
    p = plan(src)
    assert p.routes == {"interactive": "llm", "background": "llm"}
    assert [n for n, m in p.members.items() if m.kind == "llm"] == ["llm"]


@pytest.mark.spec("D-4")
def test_extend_is_a_functional_update():
    p = plan(
        "def mind(me: Self) -> Mind:\n"
        '    return extend(operator(me), add=[library()], remove=["social"], tune={"time.active_every": 2},\n'
        '                  params={"interactive": {"effort": "low"}})'
    )
    assert "library" in p.envs() and "social" not in p.envs()
    assert p.members["time"].args == {"active_every": 2}
    assert p.params == {"interactive": {"effort": "low"}}
    w = plan('def mind(me: Self) -> Mind:\n    return extend(operator(me), remove=["board"], tune={"gizmo.x": 1})')
    assert any("no environment 'board'" in x for x in w.warnings)
    assert any("no instance 'gizmo'" in x for x in w.warnings)
    inner = 'extend(operator(me), add=[xirang(identity(name="i2"))])'
    dep = f'def mind(me: Self) -> Mind:\n    return extend({inner}, remove=["i2"])'
    assert "cannot remove 'i2': xirang depends on it" in refused(dep)


def test_two_programs_with_the_same_plan_are_the_same_design():
    a = plan(SHORT)
    b = plan(
        "def add_library(m: Mind) -> Mind:\n"
        '    return extend(m, add=[library()], tune={"time.active_every": 2})\n\n'
        "def mind(me: Self) -> Mind:\n    return add_library(operator(me))"
    )
    assert a.to_json() == b.to_json()
    json.loads(a.to_json())


@pytest.mark.spec("D-5")
@pytest.mark.parametrize(
    "src, says",
    [
        (
            'def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[design(me, name="d2")])',
            "at most one design(me)",
        ),
        ("def mind(me: Self) -> Mind:\n    return extend(me, add=[library()])", "expected Mind, got Self"),
        (
            "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[design(operator(me), name='d2')])",
            "`design`(arg 1): expected Self, got Mind",
        ),
        ("def mind(me: Self) -> Mind:\n    return operator(operator(me))", "expected Self, got Mind"),
        (
            "def keep(me: Self) -> Self:\n    return me\n\ndef mind(me: Self) -> Mind:\n    return operator(keep(me))",
            "cannot return `me`",
        ),
        (
            "def f(ms: list[Self]) -> Mind:\n    return compose()\n\n"
            "def mind(me: Self) -> Mind:\n    return operator(me)",
            "whole type",
        ),
        ('def mind(me: Self) -> Mind:\n    return extend(operator(me), params={"x": me})', "cannot be stored"),
    ],
)
def test_me_is_only_the_fixed_point(src, says):
    assert says in refused(src)


def test_whole_mind_errors_point_at_the_users_call_and_label_operator_positions():
    msg = refused("def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[time(heartbeat_seconds=900)])")
    assert msg.startswith("line 2, col 12:")
    assert "of the operator's design" in msg
    assert "reserved for the mind's harness" in refused(SHORT.replace("library()", 'library(name="harness")'))
    assert 'blob("sha256:<64' in refused(
        SHORT.replace("library()", "library()], organizer=organizer(policy=blob('x')), add=[")
    )


# ---- the store ----------------------------------------------------------------------------------------------
def test_store_versions_blobs_and_pointer(tmp_path):
    s = DefinitionStore(tmp_path)
    assert s.versions() == [] and s.current() == 0 and s.source(0) == INITIAL
    ref = s.put_blob("[segments]\n")
    assert ref == blob_ref("[segments]\n") and s.blob(ref) == "[segments]\n"
    n = s.save(SHORT, "read more", parent=0)
    assert n == 1 and s.current() == 1 and s.source(1) == parse(SHORT).source
    assert s.meta(1) == {"version": 1, "reason": "read more", "parent": 0}
    (s.blobs / ref.removeprefix("sha256:")).write_text("tampered", encoding="utf-8")
    with pytest.raises(DefinitionError, match="damaged"):
        s.blob(ref)
    with pytest.raises(DefinitionError, match="no design version 7"):
        s.source(7)


def test_old_genomes_read_as_programs(tmp_path):
    g = tmp_path / "genome"
    g.mkdir()
    (g / "v1.toml").write_text(
        'version = 1\ncodec = "native"\nreason = "more books"\n'
        '[envs]\nadded = ["library", "social_b"]\nremoved = ["board"]\n[tunables]\n"time.active_every" = 2\n',
        encoding="utf-8",
    )
    (g / "v1.organizer.toml").write_text("[segments]\n", encoding="utf-8")
    (g / "current").write_text("1", encoding="utf-8")
    s = DefinitionStore(tmp_path, functor_of=lambda n: "social" if n == "social_b" else n)
    assert s.current() == 1 and s.meta(1)["reason"] == "more books"
    src = s.source(1)
    ref = blob_ref("[segments]\n")
    assert (
        src
        == parse(
            "def mind(me: Self) -> Mind:\n"
            f"    return extend(operator(me), add=[library(), social(name='social_b')], remove=['board'],"
            f" tune={{'time.active_every': 2}}, organizer=organizer(policy=blob('{ref}')))"
        ).source
    )
    assert s.has_blob(ref)
    p = plan(src)
    assert {"library", "social_b"} <= set(p.envs()) and p.members["time"].args == {"active_every": 2}


def test_a_helper_may_take_self_and_bindings_may_be_named():
    p = plan(
        "def base(me: Self) -> Mind:\n    return operator(me)\n\n"
        "def mind(me: Self) -> Mind:\n"
        '    idn = identity(name="id2")\n'
        "    return extend(base(me), add=[idn, xirang(identity=idn)])"
    )
    assert p.members["xirang"].binds == {"identity": "id2"}
    with pytest.raises(DefinitionError, match="given twice"):
        twice = "xirang(identity(), identity=identity())"
        check(parse(f"def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[{twice}])"), G)


def test_extend_bind_reaches_the_operators_instances():
    p = plan(
        "def mind(me: Self) -> Mind:\n"
        '    return extend(operator(me), add=[identity(name="id2")], bind={"social.identity": "id2"})'
    )
    assert p.members["social"].binds == {"identity": "id2"}
    assert "there is no instance 'nobody'" in refused(
        'def mind(me: Self) -> Mind:\n    return extend(operator(me), bind={"social.identity": "nobody"})'
    )
    w = plan('def mind(me: Self) -> Mind:\n    return extend(operator(me), bind={"gone.identity": "identity"})')
    assert any("no instance 'gone'" in x for x in w.warnings)


def test_adding_a_member_the_operator_also_has_is_merged():
    p = plan("def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[user()])")
    assert p.envs().count("user") == 1 and not p.warnings  # the operator also has it: one member, silently
    assert "two instances are named 'time'" in refused(
        "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[time(heartbeat_seconds=900)])"
    )


def test_a_def_value_takes_no_name():
    src = (
        "def lib(x: Identity) -> Env:\n    return library()\n\n"
        "def use(f: Fn[Identity, Env], i: Identity) -> Env:\n    return f(i, name='b')\n\n"
        "def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[use(lib, identity(name='i3'))])"
    )
    assert "takes no keyword arguments" in refused(src)


# ---- bounds -------------------------------------------------------------------------------------------------
from mindform.definition.bounds import Bounds, check_bounds, route_param_specs  # noqa: E402

LISTED = frozenset({"time", "user", "self", "identity", "social", "design", "library", "computer_net"})
B = Bounds(
    listed=LISTED,
    instances={"computer_net": "computer"},
    functors=frozenset({"time", "user", "self", "identity", "social", "design", "library", "computer"}),
    params={
        **PARAMS,
        "anthropic": {"model": ParamSpec("model", "str")},
        "organizer": {"policy": ParamSpec("policy", "str")},
    },
    models={
        "interactive": frozenset({"anthropic:claude-sonnet-5-5"}),
        "background": frozenset({"anthropic:claude-haiku-5-5"}),
    },
    configured={"interactive": "anthropic:claude-sonnet-5-5", "background": "anthropic:claude-haiku-5-5"},
    route_params={"interactive": route_param_specs({"effort": "medium", "max_tokens": 16000})},
)


def bounded(src: str, strict: bool = True):
    return check_bounds(plan(src), B, strict=strict)


@pytest.mark.spec("D-8")
@pytest.mark.parametrize(
    "change, says",
    [
        ("add=[board()]", "the functor 'board' is not available to you"),
        ("add=[library(), library(name='library_2')]", "at most 1 instance(s) of library"),
        ("add=[computer(name='computer_net')]", "unknown functor `computer`"),  # not in this catalog at all
        ('tune={"time.heartbeat_seconds": 10}', "heartbeat_seconds must be at least 60"),
        ('llm={"background": anthropic(model="claude-sonnet-5-5")}', "route background: anthropic:claude-sonnet-5-5"),
        ('params={"interactive": {"effort": "high"}}', "effort must be one of 'low', 'medium'"),
        ('params={"interactive": {"max_tokens": 100}}', "max_tokens must be at least 2000"),
        ('params={"interactive": {"speed": "fast"}}', "speed cannot be set"),
        ('params={"voice": {"effort": "low"}}', "there is no parameter route 'voice'"),
    ],
)
def test_strict_bounds_refuse_with_the_reason(change, says):
    with pytest.raises(DefinitionError) as e:
        bounded(f"def mind(me: Self) -> Mind:\n    return extend(operator(me), {change})")
    assert says in str(e.value)


@pytest.mark.spec("D-8")
def test_only_lower_and_pinned_by_name_and_functor():
    lower = '{"interactive": {"effort": "low", "max_tokens": 4000}}'
    p, notes = bounded(f"def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[library()], params={lower})")
    assert "library" in p.envs() and p.params == {"interactive": {"effort": "low", "max_tokens": 4000}} and not notes
    fake_time = OPERATOR.replace("envs=[time(),", 'envs=[library(name="time"),')
    with pytest.raises(DefinitionError, match="must stay as time"):
        bounded(fake_time)


@pytest.mark.spec("D-10")
def test_lenient_bounds_skip_what_this_run_lacks():
    src = (
        "def mind(me: Self) -> Mind:\n"
        '    return extend(operator(me), add=[library()], tune={"time.heartbeat_seconds": 10},\n'
        '                  llm={"background": anthropic(model="claude-sonnet-5-5")})'
    )
    gone = Bounds(**{**B.__dict__, "functors": B.functors - {"library"}})
    p, notes = check_bounds(plan(src), gone, strict=False)
    assert "library" not in p.envs()
    assert p.members["time"].args == {}  # back to the default
    assert p.routes["background"] == ""  # the kernel fills in the run's configured backend
    assert len(notes) == 3 and any("using anthropic:claude-haiku-5-5 in this run" in n for n in notes)
    nowhere = Bounds(**{**B.__dict__, "unavailable": frozenset({"identity"})})
    p2, notes2 = check_bounds(plan(INITIAL), nowhere, strict=True)  # unavailable is never an error
    assert "identity" not in p2.envs() and "social" in p2.envs()  # social() resolves identity by interface
    assert notes2 == ["identity is not available in this run (skipped)"]
    bound = plan('def mind(me: Self) -> Mind:\n    return extend(operator(me), add=[xirang(identity(name="i2"))])')
    p3, notes3 = check_bounds(
        bound, Bounds(**{**nowhere.__dict__, "functors": nowhere.functors | {"xirang"}}), strict=False
    )
    assert "xirang" not in p3.envs() and any("bound to i2" in n for n in notes3)


def test_without_design_the_fixed_point_is_trivial_but_removing_a_pinned_design_is_refused():
    p = plan('def mind(me: Self) -> Mind:\n    return extend(operator(me), remove=["design"])')
    assert "design" not in p.envs()  # well-formed; the bounds decide whether design may go
    with pytest.raises(DefinitionError, match="'design' is part of your kernel"):
        check_bounds(p, B, strict=True)
    without = Bounds(**{**B.__dict__, "pinned": ("time", "user", "self")})  # an operator that gave no design
    assert check_bounds(p, without, strict=True)[0].envs() == p.envs()


@pytest.mark.spec("D-9")
def test_the_operator_design_is_a_program_of_the_configuration():
    from mindform.definition.operator import operator_source

    src = operator_source(
        ["time", "user", "self", "identity", "social", "social_b", "design"],
        lambda n: "social" if n == "social_b" else n,
        {"interactive": "anthropic:claude-sonnet-5-5", "background": "anthropic:claude-haiku-5-5"},
        binds={("social_b", "identity"): "identity"},
    )
    assert "social(name='social_b')" in src and "design(me)" in src
    assert "bind={'social_b.identity': 'identity'}" in src
    own = check(parse(src), G)
    p = evaluate(own, G, operator_from(own, G))
    assert p.envs() == ["design", "identity", "self", "social", "social_b", "time", "user"]
    assert p.members["social_b"].binds == {"identity": "identity"}
    assert p.routes == {"interactive": "llm_interactive", "background": "llm_background"}
    shared = operator_source(["time", "user", "self"], str, {"interactive": "fake", "background": "fake"})
    q = evaluate(check(parse(shared), G), G)
    assert q.routes == {"interactive": "llm", "background": "llm"} and q.members["llm"].functor == "fake"


# ---- the short form of propose ------------------------------------------------------------------------------
from mindform.definition.edit import Edit, apply_edit  # noqa: E402


def test_short_proposals_merge_into_one_extend_of_the_operator_design():
    v1 = apply_edit(INITIAL, Edit(add=[("library", "library")], tune={"time.active_every": 2}))
    assert (
        v1
        == parse(
            "def mind(me: Self) -> Mind:\n"
            "    return extend(operator(me), add=[library()], tune={'time.active_every': 2})"
        ).source
    )
    v2 = apply_edit(v1, Edit(remove=["library", "social"], bind={"social.identity": "identity"}, organizer=H))
    assert "add=" not in v2 and "remove=['social']" in v2 and f"organizer=organizer(policy=blob('{H}'))" in v2
    v3 = apply_edit(v2, Edit(add=[("social", "social")], tune={"time.active_every": 3}))
    assert "remove=" not in v3 and "'time.active_every': 3" in v3
    for src in (v1, v2, v3):
        plan(src)  # each is a valid definition
    custom = apply_edit(HIGHER_ORDER, Edit(remove=["library"]))
    assert "def with_id(" in custom and "return extend(compose(" in custom and "remove=['library']" in custom
    assert "library" not in plan(custom).envs()
