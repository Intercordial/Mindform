# Library

The library is an environment module (`library`) that gives a mind books to
read: public-domain poetry (Tang and Song poetry, the Book of Songs, the Ogura
Hyakunin Isshu, Bashō's haiku) and a few short handbooks written for the house
(among them the composition handbook that documents the `xirang.play` notation).
It has no perception streams; it contributes stable instructions, a bookmark in
`observe`, and three actions:

```
library.list(shelf, page)     -- shelves with counts ('' ), or one shelf's works, paged
library.search(query, limit)  -- works whose title, author or text contains the query
library.read(id, part)        -- one part of a work, with a "part n/m" header
```

## Corpus

The corpus lives in `library/` (how it is built: `library/README.md`).
`catalog.json` is a JSON array of works
`{id, title, author, era, shelf, lang, source, license, path, parts}`; each work
is a UTF-8 markdown file: a title line, then the text. A long work is divided
into parts by `## ` headings; text before the first heading belongs to part 1.

- **[L-1]** Catalog integrity: ids are unique; every entry names its source and
  licence and points to a non-empty file inside the library; `parts` equals the
  number of `## ` sections of the file (1 without headings) and no part is longer
  than about 2500 characters; the catalog is sorted by shelf, then id. Works
  written for the library say so (source `original`, licence `CC0`).
- **[L-7]** Every melody example in the library (a fenced block tagged `notes`
  with its `bpm=`) is accepted by the `xirang.play` notation
  (`mindform.music.parse`) at that tempo, i.e. it stays within the notation's
  limits on tokens, duration, tempo and pitch.

## Module

- **[L-2]** `instructions` describes the library and its shelves and is
  deterministic: byte-identical across wakes and module instances for the same
  corpus, whatever the bookmark or the time.
- **[L-3]** Every action result is at most 4000 characters (the texts are
  outside content): long shelves are paged and an over-long part is truncated
  with a visible marker.
- **[L-4]** `read` moves the mind's bookmark to the work and part it returned.
  The bookmark is stored in the mind's state directory, survives a restart, is
  not shared with other minds, and `observe` shows it (`Last read: 《title》
  (author), part n/m.`); before the first read `observe` contributes nothing.
- **[L-5]** Bad input (an unknown or empty id, a part or page out of range, an
  unknown shelf, an empty query, a malformed argument, a missing catalog) yields
  an error result with a hint, never an exception into the harness. An id that
  is really a title is answered with the matching ids.
- **[L-6]** `search` ignores case and whitespace and matches titles, authors and
  text; title matches come first, then author matches, then text matches, each
  in catalog order, and a text match shows the matching line. At most `limit`
  (1–30) results are listed, with the total count.
