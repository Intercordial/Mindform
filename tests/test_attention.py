import pytest

from mindform.xirang.attention import ENGAGEMENT_WINDOW_S, Attention, called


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
    clock.t += 30
    assert a.route(addressed=[], host="sora", hands_free=False) == ["yui"]
    # follow-ups do not extend the window (unrelated chatter cannot keep it open): it counts from the naming
    clock.t += 15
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


SORA = ("天野空", ("sora", "天野", "空", "Sora", "ソラ", "小空"))
YUI = ("白石结衣", ("yui", "结衣", "小衣", "Yui", "ユイ"))


@pytest.mark.spec("V-5")
@pytest.mark.parametrize(
    ("text", "hands_free", "push_to_talk"),
    [
        # common words that contain a short name: not a call when the microphone is always on
        ("未来几天天气怎么样", [], ["sora"]),
        ("铃声响了", [], ["yui"]),
        ("门铃", [], ["yui"]),
        ("门铃，你去开一下门", [], ["yui"]),
        ("我在想未来。", [], ["sora"]),
        ("我们的未来，会怎样", [], ["sora"]),
        ("リンゴ食べたい", [], ["yui"]),
        # ASCII names are whole words in every mode
        ("spring is here", [], []),
        ("bring it", [], []),
        ("Yui, come here", ["yui"], ["yui"]),
        ("hey SORA!", ["sora"], ["sora"]),
        ("I bought a Sora figure yesterday", ["sora"], ["sora"]),  # anywhere: a Latin name is a deliberate word
        ("我昨天买了一个Sora手办", ["sora"], ["sora"]),
        # a name used to call someone
        ("小铃，你在干嘛", ["yui"], ["yui"]),
        ("你在干嘛，小铃？", ["yui"], ["yui"]),
        ("对了小铃，你呢", ["yui"], ["yui"]),
        ("铃，过来", ["yui"], ["yui"]),
        ("ユイ、こっち", ["yui"], ["yui"]),
        ("未来你好", ["sora"], ["sora"]),
        ("未来！", ["sora"], ["sora"]),
        ("嘿未来，听我说", ["sora"], ["sora"]),
        ("啊铃，好吵", ["yui"], ["yui"]),  # after an interjection
        ("铃~过来", ["yui"], ["yui"]),  # "~" is a pause
        ("小铃 你好", ["yui"], ["yui"]),
        # the full display name counts anywhere
        ("天野空的新歌真好听", ["sora"], ["sora"]),
    ],
)
def test_names_count_in_a_calling_position_when_hands_free(text, hands_free, push_to_talk):
    def names(strict):
        minds = {"sora": SORA, "yui": YUI}
        return [n for n, (display, aliases) in minds.items() if called(text, display, aliases, strict=strict)]

    assert names(True) == hands_free
    assert names(False) == push_to_talk
