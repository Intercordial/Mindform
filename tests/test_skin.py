"""The skin source: the default skin (the slime) and Aki's as make.py draws them, and skins drawn by generate.py from
a spec, words or a picture."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_modules import REPO, load

SRC = REPO / "mindkit" / "pet" / "module" / "skin-src"
SKIN = REPO / "body" / "look"  # the look a body is born with
sys.path.insert(0, str(SRC))
sys.dont_write_bytecode = True

import anims  # noqa: E402
import generate  # noqa: E402
import make  # noqa: E402
import picture  # noqa: E402
import chibi  # noqa: E402
import slime  # noqa: E402
import spec as specs  # noqa: E402
from figure import Figure  # noqa: E402
from pix import Canvas, rgb, scaled, write_png  # noqa: E402

EXAMPLES = sorted((SRC / "examples").glob("*.json"))


def run(*args):
    return subprocess.run([sys.executable, str(SRC / "generate.py"), *args], capture_output=True, text=True,
                          timeout=120)


def files(folder):
    return {p.name: p.read_bytes() for p in sorted(Path(folder).iterdir())}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mindform-skin-src-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


class Make(Case):
    def test_make_draws_the_default_skin_in_the_body_byte_for_byte(self):
        subprocess.run([sys.executable, str(SRC / "make.py"), str(self.tmp)], check=True, capture_output=True)
        self.assertEqual(files(self.tmp), files(SKIN))
        self.assertEqual(json.loads((SKIN / "skin.json").read_text())["name"], "Slime")

    def test_without_out_dir_make_draws_the_look_a_body_is_born_with(self):
        self.assertEqual(Path(make.default_out()), SKIN)  # in the repository: the body template's look/
        body = self.tmp / "body"
        shutil.copytree(SRC, body / "modules" / "pet" / "skin-src", ignore=shutil.ignore_patterns("__pycache__"))
        (body / "mindform.toml").write_text("")
        subprocess.run([sys.executable, str(body / "modules" / "pet" / "skin-src" / "make.py")], check=True, capture_output=True)
        self.assertEqual(files(body / "look"), files(SKIN))  # in a body: its look/

    def test_rem_is_drawn_when_asked_for_with_everything_the_default_has(self):
        subprocess.run([sys.executable, str(SRC / "make.py"), "--character", "aki", str(self.tmp)], check=True,
                       capture_output=True)
        pet = load("pet")
        ours, default = pet.read_skin(self.tmp)["manifest"], pet.read_skin(SKIN)["manifest"]
        self.assertEqual(ours["name"], "Aki")
        self.assertNotEqual(files(self.tmp)["idle.png"], files(SKIN)["idle.png"])
        self.assertEqual(ours["cell"], default["cell"])
        for group in ("states", "expressions", "reactions"):
            self.assertEqual(list(ours[group]), list(default[group]), group)
            for name, anim in default[group].items():
                self.assertEqual(ours[group][name]["frames"], anim["frames"], name)
                self.assertEqual(ours[group][name].get("doc"), anim.get("doc"), name)

    def test_an_unknown_character_is_refused(self):
        done = subprocess.run([sys.executable, str(SRC / "make.py"), "--character", "dragon", str(self.tmp)],
                              capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("slime, aki", done.stderr)
        self.assertEqual(list(self.tmp.iterdir()), [])


class Slime(unittest.TestCase):
    def test_it_squashes_and_stretches(self):
        def size(pose):
            x0, y0, x1, y1 = slime.draw(pose).bounds()
            return x1 - x0, y1 - y0

        rest, squashed, stretched = size({}), size({"bob": 1, "head": (0, 1)}), size({"head": (0, -2)})
        asleep = size({"sit": True})
        self.assertLess(squashed[1], rest[1])
        self.assertGreater(squashed[0], rest[0])
        self.assertGreater(stretched[1], rest[1])
        self.assertLess(asleep[1], squashed[1])
        self.assertGreater(asleep[0], squashed[0])

    def test_it_rests_on_the_ground_as_rem_does(self):
        for pose in ({}, {"bob": 1}, {"sit": True}, {"head": (1, -2)}):
            self.assertEqual(slime.draw(pose).bounds()[3], chibi.GROUND + 1, pose)  # the outline under the base

    def test_every_expression_changes_the_face(self):
        faces = {}
        for anim in anims.build(slime):
            if anim.group == "expressions":
                faces[anim.name] = anim.frames[min(2, len(anim.frames) - 1)].px
        idle = slime.draw({}).px
        for name, px in faces.items():
            self.assertNotEqual(px, idle, name)

    def test_the_touch_rectangle_holds_its_top(self):
        x, y, w, h = make.CHARACTERS["slime"]["touch"]
        x0, y0, x1, _ = slime.draw({}).bounds()
        self.assertTrue(x <= x0 + 2 and x1 - 2 <= x + w and y <= y0 + 1 < y + h)

    def test_held_up_it_hangs_from_its_top(self):
        rest, held = slime.draw({}).bounds(), slime.draw({"lift": 6}).bounds()
        self.assertEqual(held[3], chibi.GROUND + 1 - 6)
        self.assertGreater(held[3] - held[1], rest[3] - rest[1])     # stretched
        self.assertLess(held[2] - held[0], rest[2] - rest[0])        # and thinner
        top = slime.draw({"lift": 6})
        first = min(y for y, row in enumerate(top.px) if any(c[3] for c in row))
        widths = [sum(1 for c in top.px[y] if c[3]) for y in range(first, held[3] + 1)]
        self.assertLess(widths[3], max(widths) / 2)                  # held by a narrow pinch at the top

    def test_it_neither_sweeps_nor_holds_what_it_cannot(self):
        with self.assertRaises(ValueError):
            slime.draw({"broom": 16})
        with self.assertRaises(ValueError):
            slime.draw({"prop": ("book", 0)})
        with self.assertRaises(KeyError):
            slime.draw({"tail": True})


class Moved(unittest.TestCase):
    """lifted, land and walk: what a face plays while it is dragged, as it is put down, and as it walks."""

    @classmethod
    def setUpClass(cls):
        examples = [Figure(specs.normalize(json.loads(p.read_text()))) for p in EXAMPLES]
        cls.characters = {"slime": slime, "aki": aki, **{p.stem: f for p, f in zip(EXAMPLES, examples)}}
        cls.anims = {name: {a.name: a for a in anims.build(c)} for name, c in cls.characters.items()}

    @staticmethod
    def lowest_solid_row(frame):
        """The lowest row with an opaque pixel: the character, not its see-through shadow or dust."""
        return max(y for y, row in enumerate(frame.px) if any(c[3] == 255 for c in row))

    def test_every_character_has_them_as_states_inside_the_cell(self):
        for name, found in self.anims.items():
            for state, loop in (("lifted", True), ("land", False), ("walk", True)):
                with self.subTest(name, state=state):
                    anim = found[state]
                    self.assertEqual(anim.group, "states")
                    self.assertEqual(anim.loop, loop)
                    self.assertGreaterEqual(len(anim.frames), 3)
                    make.check(anim)  # a clear pixel all around
                    if state == "walk":
                        self.assertTrue(all(100 <= d <= 180 for d in anim.durations), anim.durations)

    def test_lifted_hangs_off_the_ground_over_its_shadow(self):
        for name, found in self.anims.items():
            for i, frame in enumerate(found["lifted"].frames):
                with self.subTest(name, frame=i):
                    self.assertTrue(all(c[3] == 0 for c in frame.px[chibi.GROUND - 2]))     # air under its feet
                    self.assertTrue(any(0 < c[3] < 255 for c in frame.px[chibi.GROUND]))    # its shadow
                    self.assertLess(self.lowest_solid_row(frame), chibi.GROUND - 2)
                    if name in ("slime", "aki"):
                        self.assertLessEqual(self.lowest_solid_row(frame), chibi.GROUND - 5)
        sway = {frame.bounds()[0] for frame in self.anims["aki"]["lifted"].frames}
        self.assertGreater(len(sway), 1)  # it swings

    def test_land_squashes_and_ends_standing_as_in_idle(self):
        for name, found in self.anims.items():
            with self.subTest(name):
                land, idle = found["land"].frames, found["idle"].frames
                self.assertEqual(land[-1].px, idle[0].px)
                self.assertGreater(land[0].bounds()[1], idle[0].bounds()[1])  # lower: squashed
                for frame in land:
                    self.assertEqual(frame.bounds()[3], chibi.GROUND + 1)

    def test_walk_keeps_its_soles_on_the_ground_and_faces_right(self):
        def middle(frame, rows):
            xs = [x for y in rows for x, c in enumerate(frame.px[y]) if c[3] == 255]
            return sum(xs) / len(xs)

        for name, found in self.anims.items():
            with self.subTest(name):
                walk, idle = found["walk"].frames, found["idle"].frames[0]
                self.assertGreaterEqual(len({tuple(map(tuple, f.px)) for f in walk}), 4)
                top = range(0, chibi.GROUND - 18)
                for frame in walk:
                    self.assertEqual(self.lowest_solid_row(frame), chibi.GROUND + 1)  # the outline under the soles
                    self.assertGreater(middle(frame, top), middle(idle, top))        # leaning, turned to the right


class Tucked(unittest.TestCase):
    """peek, peek_top, pop and pop_top: tucked at an edge of the screen, and jumping out from there."""

    @classmethod
    def setUpClass(cls):
        examples = [Figure(specs.normalize(json.loads(p.read_text()))) for p in EXAMPLES]
        cls.characters = {"slime": slime, "aki": aki, **{p.stem: f for p, f in zip(EXAMPLES, examples)}}
        cls.anims = {name: {a.name: a for a in anims.build(c)} for name, c in cls.characters.items()}

    @staticmethod
    def runs(cells):
        """How many separate runs of True there are in a row of booleans."""
        return sum(1 for i, on in enumerate(cells) if on and (i == 0 or not cells[i - 1]))

    def test_every_character_has_them_as_states_inside_the_cell(self):
        for name, found in self.anims.items():
            for state, loop in (("peek", True), ("peek_top", True), ("pop", False), ("pop_top", False)):
                with self.subTest(name, state=state):
                    anim = found[state]
                    self.assertEqual(anim.group, "states")
                    self.assertEqual(anim.loop, loop)
                    self.assertGreaterEqual(len(anim.frames), 4)
                    make.check(anim)

    def hands_at(self, frame, art, places):
        """Whether the hand `art` is drawn whole, on top of everything, at each (x, y) of `places`."""
        return all(frame.px[y + j][x + i] == art.px[j][i] for x, y in places for j in range(art.h) for i in range(art.w)
                   if art.px[j][i][3])

    def test_peek_is_flush_with_the_left_edge_holding_it_with_two_hands(self):
        for name, c in self.characters.items():
            k, (hx, hy) = anims.peek_of(c), c.head_at({})
            for i, frame in enumerate(self.anims[name]["peek"].frames):
                with self.subTest(name, frame=i):
                    x0, y0, x1, y1 = frame.bounds()
                    self.assertEqual(x0, 1)                                    # the edge
                    self.assertLessEqual(x1, chibi.CELL[0] // 2)                 # half of it at most
                    self.assertTrue(self.hands_at(frame, anims.hand(c), [(1, hy + row) for row in k["hands"]]))
                    self.assertEqual({frame.px[y][0] for y in range(frame.h)}, {(0, 0, 0, 0)})  # nothing beyond it
            self.assertGreater(len({tuple(map(tuple, f.px)) for f in self.anims[name]["peek"].frames}), 2)

    def test_peek_top_hangs_below_the_top_edge_by_two_hands(self):
        for name, c in self.characters.items():
            k, (hx, hy) = anims.peek_of(c), c.head_at({})
            for i, frame in enumerate(self.anims[name]["peek_top"].frames):
                with self.subTest(name, frame=i):
                    x0, y0, x1, y1 = frame.bounds()
                    self.assertEqual(y0, 1)                                    # the edge
                    self.assertLessEqual(y1, chibi.CELL[1] // 2)
                    places = [(hx + col, 1) for col in k["sides"]]
                    self.assertTrue(self.hands_at(frame, anims.hand(c, top=True), places))
                    self.assertTrue(places[0][0] < chibi.CELL[0] // 2 < places[1][0])   # one on each side

    def test_pop_begins_at_the_edge_and_ends_standing_as_in_idle(self):
        for name, found in self.anims.items():
            idle = found["idle"].frames[0]
            with self.subTest(name):
                self.assertEqual(found["pop"].frames[0].bounds()[0], 1)
                self.assertEqual(found["pop_top"].frames[0].bounds()[1], 1)
                for state in ("pop", "pop_top"):
                    self.assertEqual(found[state].frames[-1].px, idle.px)
                    self.assertLess(sum(found[state].durations), 1500)        # a jump, not a scene


class Generated(Case):
    @classmethod
    def setUpClass(cls):
        cls.pet = load("pet")
        cls.default = cls.pet.read_skin(SKIN)["manifest"]    # the slime: what every skin has

    def generated(self, look_spec, folder=None):
        folder = folder or self.tmp / "skin"
        look = specs.normalize(look_spec)
        animations, manifest = generate.skin_of(look)
        make.write(str(folder), animations, manifest)
        return folder

    def test_every_example_is_a_skin_the_pet_module_accepts_with_everything_the_default_has(self):
        self.assertEqual(len(EXAMPLES), 3)
        for path in EXAMPLES:
            with self.subTest(path.name):
                folder = self.generated(json.loads(path.read_text()), self.tmp / path.stem)
                manifest = self.pet.read_skin(folder)["manifest"]
                self.assertEqual(manifest["cell"], self.default["cell"])
                self.assertEqual(manifest["scale"], self.default["scale"])
                for group in ("states", "expressions", "reactions"):
                    self.assertEqual(list(manifest[group]), list(self.default[group]), group)
                for name, anim in self.default["expressions"].items():
                    self.assertEqual(manifest["expressions"][name]["frames"], anim["frames"], name)
                    self.assertEqual(manifest["expressions"][name]["doc"], anim["doc"], name)
                x, y, w, h = manifest["touch"]
                self.assertTrue(0 <= x and 0 <= y and x + w <= 56 and y + h <= 56)

    def test_the_same_spec_gives_the_same_bytes_and_another_spec_others(self):
        look = json.loads(EXAMPLES[0].read_text())
        first = files(self.generated(look, self.tmp / "a"))
        self.assertEqual(files(self.generated(look, self.tmp / "b")), first)
        look["hair"]["color"] = "#40a040"
        self.assertNotEqual(files(self.generated(look, self.tmp / "c"))["idle.png"], first["idle.png"])

    def test_every_choice_draws_inside_the_cell(self):
        # Together these name every value of every choice at least once; skin_of checks each frame for the edge.
        looks = [
            {"hair": {"length": "short", "style": "straight", "bangs": "blunt"}, "outfit": {"type": "maid"},
             "accessories": ["cat_ears", "halo", "glasses"], "proportion": "tall", "work": "broom"},
            {"hair": {"length": "bob", "style": "ponytail", "bangs": "swept", "side": "right"},
             "outfit": {"type": "dress"}, "accessories": ["ribbon", "beret"], "proportion": "short", "work": "book"},
            {"hair": {"length": "long", "style": "twintails", "bangs": "parted"}, "outfit": {"type": "sailor"},
             "accessories": [{"type": "flower", "side": "left"}, "headphones", "ahoge"], "proportion": "tall"},
            {"hair": {"length": "long", "style": "bun", "bangs": "covered"},
             "outfit": {"type": "hoodie", "bottom": "shorts", "legwear": "stockings"},
             "accessories": ["clip", "beanie", "horns", "tie"], "skin": "dark", "proportion": "tall"},
            {"hair": {"color": "black", "length": "long", "bangs": "spiky"},
             "outfit": {"type": "coat", "neck": "scarf"}, "accessories": ["headband", "cat_ears"],
             "proportion": "tall", "work": "laptop"},
            {"hair": {"color": "white"}, "outfit": {"type": "shirt", "bottom": "skirt", "neck": "tie"}, "skin": "tan"},
        ]
        for look in looks:
            with self.subTest(look):
                animations, manifest = generate.skin_of(specs.normalize(look))
                json.loads(manifest)
                self.assertEqual(len(animations), len(anims.MAKERS))

    def test_the_awake_animation_follows_the_work(self):
        for work in ("broom", "book", "laptop"):
            figure = Figure(specs.normalize({"work": work}))
            awake = anims.awake(figure)
            self.assertEqual(awake.name, "awake")
            self.assertGreater(len(awake.frames), 3)


class Spec(unittest.TestCase):
    def test_defaults_make_a_whole_spec(self):
        look = specs.normalize({})
        self.assertEqual(look["outfit"]["type"], "hoodie")
        self.assertEqual(look["work"], "laptop")
        self.assertRegex(look["hair"]["color"], r"^#[0-9a-f]{6}$")
        self.assertEqual(specs.normalize(look), look)        # a whole spec stays as it is

    def test_colours_by_name_and_by_number(self):
        look = specs.normalize({"hair": {"color": "Light Blue"}, "eyes": {"colour": "#F80"}, "skin": "tan"})
        self.assertNotEqual(look["hair"]["color"], specs.COLOURS["blue"])
        self.assertEqual(look["eyes"]["color"], "#ff8800")
        self.assertEqual(look["skin"], specs.SKINS["tan"])

    def test_what_is_not_a_spec_is_refused_with_the_reason(self):
        for bad, words in [
            ({"hiar": {}}, "unknown keys"),
            ({"hair": {"color": "bleu"}}, "not a colour"),
            ({"hair": {"length": "very long"}}, "hair.length"),
            ({"outfit": {"type": "maid", "bottom": "pants"}}, "skirt"),
            ({"accessories": ["monocle"]}, "accessories"),
            ({"accessories": ["beret", "beanie"]}, "one hat"),
            ({"scale": 0}, "scale"),
        ]:
            with self.subTest(bad), self.assertRaisesRegex(specs.SpecError, words):
                specs.normalize(bad)


class Description(unittest.TestCase):
    def read(self, text):
        return specs.normalize(specs.describe(text)[0])

    def test_chinese(self):
        look = self.read("蓝色短发，红色眼睛，穿女仆装，戴黑框眼镜")
        self.assertEqual(look["hair"]["color"], specs.COLOURS["blue"])
        self.assertEqual(look["hair"]["length"], "short")
        self.assertEqual(look["eyes"]["color"], specs.COLOURS["red"])
        self.assertEqual(look["outfit"]["type"], "maid")
        self.assertEqual(look["work"], "broom")
        self.assertEqual(look["accessories"], [{"type": "glasses", "color": specs.COLOURS["black"]}])

    def test_english(self):
        look = self.read("a cheerful girl with orange hair in a green hoodie, ponytail, cat ears")
        self.assertEqual(look["hair"]["color"], specs.COLOURS["orange"])
        self.assertEqual(look["hair"]["style"], "ponytail")
        self.assertEqual(look["outfit"]["type"], "hoodie")
        self.assertEqual(look["outfit"]["main"], specs.COLOURS["green"])
        self.assertEqual(look["outfit"]["bottom"], "skirt")              # a girl
        self.assertEqual([a["type"] for a in look["accessories"]], ["cat_ears"])

    def test_japanese(self):
        look = self.read("金髪ツインテールのメガネっ子、セーラー服、ヘッドホン")
        self.assertEqual(look["hair"]["color"], specs.COLOURS["blonde"])
        self.assertEqual(look["hair"]["style"], "twintails")
        self.assertEqual(look["outfit"]["type"], "sailor")
        self.assertEqual([a["type"] for a in look["accessories"]], ["glasses", "headphones"])

    def test_a_colour_with_nothing_beside_it_continues_the_clause_before(self):
        look = self.read("maid outfit in black and white, silver hair, purple eyes")
        self.assertEqual((look["outfit"]["main"], look["outfit"]["secondary"]),
                         (specs.COLOURS["black"], specs.COLOURS["white"]))
        self.assertEqual(look["hair"]["color"], specs.COLOURS["silver"])
        self.assertEqual(look["eyes"]["color"], specs.COLOURS["purple"])

    def test_dark_alone_and_dark_before_a_colour(self):
        look = self.read("a calm boy in a dark coat with a red scarf, dark blue eyes, hair over one eye")
        self.assertEqual(look["outfit"]["type"], "coat")
        self.assertEqual(look["outfit"]["main"], specs.COLOURS["charcoal"])
        self.assertEqual(look["outfit"]["neck"], "scarf")
        self.assertEqual(look["accent"], specs.COLOURS["red"])
        self.assertEqual(look["hair"]["length"], "short")                 # a boy
        self.assertEqual(look["hair"]["bangs"], "covered")
        self.assertEqual(look["eyes"]["color"], specs.shade(specs.COLOURS["blue"], -0.18))

    def test_words_that_contain_other_words(self):
        look = self.read("双马尾，猫耳，耳机")  # 双马尾 is not 马尾; 猫耳 and 耳机 are not each other
        self.assertEqual(look["hair"]["style"], "twintails")
        self.assertEqual([a["type"] for a in look["accessories"]], ["cat_ears", "headphones"])


class Picture(Case):
    def test_colours_come_back_from_a_picture_of_a_figure(self):
        look = specs.normalize(json.loads((SRC / "examples" / "sunny-hoodie.json").read_text()))
        frame = Canvas(56, 56, rgb("#f2f2f2")).stamp(Figure(look).draw({}))
        path = self.tmp / "ref.png"
        write_png(str(path), scaled(frame, 5))
        found = picture.palette(picture.read_png(str(path)))
        self.assertEqual(found["hair"]["color"], look["hair"]["color"])
        self.assertEqual(found["skin"], look["skin"])
        self.assertEqual(found["outfit"]["main"], look["outfit"]["main"])
        self.assertEqual(found["outfit"]["secondary"], look["outfit"]["secondary"])

    def test_a_picture_that_is_not_a_png_is_refused(self):
        path = self.tmp / "photo.jpg"
        path.write_bytes(b"\xff\xd8\xff\xe0 not a png")
        with self.assertRaisesRegex(picture.PictureError, "not a PNG"):
            picture.read_png(str(path))


class Command(Case):
    def test_print_spec_from_words(self):
        done = run("--description", "蓝色短发, maid outfit, メガネ", "--print-spec")
        self.assertEqual(done.returncode, 0, done.stderr)
        look = json.loads(done.stdout)
        self.assertEqual((look["hair"]["length"], look["outfit"]["type"]), ("short", "maid"))
        self.assertEqual(look["accessories"][0]["type"], "glasses")

    def test_a_spec_to_a_skin_and_a_preview(self):
        spec = self.tmp / "spec.toml"
        spec.write_text('name = "Mio"\nwork = "book"\n[hair]\ncolor = "pink"\nstyle = "bun"\n')
        done = run("--spec", str(spec), "--description", "blue hair, glasses", "--out", str(self.tmp / "skin"),
                   "--preview", str(self.tmp / "preview.png"))
        self.assertEqual(done.returncode, 0, done.stderr)
        skin = load("pet").read_skin(self.tmp / "skin")
        self.assertEqual(skin["manifest"]["name"], "Mio")
        kept = json.loads((self.tmp / "skin" / "spec.json").read_text())
        self.assertEqual(kept["hair"]["color"], specs.COLOURS["pink"])        # the spec wins over the words
        self.assertEqual(kept["accessories"][0]["type"], "glasses")         # what only the words say stays
        self.assertEqual((self.tmp / "preview.png").read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_a_bad_spec_exits_2_with_the_reason(self):
        spec = self.tmp / "spec.json"
        spec.write_text('{"hair": {"color": "bleu"}}')
        done = run("--spec", str(spec), "--out", str(self.tmp / "skin"))
        self.assertEqual(done.returncode, 2)
        self.assertIn("not a colour", done.stderr)
        self.assertFalse((self.tmp / "skin").exists())


if __name__ == "__main__":
    unittest.main()
