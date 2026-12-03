"""The chibi skeleton every figure (figure.py) is built on: the cell, the ground, the pose and the parts that are the
same for every figure, as small sprites written as text (the characters are in palette.py): eyes, mouths, blush,
arms, the broom. A figure brings its own head, hair, body, outfit and legs, and recolours these parts to its look
(skin, eyes, sleeves). The slime (slime.py) uses the same cell, ground and poses.

A frame is made by stamping parts into layers, back to front; each layer gets its own dark outline, so a part in front
keeps a clean edge against the one behind it. "Left" and "right" in this file are the left and right of the picture.
"""

from palette import LEGEND, OUTLINE, WOOD
from pix import Canvas, sprite

CELL = (56, 56)
GROUND = 53          # the row the soles stand on
SIT = 7              # how far head and shoulders come down when it sits
HEAD_AT = (15, 9)    # the top-left corner of the head (26 x 23) in the cell, standing


def S(text):
    return sprite(text, LEGEND)


def both(right):
    """An eye that is not the same on both sides: (left, right), the left one mirrored."""
    return (right.flipped(), right)


# --- face ------------------------------------------------------------------------------------------------------------
# Eyes, mouths and blush land only on bare face, so hair hides what it hangs over. Positions are in the head.

EYE_L_AT = (6, 13)
EYE_R_AT = (15, 13)
EYES = {
    "open": S("""
        EEEEE
        EBWWE
        EBBWE
        EbBBE
        EbbbE
        .EEE.
    """),
    "half": S("""
        .....
        .....
        EEEEE
        EbBBE
        EbbbE
        .EEE.
    """),
    "closed": S("""
        .....
        .....
        .....
        E...E
        .EEE.
        .....
    """),
    "happy": S("""
        .....
        .....
        .EEE.
        E...E
        E...E
        .....
    """),
    "wide": S("""
        .....
        .EEE.
        EEEWE
        EEEEE
        .EEE.
        .....
    """),
    "up": S("""
        EEEEE
        EBBWE
        EBBBE
        EWbbE
        EWWWE
        .EEE.
    """),
    "heart": S("""
        .....
        .R.R.
        RRRRR
        RRRRR
        .RRR.
        ..R..
    """),
    "tight": both(S("""
        .....
        ...E.
        ..E..
        .E...
        ..E..
        ...E.
    """)),
    "sad": both(S("""
        .....
        EEE..
        EBWEE
        EbBBE
        EbbbE
        .EEE.
    """)),
    "angry": both(S("""
        ....E
        ..EEE
        EEBWE
        EbBBE
        EbbbE
        .EEE.
    """)),
}

# name: (sprite, x, y)
MOUTHS = {
    "smile": (S("""
        mm
    """), 12, 20),
    "grin": (S("""
        m..m
        .mm.
    """), 11, 19),
    "open": (S("""
        mmmm
        mMMm
        .mm.
    """), 11, 19),
    "say": (S("""
        mm
        MM
    """), 12, 20),
    "oh": (S("""
        mm
        MM
        mm
    """), 12, 19),
    "wide": (S("""
        .mm.
        mmmm
        .MM.
    """), 11, 19),
    "frown": (S("""
        .mm.
        m..m
    """), 11, 20),
    "pout": (S("""
        .m.
        m.m
    """), 11, 20),
    "wavy": (S("""
        m.m.
        .m.m
    """), 11, 20),
    "dot": (S("""
        m
    """), 12, 20),
}

# strength: (sprite, x on the left cheek, x on the right cheek, y)
BLUSH = {
    1: (S("""
        rr
    """), 4, 20, 19),
    2: (S("""
        rrr
        rrr
    """), 3, 20, 19),
}

# --- arms ------------------------------------------------------------------------------------------------------------
# name: (sprite, x, y, in front of the head). Drawn for the arm on the left of the picture, the shoulder at
# (22..23, 33); the arm on the right is the mirror image.

ARMS = {
    "down": (S("""
        ...SS
        ..SSS
        ..KKK
        .KKK.
        .KKK.
        KKKK.
        KKKK.
        WWWW.
        .SS..
    """), 19, 33, False),
    "hip": (S("""
        ....SS
        ...SSS
        ..KKK.
        .KKK..
        KKKK..
        .KKWSS
        ..KWSS
    """), 18, 33, False),
    "front": (S("""
        ...SS....
        ..SSS....
        ..KKK....
        .KKK.....
        .KKK.....
        .KKKK....
        ..KKKKWSS
        ...KKKWss
    """), 19, 33, False),
    "up": (S("""
        .SS..........
        SSSW.........
        SSSWWK.......
        .SSWKKKK.....
        ...WKKKKKK...
        .....KKKKKS..
        .......KKSSS.
        ...........SS
    """), 11, 27, True),
    "up2": (S("""
        ..SS.......
        .SSS.......
        .SSSW......
        ..WWWK.....
        ..WKKKK....
        ...KKKKK...
        ....KKKKK..
        ......KKSS.
        .......SSSS
        .........SS
    """), 13, 25, True),
    "chin": (S("""
        ..sSS
        ..sss
        .WWW.
        .KKK.
        KKKK.
        KKK..
        KKK..
    """), 22, 31, True),
    "hold_low": (S("""
        .SS..
        SSS..
        .KKK.
        .KKK.
        .KKKK
        ..KKK
        ..WWW
        ...SS
    """), 21, 33, False),
    "hold_high": (S("""
        ..SS..
        .SSS..
        KKKWSS
        KKKWSS
        KKK...
        .K....
    """), 20, 33, False),
    "swing": (S("""
        ...SS
        ..SSS
        ..KKK
        .KKKK
        .KKKK
        .WWWW
        ..SS.
    """), 19, 33, False),
    "dangle": (S("""
        ....SS
        ...SSS
        ..KKKK
        ..KKK.
        .KKK..
        .KKK..
        KKKK..
        WWW...
        SS....
    """), 18, 33, False),
}

# --- the broom -------------------------------------------------------------------------------------------------------

BROOM_HEAD = S("""
    ...ttt...
    ..YYYYY..
    .YYyYyYY.
    .YyYYYyY.
    YYyYyYyYY
    YyYYyYYyY
    YyYyYyYyY
""")
BROOM_GRIP = (31, 35)      # where the upper hand holds the stick; the stick turns about this point
BROOM_TOP = 19             # how far the stick reaches beyond the grip


def broom(foot_x):
    """The broom as a layer: the head of the broom on the ground at foot_x, the stick through the grip."""
    gx, gy = BROOM_GRIP
    fx, fy = foot_x, GROUND - BROOM_HEAD.h
    length = ((gx - fx) ** 2 + (gy - fy) ** 2) ** 0.5
    tx = round(gx + (gx - fx) / length * BROOM_TOP)
    ty = round(gy + (gy - fy) / length * BROOM_TOP)
    out = layer()
    out.line(fx, fy, tx, ty, WOOD)
    out.stamp(BROOM_HEAD, fx - BROOM_HEAD.w // 2, GROUND - BROOM_HEAD.h + 1)
    return out.outline(OUTLINE)


def broom_hand_x(foot_x, y=40):
    """Where the stick is at row y: the lower hand goes there."""
    gx, gy = BROOM_GRIP
    fy = GROUND - BROOM_HEAD.h
    return round(foot_x + (fy - y) / (fy - gy) * (gx - foot_x))


# --- a frame ---------------------------------------------------------------------------------------------------------

DEFAULT = {
    "bob": 0,              # the body above the legs comes down this many pixels (breathing)
    "head": (0, 0),        # the head moves by this much more
    "eyes": "open",        # a name in EYES, or (left, right)
    "mouth": "smile",      # a name in MOUTHS
    "blush": 0,            # 0, 1, 2
    "arm_l": "down",       # a name in ARMS
    "arm_r": "down",
    "arm_l_by": (0, 0),    # the arm moved from its place
    "arm_r_by": (0, 0),
    "sit": False,          # sitting on the floor
    "broom": None,         # the x of the broom's head on the ground, or None for no broom
    "legs": ((0, 0), (0, 0)),  # each leg (left, right) moved from its place: a step, a foot that swings
    "lift": 0,             # held up off the ground by this many pixels, the soles too (hanging by the collar)
    "shift": 0,            # the whole figure moved this many pixels to the right (a sway)
    "face": (0, 0),        # eyes, mouth and blush moved in the head: the head turned a little that way
}


def layer():
    return Canvas(*CELL)


def head_at(pose=None):
    """The top-left corner of the head in the cell for a pose: effects that belong to the face are placed from it."""
    p = dict(DEFAULT, **(pose or {}))
    drop = SIT if p["sit"] else 0
    return HEAD_AT[0] + p["head"][0] + p["shift"], HEAD_AT[1] + p["bob"] + p["head"][1] + drop - p["lift"]


def legs(art, x, y, by, outline):
    """Legs as a layer, each one (the left half of the sprite, the right half) moved by its offset in `by` and
    outlined on its own, so a foot that crosses the other keeps its edge."""
    out = layer()
    half = art.w // 2
    for side, (dx, dy) in enumerate(by):
        one = Canvas(half, art.h)
        for yy in range(art.h):
            one.px[yy] = art.px[yy][side * half:(side + 1) * half]
        out.stamp(layer().stamp(one, x + side * half + dx, y + dy).outline(outline))
    return out


def placed(frame, p):
    """The frame moved as a whole: lifted off the ground, swayed to a side."""
    if not p["lift"] and not p["shift"]:
        return frame
    return Canvas(*CELL).stamp(frame, p["shift"], -p["lift"])

