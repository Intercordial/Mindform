"""The colours, and the character that stands for each one in the sprites of chibi.py and effects.py."""

from pix import CLEAR, rgb

OUTLINE = rgb("#2a2142")       # the dark line around every part

BLUE_LIGHT = rgb("#b9e6fa")
BLUE = rgb("#7fc3f0")
BLUE_DARK = rgb("#5596dc")     # the lines of gloom (effects.py)
BLUE_DEEP = rgb("#3b68b4")

SKIN = rgb("#ffeadb")
SKIN_SHADE = rgb("#f6c7b0")
BLUSH = rgb("#ff9fae")

WHITE = rgb("#ffffff")
WHITE_SHADE = rgb("#cdd5ec")
GREY = rgb("#97a0c2")

DRESS = rgb("#3b3655")
DRESS_LIGHT = rgb("#565079")

PINK = rgb("#ff8fb9")
PINK_DARK = rgb("#d85a8e")
LILAC = rgb("#bda4f2")
LILAC_DARK = rgb("#8767cf")

EYE_DARK = rgb("#263270")
EYE = rgb("#3f7de0")
EYE_LIGHT = rgb("#93d6ff")
MOUTH = rgb("#b8485f")
MOUTH_IN = rgb("#ee8a8f")

WOOD = rgb("#cf9558")
WOOD_DARK = rgb("#9a653c")
STRAW = rgb("#f2d273")
STRAW_DARK = rgb("#c99b42")

RED = rgb("#ff5674")
GOLD = rgb("#ffd94c")

LEGEND = {
    ".": CLEAR,
    "o": OUTLINE,
    "h": BLUE_LIGHT, "H": BLUE, "d": BLUE_DARK, "D": BLUE_DEEP,
    "S": SKIN, "s": SKIN_SHADE, "r": BLUSH,
    "W": WHITE, "w": WHITE_SHADE, "g": GREY,
    "K": DRESS, "k": DRESS_LIGHT,
    "P": PINK, "p": PINK_DARK,
    "L": LILAC, "l": LILAC_DARK,
    "E": EYE_DARK, "B": EYE, "b": EYE_LIGHT,
    "m": MOUTH, "M": MOUTH_IN,
    "T": WOOD, "t": WOOD_DARK,
    "Y": STRAW, "y": STRAW_DARK,
    "R": RED, "G": GOLD,
}
