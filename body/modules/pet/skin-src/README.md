# skin-src

The source of the pet's skin: Aki as a chibi in pixel art, drawn by code. `../skin/` is its output and is never edited
by hand. The same source draws a skin for any other Mindform from a description of how it looks: see
[A skin for another Mindform](#a-skin-for-another-mindform).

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
| `anims.py` | Every animation: a list of poses with effects, and its timing, `seconds` and `doc`. `build(c)` gives them for a character (`aki`, or a `Figure`); `ALL` is Aki's, what make.py writes. |
| `make.py` | Writes the files. The name of the skin, `scale`, `touch` and `bubble` are at its top. |
| `sheet.py` | The contact sheet. |
| `pix.py` | The canvas, text to sprite, and the PNG encoder (`zlib` and `struct`). |
| `figure.py` | A character drawn from a spec, on Aki's skeleton: hair, face, outfit, accessories, the book or laptop it holds. |
| `spec.py` | The spec: its keys and defaults (`normalize`), colour names, and the words read by `describe`. |
| `picture.py` | A PNG reader, and the colours of hair, eyes, skin and clothes guessed from a picture. |
| `generate.py` | The command that draws another Mindform's skin. |
| `examples/` | Three specs. |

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

## A skin for another Mindform

```
python3 skin-src/generate.py --spec spec.json --out SKIN_DIR [--preview preview.png]
python3 skin-src/generate.py --description "蓝色短发, maid outfit, メガネ" --print-spec
python3 skin-src/generate.py --image ref.png --description "..." --name Mio --out SKIN_DIR --preview preview.png
```

- `--spec`: JSON or TOML (`-` for JSON on stdin). The keys, their values and defaults are at the top of `spec.py`:
  hair (colour, `short`/`bob`/`long`, `straight`/`ponytail`/`twintails`/`bun`, fringe `blunt`/`swept`/`parted`/
  `covered`/`spiky` and the `side` a covered eye is on), eye colour, skin (`fair`…`dark` or a colour), outfit (`maid`,
  `dress`, `sailor`, `hoodie`, `coat`, `shirt`; main and secondary colour; skirt, shorts or pants; stockings or socks;
  a bow, tie or scarf at the neck), accessories (`glasses`, `cat_ears`, `ribbon`, `flower`, `clip`, `beret`, `beanie`,
  `headband`, `headphones`, `ahoge`, `halo`, `horns`, `tie` for a ponytail), an accent colour, the proportion
  (`short`, `chibi`, `tall`: the length of the legs) and the `work` it holds while awake (`broom`, `book`, `laptop`).
  A colour is `#rrggbb` or a name (`blue`, `light pink`, `navy`…). An unknown key or value is an error, with the
  reason.
- `--description`: English, Chinese or Japanese words read into a spec ("orange hair", "蓝色短发", "金髪ツインテール",
  "メガネ", "a dark coat with a red scarf"). A colour goes to the nearest thing in its clause that can have one.
  `--print-spec` prints the whole spec it ends with, to be corrected and given back with `--spec`.
- `--image`: a PNG (no other format). Only colours are taken from it: hair from the top of the figure, clothes from
  the bottom, skin and eyes from the middle; a plain background and a figure seen from the front work best.
- Where they differ, `--spec` wins over `--description`, which wins over `--image`.
- `--out` writes the folder the pet module reads (cell, scale, every state, expression and reaction Aki's skin has,
  with the same names, frames and `doc`) and `spec.json`, the whole spec, to draw it again with one thing changed.
  PNG files in the folder that the skin does not name are removed.
- `--preview`: one frame of every animation in a grid, for the owner to say yes or no to.
- Exit status 0, or 2 with the reason on stderr when the spec, the words or the picture cannot be used. The same
  spec always gives the same bytes.

A figure is Aki's skeleton with other parts: the head, eyes, mouths, arms and every pose and effect in `anims.py` are
shared, so a figure moves as she does. Hair is a mask (`CAP`, `FRINGES`, `SIDES`, the back pieces) shaded by rules;
a new fringe or outfit is one more entry in `figure.py` and one more value in `spec.py`.
