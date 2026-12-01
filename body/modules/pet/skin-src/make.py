"""Draw the skin: write skin.json and one PNG strip per animation into ../skin/.

    python3 skin-src/make.py [OUT_DIR]

The same source always gives the same bytes. Files that did not change are left alone; PNG files the manifest no
longer names are removed.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import anims  # noqa: E402
import chibi  # noqa: E402
from pix import png_bytes, strip  # noqa: E402

NAME = "Aki"
SCALE = 4
TOUCH = [14, 8, 28, 25]      # her head when she stands: x, y, width, height
BUBBLE = [28, 7]             # just above the top of her head


def entry(anim):
    out = {"file": anim.file, "frames": len(anim.frames)}
    if anim.durations:
        out["durations"] = anim.durations
    else:
        out["fps"] = anim.fps
    if not anim.loop:
        out["loop"] = False
    if anim.seconds is not None:
        out["seconds"] = anim.seconds
    if anim.doc is not None:
        out["doc"] = anim.doc
    return out


def manifest_text(animations, name=NAME, cell=chibi.CELL, scale=SCALE, touch=TOUCH, bubble=BUBBLE):
    """skin.json, one animation per line."""
    def js(value):
        return json.dumps(value, ensure_ascii=False)

    lines = [
        '{',
        '  "format": 1,',
        f'  "name": {js(name)},',
        f'  "cell": {js(list(cell))},',
        f'  "scale": {scale},',
        f'  "touch": {js(list(touch))},',
        f'  "bubble": {js(list(bubble))},',
    ]
    groups = ["states", "expressions", "reactions"]
    for g, group in enumerate(groups):
        members = [a for a in animations if a.group == group]
        width = max(len(js(a.name)) for a in members) + 1
        lines.append(f'  {js(group)}: {{')
        for i, anim in enumerate(members):
            key = (js(anim.name) + ":").ljust(width)
            comma = "," if i < len(members) - 1 else ""
            lines.append(f'    {key} {js(entry(anim))}{comma}')
        lines.append('  }' + ("," if g < len(groups) - 1 else ""))
    lines.append('}')
    return "\n".join(lines) + "\n"


def check(anim):
    """Every frame keeps one clear pixel all around, so nothing is cut off at the edge of the cell."""
    for i, frame in enumerate(anim.frames):
        box = frame.bounds()
        if box is None:
            raise ValueError(f"{anim.name}: frame {i} is empty")
        if box[0] < 1 or box[1] < 1 or box[2] > frame.w - 2 or box[3] > frame.h - 2:
            raise ValueError(f"{anim.name}: frame {i} touches the edge of the cell: {box}")


def put(path, data):
    """Write a file whole (never half), and only if it changed."""
    try:
        with open(path, "rb") as f:
            if f.read() == data:
                return False
    except FileNotFoundError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return True


def write(out, animations, manifest):
    """Write a skin folder: one PNG strip per animation and skin.json. Returns how many files changed."""
    os.makedirs(out, exist_ok=True)
    names = set()
    changed = 0
    for anim in animations:
        if anim.file in names:
            raise ValueError(f"two animations share the file {anim.file}")
        names.add(anim.file)
        check(anim)
        changed += put(os.path.join(out, anim.file), png_bytes(strip(anim.frames)))
    json.loads(manifest)
    changed += put(os.path.join(out, "skin.json"), manifest.encode("utf-8"))
    for name in sorted(os.listdir(out)):
        if name.endswith(".png") and name not in names:
            os.remove(os.path.join(out, name))
    return changed


def main(argv):
    out = argv[0] if argv else os.path.join(os.path.dirname(HERE), "skin")
    changed = write(out, anims.ALL, manifest_text(anims.ALL))
    print(f"{out}: {len(anims.ALL)} animations, {changed} files written")


if __name__ == "__main__":
    main(sys.argv[1:])
