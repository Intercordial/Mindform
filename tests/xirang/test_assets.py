"""Asset packages: manifests, package ids and file validation (glb, PNG, KTX2)."""

from __future__ import annotations

import json
import struct

import pytest
from nacl.signing import SigningKey

from mindform.identity import Signer
from mindform.xirang import assets
from mindform.xirang.assets import AssetError
from mindform.xirang.canon import ScopedSigner


def glb(gltf: dict | None = None, binary: bytes | None = b"\0\0\0\0", *, version: int = 2) -> bytes:
    doc = json.dumps(gltf if gltf is not None else {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 4}]})
    js = doc.encode() + b" " * (-len(doc) % 4)
    body = struct.pack("<II", len(js), assets.GLB_JSON) + js
    if binary is not None:
        body += struct.pack("<II", len(binary), assets.GLB_BIN) + binary
    return struct.pack("<4sII", b"glTF", version, 12 + len(body)) + body


def png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">II5B", width, height, 8, 6, 0, 0, 0)
    return assets.PNG_SIGNATURE + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\0\0\0\0" + b"\0" * 12


def ktx2(width: int, height: int, depth: int = 0, faces: int = 1) -> bytes:
    header = struct.pack("<9I", 37, 1, width, height, depth, 0, faces, 1, 0)
    return assets.KTX2_IDENTIFIER + header + b"\0" * 40


def author() -> ScopedSigner:
    return ScopedSigner(Signer(SigningKey.generate(), {"*": "auto"}).handle("t"), {"asset"})


@pytest.mark.spec("X-30")
def test_glb_must_embed_everything():
    assets.check_file("model/gltf-binary", glb())
    unlit = {"asset": {"version": "2.0"}, "extensionsUsed": ["KHR_materials_unlit"]}
    assets.check_file("model/gltf-binary", glb(unlit, None))
    bad = {
        "external buffer": {"asset": {"version": "2.0"}, "buffers": [{"uri": "https://example.org/a.bin"}]},
        "data uri image": {"asset": {"version": "2.0"}, "images": [{"uri": "data:image/png;base64,AA=="}]},
        "uri in extras": {"asset": {"version": "2.0"}, "nodes": [{"extras": {"x": [{"uri": "a"}]}}]},
        "extension": {"asset": {"version": "2.0"}, "extensionsUsed": ["EXT_meshopt_compression"]},
        "required extension": {"asset": {"version": "2.0"}, "extensionsRequired": ["KHR_draco_mesh_compression"]},
        "glTF 1": {"asset": {"version": "1.0"}},
    }
    for why, doc in bad.items():
        with pytest.raises(AssetError):
            assets.check_file("model/gltf-binary", glb(doc))
            pytest.fail(why)


def container(*chunks: tuple[int, bytes], version: int = 2) -> bytes:
    body = b"".join(struct.pack("<II", len(data), ctype) + data for ctype, data in chunks)
    return struct.pack("<4sII", b"glTF", version, 12 + len(body)) + body


def test_glb_container_is_checked():
    good = glb()
    js = json.dumps({"asset": {"version": "2.0"}}).encode()
    for data in (
        glb(version=1),
        good[:-2],  # truncated: the header's length is wrong
        good + b"\0\0\0\0",
        b"GLTF" + good[4:],
        container((assets.GLB_BIN, b"\0" * 4)),  # no JSON chunk first
        container((assets.GLB_JSON, js), (assets.GLB_BIN, b"\0" * 4), (assets.GLB_BIN, b"\0" * 4)),
        container((assets.GLB_JSON, js), (0x12345678, b"\0" * 4)),  # unknown chunk
        container((assets.GLB_JSON, b"{not json")),
        container((assets.GLB_JSON, b"[" * 100000 + b"]" * 100000)),  # too deep to parse
    ):
        with pytest.raises(AssetError):
            assets.check_file("model/gltf-binary", data)
    assets.check_file("model/gltf-binary", container((assets.GLB_JSON, js)))


@pytest.mark.spec("X-30")
def test_image_sizes_are_bounded():
    assets.check_file("image/png", png(4096, 4096))
    for data in (png(4097, 16), png(16, 5000), png(0, 16), b"\x89PNX\r\n\x1a\n" + png(1, 1)[8:]):
        with pytest.raises(AssetError):
            assets.check_file("image/png", data)
    assets.check_file("image/ktx2", ktx2(2048, 1024))
    assets.check_file("image/ktx2", ktx2(512, 512, faces=6))
    for data in (ktx2(8192, 16), ktx2(16, 16, depth=4), b"\0" * 12 + ktx2(4, 4)[12:]):
        with pytest.raises(AssetError):
            assets.check_file("image/ktx2", data)
    with pytest.raises(AssetError):
        assets.check_file("image/png", ktx2(4, 4))  # magic must match the declared type
    with pytest.raises(AssetError, match="not allowed"):
        assets.check_file("image/jpeg", b"\xff\xd8\xff")


def test_size_and_hash_must_match_the_manifest():
    data = png(64, 64)
    entry = assets.file_entry("tex/a.png", "image/png", data)
    assets.check_entry(entry, data)
    with pytest.raises(AssetError, match="sha256"):
        assets.check_entry({**entry, "sha256": "0" * 64}, data)
    with pytest.raises(AssetError, match="bytes"):
        assets.check_entry({**entry, "size": entry["size"] + 1}, data)
    with pytest.raises(AssetError, match="limit"):
        assets.check_entry(entry, data, {"asset_file_bytes": 10})


@pytest.mark.spec("X-30")
async def test_manifest_is_signed_and_addressed_by_its_hash():
    a = author()
    files = [
        assets.file_entry("model.glb", "model/gltf-binary", glb()),
        assets.file_entry("t/a.png", "image/png", png(2, 2)),
    ]
    m = await assets.sign_manifest(a, files, "CC-BY-4.0")
    assets.check_manifest(m)
    assert m["author"] == a.public_key and assets.attributed(m)
    pid = assets.package_id(m)
    assert len(pid) == 64 and pid == assets.package_id({**m, "sig": "other"})  # the id does not cover the signature
    assert assets.package_id({**m, "licence": "MIT"}) != pid
    assert not assets.attributed({**m, "licence": "MIT"})
    assert assets.find_file(m, "t/a.png")["type"] == "image/png" and assets.find_file(m, "x.png") is None
    assert assets.total_bytes([m, m]) == 2 * sum(f["size"] for f in files)


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("Model.glb", "model/gltf-binary"),  # upper case
        ("a/../b.glb", "model/gltf-binary"),
        ("a..b.glb", "model/gltf-binary"),
        ("/abs.glb", "model/gltf-binary"),
        ("model.png", "model/gltf-binary"),  # extension does not match the type
        ("a/b/c/d/e.png", "image/png"),  # five segments
        ("x" * 65 + ".png", "image/png"),
        (".hidden.png", "image/png"),
    ],
)
async def test_manifest_paths(path, media_type):
    m = await assets.sign_manifest(
        author(), [{"path": path, "type": media_type, "size": 10, "sha256": "a" * 64}], "MIT"
    )
    with pytest.raises(AssetError):
        assets.check_manifest(m)


async def test_manifest_structure():
    a = author()
    ok = {"path": "a.png", "type": "image/png", "size": 10, "sha256": "a" * 64}
    m = await assets.sign_manifest(a, [ok], "MIT")
    assets.check_manifest(m)
    bad = [
        {**m, "files": []},
        {**m, "files": [ok, ok]},
        {**m, "files": [{**ok, "type": "text/javascript", "path": "a.js"}]},
        {**m, "files": [{**ok, "size": 0}]},
        {**m, "files": [{**ok, "sha256": "A" * 64}]},
        {**m, "licence": ""},
        {**m, "extra": 1},
        {k: v for k, v in m.items() if k != "sig"},
    ]
    for x in bad:
        with pytest.raises(AssetError):
            assets.check_manifest(x)
    with pytest.raises(AssetError, match="size"):
        assets.check_manifest(m, {"asset_file_bytes": 5})


@pytest.mark.spec("X-30")
@pytest.mark.spec("X-31")
def test_glb_objects_may_carry_only_allowed_extensions():
    """Loaders act on an object's `extensions` whether or not the file declares them in extensionsUsed."""
    unlit = {"asset": {"version": "2.0"}, "materials": [{"extensions": {"KHR_materials_unlit": {}}}],
             "extensionsUsed": ["KHR_materials_unlit"]}  # fmt: skip
    assets.check_file("model/gltf-binary", glb(unlit, None))
    for doc in (
        {"asset": {"version": "2.0"}, "extensions": {"KHR_lights_punctual": {"lights": [{"type": "point"}] * 500}}},
        {"asset": {"version": "2.0"}, "nodes": [{"extensions": {"KHR_lights_punctual": {"light": 0}}}]},
        {"asset": {"version": "2.0"}, "bufferViews": [{"extensions": {"EXT_meshopt_compression": {"buffer": 0}}}]},
        {"asset": {"version": "2.0"}, "meshes": [{"extensions": ["KHR_draco_mesh_compression"]}]},
    ):
        with pytest.raises(AssetError, match="extensions"):
            assets.check_file("model/gltf-binary", glb(doc, None))


async def test_malformed_manifests_raise_asset_errors_only():
    """Whatever a manifest holds, checking it raises AssetError (never TypeError)."""
    a = author()
    ok = {"path": "a.png", "type": "image/png", "size": 10, "sha256": "a" * 64}
    m = await assets.sign_manifest(a, [ok], "MIT")
    for bad in (
        {**m, "files": [{**ok, "type": ["image/png"]}]},
        {**m, "files": [{**ok, "type": None}]},
        {**m, "files": [{**ok, "path": ["a.png"]}]},
        {**m, "files": [{**ok, "sha256": "a" * 64 + "\n"}]},
        {**m, "files": [{**ok, "size": True}]},
    ):
        with pytest.raises(AssetError):
            assets.check_manifest(bad)
    for media_type in (["image/png"], None, "image/png\n"):
        with pytest.raises(AssetError):
            assets.check_file(media_type, png(1, 1))
    with pytest.raises(AssetError):
        assets.check_file("image/png", "not bytes")
    assets.check_file("image/png", bytearray(png(2, 2)))


@pytest.mark.spec("X-30")
def test_paths_reject_a_final_newline():
    assert assets.valid_path("tex/a.png") and not assets.valid_path("tex/a.png\n")
    assert not assets.valid_path("tex/a.png\n", "image/png")
