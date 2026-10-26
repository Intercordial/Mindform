import json
import re

import pytest

from mindform import music
from mindform.clock import Clock
from mindform.env.base import ModuleContext
from mindform.env.library import MAX_RESULT, PAGE_SIZE, LibraryEnv, split_parts
from mindform.paths import REPO_ROOT

LIBRARY = REPO_ROOT / "library"
FIELDS = {"id", "title", "author", "era", "shelf", "lang", "source", "license", "path", "parts"}
NOTES = re.compile(r"```notes([^\n]*)\n(.*?)\n```", re.S)


def catalog() -> list[dict]:
    return json.loads((LIBRARY / "catalog.json").read_text(encoding="utf-8"))


async def started(env: LibraryEnv, state_dir) -> LibraryEnv:
    await env.start(ModuleContext(mind=state_dir.name, emit=lambda p: None, clock=Clock(), state_dir=state_dir))
    return env


def tiny_library(root, works: dict[str, str]):
    """A library with one shelf; `works` maps id -> markdown text."""
    entries = []
    for i, (wid, text) in enumerate(works.items()):
        (root / "texts").mkdir(parents=True, exist_ok=True)
        (root / "texts" / f"{wid}.md").write_text(text, encoding="utf-8")
        entries.append(
            {"id": wid, "title": f"Work {i}", "author": "Anon", "era": "now", "shelf": "Test", "lang": "en",
             "source": "test", "license": "CC0", "path": f"texts/{wid}.md", "parts": len(split_parts(text))}
        )  # fmt: skip
    (root / "catalog.json").write_text(json.dumps(entries), encoding="utf-8")
    return root


# ---- corpus -----------------------------------------------------------------------------------------
@pytest.mark.spec("L-1")
def test_catalog_integrity():
    entries = catalog()
    assert len(entries) > 700
    ids = [e["id"] for e in entries]
    assert len(ids) == len(set(ids)), "ids must be unique"
    assert [(e["shelf"], e["id"]) for e in entries] == sorted((e["shelf"], e["id"]) for e in entries)
    root = LIBRARY.resolve()
    for e in entries:
        assert set(e) == FIELDS, e["id"]
        assert all(isinstance(e[k], str) and e[k].strip() for k in FIELDS - {"parts"}), e["id"]
        path = (LIBRARY / e["path"]).resolve()
        assert path.is_relative_to(root) and path.is_file(), e["id"]
        text = path.read_text(encoding="utf-8")
        assert text.startswith("# ") and len(text.splitlines()) > 2, f"{e['id']}: title line and text"
        headings = sum(1 for line in text.splitlines() if line.startswith("## "))
        assert e["parts"] == max(1, headings), e["id"]
        parts = split_parts(text)
        assert len(parts) == e["parts"]
        assert all(p.strip() and len(p) <= 2600 for p in parts), e["id"]
        if e["source"] == "original":
            assert e["license"] == "CC0"


@pytest.mark.spec("L-1")
def test_shelves_hold_the_promised_books():
    shelves: dict[str, int] = {}
    for e in catalog():
        shelves[e["shelf"]] = shelves.get(e["shelf"], 0) + 1
    assert shelves["唐诗三百首"] == 320
    assert shelves["宋词三百首"] >= 280
    assert shelves["小仓百人一首"] == 100
    assert 45 <= shelves["芭蕉俳句"] <= 60
    assert 35 <= shelves["诗经"] <= 50
    titles = {e["title"] for e in catalog()}
    assert {"静夜思", "春晓", "登鹳雀楼", "将进酒", "关雎", "作曲小手册", "庭院手记"} <= titles
    assert "水调歌头·明月几时有" in titles


@pytest.mark.spec("L-1")
def test_famous_texts_read_as_expected():
    by_title = {e["title"]: e for e in catalog()}

    def body(title):
        return (LIBRARY / by_title[title]["path"]).read_text(encoding="utf-8")

    assert "床前明月光，疑是地上霜。\n举头望明月，低头思故乡。" in body("静夜思")
    assert "春眠不觉晓，处处闻啼鸟。" in body("春晓")
    assert "但愿人长久，千里共婵娟。" in body("水调歌头·明月几时有")
    assert "关关雎鸠，在河之洲。窈窕淑女，君子好逑。" in body("关雎")
    assert "わが衣手は 露にぬれつつ" in body("秋の田の かりほの庵の")
    assert "古池や蛙飛こむ水のおと" in body("古池や蛙飛こむ水のおと")


@pytest.mark.spec("L-7")
def test_melody_examples_fit_the_play_notation():
    blocks = []
    for path in sorted((LIBRARY / "texts").rglob("*.md")):
        blocks += NOTES.findall(path.read_text(encoding="utf-8"))
    assert len(blocks) >= 10
    titles = " ".join(head for head, _ in blocks)
    for name in ("さくらさくら", "小星星", "欢乐颂", "茉莉花"):
        assert name in titles
    for head, notes in blocks:
        bpm = int(re.search(r"bpm=(\d+)", head).group(1))
        parsed, ms = music.parse(notes, bpm)  # raises NotationError when a limit is broken
        assert parsed and ms <= music.MAX_SECONDS * 1000


# ---- module -----------------------------------------------------------------------------------------
@pytest.mark.spec("L-2")
async def test_instructions_are_deterministic(tmp_path):
    a = LibraryEnv()
    first = a.instructions()
    assert first == a.instructions()
    b = await started(LibraryEnv(), tmp_path / "sora")
    await b.act("read", {"id": "tang-011", "part": 1})
    assert b.instructions() == first  # the bookmark does not leak into the stable prefix
    for shelf in {e["shelf"] for e in catalog()}:
        assert shelf in first
    assert "library__read" in first


@pytest.mark.spec("L-3")
async def test_every_result_is_bounded(tmp_path):
    env = await started(LibraryEnv(), tmp_path / "sora")
    results = [await env.act("list", {"shelf": "", "page": 1})]
    shelves: dict[str, int] = {}
    for e in catalog():
        shelves[e["shelf"]] = shelves.get(e["shelf"], 0) + 1
    for shelf, n in shelves.items():
        pages = -(-n // PAGE_SIZE)
        for page in range(1, pages + 1):
            results.append(await env.act("list", {"shelf": shelf, "page": page}))
    for q in ("月", "の", "之", "春"):
        results.append(await env.act("search", {"query": q, "limit": 30}))
    for e in catalog():
        for part in range(1, e["parts"] + 1):
            results.append(await env.act("read", {"id": e["id"], "part": part}))
    assert all(not r.is_error for r in results)
    assert max(len(r.content) for r in results) <= MAX_RESULT


@pytest.mark.spec("L-3")
async def test_long_part_is_truncated_with_a_marker(tmp_path):
    root = tiny_library(tmp_path / "lib", {"big-001": "# Big\n\n" + "line of text\n" * 2000})
    env = await started(LibraryEnv(root), tmp_path / "sora")
    r = await env.act("read", {"id": "big-001", "part": 1})
    assert not r.is_error
    assert len(r.content) <= MAX_RESULT
    assert "truncated" in r.content


@pytest.mark.spec("L-4")
async def test_bookmark_persists_per_mind(tmp_path):
    sora = await started(LibraryEnv(), tmp_path / "sora")
    assert sora.observe() is None
    r = await sora.act("read", {"id": "tang-011", "part": 1})
    assert r.content.startswith("《静夜思》 (李白) — part 1/1")
    assert sora.observe() == "Last read: 《静夜思》 (李白), part 1/1."
    await sora.act("read", {"id": "orig-compose", "part": 2})
    assert "part 2/" in sora.observe()

    again = await started(LibraryEnv(), tmp_path / "sora")  # a restart of the same mind
    assert again.observe() == sora.observe()
    assert json.loads((tmp_path / "sora" / "library.json").read_text()) == {"id": "orig-compose", "part": 2}

    yui = await started(LibraryEnv(), tmp_path / "yui")  # another mind has its own bookmark
    assert yui.observe() is None


@pytest.mark.spec("L-4")
async def test_unreadable_bookmark_is_ignored(tmp_path):
    (tmp_path / "sora").mkdir()
    (tmp_path / "sora" / "library.json").write_text("{not json", encoding="utf-8")
    env = await started(LibraryEnv(), tmp_path / "sora")
    assert env.observe() is None


@pytest.mark.spec("L-5")
async def test_bad_input_yields_error_results(tmp_path):
    env = await started(LibraryEnv(), tmp_path / "sora")
    cases = [
        ("read", {"id": "nope-999", "part": 1}, "library__search"),
        ("read", {"id": "", "part": 1}, "empty"),
        ("read", {"id": "tang-011", "part": 9}, "between 1 and 1"),
        ("read", {"id": "tang-011", "part": -1}, "between 1 and 1"),
        ("read", {"id": "tang-011", "part": "two"}, "invalid arguments"),
        ("list", {"shelf": "no such shelf", "page": 1}, "唐诗三百首"),
        ("list", {"shelf": "唐诗三百首", "page": 99}, "between 1 and 8"),
        ("search", {"query": "   ", "limit": 10}, "empty"),
        ("shelve", {}, "unknown action"),
    ]
    for action, args, hint in cases:
        r = await env.act(action, args)
        assert r.is_error, (action, args)
        assert hint in r.content, (action, args, r.content)
    assert env.observe() is None  # failed reads do not move the bookmark


@pytest.mark.spec("L-5")
async def test_title_given_as_id_suggests_the_id(tmp_path):
    env = await started(LibraryEnv(), tmp_path / "sora")
    r = await env.act("read", {"id": "静夜思", "part": 1})
    assert r.is_error and "tang-011" in r.content


@pytest.mark.spec("L-5")
async def test_missing_catalog_closes_the_library(tmp_path):
    env = await started(LibraryEnv(tmp_path / "nowhere"), tmp_path / "sora")
    assert "closed" in env.instructions()
    for action, args in (("list", {"shelf": "", "page": 1}), ("read", {"id": "tang-011", "part": 1})):
        r = await env.act(action, args)
        assert r.is_error


@pytest.mark.spec("L-6")
async def test_search_ranks_titles_then_authors_then_text(tmp_path):
    env = await started(LibraryEnv(), tmp_path / "sora")
    r = await env.act("search", {"query": "明月", "limit": 30})
    lines = r.content.splitlines()
    assert "works match '明月'" in lines[0]
    ids = [ln.split()[0] for ln in lines[1:]]
    title_hits = [e["id"] for e in catalog() if "明月" in e["title"]]
    assert title_hits and ids[: len(title_hits)] == title_hits  # title hits first, in catalog order
    assert "tang-011" in ids  # 静夜思 matches by its text and shows the line
    assert "床前明月光" in next(ln for ln in lines if ln.startswith("tang-011"))

    r = await env.act("search", {"query": "李白", "limit": 30})
    ids = [ln.split()[0] for ln in r.content.splitlines()[1:]]
    by_title = [e["id"] for e in catalog() if "李白" in e["title"]]  # e.g. 梦李白
    by_author = [e["id"] for e in catalog() if e["author"] == "李白" and e["id"] not in by_title]
    assert by_title and ids == (by_title + by_author)[:30]

    r = await env.act("search", {"query": "李清照", "limit": 3})
    assert "showing 3" in r.content and len(r.content.splitlines()) == 4

    r = await env.act("search", {"query": "秋の田のかりほの庵", "limit": 5})  # spacing ignored
    assert "hyakunin-001" in r.content

    r = await env.act("search", {"query": "zzzz-not-there", "limit": 5})
    assert not r.is_error and "no works" in r.content
