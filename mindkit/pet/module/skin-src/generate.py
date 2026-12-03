"""Draw a skin for a new Mindform from a description of how it looks.

    python3 generate.py --spec spec.json --out SKIN_DIR [--preview preview.png]
    python3 generate.py --description "银色短发, sailor outfit, メガネ" --print-spec
    python3 generate.py --image reference.png --description "..." --out SKIN_DIR --preview preview.png

--spec          a spec, JSON or TOML (spec.py says what it holds); `-` reads JSON from stdin
--description   words in English, Chinese or Japanese, read into a spec
--image         a PNG: the colours of hair, eyes, skin and clothes are taken from it
--name          the name of the skin (the Mindform's name)
--print-spec    print the whole spec that was used, as JSON, to stdout
--out           the skin folder to write: skin.json and one PNG per animation, as the pet module reads it, and
                spec.json, the whole spec it was drawn from (to change one thing and draw it again); PNG files
                there that the skin does not name are removed
--preview       a PNG with one frame of every animation, labelled, for the owner to look at

Where they say different things, --spec wins over --description, and --description over --image; what none of them
says has a default. The same spec always gives the same bytes. Exit status 2: the spec, the words or the picture
could not be used (the reason is on stderr).
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import anims  # noqa: E402
import make  # noqa: E402
import picture  # noqa: E402
import spec as specs  # noqa: E402
from figure import Figure  # noqa: E402
from pix import Canvas, rgb, scaled, write_png  # noqa: E402
from sheet import text  # noqa: E402

# The frame of each animation the preview shows: the one that says most of it.
KEY_FRAME = {"idle": 0, "awake": 1, "birth": -1, "offline": 3, "happy": 2, "shy": 1, "sad": 2, "angry": 0,
             "surprised": 3, "thinking": 2, "love": 1, "sleepy": 2, "proud": 0, "wave": 1}


def load(path):
    if path == "-":
        return json.load(sys.stdin)
    with open(path, "rb") as f:
        data = f.read()
    if path.endswith(".toml"):
        import tomllib
        return tomllib.loads(data.decode("utf-8"))
    return json.loads(data.decode("utf-8"))


def look_from(args):
    """The whole spec from the arguments, and notes on how it was read."""
    partial, notes = {}, []
    if args.image:
        found = picture.palette(picture.read_png(args.image))
        notes.append(f"colours from {args.image}: {json.dumps(found, ensure_ascii=False)}")
        partial = specs.merge(partial, found)
    if args.description:
        words, more = specs.describe(args.description)
        notes += more
        partial = specs.merge(partial, words)
    if args.spec:
        partial = specs.merge(partial, load(args.spec))
    if args.name:
        partial["name"] = args.name
    return specs.normalize(partial), notes


def skin_of(look):
    """The animations and skin.json for a whole spec."""
    figure = Figure(look)
    animations = anims.build(figure)
    for anim in animations:
        make.check(anim)
    hx, hy = figure.head_at()
    box = animations[0].frames[0].bounds()
    touch = [hx - 1, hy - 1, 28, 25]
    bubble = [figure.CELL[0] // 2, max(1, box[1] - 1)]
    manifest = make.manifest_text(animations, name=look["name"], cell=figure.CELL, scale=look["scale"],
                                  touch=touch, bubble=bubble, note=list(anims.CHAIR_NOTE))
    return animations, manifest


def preview(animations, scale=4, columns=6, bg="#c9c9d3"):
    """One frame of each animation in a grid, with its name."""
    cw, ch = animations[0].frames[0].w * scale, animations[0].frames[0].h * scale
    label, gap = 16, 6
    rows = (len(animations) + columns - 1) // columns
    back = rgb(bg)
    ink, edge = rgb("#26232f"), tuple(c - 18 for c in back[:3]) + (255,)
    sheet = Canvas(columns * (cw + gap) + gap, rows * (ch + label + gap) + gap, back)
    for i, anim in enumerate(animations):
        x = gap + (i % columns) * (cw + gap)
        y = gap + (i // columns) * (ch + label + gap)
        text(sheet, x + 2, y + 3, anim.name, ink)
        frame = anim.frames[KEY_FRAME.get(anim.name, min(2, len(anim.frames) - 1))]
        sheet.rect(x, y + label, cw, ch, edge)
        sheet.rect(x + 1, y + label + 1, cw - 2, ch - 2, back)
        sheet.stamp(scaled(frame, scale), x, y + label)
    return sheet


def main(argv):
    parser = argparse.ArgumentParser(description="Draw a pet skin from a spec, words or a picture.")
    parser.add_argument("--spec")
    parser.add_argument("--description")
    parser.add_argument("--image")
    parser.add_argument("--name")
    parser.add_argument("--print-spec", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--preview")
    args = parser.parse_args(argv)
    if not (args.out or args.preview or args.print_spec):
        parser.error("nothing to do: give --out, --preview or --print-spec")
    try:
        look, notes = look_from(args)
    except (OSError, ValueError) as exc:     # SpecError, PictureError and JSON errors are ValueErrors
        print(f"generate: {exc}", file=sys.stderr)
        return 2
    for note in notes:
        print(f"generate: {note}", file=sys.stderr)
    if args.print_spec:
        print(json.dumps(look, ensure_ascii=False, indent=2))
    if args.out or args.preview:
        animations, manifest = skin_of(look)
        if args.out:
            changed = make.write(args.out, animations, manifest)
            changed += make.put(os.path.join(args.out, "spec.json"),
                                (json.dumps(look, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            print(f"generate: {args.out}: {len(animations)} animations, {changed} files written", file=sys.stderr)
        if args.preview:
            write_png(args.preview, preview(animations))
            print(f"generate: {args.preview}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
