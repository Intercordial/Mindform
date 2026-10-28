"""Signed distribution of module packages: `mindform module publish` and `install` (design M11 §5, [S-12]).

Publishing archives a package directory as a deterministic tar addressed by the hash of its `package.json`:

    package.json  {"files": [{"path", "size", "sha256"}, ...], "module": <module.toml as a dict>,
                   "author": <public key>, "sig": <the author's signature, purpose module_package>}
    index.json    {"packages": [{"id", "version", "hash", "author", "size", "url"}, ...],
                   "updated": <a sequence number>, "sig": <the publisher's signature, purpose module_index>}

Both signatures follow Xirang's canon (`xirang/canon.py`: domain-separated, over the canonical JSON of the
object without `sig`); `hash` is the digest of the unsigned `package.json`, `size` the archive's bytes, `url`
the archive's location relative to the index (`<hash>.tar`). Installing fetches the index (a path, or http(s)
with a size cap), verifies the publisher against `var/modules/trusted.toml`, picks the package, fetches the
archive, verifies its size, the hash, the author's signature and every file's sha256, and only then extracts
into a temporary directory next to `var/modules/<id>/`, writes `allowed.toml` from the operator's choice and
runs `module check` levels 1–4 there in a fresh interpreter (so an upgrade is checked against its own code, not
the installed version's already in this process); the directory is moved into place atomically, and any failure
leaves nothing of the package behind (`var/modules/` and `trusted.toml` may have been created). Nothing of the
package is imported or executed before the verification; the check after it does execute the package's code
(its import and constructor). An installed package keeps its `package.json`, so `module list` can show who
signed it.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
import tomli_w

from mindform import canon
from mindform.canon import ScopedSigner
from mindform.keys import fingerprint, unb64, valid_public_key
from mindform.module import check_name
from mindform.packages import (
    ALLOWED,
    CAPABILITIES,
    MANIFEST,
    SEMVER_RE,
    CheckResult,
    Manifest,
    PackageError,
    manifest_from_dict,
    parse_manifest,
    read_manifest,
    render_check,
    toml_form,
    write_allowed,
)

__all__ = [
    "INDEX_JSON",
    "PACKAGE_JSON",
    "PATH_RE",
    "TRUSTED",
    "DistributionError",
    "Installed",
    "archive",
    "collect_files",
    "install",
    "package_hash",
    "publish",
    "read_archive",
    "sign_package",
    "signer_of",
    "trusted_keys",
    "version_key",
]

PACKAGE_JSON = "package.json"
INDEX_JSON = "index.json"
TRUSTED = "trusted.toml"  # `trusted = [<publisher public key>, ...]` in the modules directory
PATH_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}(/[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}){0,7}\Z")
SKIP_DIRS = frozenset({"__pycache__"})  # never packaged; nor is anything whose name starts with a dot
LOCAL_FILES = frozenset({PACKAGE_JSON, ALLOWED})  # the installer's, not the package's
MAX_FILES = 512
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_INDEX_BYTES = 1024 * 1024
FETCH_TIMEOUT_S = 30.0
CHECK_TIMEOUT_S = 600.0  # the post-install check in its own interpreter
HASH_RE = re.compile(r"^[0-9a-f]{64}\Z")
PACKAGE_FIELDS = frozenset({"files", "module", "author", "sig"})
FILE_FIELDS = frozenset({"path", "size", "sha256"})
ENTRY_FIELDS = frozenset({"id", "version", "hash", "author", "size", "url"})
INDEX_FIELDS = frozenset({"packages", "updated", "sig"})
# the house's package checker, run as `python -m CHECKER <dir> --json ...` (it needs a mind to build, so it is
# not part of the module system); its output is a `packages.CheckResult` as JSON
CHECKER = "mindform.modcheck"


class DistributionError(ValueError):
    """A package, archive or index that cannot be published or installed, with the reason."""


# ---- files and archives ----------------------------------------------------------------------------------------
def valid_path(path: Any) -> bool:
    return isinstance(path, str) and bool(PATH_RE.match(path)) and ".." not in path.split("/")


def collect_files(package: Path) -> list[tuple[str, bytes]]:
    """(path, bytes) of every file of a package, sorted by path: `__pycache__` and dot-entries are skipped, the
    installer's own files are left out, links and paths outside `PATH_RE` are refused."""
    out: list[tuple[str, bytes]] = []
    for dirpath, dirnames, filenames in os.walk(package, followlinks=False):
        rel_dir = Path(dirpath).relative_to(package)
        for d in list(dirnames):
            if d in SKIP_DIRS or d.startswith("."):
                dirnames.remove(d)
            elif os.path.islink(os.path.join(dirpath, d)):
                raise DistributionError(f"{(rel_dir / d).as_posix()}: links are not packaged")
        dirnames.sort()
        for name in sorted(filenames):
            rel = (rel_dir / name).as_posix()
            if name.startswith(".") or rel in LOCAL_FILES:
                continue
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                raise DistributionError(f"{rel}: links are not packaged")
            if not valid_path(rel):
                raise DistributionError(
                    f"{rel}: path not allowed (letters, digits, '_', '.', '-'; at most 8 segments of 64 characters)"
                )
            data = Path(full).read_bytes()
            if len(data) > MAX_FILE_BYTES:
                raise DistributionError(f"{rel}: {len(data)} bytes, over the limit of {MAX_FILE_BYTES}")
            out.append((rel, data))
    if not any(p == MANIFEST for p, _ in out):
        raise DistributionError(f"{package}: no {MANIFEST}")
    if len(out) > MAX_FILES:
        raise DistributionError(f"{package}: {len(out)} files, over the limit of {MAX_FILES}")
    return sorted(out)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


async def sign_package(author: ScopedSigner, files: Iterable[tuple[str, bytes]], manifest: Manifest) -> dict[str, Any]:
    """`package.json`: the file table, the manifest and the author, signed (purpose `module_package`)."""
    m = canon.normalize(
        {
            "files": [{"path": p, "size": len(d), "sha256": _sha256(d)} for p, d in sorted(files)],
            "module": manifest.to_dict(),
            "author": author.public_key,
        }
    )
    m["sig"] = await canon.sign(author, "module_package", m)
    return m


def package_hash(pkg: dict[str, Any]) -> str:
    """The archive's address: the digest of `package.json` without its signature."""
    return canon.digest(canon.unsigned(pkg))


def package_json_bytes(pkg: dict[str, Any]) -> bytes:
    return (json.dumps(pkg, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def archive(pkg: dict[str, Any], files: Iterable[tuple[str, bytes]]) -> bytes:
    """A deterministic tar: `package.json` first, then the files by path; mtime 0, uid/gid 0, mode 0644."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name, data in [(PACKAGE_JSON, package_json_bytes(pkg)), *sorted(files)]:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def read_archive(data: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    """(`package.json`, path -> bytes) of an archive: `package.json` first and once, then at most MAX_FILES regular
    files with allowed paths, each at most MAX_FILE_BYTES by its header (checked before anything is read: a sparse
    or oversized entry is refused, never materialized), no links, no absolute paths, no `..`, no entry twice.
    Parsing only; nothing is written or executed."""
    files: dict[str, bytes] = {}
    pkg: dict[str, Any] | None = None
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
            for n, member in enumerate(tar):
                if n > MAX_FILES:
                    raise DistributionError(f"the archive has more than {MAX_FILES} entries")
                if not member.isreg() or member.issparse():
                    raise DistributionError(f"archive entry {member.name!r} is not a regular file")
                if member.size > MAX_FILE_BYTES:
                    raise DistributionError(
                        f"archive entry {member.name!r}: {member.size} bytes, over {MAX_FILE_BYTES}"
                    )
                if n == 0 and member.name != PACKAGE_JSON:
                    raise DistributionError(f"the archive's first entry is {member.name!r}, not {PACKAGE_JSON}")
                content = (tar.extractfile(member) or io.BytesIO()).read()
                if member.name == PACKAGE_JSON:
                    if pkg is not None:
                        raise DistributionError(f"{PACKAGE_JSON} appears twice in the archive")
                    pkg = json.loads(content.decode("utf-8"))
                    continue
                if not valid_path(member.name):
                    raise DistributionError(f"archive entry {member.name!r}: path not allowed")
                if member.name in files:
                    raise DistributionError(f"archive entry {member.name!r} appears twice")
                files[member.name] = content
    except (tarfile.TarError, ValueError, UnicodeDecodeError, RecursionError) as exc:
        if isinstance(exc, DistributionError):
            raise
        raise DistributionError(f"not a valid archive: {type(exc).__name__}: {exc}") from None
    if not isinstance(pkg, dict):
        raise DistributionError(f"the archive has no {PACKAGE_JSON}")
    return pkg, files


def check_package_json(pkg: Any) -> Manifest:
    """Structure of `package.json` (and the manifest it carries); the signature is checked by `attributed`."""
    if not isinstance(pkg, dict) or set(pkg) != PACKAGE_FIELDS:
        raise DistributionError(f"{PACKAGE_JSON} has exactly the fields {sorted(PACKAGE_FIELDS)}")
    files = pkg["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise DistributionError(f"{PACKAGE_JSON} lists 1..{MAX_FILES} files")
    seen: set[str] = set()
    for f in files:
        if not isinstance(f, dict) or set(f) != FILE_FIELDS:
            raise DistributionError(f"a {PACKAGE_JSON} file has exactly the fields {sorted(FILE_FIELDS)}")
        if not valid_path(f["path"]):
            raise DistributionError(f"{PACKAGE_JSON}: path {f['path']!r} not allowed")
        if f["path"] in seen:
            raise DistributionError(f"{PACKAGE_JSON}: path {f['path']!r} is listed twice")
        seen.add(f["path"])
        size = f["size"]
        if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_FILE_BYTES:
            raise DistributionError(f"{PACKAGE_JSON}: {f['path']}: size must be 0..{MAX_FILE_BYTES}")
        if not isinstance(f["sha256"], str) or not HASH_RE.match(f["sha256"]):
            raise DistributionError(f"{PACKAGE_JSON}: {f['path']}: sha256 must be 64 lower-case hex characters")
    if MANIFEST not in seen:
        raise DistributionError(f"{PACKAGE_JSON} lists no {MANIFEST}")
    taken = seen | LOCAL_FILES  # a file, and the installer's own files, can be no directory of another entry
    for path in sorted(seen):
        if path in LOCAL_FILES:
            raise DistributionError(f"{PACKAGE_JSON}: {path} is the installer's file, not the package's")
        parts = path.split("/")
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in taken:
                raise DistributionError(f"{PACKAGE_JSON}: path {path!r} is under {'/'.join(parts[:i])!r}, a file")
    if not valid_public_key(pkg["author"]):
        raise DistributionError(f"{PACKAGE_JSON}: author must be a public key")
    if not _valid_sig(pkg["sig"]):
        raise DistributionError(f"{PACKAGE_JSON}: sig must be a signature")
    if not isinstance(pkg["module"], dict):
        raise DistributionError(f"{PACKAGE_JSON}: module must be the manifest as an object")
    try:
        return manifest_from_dict(toml_form(pkg["module"]))
    except (PackageError, KeyError, TypeError) as exc:
        raise DistributionError(f"{PACKAGE_JSON}: module: {exc}") from None


def _valid_sig(value: Any) -> bool:
    try:
        return isinstance(value, str) and len(unb64(value)) == 64
    except ValueError:
        return False


def attributed(pkg: dict[str, Any]) -> bool:
    """Does the author's signature over `package.json` verify?"""
    return canon.check_signed(pkg.get("author", ""), "module_package", pkg)


def verify_files(pkg: dict[str, Any], files: dict[str, bytes]) -> None:
    """The archive's files are exactly the listed ones, with the listed sizes and hashes."""
    listed = {f["path"]: f for f in pkg["files"]}
    if set(files) != set(listed):
        extra, missing = sorted(set(files) - set(listed)), sorted(set(listed) - set(files))
        raise DistributionError(
            f"the archive's files differ from {PACKAGE_JSON}"
            + (f"; not listed: {', '.join(extra)}" if extra else "")
            + (f"; missing: {', '.join(missing)}" if missing else "")
        )
    for path, data in files.items():
        if len(data) != listed[path]["size"] or _sha256(data) != listed[path]["sha256"]:
            raise DistributionError(f"{path} does not match its size or sha256 in {PACKAGE_JSON}")


# ---- the index -------------------------------------------------------------------------------------------------
def version_key(version: str) -> tuple[Any, ...]:
    """Sort key of a semantic version: numeric parts, then a release above any pre-release of the same numbers."""
    core, _, rest = version.partition("+")
    core, _, pre = core.partition("-")
    nums = tuple(int(x) for x in core.split("."))
    return (*nums, 1 if not pre else 0, pre)


def check_index(index: Any) -> list[dict[str, Any]]:
    """Structure of an index (its signature is checked against the trusted keys separately)."""
    if not isinstance(index, dict) or set(index) != INDEX_FIELDS:
        raise DistributionError(f"{INDEX_JSON} has exactly the fields {sorted(INDEX_FIELDS)}")
    if isinstance(index["updated"], bool) or not isinstance(index["updated"], int) or index["updated"] < 0:
        raise DistributionError(f"{INDEX_JSON}: updated must be a whole number")
    if not _valid_sig(index["sig"]):
        raise DistributionError(f"{INDEX_JSON}: sig must be a signature")
    entries = index["packages"]
    if not isinstance(entries, list):
        raise DistributionError(f"{INDEX_JSON}: packages must be a list")
    for e in entries:
        if not isinstance(e, dict) or set(e) != ENTRY_FIELDS:
            raise DistributionError(f"an index entry has exactly the fields {sorted(ENTRY_FIELDS)}")
        if not isinstance(e["id"], str) or not isinstance(e["version"], str) or not isinstance(e["url"], str):
            raise DistributionError(f"{INDEX_JSON}: id, version and url are strings")
        try:
            check_name("functor", e["id"])
        except ValueError as exc:
            raise DistributionError(f"{INDEX_JSON}: {exc}") from None
        if not SEMVER_RE.match(e["version"]):
            raise DistributionError(f"{INDEX_JSON}: {e['id']}: version {e['version']!r} is not a semantic version")
        if not isinstance(e["hash"], str) or not HASH_RE.match(e["hash"]):
            raise DistributionError(f"{INDEX_JSON}: {e['id']}: hash must be 64 lower-case hex characters")
        if not valid_public_key(e["author"]):
            raise DistributionError(f"{INDEX_JSON}: {e['id']}: author must be a public key")
        size = e["size"]
        if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= MAX_ARCHIVE_BYTES:
            raise DistributionError(f"{INDEX_JSON}: {e['id']}: size must be 1..{MAX_ARCHIVE_BYTES}")
    return entries


def read_index(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DistributionError(f"{path}: {exc}") from None
    check_index(index)
    return index


def _write_json(path: Path, value: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ---- publish ---------------------------------------------------------------------------------------------------
async def publish(
    package: Path, out: Path, author: ScopedSigner, publisher: ScopedSigner | None = None
) -> dict[str, Any]:
    """Archive `package` into the index directory `out` and update its `index.json` (a new one when absent):
    the author signs `package.json`, the publisher (the author by default) signs the index. An existing index
    is extended only when the publisher's key signed it (an index signed by another key, or tampered with, is
    refused rather than re-signed). Returns the index entry. An entry of the same id and version is replaced,
    and an archive nothing refers to any more is removed."""
    package = Path(package)
    manifest = read_manifest(package)
    files = collect_files(package)
    pkg = await sign_package(author, files, manifest)
    digest = package_hash(pkg)
    data = archive(pkg, files)
    if len(data) > MAX_ARCHIVE_BYTES:
        raise DistributionError(f"the archive is {len(data)} bytes, over the limit of {MAX_ARCHIVE_BYTES}")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    signer = publisher or author
    index = read_index(out / INDEX_JSON)
    if index is None:
        index = {"packages": [], "updated": 0}
    elif not canon.check_signed(signer.public_key, "module_index", index):
        raise DistributionError(
            f"{out / INDEX_JSON} is not signed by this publisher's key ({signer.public_key}): an index is extended "
            "only by the key that signed it; publish with that key or into another directory"
        )
    entry = {
        "id": manifest.id,
        "version": manifest.version,
        "hash": digest,
        "author": author.public_key,
        "size": len(data),
        "url": f"{digest}.tar",
    }
    kept = [e for e in index["packages"] if (e["id"], e["version"]) != (manifest.id, manifest.version)]
    replaced = [e for e in index["packages"] if (e["id"], e["version"]) == (manifest.id, manifest.version)]
    packages = sorted([*kept, entry], key=lambda e: (e["id"], version_key(e["version"])))
    new = canon.normalize({"packages": packages, "updated": int(index["updated"]) + 1})
    new["sig"] = await canon.sign(signer, "module_index", new)
    (out / entry["url"]).write_bytes(data)
    _write_json(out / INDEX_JSON, new)
    live = {e["hash"] for e in packages}
    for e in replaced:
        if e["hash"] not in live and e["url"] == f"{e['hash']}.tar":
            (out / e["url"]).unlink(missing_ok=True)
    return entry


# ---- fetching --------------------------------------------------------------------------------------------------
def _is_url(location: str) -> bool:
    return urlsplit(location).scheme in ("http", "https")


def resolve_location(base: str, url: str) -> str:
    """The archive's location: `url` relative to the index's `base` (a path or an http(s) URL). An absolute URL
    must be http(s); an absolute path is refused."""
    scheme = urlsplit(url).scheme
    if scheme:
        if scheme not in ("http", "https"):
            raise DistributionError(f"archive url {url!r}: only http(s) or a relative location is allowed")
        return url
    if url.startswith("/") or ".." in url.split("/"):
        raise DistributionError(f"archive url {url!r}: must be relative to the index, without '..'")
    if _is_url(base):
        return urljoin(base, url)
    return str(Path(base).parent / url)


def index_file(location: str) -> str:
    """The `index.json` of an index given as a directory, a URL ending in '/', or the file itself."""
    if _is_url(location):
        return location + INDEX_JSON if location.endswith("/") else location
    path = Path(location)
    return str(path / INDEX_JSON) if path.is_dir() else location


async def fetch(location: str, cap: int) -> bytes:
    """The bytes at a path or an http(s) URL, at most `cap` of them; no other schemes, no redirects."""
    if _is_url(location):
        try:
            async with httpx.AsyncClient(timeout=FETCH_TIMEOUT_S, follow_redirects=False) as client:
                async with client.stream("GET", location) as r:
                    if r.status_code != 200:
                        raise DistributionError(f"{location}: HTTP {r.status_code}")
                    data = bytearray()
                    async for chunk in r.aiter_bytes():
                        data += chunk
                        if len(data) > cap:
                            raise DistributionError(f"{location}: more than {cap} bytes")
        except httpx.HTTPError as exc:
            raise DistributionError(f"{location}: {exc}") from None
        return bytes(data)
    if urlsplit(location).scheme and not Path(location).exists():
        raise DistributionError(f"{location}: only a path or an http(s) URL is accepted")
    path = Path(location)
    try:
        if path.stat().st_size > cap:
            raise DistributionError(f"{path}: more than {cap} bytes")
        return path.read_bytes()
    except OSError as exc:
        raise DistributionError(f"{path}: {exc.strerror or exc}") from None


# ---- trust -----------------------------------------------------------------------------------------------------
def trusted_keys(modules: Path, default_key: Callable[[], str]) -> list[str]:
    """The publishers the operator trusts (`var/modules/trusted.toml`); created with `default_key()` (the house
    owner's key) when absent."""
    path = Path(modules) / TRUSTED
    if not path.exists():
        key = default_key()
        if not valid_public_key(key):
            raise DistributionError("the default trusted key is not a public key")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(tomli_w.dumps({"trusted": [key]}), encoding="utf-8")
        return [key]
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise DistributionError(f"{path}: {exc}") from None
    keys = data.get("trusted")
    if not isinstance(keys, list) or not all(valid_public_key(k) for k in keys):
        raise DistributionError(f"{path}: trusted must be a list of public keys")
    return list(keys)


# ---- install ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Installed:
    id: str
    version: str
    hash: str
    author: str
    path: Path
    allowed: tuple[str, ...]
    check: Any  # modcheck.CheckResult


def split_ref(ref: str) -> tuple[str, str | None]:
    pid, _, version = ref.partition("@")
    return pid, version or None


async def install(
    ref: str, index_location: str, *, modules: Path, trusted: Iterable[str], allow: Iterable[str] = ()
) -> Installed:
    """Install `<id>[@version]` from an index at a path or an http(s) URL into `modules/<id>/`, as the module
    docstring describes. Raises DistributionError; a failure leaves no file behind."""
    pid, version = split_ref(ref)
    allowed = tuple(sorted(set(allow)))
    for a in allowed:
        if a not in CAPABILITIES:
            raise DistributionError(f"unknown capability {a!r} (known: {', '.join(CAPABILITIES)})")
    trusted = list(trusted)
    if not trusted:
        raise DistributionError(f"no trusted publisher ({TRUSTED} is empty)")
    index_location = index_file(index_location)
    try:
        index = json.loads(await fetch(index_location, MAX_INDEX_BYTES))
    except ValueError as exc:
        raise DistributionError(f"{index_location}: not JSON: {exc}") from None
    entries = check_index(index)
    if not any(canon.check_signed(k, "module_index", index) for k in trusted):
        raise DistributionError(f"{index_location}: the index is not signed by a trusted publisher ({TRUSTED})")
    candidates = [e for e in entries if e["id"] == pid and (version is None or e["version"] == version)]
    if not candidates:
        have = sorted({e["version"] for e in entries if e["id"] == pid}, key=version_key)
        what = f"version {version} of {pid}" if version else pid
        raise DistributionError(f"{what} is not in the index" + (f" (it has {', '.join(have)})" if have else ""))
    entry = max(candidates, key=lambda e: version_key(e["version"]))
    data = await fetch(resolve_location(index_location, entry["url"]), MAX_ARCHIVE_BYTES)
    if len(data) != entry["size"]:
        raise DistributionError(f"{entry['url']}: {len(data)} bytes, the index says {entry['size']}")
    pkg, files = read_archive(data)
    if package_hash(pkg) != entry["hash"]:
        raise DistributionError(f"{entry['url']}: the archive does not match the hash in the index")
    manifest = check_package_json(pkg)
    if pkg["author"] != entry["author"]:
        raise DistributionError(f"{entry['url']}: the author differs from the index entry's")
    if not attributed(pkg):
        raise DistributionError(f"{entry['url']}: the author's signature does not verify")
    if manifest.id != pid or manifest.version != entry["version"]:
        raise DistributionError(
            f"{entry['url']}: the archive holds {manifest.id} {manifest.version}, not {pid} {entry['version']}"
        )
    verify_files(pkg, files)
    toml_manifest = read_manifest_bytes(files[MANIFEST])
    if toml_manifest != manifest:
        raise DistributionError(f"{entry['url']}: {MANIFEST} differs from the manifest in {PACKAGE_JSON}")
    # verified: now, and only now, the files touch the disk
    modules = Path(modules)
    modules.mkdir(parents=True, exist_ok=True)
    dest = modules / pid
    tmp = Path(tempfile.mkdtemp(prefix=f".install-{pid}-", dir=modules))
    previous: Path | None = None
    try:
        os.chmod(tmp, 0o755)  # mkdtemp makes it private; a package directory is an ordinary one
        for path, content in files.items():
            target = tmp / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        (tmp / PACKAGE_JSON).write_bytes(package_json_bytes(pkg))
        write_allowed(tmp, allowed)
        result = _check(tmp, modules, dest, allowed)
        if dest.exists():
            previous = modules / f".previous-{pid}"
            shutil.rmtree(previous, ignore_errors=True)
            os.replace(dest, previous)
        os.replace(tmp, dest)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        if previous is not None and previous.exists() and not dest.exists():
            os.replace(previous, dest)
        raise
    if previous is not None:
        shutil.rmtree(previous, ignore_errors=True)
    return Installed(pid, entry["version"], entry["hash"], entry["author"], dest, allowed, result)


def read_manifest_bytes(data: bytes) -> Manifest:
    try:
        return parse_manifest(data.decode("utf-8"))
    except (PackageError, UnicodeDecodeError) as exc:
        raise DistributionError(f"{MANIFEST}: {exc}") from None


def _check(tmp: Path, modules: Path, dest: Path, allowed: tuple[str, ...]) -> Any:
    """`module check` levels 1–4 of the extracted package, in a fresh interpreter (`python -m <CHECKER>`):
    this process may hold the code of the installation being replaced, and the check must import the new one. The
    id is checked against the manifests of the other packages under `modules` (the installation at `dest` left
    out: a reinstall is not shadowing); nothing else of them is imported. Returns the `CheckResult`."""
    cmd = [sys.executable, "-m", CHECKER, str(tmp), "--json", "--modules", str(modules),
           "--replacing", str(dest)]  # fmt: skip
    for a in allowed:
        cmd += ["--allow", a]
    try:
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as exc:
        raise DistributionError(f"the post-install check could not run: {exc}") from None
    try:
        result = CheckResult.from_dict(json.loads(run.stdout))
    except (ValueError, KeyError, TypeError):
        tail = "\n".join((run.stdout + run.stderr).strip().splitlines()[-20:])
        raise DistributionError(f"the post-install check failed (exit {run.returncode}):\n{tail}") from None
    if not result.ok:
        raise DistributionError("the installed package does not check out:\n" + render_check(result).rstrip())
    return result


# ---- who signed an installed package ---------------------------------------------------------------------------
def signer_of(package: Path) -> str | None:
    """The author of an installed package in short form (the key's fingerprint), `unverified` when its
    `package.json` does not verify, None for a package that was not installed from an archive."""
    path = Path(package) / PACKAGE_JSON
    if not path.exists():
        return None
    try:
        pkg = json.loads(path.read_text(encoding="utf-8"))
        check_package_json(pkg)
    except (OSError, ValueError, DistributionError):
        return "unverified"
    return fingerprint(pkg["author"])[:12] if attributed(pkg) else "unverified"
