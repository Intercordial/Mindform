"""A contact sheet: every frame of every animation, enlarged and labelled, to look at the skin as a whole.

    python3 skin-src/sheet.py OUT.png [--character slime|aki] [--scale 6] [--bg 808080] [--only states,happy,...]

It draws from the source, not from the files of a skin folder, and needs only the standard library.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import anims  # noqa: E402
import make  # noqa: E402
from pix import Canvas, rgb, scaled, write_png  # noqa: E402

# A 3x5 font: capitals, digits and a few marks. Each glyph is five rows of three, '#' is ink.
FONT = {
    "A": ".#.#.#####.##.#", "B": "##.#.###.#.###.", "C": ".###..#..#...##", "D": "##.#.##.##.###.",
    "E": "####..##.#..###", "F": "####..##.#..#..", "G": ".###..#.##.#.##", "H": "#.##.#####.##.#",
    "I": "###.#..#..#.###", "J": "..#..#..##.#.#.", "K": "#.##.###.#.##.#", "L": "#..#..#..#..###",
    "M": "#.#####.##.##.#", "N": "##.#.##.##.##.#", "O": ".#.#.##.##.#.#.", "P": "##.#.###.#..#..",
    "Q": ".#.#.##.#.#..##", "R": "##.#.###.#.##.#", "S": ".###...#...###.", "T": "###.#..#..#..#.",
    "U": "#.##.##.##.####", "V": "#.##.##.##.#.#.", "W": "#.##.##.#####.#", "X": "#.##.#.#.#.##.#",
    "Y": "#.##.#.#..#..#.", "Z": "###..#.#.#..###",
    "0": "####.##.##.####", "1": ".#.##..#..#.###", "2": "##...#.#.#..###", "3": "##...#.#...###.",
    "4": "#.##.####..#..#", "5": "####..##...###.", "6": ".###..####.####", "7": "###..#.#..#..#.",
    "8": "####.#####.####", "9": "####.####..###.",
    " ": "...............", "-": "......###......", ".": "............#..", ":": "....#.....#....",
    "@": ".###.#####...##", "/": "..#..#.#..#.#..", ",": ".........#.#...", "=": "...###...###...",
    "(": ".#.#..#..#...#.", ")": ".#...#..#..#.#.", "+": "....#.###.#....", "_": "............###",
}


def text(canvas, x, y, words, colour, size=2):
    """Write words with the top-left corner at (x, y); `size` is the width of one dot of the font."""
    for ch in words.upper():
        glyph = FONT.get(ch, FONT["-"])
        for i, bit in enumerate(glyph):
            if bit == "#":
                canvas.rect(x + (i % 3) * size, y + (i // 3) * size, size, size, colour)
        x += 4 * size
    return x


def timing(anim):
    if anim.durations:
        return "MS " + ",".join(str(d) for d in anim.durations)
    return f"{anim.fps} FPS"


def contact_sheet(animations, scale=6, bg="#808080"):
    cw, ch = animations[0].frames[0].w * scale, animations[0].frames[0].h * scale
    label = 20
    gap = 4
    most = max(len(a.frames) for a in animations)
    back = rgb(bg)
    dark = sum(back[:3]) < 380
    ink = rgb("#ffffff") if dark else rgb("#202020")
    edge = tuple(min(255, c + 22) for c in back[:3]) + (255,) if dark else tuple(c - 22 for c in back[:3]) + (255,)
    sheet = Canvas(most * (cw + gap) + gap, len(animations) * (ch + label + gap) + gap, back)
    for row, anim in enumerate(animations):
        top = gap + row * (ch + label + gap)
        words = f"{anim.group[:-1]}: {anim.name}  {len(anim.frames)} frames  {timing(anim)}"
        text(sheet, gap + 2, top + 4, words, ink)
        for i, frame in enumerate(anim.frames):
            x, y = gap + i * (cw + gap), top + label
            sheet.rect(x, y, cw, ch, edge)                    # the cell, a shade off the background
            sheet.rect(x + 1, y + 1, cw - 2, ch - 2, back)
            sheet.stamp(scaled(frame, scale), x, y)
    return sheet


def main(argv):
    if not argv or argv[0].startswith("-"):
        raise SystemExit(__doc__)
    out, scale, bg, only, character = argv[0], 6, "#808080", None, make.DEFAULT
    rest = argv[1:]
    while rest:
        flag, value, rest = rest[0], rest[1], rest[2:]
        if flag == "--scale":
            scale = int(value)
        elif flag == "--bg":
            bg = value
        elif flag == "--only":
            only = set(value.split(","))
        elif flag == "--character" and value in make.CHARACTERS:
            character = value
        else:
            raise SystemExit(__doc__)
    animations = anims.build(make.CHARACTERS[character]["module"])
    chosen = [a for a in animations if only is None or a.group in only or a.name in only]
    write_png(out, contact_sheet(chosen, scale, bg))
    print(out)


if __name__ == "__main__":
    main(sys.argv[1:])
