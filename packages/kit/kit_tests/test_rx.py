import asyncio

import pytest

from mindform.rx import Channel, DropNew, DropOld, Dropped, KeepAll, Latest, Stream, make_buffer


@pytest.mark.spec("P-4")
def test_drop_old_evicts_oldest():
    b = DropOld(2)
    assert b.push(1) is None
    assert b.push(2) is None
    assert b.push(3) == Dropped(1)
    assert b.drain() == [2, 3]
    assert b.dropped == 1


@pytest.mark.spec("P-4")
def test_drop_new_rejects_incoming():
    b = DropNew(2)
    b.push(1)
    b.push(2)
    assert b.push(3) == Dropped(3)
    assert b.drain() == [1, 2]


@pytest.mark.spec("P-4")
def test_latest_conflates():
    b = Latest()
    for i in range(5):
        b.push(i)
    assert b.drain() == [4]
    assert b.dropped == 4


@pytest.mark.spec("P-4")
def test_keep_all_keeps_everything_under_cap():
    b = KeepAll(200)
    for i in range(150):
        assert b.push(i) is None
    assert len(b.drain()) == 150


def test_make_buffer_specs():
    assert make_buffer("latest").policy == "latest"
    assert make_buffer("keep_all:5").capacity == 5
    assert make_buffer("drop_old:3").capacity == 3
    assert make_buffer("drop_new:4").policy == "drop_new"
    with pytest.raises(ValueError):
        make_buffer("bogus")


async def test_channel_recv_all_waits_then_drains():
    ch = Channel(KeepAll())

    async def producer():
        await asyncio.sleep(0.01)
        ch.send_nowait("a")
        ch.send_nowait("b")

    asyncio.get_running_loop().create_task(producer())
    assert await asyncio.wait_for(ch.recv_all(), 1) == ["a", "b"]


def test_stream_isolates_subscriber_errors():
    s = Stream()
    got = []
    errors = []
    s.on_error = errors.append
    s.subscribe(lambda x: 1 / 0)
    s.subscribe(got.append)
    s.publish(7)
    assert got == [7]
    assert len(errors) == 1
