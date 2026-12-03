"""The slime: the default look of a Mindform, drawn from its shape. `draw(pose)` gives one frame, without effects.

A round jelly with two dot eyes. It has no limbs and no head of its own: the same poses a figure uses (chibi.DEFAULT)
move its body instead. `bob` spreads it at the base, `head` lowers (squash) or raises (stretch) its top and leans it,
`sit` melts it into a lower, wider puddle; the arms become small nubs that grow out of its sides. Its face sits
where a figure's would be relative to `head_at(pose)`, so effects placed on a face (a tear) land on its own.

"Left" and "right" in this file are those of the picture.
"""

import chibi
from palette import BLUSH, MOUTH_IN, OUTLINE, WHITE
from pix import CLEAR, Canvas, rgb, sprite

CELL = chibi.CELL
GROUND = chibi.GROUND        # the row it rests on
SIT = chibi.SIT              # how much lower it is when it melts (asleep)
WORK = "laptop"            # what it does while awake (anims.awake)
GAIT = "scoot"             # how it walks (anims.walk): no legs, it scoots
LIFT = -8                  # its top is lower than a figure's head: the marks around it come down by as much
# Tucked at an edge (anims.peek): all of it right of the middle of its face, from its top to the ground; below the
# top edge, from just above its eyes down; its nubs grip the edge.
PEEK = {"cut": 12, "chin": None, "top": 12, "hands": (5, 22), "sides": (-5, 25)}

# --- colours: a fresh mint ------------------------------------------------------------------------------------------

JELLY_LIGHT = rgb("#c4f5d4")
JELLY = rgb("#8fe3ad")
JELLY_SHADE = rgb("#62c78f")
JELLY_DEEP = rgb("#3fa178")       # the underside, where it touches the ground
HAND = (JELLY, JELLY_SHADE)     # its nubs, gripping an edge (anims.peek)
GLEAM = rgb("#ffffff", 200)       # the highlight: half see-through, so the jelly shows under it
GLEAM_SOFT = rgb("#ffffff", 110)
INK = rgb("#1f3b3a")              # eyes and mouth
SCREEN = rgb("#3a3f5c")
SCREEN_LIGHT = rgb("#5a6188")
LOGO = rgb("#ff8fb9")

LEGEND = {
    ".": CLEAR, "o": OUTLINE, "W": WHITE,
    "J": JELLY, "j": JELLY_SHADE, "h": JELLY_LIGHT,
    "E": INK, "M": MOUTH_IN, "r": BLUSH, "R": rgb("#ff5674"),
    "N": SCREEN_LIGHT, "n": SCREEN, "A": LOGO,
}


def S(text):
    return sprite(text, LEGEND)


# --- the body --------------------------------------------------------------------------------------------------------

CX = 28.0                  # the middle of the cell: the body is the same on both sides
WIDTH = 15.0               # half its width at the base
HEIGHT = 27                # rows from the ground to its top, at rest
ROUND = 2.3                # how square its shoulders are (2: an ellipse; more: squarer)
MELT_WIDTH = 4             # how much wider it is asleep


HANG_WIDTH = 4              # how much narrower it is held up: it stretches down under its own weight
HANG_HEIGHT = 6            # and how much taller


def shape(p):
    """(half width, height, lean) of the body for a pose."""
    dx, dy = p["head"]
    bob = p["bob"]
    width, height = WIDTH + bob, HEIGHT - bob - dy
    if p["lift"]:
        width, height = width - HANG_WIDTH, height + HANG_HEIGHT
    if dy >= 2:
        width += 1                         # pressed down far, it bulges
    if dy <= -2:
        width -= 1                         # stretched up, it thins
    if p["sit"]:
        width, height = width + MELT_WIDTH, height - SIT
    return width, height, dx


def hanging(u):
    """The outline of a slime held up by a pinch of its top, 0 at the bottom .. 1 at the top: the jelly sags into a
    round bottom and narrows up to the little tuft that is held, like a bag held by its neck."""
    belly, neck, pinch = 0.32, 0.86, 0.2
    if u < belly:
        return max(0.0, 1 - ((belly - u) / belly) ** 2) ** 0.5
    if u < neck:
        t = (u - belly) / (neck - belly)
        return 1 - (1 - pinch) * t * t * (3 - 2 * t)
    return pinch * max(0.0, 1 - ((u - neck) / (1 - neck)) ** 2) ** 0.5 + 0.05


def rows(width, height, lean, hang=False):
    """{y: (x0, x1)} of the body, both ends included."""
    out = {}
    for i in range(height):
        y = GROUND - i
        u = (i + 0.5) / height             # 0 at the ground, 1 at the top
        half = width * (hanging(u) if hang else max(0.0, 1 - u ** ROUND) ** 0.5)
        if i == 0:
            half -= 1.2                    # the base curls under
        mid = CX + lean * (u - 1 if hang else u)   # held, it swings from its top; standing, it leans from its base
        x0, x1 = round(mid - half), round(mid + half) - 1
        if x1 >= x0:
            out[y] = (x0, x1)
    return out


def jelly(span, top):
    """The body coloured: light from the upper left, a gleam on its shoulder, the ground's shadow under it."""
    out = Canvas(*CELL)
    for y, (x0, x1) in span.items():
        for x in range(x0, x1 + 1):
            nx = (x + 0.5 - (x0 + x1 + 1) / 2) / max(1.0, (x1 - x0 + 1) / 2)    # -1 left edge .. 1 right edge
            v = (GROUND - y) / max(1, GROUND - top)                                # 0 ground .. 1 top
            light = -0.55 * nx + 0.9 * (v - 0.45)
            colour = JELLY
            if light > 0.42:
                colour = JELLY_LIGHT
            elif light < -0.42 or nx > 0.86:
                colour = JELLY_SHADE
            if y == GROUND or (y == GROUND - 1 and abs(nx) > 0.6):
                colour = JELLY_DEEP
            out.put(x, y, colour)
    return out


def gleam(canvas, span, top):
    """The highlight on the upper left, and the light that comes through the jelly at the lower right."""
    height = GROUND - top + 1
    y = top + max(2, round(height * 0.2))
    if y in span:
        x0, x1 = span[y]
        w = x1 - x0 + 1
        gx = x0 + max(2, round(w * 0.2))
        for x, yy, colour in ((gx, y, GLEAM), (gx + 1, y - 1, GLEAM), (gx + 2, y - 1, GLEAM_SOFT),
                              (gx, y + 1, GLEAM), (gx, y + 3, GLEAM_SOFT)):
            if yy in span and span[yy][0] < x < span[yy][1]:
                canvas.blend(x, yy, colour)
    y = GROUND - 2
    if y in span:
        x0, x1 = span[y]
        for x, yy in ((x1 - 3, y), (x1 - 2, y), (x1 - 1, y - 1)):
            if yy in span and span[yy][0] < x < span[yy][1]:
                canvas.blend(x, yy, GLEAM_SOFT)
    # A small bubble caught inside.
    y = GROUND - round(height * 0.3)
    if y in span:
        x0, x1 = span[y]
        bx = x0 + max(2, round((x1 - x0) * 0.18))
        for x, yy in ((bx, y), (bx + 1, y - 1)):
            if yy in span and span[yy][0] < x < span[yy][1]:
                canvas.blend(x, yy, GLEAM_SOFT)


# --- nubs: what the arms of a pose become ----------------------------------------------------------------------------
# name: (sprite, row from the top of the body), or None: no nub. Drawn for the left side of the picture, its three right
# columns over the edge of the body, in the body's own layer (no line between them); the right side is the mirror
# image. Raised to the chin, a nub goes up beside the face (thinking, a yawn).

NUBS = {
    "down": None,
    "front": None,
    "hold_low": None,
    "hold_high": None,
    "swing": None,
    "up": (S("""
        hh.....
        hJJ....
        .JJJ...
        ..JJJJ.
        ...JJJJ
    """), 6),
    "up2": (S("""
        .hh....
        .hJ....
        .JJJ...
        ..JJJ..
        ..JJJJ.
        ...JJJJ
    """), 3),
    "chin": (S("""
        .hh...
        hJJ...
        JJJ...
        .JJJ..
        ..JJJJ
        ...JJJ
    """), 7),
    "hip": (S("""
        ..JJJ
        JJJJJ
        JJJJJ
        .JJJJ
    """), 12),
    "dangle": (S("""
        ...JJ
        ..JJJ
        .JJJ.
        .JJ..
        .Jj..
    """), 17),
}


def nubs(p, span, top, layer):
    """The nubs of a pose, grown out of the sides into the body's layer."""
    for side in ("arm_l", "arm_r"):
        if p[side] not in NUBS:
            raise KeyError(f"no nub for the arm {p[side]!r}")
        if NUBS[p[side]] is None:
            continue
        art, row = NUBS[p[side]]
        dx, dy = p[side + "_by"]
        y = top + row + dy
        y0 = min(max(y + art.h - 1, top), GROUND)
        x0, x1 = span.get(y0, span[min(span, key=lambda r: abs(r - y0))])
        if side == "arm_l":
            layer.stamp(art, x0 - art.w + 3 + dx, y)
        else:
            layer.stamp(art, x1 - 2 + dx, y, flip=True)


# --- the face --------------------------------------------------------------------------------------------------------
# Placed from head_at(pose), as a figure's is: the right eye at (16..17, 16..18), so a tear at (17, 19) runs from it. The
# middle of the face is at x = 12 (between its columns 11 and 12), the middle of the cell.

EYE_L_AT = (6, 16)
EYE_R_AT = (16, 16)
EYES = {
    "open": S("""
        EW
        EE
        EE
    """),
    "half": S("""
        ..
        EE
        EE
    """),
    "closed": S("""
        ....
        ....
        E..E
        .EE.
    """),
    "happy": S("""
        ....
        .EE.
        E..E
        ....
    """),
    "wide": S("""
        EEE
        EWE
        EEE
        EEE
    """),
    "up": S("""
        WE
        EE
        ..
    """),
    "heart": S("""
        R.R.R
        RRRRR
        .RRR.
        ..R..
    """),
    "tight": (S("""
        E..
        .EE
        E..
    """), S("""
        ..E
        EE.
        ..E
    """)),
    "sad": (S("""
        ..E.
        EE..
        ....
        .EE.
        .EE.
    """), S("""
        .E..
        ..EE
        ....
        .EE.
        .EE.
    """)),
    "angry": (S("""
        E...
        .EE.
        ..E.
        .EE.
        .EE.
    """), S("""
        ...E
        .EE.
        .E..
        .EE.
        .EE.
    """)),
}
# Where a sprite of each size sits, from the place of the eye: wider and taller ones are centred on the dot.
EYE_SHIFT = {(2, 3): (0, 0), (4, 4): (-1, -1), (3, 4): (0, -1), (5, 4): (-1, -1), (3, 3): (0, 0), (4, 5): (-1, -2)}

# name: (sprite, x, y) in the face.
MOUTHS = {
    "smile": (S("""
        E..E
        .EE.
    """), 10, 20),
    "grin": (S("""
        E....E
        .EEEE.
    """), 9, 20),
    "open": (S("""
        EEEEEE
        EMMMME
        .EMME.
    """), 9, 20),
    "say": (S("""
        EEE
        EME
    """), 10, 20),
    "oh": (S("""
        .EE.
        E..E
        .EE.
    """), 10, 20),
    "wide": (S("""
        .EE.
        EMME
        EMME
        .EE.
    """), 10, 19),
    "frown": (S("""
        .EE.
        E..E
    """), 10, 21),
    "pout": (S("""
        .E.
        E.E
    """), 10, 21),
    "wavy": (S("""
        E.E.
        .E.E
    """), 10, 21),
    "dot": (S("""
        EE
    """), 11, 21),
}

# strength: (sprite, x on the left cheek, x on the right cheek, y)
BLUSHES = {
    1: (S("""
        rr
    """), 2, 20, 19),
    2: (S("""
        rrr
        rrr
    """), 1, 20, 19),
}

# --- what it holds while awake ---------------------------------------------------------------------------------------
# The laptop stands on the ground in front of it, its lid to us; two small nubs rest on its edge and tap.

LAPTOP = S("""
    .nnnnnnnnnn.
    nNNNNANANNNn
    nNNNAAAAANNn
    nNNNNAAANNNn
    nNNNNNANNNNn
    nnnnnnnnnnnn
""")
PAW = S("""
    hJ
    Jj
""")
LAPTOP_AT = (22, 48)

# --- a frame ---------------------------------------------------------------------------------------------------------

DEFAULT = dict(chibi.DEFAULT, prop=None)


def layer():
    return Canvas(*CELL)


def pose_of(pose):
    p = dict(DEFAULT, **(pose or {}))
    unknown = set(p) - set(DEFAULT)
    if unknown:
        raise KeyError(f"unknown pose keys: {sorted(unknown)}")
    if p["broom"] is not None:
        raise ValueError("the slime does not sweep: its work is the laptop")
    return p


def head_at(pose=None):
    """The corner its face is placed from, as a figure's head: effects that belong to the face are placed from it."""
    p = pose_of(pose)
    _, height, lean = shape(p)
    # Where the body is at the height of the face: leaning from its base, or held up and swinging from its top.
    by = -0.5 * lean if p["lift"] else 0.6 * lean
    return 16 + round(by) + p["shift"], GROUND - round(height * 0.48) - EYE_R_AT[1] - p["lift"]


def broom_hand_x(foot_x, y=40):
    """Part of what anims.py asks of a character; only a sweeper uses it, and the slime does not sweep."""
    return foot_x


def draw(pose=None):
    p = pose_of(pose)
    width, height, lean = shape(p)
    top = GROUND - height + 1
    span = rows(width, height, lean, hang=bool(p["lift"]))

    body = jelly(span, top)
    gleam(body, span, top)
    nubs(p, span, top, body)
    frame = layer().stamp(body.outline(OUTLINE))

    hx, hy = head_at(dict(p, lift=0, shift=0))
    face = layer()
    ex, ey = hx + p["face"][0], hy + p["face"][1]
    if p["blush"]:
        art, xl, xr, y = BLUSHES[p["blush"]]
        face.stamp(art, ex + xl, ey + y)
        face.stamp(art, ex + xr, ey + y)
    eyes = p["eyes"] if isinstance(p["eyes"], tuple) else (p["eyes"], p["eyes"])
    for name, at, side in ((eyes[0], EYE_L_AT, 0), (eyes[1], EYE_R_AT, 1)):
        art = EYES[name]
        if isinstance(art, tuple):
            art = art[side]
        sx, sy = EYE_SHIFT[(art.w, art.h)]
        face.stamp(art, ex + at[0] + sx, ey + at[1] + sy)
    art, x, y = MOUTHS[p["mouth"]]
    face.stamp(art, ex + x, ey + y)
    frame.stamp(face)

    if p["prop"] is not None:
        kind, _ = p["prop"]
        if kind != "laptop":
            raise ValueError(f"the slime holds a laptop, not a {kind}")
        frame.stamp(layer().stamp(LAPTOP, *LAPTOP_AT).outline(OUTLINE))
        frame.stamp(paws(p["arm_l_by"][1], p["arm_r_by"][1]).outline(OUTLINE))
    return chibi.placed(frame, p)


def paws(dl, dr):
    """The two nubs on the keys; each one lifts by a pixel when its arm does."""
    out = layer()
    out.stamp(PAW, LAPTOP_AT[0] + 1, LAPTOP_AT[1] - 1 + dl)
    out.stamp(PAW, LAPTOP_AT[0] + LAPTOP.w - 1 - PAW.w, LAPTOP_AT[1] - 1 + dr, flip=True)
    return out
