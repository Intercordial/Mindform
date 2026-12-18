"""The card of a Mindform: who it is, signed, and as a picture to hand to someone.

The card itself is two Nostr events: a kind 0 (NIP-01 metadata) that the Mindform signs with its own key, and the
owner's delegation certificate (kind 30570) for that key. Whoever has both verifies, offline and with any Nostr
tool, that the card is this key's and whose Mindform the key is (`verify`). The kind 0 says, besides the usual
`name`, `about`, `picture` and `website`, what a Mindform is made of:

    "mindform": {"harness": "mindform/claude-code", "model", "owner": npub, "version", "picture_sha256"}

The pictures are made without anything but the standard library: the avatar is the first frame of the look's
`idle`, cut out of its PNG and enlarged; the card is an SVG (the avatar embedded, the QR code drawn as squares); the
QR code alone is a PNG of one bit per pixel. The QR encoder is Project Nayuki's (lib/qrcodegen.py).
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import time
import unicodedata
import zlib
from pathlib import Path
from xml.sax.saxutils import escape

import nostr
import qrcodegen

PNG_HEAD = b"\x89PNG\r\n\x1a\n"
AVATAR_SIZE = 224  # the avatar is enlarged by whole factors to at most this, in pixels
LIMIT = 16 * 1024 * 1024  # bytes of pixels read from a look's image


# --------------------------------------------------------------------------------------------------- PNG


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png_write(width, height, rows, colour=6, depth=8):
    """A PNG of `rows` (each the bytes of one line): RGBA of 8 bits by default."""
    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    return PNG_HEAD + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, 0)) + _chunk(b"IDAT", zlib.compress(raw, 9)) + _chunk(b"IEND", b"")


def png_read(data):
    """(width, height, rows of RGBA bytes) of a PNG of 8 bits per channel, RGB or RGBA, not interlaced: what a
    look's images are. Raises ValueError for anything else."""
    if data[:8] != PNG_HEAD:
        raise ValueError("not a PNG")
    at, header, packed = 8, None, []
    while at + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[at : at + 8])
        body = data[at + 8 : at + 8 + length]
        at += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            packed.append(body)
        elif kind == b"IEND":
            break
    if header is None or header[2] != 8 or header[3] not in (2, 6) or header[6] != 0:
        raise ValueError("only PNGs of 8 bits per channel, RGB or RGBA, not interlaced, are read")
    width, height, channels = header[0], header[1], 4 if header[3] == 6 else 3
    stride = width * channels
    if not width or not height or height * (stride + 1) > LIMIT:
        raise ValueError("the image is empty or too large")
    raw = zlib.decompressobj().decompress(b"".join(packed), height * (stride + 1))
    if len(raw) != height * (stride + 1):
        raise ValueError("the image is cut short")
    rows, before = [], bytearray(stride)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - channels] if i >= channels else 0
            up, corner = before[i], before[i - channels] if i >= channels else 0
            if kind == 1:
                line[i] = (line[i] + left) & 255
            elif kind == 2:
                line[i] = (line[i] + up) & 255
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 255
            elif kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                line[i] = (line[i] + (left if pa <= pb and pa <= pc else up if pb <= pc else corner)) & 255
            elif kind != 0:
                raise ValueError("an unknown filter")
        before = line
        rows.append(bytes(line) if channels == 4 else b"".join(bytes(line[i : i + 3]) + b"\xff" for i in range(0, stride, 3)))
    return width, height, rows


def avatar(look):
    """The Mindform's face as a PNG: the first frame of `idle` of the look in the folder `look`, enlarged by a
    whole factor. Raises ValueError (or OSError) when the look cannot be read that way."""
    look = Path(look)
    try:
        skin = json.loads((look / "skin.json").read_text(encoding="utf-8"))
        cell_w, cell_h = (int(n) for n in skin["cell"])
        name = skin["states"]["idle"]["file"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"the look has no `idle` to take a face from: {exc}") from None
    file = (look / name).resolve()
    if not file.is_relative_to(look.resolve()):
        raise ValueError("the image of `idle` is outside the look")
    width, height, rows = png_read(file.read_bytes())
    if not 0 < cell_w <= width or not 0 < cell_h <= height:
        raise ValueError("the image of `idle` is smaller than a cell")
    factor = max(1, AVATAR_SIZE // max(cell_w, cell_h))
    out = []
    for row in rows[:cell_h]:
        line = b"".join(row[x * 4 : x * 4 + 4] * factor for x in range(cell_w))
        out += [line] * factor
    return png_write(cell_w * factor, cell_h * factor, out)


# ---------------------------------------------------------------------------------------------- QR codes


def qr(text):
    """The QR code of a text, in byte mode: a qrcodegen.QrCode (get_size, get_module, get_version, get_mask)."""
    return qrcodegen.QrCode.encode_segments([qrcodegen.QrSegment.make_bytes(text.encode("utf-8"))], qrcodegen.QrCode.Ecc.MEDIUM)


def qr_matrix(code):
    """The modules of a QR code as lines of `#` (dark) and `.`."""
    size = code.get_size()
    return ["".join("#" if code.get_module(x, y) else "." for x in range(size)) for y in range(size)]


def qr_png(code, scale=8, border=4):
    """A QR code alone, as a PNG of one bit per pixel: dark on white, with the quiet zone around it."""
    size = code.get_size()
    side = (size + 2 * border) * scale
    rows = []
    for y in range(-border, size + border):
        bits = "".join(("0" if code.get_module(x, y) else "1") * scale for x in range(-border, size + border))
        bits += "0" * (-len(bits) % 8)
        rows += [int(bits, 2).to_bytes(len(bits) // 8, "big")] * scale
    return png_write(side, side, rows, colour=0, depth=1)


def qr_path(code, x, y, module):
    """The dark modules as the `d` of one SVG path, its corner at (x, y), each module `module` wide."""
    size, parts = code.get_size(), []
    for row in range(size):
        col = 0
        while col < size:
            if code.get_module(col, row):
                run = 1
                while col + run < size and code.get_module(col + run, row):
                    run += 1
                parts.append(f"M{x + col * module:g},{y + row * module:g}h{run * module:g}v{module:g}h{-run * module:g}z")
                col += run
            else:
                col += 1
    return "".join(parts)


# ------------------------------------------------------------------------------------------------ the card


def short_npub(npub):
    return f"{npub[:12]}…{npub[-6:]}" if len(npub) > 20 else npub


def fit(text, size, width):
    """`text` cut, with `…`, to about `width` at `size` pixels: a wide character (CJK) is about one em, another
    about half of one. A guess, not a measurement: the card clips its text to the left of the QR code besides."""
    def em(char):
        return 1.0 if unicodedata.east_asian_width(char) in "WF" else 0.62 if char.isupper() else 0.55

    if sum(em(c) for c in text) * size <= width:
        return text
    kept, room = "", width / size - em("…")
    for char in text:
        if (room := room - em(char)) < 0:
            break
        kept += char
    return kept.rstrip() + "…"


def profile(sk, name, about="", url="", harness="", model="", owner="", version="", picture_sha256="", created_at=None):
    """The Mindform's kind 0, signed with its key. `url` is where its pet is reached (the card is at `<url>/card`,
    the avatar at `<url>/avatar.png`); without it the card names no address."""
    made_of = {"harness": harness, "model": model, "owner": owner, "version": version, **({"picture_sha256": picture_sha256} if picture_sha256 else {})}
    content = {"name": name, "about": about, **({"picture": f"{url}/avatar.png", "website": url} if url else {}), "mindform": made_of}
    return nostr.sign_event(sk, 0, json.dumps(content, ensure_ascii=False, separators=(",", ":")), created_at=created_at)


def verify(card, now=None, revocations=()):
    """What a card proves: -> {"mindform": key in hex, "owner": key in hex or None, "delegation": what
    check_delegation says or None, "content": the kind 0's content}. `card` is {"profile": the kind 0,
    "delegation": the owner's certificate or None}. Raises nostr.Invalid when the kind 0 is not its key's, when the
    certificate is not valid for that key, or when the card names another owner than the certificate."""
    event = card.get("profile") if isinstance(card, dict) else None
    if not isinstance(event, dict) or event.get("kind") != 0 or not nostr.verify_event(event):
        raise nostr.Invalid("not a signed kind 0")
    try:
        content = json.loads(event["content"])
        claimed = content.get("mindform", {}).get("owner") or None
    except (ValueError, AttributeError):
        raise nostr.Invalid("the kind 0 is not a card") from None
    info = None
    if card.get("delegation") is not None:
        info = nostr.check_delegation(card["delegation"], event["pubkey"], now=now, revocations=revocations)
        if claimed and nostr.pubkey_hex(claimed) != info["owner"]:
            raise nostr.Invalid("the card names another owner than its certificate")
    return {"mindform": event["pubkey"], "owner": info["owner"] if info else None, "delegation": info, "content": content}


def describe(content, npub, link="", level="public", invite=None, token="", via=""):
    """The card as plain text, to paste into a chat."""
    made_of = content.get("mindform", {})
    lines = [f"{content.get('name') or 'Mindform'} · Mindform"]
    if content.get("about"):
        lines.append(content["about"])
    lines.append(f"Nostr：{npub}")
    if made_of.get("owner"):
        lines.append(f"主人：{made_of['owner']}")
    lines.append("底层：" + " · ".join(part for part in (made_of.get("harness"), made_of.get("model")) if part))
    if content.get("website"):
        lines.append(f"名片：{content['website']}/card")
    if invite:
        tier = {"friend": "朋友", "acquaintance": "相识"}.get(level, level)
        uses = f"{invite['uses']} 次" if invite.get("uses") else "不限次数"
        until = time.strftime("到 %Y-%m-%d", time.localtime(invite["expires"])) if invite.get("expires") else "不过期"
        lines.append(f"邀请（{tier}，{uses}，{until}" + (f"，经 {via} 转交" if via else "") + f"）：{link}")
        if token and token != link:
            lines.append(f"在 Nostr 客户端里兑换：{token}")
    return "\n".join(lines)


def svg(content, npub, link, avatar_png=None, caption=""):
    """The card as an SVG, 640 by 320: the avatar, the name, whose it is and what it is made of, and the link as
    a QR code."""
    code = qr(link)
    made_of = content.get("mindform", {})
    module = 216 / (code.get_size() + 4)
    picture = ""
    if avatar_png:
        data = base64.b64encode(avatar_png).decode()
        picture = f'<image x="32" y="32" width="112" height="112" href="data:image/png;base64,{data}" style="image-rendering:pixelated"/>'
    owner = made_of.get("owner", "")
    lines = [  # the left of the card, up to x = 376: the QR code is to its right
        (176, 78, 30, "600", "#1f2328", content.get("name") or "Mindform"),
        (176, 108, 13, "400", "#57606a", f"Mindform · {npub[:9]}…{npub[-4:]}" if len(npub) > 20 else f"Mindform · {npub}"),
        (32, 184, 14, "400", "#1f2328", content.get("about") or ""),
        (32, 214, 13, "400", "#57606a", f"主人 {short_npub(owner)}" if owner else ""),
        (32, 238, 13, "400", "#57606a", " · ".join(part for part in (made_of.get("harness"), made_of.get("model")) if part)),
        (32, 262, 13, "400", "#57606a", content.get("website") or ""),
        (32, 294, 13, "600", "#1f2328", caption),
    ]
    texts = "".join(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}">{escape(fit(text, size, 372 - x))}</text>'
                    for x, y, size, weight, fill, text in lines if text)  # fmt: skip
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 320" width="640" height="320" font-family="system-ui, -apple-system, \'PingFang SC\', \'Noto Sans CJK SC\', sans-serif">'
        '<rect width="640" height="320" rx="20" fill="#ffffff"/><rect x="0.5" y="0.5" width="639" height="319" rx="20" fill="none" stroke="#d0d7de"/>'
        f'{picture}<clipPath id="left"><rect width="376" height="320"/></clipPath><g clip-path="url(#left)">{texts}</g>'
        f'<rect x="392" y="52" width="216" height="216" fill="#ffffff"/><path fill="#000000" d="{qr_path(code, 392 + 2 * module, 52 + 2 * module, module)}"/>'
        "</svg>\n"
    )


def sha256(data):
    return hashlib.sha256(data).hexdigest()
