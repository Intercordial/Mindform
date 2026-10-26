"""Asset packages ([X-30], [X-31]): signed manifests and the validation of their files.

A package is a manifest of files (path, media type, size, SHA-256) with its
author and licence, signed by the author and addressed by the hash of the
manifest. Only glTF binary, PNG and KTX2 are allowed, and nothing in a package
may make a renderer fetch or run anything: a glb's JSON may not contain any
`uri` (all data is embedded) and may use only an allowlist of extensions.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from collections.abc import Iterable, Mapping
from typing import Any

from mindform.xirang import canon
from mindform.xirang.canon import ScopedSigner
from mindform.xirang.vocab import doc_hash, text_ok, valid_hash, valid_key, valid_sig

TYPES = {"model/gltf-binary": ".glb", "image/png": ".png", "image/ktx2": ".ktx2"}  # media type -> extension
PATH_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}(/[a-z0-9][a-z0-9_.-]{0,63}){0,3}\Z")  # \Z: no final newline
MAX_FILES = 64
MAX_LICENCE = 64
MAX_IMAGE_SIDE = 4096
GLTF_EXTENSIONS = frozenset(
    {
        "KHR_materials_unlit",
        "KHR_texture_transform",
        "KHR_mesh_quantization",
        "KHR_materials_emissive_strength",
        "KHR_texture_basisu",
    }
)
DEFAULT_FILE_BYTES = 16 * 1024 * 1024  # genesis asset_file_bytes
DEFAULT_PLOT_BYTES = 128 * 1024 * 1024  # genesis asset_plot_bytes

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
KTX2_IDENTIFIER = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])
GLB_MAGIC = b"glTF"
GLB_JSON = 0x4E4F534A
GLB_BIN = 0x004E4942

MANIFEST_FIELDS = frozenset({"files", "author", "licence", "sig"})
FILE_FIELDS = frozenset({"path", "type", "size", "sha256"})


class AssetError(ValueError):
    """A manifest or file that is malformed, too large, or could make a renderer fetch or run something."""


# ---- manifests -----------------------------------------------------------------------------------------------
def package_id(manifest: Mapping[str, Any]) -> str:
    """The package's address: the digest of its manifest without the signature."""
    return doc_hash(manifest)


def valid_path(path: Any, media_type: str | None = None) -> bool:
    """A lower-case relative path of at most four segments, without '..', whose extension matches the type."""
    if not isinstance(path, str) or not PATH_RE.match(path) or ".." in path:
        return False
    return media_type is None or (_media(media_type) and path.endswith(TYPES[media_type]))


def _media(media_type: Any) -> bool:
    return isinstance(media_type, str) and media_type in TYPES


def check_manifest(manifest: Any, params: Mapping[str, Any] | None = None) -> None:
    """Structure and per-file size limit of a manifest (AssetError). The signature is checked separately
    (`attributed`), as for element definitions."""
    max_file = int((params or {}).get("asset_file_bytes", DEFAULT_FILE_BYTES))
    if not isinstance(manifest, dict) or set(manifest) != MANIFEST_FIELDS:
        raise AssetError(f"a manifest has exactly the fields {sorted(MANIFEST_FIELDS)}")
    files = manifest["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        raise AssetError(f"a manifest lists 1..{MAX_FILES} files")
    seen: set[str] = set()
    for f in files:
        if not isinstance(f, dict) or set(f) != FILE_FIELDS:
            raise AssetError(f"a manifest file has exactly the fields {sorted(FILE_FIELDS)}")
        if not _media(f["type"]):
            raise AssetError(f"media type {f['type']!r} is not allowed (only {', '.join(TYPES)})")
        if not valid_path(f["path"], f["type"]):
            ext = TYPES[f["type"]]
            raise AssetError(f"bad path {f['path']!r} for {f['type']} (lower case, no '..', extension {ext})")
        if f["path"] in seen:
            raise AssetError(f"path {f['path']!r} is listed twice")
        seen.add(f["path"])
        size = f["size"]
        if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= max_file:
            raise AssetError(f"{f['path']}: size must be 1..{max_file} bytes")
        if not valid_hash(f["sha256"]):
            raise AssetError(f"{f['path']}: sha256 must be 64 lower-case hex characters")
    if not valid_key(manifest["author"]):
        raise AssetError("manifest author must be a public key")
    if not text_ok(manifest["licence"], MAX_LICENCE, 1):
        raise AssetError(f"licence must be 1..{MAX_LICENCE} characters")
    if not valid_sig(manifest["sig"]):
        raise AssetError("manifest sig must be a signature")


async def sign_manifest(author: ScopedSigner, files: Iterable[Mapping[str, Any]], licence: str) -> dict[str, Any]:
    """A manifest of `files` ({path, type, size, sha256}) signed by its author (purpose `asset`)."""
    m = canon.normalize(
        {"files": sorted((dict(f) for f in files), key=lambda f: f["path"]), "author": author.public_key,
         "licence": licence}
    )  # fmt: skip
    m["sig"] = await canon.sign(author, "asset", m)
    return m


def file_entry(path: str, media_type: str, data: bytes) -> dict[str, Any]:
    """The manifest entry for a file's bytes."""
    return {"path": path, "type": media_type, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def attributed(manifest: Mapping[str, Any]) -> bool:
    """Does the manifest's signature by its author verify?"""
    return isinstance(manifest, dict) and canon.check_signed(manifest.get("author", ""), "asset", dict(manifest))


def find_file(manifest: Mapping[str, Any], path: str) -> dict[str, Any] | None:
    return next((f for f in manifest.get("files", []) if f.get("path") == path), None)


def total_bytes(manifests: Iterable[Mapping[str, Any]]) -> int:
    """The size of all files of these packages (what `asset_plot_bytes` bounds per plot)."""
    return sum(int(f.get("size", 0)) for m in manifests for f in m.get("files", []))


# ---- files ---------------------------------------------------------------------------------------------------
def check_file(
    media_type: str,
    data: bytes,
    *,
    size: int | None = None,
    sha256: str | None = None,
    max_bytes: int | None = None,
) -> None:
    """Validate a file's bytes for its media type (and its manifest size and hash, when given). AssetError."""
    if not _media(media_type):
        raise AssetError(f"media type {media_type!r} is not allowed")
    if not isinstance(data, bytes | bytearray | memoryview):
        raise AssetError("file data must be bytes")
    data = bytes(data)
    if max_bytes is not None and len(data) > max_bytes:
        raise AssetError(f"file is {len(data)} bytes, over the limit of {max_bytes}")
    if size is not None and len(data) != size:
        raise AssetError(f"file is {len(data)} bytes, the manifest says {size}")
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise AssetError("file does not match its sha256 in the manifest")
    {"model/gltf-binary": _check_glb, "image/png": _check_png, "image/ktx2": _check_ktx2}[media_type](data)


def check_entry(entry: Mapping[str, Any], data: bytes, params: Mapping[str, Any] | None = None) -> None:
    """Validate a file against its manifest entry."""
    check_file(
        entry["type"],
        data,
        size=entry["size"],
        sha256=entry["sha256"],
        max_bytes=int((params or {}).get("asset_file_bytes", DEFAULT_FILE_BYTES)),
    )


def _check_png(data: bytes) -> None:
    if len(data) < 33 or data[:8] != PNG_SIGNATURE:
        raise AssetError("not a PNG file")
    length, ctype, width, height = struct.unpack_from(">I4sII", data, 8)
    if length != 13 or ctype != b"IHDR":
        raise AssetError("PNG does not start with its IHDR chunk")
    _side(width, height)


def _check_ktx2(data: bytes) -> None:
    if len(data) < 80 or data[:12] != KTX2_IDENTIFIER:
        raise AssetError("not a KTX2 file")
    _fmt, _type_size, width, height, depth, layers, faces, _levels, _scheme = struct.unpack_from("<9I", data, 12)
    if depth != 0 or layers > 1 or faces not in (1, 6):
        raise AssetError("only 2D KTX2 textures (and cube maps) are allowed")
    _side(width, max(height, 1))


def _side(width: int, height: int) -> None:
    if not (1 <= width <= MAX_IMAGE_SIDE and 1 <= height <= MAX_IMAGE_SIDE):
        raise AssetError(f"image is {width}x{height}, larger than {MAX_IMAGE_SIDE}x{MAX_IMAGE_SIDE} (or empty)")


def _check_glb(data: bytes) -> None:
    if len(data) < 20:
        raise AssetError("not a glb file")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != GLB_MAGIC or version != 2:
        raise AssetError("not a glTF 2 binary (glb) file")
    if length != len(data):
        raise AssetError("glb header length does not match the file")
    chunks: list[tuple[int, bytes]] = []
    off = 12
    while off < length:
        if off + 8 > length:
            raise AssetError("glb chunk header is truncated")
        clen, ctype = struct.unpack_from("<II", data, off)
        off += 8
        if off + clen > length:
            raise AssetError("glb chunk is truncated")
        chunks.append((ctype, data[off : off + clen]))
        off += clen
    types = [t for t, _ in chunks]
    if not types or types[0] != GLB_JSON or types[1:] not in ([], [GLB_BIN]):
        raise AssetError("a glb holds one JSON chunk, optionally followed by one binary chunk")
    try:
        gltf = json.loads(chunks[0][1].decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise AssetError(f"glb JSON chunk is not valid JSON: {exc}") from exc
    if not isinstance(gltf, dict) or not isinstance(gltf.get("asset"), dict) or gltf["asset"].get("version") != "2.0":
        raise AssetError("glb JSON is not a glTF 2.0 document")
    _no_uri(gltf)
    for key in ("extensionsUsed", "extensionsRequired"):
        used = gltf.get(key, [])
        if not isinstance(used, list) or not all(isinstance(e, str) for e in used):
            raise AssetError(f"glb {key} must be a list of names")
        bad = sorted(set(used) - GLTF_EXTENSIONS)
        if bad:
            raise AssetError(f"glb uses extensions that are not allowed: {', '.join(bad)}")


def _no_uri(tree: Any) -> None:
    """No `uri` anywhere: every buffer and image must be embedded, so a renderer never fetches anything. And no
    object may carry an extension outside the allowlist: loaders such as three.js's act on an object's
    `extensions` whether or not the file declares them in `extensionsUsed`."""
    stack = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "uri" in node:
                raise AssetError("glb refers to external data (uri); all data must be embedded")
            ext = node.get("extensions")
            if isinstance(ext, dict):
                bad = sorted(set(ext) - GLTF_EXTENSIONS)
                if bad:
                    raise AssetError(f"glb uses extensions that are not allowed: {', '.join(bad)}")
            elif ext is not None:
                raise AssetError("glb extensions must be an object")
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
