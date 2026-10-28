"""M11: module packages — the manifest, loading into the catalog, the capability policy, `module check` and the
`mindform module` commands."""

from __future__ import annotations

import importlib.metadata
import json
import shutil
from pathlib import Path

import pytest
import tomli_w

from mindform.catalog import Catalog, Functor
from mindform.cli import main
from mindform.house_catalog import BUILTINS, build_mind, catalog
from mindform.modcheck import PINNED_PLAN, check_package
from mindform.module import Interface, Requirement
from mindform.packages import (
    CAPABILITIES,
    KINDS,
    LoadReport,
    Manifest,
    PackageError,
    allowed_of,
    load_package,
    manifest_of,
    parse_manifest,
    write_allowed,
)
from mindform.paths import REPO_ROOT

PACKAGES = REPO_ROOT / "testdata" / "packages"
HELLO = PACKAGES / "hello"


def _manifest(**over) -> str:
    data = {
        "id": "thing",
        "version": "1.2.3",
        "kind": "env",
        "entry": "mindform_hello:HelloEnv",
        "signature": {"provides": [{"name": "env", "version": 1}], "requires": []},
    }
    data.update(over)
    return tomli_w.dumps({k: v for k, v in data.items() if v is not None})


def _copy_package(src: Path, dst: Path, pid: str, *, python: str | None = None) -> Path:
    """A copy of a fixture package under a new id (and a new python package name, so imports do not collide)."""
    shutil.copytree(src, dst)
    text = (dst / "module.toml").read_text(encoding="utf-8").replace(f'id = "{src.name}"', f'id = "{pid}"')
    if python is not None:
        old = next(p.name for p in dst.iterdir() if p.is_dir() and p.name.startswith("mindform_"))
        (dst / old).rename(dst / python)
        text = text.replace(f"{old}:", f"{python}:")
    (dst / "module.toml").write_text(text, encoding="utf-8")
    return dst


# ---- the manifest ------------------------------------------------------------------------------------------
@pytest.mark.spec("S-9")
def test_manifest_parses_every_field_and_serializes_deterministically():
    m = parse_manifest((HELLO / "module.toml").read_text(encoding="utf-8"))
    assert m.id == "hello" and m.version == "0.1.0" and m.kind == "env" and m.entry == "mindform_hello:HelloEnv"
    assert m.make == "mindform_hello:make" and m.author == "tests" and m.licence == "MIT"
    assert m.config == {"greeting": {"type": "string", "default": "hello", "description": "what `hello.greet` answers"}}
    assert m.services == () and m.capabilities == () and m.out_of_process is False
    assert m.provides == (Interface("env", 1), Interface("hello", 1))
    assert m.requires == (Requirement("identity", 1, optional=True),)
    d = m.to_dict()
    assert set(d) == {"id", "version", "kind", "entry", "make", "description", "author", "licence", "config",
                      "services", "capabilities", "host", "signature"}  # fmt: skip
    assert json.dumps(d, sort_keys=True) == json.dumps(parse_manifest(m.to_toml()).to_dict(), sort_keys=True)
    assert parse_manifest(m.to_toml()) == m  # round trip


@pytest.mark.parametrize(
    ("over", "match"),
    [
        ({"id": "Bad Id"}, "id: invalid"),
        ({"id": "codec"}, "reserved for the mind's codec"),
        ({"id": "llm_x"}, "reserved for the mind's llm"),
        ({"version": "1.2"}, "not a semantic version"),
        ({"version": "v1.2.3"}, "not a semantic version"),
        ({"kind": "kernel"}, "kind 'kernel' is not one of"),
        ({"kind": "plugin"}, "not one of env, organizer"),
        ({"entry": "no_colon"}, "entry 'no_colon' is not"),
        ({"make": "a:b:c"}, "make 'a:b:c' is not"),
        ({"entry": None}, "missing 'entry'"),
        ({"signature": None}, "missing \\[signature\\]"),
        ({"config": {"x": {"default": 1}}}, "expected a table with a 'type'"),
        ({"config": {"x": {"type": "number"}}}, "x.type 'number' is not one of"),
        ({"config": {"x": {"type": "string", "unit": "s"}}}, "unknown keys unit"),
        ({"services": {"needs": ["gateway"]}}, "unknown 'gateway'"),
        ({"capabilities": {"needs": ["root"]}}, "unknown 'root'"),
        ({"capabilities": {"needs": "network"}}, "must be a list"),
        ({"host": {"out_of_process": "yes"}}, "must be true or false"),
        ({"host": {"sandbox": True}}, "\\[host\\]: unknown keys sandbox"),
        ({"host": {"timeout_s": -1}}, "timeout_s must be a positive number"),
        ({"host": {"budget_reset_s": "soon"}}, "budget_reset_s must be a positive number"),
        ({"signature": {"provides": [{"name": "env", "version": 1}], "requires": [{"version": 1}]}}, "needs a name"),
        ({"signature": {"provides": [{"name": "env", "version": "1"}]}}, "version must be a whole number"),
        ({"signature": {"provides": [{"name": "env", "version": 1, "protocol": "x"}]}}, "unknown keys protocol"),
        ({"signature": {"provides": [{"name": "hello", "version": 1}]}}, "an env package provides env v1"),
        ({"signature": {"provides": [], "requires": [{"name": "a", "many": "all"}]}}, "many must be true or false"),
        ({"extra": 1}, "unknown keys extra"),
        ({"description": 3}, "description must be a string"),
    ],
)
def test_manifest_validation_names_the_field(over, match):
    with pytest.raises(PackageError, match=match):
        parse_manifest(_manifest(**over))


def test_manifest_rejects_broken_toml():
    with pytest.raises(PackageError, match="not valid TOML"):
        parse_manifest("id = ")


def test_host_timing_settings_reach_the_remote_env(tmp_path, home):
    """Review A5/B2: `[host] timeout_s` and `budget_reset_s` are optional positive seconds, round-trip, and are
    what the out-of-process functor builds its `RemoteEnv` with (the defaults otherwise)."""
    from mindform.catalog import Args
    from mindform.config import MindConfig
    from mindform.env.remote import ACT_TIMEOUT_S, BUDGET_RESET_S

    m = parse_manifest(_manifest(host={"out_of_process": True, "timeout_s": 5, "budget_reset_s": 30}))
    assert (m.timeout_s, m.budget_reset_s) == (5.0, 30.0) and parse_manifest(m.to_toml()) == m
    assert m.to_dict()["host"] == {"out_of_process": True, "trust": "system", "timeout_s": 5.0, "budget_reset_s": 30.0}
    assert parse_manifest(_manifest()).to_dict()["host"] == {"out_of_process": False, "trust": "system"}
    pkg = tmp_path / "timed"
    pkg.mkdir()
    (pkg / "module.toml").write_text(m.to_toml(), encoding="utf-8")
    args = Args("thing", MindConfig.load(home.config_path), home, functor="thing")
    env = load_package(pkg).make(args)
    assert (env.timeout_s, env.budget_reset_s) == (5.0, 30.0)
    (pkg / "module.toml").write_text(_manifest(host={"out_of_process": True}), encoding="utf-8")
    env = load_package(pkg).make(args)
    assert (env.timeout_s, env.budget_reset_s) == (ACT_TIMEOUT_S, BUDGET_RESET_S)


def test_known_sets():
    assert KINDS == ("env", "organizer", "codec", "llm", "router", "harness")
    assert CAPABILITIES == ("network", "subprocess", "docker", "files")


# ---- loading one package ------------------------------------------------------------------------------------
@pytest.mark.spec("S-9")
def test_load_package_imports_reconciles_and_resolves_make(home):
    f = load_package(HELLO)
    assert f.id == "hello" and f.kind == "env" and f.origin == str(HELLO) and f.config == ("greeting",)
    assert f.cls.__name__ == "HelloEnv" and f.manifest["id"] == "hello" and f.manifest["allowed"] == []
    assert f.type() == ((Requirement("identity", 1, optional=True),), (Interface("env", 1), Interface("hello", 1)))
    # the manifest's `make` reads the greeting from the mind's config
    from mindform.catalog import Args
    from mindform.config import MindConfig

    config = MindConfig({**MindConfig.load(home.config_path).data, "hello": {"greeting": "yo"}})
    env = f.make(Args("hello", config, home, functor="hello"))
    assert env.greeting == "yo" and env.name == "hello"


def test_load_package_falls_back_to_from_args_then_to_the_bare_class(tmp_path):
    pkg = tmp_path / "fa"
    (pkg / "mindform_fa").mkdir(parents=True)
    (pkg / "mindform_fa" / "__init__.py").write_text(
        "from mindform.env.base import Env\n\n\nclass A(Env):\n    name = 'fa'\n\n    def __init__(self, tag='bare'):\n"
        "        super().__init__()\n        self.tag = tag\n\n    @classmethod\n    def from_args(cls, args):\n"
        "        return cls('from_args')\n\n\nclass B(Env):\n    name = 'fb'\n",
        encoding="utf-8",
    )
    (pkg / "module.toml").write_text(_manifest(id="fa", entry="mindform_fa:A"), encoding="utf-8")
    assert load_package(pkg).make(None).tag == "from_args"
    (pkg / "module.toml").write_text(_manifest(id="fb", entry="mindform_fa:B"), encoding="utf-8")
    assert load_package(pkg).make(None).name == "fb"


@pytest.mark.spec("S-9")
def test_load_package_refusals(tmp_path):
    with pytest.raises(PackageError, match="\\[signature\\] requires \\(identity v1\\) but the class requires \\(\\)"):
        load_package(PACKAGES / "badsig")
    with pytest.raises(PackageError, match="needs the capabilities network the operator has not allowed"):
        load_package(PACKAGES / "greedy")
    pkg = tmp_path / "p"
    pkg.mkdir()
    shutil.copytree(HELLO / "mindform_hello", pkg / "mindform_hello")  # the entries below resolve in this package
    (pkg / "module.toml").write_text(_manifest(entry="mindform_nowhere:X"), encoding="utf-8")
    with pytest.raises(PackageError, match="cannot import 'mindform_nowhere'"):
        load_package(pkg)
    (pkg / "module.toml").write_text(_manifest(entry="mindform_hello:HELLO"), encoding="utf-8")
    with pytest.raises(PackageError, match="not a Module class"):
        load_package(pkg)
    (pkg / "module.toml").write_text(_manifest(entry="mindform_hello:nothing"), encoding="utf-8")
    with pytest.raises(PackageError, match="has no attribute 'nothing'"):
        load_package(pkg)
    (pkg / "module.toml").write_text(
        _manifest(kind="codec", entry="mindform_hello:HelloEnv", signature={"provides": [{"name": "codec"}]}),
        encoding="utf-8",
    )
    with pytest.raises(PackageError, match="is a 'env' module, the manifest says 'codec'"):
        load_package(pkg)
    (pkg / "module.toml").write_text(
        _manifest(entry="mindform_hello:HelloEnv", signature={"provides": [{"name": "env", "version": 1}]}),
        encoding="utf-8",
    )
    with pytest.raises(PackageError, match="provides \\(env v1\\) but the class provides \\(env v1, hello v1\\)"):
        load_package(pkg)
    with pytest.raises(PackageError, match="module.toml"):
        load_package(tmp_path / "missing")


@pytest.mark.spec("S-10")
def test_same_named_python_packages_get_their_own_code(tmp_path):
    """Review A3: two module packages bundling a Python package of the same name (`mindform_dup`) import under
    their own namespaces; nothing goes on sys.path; an entry that is not in the directory comes from the
    environment (a manifest written from a builtin)."""
    import sys

    from mindform.env.board import BoardEnv

    cat = Catalog(BUILTINS.functors())
    reports = cat.load([PACKAGES / "dup_a", PACKAGES / "dup_b"])
    assert [(r.id, r.ok, r.reason) for r in reports] == [("dup_a", True, None), ("dup_b", True, None)]
    a, b = cat.get("dup_a").cls, cat.get("dup_b").cls
    assert a is not b and (a.tag, b.tag) == ("a", "b") and (a.name, b.name) == ("dup_a", "dup_b")
    assert (
        a.__module__ == "mindform_modules.dup_a.mindform_dup" and b.__module__ == "mindform_modules.dup_b.mindform_dup"
    )
    assert "mindform_dup" not in sys.modules and not any(str(PACKAGES) in p for p in sys.path)
    assert sys.modules["mindform_modules.dup_b.mindform_dup.tag"].TAG == "b"  # the relative import, namespaced too
    assert check_package(PACKAGES / "dup_b", catalog=Catalog(BUILTINS.functors())).ok  # the check imports it too
    # the same directory name elsewhere replaces the namespace; the earlier class keeps its code
    other = _copy_package(PACKAGES / "dup_a", tmp_path / "dup_a", "dup_a")
    (other / "mindform_dup" / "tag.py").write_text('TAG = "a2"\n', encoding="utf-8")
    assert load_package(other).cls.tag == "a2" and a.tag == "a"
    # an entry outside the directory: the builtin class, imported from the environment
    pkg = tmp_path / "board2"
    pkg.mkdir()
    text = manifest_of(BUILTINS.get("board")).to_toml().replace('id = "board"', 'id = "board2"')
    (pkg / "module.toml").write_text(text, encoding="utf-8")
    assert load_package(pkg).cls is BoardEnv


@pytest.mark.spec("S-10")
def test_a_package_that_exits_at_import_is_a_load_report(tmp_path):
    """Review A6: an import that calls sys.exit() (or raises anything else) fails that package, not the house."""
    pkg = tmp_path / "quitter"
    (pkg / "mindform_quitter").mkdir(parents=True)
    (pkg / "mindform_quitter" / "__init__.py").write_text("import sys\n\nsys.exit(3)\n", encoding="utf-8")
    (pkg / "module.toml").write_text(_manifest(id="quitter", entry="mindform_quitter:X"), encoding="utf-8")
    with pytest.raises(PackageError, match="cannot import 'mindform_quitter': SystemExit: 3"):
        load_package(pkg)
    cat = Catalog(BUILTINS.functors())
    reports = cat.load([pkg, HELLO])
    assert [(r.id, r.ok) for r in reports] == [("quitter", False), ("hello", True)]
    assert "SystemExit: 3" in reports[0].reason and "quitter" not in cat and "hello" in cat
    pkg2 = tmp_path / "interrupted"  # its own directory: no stale bytecode of the same size and second
    (pkg2 / "mindform_interrupted").mkdir(parents=True)
    (pkg2 / "mindform_interrupted" / "__init__.py").write_text("raise KeyboardInterrupt\n", encoding="utf-8")
    (pkg2 / "module.toml").write_text(_manifest(id="interrupted", entry="mindform_interrupted:X"), encoding="utf-8")
    with pytest.raises(KeyboardInterrupt):  # the operator's Ctrl-C is not a package's failure
        cat.load([pkg2])


# ---- the capability policy ---------------------------------------------------------------------------------
@pytest.mark.spec("S-10")
def test_allowed_toml_policy(tmp_path):
    pkg = _copy_package(PACKAGES / "greedy", tmp_path / "greedy", "greedy")
    assert allowed_of(pkg) == ()
    with pytest.raises(PackageError, match="network"):
        load_package(pkg)
    assert load_package(pkg, allow=("network",)).manifest["allowed"] == ["network"]  # the operator's flag
    write_allowed(pkg, ["network", "files"])
    assert allowed_of(pkg) == ("files", "network")
    f = load_package(pkg)
    assert f.manifest["capabilities"] == ["network"] and f.manifest["allowed"] == ["files", "network"]
    (pkg / "allowed.toml").write_text('allowed = ["root"]\n', encoding="utf-8")
    with pytest.raises(PackageError, match="allowed.toml: unknown capability 'root'"):
        load_package(pkg)
    (pkg / "allowed.toml").write_text("allowed = 1\n", encoding="utf-8")
    with pytest.raises(PackageError, match="must be a list"):
        allowed_of(pkg)


# ---- the catalog --------------------------------------------------------------------------------------------
@pytest.mark.spec("S-10")
def test_catalog_load_order_no_shadowing_and_isolation(tmp_path, monkeypatch):
    cat = Catalog(BUILTINS.functors())
    board_clone = _copy_package(HELLO, tmp_path / "board", "board", python="mindform_boardclone")
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "module.toml").write_text("id = \n", encoding="utf-8")
    # an entry point whose module exposes PACKAGE_DIR
    (tmp_path / "ep").mkdir()
    (tmp_path / "ep" / "hello_ep.py").write_text(f"PACKAGE_DIR = {str(HELLO)!r}\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path / "ep"))
    ep = importlib.metadata.EntryPoint(name="hello", value="hello_ep", group="mindform.modules")
    bad_ep = importlib.metadata.EntryPoint(name="gone", value="hello_ep_missing", group="mindform.modules")
    reports = cat.load([ep, bad_ep, board_clone, broken, PACKAGES / "badsig", PACKAGES / "greedy", HELLO])
    assert [(r.id, r.origin, r.ok) for r in reports] == [
        ("hello", "entry_point:hello", True),
        (None, "entry_point:gone", False),
        ("board", str(board_clone), False),
        (None, str(broken), False),
        ("badsig", str(PACKAGES / "badsig"), False),
        ("greedy", str(PACKAGES / "greedy"), False),
        ("hello", str(HELLO), False),
    ]
    assert "cannot load 'hello_ep_missing'" in reports[1].reason
    assert "already registered (from builtin); no shadowing" in reports[2].reason
    assert "not valid TOML" in reports[3].reason and reports[3].manifest is None
    assert "[signature] requires" in reports[4].reason and reports[4].manifest["id"] == "badsig"
    assert "not allowed" in reports[5].reason and reports[5].manifest["capabilities"] == ["network"]
    assert "already registered (from entry_point:hello)" in reports[6].reason  # the earlier source wins
    assert cat.reports == reports and isinstance(reports[0], LoadReport)
    assert "hello" in cat and cat.get("hello").origin == "entry_point:hello" and "badsig" not in cat
    assert cat.get("board").origin == "builtin" and cat.get("board").cls is BUILTINS.get("board").cls
    assert reports[0].to_dict()["manifest"]["version"] == "0.1.0"


@pytest.mark.spec("S-10")
def test_assembly_catalog_reads_var_modules_and_minds_use_it(home, tmp_path, monkeypatch):
    modules = tmp_path / "modules"
    modules.mkdir()
    shutil.copytree(HELLO, modules / "hello")
    shutil.copytree(PACKAGES / "greedy", modules / "greedy")
    (modules / "notes.txt").write_text("not a package", encoding="utf-8")
    monkeypatch.setenv("MINDFORM_MODULES", str(modules))
    cat = catalog()
    assert set(cat.ids()) == {*BUILTINS.ids(), "hello"} and [r.id for r in cat.reports] == ["greedy", "hello"]
    assert cat.get("hello").origin == str(modules / "hello")
    assert catalog(tmp_path / "nowhere").ids() == BUILTINS.ids()  # no directory: the builtins
    data = __import__("tomllib").loads(home.config_path.read_text(encoding="utf-8"))
    data["envs"] = {"enabled": ["time", "user", "self", "design", "hello"]}
    data["hello"] = {"greeting": "hey"}
    data.setdefault("llm", {})["profile"] = "test"
    home.config_path.write_text(tomli_w.dumps(data), encoding="utf-8")
    mind = build_mind(home)  # the default catalog: builtins + var/modules
    hello = mind.composition.get("hello")
    assert hello is not None and hello.greeting == "hey" and "hello.greet" in mind.env.actions()
    assert mind.catalog.get("hello").manifest["id"] == "hello"


def test_functor_fields_default_to_builtin():
    f = Functor("probe", BUILTINS.get("board").cls, lambda a: None)
    assert f.origin == "builtin" and f.manifest is None
    assert all(f.origin == "builtin" and f.manifest is None for f in BUILTINS.functors())


# ---- manifest_of ------------------------------------------------------------------------------------------
def test_manifest_of_a_builtin_is_a_valid_starting_point():
    m = manifest_of(BUILTINS.get("social"))
    assert m.id == "social" and m.kind == "env" and m.entry == "mindform.env.social:SocialEnv"
    assert m.make == "mindform.assembly:_make_social" and set(m.config) == {"relay", "contacts", "allow_unverified"}
    assert m.requires == (Requirement("identity", 1),) and [i.name for i in m.provides] == ["env"]
    assert parse_manifest(m.to_toml()) == m
    assert manifest_of(BUILTINS.get("organizer")).make is None  # a lambda has no importable name
    assert manifest_of(load_package(HELLO)) == parse_manifest((HELLO / "module.toml").read_text(encoding="utf-8"))
    assert isinstance(manifest_of(BUILTINS.get("meta")), Manifest)


# ---- module check -------------------------------------------------------------------------------------------
@pytest.mark.spec("S-11")
def test_check_package_passes_every_level_for_hello():
    result = check_package(HELLO, catalog=Catalog(BUILTINS.functors()), tests=True)
    assert result.ok and result.id == "hello"
    assert [(lv.level, lv.name, lv.ok) for lv in result.levels] == [
        (1, "manifest", True), (2, "import", True), (3, "signature", True), (4, "composition", True), (5, "tests", True)
    ]  # fmt: skip
    assert "configuration keys read: greeting" in result.levels[1].detail
    assert "(identity? v1) -> (env v1, hello v1)" in result.levels[2].detail
    assert "identity? v1 -> nobody provides it (optional)" in result.levels[3].notes
    assert "11 members" in result.levels[3].detail and "hello" in result.levels[3].detail
    assert "1 passed" in result.levels[4].detail
    d = result.to_dict()
    assert set(d) == {"target", "id", "ok", "levels"} and d["levels"][0]["ok"] is True
    without = check_package(HELLO, catalog=Catalog(BUILTINS.functors()))
    assert without.ok and without.levels[4].ok is None  # tests not run


@pytest.mark.spec("S-11")
def test_check_package_stops_at_the_failing_level(tmp_path):
    cat = Catalog(BUILTINS.functors())
    r = check_package(PACKAGES / "badsig", catalog=cat)
    assert not r.ok and [lv.ok for lv in r.levels] == [True, True, False]
    assert "[signature] requires" in r.levels[2].detail
    r = check_package(PACKAGES / "greedy", catalog=cat)
    assert not r.ok and len(r.levels) == 1 and "not allowed" in r.levels[0].detail
    assert check_package(PACKAGES / "greedy", catalog=cat, allow=("network",)).ok
    clone = _copy_package(HELLO, tmp_path / "board", "board", python="mindform_boardclone2")
    r = check_package(clone, catalog=cat)
    assert not r.ok and "already registered (from builtin)" in r.levels[0].detail
    r = check_package("nonsense", catalog=cat)
    assert not r.ok and "no package directory and no functor" in r.levels[0].detail
    # review B4: a manifest-only listing of registered ids stands in for a catalog that imported nothing
    from mindform.packages import registered_ids

    modules = tmp_path / "modules"
    shutil.copytree(HELLO, modules / "hello")
    shutil.copytree(PACKAGES / "greedy", modules / "greedy")
    listed = registered_ids(modules, entry_points=False, builtins=["board"])
    assert listed == {"board": "builtin", "greedy": str(modules / "greedy"), "hello": str(modules / "hello")}
    assert registered_ids(modules, entry_points=False, skip=[modules / "hello"]) == {"greedy": str(modules / "greedy")}
    r = check_package(HELLO, catalog=cat, registered=listed)
    assert not r.ok and f"already registered (from {modules / 'hello'})" in r.levels[0].detail
    assert check_package(modules / "hello", catalog=cat, registered=listed).ok  # itself
    # the check in its own interpreter (the installer's way)
    from mindform.modcheck import main as check_main

    assert check_main([str(HELLO), "--json", "--modules", str(modules)]) == 1  # hello is taken under modules
    assert check_main([str(HELLO), "--json", "--modules", str(modules), "--replacing", str(modules / "hello")]) == 0
    # a package whose requirement nobody in the pinned kernel provides fails the static composition
    needy = _copy_package(HELLO, tmp_path / "needy", "needy", python="mindform_needy")
    init = needy / "mindform_needy" / "__init__.py"
    init.write_text(init.read_text(encoding="utf-8").replace("optional=True", "optional=False"), encoding="utf-8")
    toml = needy / "module.toml"
    toml.write_text(toml.read_text(encoding="utf-8").replace("optional = true", "optional = false"), encoding="utf-8")
    r = check_package(needy, catalog=cat)
    assert [lv.ok for lv in r.levels] == [True, True, True, False]
    assert "requires identity v1, which no module provides (missing)" in r.levels[3].detail
    assert "identity v1 -> nobody provides it" in r.levels[3].notes


def test_check_package_of_builtins_and_kernel_members():
    cat = Catalog(BUILTINS.functors())
    for fid in ("board", "meta", "fake", "router", "organizer", "harness", "design"):
        r = check_package(fid, catalog=cat)
        assert r.ok, (fid, [lv.to_dict() for lv in r.levels])
        assert "a builtin functor" in r.levels[0].notes[0]
    assert PINNED_PLAN["codec"] == "meta" and PINNED_PLAN["llm"] == "fake"
    r = check_package("xirang", catalog=cat)  # yields nothing without a deployment: the static check stands alone
    assert r.ok and "yielded nothing" in r.levels[1].detail and "yields nothing" in r.levels[3].notes[-1]


# ---- the commands -------------------------------------------------------------------------------------------
def test_cli_module_list_check_manifest(tmp_path, capsys, monkeypatch):
    modules = tmp_path / "modules"
    modules.mkdir()
    shutil.copytree(HELLO, modules / "hello")
    shutil.copytree(PACKAGES / "greedy", modules / "greedy")
    monkeypatch.setenv("MINDFORM_MODULES", str(modules))
    assert main(["module", "list"]) == 0
    out = capsys.readouterr().out
    assert "hello          0.1.0    env" in out and "builtin" in out and "greedy" in out and "refused:" in out
    assert main(["module", "list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    by_id = {r["id"]: r for r in rows}
    assert by_id["hello"]["status"] == "loaded" and by_id["hello"]["origin"] == str(modules / "hello")
    assert by_id["greedy"]["status"] == "refused" and by_id["greedy"]["capabilities"] == ["network"]
    assert by_id["board"]["status"] == "builtin" and by_id["board"]["signer"] is None
    assert set(rows[0]) == {"id", "version", "kind", "origin", "signer", "capabilities", "allowed", "host", "status",
                            "reason"}  # fmt: skip
    assert main(["module", "check", "hello"]) == 0  # a loaded package by id
    assert "hello: ok" in capsys.readouterr().out
    # review R2: the loaded package checked by its own path is itself, not a conflict
    assert main(["module", "check", str(modules / "hello")]) == 0
    out = capsys.readouterr().out
    assert "hello: ok" in out and "checked as itself" in out
    assert main(["module", "check", str(HELLO)]) == 1  # the same id from another directory: shadowing
    assert f"already registered (from {modules / 'hello'})" in capsys.readouterr().out
    assert main(["module", "check", str(PACKAGES / "badsig"), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False and data["levels"][-1]["name"] == "signature"
    assert main(["module", "check", str(modules / "greedy"), "--allow", "network"]) == 0
    assert "allowed: network" in capsys.readouterr().out
    assert main(["module", "manifest", "board"]) == 0
    text = capsys.readouterr().out
    assert 'id = "board"' in text and "mindform.env.board:BoardEnv" in text and parse_manifest(text).id == "board"
    assert main(["module", "manifest", "nonsense"]) == 1
    assert main(["module", "--modules", str(tmp_path / "none"), "list"]) == 0
    assert "hello" not in capsys.readouterr().out
