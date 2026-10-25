"""Rebuild the library corpus (texts/ and catalog.json) from its sources.

See library/README.md for how to fetch the sources into var/library-src/. Run from the repo root:

    uv run --no-project --with opencc-python-reimplemented python -I library/tools/build.py

Generated: texts/{tang,song,shijing,hyakunin,basho}/ and catalog.json.
Hand-written and only indexed here: texts/original/.
"""

from __future__ import annotations

import glob
import json
import re
import shutil
from pathlib import Path

from opencc import OpenCC

LIB = Path(__file__).resolve().parents[1]
ROOT = LIB.parent
SRC = ROOT / "var" / "library-src"
POETRY = SRC / "chinese-poetry"
REF = SRC / "ref"
TOOLS = LIB / "tools"
TEXTS = LIB / "texts"
MAX_PART = 2500

PD = "public domain"
CP = "chinese-poetry (public domain)"
t2s = OpenCC("t2s").convert

# ---- 唐诗三百首 ---------------------------------------------------------------------------------
TANG_FIXES = {
    # (title, author): (old, new) — punctuation slips in the dataset, checked against standard editions
    ("静夜思", "李白"): ("疑是地上霜，", "疑是地上霜。"),
}
NOTE = re.compile(r"\s*[（(]([^（）()]*)[）)]")


def split_notes(line: str) -> tuple[str, list[str]]:
    notes = [n.strip() for n in NOTE.findall(line)]
    return NOTE.sub("", line).strip(), notes


def tang() -> list[dict]:
    data = json.loads((POETRY / "蒙学" / "tangshisanbaishou.json").read_text(encoding="utf-8"))
    out = []
    for group in data["content"]:
        form = t2s(group["type"])
        for p in group["content"]:
            title, author = t2s(p["chapter"]).strip(), t2s(p["author"]).strip()
            lines, notes = [], []
            for para in p["paragraphs"]:
                text, n = split_notes(zh(para))
                lines.append(text)
                notes += n
            fix = TANG_FIXES.get((title, author))
            if fix:
                lines = [ln.replace(*fix) for ln in lines]
            alts = []
            if p.get("subchapter"):
                alts = [a.strip() for a in t2s(p["subchapter"]).split("/") if a.strip() and a.strip() != title]
            n = len(out) + 1
            body = [f"# {title}", "", f"{author} · 唐 · 唐诗三百首 · {form}"]
            if alts:
                body.append("又题：" + "；".join(alts))
            body += ["", *lines]
            if notes:
                body += ["", "异文：" + "；".join(notes)]
            out.append(entry(f"tang-{n:03d}", title, author, "唐", "唐诗三百首", "zh", CP, body, "tang"))
    return out


# ---- 宋词三百首 ---------------------------------------------------------------------------------
# Famous pieces missing from the dataset's 宋词三百首 file, added from its 全宋词 files: (author, opening)
SONG_SUPPLEMENT = [
    ("苏轼", "大江东去"),
    ("苏轼", "老夫聊发少年狂"),
    ("李清照", "昨夜雨疏风骤"),
    ("李清照", "常记溪亭日暮"),
    ("李清照", "红藕香残玉簟秋"),
    ("李清照", "风住尘香花已尽"),
    ("辛弃疾", "醉里挑灯看剑"),
    ("辛弃疾", "明月别枝惊鹊"),
    ("辛弃疾", "少年不识愁滋味"),
    ("陆游", "红酥手"),
    ("秦观", "纤云弄巧"),
    ("范仲淹", "塞下秋来风景异"),
    ("晏殊", "槛菊愁烟兰泣露"),
    ("王观", "水是眼波横"),
]
PUNCT = re.compile(r"[，。、？！；：,.?!;:\s]")


def first_clause(text: str, limit: int = 12) -> str:
    return re.split(r"[，。？！；：]", text, maxsplit=1)[0].replace("、", "")[:limit]


FULLWIDTH = str.maketrans({"?": "？", "!": "！", ",": "，", ":": "：", ";": "；"})


def zh(text: str) -> str:
    """Traditional to simplified, with full-width punctuation."""
    return t2s(text).translate(FULLWIDTH).strip()


SONG_NOTES = {
    ("苏轼", "大江东去"): (
        "异文：此据《全宋词》；通行本作“羽扇纶巾，谈笑间，樯橹灰飞烟灭”“多情应笑我，早生华发”“人生如梦”。"
    ),
}


def song() -> list[dict]:
    anthology = json.loads((POETRY / "宋词" / "宋词三百首.json").read_text(encoding="utf-8"))
    full = []
    for f in sorted(glob.glob(str(POETRY / "宋词" / "ci.song.*.json"))):
        full += json.loads(Path(f).read_text(encoding="utf-8"))
    items = [(p, CP + ", 宋词三百首", False) for p in anthology]
    for author, opening in SONG_SUPPLEMENT:
        key = PUNCT.sub("", opening)
        hits = [p for p in full if p["author"] == author and PUNCT.sub("", "".join(p["paragraphs"])).startswith(key)]
        if not hits:
            raise SystemExit(f"supplement not found: {author} {opening}")
        items.append((hits[0], CP + ", 全宋词 (supplement)", True))
    out = []
    for p, source, supplement in items:
        author = t2s(p["author"]).strip()
        lines = [zh(x) for x in p["paragraphs"] if x.strip()]
        names = [t2s(x).strip() for x in re.split(r"[・·]", p["rhythmic"]) if x.strip()]
        tune = names[0]
        title = f"{tune}·{first_clause(lines[0])}"
        n = len(out) + 1
        tune_line = "词牌：" + tune + (f"（又名{'、'.join(names[1:])}）" if len(names) > 1 else "")
        body = [f"# {title}", "", f"{author} · 宋 · 宋词三百首", tune_line]
        if supplement:
            body.append("（补录：不在本书所据的《宋词三百首》选本中，据《全宋词》补入）")
        body += ["", *lines]
        note = next((v for (a, o), v in SONG_NOTES.items() if a == author and lines[0].startswith(o)), None)
        if note:
            body += ["", note]
        out.append(entry(f"song-{n:03d}", title, author, "宋", "宋词三百首", "zh", source, body, "song"))
    return out


# ---- 诗经 ---------------------------------------------------------------------------------------
SHIJING = [
    ("周南", "关雎"), ("周南", "卷耳"), ("周南", "桃夭"), ("周南", "芣苡"), ("周南", "汉广"),
    ("召南", "摽有梅"), ("召南", "小星"),
    ("邶风", "柏舟"), ("邶风", "燕燕"), ("邶风", "击鼓"), ("邶风", "式微"), ("邶风", "北风"), ("邶风", "静女"),
    ("卫风", "淇奥"), ("卫风", "硕人"), ("卫风", "氓"), ("卫风", "伯兮"), ("卫风", "木瓜"),
    ("王风", "黍离"), ("王风", "君子于役"), ("王风", "采葛"),
    ("郑风", "将仲子"), ("郑风", "女曰鸡鸣"), ("郑风", "风雨"), ("郑风", "子衿"), ("郑风", "出其东门"),
    ("郑风", "野有蔓草"), ("郑风", "溱洧"),
    ("魏风", "伐檀"), ("魏风", "硕鼠"),
    ("唐风", "葛生"),
    ("秦风", "蒹葭"), ("秦风", "无衣"),
    ("陈风", "月出"),
    ("豳风", "七月"), ("豳风", "东山"),
    ("鹿鸣之什", "鹿鸣"), ("鹿鸣之什", "采薇"),
    ("鸿雁之什", "鹤鸣"),
    ("谷风之什", "蓼莪"),
    ("文王之什", "文王"),
    ("那之什", "玄鸟"),
]  # fmt: skip


def shijing() -> list[dict]:
    data = json.loads((POETRY / "诗经" / "shijing.json").read_text(encoding="utf-8"))
    by_key = {(p["section"], p["title"]): p for p in data}
    out = []
    for key in SHIJING:
        p = by_key[key]
        title, chapter, section = (t2s(p[k]).strip() for k in ("title", "chapter", "section"))
        where = f"{chapter} · {section}" if section else chapter
        stanzas = [zh(x) for x in p["content"] if x.strip()]
        n = len(out) + 1
        body = [f"# {title}", "", f"佚名 · 先秦 · 诗经 · {where}", ""]
        for s in stanzas:
            body += [s, ""]
        out.append(entry(f"shijing-{n:03d}", title, "佚名", "先秦", "诗经", "zh", CP, body[:-1], "shijing"))
    return out


# ---- 小倉百人一首 -------------------------------------------------------------------------------
KYUJI = str.maketrans({"聲": "声", "戀": "恋", "晝": "昼", "獨": "独", "瀧": "滝", "濱": "浜", "貮": "弐", "圓": "円"})
AUTHOR_FIXES = {"源宗行朝臣": "源宗于朝臣"}  # a slip in the Wikisource table (みなもとのむねゆきあそん)
LINK = re.compile(r"\[\[(?:[^|\]]*:)?([^|\]]*)\|([^\]]*)\]\]")


def tsv(path: Path) -> list[list[str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            rows.append(line.split("\t"))
    return rows


def hyakunin() -> list[dict]:
    wiki = (REF / "hyakunin.wiki").read_text(encoding="utf-8")
    gloss = {int(r[0]): r[1].strip() for r in tsv(TOOLS / "hyakunin_zh.tsv")}
    out = []
    for row in wiki.split("\n|-\n"):
        if '<span id="' not in row:
            continue
        cells = [c.split("|", 2)[-1] for c in row.split("\n") if c.startswith("|")]
        poem, reading = cells[0].split("（", 1)
        lines = [x.strip().translate(KYUJI) for x in poem.split("<br />") if x.strip()]
        reading = re.sub(r"'''", "", reading.rstrip("）")).replace("<br />", " ")
        reading = re.sub(r"\s+", " ", reading).strip()
        m = LINK.search(cells[1])
        real, author = (m.group(1), m.group(2)) if m else ("", cells[1].split("<br")[0])
        author = AUTHOR_FIXES.get(author, author).translate(KYUJI)
        real = real.translate(KYUJI)
        source = re.sub(r"\[\[[^|\]]*\|([^\]]*)\]\]", r"\1", cells[2]).strip()
        source = re.sub(r"^(\S+?集)(\S)", r"\1 \2", source)
        n = len(out) + 1
        head = lines[0].split()
        title = " ".join(head[:2])
        who = author + (f"（{real}）" if real and real not in author and author not in real else "")
        body = [f"# {title}", "", f"{who} · 小仓百人一首 · 第{n}首", "", *lines, ""]
        body += [f"读法：{reading}", f"出典：{source}", f"大意：{gloss[n]}"]
        out.append(
            entry(f"hyakunin-{n:03d}", title, author, "日本（飞鸟—镰仓）", "小仓百人一首", "ja",
                  "Wikisource ja: 小倉百人一首 (public domain); Chinese gloss original (CC0)", body, "hyakunin")
        )  # fmt: skip
    if len(out) != 100 or set(gloss) != set(range(1, 101)):
        raise SystemExit(f"hyakunin: {len(out)} poems, {len(gloss)} glosses")
    return out


# ---- 芭蕉 ---------------------------------------------------------------------------------------
def basho() -> list[dict]:
    out = []
    for haiku, reading, kigo, source, gloss in tsv(TOOLS / "basho.tsv"):
        n = len(out) + 1
        title = haiku
        body = [f"# {title}", "", "松尾芭蕉 · 江户 · 芭蕉俳句", "", haiku, ""]
        body += [f"读法：{reading}", f"季语：{kigo}", f"出处：{source}", f"大意：{gloss}"]
        out.append(
            entry(f"basho-{n:03d}", title, "松尾芭蕉", "日本（江户）", "芭蕉俳句", "ja",
                  "Wikisource ja (public domain); reading and Chinese gloss original (CC0)", body, "basho")
        )  # fmt: skip
    return out


# ---- original works -----------------------------------------------------------------------------
ORIGINALS = [
    ("orig-compose", "作曲小手册", "texts/original/compose.md"),
    ("orig-garden", "庭院手记", "texts/original/garden.md"),
    ("orig-lyrics", "写歌词的小笔记", "texts/original/lyrics.md"),
]


def originals() -> list[dict]:
    out = []
    for id_, title, rel in ORIGINALS:
        text = (LIB / rel).read_text(encoding="utf-8")
        parts = count_parts(text)
        out.append(meta(id_, title, "Mindform", "当代", "原创小册子", "zh", "original", "CC0", rel, parts))
    return out


# ---- helpers -----------------------------------------------------------------------------------
def count_parts(text: str) -> int:
    """Parts are the `## ` sections (the text before the first one belongs to part 1)."""
    sections = [i for i, ln in enumerate(text.splitlines()) if ln.startswith("## ")]
    return max(1, len(sections))


def meta(id_, title, author, era, shelf, lang, source, license_, path, parts) -> dict:
    return {
        "id": id_,
        "title": title,
        "author": author,
        "era": era,
        "shelf": shelf,
        "lang": lang,
        "source": source,
        "license": license_,
        "path": path,
        "parts": parts,
    }


def entry(id_, title, author, era, shelf, lang, source, body, folder) -> dict:
    text = "\n".join(body).rstrip() + "\n"
    if any(ln.startswith("## ") for ln in body) or len(text) > MAX_PART:
        raise SystemExit(f"{id_}: unexpected section heading or too long ({len(text)} chars)")
    rel = f"texts/{folder}/{id_}.md"
    path = LIB / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return meta(id_, title, author, era, shelf, lang, source, PD, rel, 1)


def main() -> None:
    for folder in ("tang", "song", "shijing", "hyakunin", "basho"):
        shutil.rmtree(TEXTS / folder, ignore_errors=True)
    catalog = tang() + song() + shijing() + hyakunin() + basho() + originals()
    catalog.sort(key=lambda e: (e["shelf"], e["id"]))
    ids = [e["id"] for e in catalog]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate ids")
    lines = ",\n".join(json.dumps(e, ensure_ascii=False) for e in catalog)
    (LIB / "catalog.json").write_text(f"[\n{lines}\n]\n", encoding="utf-8")
    shelves: dict[str, int] = {}
    for e in catalog:
        shelves[e["shelf"]] = shelves.get(e["shelf"], 0) + 1
    print(json.dumps(shelves, ensure_ascii=False))


if __name__ == "__main__":
    main()
