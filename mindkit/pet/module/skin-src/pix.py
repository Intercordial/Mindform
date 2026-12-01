"""Pixels: a canvas, sprites written as text, and PNG files. Standard library only."""

import struct
import zlib

CLEAR = (0, 0, 0, 0)


def rgb(text, alpha=255):
    """'#rrggbb' as an RGBA tuple."""
    text = text.lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16), alpha)


class Canvas:
    """A grid of RGBA pixels. Outside the grid everything is clear and writing does nothing."""

    def __init__(self, w, h, fill=CLEAR):
        self.w, self.h = w, h
        self.px = [[fill] * w for _ in range(h)]

    def copy(self):
        other = Canvas(self.w, self.h)
        other.px = [row[:] for row in self.px]
        return other

    def get(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.px[y][x]
        return CLEAR

    def put(self, x, y, colour):
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[y][x] = colour

    def blend(self, x, y, colour):
        """Put a colour over what is there, honouring its alpha."""
        if not (0 <= x < self.w and 0 <= y < self.h) or colour[3] == 0:
            return
        under = self.px[y][x]
        if colour[3] == 255 or under[3] == 0:
            self.px[y][x] = colour
            return
        a = colour[3] / 255
        b = under[3] / 255 * (1 - a)
        out = a + b
        self.px[y][x] = tuple(round((colour[i] * a + under[i] * b) / out) for i in range(3)) + (round(out * 255),)

    def stamp(self, src, x=0, y=0, only_on=None, flip=False):
        """Draw another canvas onto this one with its top-left corner at (x, y).

        `only_on`: a set of colours; pixels land only where this canvas has one of them (an eye lands on skin and
        not on the hair that hangs over it). `flip` mirrors the source left to right.
        """
        for sy in range(src.h):
            row = src.px[sy]
            for sx in range(src.w):
                colour = row[src.w - 1 - sx] if flip else row[sx]
                if colour[3] == 0:
                    continue
                if only_on is not None and self.get(x + sx, y + sy) not in only_on:
                    continue
                self.blend(x + sx, y + sy, colour)
        return self

    def flipped(self):
        other = Canvas(self.w, self.h)
        other.px = [row[::-1] for row in self.px]
        return other

    def outline(self, colour):
        """Surround everything drawn so far with a line one pixel thick (edge neighbours only, so the line steps
        diagonally and stays thin)."""
        marks = []
        for y in range(self.h):
            for x in range(self.w):
                if self.px[y][x][3] != 0:
                    continue
                if (self.get(x - 1, y)[3] or self.get(x + 1, y)[3] or self.get(x, y - 1)[3] or self.get(x, y + 1)[3]):
                    marks.append((x, y))
        for x, y in marks:
            self.px[y][x] = colour
        return self

    def rect(self, x, y, w, h, colour):
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.put(xx, yy, colour)
        return self

    def line(self, x0, y0, x1, y1, colour):
        """A line one pixel thick from (x0, y0) to (x1, y1), both included."""
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            self.put(x0, y0, colour)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy
        return self

    def recolour(self, fn):
        """Pass every pixel that is not clear through fn(colour) -> colour."""
        for row in self.px:
            for x, colour in enumerate(row):
                if colour[3]:
                    row[x] = fn(colour)
        return self

    def bounds(self):
        """(x0, y0, x1, y1) of what is drawn, both corners included; None when empty."""
        xs = [x for row in self.px for x, c in enumerate(row) if c[3]]
        ys = [y for y, row in enumerate(self.px) if any(c[3] for c in row)]
        if not xs:
            return None
        return min(xs), min(ys), max(xs), max(ys)


def sprite(text, legend):
    """A canvas from rows of characters; `legend` maps a character to a colour. Blank lines are dropped and every
    row must have the same length, so a typo shows up at once."""
    rows = [line.strip() for line in text.strip().splitlines() if line.strip()]
    width = len(rows[0])
    canvas = Canvas(width, len(rows))
    for y, row in enumerate(rows):
        if len(row) != width:
            raise ValueError(f"row {y} is {len(row)} wide, expected {width}: {row!r}")
        for x, ch in enumerate(row):
            if ch not in legend:
                raise ValueError(f"unknown character {ch!r} in row {y}: {row!r}")
            canvas.px[y][x] = legend[ch]
    return canvas


def strip(frames):
    """Frames of one size side by side: the strip one animation is stored as."""
    w, h = frames[0].w, frames[0].h
    out = Canvas(w * len(frames), h)
    for i, frame in enumerate(frames):
        if (frame.w, frame.h) != (w, h):
            raise ValueError("frames of one animation must have one size")
        for y in range(h):
            out.px[y][i * w:(i + 1) * w] = frame.px[y]
    return out


def scaled(canvas, n):
    """Every pixel n times as large, without smoothing."""
    out = Canvas(canvas.w * n, canvas.h * n)
    for y, row in enumerate(canvas.px):
        wide = [c for c in row for _ in range(n)]
        for k in range(n):
            out.px[y * n + k] = wide[:]
    return out


def png_bytes(canvas):
    """The canvas as an 8-bit RGBA PNG. The same pixels always give the same bytes."""
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = bytearray()
    for row in canvas.px:
        raw.append(0)  # filter: none
        for colour in row:
            # A clear pixel is always stored as 0,0,0,0, whatever colour it had.
            raw.extend(colour if colour[3] else CLEAR)
    header = struct.pack(">IIBBBBB", canvas.w, canvas.h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def write_png(path, canvas):
    with open(path, "wb") as f:
        f.write(png_bytes(canvas))
