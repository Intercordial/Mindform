"""The library's melody examples fit Xirang's play notation (the library is the mind's, the notation Xirang's)."""

import re

import pytest

from mind_tests.test_library import LIBRARY, NOTES
from xirang import music


@pytest.mark.spec("L-7")
def test_melody_examples_fit_the_play_notation():
    blocks = []
    for path in sorted((LIBRARY / "texts").rglob("*.md")):
        blocks += NOTES.findall(path.read_text(encoding="utf-8"))
    assert len(blocks) >= 10
    titles = " ".join(head for head, _ in blocks)
    for name in ("さくらさくら", "小星星", "欢乐颂", "茉莉花"):
        assert name in titles
    for head, notes in blocks:
        bpm = int(re.search(r"bpm=(\d+)", head).group(1))
        parsed, ms = music.parse(notes, bpm)  # raises NotationError when a limit is broken
        assert parsed and ms <= music.MAX_SECONDS * 1000
