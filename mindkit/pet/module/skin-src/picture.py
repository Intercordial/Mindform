"""Colours from a reference picture: a PNG reader and a guess at the colours of hair, eyes, skin and clothes.

No learning, only counting: the background is the colour most common on the border; the figure is what is not
background; its top third gives the hair, its lower part the clothes, its middle the skin and the eyes. It works best
on a picture of one character, front on, on a plain background.
"""

import colorsys
import struct
import zlib

from pix import Canvas


class PictureError(ValueError):
    pass


def read_png(path):
    """A PNG file as a Canvas. Every colour type, bit depths up to 8 and 16; not interlaced."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise PictureError(f"{path}: not a PNG (only PNG pictures can be read)")
    pos, idat, plte, trns = 8, [], None, None
    width = height = depth = ctype = None
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if interlace:
                raise PictureError(f"{path}: interlaced PNG is not supported")
        elif kind == b"PLTE":
            plte = [tuple(body[i:i + 3]) for i in range(0, len(body), 3)]
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if width is None or not idat:
        raise PictureError(f"{path}: a PNG without image data")
    if width * height > 16_000_000:
        raise PictureError(f"{path}: the picture is too large")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    bits = channels * depth
    stride = (width * bits + 7) // 8
    step = max(1, bits // 8)
    raw = zlib.decompress(b"".join(idat))
    rows, prev = [], bytearray(stride)
    for y in range(height):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - step] if i >= step else 0
            b = prev[i]
            c = prev[i - step] if i >= step else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line)
        prev = line

    def samples(line):
        if depth == 8:
            return list(line)
        if depth == 16:
            return [line[i] for i in range(0, len(line), 2)]
        out, mask = [], (1 << depth) - 1
        for byte in line:
            for shift in range(8 - depth, -1, -depth):
                out.append((byte >> shift) & mask)
        return out

    canvas = Canvas(width, height)
    scale = 255 // ((1 << depth) - 1) if depth < 8 else 1
    for y, line in enumerate(rows):
        s = samples(line)
        for x in range(width):
            v = s[x * channels:(x + 1) * channels]
            if ctype == 0:
                g = v[0] * scale
                colour = (g, g, g, 255)
            elif ctype == 2:
                colour = (v[0], v[1], v[2], 255)
            elif ctype == 3:
                r, g, b = plte[v[0]]
                alpha = trns[v[0]] if trns and v[0] < len(trns) else 255
                colour = (r, g, b, alpha)
            elif ctype == 4:
                colour = (v[0], v[0], v[0], v[1])
            else:
                colour = tuple(v)
            canvas.px[y][x] = colour
    return canvas


def _hsv(c):
    return colorsys.rgb_to_hsv(c[0] / 255, c[1] / 255, c[2] / 255)


def _distance(a, b):
    return sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5


def _skinlike(c):
    h, s, v = _hsv(c)
    return (h < 0.11 or h > 0.95) and 0.08 <= s <= 0.6 and v >= 0.55


def _clusters(pixels):
    """Colours grouped in buckets of 16 levels a channel, largest first: [(count, mean colour)]."""
    buckets = {}
    for c in pixels:
        key = (c[0] >> 4, c[1] >> 4, c[2] >> 4)
        n, r, g, b = buckets.get(key, (0, 0, 0, 0))
        buckets[key] = (n + 1, r + c[0], g + c[1], b + c[2])
    # Merge neighbouring buckets into the largest one near them, so a soft gradient counts as one colour.
    order = sorted(buckets.items(), key=lambda kv: (-kv[1][0], kv[0]))
    merged = []
    for key, (n, r, g, b) in order:
        mean = (r / n, g / n, b / n)
        for group in merged:
            if _distance(group[1], mean) < 40:
                total = group[0] + n
                group[1] = tuple((group[1][i] * group[0] + mean[i] * n) / total for i in range(3))
                group[0] = total
                break
        else:
            merged.append([n, mean])
    merged.sort(key=lambda g: (-g[0], g[1]))
    return [(n, tuple(round(v) for v in mean)) for n, mean in merged]


def _hex(c):
    return "#%02x%02x%02x" % tuple(c[:3])


def palette(canvas):
    """A partial spec: the colours of hair, eyes, skin and outfit found in the picture."""
    step = max(1, max(canvas.w, canvas.h) // 160)      # look at about 160 x 160 points, whatever the size
    w, h = (canvas.w + step - 1) // step, (canvas.h + step - 1) // step
    grid = [[canvas.px[y * step][x * step] for x in range(w)] for y in range(h)]

    # The background: what is clear, or near the commonest border colour and reachable from the border.
    border = [grid[y][x] for y in range(h) for x in range(w) if (x in (0, w - 1) or y in (0, h - 1))
              and grid[y][x][3] >= 128]
    background = _clusters(border)[0][1] if border else None

    def like_background(c):
        return c[3] < 128 or (background is not None and _distance(c, background) < 40)

    outside = [[False] * w for _ in range(h)]
    todo = [(x, y) for y in range(h) for x in range(w) if (x in (0, w - 1) or y in (0, h - 1))]
    while todo:
        x, y = todo.pop()
        if 0 <= x < w and 0 <= y < h and not outside[y][x] and like_background(grid[y][x]):
            outside[y][x] = True
            todo += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]

    body = [(x, y, grid[y][x]) for y in range(h) for x in range(w) if not outside[y][x]]
    if len(body) < 20:
        raise PictureError("no figure found in the picture: is it all one colour?")
    # The line colour: what lies along the edge of the figure.
    edge = [c for x, y, c in body if any(0 <= x + dx < w and 0 <= y + dy < h and outside[y + dy][x + dx]
                                         for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))]
    line = _clusters(edge)[0][1] if edge else None
    ys = sorted(y for _, y, _ in body)
    top, bottom = ys[len(ys) // 50], ys[-1 - len(ys) // 50]
    span = max(1, bottom - top)

    def band(a, b, lines=False):
        return [c for x, y, c in body if top + a * span <= y <= top + b * span
                and (lines or line is None or _distance(c, line) > 30)]

    out = {}
    hair = [g for g in _clusters([c for c in band(0, 0.3) if not _skinlike(c)]) if g[0] >= 3]
    crown = [c for c in band(0, 0.3, lines=True) if not _skinlike(c)]
    if line is not None and crown and len([c for c in crown if _distance(c, line) <= 30]) > 0.4 * len(crown):
        # Most of the top is the colour of the lines: the hair is that dark.
        hair = _clusters(crown)[:1] + hair
    if hair:
        out["hair"] = {"color": _hex(hair[0][1])}
    skin = [g for g in _clusters([c for c in band(0.2, 0.55) if _skinlike(c)]) if g[0] >= 3]
    if skin:
        out["skin"] = _hex(skin[0][1])
    near = [g[1] for g in hair[:3]] + [g[1] for g in skin[:2]]
    eyes = [g for g in _clusters([c for c in band(0.25, 0.42) if not _skinlike(c)])
            if all(_distance(g[1], n) > 50 for n in near) and _hsv(g[1])[1] > 0.25]
    if eyes:
        eyes.sort(key=lambda g: (-_hsv(g[1])[1] * _hsv(g[1])[2] * min(g[0], 12), g[1]))
        out["eyes"] = {"color": _hex(eyes[0][1])}
    clothes = [g for g in _clusters([c for c in band(0.55, 1.0) if not _skinlike(c)])
               if all(_distance(g[1], n) > 50 for n in near[:1])]
    if clothes:
        outfit = {"main": _hex(clothes[0][1])}
        rest = [g for g in clothes[1:] if _distance(g[1], clothes[0][1]) > 70 and g[0] >= 3]
        if rest:
            outfit["secondary"] = _hex(rest[0][1])
        out["outfit"] = outfit
    return out
