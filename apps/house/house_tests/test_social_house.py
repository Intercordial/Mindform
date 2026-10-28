"""Two minds of one house converse through the house's relay."""

from mind_tests.conftest import TESTDATA
from mind_tests.test_social import _talker, until
from mindform.clock import ScaledClock
from mindform.house import House
from mindform.llm.fake import FakeBackend
from mindform.ontology import birth


async def test_two_minds_converse_through_the_relay(tmp_path, journal, ledger):
    root = tmp_path / "minds"
    homes = []
    for name, other in (("sora", "yui"), ("yui", "sora")):
        h = birth(name, prefab="testmind", root=root, prefab_root=TESTDATA / "prefab")
        cfg = h.config_path.read_text()
        assert '"self",' in cfg
        cfg = cfg.replace('"self",', '"self", "identity", "social",')
        cfg += f'\n[social.contacts.{other}]\ndisplay = "{other}"\ntrust = "known"\n'
        h.config_path.write_text(cfg)
        homes.append(h)
    from mindform.env.user import QueueFrontend

    fe = QueueFrontend()
    bm, br = FakeBackend(_talker("yui")), FakeBackend(_talker("sora"))
    house = House(
        homes,
        relay_port=0,
        heartbeat_seconds=0,
        clock=ScaledClock(60),
        frontends={"sora": [fe]},
        backends={"sora": {"interactive": bm, "background": bm}, "yui": {"interactive": br, "background": br}},
        ledger=ledger,
    )
    await house.start()
    try:
        assert "social" in [m.name for m in house.minds["sora"].env.modules]
        assert house.minds["sora"].env.get("social").codec.name == "sealed"
        await until(lambda: fe._on_message is not None)
        fe.send("去找小铃聊聊")
        await until(lambda: house.minds["sora"].wakes >= 4 and house.minds["yui"].wakes >= 4, timeout=10)
    finally:
        await house.stop()
    yui_eps = house.minds["yui"].history.all()
    assert all(p["stream"] == "message" and p["source"] == "social" for ep in yui_eps for p in ep["perceptions"])
    assert yui_eps[0]["perceptions"][0]["payload"]["text"] == "start"
    assert yui_eps[0]["perceptions"][0]["payload"]["verified"] is True
    assert yui_eps[0]["route"] == "background"
