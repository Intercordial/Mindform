"""M6 world features on Xirang (M7): areas, element uses, instruments, tones, arrival and ambient events — per plot,
in Sora's house as the plot server serves it, through the minds' Xirang environments and the owner's window."""

import asyncio

import aiohttp
import pytest

from house_tests.bodies import bodies
from house_tests.test_gateway import OWNER, first, recv, until, window
from house_tests.test_world import viewer
from mindform.keys import fingerprint
from mindform.perception import Trust
from mindform.speech import ssml, voice_params
from xirang import music, seed
from xirang_tests.fixtures import HOUSE, PLOTS
from xirang_tests.test_plotserver import refill

MINDS = ("sora", "yui", "nana")


# ---- notation ------------------------------------------------------------------


@pytest.mark.spec("W-8")
def test_melody_notation():
    notes, ms = music.parse("C4 E4 G4:2 | R:1/2 C4+E4+G4:1.5", bpm=120)
    assert [n.midi for n in notes] == [(60,), (64,), (67,), (), (60, 64, 67)]
    assert [n.t for n in notes] == [0, 1, 2, 4, 4.5] and notes[-1].d == 1.5
    assert ms == 3000  # 6 beats at 120 bpm
    assert music.pitch_to_midi("A0") == 21 and music.pitch_to_midi("C8") == 108
    assert music.pitch_to_midi("F#5") == 78 and music.pitch_to_midi("Bb3") == 58
    for bad in ["", "H4", "C9", "C4:0", "C4:9", "R R", " ".join(["C4"] * 65), "C4:x"]:
        with pytest.raises(music.NotationError):
            music.parse(bad)
    with pytest.raises(music.NotationError, match="30 s"):
        music.parse(" ".join(["C4:8"] * 8), bpm=60)  # 64 beats = 64 s
    with pytest.raises(music.NotationError, match="bpm"):
        music.parse("C4", bpm=300)


# ---- areas ---------------------------------------------------------------------------


@pytest.mark.spec("W-6")
async def test_speech_is_heard_within_the_area_and_the_owner_by_everyone(tmp_path):
    async with window(tmp_path, minds=MINDS) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空")
        yui = await body("yui", "白石结衣", zone="sofa")  # the studio
        nana = await body("nana", "水濑奈奈", zone="pond")  # the spring garden
        out = await sora.act("say", text="白石结衣，水濑奈奈，你们好")
        assert "addressed: Yui" in out and "Nana" not in out  # only who is in her area is addressed (and hears it)
        await until(lambda: yui.on("speech"))
        await asyncio.sleep(0.2)
        assert not [p for p in nana.got if p.kind == "speech"]  # in the garden: did not hear it
        assert "(Studio)" in sora.env.observe() and "Spring garden [garden]" in await sora.act("look")
        await refill(x.w, 12)
        await sora.act("move_to", zone="cherry")
        await until(lambda: any("Spring garden" in p.text for p in yui.on("presence")))  # she saw her go out
        await sora.act("say", text="水濑奈奈，樱花好美")
        line = (await until(lambda: nana.on("speech")))[-1]
        assert line.payload["sender"] == f"key:{fingerprint(sora.key)}" and line.payload["area"] == "garden"
        await asyncio.sleep(0.2)
        assert not [p for p in yui.got if p.kind == "speech" and "樱花" in p.text]
        async with viewer(x):
            await x.gw.user_say("大家好")  # the owner's window is heard in the whole plot

            def owner_said(b):
                return [p for p in b.on(trust=Trust.OWNER) if p.kind == "speech"]

            await until(lambda: owner_said(nana) and owner_said(yui))
            assert owner_said(nana)[0].text == "大家好" and owner_said(nana)[0].payload["area"] is None


# ---- uses ---------------------------------------------------------------------------------


@pytest.mark.spec("W-7")
async def test_objects_are_used_through_their_declared_uses(tmp_path):
    async with window(tmp_path, minds=MINDS) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空")
        nana = await body("nana", "水濑奈奈", zone="cherry")
        async with viewer(x) as ws:
            out = await sora.act("use", element="lanterns", use="light")
            assert out == "done: Light the lantern (Stone lanterns)"
            assert (await recv(ws, "move"))["to"] == "lantern"  # walked there first
            el = await recv(ws, "element", lambda m: m["id"] == "lanterns")
            assert el["state"] == {"lit": True} and "event" not in el and el["agent"] == fingerprint(sora.key)
            assert x.w.server.served[HOUSE].states["lanterns"]["lit"] is True
            await until(lambda: "lit: yes" in (nana.env.observe() or ""))
            used = (await until(lambda: [p for p in nana.on("presence") if "Light the lantern" in p.text]))[0]
            assert used.trust == Trust.KNOWN and used.kind == "used"  # noticed, without waking
            await refill(x.w)
            out = await sora.act("use", element="pond", use="feed")
            event = (await recv(ws, "element", lambda m: m["id"] == "pond" and "event" in m))["event"]
            assert event["effect"] == "feed" and event["text"] in out
        assert "feed" in await sora.fails("use", element="pond", use="light")
        assert "show" in await sora.fails("use", element="computer", use="feed")


# ---- instruments --------------------------------------------------------------------------------


@pytest.mark.spec("W-8")
async def test_playing_an_instrument(tmp_path):
    async with window(tmp_path, minds=MINDS) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空")
        yui = await body("yui", "白石结衣", zone="sofa")
        nana = await body("nana", "水濑奈奈", zone="cherry")
        async with viewer(x) as ws:
            out = await sora.act("play", instrument="piano", notes="E4 G4 A4:2", bpm=120, title="春")
            assert out.startswith("played «春» on the piano at Keyboard (Studio) (2.0 s")
            assert (await recv(ws, "move"))["to"] == "keyboard"
            play = await recv(ws, "play")
            assert play["instrument"] == "piano" and play["duration_ms"] == 2000 and play["bpm"] == 120
            assert [n["midi"] for n in play["notes"]] == [[64], [67], [69]] and play["area"] == "studio"
        await until(lambda: any("played ‹春› on the piano" in p.text for p in yui.on("overheard")))  # (title quoted)
        assert not [p for p in nana.got if "played" in p.text]  # nana is in the garden
        assert x.w.server.served[HOUSE].floors["studio"] > x.w.clock.now()  # the piece holds the floor like speech
        assert "koto" in await sora.fails("play", instrument="theremin", notes="C4")
        bad = await sora.fails("play", instrument="piano", notes="C4 H4")
        assert "note 2" in bad


# ---- tone -----------------------------------------------------------------------------------------


@pytest.mark.spec("V-4")
def test_tones_map_to_voice_styles_or_prosody():
    xiaoyi = {"azure": "zh-CN-XiaoyiNeural", "style": "cheerful"}
    assert voice_params(xiaoyi, None) == ("cheerful", None, {})
    assert voice_params(xiaoyi, "sad") == ("sad", None, {})
    assert voice_params(xiaoyi, "shy") == ("embarrassed", None, {})
    assert voice_params(xiaoyi, "excited") == ("cheerful", 1.5, {})
    meng = {"azure": "zh-CN-XiaomengNeural", "style": "chat", "rate": "+4%"}
    style, degree, prosody = voice_params(meng, "excited")  # no style for it: rate and pitch suggest the tone
    assert style == "chat" and degree is None and prosody == {"rate": "+16%", "pitch": "+8%"}
    assert voice_params(meng, "bogus") == ("chat", None, {"rate": "+4%"})
    doc = ssml('<b>"hi"</b>', "zh-CN-XiaoyiNeural", "sad", degree=1.5, prosody={"rate": "-6%"})
    assert "&lt;b&gt;" in doc and 'style="sad" styledegree="1.50"' in doc and '<prosody rate="-6%">' in doc


class FakeSpeech:
    """Azure speech as the Gateway uses it; records what it was asked to say."""

    available = True
    region = "test"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None, dict | None]] = []

    async def synthesize(self, text, voice, style=None, degree=None, prosody=None):
        self.calls.append((text, voice, style, prosody))
        return b"\x00" * 6000  # 1 s at 48 kbit/s


@pytest.mark.spec("V-4")
async def test_say_carries_a_tone_derived_from_the_expression(tmp_path):
    speech = FakeSpeech()
    async with window(tmp_path, speech=speech) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空", voice={"azure": "zh-CN-XiaoyiNeural", "style": "cheerful"})
        async with viewer(x) as ws:
            await ws.send_json({"type": "audio_on", "enabled": True})
            await until(x.gw.audio_on)
            await sora.act("emote", expression="sad")
            await sora.act("say", text="有点难过")
            say = await recv(ws, "say")
            assert say["tone"] == "sad" and speech.calls[-1][2] == "sad"
            await refill(x.w, 12)
            await sora.act("say", text="不过没关系！", tone="excited")
            assert (await recv(ws, "say"))["tone"] == "excited"
        assert "tones" in await sora.fails("say", text="x", tone="whisper")


# ---- initiative ------------------------------------------------------------------------------------


@pytest.mark.spec("W-9")
async def test_owner_arrival_wakes_the_host_once(tmp_path, monkeypatch):
    async with window(tmp_path) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        monkeypatch.setattr(x.gw, "is_night", lambda: False)
        sora = await body("sora", "天野空")
        yui = await body("yui", "白石结衣", zone="sofa")

        async def visit() -> None:
            async with aiohttp.ClientSession() as s, s.ws_connect(x.url(), origin=x.origin) as ws:
                await first(ws)
            await until(lambda: not x.gw._viewers)

        await visit()
        assert [p.stream for p in sora.got].count("arrival") == 1
        assert not yui.on("arrival")  # only the primary mind is woken
        assert {s.name: s for s in sora.env.streams()}["arrival"].wake
        await visit()  # back right away: not an arrival
        assert [p.stream for p in sora.got].count("arrival") == 1
        await x.w.clock.advance(1300)
        await visit()
        arrivals = sora.on("arrival")
        assert len(arrivals) == 2 and "21 minutes away" in arrivals[-1].text and arrivals[-1].trust == Trust.SYSTEM
        monkeypatch.setattr(x.gw, "is_night", lambda: True)
        await x.w.clock.advance(1300)
        await visit()  # at night: no waking greeting
        assert len(sora.on("arrival")) == 2
        assert any(OWNER in p.text and "window" in p.text for p in sora.on("presence"))  # the window, all the same


@pytest.mark.spec("W-9")
async def test_ambient_events(tmp_path):
    house = seed.load_template("house", PLOTS)
    events = {e["id"]: e["params"]["events"] for e in house["elements"] if e["kind"] == "std/ambient@1"}
    assert set(events) == {"ambient_garden", "ambient_studio"}  # one per area
    unlit = {  # what may happen while the lanterns are dark (some events need them lit)
        area: {ev["text"] for ev in evs if ev.get("requires", {}).get("lanterns.lit", False) is False}
        for area, evs in (("garden", events["ambient_garden"]), ("studio", events["ambient_studio"]))
    }
    async with window(tmp_path, minds=MINDS) as x, bodies(x.w, tmp_path / "minds", x.gw) as body:
        sora = await body("sora", "天野空")
        nana = await body("nana", "水濑奈奈", zone="cherry")
        async with viewer(x) as ws:
            await x.w.clock.advance(2400)  # both areas' timers are due within 40 minutes
            msg = await recv(ws, "element", lambda m: m["id"] == "ambient_garden" and "event" in m)
            assert msg["event"]["text"] in unlit["garden"] and "agent" not in msg
            await until(lambda: nana.on("ambient") and sora.on("ambient"))
        assert [p.text for p in nana.on("ambient")] == [msg["event"]["text"]]  # the garden's, in the garden
        assert all(p.text in unlit["studio"] for p in sora.on("ambient"))  # the studio's, in the studio
        assert all(p.trust == Trust.OWNER for p in sora.on("ambient") + nana.on("ambient"))  # the owner's plot
        assert not {s.name: s for s in nana.env.streams()}["ambient"].wake
        rt = x.w.server.served[HOUSE]
        assert rt.states["ambient_garden"]["flags"] == {"lanterns.lit": False}
        await sora.act("use", element="lanterns", use="light")  # the events that need them dark no longer apply
        assert rt.states["ambient_garden"]["flags"] == rt.states["ambient_studio"]["flags"] == {"lanterns.lit": True}
