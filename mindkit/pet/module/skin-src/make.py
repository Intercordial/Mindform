"""Draw a skin: write skin.json and one PNG strip per animation into a folder.

    python3 skin-src/make.py [--character slime|aki] [OUT_DIR]

The character is the slime (slime.py), the default skin, unless named. OUT_DIR is, unless given, the look a body is
born with: look/ of the repository's body template, when this is mindkit/pet/module/skin-src/ in the repository;
look/ of the body, when this is modules/pet/skin-src/ in a body. Aki's skin
(chibi.py) is drawn only when asked for: `make.py --character slime OUT_DIR`. The same source always gives the same bytes.
Files that did not change are left alone; PNG files the manifest no longer names are removed.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True

import anims  # noqa: E402
import chibi  # noqa: E402
import slime  # noqa: E402
from pix import png_bytes, strip  # noqa: E402

SCALE = 4
# The characters make.py draws: the module that draws it, the name of its skin, where stroking counts as petting
# (x, y, width, height: the head, or the top of the slime), the point the speech bubble points at, and the point a face
# pins the line that says where it is to while it is not there (above its empty chair).
CHARACTERS = {
    "slime": {"module": slime, "name": "Slime", "touch": [13, 26, 30, 16], "bubble": [28, 25], "note": list(anims.CHAIR_NOTE)},
    "aki": {"module": aki, "name": "Aki", "touch": [14, 8, 28, 25], "bubble": [28, 7], "note": list(anims.CHAIR_NOTE)},
}
DEFAULT = "slime"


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


def manifest_text(animations, name, cell=chibi.CELL, scale=SCALE, touch=None, bubble=None, note=None):
    """skin.json, one animation per line."""
    def js(value):
        return json.dumps(value, ensure_ascii=False)

    lines = [
        '{',
        '  "format": 1,',
        f'  "name": {js(name)},',
        f'  "cell": {js(list(cell))},',
        f'  "scale": {scale},',
    ]
    if touch is not None:
        lines.append(f'  "touch": {js(list(touch))},')
    if bubble is not None:
        lines.append(f'  "bubble": {js(list(bubble))},')
    if note is not None:
        lines.append(f'  "note": {js(list(note))},')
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


def skin(character=DEFAULT):
    """The animations and skin.json of a character of CHARACTERS."""
    c = CHARACTERS[character]
    animations = anims.build(c["module"])
    return animations, manifest_text(animations, c["name"], c["module"].CELL, SCALE, c["touch"], c["bubble"], c.get("note"))


def default_out():
    """Where make.py draws without OUT_DIR: the look of the body template, or of the body it is in."""
    module = os.path.dirname(HERE)
    kit = os.path.dirname(os.path.dirname(module))
    if os.path.basename(kit) == "mindkit":  # mindkit/pet/module/skin-src/ of the repository
        return os.path.join(os.path.dirname(kit), "body", "look")
    body = os.path.dirname(os.path.dirname(module))  # modules/pet/skin-src/ of a body
    if os.path.exists(os.path.join(body, "mindform.toml")):
        return os.path.join(body, "look")
    raise SystemExit(f"make.py: not in the repository nor in a body: name OUT_DIR\n{__doc__}")


def main(argv):
    character, rest = DEFAULT, list(argv)
    if rest[:1] == ["--character"]:
        if len(rest) < 2 or rest[1] not in CHARACTERS:
            raise SystemExit(f"make.py: --character is one of {', '.join(CHARACTERS)}\n{__doc__}")
        character, rest = rest[1], rest[2:]
    if len(rest) > 1 or (rest and rest[0].startswith("-")):
        raise SystemExit(__doc__)
    out = rest[0] if rest else default_out()
    animations, manifest = skin(character)
    changed = write(out, animations, manifest)
    print(f"{out}: {character}, {len(animations)} animations, {changed} files written")


if __name__ == "__main__":
    main(sys.argv[1:])
