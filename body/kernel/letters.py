"""The letters: what the mind writes to the owner when a bubble is too short. They belong to the kernel, not to a
body: the kernel keeps them in `.mindform/letters.json` (the one record), hands them all to the body the mind is in,
and to the next body when it moves. A body says when the owner first opened one (`read`); the kernel notes it and
tells the mind, once.

The rules of a letter, its id and the limits are those the pet module had when it kept the letters itself.
"""

from __future__ import annotations

import json
import logging
import math
import re
import secrets
import time
from pathlib import Path

import durable

log = logging.getLogger("kernel")

TITLE_LIMIT = 200  # characters of the title of a letter
BODY_LIMIT = 100_000  # characters of the body of a letter
KEPT = 100  # letters kept at most; the oldest go first
SIZE_LIMIT = 4 * 1024 * 1024  # the data of a `letters` signal, as JSON; the oldest letters go first
LETTER_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
SHOWN = ("id", "title", "body", "time", "read")


def number(value):
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def read_letter(data):
    """A `letter` signal's data as a letter without its "id" and "time": {"title", "body"}, and the id it asks for
    (None: one is to be given). Raises ValueError with the reason when it is not a letter."""
    if not isinstance(data, dict):
        raise ValueError('a letter is an object: {"id"?, "title", "body"}')
    title, body, wanted = data.get("title"), data.get("body"), data.get("id")
    if not isinstance(title, str) or not title.strip() or len(title.strip()) > TITLE_LIMIT:
        raise ValueError(f'a letter needs a "title": text of 1 to {TITLE_LIMIT} characters')
    if not isinstance(body, str) or not body.strip():
        raise ValueError('a letter needs a "body": text that is not empty')
    if len(body) > BODY_LIMIT:
        raise ValueError(f'the "body" of a letter is {len(body)} characters; the limit is {BODY_LIMIT}')
    if wanted is not None and not (isinstance(wanted, str) and LETTER_ID.match(wanted)):
        raise ValueError('the "id" of a letter is 1 to 64 letters, digits and . _ : -; or leave it out')
    try:
        (title + body).encode()
    except UnicodeEncodeError:
        raise ValueError("a letter holds a string that is not Unicode text") from None
    return {"title": " ".join(title.split()), "body": body.strip("\n").rstrip()}, wanted


def well_formed(letter):
    """Is a letter read from a file well-formed?"""
    try:
        read_letter(letter)
    except ValueError:
        return False
    when = letter.get("read")
    return (
        isinstance(letter.get("id"), str)
        and LETTER_ID.match(letter["id"]) is not None
        and number(letter.get("time"))
        and (when is None or number(when))
    )


def size(letter):
    return len(json.dumps(letter, ensure_ascii=False).encode())


def load(path):
    """The well-formed letters of a file, as a list; [] when there is none or it cannot be read."""
    try:
        letters = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        log.warning("the letters cannot be read from %s, none are taken: %s", path, exc)
        return []
    if not isinstance(letters, list):
        log.warning("%s is not a list of letters, none are taken", path)
        return []
    return well_formed_of(letters, path)


def well_formed_of(letters, path):
    good = [letter for letter in letters if isinstance(letter, dict) and well_formed(letter)]
    if len(good) < len(letters):
        log.warning("%d malformed letters in %s are left out", len(letters) - len(good), path)
    return good


class Letters:
    """`.mindform/letters.json`: the letters, the oldest first, each {"id", "title", "body", "time", "read"}.

    When the file does not exist yet, the letters a body module kept itself (`.mindform/modules/*/letters.json`, as
    the pet module did) are taken over once. `untold` lists those of them that were opened and that the mind has not
    heard of, each with the name of the module that kept it."""

    def __init__(self, runtime):
        self.path = Path(runtime) / "letters.json"
        self.untold = []
        if self.path.exists() or durable.backup_of(self.path).exists():
            kept, _ = durable.load_json(self.path, [], list, log)  # one that cannot be read is set aside; then the backup
            self.items = [{key: letter.get(key) for key in SHOWN} for letter in well_formed_of(kept, self.path)]
        else:
            self.items = self.take_over(Path(runtime) / "modules")

    def take_over(self, modules):
        found = {}
        for path in sorted(modules.glob("*/letters.json")):
            for letter in load(path):
                found[letter["id"]] = letter
                if letter["read"] is not None and letter.get("told") is False:
                    self.untold.append((path.parent.name, letter))
        if not found:
            return []
        log.info("took over %d letters from %s", len(found), ", ".join(str(p) for p in modules.glob("*/letters.json")))
        self.items = sorted(({key: letter.get(key) for key in SHOWN} for letter in found.values()), key=lambda letter: letter["time"])
        self.trim()
        self.save()
        return self.items

    def trim(self):
        while len(self.items) > 1 and (len(self.items) > KEPT or sum(map(size, self.items)) > SIZE_LIMIT):
            self.items.pop(0)

    def save(self):
        try:
            durable.write_json(self.path, self.items, backup=True, indent=2)
        except OSError as exc:
            log.warning("the letters cannot be written to %s: %s", self.path, exc)

    def add(self, data):
        """Keep a letter; a letter with the id of one kept replaces it, unread again. Returns the letter kept.
        Raises ValueError when it is not a letter."""
        letter, wanted = read_letter(data)
        ids = {other["id"] for other in self.items}
        while wanted is None or wanted in ids and data.get("id") is None:  # an id made up is new; one given may replace
            wanted = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
        letter = {"id": wanted, **letter, "time": time.time(), "read": None}
        self.items = [other for other in self.items if other["id"] != wanted] + [letter]
        self.trim()
        self.save()
        return letter

    def find(self, letter_id):
        return next((letter for letter in self.items if letter["id"] == letter_id), None)

    def opened(self, letter_id, when=None):
        """The owner opened a letter. Returns the letter the first time, None when it is not kept or was read."""
        letter = self.find(letter_id)
        if letter is None or letter["read"] is not None:
            return None
        letter["read"] = when if number(when) else time.time()
        self.save()
        return letter

    def shown(self):
        return [dict(letter) for letter in self.items]
