"""Kinds, the standard vocabulary (append-only) and the denylist."""

from __future__ import annotations

import copy
import json

import pytest
from nacl.signing import SigningKey

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.keys import Signer, b64, unb64
from mindform.xirang import vocab
from mindform.xirang.vocab import Denied, KindResolver, VocabError

DESIGN_KINDS = (  # the M7 standard vocabulary (design §4.3)
    "room spring_garden computer window bookshelf sofa rug coffee_table floor_lamp wall_clock wall_shelf "
    "floor_cushion mic_stand plant_tall poster fairy_lights keyboard_instrument koto weeping_cherry koi_pond "
    "stone_lantern ambient path tree bench well sign box"
).split()


def scoped(*purposes: str) -> ScopedSigner:
    return ScopedSigner(Signer(SigningKey.generate(), {"*": "auto"}).handle("t"), set(purposes))


@pytest.fixture
def steward() -> ScopedSigner:
    return scoped("vocab", "denylist")


def plot_kind(**over) -> dict:
    kind = {
        "id": "plot/lamp",
        "label": "Lamp",
        "params": {"type": "object", "properties": {"color": {"type": "string", "maxLength": 16}}},
        "state": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        "initial": {"on": False},
        "bbox": [0.4, 1.2, 0.4],
        "uses": [{"id": "toggle", "label": "Toggle the lamp", "args": {"type": "object"}}],
        "script": "export function onUse(s) { return { state: { on: !s.on } }; }",
    }
    kind.update(over)
    return kind


@pytest.mark.spec("X-22")
def test_std_vocabulary_is_the_design_table():
    kinds = vocab.load_std()
    assert [k["id"] for k in kinds] == sorted(f"std/{n}@1" for n in DESIGN_KINDS)
    by = {k["id"]: k for k in kinds}
    assert by["std/keyboard_instrument@1"]["instrument"] == "piano"
    assert by["std/koto@1"]["instrument"] == "koto"
    assert by["std/spring_garden@1"]["bbox"] == [13.2, 7, 31.6]
    assert by["std/room@1"]["bbox"]["param"] == "size"
    assert {u["id"] for u in by["std/stone_lantern@1"]["uses"]} == {"light", "douse"}
    assert {u["id"] for u in by["std/window@1"]["uses"]} == {"open", "close"}
    assert by["std/computer@1"]["initial"] == {"on": True, "title": "terminal", "text": ""}
    for kind in kinds:
        assert "author" not in kind and "sig" not in kind
        assert not kind["uses"] or kind.get("script")  # no uses without a script [X-23]


def test_load_std_checks_file_names_and_scripts(tmp_path):
    src = vocab.STD_DIR / "window.json"
    (tmp_path / "door.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(VocabError, match="does not match the file name"):
        vocab.load_std(tmp_path)
    (tmp_path / "door.json").unlink()
    (tmp_path / "window.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(VocabError, match="has no uses"):  # uses but its script is missing
        vocab.load_std(tmp_path)
    (tmp_path / "window.js").write_text((vocab.STD_DIR / "window.js").read_text(encoding="utf-8"), encoding="utf-8")
    two = json.loads(src.read_text(encoding="utf-8")) | {"id": "std/window@2", "label": "Window (new)"}
    (tmp_path / "window@2.json").write_text(json.dumps(two), encoding="utf-8")
    (tmp_path / "window@2.js").write_text("export function onUse(s) { return { state: s }; }", encoding="utf-8")
    kinds = vocab.load_std(tmp_path)
    assert [k["id"] for k in kinds] == ["std/window@1", "std/window@2"]
    assert all(k["script"] for k in kinds)


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "object", "properties": {"x": {"type": "string", "pattern": "^a"}}},  # not enforced: refused
        {"type": "object", "oneOf": []},
        {"type": "object", "properties": {"x": {"type": "text"}}},
        {"type": "object", "properties": {"x": {"type": ["string", "string"]}}},
        {"type": "object", "properties": {"x": {"minLength": -1}}},
        {"type": "object", "properties": {"x": {"enum": []}}},
        {"type": "array"},  # parameters are an object
    ],
)
@pytest.mark.spec("X-22")
def test_kind_schemas_use_only_enforced_keywords(schema):
    with pytest.raises(VocabError):
        vocab.check_kind(plot_kind(params=schema, author="x", sig="y"), std=False)


@pytest.mark.spec("X-22")
@pytest.mark.spec("X-23")
def test_check_kind_structure():
    signer = scoped("kind")
    good = plot_kind(author=signer.public_key, sig=b64(bytes(64)))
    vocab.check_kind(good, std=False)
    with pytest.raises(VocabError, match="bad kind id"):
        vocab.check_kind(good, std=True)  # a plot kind is not a standard kind
    with pytest.raises(VocabError, match="unexpected fields"):
        vocab.check_kind({**good, "id": "std/lamp@1"}, std=True)  # standard kinds carry no author/sig
    with pytest.raises(VocabError, match="missing"):
        vocab.check_kind({k: v for k, v in good.items() if k != "sig"}, std=False)
    with pytest.raises(VocabError, match="has no uses"):
        vocab.check_kind({**good, "script": ""}, std=False)
    with pytest.raises(VocabError, match="initial state"):
        vocab.check_kind({**good, "initial": {"on": "yes"}}, std=False)
    with pytest.raises(VocabError, match="bbox parameter"):
        vocab.check_kind({**good, "bbox": {"param": "size", "default": [1, 1, 1]}}, std=False)
    with pytest.raises(VocabError, match="bbox"):
        vocab.check_kind({**good, "bbox": [1, 0, 1]}, std=False)
    with pytest.raises(VocabError, match="script"):
        vocab.check_kind({**good, "script": "x" * (64 * 1024 + 1)}, std=False)
    uses = [{"id": f"u{i}", "label": "Use", "args": {"type": "object"}} for i in range(17)]
    with pytest.raises(VocabError, match="uses"):
        vocab.check_kind({**good, "uses": uses}, std=False)
    with pytest.raises(VocabError, match="who"):
        vocab.check_kind({**good, "uses": [{**good["uses"][0], "who": "owner"}]}, std=False)


def test_label_is_injected_into_every_kind():
    sofa = KindResolver.std().resolve("std/sofa@1")
    assert sofa["params"]["additionalProperties"] is False and "label" not in sofa["params"]["properties"]
    schema = vocab.params_schema(sofa)
    from mindform import schema_check

    assert schema_check.validate(schema, {"label": "Old sofa"}) == []
    assert schema_check.validate(schema, {"label": "x" * 81})
    assert schema_check.validate(schema, {"colour": "red"})
    assert vocab.display_label({"params": {"label": "Old sofa"}}, sofa) == "Old sofa"
    assert vocab.display_label({"params": {}}, sofa) == "Sofa"


@pytest.mark.spec("X-6")
def test_extent_from_box_parameter_and_path():
    std = KindResolver.std()
    assert vocab.extent(std.resolve("std/sofa@1"), {}) == (2.0, 0.9, 0.85)
    assert vocab.extent(std.resolve("std/room@1"), {}) == (6.4, 2.8, 5.2)
    assert vocab.extent(std.resolve("std/room@1"), {"size": [10, 3, 8]}) == (10, 3, 8)
    assert vocab.extent(std.resolve("std/box@1"), {"size": [0.5, 2, 0.5]}) == (0.5, 2, 0.5)
    path = std.resolve("std/path@1")
    assert vocab.extent(path, {"points": [[-3, 0], [5, 1]], "width": 1}) == (11, 0.1, 3)  # symmetric about pos
    for bad in ({"points": [], "width": 1}, {"points": [[0, 0]], "width": 0}, {"points": [[0]], "width": 1}):
        with pytest.raises(VocabError):
            vocab.extent(path, bad)
    with pytest.raises(VocabError):
        vocab.extent(std.resolve("std/box@1"), {"size": [1, -1, 1]})


@pytest.mark.spec("X-22")
@pytest.mark.spec("X-37")
async def test_vocab_is_signed_by_the_steward(steward):
    kinds = vocab.load_std()
    doc = await vocab.make_vocab(kinds, 1, steward)
    assert doc["author"] == steward.public_key and [k["id"] for k in doc["kinds"]] == [k["id"] for k in kinds]
    assert vocab.verify_vocab(doc, steward.public_key)
    assert not vocab.verify_vocab(doc, scoped("vocab").public_key)
    tampered = copy.deepcopy(doc)
    tampered["kinds"][0]["label"] = "Changed"
    assert not vocab.verify_vocab(tampered, steward.public_key)
    script = copy.deepcopy(doc)
    k = next(k for k in script["kinds"] if k.get("script"))
    k["script"] += "\n// more"
    assert not vocab.verify_vocab(script, steward.public_key)  # scripts are covered by the signature
    assert vocab.doc_hash(doc) == canon.digest(canon.unsigned(doc))
    with pytest.raises(PermissionError):
        await vocab.make_vocab(kinds, 1, scoped("record"))


@pytest.mark.spec("X-38")
@pytest.mark.spec("X-22")
async def test_vocabulary_only_grows(steward):
    kinds = vocab.load_std()
    v1 = await vocab.make_vocab(kinds, 1, steward)
    lamp = {k: v for k, v in plot_kind(id="std/lamp@1").items()}
    v2 = await vocab.make_vocab([*kinds, lamp], 2, steward)
    vocab.check_successor(v1, v2)
    with pytest.raises(VocabError, match="not above"):
        vocab.check_successor(v2, v1)
    changed = [dict(k, label="Big sofa") if k["id"] == "std/sofa@1" else k for k in kinds]
    with pytest.raises(VocabError, match="std/sofa@1"):
        vocab.check_successor(v1, await vocab.make_vocab(changed, 2, steward))
    dropped = [k for k in kinds if k["id"] != "std/well@1"]
    with pytest.raises(VocabError, match="std/well@1"):
        vocab.check_successor(v1, await vocab.make_vocab(dropped, 2, steward))
    sofa2 = dict(next(k for k in kinds if k["id"] == "std/sofa@1"), id="std/sofa@2", label="Big sofa")
    vocab.check_successor(v1, await vocab.make_vocab([*kinds, sofa2], 2, steward))  # a change is a new @N


@pytest.mark.spec("X-22")
async def test_kind_resolver_prefers_plot_kinds_and_keeps_old_versions(steward):
    author = scoped("kind")
    lamp = await vocab.sign_kind(author, plot_kind())
    assert lamp["author"] == author.public_key and vocab.kind_attributed(lamp)
    assert not vocab.kind_attributed({**lamp, "label": "Not mine"})
    kinds = vocab.load_std()
    v1 = await vocab.make_vocab(kinds, 1, steward)
    sofa2 = dict(next(k for k in kinds if k["id"] == "std/sofa@1"), id="std/sofa@2")
    v2 = await vocab.make_vocab([*kinds, sofa2], 2, steward)
    res = KindResolver.from_vocabs([v1, v2]).with_plot([lamp])
    assert res.resolve("plot/lamp") is lamp and res("std/sofa@1") and res("std/sofa@2")
    assert res.is_std("std/sofa@1") and not res.is_std("plot/lamp") and res.resolve("plot/none") is None
    assert res.with_plot([]).resolve("plot/lamp") is None


@pytest.mark.spec("X-37")
@pytest.mark.spec("X-39")
async def test_denylist(steward):
    key = scoped("action").public_key
    lantern = KindResolver.std().resolve("std/stone_lantern@1")
    h = vocab.kind_script_hash(lantern)
    doc = await vocab.make_denylist(3, steward, plots=[(2, -1)], keys=[key], authors=[key], scripts=[h])
    assert doc["plots"] == [[2, -1]] and vocab.verify_denylist(doc, steward.public_key)
    assert not vocab.verify_denylist({**doc, "keys": []}, steward.public_key)
    assert not vocab.verify_denylist(doc, key)
    with pytest.raises(VocabError):
        vocab.check_denylist({**doc, "assets": ["not-a-hash"]})
    deny = Denied.of(doc)
    assert (2, -1) in deny.plots and key in deny.keys and deny.kind(lantern)
    assert not deny.kind(KindResolver.std().resolve("std/window@1"))
    assert Denied.of(None) == Denied() and not Denied().kind(lantern)


def test_key_and_signature_syntax():
    key = scoped("action").public_key
    assert vocab.valid_key(key)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    loose = key[:-2] + alphabet[alphabet.index(key[-2]) ^ 1] + "="  # same bytes, a padding bit set
    assert unb64(loose) == unb64(key)
    assert not vocab.valid_key(loose)  # not canonical base64
    assert not vocab.valid_key(b64(bytes([1]) + bytes(31)))  # the identity: a small-order point
    assert not vocab.valid_key(b64(bytes(32)))
    assert not vocab.valid_key(key.rstrip("="))
    assert vocab.valid_sig(b64(bytes(64))) and not vocab.valid_sig(b64(bytes(63))) and not vocab.valid_sig(None)
    assert vocab.valid_hash("ab" * 32) and not vocab.valid_hash("AB" * 32)


@pytest.mark.spec("X-22")
def test_grammars_reject_a_final_newline():
    """Python's `$` also matches before a final newline; ids, kind ids and hashes must not end in one."""
    assert vocab.valid_id("sofa") and not vocab.valid_id("sofa\n")
    assert vocab.valid_hash("ab" * 32) and not vocab.valid_hash("ab" * 32 + "\n")
    assert vocab.KIND_ID_RE.match("std/sofa@1") and not vocab.KIND_ID_RE.match("std/sofa@1\n")
    signer = scoped("kind")
    good = plot_kind(author=signer.public_key, sig=b64(bytes(64)))
    for bad in (
        {**good, "id": "plot/lamp\n"},
        {**good, "uses": [{**good["uses"][0], "id": "toggle\n"}]},
        {**good, "instrument": "piano\n"},
    ):
        with pytest.raises(VocabError):
            vocab.check_kind(bad, std=False)


def test_malformed_kinds_raise_vocab_errors_only():
    """Whatever a plot puts in a kind, checking it raises VocabError (never TypeError and the like)."""
    signer = scoped("kind")
    good = plot_kind(author=signer.public_key, sig=b64(bytes(64)))
    for bad in (
        {**good, "bbox": {"param": ["color"], "default": [1, 1, 1]}},  # unhashable parameter name
        {**good, "bbox": {"param": None, "default": [1, 1, 1]}},
        {**good, "uses": [{**good["uses"][0], "id": ["toggle"]}]},
        {**good, "label": ["Lamp"]},
        {**good, "params": {"type": "object", "properties": {"x": {"type": [["string"]]}}}},
        {**good, "params": {"type": "object", "required": [["x"]]}},
    ):
        with pytest.raises(VocabError):
            vocab.check_kind(bad, std=False)


@pytest.mark.spec("X-37")
def test_script_hash_is_the_script_hosts():  # denylists name scripts by this hash
    from mindform.xirang import script

    for source in ("export function onUse(s) { return { state: s }; }", "// \ud800 a lone surrogate", ""):
        assert vocab.script_hash(source) == script.script_hash(source)
    lantern = KindResolver.std().resolve("std/stone_lantern@1")
    assert vocab.kind_script_hash(lantern) == script.script_hash(lantern["script"])
    assert vocab.kind_script_hash(KindResolver.std().resolve("std/sofa@1")) is None


@pytest.mark.spec("X-6")
@pytest.mark.spec("X-22")
def test_std_boxes_cover_their_parameters():
    """A kind's box bounds the element for its parameters: no parameter may make it larger than its box."""
    std = KindResolver.std()
    assert (
        std.resolve("std/fairy_lights@1")["params"]["properties"]["span"]["maximum"]
        <= vocab.extent(std.resolve("std/fairy_lights@1"), {})[0]
    )
    cherry = std.resolve("std/weeping_cherry@1")
    sx, sy, sz = vocab.extent(cherry, {})
    props = cherry["params"]["properties"]
    assert props["height"]["maximum"] <= sy and 2 * props["radius"]["maximum"] <= min(sx, sz)
    tree = std.resolve("std/tree@1")
    sx, sy, sz = vocab.extent(tree, {})
    h = tree["params"]["properties"]["height"]["maximum"]
    assert h <= sy and h <= min(sx, sz)  # the default renderer's crown reaches about h / 2 from the trunk
    for kind in std_kinds_with_box_param(std):
        size = kind["params"]["properties"][kind["bbox"]["param"]]
        assert size["minItems"] == size["maxItems"] == 3 and size["items"]["minimum"] > 0


def std_kinds_with_box_param(std: KindResolver) -> list[dict]:
    return [k for k in map(std.resolve, std.vocab_ids) if isinstance(k["bbox"], dict)]


@pytest.mark.spec("X-22")
def test_empty_schemas_are_object_schemas():
    """`{}` is a schema (it constrains nothing); parameters, state and arguments are objects anyway."""
    kind = {
        "id": "std/thing@1",
        "label": "Thing",
        "params": {},
        "state": {},
        "initial": {},
        "bbox": [1, 1, 1],
        "uses": [],
    }
    vocab.check_kind(kind, std=True)
    vocab.check_kind({**kind, "id": "plot/thing", "author": scoped().public_key, "sig": b64(bytes(64)),
                      "uses": [{"id": "poke", "label": "Poke", "args": {}}], "script": "function onUse(s) {}"},
                     std=False)  # fmt: skip
    for bad in ({"type": "string"}, {"type": ["object", "null"]}):
        with pytest.raises(VocabError, match="type object"):
            vocab.check_kind({**kind, "params": bad}, std=True)


@pytest.mark.spec("X-22")
async def test_one_rule_for_the_kinds_plots_are_judged_by():
    """Plot server, environment, owner's window and registry node judge plots by the same kinds: the bundled
    standard kinds before anything is published, none while a published vocabulary is not loaded, then it."""
    std = vocab.published_kinds(None, published=False)
    assert std("std/box@1") is not None and std.vocab_ids == vocab.KindResolver.std().vocab_ids
    assert vocab.published_kinds(None, published=True).vocab_ids == []
    steward = ScopedSigner(Signer(SigningKey.generate(), {"*": "auto"}).handle("t"), {"vocab"})
    doc = await vocab.make_vocab([k for k in vocab.std_kinds() if k["id"] == "std/box@1"], 1, steward)
    assert vocab.published_kinds(doc, published=True).vocab_ids == ["std/box@1"]


def test_shared_rules_have_one_definition():
    """Validators and constants that several modules apply are defined once and imported, so changing one changes
    every module (a copy that drifts makes the registry refuse what plot servers accept, or the other way round)."""
    from mindform import gateway
    from mindform.xirang import node, plotinfo, plotserver, protocol, records, registry, script, seed

    assert (vocab.valid_key, vocab.valid_sig, vocab.valid_hash) == (records.valid_key, records.valid_sig,
                                                                    records.valid_hash)  # fmt: skip
    assert node.VOCAB_FIELDS is vocab.VOCAB_FIELDS and node.DENYLIST_FIELDS is vocab.DENYLIST_FIELDS
    assert vocab.DENYLIST_LISTS == tuple(vocab.DENYLIST_CHECKS)
    assert script.script_hash is vocab.script_hash
    assert gateway.FLOOR_GAP_S == plotserver.FLOOR_GAP_S == protocol.FLOOR_GAP_S
    for subset in (plotinfo.DEFAULT_PARAMS, script.DEFAULT_PARAMS):
        assert subset == {k: registry.DEFAULT_PARAMS[k] for k in subset}
    assert not hasattr(seed, "issue_cert")  # (the house's certificates: seed.house_cert, of CERT_DAYS)
