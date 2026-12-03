"""Every animation of the skin: its frames, made of poses and effects (effects.py), and its timing.

The states `away`, `arrive` and `leave` are what a face draws at a place where the Mindform is not, and as it comes
and goes: its empty chair, with what it works with left by it (`WORK`), and its coming and going in sparkles. The
states `lifted`, `land` and `walk` are what a face plays as it is moved: picked up and dragged, put down, walking;
`peek`, `peek_top`, `pop` and `pop_top` what it plays tucked in at an edge of the screen, and jumping out from there.

`build(c)` gives them for a character `c`, in the order of skin.json: slime.py (the default skin) or a
figure.Figure drawn from a spec (on the skeleton of chibi.py). A character has `draw(pose)`, `head_at(pose)`, `layer()`, `broom_hand_x(x)` and
`GROUND`; `WORK` (default "broom") names what it does while awake, `GAIT` (default "step"; the slime "scoot") how it
walks, `LIFT` (default 0) how many pixels higher than chibi.HEAD_AT its head sits (negative: lower), and `PEEK` and `HAND`
(defaults: a figure's) where it is cut and gripping at an edge, and the colours of its hands.
"""

import effects as fx
import palette as pal
from effects import Fx
from pix import CLEAR, Canvas, sprite


class Anim:
    def __init__(self, group, name, frames, fps=None, durations=None, loop=True, seconds=None, doc=None):
        self.group = group              # "states", "expressions" or "reactions"
        self.name = name
        self.frames = frames            # canvases of the size of one cell
        self.fps = fps
        self.durations = durations      # milliseconds per frame, instead of fps
        self.loop = loop
        self.seconds = seconds          # expressions: how long it shows
        self.doc = doc                  # expressions: when it fits, for the Mindform
        if durations is not None and len(durations) != len(frames):
            raise ValueError(f"{name}: {len(durations)} durations for {len(frames)} frames")

    @property
    def file(self):
        return self.name.replace("@", "-") + ".png"


def frame(c, pose=None, *effects):
    return fx.add(c.draw(pose), lifted(c, effects, pose))


def lifted(c, effects, pose=None):
    """Effects of a character whose head stands higher than chibi.HEAD_AT (longer legs) move up with it, but not out of
    the cell, and those of a character whose top is lower (the slime) come down; those on the ground, and those of a
    character sitting, stay."""
    lift = getattr(c, "LIFT", 0)
    if not lift or (pose or {}).get("sit"):
        return effects
    return [Fx(e.art, e.x, max(2, e.y - lift) if e.y < 40 else e.y, e.alpha, e.outline) for e in effects]


def on_face(c, pose, art, x, y):
    """An effect placed in the head of a pose (a tear on a cheek), without an outline. Effects are lifted by
    frame(); this one is placed from the head that is already lifted, so it is lowered by as much first."""
    hx, hy = c.head_at(pose)
    lift = 0 if (pose or {}).get("sit") else getattr(c, "LIFT", 0)
    return Fx(art, hx + x, hy + y + lift, outline=False)


# --- states ----------------------------------------------------------------------------------------------------------

def idle(c):
    # One breath is four frames: the head sinks, the body follows, the head rises, the body follows.
    breath = [dict(bob=0, head=(0, 0)), dict(bob=0, head=(0, 1)), dict(bob=1, head=(0, 0)), dict(bob=1, head=(0, -1))]
    poses = breath + breath[:2] + [dict(breath[2], eyes="closed"), breath[2], breath[3]]
    times = [520, 280, 520, 280, 520, 280, 120, 400, 280]
    return Anim("states", "idle", [frame(c, p) for p in poses], durations=times)


BROOM = dict(arm_l="hold_low", arm_r="hold_high")


def sweeping(c, foot_x, **more):
    """A pose with the broom, its head on the ground at foot_x; the lower hand follows the stick."""
    slide = c.broom_hand_x(foot_x) - c.broom_hand_x(16)
    return dict(BROOM, broom=foot_x, arm_l_by=(slide, 0), **more)


def sweeping_anim(c):
    frames = [
        frame(c, sweeping(c, 19)),
        frame(c, sweeping(c, 16, bob=1)),
        frame(c, sweeping(c, 13, bob=1), Fx(fx.PUFF_SMALL, 5, 51, outline=False)),
        frame(c, sweeping(c, 13), Fx(fx.PUFF, 2, 48, outline=False)),
        frame(c, sweeping(c, 16), Fx(fx.PUFF, 1, 45, alpha=0.5, outline=False)),
        frame(c, sweeping(c, 19)),
    ]
    return Anim("states", "awake", frames, durations=[160, 100, 110, 160, 130, 130])


# A figure that does not sweep holds a book or a laptop instead (figure.py draws the prop of a pose).
HOLD = dict(arm_l="front", arm_r="front")


def reading(c):
    turn = [0, 0, 0, 1, 2, 3]
    eyes = ["half", "half", "closed", "half", "half", "half"]
    frames = [frame(c, dict(HOLD, eyes=e, prop=("book", t), bob=1 if i in (1, 2) else 0)) for i, (t, e) in
              enumerate(zip(turn, eyes))]
    return Anim("states", "awake", frames, durations=[600, 400, 120, 140, 140, 400])


def typing(c):
    bits = [
        [Fx(fx.BIT_ONE, 43, 30)],
        [Fx(fx.BIT_ONE, 44, 26), Fx(fx.BIT_ZERO, 8, 31)],
        [Fx(fx.BIT_ONE, 44, 22, alpha=0.6), Fx(fx.BIT_ZERO, 8, 27)],
        [Fx(fx.BIT_ZERO, 43, 30), Fx(fx.BIT_ZERO, 7, 23, alpha=0.6)],
        [Fx(fx.BIT_ZERO, 44, 26), Fx(fx.BIT_ONE, 9, 31)],
        [Fx(fx.BIT_ZERO, 44, 22, alpha=0.6), Fx(fx.BIT_ONE, 9, 27)],
    ]
    frames = []
    for i in range(6):
        tap = (0, -1) if i % 2 == 0 else (0, 0)
        pose = dict(HOLD, eyes="half", prop=("laptop", i % 3), arm_l_by=tap, arm_r_by=(0, -1 - tap[1]))
        frames.append(frame(c, pose, *bits[i]))
    return Anim("states", "awake", frames, fps=6)


def work(c):
    return getattr(c, "WORK", "broom")


def working(c, **more):
    """The pose a character is in while it works, at rest: petted and talking while awake start from it."""
    if work(c) == "broom":
        return sweeping(c, 16, **more)
    return dict(HOLD, prop=(work(c), 0), **more)


def awake(c):
    return {"broom": sweeping_anim, "book": reading, "laptop": typing}[work(c)](c)


ASLEEP = dict(sit=True, eyes="closed", mouth="dot", arm_l="front", arm_r="front")


def zzz(step):
    """The Z's that drift up from a sleeper; two steps alternate."""
    if step % 2 == 0:
        return [Fx(fx.Z_SMALL, 42, 20), Fx(fx.Z_MID, 45, 13), Fx(fx.Z_BIG, 47, 4, alpha=0.75)]
    return [Fx(fx.Z_SMALL, 43, 17), Fx(fx.Z_MID, 46, 9), Fx(fx.Z_BIG, 48, 2, alpha=0.4)]


def dreaming(c):
    nods = [0, 0, 1, 1]
    frames = [frame(c, dict(ASLEEP, head=(0, nod)), *zzz(i)) for i, nod in enumerate(nods)]
    return Anim("states", "dreaming", frames, fps=2)


def birth(c):
    asleep = dict(eyes="closed")
    light = fx.glow(c.draw(asleep))
    centre = (28, 30)

    def spark(art, x, y, alpha=1.0):
        return Fx(art, x - art.w // 2, y - art.h // 2, alpha)

    ring_a = [spark(fx.SPARK_SMALL, 9, 14), spark(fx.SPARK_TINY, 47, 9), spark(fx.SPARK_TINY, 8, 40),
              spark(fx.SPARK_SMALL, 48, 36)]
    ring_b = [spark(fx.SPARK_TINY, 9, 14), spark(fx.SPARK_SMALL, 47, 9), spark(fx.SPARK_SMALL, 8, 40),
              spark(fx.SPARK_TINY, 48, 36)]
    frames = [
        fx.add(c.layer(), [spark(fx.SPARK_TINY, *centre)]),
        fx.add(c.layer(), [spark(fx.SPARK, *centre), spark(fx.SPARK_DOT, 20, 22), spark(fx.SPARK_DOT, 37, 39)]),
        fx.add(fx.faded(light.copy(), 0.5), [spark(fx.SPARK, *centre)] + ring_a),
        fx.add(light.copy(), ring_b),
        fx.add(fx.dither(light, c.draw(asleep)), ring_a),
        frame(c, asleep, *ring_b),
        frame(c, dict(eyes="half"), *ring_a),
        frame(c, dict(eyes="happy", mouth="open", arm_l="up", arm_r="up", blush=1), *ring_b),
        frame(c, dict(mouth="grin", blush=1), spark(fx.SPARK_TINY, 47, 9), spark(fx.SPARK_TINY, 8, 40)),
    ]
    return Anim("states", "birth", frames, durations=[130, 130, 140, 140, 140, 240, 200, 700, 900], loop=False)


GONE = dict(eyes="closed", mouth="dot", arm_l="front", arm_r="front", head=(0, 1))


def waiting_dots(count):
    return [Fx(fx.DOT, 42 + 4 * i, 5, alpha=0.9) for i in range(count)]


def offline(c):
    frames = [fx.add(fx.ghost(c.draw(GONE)), waiting_dots(n)) for n in (0, 1, 2, 3)]
    return Anim("states", "offline", frames, durations=[700, 500, 500, 900])


# --- where it is not, and coming and going -------------------------------------------------------------------------

CELL = (56, 56)
CHAIR_NOTE = (28, 19)   # above the chair's crest: where a face pins the line that says where it is (skin.json `note`)


def chair():
    """Its chair, empty: a small wooden ladder-back chair with a lilac cushion, standing on the ground."""
    wood, dark = pal.WOOD, pal.WOOD_DARK
    out = Canvas(*CELL)
    out.rect(20, 41, 1, 8, dark).rect(35, 41, 1, 8, dark)  # the back legs, behind
    # the backrest: two posts, a crest a little arched, two rails
    out.rect(19, 22, 2, 19, wood).rect(20, 22, 1, 19, dark)
    out.rect(35, 22, 2, 19, wood).rect(36, 22, 1, 19, dark)
    out.rect(19, 21, 18, 3, wood).rect(22, 20, 12, 1, wood).rect(21, 23, 14, 1, dark)
    for y in (27, 31):
        out.rect(21, y, 14, 2, wood).rect(21, y + 1, 14, 1, dark)
    # the seat, its front edge in shade, and the cushion on it
    out.rect(16, 39, 24, 2, wood).rect(16, 41, 24, 1, dark)
    out.rect(20, 35, 16, 1, pal.LILAC).rect(19, 36, 18, 2, pal.LILAC).rect(19, 38, 18, 1, pal.LILAC_DARK)
    out.put(28, 36, pal.LILAC_DARK)  # its button
    # the front legs, and the rung between them
    out.rect(17, 42, 2, 12, wood).rect(18, 42, 1, 12, dark)
    out.rect(37, 42, 2, 12, wood).rect(38, 42, 1, 12, dark)
    out.rect(19, 48, 18, 1, dark)
    return out.outline(pal.OUTLINE)


def left_by(c):
    """What it works with, left by its chair: the broom leaning on it, the book or the laptop on the seat."""
    out = Canvas(*CELL)
    what = work(c)
    if what == "broom":
        import chibi
        out.line(44, 47, 40, 17, pal.WOOD)
        out.stamp(chibi.BROOM_HEAD, 40, 47)
    elif what == "book":
        out.rect(23, 33, 10, 3, pal.PINK).rect(23, 35, 10, 1, pal.PINK_DARK).rect(24, 34, 8, 1, pal.WHITE)
    else:  # a laptop, shut
        out.rect(21, 33, 14, 2, pal.GREY).rect(21, 33, 14, 1, pal.WHITE_SHADE).rect(27, 34, 2, 1, pal.LILAC)
    return out.outline(pal.OUTLINE)


def empty_chair(c, alpha=1.0):
    scene = Canvas(*CELL).stamp(chair()).stamp(left_by(c))
    return fx.faded(scene, alpha) if alpha < 1 else scene


def away(c):
    # Its chair, still; a mote of dust drifts in the light now and then.
    motes = [[], [Fx(fx.DOT_SMALL, 41, 12, alpha=0.7)], [Fx(fx.DOT_SMALL, 43, 10, alpha=0.5)], [Fx(fx.DOT_SMALL, 45, 9, alpha=0.3)]]
    frames = [fx.add(empty_chair(c), m) for m in motes]
    return Anim("states", "away", frames, durations=[2400, 400, 400, 400])


def spark(art, x, y, alpha=1.0):
    return Fx(art, x - art.w // 2, y - art.h // 2, alpha)


def gathering(step, cx=28, cy=30):
    """Sparkles at the place it comes to or goes from: wide apart (0), closer (1), at its heart (2)."""
    if step == 0:
        return [spark(fx.SPARK_TINY, cx - 18, cy - 14), spark(fx.SPARK_DOT, cx + 17, cy - 18), spark(fx.SPARK_TINY, cx + 19, cy + 8),
                spark(fx.SPARK_DOT, cx - 20, cy + 10)]
    if step == 1:
        return [spark(fx.SPARK_SMALL, cx - 10, cy - 8), spark(fx.SPARK_TINY, cx + 10, cy - 11), spark(fx.SPARK_TINY, cx + 11, cy + 6),
                spark(fx.SPARK_DOT, cx - 12, cy + 7)]
    return [spark(fx.SPARK, cx, cy), spark(fx.SPARK_DOT, cx - 7, cy - 6), spark(fx.SPARK_DOT, cx + 7, cy + 7)]


def arrive(c):
    # Where its chair stood, sparkles gather; it appears in light, takes its colours, bows a little, and smiles.
    bow = dict(eyes="closed", mouth="smile", head=(0, 2), bob=1, arm_l="front", arm_r="front")
    light = fx.glow(c.draw())
    frames = [
        fx.add(empty_chair(c, 0.6), gathering(0)),
        fx.add(empty_chair(c, 0.25), gathering(1)),
        fx.add(fx.faded(light.copy(), 0.5), gathering(2)),
        fx.add(fx.dither(light, c.draw(dict(eyes="closed"))), gathering(1)),
        frame(c, dict(eyes="half"), *gathering(0)[:2]),
        frame(c, bow),
        frame(c, dict(eyes="happy", mouth="grin", blush=1)),
    ]
    return Anim("states", "arrive", frames, durations=[150, 150, 140, 140, 220, 460, 560], loop=False)


def leave(c):
    # It waves, bows a little, and goes up in light and sparkles; its chair is there again where it stood.
    bye = dict(eyes="happy", mouth="open", blush=1)
    bow = dict(eyes="closed", mouth="smile", head=(0, 2), bob=1, arm_l="front", arm_r="front")
    light = fx.glow(c.draw(bow))
    frames = [
        frame(c, dict(bye, arm_r="up")),
        frame(c, dict(bye, arm_r="up2", bob=1)),
        frame(c, dict(bye, arm_r="up")),
        frame(c, bow),
        fx.add(fx.dither(c.draw(bow), light), gathering(0)[:2]),
        fx.add(fx.faded(light, 0.45), gathering(1)),
        fx.add(empty_chair(c, 0.35), gathering(2)),
        fx.add(empty_chair(c, 0.75), gathering(0)),
    ]
    return Anim("states", "leave", frames, durations=[200, 200, 200, 420, 130, 130, 150, 220], loop=False)


# --- picked up, put down, walking ----------------------------------------------------------------------------------

HANG = 8       # how high a character held up by the collar hangs, as far as the cell lets it


def hang_height(c, pose):
    """HANG, or less for a character whose head (with what is on it) leaves less room above it in the cell."""
    return max(1, min(HANG, c.draw(dict(pose, lift=1)).bounds()[1]))


def shadow(width):
    """Its shadow on the ground, while it is off it: a soft dark oval, `width` wide, on rows 52..53."""
    out = Canvas(width, 2)
    out.rect(1, 0, width - 2, 2, pal.OUTLINE).rect(0, 1, width, 1, pal.OUTLINE)
    return fx.faded(out, 0.3)


def held(c):
    # Picked up from behind by the collar: the shoulders come up round the head, the arms and legs hang, and it
    # swings a little under the hand, its feet kicking one after the other. The head stays where it is held.
    pose = dict(eyes="tight", mouth="wavy", blush=1, arm_l="dangle", arm_r="dangle", head=(0, 2))
    up = hang_height(c, pose)
    swing = [0, 1, 1, 0, -1, -1]
    low = max(0, min(2, up - 4))     # how far a kicking foot drops: the soles stay 4 pixels above the ground
    kick = [((0, low), (0, max(0, low - 1))), ((0, max(0, low - 1)), (0, low))]
    drop = fx.DROP.flipped()
    sweat = [[Fx(drop, 12, 9)], [Fx(drop, 11, 10)], [Fx(drop, 11, 11, alpha=0.6)], [], [], []]
    frames = []
    for i, s in enumerate(swing):
        (lx, ly), (rx, ry) = kick[i % 2]
        p = dict(pose, lift=up, shift=s, head=(-s, 2), legs=((lx + s, ly), (rx + s, ry)))
        under = Fx(shadow(18), 19 + s, c.GROUND - 1, outline=False)
        frames.append(frame(c, p, under, *sweat[i]))
    return Anim("states", "lifted", frames, durations=[240, 200, 240, 240, 200, 240])


def land(c):
    # Put down: it lands with its knees giving (a squash), dust puffs at its feet, and it stands up again.
    squash = dict(bob=2, head=(0, 1), eyes="tight", mouth="wavy", arm_l="dangle", arm_r="dangle")
    frames = [
        frame(c, squash, Fx(fx.PUFF_SMALL, 17, 51, outline=False), Fx(fx.PUFF_SMALL, 36, 51, outline=False)),
        frame(c, dict(bob=1, eyes="closed", head=(0, 1)), Fx(fx.PUFF, 12, 49, outline=False),
              Fx(fx.PUFF, 39, 49, outline=False)),
        frame(c, dict(head=(0, -1), eyes="half"), Fx(fx.PUFF_SMALL, 9, 48, alpha=0.5, outline=False),
              Fx(fx.PUFF_SMALL, 44, 48, alpha=0.5, outline=False)),
        frame(c, {}),
    ]
    return Anim("states", "land", frames, durations=[90, 130, 150, 260], loop=False)


def walk(c):
    """Walking to the right of the picture (a face mirrors it to walk left), on the spot: the face goes along."""
    return {"step": stepping, "scoot": scooting}[getattr(c, "GAIT", "step")](c)


def stepping(c):
    # A step with each foot: the foot lifts and goes forward (to the right), the body rises over it and leans the
    # way it goes, the other arm swings forward; dust behind the foot that pushes off. The head turned that way.
    def step(legs=((0, 0), (0, 0)), **more):
        (lx, ly), (rx, ry) = legs
        return dict(dict(head=(1, 0), face=(2, 0), shift=1, legs=((lx - 1, ly), (rx - 1, ry))), **more)

    left = dict(arm_l_by=(-1, 0), arm_r="swing")       # the left foot forward, the right arm
    right = dict(arm_l="swing", arm_r_by=(1, 0))       # and the other way about
    down = step(bob=1)
    frames = [
        frame(c, down),
        frame(c, step(((1, -2), (-1, 0)), **left), Fx(fx.PUFF_SMALL, 16, 51, outline=False)),
        frame(c, step(((1, -1), (-1, 0)), **left), Fx(fx.PUFF_SMALL, 14, 50, alpha=0.5, outline=False)),
        frame(c, down),
        frame(c, step(((-1, 0), (1, -2)), **right), Fx(fx.PUFF_SMALL, 16, 51, outline=False)),
        frame(c, step(((-1, 0), (1, -1)), **right), Fx(fx.PUFF_SMALL, 14, 50, alpha=0.5, outline=False)),
    ]
    return Anim("states", "walk", frames, durations=[130, 140, 120, 130, 140, 120])


def scooting(c):
    # No legs: it gathers itself to the right, stretches forward, and its back end follows; dust behind it.
    ahead = dict(face=(3, 0))
    frames = [
        frame(c, dict(ahead, head=(1, 0))),
        frame(c, dict(ahead, bob=1, head=(2, 1))),
        frame(c, dict(ahead, bob=1, head=(3, 1))),
        frame(c, dict(ahead, head=(3, -2)), Fx(fx.PUFF_SMALL, 11, 51, outline=False)),
        frame(c, dict(ahead, head=(2, -1)), Fx(fx.PUFF, 7, 49, alpha=0.6, outline=False)),
        frame(c, dict(ahead, head=(1, 0))),
    ]
    return Anim("states", "walk", frames, durations=[130, 120, 120, 150, 140, 130])


# --- tucked at an edge of the screen ---------------------------------------------------------------------------------
# `peek` is drawn for the left edge of the screen: the edge is the first column of the cell that is drawn (x = 1), the
# head comes out from behind it, cut along it, and two small hands grip it. A face mirrors it for the right edge and
# places the cell so that its drawn part is flush with the edge. `peek_top` is the top edge: the lower half of the
# head below it, a hand on each side. `pop` and `pop_top` jump out from there: they begin as the peek and end as the
# figure standing, so a face plays them where the figure stands when it is out (and backwards to tuck it in).

# Where the cut runs, from the corner of the head (head_at): `cut` the column of the edge for `peek` (the face turned
# toward the screen shows its far eye), `chin` the last row kept (None: down to the ground), `top` the first row
# kept for `peek_top`, and the rows of the two hands on the edge for `peek` and the columns for `peek_top`.
PEEK = {"cut": 12, "chin": 23, "top": 10, "hands": (5, 22), "sides": (-3, 25)}
PEEK_FACE = (1, 0)     # the face turned that far toward the screen, out of the edge

# A hand gripping an edge from behind it: the fingers curl over to this side of it. For the left edge: the edge on
# the left of the sprite, the fingers pointing right; turned for the top edge.
HAND = """
    SSSS.
    ssssS
    SSSS.
    sssSS
    SSSs.
"""


def peek_of(c):
    return getattr(c, "PEEK", PEEK)


def hand(c, top=False):
    light, shade = getattr(c, "HAND", (pal.SKIN, pal.SKIN_SHADE))
    art = sprite(HAND, {".": CLEAR, "S": light, "s": shade})
    if top:  # turned: the edge above, the fingers pointing down
        turned = Canvas(art.h, art.w)
        for y in range(art.h):
            for x in range(art.w):
                turned.put(y, x, art.px[y][x])
        art = turned
    return art


def kept(canvas, x0=0, y0=0, x1=None, y1=None):
    """Only what is inside (x0..x1, y0..y1), both included: the rest is cleared."""
    x1 = canvas.w - 1 if x1 is None else x1
    y1 = canvas.h - 1 if y1 is None else y1
    out = Canvas(canvas.w, canvas.h)
    for y in range(max(0, y0), min(canvas.h - 1, y1) + 1):
        for x in range(max(0, x0), min(canvas.w - 1, x1) + 1):
            out.px[y][x] = canvas.px[y][x]
    return out


def peeking(c, pose=None, out=0):
    """The left peek of a pose: the head (and what is in front of it) right of the cut, moved to the edge, with the
    two hands on the edge. `out`: the head leans this many pixels further out."""
    p = dict(dict(face=PEEK_FACE), **(pose or {}))
    head = p.get("head", (0, 0))
    k = peek_of(c)
    hx, hy = c.head_at(dict(p, head=(0, 0)))
    cut = hx + k["cut"]
    chin = None if k["chin"] is None else hy + head[1] + k["chin"]
    body = kept(c.draw(dict(p, head=(head[0] + out, head[1]))), cut, 0, None, chin)
    frame = Canvas(*CELL).stamp(body, 1 - cut, 0)
    hands = Canvas(*CELL)
    for row in k["hands"]:
        hands.stamp(hand(c), 1, hy + row)
    frame.stamp(kept(hands.outline(pal.OUTLINE), 1))
    return frame


def peeking_top(c, pose=None, out=0):
    """The top peek of a pose: the head below the cut, moved up to the edge, a hand on each side of it."""
    p = dict(pose or {})
    head = p.get("head", (0, 0))
    k = peek_of(c)
    hx, hy = c.head_at(dict(p, head=(0, 0)))
    top = hy + k["top"]
    chin = None if k["chin"] is None else hy + head[1] + out + k["chin"]
    body = kept(c.draw(dict(p, head=(head[0], head[1] + out))), 0, top, None, chin)
    frame = Canvas(*CELL).stamp(body, 0, 1 - top)
    hands = Canvas(*CELL)
    for col in k["sides"]:
        hands.stamp(hand(c, top=True), hx + col, 1)
    frame.stamp(kept(hands.outline(pal.OUTLINE), 0, 1))
    return frame


def peek(c):
    # It looks out from behind the edge, holding on; now and then it blinks, and leans a little further out.
    frames = [
        peeking(c),
        peeking(c, dict(eyes="closed")),
        peeking(c),
        peeking(c, dict(head=(0, 1))),
        peeking(c, dict(head=(0, 1), eyes="up")),
        peeking(c, dict(head=(0, 1))),
    ]
    return Anim("states", "peek", frames, durations=[1600, 130, 900, 300, 900, 300])


def peek_top(c):
    frames = [
        peeking_top(c),
        peeking_top(c, dict(eyes="closed")),
        peeking_top(c),
        peeking_top(c, out=1),
        peeking_top(c, dict(face=(-1, 0)), out=1),
        peeking_top(c, dict(face=(1, 0)), out=1),
    ]
    return Anim("states", "peek_top", frames, durations=[1600, 130, 900, 300, 700, 700])


JUMP = dict(eyes="happy", mouth="open", blush=1, arm_l="up", arm_r="up")


def airborne(c, pose, up):
    """A pose held `up` pixels off the ground, or as far as the cell leaves room above it; moved to the left by its
    `shift` as far as there is room on that side."""
    x0, y0, _, _ = c.draw(dict(pose, shift=0)).bounds()
    return dict(pose, lift=max(0, min(up, y0 - 1)), shift=max(pose.get("shift", 0), 1 - x0))


def pop(c):
    # Out from behind the left edge: it leans out, springs to the right through the air, lands, and stands.
    frames = [
        peeking(c, dict(eyes="wide", head=(0, -1))),
        frame(c, airborne(c, dict(JUMP, shift=-9, legs=((0, -1), (1, 0))), 5)),
        frame(c, airborne(c, dict(JUMP, shift=-4, arm_l="up2", arm_r="up2", legs=((0, -1), (1, 0))), 6)),
        frame(c, dict(bob=2, head=(0, 1), eyes="tight", mouth="grin", arm_l="dangle", arm_r="dangle"),
              Fx(fx.PUFF_SMALL, 15, 51, outline=False), Fx(fx.PUFF_SMALL, 38, 51, outline=False)),
        frame(c, dict(eyes="happy", mouth="grin", blush=1)),
        frame(c, {}),
    ]
    return Anim("states", "pop", frames, durations=[90, 90, 90, 110, 280, 120], loop=False)


def pop_top(c):
    # Out from behind the top edge: it lets go and drops, lands, and stands.
    frames = [
        peeking_top(c, dict(eyes="wide"), out=1),
        frame(c, airborne(c, dict(JUMP, eyes="wide", mouth="oh", legs=((0, 1), (0, 1))), HANG)),
        frame(c, airborne(c, dict(JUMP, eyes="wide", mouth="oh", arm_l="up2", arm_r="up2"), 3)),
        frame(c, dict(bob=2, head=(0, 1), eyes="tight", mouth="grin", arm_l="dangle", arm_r="dangle")),
        frame(c, dict(eyes="happy", mouth="grin", blush=1)),
        frame(c, {}),
    ]
    return Anim("states", "pop_top", frames, durations=[90, 90, 90, 110, 280, 120], loop=False)


# --- expressions -----------------------------------------------------------------------------------------------------

def happy(c):
    joy = dict(eyes="happy", mouth="open", blush=1, arm_l="up", arm_r="up")
    a = [Fx(fx.SPARK_SMALL, 45, 3), Fx(fx.SPARK_TINY, 5, 10)]
    b = [Fx(fx.SPARK_TINY, 46, 4), Fx(fx.SPARK_SMALL, 4, 9), Fx(fx.SPARK_DOT, 50, 14)]
    frames = [
        frame(c, dict(joy, bob=1), *a),
        frame(c, dict(joy, arm_l_by=(0, -1), arm_r_by=(0, -1)), *a),
        frame(c, dict(joy, head=(0, -1), arm_l_by=(0, -1), arm_r_by=(0, -1)), *b),
        frame(c, dict(joy), *b),
    ]
    return Anim("expressions", "happy", frames, fps=7, seconds=3, doc="开心、事情顺利的时候")


def shy(c):
    coy = dict(eyes="tight", mouth="wavy", blush=2, arm_l="front", arm_r="front")
    sway = [(-1, 1), (0, 1), (1, 1), (0, 1)]
    drop, mirrored = fx.DROP, fx.DROP.flipped()
    sweat = [
        [Fx(drop, 43, 9)],
        [Fx(drop, 45, 7), Fx(mirrored, 10, 10)],
        [Fx(drop, 47, 6, alpha=0.6), Fx(mirrored, 8, 8)],
        [Fx(mirrored, 6, 7, alpha=0.6)],
    ]
    frames = [frame(c, dict(coy, head=by), *sweat[i]) for i, by in enumerate(sway)]
    return Anim("expressions", "shy", frames, fps=4, seconds=4, doc="害羞、被夸奖、不好意思的时候")


def sad(c):
    low = dict(eyes="sad", mouth="frown", head=(0, 1), bob=1)
    gloom, lower = Fx(fx.GLOOM, 8, 7, outline=False), Fx(fx.GLOOM, 8, 8, outline=False)
    frames = [
        frame(c, low, gloom),
        frame(c, low, gloom, on_face(c, low, fx.TEAR, 17, 19)),
        frame(c, low, lower, on_face(c, low, fx.TEAR, 17, 20)),
        frame(c, low, lower, on_face(c, low, fx.TEAR, 17, 21)),
    ]
    return Anim("expressions", "sad", frames, fps=3, seconds=4, doc="难过、失落、事情没做好的时候")


def angry(c):
    cross = dict(eyes="angry", mouth="pout", blush=1, arm_l="hip", arm_r="hip")
    big, small = Fx(fx.ANGER, 43, 6), Fx(fx.ANGER_SMALL, 44, 7)
    frames = [
        frame(c, dict(cross, head=(0, 0)), big),
        frame(c, dict(cross, head=(1, 0)), big),
        frame(c, dict(cross, head=(0, 0)), small),
        frame(c, dict(cross, head=(-1, 0)), small),
    ]
    return Anim("expressions", "angry", frames, fps=8, seconds=3, doc="生气、不满、被惹恼的时候")


def surprised(c):
    gasp = dict(eyes="wide", mouth="oh")
    mark = Fx(fx.EXCLAIM, 45, 2)
    frames = [
        frame(c, dict(gasp, head=(0, -1))),
        frame(c, dict(gasp, head=(0, -2), arm_l_by=(-1, -1), arm_r_by=(1, -1)), mark),
        frame(c, dict(gasp, head=(0, -1), arm_l_by=(-1, 0), arm_r_by=(1, 0)), mark),
        frame(c, gasp, Fx(fx.EXCLAIM, 45, 3)),
        frame(c, gasp, mark),
    ]
    return Anim("expressions", "surprised", frames, durations=[70, 100, 120, 600, 600], seconds=3,
                doc="惊讶、没想到的时候")


def thinking(c):
    pond = dict(eyes="up", mouth="dot", arm_r="chin")
    one, two = Fx(fx.DOT_SMALL, 43, 14), Fx(fx.DOT, 45, 10)
    frames = [
        frame(c, pond, one),
        frame(c, pond, one, two),
        frame(c, pond, one, two, Fx(fx.QUESTION, 48, 2)),
        frame(c, dict(pond, head=(0, 1)), one, two, Fx(fx.QUESTION, 48, 3)),
    ]
    return Anim("expressions", "thinking", frames, durations=[350, 350, 600, 600], seconds=5,
                doc="思考、琢磨、还没想明白的时候")


def love(c):
    fond = dict(eyes="heart", mouth="grin", blush=1, arm_l="front", arm_r="front")
    frames = []
    for i in range(6):
        up = i * 3
        other = ((i + 3) % 6) * 3
        hearts = [
            Fx(fx.HEART if i < 4 else fx.HEART_SMALL, 43 + i % 2, 18 - up, alpha=1.0 if i < 5 else 0.5),
            Fx(fx.HEART_SMALL if (i + 3) % 6 < 4 else fx.HEART_TINY, 5 - i % 2, 20 - other,
               alpha=1.0 if (i + 3) % 6 < 5 else 0.5),
        ]
        frames.append(frame(c, dict(fond, bob=1 if i in (1, 2) else 0), *hearts))
    return Anim("expressions", "love", frames, fps=6, seconds=4, doc="喜欢、被打动、想表达爱意的时候")


def sleepy(c):
    hand = dict(arm_l="chin", arm_l_by=(1, -1))
    drowsy = dict(eyes="half")
    yawn = dict(hand, eyes="closed", mouth="wide", head=(0, -1))
    frames = [
        frame(c, drowsy),
        frame(c, dict(hand, eyes="closed", mouth="say")),
        frame(c, yawn, on_face(c, yawn, fx.TEAR, 20, 17)),
        frame(c, dict(hand, eyes="closed", mouth="say"), on_face(c, hand, fx.TEAR, 20, 18)),
        frame(c, dict(drowsy, head=(0, 1)), Fx(fx.Z_SMALL, 42, 12)),
        frame(c, dict(eyes="closed", head=(0, 2), bob=1), Fx(fx.Z_SMALL, 43, 10), Fx(fx.Z_MID, 46, 4)),
    ]
    return Anim("expressions", "sleepy", frames, durations=[500, 250, 700, 250, 450, 600], seconds=5,
                doc="困了、累了、想休息的时候")


def proud(c):
    smug = dict(eyes="closed", mouth="grin", arm_l="hip", arm_r="hip", head=(0, -1))
    a = [Fx(fx.SPARK, 43, 5), Fx(fx.SPARK_TINY, 7, 14)]
    b = [Fx(fx.SPARK_SMALL, 44, 6), Fx(fx.SPARK_SMALL, 6, 13)]
    frames = [
        frame(c, smug, *a),
        frame(c, smug, *b),
        frame(c, dict(smug, bob=1, head=(0, -2)), *a),
        frame(c, dict(smug, bob=1, head=(0, -2)), *b),
    ]
    return Anim("expressions", "proud", frames, fps=5, seconds=4, doc="得意、自豪、做成了一件事的时候")


def wave(c):
    hello = dict(eyes="happy", mouth="open", blush=1)
    frames = [
        frame(c, dict(hello, arm_r="up")),
        frame(c, dict(hello, arm_r="up2", bob=1)),
        frame(c, dict(hello, arm_r="up")),
        frame(c, dict(hello, arm_r="up2")),
    ]
    return Anim("expressions", "wave", frames, fps=6, seconds=3, doc="打招呼、问好、道别的时候")


# --- reactions -------------------------------------------------------------------------------------------------------

def stroked(c, pose, mark, x, y):
    """Being stroked: the head is pressed down and comes back, and a small mark rises beside it."""
    press = [1, 2, 2, 1]
    frames = []
    for i, down in enumerate(press):
        head = pose.get("head", (0, 0))
        p = dict(pose, head=(head[0], head[1] + down))
        frames.append(frame(c, p, Fx(mark, x + i % 2, y - 2 * i, alpha=1.0 if i < 3 else 0.6)))
    return frames


PETTED = dict(eyes="happy", mouth="grin", blush=1)


def petted(c):
    return Anim("reactions", "petted", stroked(c, dict(PETTED, bob=1), fx.HEART_SMALL, 43, 14), fps=8)


def petted_awake(c):
    return Anim("reactions", "petted@awake", stroked(c, working(c, **PETTED), fx.HEART_SMALL, 5, 14), fps=8)


def petted_dreaming(c):
    pose = dict(ASLEEP, mouth="grin", blush=1)
    return Anim("reactions", "petted@dreaming", stroked(c, pose, fx.NOTE, 43, 22), fps=4)


def petted_offline(c):
    frames = [fx.ghost(c.draw(dict(GONE, head=(0, 1 + down)))) for down in (0, 1)]
    return Anim("reactions", "petted@offline", frames, fps=3)


TALK = ["smile", "say", "oh", "say"]


def talk(c):
    return Anim("reactions", "talk", [frame(c, dict(mouth=m)) for m in TALK], fps=8)


def talk_awake(c):
    return Anim("reactions", "talk@awake", [frame(c, working(c, mouth=m)) for m in TALK], fps=8)


def talk_dreaming(c):
    mouths = ["dot", "say", "dot", "say"]
    frames = [frame(c, dict(ASLEEP, mouth=m), *zzz(i // 2)) for i, m in enumerate(mouths)]
    return Anim("reactions", "talk@dreaming", frames, fps=4)


MAKERS = [
    idle, awake, dreaming, birth, offline, away, arrive, leave, held, land, walk, peek, peek_top, pop, pop_top,
    happy, shy, sad, angry, surprised, thinking, love, sleepy, proud, wave,
    petted, petted_awake, petted_dreaming, petted_offline, talk, talk_awake, talk_dreaming,
]


def build(c):
    return [make(c) for make in MAKERS]
