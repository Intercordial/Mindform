# skin-src

The source of the pet's skin: Aki as a chibi in pixel art, drawn by code. `../skin/` is its output and is never edited
by hand.

```
python3 skin-src/make.py                 # draw ../skin/: skin.json and one PNG strip per animation
python3 skin-src/sheet.py /tmp/sheet.png # every frame enlarged and labelled, to look at
```

Python 3, standard library only. The same source always gives the same bytes; `make.py` leaves files that did not
change alone and removes PNG files the manifest no longer names. `sheet.py` takes `--scale 6`, `--bg f4f4f4` and
`--only states,happy,…` (groups or names of animations).

## How it is organised

| File | Content |
|---|---|
| `palette.py` | The colours, and the character that stands for each in a sprite. |
| `chibi.py` | Her parts as sprites written in text (head, eyes, mouths, blush, body, legs, arms, bow, clip, broom), and `draw(pose)`, which makes one frame from them. |
| `effects.py` | The marks around her (hearts, sparkles, Z, `!`, `?`, drops, dust) and treatments of a whole frame (`ghost` for offline, `glow` and `dither` for birth). |
| `anims.py` | Every animation: a list of poses with effects, and its timing, `seconds` and `doc`. `ALL` is what gets written. |
| `make.py` | Writes the files. The name of the skin, `scale`, `touch` and `bubble` are at its top. |
| `sheet.py` | The contact sheet. |
| `pix.py` | The canvas, text to sprite, and the PNG encoder (`zlib` and `struct`). |

A frame is never drawn by hand. A **pose** is a dictionary (`chibi.DEFAULT` lists the keys): how far the body has sunk
with the breath, where the head is, which eyes, mouth, blush and arms, whether she sits, whether she holds the broom.
`draw` stamps the parts into layers from back to front: legs, body, broom, arms, head, then arms that are in front of
the head. Each layer gets its own dark outline. Eyes, mouth and blush land only on bare face, which is how the long
lock hides most of her right eye in every expression without a second set of sprites.

"Left" and "right" in the source are those of the picture.

## Changing it

- **A colour**: `palette.py`.
- **How she looks**: the sprite in `chibi.py`. Every row of a sprite must have the same length; a wrong character or a
  short row is an error at once.
- **A new face**: add an entry to `EYES` or `MOUTHS` and name it in a pose.
- **A new arm**: add an entry to `ARMS`, drawn for the arm on the left of the picture with the shoulder at
  (22..23, 33); the other side is mirrored.
- **A new expression**: a function in `anims.py` that returns an `Anim("expressions", name, frames, …, seconds=…,
  doc="…")`, added to `ALL`. The `doc` is what the Mindform reads to choose it.
- **A variant of a reaction for one state**: name it `petted@dreaming`; the file becomes `petted-dreaming.png`.

What must stay as it is, because faces rely on it: the soles on row 53 (`chibi.GROUND`), the head of the standing poses
in the `touch` rectangle, and at least one clear pixel around everything.

Look at the result after a change: the sheet on a grey, a light (`--bg f4f4f4`) and a dark (`--bg 1c1c22`)
background.
