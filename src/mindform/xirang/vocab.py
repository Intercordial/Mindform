"""Kinds, the standard vocabulary and the denylist ([X-22], [X-37], [X-38]).

A kind defines what an element of it is: a parameter schema, a state schema
with its initial value, a bounding box, the uses it offers and optionally a
behaviour script. Standard kinds (`std/<name>@<v>`) are published by the
steward in a signed, append-only vocabulary; a plot defines its own kinds
(`plot/<name>`) in its information, each signed by its author.

Schemas may use only the keywords `mindform.schema_check` enforces, so that a
kind never declares a constraint that nobody checks. Every kind implicitly
accepts the optional parameter `label` (the element's display name).

The source of the vocabulary is `world/vocab/std/<name>.json` (a kind without
author or signature) with an optional `<name>.js` holding its script. To change
a published kind, publish it as a new `@N+1` (for instance in `<name>@2.json`)
and keep the old file: the vocabulary only grows.
"""

from __future__ import annotations

import binascii
import functools
import hashlib
import json
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nacl.bindings import crypto_core_ed25519_is_valid_point

from mindform import schema_check
from mindform.paths import REPO_ROOT
from mindform.xirang import canon
from mindform.xirang.canon import ScopedSigner
from mindform.xirang.geometry import is_plot

KindDef = dict[str, Any]
STD_DIR = REPO_ROOT / "world" / "vocab" / "std"

# `\Z`, not `$`: `$` also matches before a final newline, so "sofa\n" would pass as an id
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}\Z")
KIND_ID_RE = re.compile(r"^(std/[a-z0-9_]{1,40}@[0-9]{1,4}|plot/[a-z0-9_]{1,40})\Z")
HASH_RE = re.compile(r"^[0-9a-f]{64}\Z")
INSTRUMENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}\Z")  # piano, koto, ...: a renderer falls back for unknown ones

PATH_KIND = "std/path@1"  # its extent comes from its points and width, not from a box
LABEL_SCHEMA = {"type": "string", "maxLength": 80}  # injected into every kind's parameters
MAX_LABEL = 80
MAX_USE_LABEL = 120
MAX_USES = 16
MAX_SCRIPT_BYTES = 64 * 1024
MAX_BOX = 1024.0  # metres, any side of a declared bounding box
MAX_SCHEMA_DEPTH = 8
MAX_ENUM = 256
MAX_VOCAB_KINDS = 1024
MAX_DENYLIST = 65536  # entries per list
WHO = ("anyone", "members")

SCHEMA_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "enum",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "items",
        "minItems",
        "maxItems",
        "description",  # no constraint: a hint for whoever fills in the arguments
    }
)
SCHEMA_TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})
KIND_REQUIRED = ("id", "label", "params", "state", "initial", "bbox", "uses")
KIND_OPTIONAL = ("instrument", "script")
VOCAB_FIELDS = frozenset({"version", "author", "kinds", "sig"})
DENYLIST_LISTS = ("plots", "keys", "authors", "assets", "scripts")
DENYLIST_FIELDS = frozenset({"version", "author", *DENYLIST_LISTS, "sig"})


class VocabError(ValueError):
    """A kind, vocabulary or denylist that is malformed, wrongly signed, or not an append-only successor."""


# ---- field syntax shared by the plot model -------------------------------------------------------------------
def _canonical_b64(value: Any, length: int) -> bytes | None:
    if not isinstance(value, str) or len(value) != (length + 2) // 3 * 4:
        return None
    try:
        raw = binascii.a2b_base64(value.encode("ascii"), strict_mode=True)
    except (binascii.Error, UnicodeEncodeError, ValueError):
        return None
    return raw if len(raw) == length and binascii.b2a_base64(raw, newline=False).decode() == value else None


def valid_key(value: Any) -> bool:
    """A canonical base64 Ed25519 public key (44 characters) that is a valid point of the main subgroup."""
    raw = _canonical_b64(value, 32)
    return raw is not None and bool(crypto_core_ed25519_is_valid_point(raw))


def valid_sig(value: Any) -> bool:
    """A canonical base64 64-byte signature (88 characters)."""
    return _canonical_b64(value, 64) is not None


def valid_hash(value: Any) -> bool:
    return isinstance(value, str) and bool(HASH_RE.match(value))


def valid_id(value: Any) -> bool:
    return isinstance(value, str) and bool(ID_RE.match(value))


def finite(value: Any) -> bool:
    """A JSON number (not a bool) that is finite."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def text_ok(value: Any, max_len: int, min_len: int = 0) -> bool:
    return isinstance(value, str) and min_len <= len(value) <= max_len


def doc_hash(doc: Mapping[str, Any]) -> str:
    """The hash of a signed document (vocabulary, denylist, snapshot, manifest): digest without its signature."""
    return canon.digest(canon.unsigned(dict(doc)))


def script_hash(script: str) -> str:
    """What the denylist's `scripts` lists: SHA-256 of the script's UTF-8 text (as `script.script_hash`)."""
    return hashlib.sha256(script.encode("utf-8", "surrogatepass")).hexdigest()


# ---- schemas -------------------------------------------------------------------------------------------------
def check_schema(schema: Any, where: str = "schema", depth: int = 0) -> None:
    """Allow only keywords and type names that `schema_check` enforces (VocabError otherwise)."""
    if depth > MAX_SCHEMA_DEPTH:
        raise VocabError(f"{where}: nested too deeply")
    if not isinstance(schema, dict):
        raise VocabError(f"{where}: a schema must be an object")
    unknown = sorted(set(schema) - SCHEMA_KEYWORDS)
    if unknown:
        raise VocabError(f"{where}: unsupported schema keywords {unknown}")
    if "type" in schema:
        t = schema["type"]
        names = [t] if isinstance(t, str) else t
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise VocabError(f"{where}: type must be a type name or a list of names")
        if len(set(names)) != len(names) or any(n not in SCHEMA_TYPES for n in names):
            raise VocabError(f"{where}: unknown type name in {t!r}")
    props = schema.get("properties", {})
    if not isinstance(props, dict):
        raise VocabError(f"{where}: properties must be an object")
    for name, sub in props.items():
        if not text_ok(name, 64, 1):
            raise VocabError(f"{where}: bad property name {name!r}")
        check_schema(sub, f"{where}.{name}", depth + 1)
    req = schema.get("required", [])
    if not isinstance(req, list) or not all(isinstance(r, str) for r in req):
        raise VocabError(f"{where}: required must be a list of names")
    extra = schema.get("additionalProperties", True)
    if not isinstance(extra, bool):
        check_schema(extra, f"{where}.*", depth + 1)
    if "items" in schema:
        check_schema(schema["items"], f"{where}[]", depth + 1)
    if "enum" in schema and (not isinstance(schema["enum"], list) or not 0 < len(schema["enum"]) <= MAX_ENUM):
        raise VocabError(f"{where}: enum must be a non-empty list of at most {MAX_ENUM} values")
    for key in ("minimum", "maximum"):
        if key in schema and not finite(schema[key]):
            raise VocabError(f"{where}: {key} must be a number")
    for key in ("minLength", "maxLength", "minItems", "maxItems"):
        v = schema.get(key, 0)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise VocabError(f"{where}: {key} must be a non-negative integer")
    if "description" in schema and not text_ok(schema["description"], 300):
        raise VocabError(f"{where}: description must be text of at most 300 characters")


def _object_schema(schema: Any, where: str) -> None:
    """Parameters, state and use arguments are objects: their schema has type object, or no type at all."""
    check_schema(schema, where)
    if schema.get("type", "object") != "object":
        raise VocabError(f"{where}: must be a schema of type object")


def params_schema(kind: KindDef) -> dict[str, Any]:
    """The kind's parameter schema with the implicit optional `label` (text of at most 80 characters)."""
    schema = dict(kind["params"])
    schema["properties"] = {**(schema.get("properties") or {}), "label": LABEL_SCHEMA}
    return schema


# ---- kinds ---------------------------------------------------------------------------------------------------
def _box(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(finite(v) and 0 < v <= MAX_BOX for v in value)


def check_kind(kind: Any, *, std: bool) -> None:
    """Structure of a kind definition (VocabError). A standard kind (in the vocabulary) carries no author or
    signature, the vocabulary's signature covers it; a plot kind carries its author and signature."""
    if not isinstance(kind, dict):
        raise VocabError("a kind must be an object")
    kid = kind.get("id")
    if not isinstance(kid, str) or not KIND_ID_RE.match(kid) or kid.startswith("std/") != std:
        raise VocabError(f"bad kind id {kid!r} (expected {'std/<name>@<v>' if std else 'plot/<name>'})")
    allowed = {*KIND_REQUIRED, *KIND_OPTIONAL} | (set() if std else {"author", "sig"})
    missing = [f for f in (*KIND_REQUIRED, *(() if std else ("author", "sig"))) if f not in kind]
    extra = sorted(set(kind) - allowed)
    if missing or extra:
        raise VocabError(f"{kid}: missing fields {missing}" if missing else f"{kid}: unexpected fields {extra}")
    if not text_ok(kind["label"], MAX_LABEL, 1):
        raise VocabError(f"{kid}: label must be 1..{MAX_LABEL} characters")
    _object_schema(kind["params"], f"{kid} params")
    _object_schema(kind["state"], f"{kid} state")
    if not isinstance(kind["initial"], dict):
        raise VocabError(f"{kid}: initial must be an object")
    errors = schema_check.validate(kind["state"], kind["initial"])
    if errors:
        raise VocabError(f"{kid}: initial state does not fit the state schema: {errors[0]}")
    bbox = kind["bbox"]
    if isinstance(bbox, dict):
        if set(bbox) != {"param", "default"} or not _box(bbox["default"]):
            raise VocabError(f"{kid}: bbox must be [sx, sy, sz] or {{param, default: [sx, sy, sz]}}")
        if not isinstance(bbox["param"], str) or bbox["param"] not in (kind["params"].get("properties") or {}):
            raise VocabError(f"{kid}: bbox parameter {bbox['param']!r} is not one of the kind's parameters")
    elif not _box(bbox):
        raise VocabError(f"{kid}: bbox must be three positive numbers of at most {MAX_BOX:g} m")
    uses = kind["uses"]
    if not isinstance(uses, list) or len(uses) > MAX_USES:
        raise VocabError(f"{kid}: uses must be a list of at most {MAX_USES}")
    seen: set[str] = set()
    for use in uses:
        if not isinstance(use, dict) or not {"id", "label", "args"} <= set(use) <= {"id", "label", "args", "who"}:
            raise VocabError(f"{kid}: a use is {{id, label, args, who?}}")
        if not valid_id(use["id"]) or use["id"] in seen:
            raise VocabError(f"{kid}: bad or repeated use id {use['id']!r}")
        seen.add(use["id"])
        if not text_ok(use["label"], MAX_USE_LABEL, 1):
            raise VocabError(f"{kid}: use label must be 1..{MAX_USE_LABEL} characters")
        _object_schema(use["args"], f"{kid} use {use['id']} args")
        if use.get("who", "anyone") not in WHO:
            raise VocabError(f"{kid}: use who must be one of {WHO}")
    if "instrument" in kind and not (isinstance(kind["instrument"], str) and INSTRUMENT_RE.match(kind["instrument"])):
        raise VocabError(f"{kid}: bad instrument {kind.get('instrument')!r}")
    script = kind.get("script")
    if script is not None and (
        not isinstance(script, str) or len(script.encode("utf-8", "surrogatepass")) > MAX_SCRIPT_BYTES
    ):
        raise VocabError(f"{kid}: script must be text of at most {MAX_SCRIPT_BYTES} bytes")
    if uses and not script:
        raise VocabError(f"{kid}: a kind without a script has no uses")  # [X-23]: no second path
    if not std:
        if not valid_key(kind["author"]):
            raise VocabError(f"{kid}: author must be a public key")
        if not valid_sig(kind["sig"]):
            raise VocabError(f"{kid}: sig must be a signature")


async def sign_kind(author: ScopedSigner, kind: KindDef) -> KindDef:
    """A plot kind signed by its author (purpose `kind`)."""
    out = {k: v for k, v in kind.items() if k != "sig"}
    out["author"] = author.public_key
    out = canon.normalize(out)
    out["sig"] = await canon.sign(author, "kind", out)
    return out


def kind_attributed(kind: KindDef) -> bool:
    """Is a plot kind's signature by its author valid? (Standard kinds are covered by the vocabulary.)"""
    return isinstance(kind, dict) and canon.check_signed(kind.get("author", ""), "kind", kind)


def kind_script_hash(kind: KindDef | None) -> str | None:
    script = (kind or {}).get("script")
    return script_hash(script) if isinstance(script, str) and script else None


def extent(kind: KindDef, params: Mapping[str, Any]) -> tuple[float, float, float]:
    """The size (sx, sy, sz) of an element's bounding box, centred on its position before its yaw.

    The box comes from the kind's `bbox` (a parameter or the default); `std/path@1` is boxed by its points
    (relative to the element's position) widened by its width. Raises VocabError unless three finite positive
    numbers come out."""
    if kind.get("id") == PATH_KIND:
        points, width = params.get("points"), params.get("width")
        ok = isinstance(points, list) and points and finite(width) and width > 0
        if not ok or not all(isinstance(p, list) and len(p) == 2 and all(map(finite, p)) for p in points):
            raise VocabError("a path needs points [[x, z], ...] and a positive width")
        hx = max(abs(p[0]) for p in points)
        hz = max(abs(p[1]) for p in points)
        return (2 * hx + width, 0.1, 2 * hz + width)
    bbox = kind.get("bbox")
    size = params.get(bbox["param"], bbox["default"]) if isinstance(bbox, dict) else bbox
    if not (isinstance(size, list | tuple) and len(size) == 3 and all(finite(v) and v > 0 for v in size)):
        raise VocabError(f"{kind.get('id')}: the bounding box must be three positive numbers, got {size!r}")
    return (float(size[0]), float(size[1]), float(size[2]))


def display_label(element: Mapping[str, Any], kind: KindDef | None) -> str:
    """An element's display name: its `label` parameter, else its kind's label."""
    label = (element.get("params") or {}).get("label")
    if isinstance(label, str) and label:
        return label
    return (kind or {}).get("label") or str(element.get("kind", "thing"))


def use_of(kind: KindDef | None, use_id: str) -> dict[str, Any] | None:
    return next((u for u in (kind or {}).get("uses", []) if u.get("id") == use_id), None)


# ---- the standard vocabulary ---------------------------------------------------------------------------------
def load_std(directory: Path = STD_DIR) -> list[KindDef]:
    """The standard kinds in a source directory, sorted by id: `<name>.json` (or `<name>@<v>.json`) with the
    script in `<name>.js` (or `<name>@<v>.js`) next to it."""
    kinds: dict[str, KindDef] = {}
    for path in sorted(Path(directory).glob("*.json")):
        try:
            kind = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise VocabError(f"{path.name}: {exc}") from exc
        stem = path.stem
        kid = kind.get("id") if isinstance(kind, dict) else None
        want = f"std/{stem}" if "@" in stem else None
        if not isinstance(kid, str) or (kid != want if want else not kid.startswith(f"std/{stem}@")):
            raise VocabError(f"{path.name}: the id {kid!r} does not match the file name")
        js = path.with_suffix(".js")
        if js.exists():
            if "script" in kind:
                raise VocabError(f"{path.name}: the script is both inline and in {js.name}")
            kind["script"] = js.read_text(encoding="utf-8").replace("\r\n", "\n")  # the same bytes on every checkout
        check_kind(kind, std=True)
        if kid in kinds:
            raise VocabError(f"{path.name}: kind {kid} is defined twice")
        kinds[kid] = canon.normalize(kind)
    return [kinds[k] for k in sorted(kinds)]


@functools.cache
def _std_cached(directory: str) -> tuple[KindDef, ...]:
    return tuple(load_std(Path(directory)))


def std_kinds(directory: Path = STD_DIR) -> list[KindDef]:
    """The bundled standard kinds (loaded once; treat them as read-only)."""
    return list(_std_cached(str(directory)))


async def make_vocab(kinds: Iterable[KindDef], version: int, steward: ScopedSigner) -> dict[str, Any]:
    """A vocabulary document signed by the steward (purpose `vocab`); kinds sorted by id."""
    kinds = list(kinds)
    for kind in kinds:
        check_kind(kind, std=True)
    ids = [k["id"] for k in kinds]
    if len(set(ids)) != len(ids):
        raise VocabError("a kind id appears twice in the vocabulary")
    doc = canon.normalize(
        {"version": version, "author": steward.public_key, "kinds": sorted(kinds, key=lambda k: k["id"])}
    )
    doc["sig"] = await canon.sign(steward, "vocab", doc)
    check_vocab(doc, steward.public_key)
    return doc


def check_vocab(doc: Any, steward: str | None = None) -> None:
    """A well-formed vocabulary (by `steward` if given, with a valid signature). Raises VocabError."""
    if not isinstance(doc, dict) or set(doc) != VOCAB_FIELDS:
        raise VocabError(f"a vocabulary has exactly the fields {sorted(VOCAB_FIELDS)}")
    v = doc["version"]
    if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v < 2**31:
        raise VocabError("vocabulary version must be an integer 1..2^31-1")
    if steward is not None and doc["author"] != steward:
        raise VocabError("the vocabulary is not by the steward")
    if not valid_key(doc["author"]):
        raise VocabError("vocabulary author must be a public key")
    kinds = doc["kinds"]
    if not isinstance(kinds, list) or len(kinds) > MAX_VOCAB_KINDS:
        raise VocabError(f"vocabulary kinds must be a list of at most {MAX_VOCAB_KINDS}")
    for kind in kinds:
        check_kind(kind, std=True)
    ids = [k["id"] for k in kinds]
    if len(set(ids)) != len(ids):
        raise VocabError("a kind id appears twice in the vocabulary")
    if not canon.check_signed(doc["author"], "vocab", doc):
        raise VocabError("bad vocabulary signature")


def verify_vocab(doc: Any, steward: str) -> bool:
    try:
        check_vocab(doc, steward)
    except VocabError:
        return False
    return True


def check_successor(old: Mapping[str, Any], new: Mapping[str, Any]) -> None:
    """The vocabulary only grows [X-38]: `new` has a higher version and contains every kind of `old` with the
    same canonical bytes. Raises VocabError naming the kinds that changed or disappeared."""
    if new["version"] <= old["version"]:
        raise VocabError(f"vocabulary version {new['version']} is not above {old['version']}")
    now = {k["id"]: canon.canonical(k) for k in new["kinds"]}
    changed = sorted(k["id"] for k in old["kinds"] if now.get(k["id"]) != canon.canonical(k))
    if changed:
        raise VocabError(
            f"published kinds may not change or disappear: {', '.join(changed)}; "
            "publish a changed kind under a new @N and keep the old one"
        )


class KindResolver:
    """Kind id -> definition: the plot's own kinds first, then the verified vocabulary (every version: since the
    vocabulary only grows, the latest contains all). Also callable."""

    def __init__(self, vocab: Iterable[KindDef] = (), plot: Iterable[KindDef] = ()) -> None:
        self._vocab = {k["id"]: k for k in vocab}
        self._plot = {k["id"]: k for k in plot}

    @classmethod
    def std(cls, directory: Path = STD_DIR) -> KindResolver:
        """The bundled standard vocabulary (world/vocab/std)."""
        return cls(std_kinds(directory))

    @classmethod
    def from_vocabs(cls, docs: Iterable[Mapping[str, Any]]) -> KindResolver:
        """From verified vocabulary documents, oldest first (a later one wins on a repeated id)."""
        kinds: dict[str, KindDef] = {}
        for doc in docs:
            kinds.update({k["id"]: k for k in doc["kinds"]})
        return cls(kinds.values())

    def with_plot(self, plot_kinds: Iterable[KindDef]) -> KindResolver:
        """The same vocabulary with these plot kinds (replacing any plot kinds this resolver had)."""
        out = KindResolver()
        out._vocab = self._vocab
        out._plot = {k["id"]: k for k in plot_kinds if isinstance(k, dict) and "id" in k}
        return out

    def resolve(self, kind_id: str) -> KindDef | None:
        return self._plot.get(kind_id) or self._vocab.get(kind_id)

    __call__ = resolve

    def is_std(self, kind_id: str) -> bool:
        """Is this a kind of the verified vocabulary (which does not lower content trust [X-42])?"""
        return kind_id in self._vocab and kind_id not in self._plot

    @property
    def vocab_ids(self) -> list[str]:
        return sorted(self._vocab)


# ---- the denylist --------------------------------------------------------------------------------------------
async def make_denylist(
    version: int,
    steward: ScopedSigner,
    *,
    plots: Iterable[Any] = (),
    keys: Iterable[str] = (),
    authors: Iterable[str] = (),
    assets: Iterable[str] = (),
    scripts: Iterable[str] = (),
) -> dict[str, Any]:
    """A denylist signed by the steward (purpose `denylist`); every list sorted and without repeats."""
    doc = canon.normalize(
        {
            "version": version,
            "author": steward.public_key,
            "plots": sorted({(int(p[0]), int(p[1])) for p in plots}),
            "keys": sorted(set(keys)),
            "authors": sorted(set(authors)),
            "assets": sorted(set(assets)),
            "scripts": sorted(set(scripts)),
        }
    )
    doc["sig"] = await canon.sign(steward, "denylist", doc)
    check_denylist(doc, steward.public_key)
    return doc


def check_denylist(doc: Any, steward: str | None = None) -> None:
    """A well-formed denylist (by `steward` if given, with a valid signature). Raises VocabError."""
    if not isinstance(doc, dict) or set(doc) != DENYLIST_FIELDS:
        raise VocabError(f"a denylist has exactly the fields {sorted(DENYLIST_FIELDS)}")
    v = doc["version"]
    if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v < 2**31:
        raise VocabError("denylist version must be an integer 1..2^31-1")
    if steward is not None and doc["author"] != steward:
        raise VocabError("the denylist is not by the steward")
    checks = {"plots": is_plot, "keys": valid_key, "authors": valid_key, "assets": valid_hash, "scripts": valid_hash}
    for name, ok in checks.items():
        items = doc[name]
        if not isinstance(items, list) or len(items) > MAX_DENYLIST or not all(ok(x) for x in items):
            raise VocabError(f"denylist {name}: a list of at most {MAX_DENYLIST} well-formed entries")
    if not valid_key(doc["author"]) or not canon.check_signed(doc["author"], "denylist", doc):
        raise VocabError("bad denylist signature")


def verify_denylist(doc: Any, steward: str) -> bool:
    try:
        check_denylist(doc, steward)
    except VocabError:
        return False
    return True


@dataclass(frozen=True)
class Denied:
    """Fast lookups into a (verified) denylist; `Denied()` denies nothing."""

    plots: frozenset[tuple[int, int]] = frozenset()
    keys: frozenset[str] = frozenset()
    authors: frozenset[str] = frozenset()
    assets: frozenset[str] = frozenset()
    scripts: frozenset[str] = frozenset()

    @classmethod
    def of(cls, doc: Denied | Mapping[str, Any] | None) -> Denied:
        if doc is None:
            return cls()
        if isinstance(doc, Denied):
            return doc
        return cls(
            plots=frozenset((int(p[0]), int(p[1])) for p in doc.get("plots", ())),
            keys=frozenset(doc.get("keys", ())),
            authors=frozenset(doc.get("authors", ())),
            assets=frozenset(doc.get("assets", ())),
            scripts=frozenset(doc.get("scripts", ())),
        )

    def kind(self, kind: KindDef | None) -> bool:
        """Is this kind's script (or, for a plot kind, its author) denylisted?"""
        if kind is None:
            return False
        h = kind_script_hash(kind)
        return (h is not None and h in self.scripts) or kind.get("author") in self.authors
