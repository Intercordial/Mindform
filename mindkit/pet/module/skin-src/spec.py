"""The look of a figure: a spec as the owner or the Mindform writes it, made whole (`normalize`), or guessed from words
(`describe`).

A spec is JSON or TOML; every key is optional:

    {"name": "Mio",
     "hair": {"color": "orange", "length": "short|bob|long", "style": "straight|ponytail|twintails|bun",
              "bangs": "blunt|swept|parted|covered|spiky", "side": "left|right"},
     "eyes": {"color": "#3f7de0"},
     "skin": "fair|light|tan|brown|dark|#rrggbb",
     "outfit": {"type": "maid|dress|sailor|hoodie|coat|shirt", "main": "...", "secondary": "...",
                "bottom": "skirt|shorts|pants", "legwear": "stockings|socks", "pants": "...", "socks": "...",
                "shoes": "...", "neck": "bow|tie|scarf|none"},
     "accessories": ["glasses", {"type": "ribbon", "color": "red", "side": "left"}],
     "accent": "pink",
     "proportion": "short|chibi|tall",
     "work": "broom|book|laptop",
     "scale": 4}

A colour is `#rrggbb`, `#rgb` or a name in COLOURS. `bangs` "covered" hides one eye: the one on `side` of the picture
(default left). `work` is what the figure holds while the Mindform is awake.
"""

import colorsys
import re

from pix import rgb

# --- colours ---------------------------------------------------------------------------------------------------------

COLOURS = {
    "red": "#e0505a", "crimson": "#c8324a", "wine": "#8c2f4a", "burgundy": "#8c2f4a", "orange": "#f3954a",
    "ginger": "#e8783c", "yellow": "#f5d25c", "gold": "#f0c75e", "golden": "#f0c75e", "blonde": "#f3d98a",
    "blond": "#f3d98a", "green": "#6cc08a", "mint": "#a8e6c4", "olive": "#8a9a5a", "teal": "#4fb8b0",
    "cyan": "#8fd8f0", "sky": "#9fd4f6", "blue": "#6aa8ec", "navy": "#34406e", "indigo": "#4b4a9a",
    "purple": "#9a78d8", "violet": "#9a78d8", "lavender": "#bda4f2", "lilac": "#bda4f2", "pink": "#f49ac1",
    "rose": "#e86a8e", "white": "#f6f6fa", "silver": "#d3d8e6", "grey": "#9aa0b4", "gray": "#9aa0b4",
    "black": "#34324a", "brown": "#8a5a44", "chestnut": "#7a4434", "beige": "#e6d3b3", "cream": "#f4ead2",
    "khaki": "#b8a77a", "charcoal": "#3a3a4a",
}

SKINS = {
    "fair": "#ffeadb", "pale": "#ffeadb", "light": "#fbe0c8", "medium": "#f0c8a0", "tan": "#e3ae84",
    "brown": "#c48a5f", "dark": "#8d5a3b",
}

HEX = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


class SpecError(ValueError):
    pass


def colour(value, where):
    """A colour as '#rrggbb'."""
    if not isinstance(value, str):
        raise SpecError(f"{where}: a colour is a string, not {value!r}")
    text = value.strip().lower()
    for word in ("light ", "pale ", "dark ", "deep "):
        if text.startswith(word) and text[len(word):] in COLOURS:
            return shade(COLOURS[text[len(word):]], 0.14 if word in ("light ", "pale ") else -0.18)
    if text in COLOURS:
        return COLOURS[text]
    m = HEX.match(text)
    if not m:
        raise SpecError(f"{where}: {value!r} is not a colour: '#rrggbb' or one of {', '.join(sorted(COLOURS))}")
    digits = m.group(1)
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    return "#" + digits


def hexof(c):
    return "#%02x%02x%02x" % tuple(c[:3])


def shade(hex_colour, light):
    r, g, b, _ = rgb(hex_colour)
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    out = colorsys.hls_to_rgb(h, max(0.0, min(1.0, l + light)), s)
    return hexof([round(v * 255) for v in out])


def saturation(hex_colour):
    r, g, b, _ = rgb(hex_colour)
    return colorsys.rgb_to_hls(r / 255, g / 255, b / 255)[2]


def eyes_for(hair):
    """Eyes that go with the hair when nothing is said of them: its hue, clear and mid-light; violet for hair with
    little colour."""
    r, g, b, _ = rgb(hair)
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    if s < 0.2 or l < 0.15 or l > 0.9:
        return "#7a6ad8"
    return hexof([round(v * 255) for v in colorsys.hls_to_rgb(h, 0.48, max(0.6, s))])


# --- the spec --------------------------------------------------------------------------------------------------------

LENGTHS = ("short", "bob", "long")
STYLES = ("straight", "ponytail", "twintails", "bun")
BANGS = ("blunt", "swept", "parted", "covered", "spiky")
OUTFITS = ("maid", "dress", "sailor", "hoodie", "coat", "shirt")
BOTTOMS = ("skirt", "shorts", "pants")
LEGWEAR = ("stockings", "socks")
NECKS = ("bow", "tie", "scarf", "none")
PROPORTIONS = ("short", "chibi", "tall")
WORKS = ("broom", "book", "laptop")
ACCESSORIES = ("glasses", "cat_ears", "ribbon", "flower", "clip", "beret", "beanie", "headband", "headphones",
               "ahoge", "halo", "horns", "tie")
ALIASES = {"cat ears": "cat_ears", "catears": "cat_ears", "bow": "ribbon", "hairpin": "clip", "hat": "beret",
           "hair_tie": "tie", "scrunchie": "tie"}

OUTFIT_DEFAULTS = {
    "maid":   {"main": "#3b3655", "secondary": "#bda4f2", "bottom": "skirt", "legwear": "stockings"},
    "dress":  {"main": "#7fa8e0", "secondary": "#ffffff", "bottom": "skirt", "legwear": "socks"},
    "sailor": {"main": "#3a4a7a", "secondary": "#e8505b", "bottom": "skirt", "legwear": "socks"},
    "hoodie": {"main": "#8fb8de", "secondary": "#4a4f6a", "bottom": "pants", "legwear": "socks"},
    "coat":   {"main": "#3a3a4a", "secondary": "#e8e4dc", "bottom": "pants", "legwear": "socks"},
    "shirt":  {"main": "#f6f6fa", "secondary": "#4a5a7a", "bottom": "pants", "legwear": "socks"},
}

ACCESSORY_COLOURS = {"glasses": "#3a3550", "headphones": "#4a4a5e", "horns": "#5a4a6a", "halo": "#ffd94c"}

KEYS = {
    "": {"name", "hair", "eyes", "skin", "outfit", "accessories", "accent", "proportion", "work", "scale"},
    "hair": {"color", "colour", "length", "style", "bangs", "side"},
    "eyes": {"color", "colour"},
    "outfit": {"type", "main", "secondary", "bottom", "legwear", "pants", "socks", "shoes", "neck"},
    "accessory": {"type", "color", "colour", "side"},
}


def known(table, where, kind):
    if not isinstance(table, dict):
        raise SpecError(f"{where or 'the spec'} must be an object")
    extra = set(table) - KEYS[kind]
    if extra:
        raise SpecError(f"{where or 'the spec'}: unknown keys {sorted(extra)}; known: {sorted(KEYS[kind])}")


def choice(value, options, where):
    if value not in options:
        raise SpecError(f"{where}: {value!r} is not one of {', '.join(options)}")
    return value


def colour_of(table):
    return table.get("color", table.get("colour"))


def normalize(spec):
    """The spec made whole: every key present, every colour '#rrggbb'. Raises SpecError for what is not a spec."""
    spec = spec or {}
    known(spec, "", "")
    hair_in = spec.get("hair", {})
    known(hair_in, "hair", "hair")
    eyes_in = spec.get("eyes", {})
    known(eyes_in, "eyes", "eyes")
    outfit_in = spec.get("outfit", {})
    known(outfit_in, "outfit", "outfit")

    hair_colour = colour(colour_of(hair_in) or "#7a5240", "hair.color")
    bangs = choice(hair_in.get("bangs", "swept"), BANGS, "hair.bangs")
    side = choice(hair_in.get("side", "left"), ("left", "right"), "hair.side")
    hair = {
        "color": hair_colour,
        "length": choice(hair_in.get("length", "bob"), LENGTHS, "hair.length"),
        "style": choice(hair_in.get("style", "straight"), STYLES, "hair.style"),
        "bangs": bangs,
        "side": side,
    }

    eyes = {"color": colour(colour_of(eyes_in) or eyes_for(hair_colour), "eyes.color")}

    skin = spec.get("skin", "fair")
    skin = SKINS[skin] if isinstance(skin, str) and skin.lower() in SKINS else colour(skin, "skin")

    kind = choice(outfit_in.get("type", "hoodie"), OUTFITS, "outfit.type")
    base = OUTFIT_DEFAULTS[kind]
    main = colour(outfit_in.get("main", base["main"]), "outfit.main")
    secondary = colour(outfit_in.get("secondary", base["secondary"]), "outfit.secondary")
    bottom = choice(outfit_in.get("bottom", base["bottom"]), BOTTOMS, "outfit.bottom")
    if kind in ("maid", "dress", "sailor") and bottom != "skirt":
        raise SpecError(f"outfit.bottom: a {kind} has a skirt")
    if kind == "coat" and bottom != "pants":
        raise SpecError("outfit.bottom: a coat is worn with pants")
    if bottom in ("pants", "shorts") and kind in ("hoodie", "shirt"):
        pants_default = secondary
    else:
        pants_default = "#34364a"
    outfit = {
        "type": kind,
        "main": main,
        "secondary": secondary,
        "bottom": bottom,
        "legwear": choice(outfit_in.get("legwear", base["legwear"]), LEGWEAR, "outfit.legwear"),
        "pants": colour(outfit_in.get("pants", pants_default), "outfit.pants"),
        "socks": colour(outfit_in.get("socks", "#ffffff"), "outfit.socks"),
        "shoes": colour(outfit_in.get("shoes", "#4a3b52"), "outfit.shoes"),
        "neck": choice(outfit_in.get("neck", "bow" if kind == "maid" else "none"), NECKS, "outfit.neck"),
    }

    accent = spec.get("accent")
    if accent is None:
        accent = secondary if saturation(secondary) > 0.3 and secondary != main else "#ff8fb9"
    accent = colour(accent, "accent")

    items = spec.get("accessories", [])
    if not isinstance(items, list):
        raise SpecError("accessories must be a list")
    accessories, seen = [], set()
    for i, item in enumerate(items):
        where = f"accessories[{i}]"
        if isinstance(item, str):
            item = {"type": item}
        known(item, where, "accessory")
        kind_in = str(item.get("type", "")).strip().lower()
        kind_in = ALIASES.get(kind_in, kind_in.replace(" ", "_").replace("-", "_"))
        name = choice(kind_in, ACCESSORIES, f"{where}.type")
        if name in seen:
            continue
        seen.add(name)
        out = {"type": name, "color": colour(colour_of(item) or ACCESSORY_COLOURS.get(name, accent),
                                             f"{where}.color")}
        if name in ("ribbon", "flower", "clip"):
            out["side"] = choice(item.get("side", "right"), ("left", "right"), f"{where}.side")
        accessories.append(out)
    if {"beret", "beanie"} <= seen:
        raise SpecError("accessories: one hat at a time (beret or beanie)")

    scale = spec.get("scale", 4)
    if not isinstance(scale, int) or isinstance(scale, bool) or not 1 <= scale <= 12:
        raise SpecError("scale: an integer from 1 to 12")
    name = spec.get("name", "Mindform")
    if not isinstance(name, str) or not name.strip() or len(name) > 64:
        raise SpecError("name: a string of 1 to 64 characters")

    return {
        "name": name.strip(),
        "hair": hair,
        "eyes": eyes,
        "skin": skin,
        "outfit": outfit,
        "accessories": accessories,
        "accent": accent,
        "proportion": choice(spec.get("proportion", "chibi"), PROPORTIONS, "proportion"),
        "work": choice(spec.get("work", "broom" if kind == "maid" else "laptop"), WORKS, "work"),
        "scale": scale,
    }


def merge(base, over):
    """`over` on top of `base`, objects merged key by key; lists are replaced."""
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


# --- words -----------------------------------------------------------------------------------------------------------
# Words in English, Chinese and Japanese, and what each says. A word that names a thing that has a colour (hair, eyes,
# a hoodie, a ribbon) is also where a colour word next to it goes.

COLOUR_WORDS = {
    "red": ["red", "红", "赤", "あか", "赤い"], "crimson": ["crimson", "深红"], "wine": ["wine", "burgundy", "酒红"],
    "orange": ["orange", "橙", "橘", "オレンジ"], "yellow": ["yellow", "黄", "黄色", "きいろ"],
    "gold": ["gold", "golden", "金色", "金"],
    "green": ["green", "绿", "緑", "みどり", "グリーン"], "mint": ["mint", "薄荷", "ミント"],
    "teal": ["teal", "青绿", "碧"], "cyan": ["cyan", "水色", "みずいろ"], "sky": ["sky blue", "sky-blue", "天蓝", "空色"],
    "blue": ["blue", "蓝", "藍", "青", "あお", "青い", "ブルー"], "navy": ["navy", "藏青", "深蓝", "紺", "ネイビー"],
    "purple": ["purple", "violet", "紫", "むらさき", "パープル"], "lavender": ["lavender", "lilac", "淡紫", "ラベンダー"],
    "pink": ["pink", "粉", "粉色", "粉红", "桃色", "ピンク"], "white": ["white", "白", "しろ", "白い", "ホワイト"],
    "silver": ["silver", "银", "銀", "シルバー"], "grey": ["grey", "gray", "灰", "グレー", "灰色"],
    "black": ["black", "黑", "黒", "くろ", "黒い", "ブラック"], "brown": ["brown", "棕", "褐色", "咖啡", "茶色", "ブラウン"],
    "chestnut": ["chestnut", "栗色"], "beige": ["beige", "米色", "ベージュ"], "cream": ["cream", "奶油色", "クリーム"],
    "khaki": ["khaki", "卡其"], "charcoal": ["charcoal", "炭灰", "dark", "深色", "暗色"],
}
# "dark" alone is a colour (charcoal); before another colour ("dark blue") it only darkens that one.
MODIFIER_ONLY = {"dark", "深色", "暗色"}
MODIFIERS = {"light": 0.14, "pale": 0.14, "浅": 0.14, "淡": 0.14, "薄い": 0.14, "dark": -0.18, "deep": -0.18,
             "深": -0.18, "暗": -0.18, "濃い": -0.18}

# (words, target or None, [(path, value), ...]). A path is "hair.length", "outfit.type", "+accessory", "gender", ...
WORDS = [
    (["blonde", "blond", "金发", "金髪", "ブロンド"], "hair", [("hair.color", COLOURS["blonde"])]),
    (["silver hair", "silver-haired", "银发", "銀髪"], "hair", [("hair.color", COLOURS["silver"])]),
    (["redhead", "ginger", "赤毛"], "hair", [("hair.color", COLOURS["ginger"])]),
    (["hair", "haired", "发", "髪", "头发", "髮", "ヘア"], "hair", []),
    (["eyes", "eye", "eyed", "眼", "眼睛", "瞳", "目", "眸"], "eyes", []),
    (["skin", "皮肤", "肤", "肌"], "skin", []),
    (["short hair", "short-haired", "短发", "短髪", "ショート", "ショートヘア", "寸头"], "hair", [("hair.length", "short")]),
    (["long hair", "long-haired", "长发", "長髪", "ロング", "ロングヘア"], "hair", [("hair.length", "long")]),
    (["bob", "bob cut", "波波头", "齐肩", "中长发", "ボブ", "セミロング", "medium hair", "shoulder-length"], "hair",
     [("hair.length", "bob")]),
    (["ponytail", "pony tail", "马尾", "ポニーテール", "ポニテ"], "hair", [("hair.style", "ponytail")]),
    (["twintails", "twin tails", "twin-tails", "pigtails", "双马尾", "ツインテール"], "hair", [("hair.style", "twintails")]),
    (["bun", "hair bun", "丸子头", "团子头", "お団子"], "hair", [("hair.style", "bun")]),
    (["blunt bangs", "straight bangs", "hime cut", "齐刘海", "ぱっつん", "姫カット"], "hair", [("hair.bangs", "blunt")]),
    (["side-swept", "swept bangs", "side bangs", "斜刘海", "流し前髪"], "hair", [("hair.bangs", "swept")]),
    (["center part", "centre part", "middle part", "parted", "中分", "センター分け"], "hair", [("hair.bangs", "parted")]),
    (["covering one eye", "covers one eye", "one eye hidden", "hair over one eye", "hair over her eye",
      "hair over his eye", "遮眼", "遮住一只眼", "遮住一只眼睛", "目隠れ", "片目隠れ"], "hair", [("hair.bangs", "covered")]),
    (["spiky", "messy hair", "messy", "刺猬头", "乱发", "炸毛", "ツンツン", "ボサボサ"], "hair", [("hair.bangs", "spiky")]),
    (["fair skin", "pale skin", "fair", "白皙", "色白"], "skin", [("skin", "fair")]),
    (["tan", "tanned", "小麦色", "日焼け"], "skin", [("skin", "tan")]),
    (["brown skin", "dark skin", "深色皮肤", "黑皮", "褐色肌", "褐色の肌"], "skin", [("skin", "brown")]),
    (["maid", "女仆", "メイド"], "outfit", [("outfit.type", "maid")]),
    (["dress", "连衣裙", "洋装", "ワンピース", "ドレス"], "outfit", [("outfit.type", "dress")]),
    (["sailor", "school uniform", "水手服", "セーラー服", "セーラー"], "outfit", [("outfit.type", "sailor")]),
    (["hoodie", "hooded", "sweatshirt", "卫衣", "连帽衫", "パーカー"], "outfit", [("outfit.type", "hoodie")]),
    (["coat", "trench", "jacket", "大衣", "风衣", "外套", "夹克", "コート", "ジャケット"], "outfit", [("outfit.type", "coat")]),
    (["lab coat", "白大褂", "白衣"], "outfit", [("outfit.type", "coat"), ("outfit.main", "#f6f6fa"),
                                          ("outfit.secondary", "#8fa8c8")]),
    (["shirt", "t-shirt", "tee", "衬衫", "t恤", "シャツ", "tシャツ"], "outfit", [("outfit.type", "shirt")]),
    (["skirt", "裙", "裙子", "スカート"], "bottom", [("outfit.bottom", "skirt")]),
    (["shorts", "短裤", "ショートパンツ"], "bottom", [("outfit.bottom", "shorts")]),
    (["pants", "trousers", "jeans", "裤子", "长裤", "牛仔裤", "ズボン", "パンツ", "ジーンズ"], "bottom",
     [("outfit.bottom", "pants")]),
    (["stockings", "tights", "长筒袜", "丝袜", "タイツ", "ニーソ"], "socks", [("outfit.legwear", "stockings")]),
    (["socks", "袜", "袜子", "靴下", "ソックス"], "socks", [("outfit.legwear", "socks")]),
    (["shoes", "boots", "鞋", "靴", "ブーツ"], "shoes", []),
    (["scarf", "围巾", "マフラー", "スカーフ"], "neck", [("outfit.neck", "scarf")]),
    (["necktie", "tie", "领带", "ネクタイ"], "neck", [("outfit.neck", "tie")]),
    (["bow tie", "bowtie", "领结", "蝶ネクタイ"], "neck", [("outfit.neck", "bow")]),
    (["glasses", "spectacles", "眼镜", "眼鏡", "メガネ", "めがね"], "+glasses", [("+", "glasses")]),
    (["cat ears", "cat-eared", "cat eared", "catgirl", "cat girl", "nekomimi", "猫耳", "猫娘", "ネコミミ", "ねこみみ"],
     "+cat_ears", [("+", "cat_ears")]),
    (["ribbon", "hair bow", "蝴蝶结", "发带", "リボン"], "+ribbon", [("+", "ribbon")]),
    (["flower", "花", "花飾り", "髪飾り", "hair ornament", "头花"], "+flower", [("+", "flower")]),
    (["hairpin", "hair clip", "hair pin", "clip", "发卡", "发夹", "ヘアピン"], "+clip", [("+", "clip")]),
    (["beret", "贝雷帽", "ベレー帽", "ベレー"], "+beret", [("+", "beret")]),
    (["beanie", "knit cap", "毛线帽", "ニット帽", "hat", "帽子", "帽"], "+beanie", [("+", "beanie")]),
    (["headband", "maid headband", "发箍", "头饰", "カチューシャ", "ヘッドドレス"], "+headband", [("+", "headband")]),
    (["headphones", "headphone", "耳机", "ヘッドホン", "ヘッドフォン"], "+headphones", [("+", "headphones")]),
    (["ahoge", "呆毛", "アホ毛"], "+ahoge", [("+", "ahoge")]),
    (["halo", "angel", "光环", "天使", "エンジェル"], "+halo", [("+", "halo")]),
    (["horns", "devil", "demon", "犄角", "恶魔", "悪魔", "角が"], "+horns", [("+", "horns")]),
    (["tall", "高个", "个子高", "高挑", "背が高い", "長身"], None, [("proportion", "tall")]),
    (["small", "tiny", "petite", "矮", "小个", "娇小", "小柄", "ちび"], None, [("proportion", "short")]),
    (["programmer", "coder", "developer", "engineer", "hacker", "laptop", "程序员", "码农", "工程师", "电脑",
      "プログラマー", "プログラマ", "エンジニア", "パソコン"], None, [("work", "laptop")]),
    (["book", "books", "reader", "reading", "bookworm", "scholar", "librarian", "书", "读书", "看书", "图书",
      "読書", "文学"], None, [("work", "book")]),
    (["broom", "sweeping", "扫帚", "打扫", "掃除", "ほうき"], None, [("work", "broom")]),
    (["girl", "woman", "lady", "she", "her", "女孩", "少女", "女生", "女の子", "彼女"], None, [("gender", "girl")]),
    (["boy", "man", "guy", "he", "his", "男孩", "少年", "男生", "男の子"], None, [("gender", "boy")]),
]

CLAUSE = re.compile(r"[,，、。;；.!！?？\n]|\band\b|\bwith\b|\bwearing\b|和|与|と|で|穿着|戴着|着")


def _patterns():
    table = []
    for name, words in COLOUR_WORDS.items():
        for w in words:
            table.append((w, ("colour", COLOURS[name])))
    for words, target, sets in WORDS:
        for w in words:
            table.append((w, ("word", target, sets)))
    table.sort(key=lambda item: -len(item[0]))
    return table


PATTERNS = _patterns()


def _find(text):
    """Every word found in the text, longest first and without overlaps: (start, end, meaning)."""
    taken = [False] * len(text)
    found = []
    for word, meaning in PATTERNS:
        ascii_word = word.isascii()
        start = 0
        while True:
            i = text.find(word, start)
            if i < 0:
                break
            j = i + len(word)
            start = i + 1
            if any(taken[i:j]):
                continue
            if ascii_word and ((i > 0 and text[i - 1].isascii() and text[i - 1].isalnum())
                               or (j < len(text) and text[j].isascii() and text[j].isalpha() and text[j] != "s")):
                continue
            for k in range(i, j):
                taken[k] = True
            found.append((i, j, meaning))
    found.sort(key=lambda f: f[0])
    return found


def describe(text):
    """A partial spec from words, and notes on what was read. Colours go to the nearest thing in the same clause
    that can have one (the one after the colour first: "blue hair", "蓝色短发"); a clause with colours and nothing
    to give them to continues the clause before it ("a maid outfit in black and white")."""
    text = text.lower()
    found = _find(text)
    spec, notes, gender = {}, [], None
    accessories, colours_of = [], {}

    def put(path, value):
        if path == "+":
            if value not in accessories:
                accessories.append(value)
            return
        node = spec
        keys = path.split(".")
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        node[keys[-1]] = value

    for _, _, meaning in found:
        if meaning[0] == "word":
            for path, value in meaning[2]:
                if path == "gender":
                    gender = gender or value
                else:
                    put(path, value)

    # Clauses, by position: words in one clause belong together.
    cuts = [0] + [m.end() for m in CLAUSE.finditer(text)] + [len(text) + 1]

    def clause_of(pos):
        for k in range(len(cuts) - 1):
            if cuts[k] <= pos < cuts[k + 1]:
                return k
        return len(cuts) - 2

    modifier_at = {}
    for word, light in MODIFIERS.items():
        for m in re.finditer(re.escape(word), text):
            modifier_at[m.end()] = light
            modifier_at[m.end() + 1] = light

    last_target = None
    by_clause = {}
    for start, end, meaning in found:
        by_clause.setdefault(clause_of(start), []).append((start, end, meaning))
    for k in sorted(by_clause):
        items = by_clause[k]
        targets = [(s, e, m[1]) for s, e, m in items if m[0] == "word" and m[1]]
        for n, (s, e, m) in enumerate(items):
            if m[0] != "colour":
                continue
            if text[s:e] in MODIFIER_ONLY and n + 1 < len(items) and items[n + 1][2][0] == "colour" \
                    and items[n + 1][0] - e <= 2:
                continue
            value = m[1]
            light = modifier_at.get(s)
            if light:
                value = shade(value, light)
            if targets:
                after = [t for t in targets if t[0] >= e]
                before = [t for t in targets if t[1] <= s]
                best = None
                if after:
                    best = min(after, key=lambda t: t[0] - e)
                if before:
                    near = max(before, key=lambda t: t[1])
                    if best is None or s - near[1] < best[0] - e:
                        best = near
                target = best[2]
            elif last_target:
                target = last_target
            else:
                notes.append(f"colour {text[s:e]!r} has nothing to belong to")
                continue
            colours_of.setdefault(target, []).append(value)
            last_target = target
        if targets:
            last_target = targets[-1][2]

    for target, values in colours_of.items():
        first = values[0]
        if target == "hair":
            put("hair.color", first)
        elif target == "eyes":
            put("eyes.color", first)
        elif target == "skin":
            put("skin", first)
        elif target == "outfit":
            put("outfit.main", first)
            if len(values) > 1:
                put("outfit.secondary", values[1])
        elif target == "neck":
            put("accent", first)
        elif target == "bottom":
            if spec.get("outfit", {}).get("bottom") in ("pants", "shorts"):
                put("outfit.pants", first)
            if spec.get("outfit", {}).get("type") in ("hoodie", "shirt", None):
                put("outfit.secondary", first)
        elif target == "socks":
            put("outfit.socks", first)
        elif target == "shoes":
            put("outfit.shoes", first)
        elif target.startswith("+"):
            name = target[1:]
            if name in accessories:
                accessories[accessories.index(name)] = {"type": name, "color": first}

    if accessories:
        spec["accessories"] = accessories
    if "accessories" in spec and any((a if isinstance(a, str) else a["type"]) == "headband" for a in accessories) \
            and spec.get("outfit", {}).get("type") is None and "maid" in text:
        put("outfit.type", "maid")
    outfit = spec.get("outfit", {})
    if gender == "boy":
        spec.setdefault("hair", {}).setdefault("length", "short")
        if "type" not in outfit:
            put("outfit.type", "shirt")
    if gender == "girl" and spec.get("outfit", {}).get("type") in ("hoodie", "shirt", None):
        spec.setdefault("outfit", {}).setdefault("bottom", "skirt")
    if spec.get("outfit", {}).get("type") == "coat":
        spec["outfit"].pop("bottom", None)
    if spec.get("outfit", {}).get("type") in ("maid", "dress", "sailor"):
        spec["outfit"].pop("bottom", None)
    if gender:
        notes.append(f"read as a {gender}")
    return spec, notes
