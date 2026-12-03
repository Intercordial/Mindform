"""Small files that must survive a power cut: written whole or not at all, and read back with care.

A laptop is closed, unplugged and shut down without warning, and Docker Desktop's file sharing does not always
keep what was written just before. A file is therefore written to a temporary file beside it, flushed to the disk
(`fsync`), and renamed over the old one; the folder is flushed too, so that the rename itself is kept. With
`backup`, the file it replaces is kept as `<name>.bak`: the last version that was whole.

`load_json` reads such a file. One that cannot be read is moved aside as `<name>.broken-<time>` and logged, and the
backup is read instead, if there is one; the caller gets the default when neither can be read, and can ask which
it got. `load_jsonl` reads a file of JSON lines and skips the lines that cannot be read (the last line of a file
that was being appended to when the power went).
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("durable")


def sync_dir(folder):
    """Flush a folder's entries (a rename in it) to the disk. Not every system can: then nothing happens."""
    try:
        fd = os.open(folder, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write(path, data, backup=False):
    """Replace a file with `data` (text or bytes), atomically and durably. With `backup`, the file replaced is kept
    as `<name>.bak`. Raises OSError as writing does."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.tmp")
    raw = data.encode("utf-8") if isinstance(data, str) else data
    with open(tmp, "wb") as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    if backup and path.exists():
        # The old file becomes the backup, then the new one takes its place. Between the two renames there is no
        # file, only the backup: `load_json` reads the backup then.
        os.replace(path, backup_of(path))
    os.replace(tmp, path)
    sync_dir(path.parent)


def write_json(path, value, backup=False, **dumps):
    write(path, json.dumps(value, ensure_ascii=False, **dumps), backup=backup)


def backup_of(path):
    path = Path(path)
    return path.with_name(f"{path.name}.bak")


def set_aside(path):
    """Move a file that cannot be read out of the way, keeping it for whoever wants to look. Returns its new path."""
    path = Path(path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    broken, n = path.with_name(f"{path.name}.broken-{stamp}"), 1
    while broken.exists():  # one set aside in the same second is kept too
        n += 1
        broken = path.with_name(f"{path.name}.broken-{stamp}-{n}")
    try:
        os.replace(path, broken)
    except OSError as exc:
        log.error("%s cannot be read, nor moved aside: %s", path, exc)
        return None
    return broken


def read_json(path):
    """The JSON value of a file. Raises FileNotFoundError, or ValueError when it is not whole JSON."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except UnicodeDecodeError as exc:
        raise ValueError(str(exc)) from None


def load_json(path, default, kind=None, logger=None):
    """A JSON file written by `write`, as `(value, source)`. `source` is "file", "backup", or "default" (nothing to
    read). A file that cannot be read, or whose value is not of the type `kind`, is set aside and logged at ERROR;
    then the backup is read, and failing that the default is returned. `default` is returned as it is."""
    path, logger = Path(path), logger or log
    missing = not path.exists()
    for source, candidate in (("file", path), ("backup", backup_of(path))):
        try:
            value = read_json(candidate)
            if kind is not None and not isinstance(value, kind):
                raise ValueError(f"a {type(value).__name__}, not a {kind.__name__}")
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            broken = set_aside(candidate)
            logger.error("%s cannot be read (%s); it is kept as %s", candidate, exc, broken.name if broken else "it is")
            continue
        if source == "backup":
            why = "is missing" if missing else "could not be read"
            logger.error("%s %s; its backup %s is read instead", path.name, why, candidate.name)
        return value, source
    return default, "default"


def load_jsonl(path, logger=None):
    """The values of a file of JSON lines, skipping (and logging) the lines that cannot be read. A last line cut
    short is ended, so that the next line appended is a line of its own."""
    path, logger = Path(path), logger or log
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return []
    if text and not text.endswith("\n"):
        try:
            with open(path, "a", encoding="utf-8") as out:
                out.write("\n")
        except OSError as exc:
            logger.warning("%s: the last line cannot be ended: %s", path, exc)
    values, bad = [], 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            values.append(json.loads(line))
        except ValueError:
            bad += 1
    if bad:
        logger.error("%s: %d line(s) cannot be read and are skipped", path, bad)
    return values
