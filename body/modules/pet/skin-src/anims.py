"""Every animation of the skin: its frames, made of poses (chibi.py) and effects (effects.py), and its timing.

`ALL` is the list make.py writes out, in the order of skin.json.
"""

import effects as fx
import chibi
from effects import Fx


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


def frame(pose=None, *effects):
    return fx.add(chibi.draw(pose), effects)


def on_face(pose, art, x, y):
    """An effect placed in the head of a pose (a tear on a cheek), without an outline."""
    hx, hy = chibi.head_at(pose)
    return Fx(art, hx + x, hy + y, outline=False)


# --- states ----------------------------------------------------------------------------------------------------------

def idle():
    # One breath is four frames: the head sinks, the body follows, the head rises, the body follows.
    breath = [dict(bob=0, head=(0, 0)), dict(bob=0, head=(0, 1)), dict(bob=1, head=(0, 0)), dict(bob=1, head=(0, -1))]
    poses = breath + breath[:2] + [dict(breath[2], eyes="closed"), breath[2], breath[3]]
    times = [520, 280, 520, 280, 520, 280, 120, 400, 280]
    return Anim("states", "idle", [frame(p) for p in poses], durations=times)


BROOM = dict(arm_l="hold_low", arm_r="hold_high")


def sweeping(foot_x, **more):
    """A pose with the broom, its head on the ground at foot_x; the lower hand follows the stick."""
    slide = chibi.broom_hand_x(foot_x) - chibi.broom_hand_x(16)
    return dict(BROOM, broom=foot_x, arm_l_by=(slide, 0), **more)


def awake():
    frames = [
        frame(sweeping(19)),
        frame(sweeping(16, bob=1)),
        frame(sweeping(13, bob=1), Fx(fx.PUFF_SMALL, 5, 51, outline=False)),
        frame(sweeping(13), Fx(fx.PUFF, 2, 48, outline=False)),
        frame(sweeping(16), Fx(fx.PUFF, 1, 45, alpha=0.5, outline=False)),
        frame(sweeping(19)),
    ]
    return Anim("states", "awake", frames, durations=[160, 100, 110, 160, 130, 130])


ASLEEP = dict(sit=True, eyes="closed", mouth="dot", arm_l="front", arm_r="front")


def zzz(step):
    """The Z's that drift up from a sleeper; two steps alternate."""
    if step % 2 == 0:
        return [Fx(fx.Z_SMALL, 42, 20), Fx(fx.Z_MID, 45, 13), Fx(fx.Z_BIG, 47, 4, alpha=0.75)]
    return [Fx(fx.Z_SMALL, 43, 17), Fx(fx.Z_MID, 46, 9), Fx(fx.Z_BIG, 48, 2, alpha=0.4)]


def dreaming():
    nods = [0, 0, 1, 1]
    frames = [frame(dict(ASLEEP, head=(0, nod)), *zzz(i)) for i, nod in enumerate(nods)]
    return Anim("states", "dreaming", frames, fps=2)


def birth():
    asleep = dict(eyes="closed")
    light = fx.glow(chibi.draw(asleep))
    centre = (28, 30)

    def spark(art, x, y, alpha=1.0):
        return Fx(art, x - art.w // 2, y - art.h // 2, alpha)

    ring_a = [spark(fx.SPARK_SMALL, 9, 14), spark(fx.SPARK_TINY, 47, 9), spark(fx.SPARK_TINY, 8, 40),
              spark(fx.SPARK_SMALL, 48, 36)]
    ring_b = [spark(fx.SPARK_TINY, 9, 14), spark(fx.SPARK_SMALL, 47, 9), spark(fx.SPARK_SMALL, 8, 40),
              spark(fx.SPARK_TINY, 48, 36)]
    frames = [
        fx.add(chibi.layer(), [spark(fx.SPARK_TINY, *centre)]),
        fx.add(chibi.layer(), [spark(fx.SPARK, *centre), spark(fx.SPARK_DOT, 20, 22), spark(fx.SPARK_DOT, 37, 39)]),
        fx.add(fx.faded(light.copy(), 0.5), [spark(fx.SPARK, *centre)] + ring_a),
        fx.add(light.copy(), ring_b),
        fx.add(fx.dither(light, chibi.draw(asleep)), ring_a),
        frame(asleep, *ring_b),
        frame(dict(eyes="half"), *ring_a),
        frame(dict(eyes="happy", mouth="open", arm_l="up", arm_r="up", blush=1), *ring_b),
        frame(dict(mouth="grin", blush=1), spark(fx.SPARK_TINY, 47, 9), spark(fx.SPARK_TINY, 8, 40)),
    ]
    return Anim("states", "birth", frames, durations=[130, 130, 140, 140, 140, 240, 200, 700, 900], loop=False)


GONE = dict(eyes="closed", mouth="dot", arm_l="front", arm_r="front", head=(0, 1))


def waiting_dots(count):
    return [Fx(fx.DOT, 42 + 4 * i, 5, alpha=0.9) for i in range(count)]


def offline():
    frames = [fx.add(fx.ghost(chibi.draw(GONE)), waiting_dots(n)) for n in (0, 1, 2, 3)]
    return Anim("states", "offline", frames, durations=[700, 500, 500, 900])


# --- expressions -----------------------------------------------------------------------------------------------------

def happy():
    joy = dict(eyes="happy", mouth="open", blush=1, arm_l="up", arm_r="up")
    a = [Fx(fx.SPARK_SMALL, 45, 3), Fx(fx.SPARK_TINY, 5, 10)]
    b = [Fx(fx.SPARK_TINY, 46, 4), Fx(fx.SPARK_SMALL, 4, 9), Fx(fx.SPARK_DOT, 50, 14)]
    frames = [
        frame(dict(joy, bob=1), *a),
        frame(dict(joy, arm_l_by=(0, -1), arm_r_by=(0, -1)), *a),
        frame(dict(joy, head=(0, -1), arm_l_by=(0, -1), arm_r_by=(0, -1)), *b),
        frame(dict(joy), *b),
    ]
    return Anim("expressions", "happy", frames, fps=7, seconds=3, doc="开心、事情顺利的时候")


def shy():
    coy = dict(eyes="tight", mouth="wavy", blush=2, arm_l="front", arm_r="front")
    sway = [(-1, 1), (0, 1), (1, 1), (0, 1)]
    drop, mirrored = fx.DROP, fx.DROP.flipped()
    sweat = [
        [Fx(drop, 43, 9)],
        [Fx(drop, 45, 7), Fx(mirrored, 10, 10)],
        [Fx(drop, 47, 6, alpha=0.6), Fx(mirrored, 8, 8)],
        [Fx(mirrored, 6, 7, alpha=0.6)],
    ]
    frames = [frame(dict(coy, head=by), *sweat[i]) for i, by in enumerate(sway)]
    return Anim("expressions", "shy", frames, fps=4, seconds=4, doc="害羞、被夸奖、不好意思的时候")


def sad():
    low = dict(eyes="sad", mouth="frown", head=(0, 1), bob=1)
    gloom, lower = Fx(fx.GLOOM, 8, 7, outline=False), Fx(fx.GLOOM, 8, 8, outline=False)
    frames = [
        frame(low, gloom),
        frame(low, gloom, on_face(low, fx.TEAR, 17, 19)),
        frame(low, lower, on_face(low, fx.TEAR, 17, 20)),
        frame(low, lower, on_face(low, fx.TEAR, 17, 21)),
    ]
    return Anim("expressions", "sad", frames, fps=3, seconds=4, doc="难过、失落、事情没做好的时候")


def angry():
    cross = dict(eyes="angry", mouth="pout", blush=1, arm_l="hip", arm_r="hip")
    big, small = Fx(fx.ANGER, 43, 6), Fx(fx.ANGER_SMALL, 44, 7)
    frames = [
        frame(dict(cross, head=(0, 0)), big),
        frame(dict(cross, head=(1, 0)), big),
        frame(dict(cross, head=(0, 0)), small),
        frame(dict(cross, head=(-1, 0)), small),
    ]
    return Anim("expressions", "angry", frames, fps=8, seconds=3, doc="生气、不满、被惹恼的时候")


def surprised():
    gasp = dict(eyes="wide", mouth="oh")
    mark = Fx(fx.EXCLAIM, 45, 2)
    frames = [
        frame(dict(gasp, head=(0, -1))),
        frame(dict(gasp, head=(0, -2), arm_l_by=(-1, -1), arm_r_by=(1, -1)), mark),
        frame(dict(gasp, head=(0, -1), arm_l_by=(-1, 0), arm_r_by=(1, 0)), mark),
        frame(gasp, Fx(fx.EXCLAIM, 45, 3)),
        frame(gasp, mark),
    ]
    return Anim("expressions", "surprised", frames, durations=[70, 100, 120, 600, 600], seconds=3,
                doc="惊讶、没想到的时候")


def thinking():
    pond = dict(eyes="up", mouth="dot", arm_r="chin")
    one, two = Fx(fx.DOT_SMALL, 43, 14), Fx(fx.DOT, 45, 10)
    frames = [
        frame(pond, one),
        frame(pond, one, two),
        frame(pond, one, two, Fx(fx.QUESTION, 48, 2)),
        frame(dict(pond, head=(0, 1)), one, two, Fx(fx.QUESTION, 48, 3)),
    ]
    return Anim("expressions", "thinking", frames, durations=[350, 350, 600, 600], seconds=5,
                doc="思考、琢磨、还没想明白的时候")


def love():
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
        frames.append(frame(dict(fond, bob=1 if i in (1, 2) else 0), *hearts))
    return Anim("expressions", "love", frames, fps=6, seconds=4, doc="喜欢、被打动、想表达爱意的时候")


def sleepy():
    hand = dict(arm_l="chin", arm_l_by=(1, -1))
    drowsy = dict(eyes="half")
    yawn = dict(hand, eyes="closed", mouth="wide", head=(0, -1))
    frames = [
        frame(drowsy),
        frame(dict(hand, eyes="closed", mouth="say")),
        frame(yawn, on_face(yawn, fx.TEAR, 20, 17)),
        frame(dict(hand, eyes="closed", mouth="say"), on_face(hand, fx.TEAR, 20, 18)),
        frame(dict(drowsy, head=(0, 1)), Fx(fx.Z_SMALL, 42, 12)),
        frame(dict(eyes="closed", head=(0, 2), bob=1), Fx(fx.Z_SMALL, 43, 10), Fx(fx.Z_MID, 46, 4)),
    ]
    return Anim("expressions", "sleepy", frames, durations=[500, 250, 700, 250, 450, 600], seconds=5,
                doc="困了、累了、想休息的时候")


def proud():
    smug = dict(eyes="closed", mouth="grin", arm_l="hip", arm_r="hip", head=(0, -1))
    a = [Fx(fx.SPARK, 43, 5), Fx(fx.SPARK_TINY, 7, 14)]
    b = [Fx(fx.SPARK_SMALL, 44, 6), Fx(fx.SPARK_SMALL, 6, 13)]
    frames = [
        frame(smug, *a),
        frame(smug, *b),
        frame(dict(smug, bob=1, head=(0, -2)), *a),
        frame(dict(smug, bob=1, head=(0, -2)), *b),
    ]
    return Anim("expressions", "proud", frames, fps=5, seconds=4, doc="得意、自豪、做成了一件事的时候")


def wave():
    hello = dict(eyes="happy", mouth="open", blush=1)
    frames = [
        frame(dict(hello, arm_r="up")),
        frame(dict(hello, arm_r="up2", bob=1)),
        frame(dict(hello, arm_r="up")),
        frame(dict(hello, arm_r="up2")),
    ]
    return Anim("expressions", "wave", frames, fps=6, seconds=3, doc="打招呼、问好、道别的时候")


# --- reactions -------------------------------------------------------------------------------------------------------

def stroked(pose, mark, x, y):
    """Being stroked: the head is pressed down and comes back, and a small mark rises beside it."""
    press = [1, 2, 2, 1]
    frames = []
    for i, down in enumerate(press):
        head = pose.get("head", (0, 0))
        p = dict(pose, head=(head[0], head[1] + down))
        frames.append(frame(p, Fx(mark, x + i % 2, y - 2 * i, alpha=1.0 if i < 3 else 0.6)))
    return frames


PETTED = dict(eyes="happy", mouth="grin", blush=1)


def petted():
    return Anim("reactions", "petted", stroked(dict(PETTED, bob=1), fx.HEART_SMALL, 43, 14), fps=8)


def petted_awake():
    return Anim("reactions", "petted@awake", stroked(dict(sweeping(16), **PETTED), fx.HEART_SMALL, 5, 14), fps=8)


def petted_dreaming():
    pose = dict(ASLEEP, mouth="grin", blush=1)
    return Anim("reactions", "petted@dreaming", stroked(pose, fx.NOTE, 43, 22), fps=4)


def petted_offline():
    frames = [fx.ghost(chibi.draw(dict(GONE, head=(0, 1 + down)))) for down in (0, 1)]
    return Anim("reactions", "petted@offline", frames, fps=3)


TALK = ["smile", "say", "oh", "say"]


def talk():
    return Anim("reactions", "talk", [frame(dict(mouth=m)) for m in TALK], fps=8)


def talk_awake():
    return Anim("reactions", "talk@awake", [frame(sweeping(16, mouth=m)) for m in TALK], fps=8)


def talk_dreaming():
    mouths = ["dot", "say", "dot", "say"]
    frames = [frame(dict(ASLEEP, mouth=m), *zzz(i // 2)) for i, m in enumerate(mouths)]
    return Anim("reactions", "talk@dreaming", frames, fps=4)


ALL = [
    idle(), awake(), dreaming(), birth(), offline(),
    happy(), shy(), sad(), angry(), surprised(), thinking(), love(), sleepy(), proud(), wave(),
    petted(), petted_awake(), petted_dreaming(), petted_offline(), talk(), talk_awake(), talk_dreaming(),
]
