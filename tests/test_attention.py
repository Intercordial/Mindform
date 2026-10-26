import pytest

from mindform.attention import ENGAGEMENT_WINDOW_S, Attention


class Ticks:
    """A fake monotonic clock."""

    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def clock():
    return Ticks()


@pytest.mark.spec("V-5")
def test_routing_table(clock):
    a = Attention(clock, window_s=75.0)
    # nobody named, nobody engaged: push-to-talk goes to the host, hands-free to nobody
    assert a.route(addressed=[], host="sora", hands_free=True) == []
    assert a.engaged() is None
    assert a.route(addressed=[], host="sora", hands_free=False) == ["sora"]
    assert a.engaged() == "sora"  # the host is engaged by it
    # named minds get it whatever the mode, and only they are engaged now
    assert a.route(addressed=["yui"], host="sora", hands_free=True) == ["yui"]
    assert a.engaged() == "yui"
    # a follow-up inside the window goes to the engaged mind, in both modes
    clock.t += 30
    assert a.route(addressed=[], host="sora", hands_free=True) == ["yui"]
    clock.t += 70  # the follow-up refreshed the window
    assert a.route(addressed=[], host="sora", hands_free=False) == ["yui"]
    # after the window: hands-free is overheard again, push-to-talk goes to the host
    clock.t += 75
    assert a.engaged() is None
    assert a.route(addressed=[], host="sora", hands_free=True) == []
    assert a.route(addressed=[], host="sora", hands_free=False) == ["sora"]


def test_no_host_and_push_to_talk_reaches_nobody(clock):
    a = Attention(clock)
    assert a.route(addressed=[], host=None, hands_free=False) == []
    assert a.engaged() is None


def test_a_minds_own_line_refreshes_only_an_existing_engagement(clock):
    a = Attention(clock, window_s=75.0)
    a.spoke("nana")  # talking on its own never starts a conversation
    assert a.engaged() is None
    a.addressed(["sora"])
    clock.t += 60
    a.spoke("sora")  # her answer keeps the conversation going
    clock.t += 60
    assert a.engaged() == "sora"
    clock.t += 75
    a.spoke("sora")  # too late: the window had run out
    assert a.engaged() is None


def test_several_named_minds_and_the_most_recent_one(clock):
    a = Attention(clock)
    assert a.route(addressed=["yui", "len", "yui"], host="sora", hands_free=True) == ["yui", "len"]
    assert a.engaged() == "yui"  # a tie: the one named first
    clock.t += 5
    a.spoke("len")  # len answered last: a follow-up is for him
    assert a.route(addressed=[], host="sora", hands_free=True) == ["len"]
    a.addressed(["sora"])  # addressing others ends the old engagement
    clock.t += 5
    a.spoke("len")
    assert a.engaged() == "sora"


def test_addressing_nobody_changes_nothing_and_the_window_is_configurable(clock):
    a = Attention(clock, window_s=10.0)
    a.addressed(["sora"])
    a.addressed([])
    assert a.engaged() == "sora"
    clock.t += 10
    assert a.engaged() is None
    assert Attention(clock).window_s == ENGAGEMENT_WINDOW_S == 75.0
    off = Attention(clock, window_s=0.0)  # no follow-ups at all
    off.addressed(["sora"])
    assert off.route(addressed=[], host="sora", hands_free=True) == []
