import pytest

from mindform.clock import Clock
from mindform.env.base import Tier
from mindform.env.compose import compose
from mindform.env.self import SelfEnv
from mindform.env.time import TimeEnv
from mindform.env.user import UserEnv
from mindform.history import ActionRecord, Episode, History
from mindform.organizer import Organizer, PolicyError, WakeInput, default_policy, parse_policy, query_terms
from mindform.perception import Perception, Trust


def _org(home):
    clock = Clock()
    env = compose(TimeEnv(heartbeat_seconds=600), UserEnv("Tester", "测试体"), SelfEnv(home.ontology))
    # observe() needs a context for time; give modules a minimal one
    from mindform.env.base import ModuleContext

    for m in env.modules:
        m.ctx = ModuleContext(mind="t", emit=lambda p: None, clock=clock, state_dir=home.state_dir)
    m = env.get("time")
    m._started_at = clock.now()
    return Organizer(home.ontology, env, History(home.history_dir), clock)


def _msg(text, ts=None):
    p = Perception(
        "user", "message", "message", {"text": text, "sender": "owner", "sender_name": "Tester"}, trust=Trust.OWNER
    )
    return p


def test_default_policy_is_valid():
    pol = default_policy()
    assert pol.segments[0].source == "asset:constitution"
    assert not pol.warnings
    assert {"module:instructions", "module:observe"} <= {sp.source for sp in pol.segments}


def test_legacy_env_sources_are_aliases_of_the_module_sources(home):
    """`env:instructions` / `env:observe` (from when modules were called environments) still parse, as the
    canonical `module:*` sources, so the tier rules and the rendered context are the same."""
    legacy = (
        '[[segments]]\nkey="m"\ntier="stable"\nsource="env:instructions"\n'
        '[[segments]]\nkey="s"\ntier="dynamic"\nsource="env:observe"\n'
        '[[segments]]\nkey="p"\ntier="dynamic"\nsource="wake:perceptions"\n'
    )
    pol = parse_policy(legacy)
    assert [sp.source for sp in pol.segments[1:3]] == ["module:instructions", "module:observe"]
    with pytest.raises(PolicyError, match="module:observe"):  # still dynamic-only under its old name
        parse_policy('[[segments]]\nkey="x"\ntier="semi"\nsource="env:observe"\n' + legacy)
    org = _org(home)
    wake = WakeInput("w", [_msg("hi")])
    old = [(s.key, s.content) for s in org.organize(wake, pol)]
    new = [(s.key, s.content) for s in org.organize(wake, parse_policy(legacy.replace('"env:', '"module:')))]
    assert old == new
    assert any("## time" in content for key, content in old if key == "m")


@pytest.mark.spec("O-2")
@pytest.mark.spec("O-5")
def test_segments_are_tier_ordered_with_breakpoints(home):
    segs = _org(home).organize(WakeInput("w1", [_msg("你好")]))
    tiers = [s.tier for s in segs]
    assert tiers == sorted(tiers, key=lambda t: {Tier.STABLE: 0, Tier.SEMI: 1, Tier.DYNAMIC: 2}[t])
    assert segs[0].key == "constitution"
    stable = [s for s in segs if s.tier == Tier.STABLE]
    assert stable[-1].cache_ttl == "1h"
    assert all(s.cache_ttl is None for s in stable[:-1])
    assert all(s.cache_ttl is None for s in segs if s.tier == Tier.DYNAMIC)
    assert segs[-1].key == "perceptions" and "你好" in segs[-1].content


@pytest.mark.spec("O-6")
def test_stable_segments_byte_identical_across_wakes(home):
    org = _org(home)
    a = org.organize(WakeInput("w1", [_msg("第一条")]))
    b = org.organize(WakeInput("w2", [_msg("完全不同的第二条")]))
    sa = [(s.key, s.content) for s in a if s.tier != Tier.DYNAMIC]
    sb = [(s.key, s.content) for s in b if s.tier != Tier.DYNAMIC]
    assert sa == sb


@pytest.mark.spec("O-4")
def test_policy_requires_perceptions_and_valid_values():
    with pytest.raises(PolicyError):
        parse_policy('[[segments]]\nkey="a"\ntier="stable"\nsource="asset:constitution"\n')
    with pytest.raises(PolicyError):
        parse_policy('[[segments]]\nkey="p"\ntier="wobbly"\nsource="wake:perceptions"\n')
    with pytest.raises(PolicyError):
        parse_policy('[[segments]]\nkey="p"\ntier="dynamic"\nsource="nonsense:x"\n')
    with pytest.raises(PolicyError):
        parse_policy(
            '[cache]\nstable_ttl="5m"\nsemi_ttl="1h"\n[[segments]]\nkey="p"\ntier="dynamic"\n'
            'source="wake:perceptions"\n'
        )


@pytest.mark.spec("O-3")
@pytest.mark.spec("N-3")
def test_constitution_is_always_first():
    pol = parse_policy('[[segments]]\nkey="p"\ntier="dynamic"\nsource="wake:perceptions"\n')
    assert pol.segments[0].source == "asset:constitution"
    assert pol.warnings
    pol2 = parse_policy(
        '[[segments]]\nkey="p"\ntier="dynamic"\nsource="wake:perceptions"\n'
        '[[segments]]\nkey="c"\ntier="dynamic"\nsource="asset:constitution"\n'
    )
    assert pol2.segments[0].source == "asset:constitution"
    assert pol2.segments[0].tier == Tier.STABLE


@pytest.mark.spec("O-4")
def test_invalid_policy_on_disk_falls_back_and_tells_the_mind(home):
    org = _org(home)
    org.organize(WakeInput("w1", [_msg("a")]))  # remember a good policy
    home.ontology.write("organizer.toml", "this is [not toml")
    segs = org.organize(WakeInput("w2", [_msg("b")]))
    assert any(s.key == "organizer_note" for s in segs)
    assert segs[0].key == "constitution"


@pytest.mark.spec("O-1")
@pytest.mark.spec("O-4")
@pytest.mark.spec("N-4")
async def test_self_env_rejects_policy_writes_and_the_policy_on_disk_applies_next_wake(home):
    """Since R2 the policy is part of the mind's design: written through the self module it is refused (an invalid
    one with the reason), the file unchanged; organizer.toml, which the kernel writes when a design takes effect,
    is read again at the next wake."""
    org = _org(home)
    env = org.env
    before = home.ontology.read("organizer.toml")
    res = await env.act("self.write", {"path": "organizer.toml", "content": "[[segments]]\nkey='x'\n"})
    assert res.is_error and "not a valid policy" in res.content and home.ontology.read("organizer.toml") == before
    home.ontology.write("self/extra.md", "EXTRA-CONTEXT-MARKER")
    new = before + '\n[[segments]]\nkey = "extra"\ntier = "semi"\nsource = "file:self/extra.md"\n'
    res = await env.act("self.write", {"path": "organizer.toml", "content": new})
    assert res.is_error and "design.propose(organizer=" in res.content
    assert home.ontology.read("organizer.toml") == before
    home.ontology.write("organizer.toml", new)  # as the kernel mirrors a design with this policy at a wake boundary
    segs = org.organize(WakeInput("w3", [_msg("c")]))
    assert any("EXTRA-CONTEXT-MARKER" in s.content and s.tier == Tier.SEMI for s in segs)


def test_recall_finds_notes_by_cjk_bigrams(home):
    home.ontology.write("memory/notes/pets.md", "---\nname: pets\n---\n主人的猫叫团子，是橘猫。")
    home.ontology.write("memory/notes/food.md", "---\nname: food\n---\n主人喜欢吃面。")
    segs = _org(home).organize(WakeInput("w", [_msg("我的猫叫什么名字？")]))
    recall = next(s for s in segs if s.key == "recall")
    assert "团子" in recall.content and "food.md" not in recall.content


def test_query_terms_mix_ascii_and_cjk():
    terms = query_terms("Hello 团子的名字")
    assert "hello" in terms and "团子" in terms and "名字" in terms


def test_history_rendering_includes_dialogue(home):
    h = History(home.history_dir)
    p = _msg("我的猫叫团子")
    h.append(
        Episode(
            "w0",
            1.0,
            2.0,
            "interactive",
            "fake",
            [p.to_json()],
            [ActionRecord("user.say", {"text": "好可爱的名字！"}, "said")],
        )
    )
    segs = _org(home).organize(WakeInput("w1", [_msg("嗯")]))
    recent = next(s for s in segs if s.key == "recent/w0")
    assert recent.tier == Tier.SEMI
    assert "我的猫叫团子" in recent.content and "好可爱的名字" in recent.content


def _episode(i):
    p = _msg(f"消息{i}")
    return Episode(
        f"w{i:03d}",
        1000.0 + i * 60,
        1001.0 + i * 60,
        "interactive",
        "fake",
        [p.to_json()],
        [ActionRecord("user.say", {"text": f"回复{i}"}, "said")],
    )


@pytest.mark.spec("O-7")
def test_history_is_append_only_between_wakes(home):
    """Incremental organization: wake k+1's cached prefix extends wake k's, byte for byte."""
    h = History(home.history_dir)
    org = _org(home)
    for i in range(5):
        h.append(_episode(i))
    a = [s for s in org.organize(WakeInput("a", [_msg("x")])) if s.tier != Tier.DYNAMIC]
    h.append(_episode(5))
    b = [s for s in org.organize(WakeInput("b", [_msg("y")])) if s.tier != Tier.DYNAMIC]
    assert [(s.key, s.content) for s in b[: len(a)]] == [(s.key, s.content) for s in a]
    assert len(b) == len(a) + 1
    # breakpoints: end of stable, after diary/memory (explicit), end of semi (moves with the history)
    assert b[-1].cache_ttl == "1h" and b[-1].key == "recent/w005"


@pytest.mark.spec("O-7")
def test_history_window_reanchors_in_jumps(home):
    h = History(home.history_dir)
    org = _org(home)
    counts = []
    for i in range(40):
        h.append(_episode(i))
        segs = org.organize(WakeInput("w", [_msg("x")]))
        counts.append(sum(1 for s in segs if s.key.startswith("recent/")))
    assert max(counts) <= 24 and min(counts[12:]) >= 12
    jumps = sum(1 for x, y in zip(counts, counts[1:], strict=False) if y < x)
    assert jumps == 2  # 40 episodes, re-anchoring every 12 after the first 24


@pytest.mark.spec("O-5")
def test_breakpoint_count_and_ttl_order(home):
    h = History(home.history_dir)
    h.append(_episode(0))
    segs = _org(home).organize(WakeInput("w", [_msg("x")]))
    ttls = [s.cache_ttl for s in segs if s.cache_ttl]
    assert 1 <= len(ttls) <= 3  # leaves one breakpoint for the in-wake tool loop
    assert ttls == sorted(ttls, key=lambda t: 0 if t == "1h" else 1)
