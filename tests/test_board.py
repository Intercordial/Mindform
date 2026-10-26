import json

import pytest

from mindform.clock import Clock
from mindform.env.base import ModuleContext
from mindform.env.board import MAX_ITEMS, BoardEnv


async def board(path, agent, tmp_path):
    got = []
    env = BoardEnv(path, agent, agent.capitalize())
    d = tmp_path / agent
    d.mkdir(exist_ok=True)
    await env.start(ModuleContext(mind=agent, emit=got.append, clock=Clock(), state_dir=d))
    return env, got


@pytest.mark.spec("B-1")
async def test_board_is_shared_and_persistent(tmp_path):
    path = tmp_path / "shared" / "board.json"
    sora, mg = await board(path, "sora", tmp_path)
    nana, lg = await board(path, "nana", tmp_path)
    out = await nana.act("add", {"title": "春之歌", "detail": "奈奈写词，天野作曲，铃编曲"})
    assert out.content == "added b1: «春之歌»"
    assert lg == [] and mg[-1].stream == "changes" and "Nana put «春之歌»" in mg[-1].text
    assert not {s.name: s for s in sora.streams()}["changes"].wake
    await sora.act("update", {"id": "b1", "status": "doing", "note": "旋律写了前四小节"})
    assert "Sora marked it doing and added a note" in lg[-1].text
    assert "b1 [doing] «春之歌» by nana — last note: «旋律写了前四小节»" in nana.observe()
    await sora.stop()
    again, _ = await board(path, "sora", tmp_path)  # a fresh module (e.g. after a restart) reads the same file
    assert "春之歌" in (await again.act("list", {})).content
    assert json.loads(path.read_text(encoding="utf-8"))["items"][0]["notes"][0]["by"] == "sora"


@pytest.mark.spec("B-2")
async def test_board_inputs_are_bounded_and_checked(tmp_path):
    path = tmp_path / "board.json"
    sora, _ = await board(path, "sora", tmp_path)
    assert (await sora.act("add", {"title": "  "})).is_error
    assert (await sora.act("update", {"id": "b9", "status": "done"})).is_error
    await sora.act("add", {"title": "x" * 500, "detail": "y" * 5000})
    item = json.loads(path.read_text(encoding="utf-8"))["items"][0]
    assert len(item["title"]) == 120 and len(item["detail"]) == 1000
    assert (await sora.act("update", {"id": "b1"})).is_error
    assert (await sora.act("update", {"id": "b1", "status": "finished"})).is_error
    await sora.act("update", {"id": "b1", "status": "done"})
    assert (await sora.act("list", {})).content == "no open items on the board"
    assert "b1 [done]" in (await sora.act("list", {"status": "done"})).content
    assert sora.observe() is None
    path.write_text("not json", encoding="utf-8")  # a damaged file reads as an empty board
    assert (await sora.act("list", {"status": "all"})).content == "the board is empty"
    for i in range(MAX_ITEMS + 5):
        await sora.act("add", {"title": f"t{i}"})
        if i < 10:
            await sora.act("update", {"id": f"b{i + 1}", "status": "done"})
    items = json.loads(path.read_text(encoding="utf-8"))["items"]
    assert len(items) == MAX_ITEMS and not [i for i in items if i["id"] in ("b1", "b2", "b3", "b4", "b5")]


@pytest.mark.spec("M-7")
def test_heartbeats_alternate_rest_and_initiative():
    from mindform.env.time import ACTIVE_NOTE, DAY_NOTE, NIGHT_NOTE, TimeEnv, heartbeat_note

    assert [heartbeat_note(15, n, 3) for n in (1, 2, 3, 4, 5, 6)] == [DAY_NOTE, DAY_NOTE, ACTIVE_NOTE] * 2
    assert heartbeat_note(2, 3, 3) == NIGHT_NOTE and heartbeat_note(23, 3, 3) == NIGHT_NOTE
    assert heartbeat_note(15, 3, 0) == DAY_NOTE  # 0: never active
    t = TimeEnv(heartbeat_seconds=600, active_every=3)
    assert {x.key: (x.minimum, x.maximum) for x in t.tunables()} == {
        "time.heartbeat_seconds": (300, 3600), "time.active_every": (0, 12)}  # fmt: skip
    t.tune("active_every", 2)
    assert t.active_every == 2
