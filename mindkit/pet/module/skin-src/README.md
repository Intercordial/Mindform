# skin-src

The source of the pet's skins, pixel art drawn by code. The **slime** (`slime.py`), a round mint jelly with two
dot eyes, is the default skin every new body is born with. The look a body is born with, `body/look/` of the
repository, is the output for the slime and is never edited by hand. The same source draws a skin for any other
Mindform from a description of how it looks, as a chibi figure on a shared skeleton (`chibi.py`): see
[A skin for another Mindform](#a-skin-for-another-mindform).

```
python3 skin-src/make.py                  # draw the slime into body/look/ (in a body: into its look/)
python3 skin-src/make.py OUT_DIR          # draw the slime into OUT_DIR
python3 skin-src/sheet.py /tmp/sheet.png  # every frame enlarged and labelled, to look at
```

Python 3, standard library only. The same source always gives the same bytes; `make.py` leaves files that did not
change alone and removes PNG files the manifest no longer names. `sheet.py` takes `--character slime`, `--scale 6`,
`--bg f4f4f4` and `--only states,happy,…` (groups or names of animations).

A body's `look/` is its own once it is born: `mindform upgrade` does not carry a new default skin into
it, so a Mindform that looks like anything else keeps its look. `make.py` draws the slime; a Mindform with a look
of its own redraws itself with `generate.py` from its `spec.json`.

## How it is organised

| File | Content |
|---|---|
| `palette.py` | The colours, and the character that stands for each in a sprite. |
| `slime.py` | The slime: its body drawn from its shape (squashed, stretched, leaning or melted by the pose), its gleam, the nubs its arms become, its faces and the laptop it types on, and `draw(pose)`. |
| `chibi.py` | The skeleton the figures share: the cell, the ground, the pose (`DEFAULT`), and the parts that are the same for every figure as sprites written in text (eyes, mouths, blush, arms, broom), with the helpers that place them (`head_at`, `legs`, `broom`, `placed`). |
| `effects.py` | The marks around a character (hearts, sparkles, Z, `!`, `?`, drops, dust) and treatments of a whole frame (`ghost` for offline, `glow` and `dither` for birth). |
| `anims.py` | Every animation: a list of poses with effects, and its timing, `seconds` and `doc`. `build(c)` gives them for a character (`slime`, or a `Figure`). Also the empty chair (`chair`, `left_by`): the state `away`, what a face draws where the Mindform is not, with what it works with left by the chair (the broom leaning on it, the book or the laptop on the seat); and `arrive` and `leave`, its coming and going in sparkles, which fade the chair out and in. And what a face plays as it is moved: `lifted` (picked up by the collar and dragged: it hangs off the ground over its shadow, limp, swinging a little, its feet kicking), `land` (put down: it squashes and stands up again, once) and `walk` (walking to the right on the spot; a face mirrors it to walk left: a step with each foot, the head turned that way; the slime scoots; a face plays it faster than drawn when it walks faster). And tucked in at an edge of the screen: `peek` (the head cut along the left edge, which is the first column drawn, the face turned out of it, two hands gripping the edge, blinking and leaning a little), `peek_top` (the lower half of the head below the top edge, a hand on each side) and `pop`, `pop_top` (jumping out from there to standing as in `idle`: a face plays them backwards to tuck in). Where the cut runs and where the hands go is `PEEK` (a character may have its own: the slime's is all of it right of its face, from its top to the ground), the hand is `HAND`, coloured with the character's `HAND` (skin, or the slime's jelly). |
| `make.py` | Writes the files. The characters it draws, with the name of each skin, `touch`, `bubble` and `note` (above the chair: where a face pins "在 … 那边"), are at its top (`CHARACTERS`). |
| `sheet.py` | The contact sheet. |
| `pix.py` | The canvas, text to sprite, and the PNG encoder (`zlib` and `struct`). |
| `figure.py` | A character drawn from a spec, on the skeleton of `chibi.py`: hair, face, outfit, accessories, the book or laptop it holds. |
| `spec.py` | The spec: its keys and defaults (`normalize`), colour names, and the words read by `describe`. |
| `picture.py` | A PNG reader, and the colours of hair, eyes, skin and clothes guessed from a picture. |
| `generate.py` | The command that draws another Mindform's skin. |
| `examples/` | Three specs. |

A frame is never drawn by hand. A **pose** is a dictionary (`chibi.DEFAULT` lists the keys): how far the body has sunk
with the breath, where the head is, which eyes, mouth, blush and arms, whether it sits, whether it holds the broom,
where each foot is (`legs`: a step, a kick), how far the face is turned in the head (`face`), and how far the whole
figure is held up off the ground (`lift`) or moved to a side (`shift`).
A figure's `draw` stamps the parts into layers from back to front: back hair, legs, body, broom, arms, what it holds,
head, then arms that are in front of the head. Each layer gets its own dark outline. Eyes, mouth and blush land only
on bare face, which is how a fringe that covers one eye hides it in every expression without a second set of sprites.

The slime is drawn from the same poses, with no sprite for its body: `slime.draw` computes the jelly row by row from
its half width and height, and the pose changes them. `bob` spreads its base, `head` lowers (squash) or raises
(stretch) its top and leans it, `sit` melts it into a lower, wider puddle (asleep), `lift` hangs it up by a pinch of
its top (`hanging`: it sags into a round bottom and swings from where it is held); the arms of a pose become nubs
that grow out of its sides (`NUBS`), and its eyes and mouths are its own (`EYES`, `MOUTHS`), placed from
`head_at(pose)` as a figure's are, so a tear placed on a face runs from its eye. Its marks come lower than a
figure's (`LIFT`), since its top is lower than a head. While awake it types on a laptop.

"Left" and "right" in the source are those of the picture.

## Changing it

- **A colour**: `palette.py`; the slime's own are at the top of `slime.py`.
- **How the slime looks**: `WIDTH`, `HEIGHT` and `ROUND` (its shape), `jelly` and `gleam` (its light), `NUBS`,
  `EYES`, `MOUTHS` in `slime.py`.
- **How a figure looks**: its parts in `figure.py`, the shared ones in `chibi.py`. Every row of a sprite must have the
  same length; a wrong character or a short row is an error at once.
- **A new face**: add an entry to `EYES` or `MOUTHS` and name it in a pose.
- **A new arm**: add an entry to `ARMS`, drawn for the arm on the left of the picture with the shoulder at
  (22..23, 33); the other side is mirrored.
- **A new expression**: a function in `anims.py` that returns an `Anim("expressions", name, frames, …, seconds=…,
  doc="…")`, added to `MAKERS`; every character then needs what its poses ask for (a slime nub for a new arm). The `doc` is what the Mindform reads to choose it.
- **A variant of a reaction for one state**: name it `petted@dreaming`; the file becomes `petted-dreaming.png`.

What must stay as it is, because faces rely on it: the soles (the slime's base) on row 53 (`chibi.GROUND`) in every
pose but `lifted`, `pop` and `pop_top`, where they are above it (`anims.HANG`, less when a tall hat leaves less
room), the head (the slime's top) of the standing poses in the `touch` rectangle, the edge of `peek` in column 1 and
of `peek_top` in row 1, the last frame of `land`, `pop` and `pop_top` the first of `idle`, and at least one clear
pixel around everything.

Look at the result after a change: the sheet on a grey, a light (`--bg f4f4f4`) and a dark (`--bg 1c1c22`)
background.

## A skin for another Mindform

```
python3 skin-src/generate.py --spec spec.json --out SKIN_DIR [--preview preview.png]
python3 skin-src/generate.py --description "银色短发, sailor outfit, メガネ" --print-spec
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
- `--out` writes the folder the pet module reads (cell, scale, every state, expression and reaction the default has,
  with the same names, frames and `doc`) and `spec.json`, the whole spec, to draw it again with one thing changed.
  PNG files in the folder that the skin does not name are removed.
- `--preview`: one frame of every animation in a grid, for the owner to say yes or no to.
- Exit status 0, or 2 with the reason on stderr when the spec, the words or the picture cannot be used. The same
  spec always gives the same bytes.

A figure is the skeleton of `chibi.py` with parts of its own: the eyes, mouths, arms, the broom and every pose and
effect in `anims.py` are shared, so every figure moves the same way. Hair is a mask (`CAP`, `FRINGES`, `SIDES`, the back pieces) shaded by rules;
a new fringe or outfit is one more entry in `figure.py` and one more value in `spec.py`.
