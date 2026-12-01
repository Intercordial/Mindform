"""Effects: the small marks drawn around her (hearts, sparkles, Z, "!"), and whole-frame treatments (ghost, glow)."""

from palette import EYE_LIGHT, LEGEND, OUTLINE, WHITE
from pix import Canvas, sprite


def S(text):
    return sprite(text, LEGEND)


HEART = S("""
    .RR.RR.
    RWRRRRR
    RRRRRRR
    .RRRRR.
    ..RRR..
    ...R...
""")
HEART_SMALL = S("""
    .R.R.
    RRRRR
    RRRRR
    .RRR.
    ..R..
""")
HEART_TINY = S("""
    P.P
    PPP
    .P.
""")

SPARK = S("""
    ...G...
    ...G...
    ..GWG..
    GGWWWGG
    ..GWG..
    ...G...
    ...G...
""")
SPARK_SMALL = S("""
    ..G..
    ..G..
    GGWGG
    ..G..
    ..G..
""")
SPARK_TINY = S("""
    .G.
    GWG
    .G.
""")
SPARK_DOT = S("""
    G
""")

Z_BIG = S("""
    WWWWW
    ...W.
    ..W..
    .W...
    WWWWW
""")
Z_MID = S("""
    WWWW
    ..W.
    .W..
    WWWW
""")
Z_SMALL = S("""
    WWW
    .W.
    WWW
""")

EXCLAIM = S("""
    GG
    GG
    GG
    GG
    GG
    ..
    GG
""")
QUESTION = S("""
    .LLL.
    L...L
    ....L
    ..LL.
    ..L..
    .....
    ..L..
""")
ANGER = S("""
    .R.R.
    RR.RR
    .....
    RR.RR
    .R.R.
""")
ANGER_SMALL = S("""
    R.R
    ...
    R.R
""")
NOTE = S("""
    ..WW
    ..W.
    ..W.
    WWW.
    WWW.
""")
DOT = S("""
    WW
    WW
""")
DOT_SMALL = S("""
    W
""")
DROP = S("""
    .b
    bb
    bb
""")
# Dust: grey, so it shows without an outline on light and on dark.
PUFF = S("""
    .gg..
    gwwg.
    gwwwg
    .ggg.
""")
PUFF_SMALL = S("""
    .g.
    gwg
""")
# Drawn on the face itself, without an outline.
TEAR = S("""
    b
    b
""")
GLOOM = S("""
    d.d.d
    d.d.d
    d.d.d
    ..d..
""")


class Fx:
    """One effect in a frame: a sprite with its top-left corner at (x, y)."""

    def __init__(self, art, x, y, alpha=1.0, outline=True):
        self.art, self.x, self.y, self.alpha, self.outline = art, x, y, alpha, outline


def add(frame, effects):
    """Draw effects over a frame. Each one gets its own dark outline, so it shows on a light desktop and on a dark
    one."""
    for fx in effects:
        mark = Canvas(frame.w, frame.h).stamp(fx.art, fx.x, fx.y)
        if fx.outline:
            mark.outline(OUTLINE)
        if fx.alpha < 1:
            faded(mark, fx.alpha)
        frame.stamp(mark)
    return frame


def faded(canvas, alpha):
    """The same picture, more transparent."""
    return canvas.recolour(lambda c: (c[0], c[1], c[2], round(c[3] * alpha)))


def ghost(canvas, alpha=0.55):
    """Grey and half there: how she looks while she cannot be reached."""
    def grey(c):
        v = round((c[0] * 30 + c[1] * 59 + c[2] * 11) / 100)
        v = 40 + round(v * 0.72)
        return (v - 4, v, min(255, v + 10), round(c[3] * alpha))
    return canvas.recolour(grey)


def glow(canvas):
    """Her shape in light, before she has colours."""
    return canvas.recolour(lambda c: EYE_LIGHT if c == OUTLINE else WHITE)


def dither(a, b):
    """A checkerboard of two frames: one turning into the other."""
    out = Canvas(a.w, a.h)
    for y in range(a.h):
        for x in range(a.w):
            out.px[y][x] = (a if (x + y) % 2 == 0 else b).px[y][x]
    return out


# Bits that rise from a laptop.
BIT_ONE = S("""
    .b
    bb
    .b
    .b
""")
BIT_ZERO = S("""
    bbb
    b.b
    b.b
    bbb
""")
