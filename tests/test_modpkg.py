"""M11 W3: signed distribution of module packages (`mindform.modpkg`): publish, the index, install with every
verification, what is refused, and the `mindform module publish | install | list` commands."""

from __future__ import annotations

import io
import json
import shutil
import tarfile
from pathlib import Path

import pytest
import tomli_w
from aiohttp import web
from nacl.signing import SigningKey

from mindform.catalog import Catalog
from mindform.cli import main
from mindform.identity import Signer, fingerprint
from mindform.modpkg import (
    INDEX_JSON,
    PACKAGE_JSON,
    TRUSTED,
    DistributionError,
    archive,
    collect_files,
    install,
    package_hash,
    publish,
    read_archive,
    sign_package,
    signer_of,
    trusted_keys,
    version_key,
)
from mindform.packages import read_manifest
from mindform.xirang import canon, seed
from mindform.xirang.canon import ScopedSigner

PACKAGES = Path(__file__).resolve().parents[1] / "testdata" / "packages"
HELLO = PACKAGES / "hello"
LIBRARY = Path(__file__).resolve().parents[1] / "packages" / "library"


def signer(caller: str = "t") -> ScopedSigner:
    return ScopedSigner(Signer(SigningKey.generate(), {"*": "auto"}).handle(caller), {"module_package", "module_index"})


def copy_hello(dst: Path, version: str | None = None, pid: str | None = None) -> Path:
    shutil.copytree(HELLO, dst)
    if version or pid:
        text = (dst / "module.toml").read_text(encoding="utf-8")
        if version:
            text = text.replace('version = "0.1.0"', f'version = "{version}"')
        if pid:
            text = text.replace('id = "hello"', f'id = "{pid}"')
        (dst / "module.toml").write_text(text, encoding="utf-8")
    return dst


@pytest.fixture
def modules(tmp_path) -> Path:
    d = tmp_path / "modules"
    d.mkdir()
    return d


def leftovers(modules: Path) -> list[str]:
    return sorted(p.name for p in modules.iterdir() if p.name != TRUSTED)


# ---- publish --------------------------------------------------------------------------------------------------
async def test_publish_writes_a_signed_index_and_a_deterministic_archive(tmp_path):
    pkg = copy_hello(tmp_path / "hello")
    (pkg / "mindform_hello" / "__pycache__").mkdir(exist_ok=True)  # copied along with the fixture, perhaps
    (pkg / "mindform_hello" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    (pkg / ".git").mkdir()
    (pkg / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (pkg / ".DS_Store").write_bytes(b"\0")
    (pkg / "allowed.toml").write_text('allowed = ["files"]\n', encoding="utf-8")  # the installer's, not ours
    author, publisher = signer("author"), signer("publisher")
    out = tmp_path / "index"
    entry = await publish(pkg, out, author, publisher)
    assert set(entry) == {"id", "version", "hash", "author", "size", "url"}
    assert entry["id"] == "hello" and entry["version"] == "0.1.0" and entry["author"] == author.public_key
    assert entry["url"] == f"{entry['hash']}.tar" and (out / entry["url"]).stat().st_size == entry["size"]
    index = json.loads((out / INDEX_JSON).read_text(encoding="utf-8"))
    assert set(index) == {"packages", "updated", "sig"} and index["updated"] == 1 and index["packages"] == [entry]
    assert canon.check_signed(publisher.public_key, "module_index", index)
    assert not canon.check_signed(author.public_key, "module_index", index)
    # the archive: package.json first, then the files by path; nothing local, nothing hidden
    data = (out / entry["url"]).read_bytes()
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        names = tar.getnames()
        infos = tar.getmembers()
    assert names[0] == PACKAGE_JSON and names[1:] == sorted(names[1:])
    assert "mindform_hello/__init__.py" in names and "module.toml" in names and "tests/test_hello.py" in names
    assert not any("__pycache__" in n or n.startswith(".") or n == "allowed.toml" for n in names)
    assert all((i.mtime, i.uid, i.gid, i.uname, i.gname, i.mode) == (0, 0, 0, "", "", 0o644) for i in infos)
    pj, files = read_archive(data)
    assert set(pj) == {"files", "module", "author", "sig"} and pj["author"] == author.public_key
    assert [f["path"] for f in pj["files"]] == names[1:] and set(pj["files"][0]) == {"path", "size", "sha256"}
    assert pj["module"]["id"] == "hello" and pj["module"]["signature"]["requires"][0]["name"] == "identity"
    assert canon.check_signed(author.public_key, "module_package", pj) and package_hash(pj) == entry["hash"]
    assert set(files) == set(names[1:])
    # deterministic: the same files and author give the same bytes, whatever the time or the directory
    again = await publish(pkg, tmp_path / "index2", author, publisher)
    assert again["hash"] == entry["hash"] and (tmp_path / "index2" / again["url"]).read_bytes() == data
    assert archive(pj, collect_files(pkg)) == data
    # republishing replaces the entry of that id and version and bumps the sequence number
    (pkg / "README.md").write_text("hello\n", encoding="utf-8")
    third = await publish(pkg, out, author, publisher)
    index = json.loads((out / INDEX_JSON).read_text(encoding="utf-8"))
    assert index["updated"] == 2 and index["packages"] == [third] and third["hash"] != entry["hash"]
    assert not (out / entry["url"]).exists() and (out / third["url"]).exists()  # the orphan archive is gone


async def test_publish_refuses_links_and_odd_paths(tmp_path):
    pkg = copy_hello(tmp_path / "hello")
    (pkg / "link.py").symlink_to(pkg / "module.toml")
    with pytest.raises(DistributionError, match="links are not packaged"):
        collect_files(pkg)
    (pkg / "link.py").unlink()
    (pkg / "bad name.txt").write_text("x", encoding="utf-8")
    with pytest.raises(DistributionError, match="path not allowed"):
        collect_files(pkg)
    (pkg / "bad name.txt").unlink()
    assert [p for p, _ in collect_files(pkg)] == ["mindform_hello/__init__.py", "module.toml", "tests/test_hello.py"]
    with pytest.raises(DistributionError, match="no module.toml"):
        collect_files(tmp_path)


def test_version_ordering():
    versions = ["1.0.0", "0.9.9", "1.0.0-rc.1", "1.0.0-alpha", "0.10.0", "1.0.0+build"]
    assert sorted(versions, key=version_key) == ["0.9.9", "0.10.0", "1.0.0-alpha", "1.0.0-rc.1", "1.0.0", "1.0.0+build"]


# ---- install ---------------------------------------------------------------------------------------------------
@pytest.mark.spec("S-12")
async def test_publish_then_install_round_trip(tmp_path, modules):
    key = signer()
    out = tmp_path / "index"
    await publish(copy_hello(tmp_path / "hello"), out, key)
    done = await install("hello", str(out), modules=modules, trusted=[key.public_key], allow=["files"])
    assert done.id == "hello" and done.version == "0.1.0" and done.path == modules / "hello" and done.check.ok
    assert done.author == key.public_key and done.allowed == ("files",)
    names = sorted(p.name for p in done.path.iterdir())
    assert names == ["allowed.toml", "mindform_hello", "module.toml", "package.json", "tests"]
    assert read_manifest(done.path) == read_manifest(HELLO)
    assert (done.path / "allowed.toml").read_text(encoding="utf-8") == 'allowed = [\n    "files",\n]\n'
    assert leftovers(modules) == ["hello"]  # no temporary directory left
    assert signer_of(done.path) == fingerprint(key.public_key)[:12] and signer_of(HELLO) is None
    cat = Catalog()
    assert cat.load([done.path])[0].ok and cat.get("hello").origin == str(done.path)
    # the index file itself, or the directory, name the same index; reinstalling replaces the installation
    again = await install("hello@0.1.0", str(out / INDEX_JSON), modules=modules, trusted=[key.public_key])
    assert again.allowed == () and (done.path / "allowed.toml").read_text(encoding="utf-8") == "allowed = []\n"
    assert leftovers(modules) == ["hello"]


@pytest.mark.spec("S-12")
async def test_a_tampered_archive_is_refused_and_leaves_nothing(tmp_path, modules):
    key = signer()
    out = tmp_path / "index"
    entry = await publish(copy_hello(tmp_path / "hello"), out, key)
    path = out / entry["url"]
    data = bytearray(path.read_bytes())
    at = data.find(b"def make(args")  # a byte of a file's content: the size is kept, the sha256 is not
    assert at > 0
    data[at] ^= 0x01
    path.write_bytes(bytes(data))
    with pytest.raises(DistributionError, match="does not match its size or sha256"):
        await install("hello", str(out), modules=modules, trusted=[key.public_key])
    assert leftovers(modules) == []
    # a byte of package.json: the hash in the index no longer matches
    data = bytearray(path.read_bytes())
    at = data.find(b'"licence": "MIT"')
    data[at + 12] = ord("X")
    path.write_bytes(bytes(data))
    with pytest.raises(DistributionError, match="does not match the hash"):
        await install("hello", str(out), modules=modules, trusted=[key.public_key])
    # a byte appended: the size differs
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(DistributionError, match="bytes, the index says"):
        await install("hello", str(out), modules=modules, trusted=[key.public_key])
    assert leftovers(modules) == []


async def test_an_untrusted_publisher_is_refused(tmp_path, modules):
    key, other = signer(), signer("other")
    out = tmp_path / "index"
    await publish(copy_hello(tmp_path / "hello"), out, key)
    with pytest.raises(DistributionError, match="not signed by a trusted publisher"):
        await install("hello", str(out), modules=modules, trusted=[other.public_key])
    with pytest.raises(DistributionError, match="no trusted publisher"):
        await install("hello", str(out), modules=modules, trusted=[])
    # a tampered index (an entry changed after signing) fails the same check
    index = json.loads((out / INDEX_JSON).read_text(encoding="utf-8"))
    index["packages"][0]["version"] = "9.9.9"
    (out / INDEX_JSON).write_text(json.dumps(index), encoding="utf-8")
    with pytest.raises(DistributionError, match="not signed by a trusted publisher"):
        await install("hello@9.9.9", str(out), modules=modules, trusted=[key.public_key])
    assert leftovers(modules) == []


async def _raw_index(out: Path, publisher: ScopedSigner, pkg: dict, data: bytes, **over) -> None:
    out.mkdir(parents=True, exist_ok=True)
    digest = package_hash(pkg)
    (out / f"{digest}.tar").write_bytes(data)
    entry = {"id": pkg["module"]["id"], "version": pkg["module"]["version"], "hash": digest, "author": pkg["author"],
             "size": len(data), "url": f"{digest}.tar", **over}  # fmt: skip
    index = canon.normalize({"packages": [entry], "updated": 1})
    index["sig"] = await canon.sign(publisher, "module_index", index)
    (out / INDEX_JSON).write_text(json.dumps(index), encoding="utf-8")


async def test_a_wrong_author_signature_is_refused(tmp_path, modules):
    author, impostor, publisher = signer("author"), signer("impostor"), signer("publisher")
    pkg_dir = copy_hello(tmp_path / "hello")
    files = collect_files(pkg_dir)
    manifest = read_manifest(pkg_dir)
    pkg = await sign_package(author, files, manifest)
    pkg["sig"] = (await sign_package(impostor, files, manifest))["sig"]  # the author's key, another's signature
    out = tmp_path / "index"
    await _raw_index(out, publisher, pkg, archive(pkg, files))
    with pytest.raises(DistributionError, match="author's signature does not verify"):
        await install("hello", str(out), modules=modules, trusted=[publisher.public_key])
    # the index names another author than the manifest
    good = await sign_package(author, files, manifest)
    await _raw_index(tmp_path / "index2", publisher, good, archive(good, files), author=impostor.public_key)
    with pytest.raises(DistributionError, match="author differs"):
        await install("hello", str(tmp_path / "index2"), modules=modules, trusted=[publisher.public_key])
    assert leftovers(modules) == []


def _tar(entries: list[tuple[str, bytes]], link: tuple[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link[0])
            info.type = tarfile.SYMTYPE
            info.linkname = link[1]
            tar.addfile(info)
    return buf.getvalue()


async def test_path_traversal_absolute_paths_and_links_are_refused(tmp_path, modules):
    author = signer()
    pkg_dir = copy_hello(tmp_path / "hello")
    files = collect_files(pkg_dir)
    pkg = await sign_package(author, files, read_manifest(pkg_dir))
    pj = (json.dumps(pkg, sort_keys=True) + "\n").encode()
    for bad in ("../evil.py", "/etc/evil", "a/../../evil", ".hidden", "x/" + "y" * 65):
        data = _tar([(PACKAGE_JSON, pj), *files, (bad, b"evil")])
        await _raw_index(tmp_path / "idx", author, pkg, data)
        with pytest.raises(DistributionError, match="path not allowed"):
            await install("hello", str(tmp_path / "idx"), modules=modules, trusted=[author.public_key])
    data = _tar([(PACKAGE_JSON, pj), *files], link=("mindform_hello/link.py", "/etc/passwd"))
    await _raw_index(tmp_path / "idx", author, pkg, data)
    with pytest.raises(DistributionError, match="not a regular file"):
        await install("hello", str(tmp_path / "idx"), modules=modules, trusted=[author.public_key])
    # an extra file the manifest does not list, or a listed one missing
    data = _tar([(PACKAGE_JSON, pj), *files, ("extra.py", b"x")])
    await _raw_index(tmp_path / "idx", author, pkg, data)
    with pytest.raises(DistributionError, match="not listed: extra.py"):
        await install("hello", str(tmp_path / "idx"), modules=modules, trusted=[author.public_key])
    data = _tar([(PACKAGE_JSON, pj), *files[1:]])
    await _raw_index(tmp_path / "idx", author, pkg, data)
    with pytest.raises(DistributionError, match="missing: mindform_hello/__init__.py"):
        await install("hello", str(tmp_path / "idx"), modules=modules, trusted=[author.public_key])
    assert leftovers(modules) == []
    assert sorted(p.name for p in (tmp_path / "idx").iterdir()) == [package_hash(pkg) + ".tar", INDEX_JSON]


async def test_version_selection(tmp_path, modules):
    key = signer()
    out = tmp_path / "index"
    for v in ("0.1.0", "0.2.0-rc.1", "0.2.0", "0.10.0-beta"):
        await publish(copy_hello(tmp_path / f"hello-{v}", version=v), out, key)
    index = json.loads((out / INDEX_JSON).read_text(encoding="utf-8"))
    assert [e["version"] for e in index["packages"]] == ["0.1.0", "0.2.0-rc.1", "0.2.0", "0.10.0-beta"]
    assert index["updated"] == 4
    done = await install("hello", str(out), modules=modules, trusted=[key.public_key])
    assert done.version == "0.10.0-beta"  # the highest version
    done = await install("hello@0.2.0", str(out), modules=modules, trusted=[key.public_key])
    assert done.version == "0.2.0" and read_manifest(modules / "hello").version == "0.2.0"
    with pytest.raises(DistributionError, match=r"version 9\.9\.9 of hello is not in the index \(it has 0\.1\.0"):
        await install("hello@9.9.9", str(out), modules=modules, trusted=[key.public_key])
    with pytest.raises(DistributionError, match="nothing is not in the index"):
        await install("nothing", str(out), modules=modules, trusted=[key.public_key])
    assert leftovers(modules) == ["hello"] and read_manifest(modules / "hello").version == "0.2.0"


async def test_a_package_that_does_not_check_out_is_not_installed(tmp_path, modules):
    key = signer()
    out = tmp_path / "index"
    await publish(copy_hello(tmp_path / "board", pid="board"), out, key)  # a builtin's id: level 1 refuses it
    with pytest.raises(DistributionError, match="no shadowing"):
        await install("board", str(out), modules=modules, trusted=[key.public_key])
    assert leftovers(modules) == []
    await publish(PACKAGES / "greedy", out, key)  # needs `network`: refused unless allowed
    with pytest.raises(DistributionError, match="has not allowed"):
        await install("greedy", str(out), modules=modules, trusted=[key.public_key])
    assert leftovers(modules) == []
    done = await install("greedy", str(out), modules=modules, trusted=[key.public_key], allow=["network"])
    assert done.allowed == ("network",) and leftovers(modules) == ["greedy"]
    with pytest.raises(DistributionError, match="unknown capability"):
        await install("greedy", str(out), modules=modules, trusted=[key.public_key], allow=["root"])


def test_trusted_toml(tmp_path, modules):
    key = signer().public_key
    calls = []

    def default() -> str:
        calls.append(1)
        return key

    assert trusted_keys(modules, default) == [key] and calls == [1]
    assert (modules / TRUSTED).read_text(encoding="utf-8") == f'trusted = [\n    "{key}",\n]\n'
    assert trusted_keys(modules, default) == [key] and calls == [1]  # read, not regenerated
    (modules / TRUSTED).write_text("trusted = 1\n", encoding="utf-8")
    with pytest.raises(DistributionError, match="list of public keys"):
        trusted_keys(modules, default)
    (modules / TRUSTED).write_text('trusted = ["nope"]\n', encoding="utf-8")
    with pytest.raises(DistributionError, match="list of public keys"):
        trusted_keys(modules, default)
    with pytest.raises(DistributionError, match="not a public key"):
        trusted_keys(tmp_path / "other", lambda: "nope")


async def test_install_over_http_with_a_size_cap(tmp_path, modules, monkeypatch):
    key = signer()
    out = tmp_path / "index"
    await publish(copy_hello(tmp_path / "hello"), out, key)
    app = web.Application()
    app.router.add_static("/idx/", out)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]  # noqa: SLF001
    try:
        base = f"http://127.0.0.1:{port}/idx/"
        done = await install("hello", base, modules=modules, trusted=[key.public_key])
        assert done.path == modules / "hello" and leftovers(modules) == ["hello"]
        done = await install("hello", base + INDEX_JSON, modules=modules, trusted=[key.public_key])
        assert done.check.ok
        import mindform.modpkg as modpkg

        monkeypatch.setattr(modpkg, "MAX_INDEX_BYTES", 100)
        with pytest.raises(DistributionError, match="more than 100 bytes"):
            await install("hello", base, modules=modules, trusted=[key.public_key])
        monkeypatch.setattr(modpkg, "MAX_INDEX_BYTES", 1024 * 1024)
        monkeypatch.setattr(modpkg, "MAX_ARCHIVE_BYTES", 100)
        with pytest.raises(DistributionError, match="size must be 1..100"):  # the index entry is checked first
            await install("hello", base, modules=modules, trusted=[key.public_key])
        with pytest.raises(DistributionError, match="HTTP 404"):
            await install("hello", f"http://127.0.0.1:{port}/nowhere/", modules=modules, trusted=[key.public_key])
        with pytest.raises(DistributionError, match="only a path or an http"):
            await install("hello", "ftp://example.org/index.json", modules=modules, trusted=[key.public_key])
    finally:
        await runner.cleanup()


# ---- the commands ------------------------------------------------------------------------------------------------
def test_cli_publish_install_list(tmp_path, modules, capsys, monkeypatch):
    keys = tmp_path / "keys"
    out = tmp_path / "index"
    monkeypatch.setenv("MINDFORM_MODULES", str(modules))
    assert main(["module", "publish", str(LIBRARY), "--out", str(out), "--key", str(keys)]) == 0
    text = capsys.readouterr().out
    owner = seed.owner_signers(seed.load_key(keys))
    assert "published library_remote 0.1.0" in text and owner.key in text
    assert (
        main(["module", "install", "library_remote", "--index", str(out), "--allow", "files", "--key", str(keys)]) == 0
    )
    text = capsys.readouterr().out
    assert "installed library_remote 0.1.0" in text and "allowed: files" in text and "levels 1-4 passed" in text
    assert (modules / TRUSTED).read_text(encoding="utf-8") == f'trusted = [\n    "{owner.key}",\n]\n'
    assert main(["module", "list"]) == 0
    text = capsys.readouterr().out
    short = fingerprint(owner.key)[:12]
    assert "library_remote 0.1.0    env" in text and short in text and "loaded (out of process)" in text
    assert main(["module", "list", "--json"]) == 0
    rows = {r["id"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["library_remote"]["signer"] == short and rows["library_remote"]["host"] == "out of process"
    assert rows["library"]["signer"] is None and rows["library"]["host"] is None
    # failures are exit status 1 with the reason, and leave nothing
    assert main(["module", "install", "nothing", "--index", str(out), "--key", str(keys)]) == 1
    assert "not in the index" in capsys.readouterr().err
    assert main(["module", "install", "library_remote", "--index", str(tmp_path / "nowhere"), "--key", str(keys)]) == 1
    assert leftovers(modules) == ["library_remote"]
    # another owner key is not trusted
    other = tmp_path / "other"
    assert main(["module", "publish", str(HELLO), "--out", str(tmp_path / "index2"), "--key", str(other)]) == 0
    capsys.readouterr()
    assert main(["module", "install", "hello", "--index", str(tmp_path / "index2"), "--key", str(keys)]) == 1
    assert "not signed by a trusted publisher" in capsys.readouterr().err
    assert leftovers(modules) == ["library_remote"]
    # the default key is the house owner's (var/owner/keystore under MINDFORM_HOME)
    assert main(["module", "publish", str(HELLO), "--out", str(tmp_path / "index3")]) == 0
    capsys.readouterr()
    assert (Path(tmp_path / "var" / "owner" / "keystore" / "identity.key")).exists()
    (modules / TRUSTED).unlink()
    assert main(["module", "install", "hello", "--index", str(tmp_path / "index3")]) == 0
    capsys.readouterr()
    assert leftovers(modules) == ["hello", "library_remote"]
    assert (
        signer_of(modules / "hello")
        == fingerprint(seed.load_key(tmp_path / "var" / "owner" / "keystore").public_key)[:12]
    )


def test_signer_of_an_edited_installation_is_unverified(tmp_path):
    pkg = copy_hello(tmp_path / "hello")
    (pkg / PACKAGE_JSON).write_text("{}", encoding="utf-8")
    assert signer_of(pkg) == "unverified"
    (pkg / PACKAGE_JSON).write_text("not json", encoding="utf-8")
    assert signer_of(pkg) == "unverified"
    (pkg / PACKAGE_JSON).write_text(
        json.dumps({"files": [{"path": "module.toml", "size": 1, "sha256": "0" * 64}], "module": {}, "author": "x",
                    "sig": "y"}), encoding="utf-8")  # fmt: skip
    assert signer_of(pkg) == "unverified"
    assert tomli_w.dumps({"allowed": []}) == "allowed = []\n"
