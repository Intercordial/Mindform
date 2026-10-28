# Library corpus

Books for the minds' `library` environment (`packages/mind/src/mindform/env/library.py`, spec: `packages/mind/spec/library.md`).

```
catalog.json          one entry per work, sorted by shelf, then id
texts/<shelf>/*.md    a title line, then the text; long works are split into parts by "## " headings
tools/build.py        rebuilds texts/{tang,song,shijing,hyakunin,basho}/ and catalog.json
tools/*.tsv           hand-written data: glosses for the waka, the haiku list
texts/original/       hand-written works (not generated)
```

## Shelves

| Shelf | Works | ids | Source | Licence |
|---|---|---|---|---|
| 唐诗三百首 | 320 | tang-001… | chinese-poetry `蒙学/tangshisanbaishou.json` | public domain |
| 宋词三百首 | 294 | song-001… | chinese-poetry `宋词/宋词三百首.json` (280) + 14 famous pieces from its 全宋词 files, marked 补录 | public domain |
| 诗经 | 42 | shijing-001… | chinese-poetry `诗经/shijing.json`, a selection of the best-known pieces | public domain |
| 小仓百人一首 | 100 | hyakunin-001… | Japanese Wikisource, 小倉百人一首 (text, historical-kana reading, source anthology) | public domain; Chinese glosses CC0 |
| 芭蕉俳句 | 50 | basho-001… | standard texts, checked against Japanese Wikisource | public domain; readings, season words, glosses CC0 |
| 原创小册子 | 3 | orig-* | written for this project: 作曲小手册, 庭院手记, 写歌词的小笔记 | CC0 |

The classical texts are in the public domain. The chinese-poetry repository
(https://github.com/chinese-poetry/chinese-poetry, MIT licence, used at commit
`b8594f81a89752241442f2ce267d6f66f96704ee`) is only the carrier; no code from it is used.
Wikisource texts are marked PD-old. The melodies transcribed in 作曲小手册 are traditional or
long out of copyright (さくらさくら, Twinkle Twinkle, Beethoven's Ode to Joy theme, the Jiangsu
folk tune 茉莉花 in its common version).

## Rebuilding

The raw sources go to `var/library-src/` (gitignored) and are never committed.

```bash
mkdir -p var/library-src/ref && cd var/library-src
git clone --depth 1 --filter=blob:none --sparse https://github.com/chinese-poetry/chinese-poetry.git
git -C chinese-poetry sparse-checkout set --no-cone /LICENSE /蒙学/tangshisanbaishou.json \
    /宋词/宋词三百首.json "/宋词/ci.song.*.json" /诗经/shijing.json
curl -sS -o ref/hyakunin.wiki \
    "https://ja.wikisource.org/w/index.php?title=%E5%B0%8F%E5%80%89%E7%99%BE%E4%BA%BA%E4%B8%80%E9%A6%96&action=raw"
cd ../..
uv run --no-project --with opencc-python-reimplemented python -I library/tools/build.py
uv run pytest -q tests/test_library.py
```

OpenCC is pulled in only for the build (`--no-project --with`), not as a project dependency.

References used for checking only (same folder, not needed by the build): Wikisource
`おくのほそ道`, `野ざらし紀行` and `芭蕉俳句全集` (1903, via the parse API); Wikipedia's scores of
Mo Li Hua, Twinkle Twinkle and Ode to Joy.

## Editorial notes

- Chinese texts are converted to simplified characters (OpenCC `t2s`) with full-width punctuation.
  Characters that OpenCC keeps, such as 沈 for 沉 in some Song lyrics, are left as in the source.
- 唐诗三百首: the dataset's inline variant notes (`(明年 一作：年年)`) are moved to an `异文` line;
  alternative titles go to a `又题` line. 静夜思: a trailing comma after 疑是地上霜 is corrected.
- 宋词三百首: titles are `词牌·first phrase` (e.g. 水调歌头·明月几时有). The dataset's anthology file
  lacks some famous pieces; 14 are added from its 全宋词 files and marked 补录 in the text (念奴娇·大江东去
  carries a note on the variants of the common version). Two near-duplicates with disputed authorship
  (清平乐·留春不住, 点绛唇·新月娟娟) are kept as in the source.
- 小仓百人一首: eight old character forms are modernised (聲→声, 戀→恋, 晝→昼, 獨→独, 瀧→滝, 濱→浜, 貮→弐,
  圓→円); the poet of no. 28 is corrected to 源宗于朝臣 (the table has 源宗行朝臣).
- 芭蕉: texts follow common modern editions. Variants: 閑さや岩にしみ入蝉の声 (Wikisource's base text of
  おくのほそ道 has しみ込); 春なれや名もなき山の薄霞 (also 朝霞).
- 作曲小手册: every melody (fenced `notes` blocks) is checked by the tests against `mindform.music.parse`.
  茉莉花 follows the Wikipedia score, except that its second half is an octave lower, as in the common
  jianpu (the score's relative-octave entry puts 送给别人家 an octave up).
