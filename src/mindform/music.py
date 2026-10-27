"""A tiny melody notation for `xirang.play` (docs/design/M6.md §1.3).

Tokens are separated by spaces: a pitch such as `C4`, `F#5`, `Bb3`, or `R` for a
rest, optionally followed by `:beats` (default 1; decimals or fractions such as
`1/2`). Chords join pitches with `+` (`C4+E4+G4:2`). `|` marks bars and is only
for readability. Limits keep a performance short: at most MAX_TOKENS tokens,
MAX_SECONDS seconds, a bpm between MIN_BPM and MAX_BPM, pitches A0..C8.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

MAX_TOKENS = 64
MAX_SECONDS = 30.0
MIN_BPM, MAX_BPM, DEFAULT_BPM = 40, 200, 96
MIN_MIDI, MAX_MIDI = 21, 108  # A0 .. C8
MIN_BEATS, MAX_BEATS = Fraction(1, 8), Fraction(8)
SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
PITCH_RE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d)$")
TOKEN_RE = re.compile(r"^([^:]+)(?::([0-9./]+))?$")


class NotationError(ValueError):
    pass


@dataclass(frozen=True)
class Note:
    t: float  # start, in beats from the beginning
    d: float  # length in beats
    midi: tuple[int, ...]  # empty for a rest

    def to_json(self) -> dict:
        return {"t": round(self.t, 4), "d": round(self.d, 4), "midi": list(self.midi)}


def pitch_to_midi(text: str) -> int:
    m = PITCH_RE.match(text)
    if not m:
        raise NotationError(f"{text!r} is not a pitch (write e.g. C4, F#5, Bb3)")
    letter, accidental, octave = m.group(1).upper(), m.group(2), int(m.group(3))
    midi = 12 * (octave + 1) + SEMITONES[letter] + {"#": 1, "b": -1, "": 0}[accidental]
    if not MIN_MIDI <= midi <= MAX_MIDI:
        raise NotationError(f"{text} is outside the instrument's range (A0..C8)")
    return midi


def _beats(text: str | None) -> Fraction:
    if text is None:
        return Fraction(1)
    try:
        beats = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise NotationError(f"{text!r} is not a number of beats (write e.g. :2, :0.5 or :1/2)") from None
    if not MIN_BEATS <= beats <= MAX_BEATS:
        raise NotationError(f"a note lasts between 1/8 and 8 beats, not {text}")
    return beats


def parse(notes: str, bpm: int = DEFAULT_BPM) -> tuple[list[Note], int]:
    """Parse a melody into notes (in beats) and its total length in milliseconds."""
    if not MIN_BPM <= bpm <= MAX_BPM:
        raise NotationError(f"bpm must be between {MIN_BPM} and {MAX_BPM}")
    tokens = [t for t in notes.replace("|", " ").split() if t]
    if not tokens:
        raise NotationError("no notes (write e.g. 'C4 E4 G4:2')")
    if len(tokens) > MAX_TOKENS:
        raise NotationError(f"{len(tokens)} notes is too long; at most {MAX_TOKENS}")
    out: list[Note] = []
    t = Fraction(0)
    for i, tok in enumerate(tokens, 1):
        m = TOKEN_RE.match(tok)
        if not m:
            raise NotationError(f"note {i} ({tok!r}) is malformed")
        head, beats = m.group(1), _beats(m.group(2))
        try:
            midi = () if head in ("R", "r") else tuple(pitch_to_midi(p) for p in head.split("+"))
        except NotationError as exc:
            raise NotationError(f"note {i}: {exc}") from None
        out.append(Note(float(t), float(beats), midi))
        t += beats
    ms = int(float(t) * 60_000 / bpm)
    if ms > MAX_SECONDS * 1000:
        raise NotationError(f"the piece lasts {ms / 1000:.1f} s at {bpm} bpm; at most {MAX_SECONDS:.0f} s")
    if not any(n.midi for n in out):
        raise NotationError("only rests: nothing would sound")
    return out, ms
