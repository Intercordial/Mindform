"""A figure drawn from a look (spec.py): the skeleton of Aki (chibi.py), with hair, face, outfit and accessories
chosen and coloured by the look. It has what anims.build needs: `draw(pose)`, `head_at(pose)`, `layer()`,
`broom_hand_x(x)`, `WORK` and `LIFT`.

The parts are sprites written in letters that stand for roles, not colours; `palette(look)` gives each role its colour.
Aki's own parts (eyes, mouths, blush, arms, the broom) are reused and recoloured. Hair is drawn from masks and shaded
by rules, so every combination of fringe, sides and back gets the same edges: dark where hair meets the face, a shadow
on the skin under it, the deepest tone at the tips. "Left" and "right" are those of the picture.
"""

import colorsys

import palette as base_palette
import chibi
from pix import CLEAR, Canvas, rgb, sprite

# --- colours ---------------------------------------------------------------------------------------------------------


def hls(colour):
    return colorsys.rgb_to_hls(*(c / 255 for c in colour[:3]))


def from_hls(h, l, s):
    return tuple(round(max(0.0, min(1.0, v)) * 255) for v in colorsys.hls_to_rgb(h % 1.0, l, s)) + (255,)


def tone(colour, light=0.0, sat=0.0):
    """Lighter (light > 0) or darker, with the hue turned a little toward yellow when lighter and toward blue when
    darker, as a painter's shading does."""
    h, l, s = hls(colour)
    if s > 0.08:
        target = 1 / 6 if light > 0 else 0.68
        diff = (target - h + 0.5) % 1.0 - 0.5
        h += diff * min(0.12, abs(light) * 0.4)
    return from_hls(h, l + light, s + sat)


def fold(colour, amount=0.1):
    """The colour of a fold in cloth: darker, or lighter on cloth that is already dark."""
    return tone(colour, amount if hls(colour)[1] < 0.3 else -amount)


def mix(a, b, t):
    return tuple(round(a[i] * (1 - t) + b[i] * t) for i in range(3)) + (255,)


def palette(look):
    """Each role letter and its colour."""
    hair, skin, eyes = rgb(look["hair"]["color"]), rgb(look["skin"]), rgb(look["eyes"]["color"])
    outfit = look["outfit"]
    main, second = rgb(outfit["main"]), rgb(outfit["secondary"])
    pants, socks, shoes = rgb(outfit["pants"]), rgb(outfit["socks"]), rgb(outfit["shoes"])
    dark_hair = hls(hair)[1] < 0.3
    return {
        ".": CLEAR,
        "o": base_palette.OUTLINE,
        "h": tone(hair, 0.22 if dark_hair else 0.14), "H": hair, "d": tone(hair, -0.1 if dark_hair else -0.13),
        "D": tone(hair, -0.16 if dark_hair else -0.26),
        "S": skin, "s": mix(tone(skin, -0.08), rgb("#e07a6a"), 0.15), "r": mix(skin, rgb("#ff7f93"), 0.55),
        "E": tone(eyes, -0.3, 0.1), "B": eyes, "b": tone(eyes, 0.22),
        "C": main, "c": fold(main), "X": second, "x": fold(second),
        "W": base_palette.WHITE, "w": base_palette.WHITE_SHADE,
        "P": pants, "p": fold(pants, 0.08), "Q": socks, "q": fold(socks, 0.12),
        "F": shoes, "f": fold(shoes),
        "A": rgb("#ff8fb9"), "a": rgb("#d85a8e"),          # an accessory's own colour replaces these
        "K": rgb("#ffb3c6"),                              # the inside of an ear
        "N": rgb("#c9cfe0"), "n": rgb("#8b92ad"),          # a laptop
        "G": base_palette.GOLD, "R": base_palette.RED, "g": base_palette.GREY,
        "m": base_palette.MOUTH, "M": base_palette.MOUTH_IN,
        "T": base_palette.WOOD, "t": base_palette.WOOD_DARK,
    }


def with_accent(legend, colour):
    """The legend with an accessory's colour in A and a."""
    colour = rgb(colour)
    return dict(legend, A=colour, a=fold(colour, 0.16))


# --- the head --------------------------------------------------------------------------------------------------------
# The head is 26 x 23 like Aki's, at the same place, so the eyes, mouths and blush of chibi.py fit it. Hair is a mask
# of letters: H hair, h its highlight, d a strand line; the rules in shade_hair add the rest.

SKULL = """
    ..........................
    ..........................
    ..........................
    ......SSSSSSSSSSSSSS......
    ....SSSSSSSSSSSSSSSSSS....
    ...SSSSSSSSSSSSSSSSSSSS...
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ..SSSSSSSSSSSSSSSSSSSSSS..
    ...SSSSSSSSSSSSSSSSSSSS...
    ....SSSSSSSSSSSSSSSSSS....
    .....sSSSSSSSSSSSSSSs.....
    ......ssSSSSSSSSSSss......
"""

CAP = """
    ........HHHHHHHHHH........
    .....HHHHHHHHHHHHHHHH.....
    ...HHHHHhhhhhHHHHHHHHHH...
    ..HHHHhhhhHHHHHHHHHhhHHH..
    .HHHHhhhHHHHHHHHHHHHHhHHH.
    .HHHhhHHHHHHHHHHHHHHHHHHH.
    HHHHhHHHHHHHHHHHHHHHHHHHHH
"""

# The fringe: columns 4..21, rows 7..17 of the head. '.' is no hair: the face shows.
FRINGE_AT = (4, 7)
FRINGES = {
    "blunt": """
        HHHHHHHHHHHHHHHHHH
        HHHHHHHHHHHHHHHHHH
        HHHHHHdHHHHHdHHHHH
        HHHHHdHHHHHHdHHHHH
        HHHHHdHHHHHdHHHHHH
        HHHHdHHHHHHdHHHHHH
        ..................
        ..................
        ..................
        ..................
        ..................
    """,
    "swept": """
        HHHHHHHHHHHHHdHHHH
        HHHHHHHHHHHHdHHHHH
        HHHHHHHHHdHdHHHHHH
        HHHHHHHHdHHdHHHHdH
        HHHHHHHdHHdHHHHHdH
        HHHHHHdHHdH.HHHHHd
        HHHHHdHH....HH..H.
        HHH.HH............
        HH................
        ..................
        ..................
    """,
    "parted": """
        HHHHHHHHdHHHHHHHHH
        HHHHHHHdHdHHHHHHHH
        HHHHHHdH.HdHHHHHHH
        HHHHHdHH..HHdHHHHH
        HHHHdHH....HHdHHHH
        HHHdHH......HHdHHH
        HHdHH........HHdHH
        HH..H........H..HH
        H................H
        ..................
        ..................
    """,
    "covered": """
        HHHHHHHHHHHHHdHHHH
        HHHHHHHHHHHHdHHHHH
        HHHHHHHHHHHdHHHHHH
        HHHHHHHHHdHdHHHHdH
        HHHHHHHHdHdHHHHHdH
        HHHHHHHdHdH.HHHHHd
        HHHHHHdHH...HH..H.
        HHHHHdHH..........
        HHHHdHH...........
        HHHdHH............
        HHdH..............
    """,
    "spiky": """
        HHHHHHHHHHHHHHHHHH
        HHHHHHHHHHHHHHHHHH
        HHHdHHHHdHHHHdHHHH
        HHdHHHHdHHHHdHHHHH
        HHdHHHHdHHHHdHHHdH
        HdHH.HHdH.HHdHH.dH
        H.H...H.....H...H.
        ..................
        ..................
        ..................
        ..................
    """,
}

# One side of the hair, columns 0..3, rows 7..22; the other side is its mirror.
SIDE_AT = 7
SIDES = {
    "short": """
        HHHH
        HHHH
        HHHH
        HHHH
        HHHH
        HHH.
        HHH.
        HH..
        HH..
        H...
        ....
        ....
        ....
        ....
        ....
        ....
    """,
    "bob": """
        HHHH
        HHHH
        HHHH
        HHHH
        HHdH
        HHdH
        HHdH
        HHdH
        HHdH
        HHdH
        HdHH
        HdHH
        HdHH
        HdHH
        .HHH
        ..HH
    """,
    "long": """
        HHHH
        HHHH
        HHHH
        HHHH
        HHdH
        HHdH
        HHdH
        HHdH
        HHdH
        HdHH
        HdHH
        HdHH
        HdHH
        HdHH
        HdHH
        HdH.
    """,
}

# Hair behind the head and body, in head coordinates (it moves with the head). name: [(sprite, x, y)].
LONG_BACK = """
    .HHHHHHHHHHHHHHHHHHHHHHHHHHH.
    HHHHHHHHHHHHHHHHHHHHHHHHHHHHH
    HHHHHHHHHHHHHHHHHHHHHHHHHHHHH
    HHHHHHHHHHHHHHHHHHHHHHHHHHHHH
    HHdHHHHHHHHHHHHHHHHHHHHHHdHHH
    HHdHHHHHHHHHHHHHHHHHHHHHHdHHH
    HHdHHHHHHHHHHHHHHHHHHHHHHdHHH
    HHdHHHHHHHHHHHHHHHHHHHHHHdHHH
    HHdHHHHHHHHHHHHHHHHHHHHHHdHHH
    HHdHHHHHHHHHHHHHHHHHHHHHHdHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHdHHHHHHHHHHHHHHHHHHHHdHHHH
    HHHHdHHHHHHHHHHHHHHHHHHdHHHH.
    .HHHdHHHHHHHHHHHHHHHHHHdHHHH.
    .HHHHdHHHHHHHHHHHHHHHHdHHHHH.
    .HHH.HHHHHHHHHHHHHHHHHHH.HHH.
    ..HH..HH.HHHHHHHHHHH.HH..HH..
    ..H....H..HHHHHHHHH..H....H..
"""

PONYTAIL = """
    ..HHH....
    .HHHHH...
    HHHHHHH..
    HHHdHHHH.
    .HHdHHHH.
    ..HdHHHHH
    ..HHdHHHH
    ...HdHHHH
    ...HdHHHH
    ...HHdHHH
    ...HHdHHH
    ...HHdHH.
    ..HHHdHH.
    ..HHdHHH.
    ..HHdHH..
    ..HdHHH..
    ..HdHH...
    ..HHH....
    ..HH.....
    ..H......
"""

TWINTAIL = """
    ...HHHH.
    ..HHHHHH
    .HHHHHHH
    .HHdHHHH
    HHHdHHH.
    HHHdHHH.
    HHHdHHH.
    HHdHHHH.
    HHdHHHH.
    HHdHHH..
    HHdHHH..
    HHdHHH..
    HHHdHH..
    .HHdHH..
    .HHdHH..
    .HHHdH..
    ..HHdH..
    ..HHH...
    ..HH....
    ...H....
"""

BUN = """
    ...HHHHH...
    ..HHhhHHH..
    .HHhHHHHHH.
    .HHHHHHdHH.
    HHHHHHHdHHH
    HHHHHHdHHHH
"""

# Ties: drawn in front of the tail, in the accessory's colour.
TIE = """
    AaA
    AaA
"""

# --- accessories on the head -----------------------------------------------------------------------------------------
# name: (sprite, x, y, layer) in head coordinates. Layer "back" is behind the head (it gets its own outline and the
# head covers it), "front" in front of the hair, "face" on the bare face only (under the fringe).

EAR = """
    H......
    HH.....
    HKH....
    HKKH...
    HKKKH..
    HKKKHH.
"""

ACCESSORIES = {
    "cat_ears": [(EAR, 1, -5, "back", False), (EAR, 18, -5, "back", True)],
    "ribbon": [("""
        .AA.....AA.
        AaAA...AAaA
        AaaAAAAAaaA
        AaAA.a.AAaA
        .AA.....AA.
    """, 15, -2, "front", False)],
    "flower": [("""
        .A.A.
        AAaAA
        .aGa.
        AAaAA
        .A.A.
    """, 19, 3, "front", False)],
    "clip": [("""
        ..G..
        GGGGG
        .GGG.
        .G.G.
    """, 19, 5, "front", False), ("""
        AAAA
    """, 16, 9, "front", False)],
    "beret": [("""
        ..........aa..........
        ......AAAAAAAAAAA.....
        ...AAAAAAAAAAAAAAAAA..
        .AAAAAAAAAAAAAAAAAAAAA
        AAAAAAAAAAAAAAAAAAAAAA
        .aaaaaaaaaaaaaaaaaaaa.
    """, 1, -4, "front", False)],
    "beanie": [("""
        .........WWW..........
        ........WWWWW.........
        ........wWWWw.........
        .....AAAAAAAAAAA......
        ...AAAAAAAAAAAAAAA....
        ..AAAAAAAAAAAAAAAAA...
        .AAAAAAAAAAAAAAAAAAA..
        aaaaaaaaaaaaaaaaaaaaa.
        aAaaAaaAaaAaaAaaAaaAa.
    """, 3, -5, "front", False)],
    "headband": [("""
        ......WW.WW.WW.WW.......
        ....WWWWWWWWWWWWWWWW....
        ..WWWwwwwwwwwwwwwwwWWW..
        .WWwAAAAAAAAAAAAAAAAwWW.
    """, 1, -2, "front", False)],
    "headphones": [("""
        ......aaaaaaaaaaaaaaaa......
        ....aa................aa....
        ...a....................a...
    """, -1, -2, "front", False), ("""
        .AA.
        AAAa
        AAAa
        AAAa
        AAAa
        AAAa
        .AA.
    """, -3, 9, "front", False), ("""
        .AA.
        aAAA
        aAAA
        aAAA
        aAAA
        aAAA
        .AA.
    """, 25, 9, "front", False)],
    "ahoge": [("""
        ...HH
        ..H..
        .HH..
        .H...
    """, 10, -4, "front", False)],
    "halo": [("""
        ..GGGGGGGG..
        .G........G.
        ..GGGGGGGG..
    """, 7, -6, "front", False)],
    "horns": [("""
        .A
        AA
        Aa
    """, 6, -3, "back", False), ("""
        A.
        AA
        aA
    """, 18, -3, "back", False)],
}

# Glasses: drawn after the eyes, on the face and the eyes only, so a fringe that hangs over them hides them.
GLASSES = """
    ..nnnnn...nnnnn...
    .n.....n..n.....n.
    nn.....nnnn.....nn
    .n.....n..n.....n.
    .n.....n..n.....n.
    ..n...n....n...n..
    ...nnn......nnn...
"""
GLASSES_AT = (4, 13)

# --- the body --------------------------------------------------------------------------------------------------------
# 24 x 16 from (16, 32), like Aki's. C main colour, c its fold, X secondary, x its fold, W white, P trousers.

OUTFITS = {
    "maid": """
        ..........SSSS..........
        ........CCWWWWCC........
        ........CCWWWWCC........
        ........CCWWWWCC........
        ........CCWWWWCC........
        ........CCCWWCCC........
        .......CCWWWWWWCC.......
        ......CCCWWWWWWCCC......
        .....CcCWWWWWWWWCcC.....
        ....CcCCWWWWWWWWCCcC....
        ...CCcCCWWWWWWWWCCcCC...
        ..CCcCCCWWWWWWWWCCCcCC..
        ..CCcCCCWWWWWWWWCCCcCC..
        .CCcCCCCwWwWWwWwCCCCcCC.
        .CCCCCCCCCCCCCCCCCCCCCC.
        .WwWWwWWwWWwWWwWWwWWwWW.
    """,
    "dress": """
        ..........SSSS..........
        ........CWWSSWWC........
        ........CCWWWWCC........
        ........CCCCCCCC........
        ........CCCCCCCC........
        ........XXXXXXXX........
        .......CCCCxxCCCC.......
        ......CCCCCCCCCCCC......
        .....CcCCCCCCCCCCcC.....
        ....CcCCCCCcCCCCCCcC....
        ...CCcCCCCCcCCCCCCcCC...
        ..CCcCCCCCcCCCCCCCCcCC..
        ..CCcCCCCCcCCCCCCCCcCC..
        .CCcCCCCCCcCCCCCCCCCcCC.
        .CCCCCCCCCCCCCCCCCCCCCC.
        .XxXXxXXxXXxXXxXXxXXxXX.
    """,
    "sailor": """
        ..........SSSS..........
        ........CCCSSCCC........
        ........WCCSSCCW........
        ........WWCSSCWW........
        ........WXXXXXXW........
        ........WWWXXWWW........
        .......WWWXWWXWWW.......
        .......WWXWWWWXWW.......
        ......CCCCCCCCCCCC......
        .....CCcCCcCCcCCcCC.....
        ....CCcCCcCCcCCcCCcC....
        ...CCcCCcCCcCCcCCcCCc...
        ..CCcCCcCCcCCcCCcCCcCC..
        ..CcCCcCCcCCcCCcCCcCCc..
        .CcCCcCCcCCcCCcCCcCCcCC.
        .CCCCCCCCCCCCCCCCCCCCCC.
    """,
    "hoodie": """
        ..........SSSS..........
        .......cCCcSScCCc.......
        .......cCCCccCCCc.......
        ........CCWCCWCC........
        ........CCWCCWCC........
        .......CCCWCCWCCC.......
        ......CCCCCCCCCCCC......
        ......CCCccccccCCC......
        ......CCcCCCCCCcCC......
        ......cccccccccccc......
    """,
    "coat": """
        ..........SSSS..........
        ........CCXXXXCC........
        ........CcXXXXcC........
        ........CCcXXcCC........
        ........CCCXXCCC........
        ........CCCXXCCC........
        .......CCCCXXCCCC.......
        .......cccccccccc.......
        .......CCCCXXCCCC.......
        ......CCCCCXXCCCCC......
        ......CCcCCXXCCcCC......
        .....CCCcCCXXCCcCCC.....
        .....CCCcCPPPPCcCCC.....
        .....CCCcCPPPPCcCCC.....
        .....CCCcCPppPCcCCC.....
        .....CCCCCP..PCCCCC.....
    """,
    "shirt": """
        ..........SSSS..........
        ........CCWSSWCC........
        ........CCCWWCCC........
        ........CCCCCCCC........
        ........CCCCCCCC........
        ........CCCCCCCC........
        .......CCCCCCCCCC.......
        .......CCCCCCCCCC.......
        .......CCCCCCCCCC.......
        .......cccccccccc.......
    """,
}

# What is worn below a short top (hoodie, shirt), from row 10 of the body down. X the secondary colour, P trousers.
BOTTOMS = {
    "skirt": """
        ......XXXXXXXXXXXX......
        .....XXxXXxXXxXXxXX.....
        ....XXxXXxXXxXXxXXxX....
        ...XXxXXxXXxXXxXXxXXx...
        ...XxXXxXXxXXxXXxXXxX...
        ...XXXXXXXXXXXXXXXXXX...
    """,
    "shorts": """
        .......PPPPPPPPPP.......
        ......PPPPPPPPPPPP......
        ......PPPPPpPPPPPP......
        ......PPPPp..pPPPP......
        ......pppp....pppp......
    """,
    "pants": """
        .......PPPPPPPPPP.......
        .......PPPPPPPPPP.......
        .......PPPPpPPPPP.......
        .......PPPp..pPPP.......
        .......PPPp..pPPP.......
        .......PPPp..pPPP.......
    """,
}
TOP_ROWS = 10

# Legs, 12 wide from (22, 46), down to the soles on chibi.GROUND. Q socks or stockings, P trousers, F shoes.
LEGS = {
    "stockings": """
        .QQQ....QQQ.
        .QQQ....QQQ.
        .QQQ....QQQ.
        .QQq....qQQ.
        .QQq....qQQ.
        .QQq....qQQ.
        FFFF....FFFF
        FFFF....FFFF
    """,
    "socks": """
        .SSS....SSS.
        .SSS....SSS.
        .SSs....sSS.
        .QQQ....QQQ.
        .QQq....qQQ.
        .QQq....qQQ.
        FFFF....FFFF
        FFFF....FFFF
    """,
    "pants": """
        .PPP....PPP.
        .PPP....PPP.
        .PPp....pPP.
        .PPp....pPP.
        .PPp....pPP.
        .PPp....pPP.
        FFFF....FFFF
        FFFF....FFFF
    """,
}
LEGS_AT = (22, 46)

# Crossed legs in trousers, in front of a figure that sits: from (15, 48).
LAP = """
    .....PPPPPPPPPPPPPPPP.....
    ...PPPPPPPPPPPPPPPPPPPP...
    ..PPPPPPPPPpPPpPPPPPPPPP..
    .PPPPPPPPpFFFFFFpPPPPPPPP.
    .ppppppppFFFFFFFFpppppppp.
    ..pppppp.FFF..FFF.pppppp..
"""
LAP_AT = (15, 48)

NECK_BOW = """
    XX..XX
    XXxxXX
    XX..XX
"""
NECK_TIE = """
    aAAa
    .AA.
    .AA.
    .Aa.
    ..a.
"""
SCARF = """
    .AAAAAAAAAAAA.
    AAAAaaaaaaAAAA
    .........AA...
    .........Aa...
    .........aA...
"""

# --- props, held while awake -----------------------------------------------------------------------------------------

BOOK_AT = (21, 37)
BOOK = [
    """
        ..............
        ..............
        ..............
        ..............
        WWWWWW..WWWWWW
        WwwwwWWWWwwwwW
        WWWWWWWWWWWWWW
        WwwwWWWWWwwwWW
        WWWWWWWWWWWWWW
        AAAAAAAAAAAAAA
        .SS........SS.
    """,
    """
        ..............
        ..............
        .........WWW..
        ........WWWW..
        WWWWWW.WWWWWWW
        WwwwwWWWWwwwwW
        WWWWWWWWWWWWWW
        WwwwWWWWWwwwWW
        WWWWWWWWWWWWWW
        AAAAAAAAAAAAAA
        .SS........SS.
    """,
    """
        ......WW......
        ......WW......
        ......WW......
        ......WW......
        WWWWWWWWWWWWWW
        WwwwwWWWWwwwwW
        WWWWWWWWWWWWWW
        WwwwWWWWWwwwWW
        WWWWWWWWWWWWWW
        AAAAAAAAAAAAAA
        .SS........SS.
    """,
    """
        ..............
        ..............
        ..WWW.........
        ..WWWW........
        WWWWWWW.WWWWWW
        WwwwwWWWWwwwwW
        WWWWWWWWWWWWWW
        WwwwWWWWWwwwWW
        WWWWWWWWWWWWWW
        AAAAAAAAAAAAAA
        .SS........SS.
    """,
]

LAPTOP_AT = (21, 35)
LAPTOP = """
    .nnnnnnnnnnnn.
    nNNNNNNNNNNNNn
    nNNNNNNNNNNNNn
    nNNNNANANNNNNn
    nNNNAAAAANNNNn
    nNNNNAAANNNNNn
    nNNNNNANNNNNNn
    nnnnnnnnnnnnnn
    .SnnnnnnnnnnS.
"""

# --- the figure ------------------------------------------------------------------------------------------------------

PAD = 8              # room around the head for what sits on it


class Figure:
    CELL = chibi.CELL
    GROUND = chibi.GROUND
    SIT = chibi.SIT

    def __init__(self, look):
        self.look = look
        self.LIFT = {"short": -2, "chibi": 0, "tall": 2}[look["proportion"]]
        self.WORK = look["work"]
        self.legend = palette(look)
        self.face = {self.legend["S"], self.legend["s"]}
        self.HAND = (self.legend["S"], self.legend["s"])     # gripping an edge (anims.peek)
        self._recolours()
        self._head_parts()
        self._body_parts()

    def S(self, text, legend=None):
        return sprite(text, legend or self.legend)

    # -- colours of the parts borrowed from chibi.py --

    def _recolours(self):
        L, outfit = self.legend, self.look["outfit"]
        kind = outfit["type"]
        sleeve, cuff = {
            "maid": ("C", "W"), "dress": ("C", "W"), "sailor": ("W", "C"), "hoodie": ("C", "c"),
            "coat": ("C", "c"), "shirt": ("C", "W"),
        }[kind]
        p = base_palette
        self.skin_map = {p.SKIN: L["S"], p.SKIN_SHADE: L["s"], p.BLUSH: L["r"]}
        self.arm_map = {**self.skin_map, p.DRESS: L[sleeve], p.DRESS_LIGHT: fold(L[sleeve]), p.WHITE: L[cuff],
                        p.WHITE_SHADE: fold(L[cuff])}
        self.eye_map = {p.EYE_DARK: L["E"], p.EYE: L["B"], p.EYE_LIGHT: L["b"]}

        def recolour(canvas, table):
            return canvas.copy().recolour(lambda c: table.get(c, c))

        self.eyes = {}
        for name, art in chibi.EYES.items():
            if isinstance(art, tuple):
                self.eyes[name] = tuple(recolour(a, self.eye_map) for a in art)
            else:
                self.eyes[name] = recolour(art, self.eye_map)
        self.blush = {k: (recolour(art, self.skin_map), xl, xr, y) for k, (art, xl, xr, y) in chibi.BLUSH.items()}
        self.arms = {}
        for name, (art, x, y, front) in chibi.ARMS.items():
            art = recolour(art, self.arm_map)
            if name != "chin":
                self._cover_shoulder(art, x, y, L[sleeve])
            self.arms[name] = (art, x, y, front)
        self.face_marks = self.face | set(self.eye_map.values()) | {L["r"], p.WHITE, p.RED}

    def _cover_shoulder(self, art, x, y, sleeve):
        """Aki's shoulders are bare; a figure's sleeve reaches them (the skin around (20..23, 32..34))."""
        for sy in range(art.h):
            for sx in range(art.w):
                if 20 <= x + sx <= 23 and 32 <= y + sy <= 34 and art.px[sy][sx] in self.face:
                    art.px[sy][sx] = sleeve

    # -- the head --

    def _hair_mask(self):
        """The hair over the head as letters, in a grid of the head's size: cap, fringe, sides."""
        hair = self.look["hair"]
        grid = [["."] * 26 for _ in range(23)]

        def lay(text, x0, y0, flip=False):
            """A piece over what is there, '.' included: within its box, the piece says where hair is."""
            rows = [r.strip() for r in text.strip().splitlines() if r.strip()]
            for dy, row in enumerate(rows):
                if flip:
                    row = row[::-1]
                for dx, ch in enumerate(row):
                    x, y = x0 + dx, y0 + dy
                    if 0 <= x < 26 and 0 <= y < 23:
                        grid[y][x] = ch

        lay(CAP, 0, 0)
        lay(FRINGES[hair["bangs"]], *FRINGE_AT, flip=hair["side"] == "right")
        lay(SIDES[hair["length"]], 0, SIDE_AT)
        lay(SIDES[hair["length"]], 22, SIDE_AT, flip=True)
        return grid

    def _shade_hair(self, grid, skull):
        """Letters to colours, with the rules: hair next to the face below or beside it is dark; skin under hair is in
        shadow; the lowest hair of a lock is the deepest tone."""
        L = self.legend
        out = skull.copy()
        hair = lambda x, y: 0 <= x < 26 and 0 <= y < 23 and grid[y][x] != "."
        skin = lambda x, y: not hair(x, y) and skull.get(x, y)[3] != 0
        for y in range(23):
            for x in range(26):
                ch = grid[y][x]
                if ch == ".":
                    if skin(x, y) and hair(x, y - 1):
                        out.put(x, y, L["s"])
                    continue
                colour = L[ch]
                if y >= 7 and (skin(x, y + 1) or skin(x - 1, y) or skin(x + 1, y)) and ch in "Hh":
                    colour = L["d"]
                if y >= 12 and not hair(x, y + 1) and not skin(x, y + 1):
                    colour = L["D"]
                out.put(x, y, colour)
        return out

    def _head_parts(self):
        look, L = self.look, self.legend
        skull = self.S(SKULL)
        base = Canvas(26 + 2 * PAD, 23 + 2 * PAD)
        base.stamp(self._shade_hair(self._hair_mask(), skull), PAD, PAD)
        self.head_base = base

        self.back = Canvas(26 + 2 * PAD + 8, 23 + 2 * PAD + 24)    # behind everything; head coordinates + PAD
        self.ears = Canvas(26 + 2 * PAD, 23 + 2 * PAD)
        self.front = Canvas(26 + 2 * PAD, 23 + 2 * PAD)
        self.glasses = None
        # What sits on the head may reach this high (head coordinates): with the head raised by 2 in an expression
        # and an outline around it, it stays inside the cell. Longer legs leave less room; what is higher comes down.
        top = -(chibi.HEAD_AT[1] - 4 - self.LIFT)
        hair = look["hair"]
        tie = None
        for acc in look["accessories"]:
            if acc["type"] == "tie" or acc["type"] == "ribbon" and hair["style"] in ("ponytail", "twintails"):
                tie = acc["color"]
        back = []
        if hair["length"] == "long" and hair["style"] == "straight":
            back.append((LONG_BACK, -2, 9, False))
        if hair["style"] == "ponytail":
            back.append((PONYTAIL, 22, 1, False))
        if hair["style"] == "twintails":
            back += [(TWINTAIL, -5, 4, False), (TWINTAIL, 23, 4, True)]
        if hair["style"] == "bun":
            back.append((BUN, 7, -4, False))
        for text, x, y, flip in back:
            y = max(y, top)
            art = self._tips(self.S(text))
            self.back.stamp(art, PAD + x, PAD + y, flip=flip)
        if hair["style"] in ("ponytail", "twintails"):
            legend = with_accent(L, tie or look["accent"])
            ties = {"ponytail": [(23, 3)], "twintails": [(-1, 5), (24, 5)]}[hair["style"]]
            for x, y in ties:
                self.front.stamp(self.S(TIE, legend), PAD + x, PAD + y)

        for acc in look["accessories"]:
            kind = acc["type"]
            if kind == "glasses":
                self.glasses = self.S(GLASSES, dict(L, n=rgb(acc["color"])))
                continue
            if kind == "tie" or kind == "ribbon" and hair["style"] in ("ponytail", "twintails"):
                continue                     # tied into the hair above
            legend = with_accent(L, acc["color"])
            for text, x, y, where, flip in ACCESSORIES[kind]:
                y = max(y, top)
                art = self.S(text, legend)
                if acc.get("side") == "left" and kind in ("ribbon", "flower", "clip"):
                    x = 26 - x - art.w
                    flip = not flip
                target = self.ears if where == "back" else self.front
                target.stamp(art, PAD + x, PAD + y, flip=flip)

    def _tips(self, art):
        """The lowest pixel of each column of back hair in the deepest tone."""
        L = self.legend
        for x in range(art.w):
            for y in range(art.h - 1, -1, -1):
                if art.px[y][x][3]:
                    art.px[y][x] = L["D"]
                    break
        return art

    # -- the body --

    def _body_parts(self):
        outfit, L = self.look["outfit"], self.legend
        kind = outfit["type"]
        text = OUTFITS[kind]
        rows = [r.strip() for r in text.strip().splitlines() if r.strip()]
        if len(rows) == TOP_ROWS:
            rows += [r.strip() for r in BOTTOMS[outfit["bottom"]].strip().splitlines() if r.strip()]
        self.body = self.S("\n".join(rows))
        neck = {"bow": NECK_BOW, "tie": NECK_TIE, "scarf": SCARF, "none": None}[outfit["neck"]]
        self.neck = None
        if neck is not None:
            art = self.S(neck, with_accent(L, self.look["accent"]))
            self.neck = (art, 28 - art.w // 2, 33 if neck is not SCARF else 32)
        legs = "pants" if outfit["bottom"] == "pants" or kind == "coat" else outfit["legwear"]
        self.legs = self._stretch(self.S(LEGS[legs]))
        self.lap = self.S(LAP) if legs == "pants" else None
        self.sit_body = self._sitting(self.body)

    def _stretch(self, legs):
        """Legs as long as the proportion asks: rows repeated or left out above the shoes."""
        rows = legs.px
        if self.LIFT > 0:
            rows = rows[:2] + [rows[2]] * self.LIFT + rows[2:]
        elif self.LIFT < 0:
            rows = rows[:1] + rows[1 - self.LIFT:]
        out = Canvas(legs.w, len(rows))
        out.px = [r[:] for r in rows]
        return out

    def _sitting(self, body):
        """The body come down by SIT to the ground, the skirt shortened or lengthened in the middle to fit, the hem
        spread out to the sides."""
        rows = body.px[:]
        fit = chibi.GROUND + 1 - (32 + self.SIT)
        while len(rows) > fit:
            del rows[TOP_ROWS + 1]
        while len(rows) < fit:
            rows.insert(TOP_ROWS + 1, rows[TOP_ROWS + 1])
        out = Canvas(body.w + 4, len(rows))
        for y, row in enumerate(rows):
            for x, c in enumerate(row):
                out.put(x + 2, y, c)
        start = len(rows) - 5
        for k, y in enumerate(range(start, len(rows))):
            spread = 1 + k // 2
            row = out.px[y]
            filled = [x for x, c in enumerate(row) if c[3]]
            if not filled:
                continue
            x0, x1 = filled[0], filled[-1]
            for s in range(1, spread + 1):
                out.put(x0 - s, y, row[x0])
                out.put(x1 + s, y, row[x1])
        return out

    # -- a frame --

    def layer(self):
        return Canvas(*self.CELL)

    def head_at(self, pose=None):
        p = dict(chibi.DEFAULT, **(pose or {}))
        drop = self.SIT if p["sit"] else 0
        lift = 0 if p["sit"] else self.LIFT          # sitting, the length of the legs does not count
        return (chibi.HEAD_AT[0] + p["head"][0] + p["shift"],
                chibi.HEAD_AT[1] + p["bob"] + p["head"][1] + drop - lift - p["lift"])

    def broom_hand_x(self, foot_x, y=40):
        return chibi.broom_hand_x(foot_x, y)

    def draw(self, pose=None):
        p = {**chibi.DEFAULT, "prop": None, **(pose or {})}
        unknown = set(p) - set(chibi.DEFAULT) - {"prop"}
        if unknown:
            raise KeyError(f"unknown pose keys: {sorted(unknown)}")
        L = self.legend
        bob = p["bob"]
        lift = 0 if p["sit"] else self.LIFT
        drop = self.SIT if p["sit"] else 0
        hx, hy = self.head_at(dict(p, lift=0, shift=0))
        frame = self.layer()

        frame.stamp(self.layer().stamp(self.back, hx - PAD, hy - PAD).outline(L["o"]))
        frame.stamp(self.layer().stamp(self.ears, hx - PAD, hy - PAD).outline(L["o"]))

        if not p["sit"]:
            frame.stamp(chibi.legs(self.legs, LEGS_AT[0], chibi.GROUND + 1 - self.legs.h, p["legs"], L["o"]))
            body = self.layer().stamp(self.body, 16, 32 + bob - lift)
        else:
            body = self.layer().stamp(self.sit_body, 14, 32 + drop)
            if self.lap is not None:
                body.stamp(self.lap, *LAP_AT)
        if self.neck is not None:
            art, x, y = self.neck
            body.stamp(art, x, y + bob + drop - lift)
        frame.stamp(body.outline(L["o"]))

        if p["broom"] is not None:
            broom = chibi.broom(p["broom"])
            frame.stamp(broom)

        def arms(in_front):
            out = self.layer()
            for side in ("arm_l", "arm_r"):
                art, x, y, front = self.arms[p[side]]
                if front != in_front:
                    continue
                dx, dy = p[side + "_by"]
                y += dy + bob + drop - lift
                if side == "arm_l":
                    out.stamp(art, x + dx, y)
                else:
                    out.stamp(art, self.CELL[0] - x - art.w + dx, y, flip=True)
            return out.outline(L["o"])

        frame.stamp(arms(False))

        if p["prop"] is not None:
            kind, step = p["prop"]
            legend = with_accent(L, self.look["accent"])
            if kind == "book":
                art, (x, y) = self.S(BOOK[step % len(BOOK)], legend), BOOK_AT
            else:
                art, (x, y) = self.S(LAPTOP, legend), LAPTOP_AT
            frame.stamp(self.layer().stamp(art, x, y + bob - lift).outline(L["o"]))

        head = self.layer().stamp(self.head_base, hx - PAD, hy - PAD)
        ex, ey = hx + p["face"][0], hy + p["face"][1]
        if p["blush"]:
            art, xl, xr, y = self.blush[p["blush"]]
            head.stamp(art, ex + xl, ey + y, only_on=self.face)
            head.stamp(art, ex + xr, ey + y, only_on=self.face)
        eyes = p["eyes"] if isinstance(p["eyes"], tuple) else (p["eyes"], p["eyes"])
        for name, at, side in ((eyes[0], chibi.EYE_L_AT, 0), (eyes[1], chibi.EYE_R_AT, 1)):
            art = self.eyes[name]
            if isinstance(art, tuple):
                art = art[side]
            head.stamp(art, ex + at[0], ey + at[1], only_on=self.face)
        art, x, y = chibi.MOUTHS[p["mouth"]]
        head.stamp(art, ex + x, ey + y, only_on=self.face)
        if self.glasses is not None:
            head.stamp(self.glasses, ex + GLASSES_AT[0], ey + GLASSES_AT[1], only_on=self.face_marks)
        head.stamp(self.front, hx - PAD, hy - PAD)
        frame.stamp(head.outline(L["o"]))

        frame.stamp(arms(True))
        return chibi.placed(frame, p)
