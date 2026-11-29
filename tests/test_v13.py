"""v1.3: faster, cheaper, and only what he said (from his 28 Nov logs). Nothing here touches a real account, file,
phone, Spotify or Ollama."""

import asyncio
import json
import time
from pathlib import Path

import httpx
import numpy as np
import pytest

from core import places
from core.one import files, risk, selfcode
from core.one.backends import Step
from tests.test_listen import FakeSTT, make, silence, speech
from tests.test_v10 import call, eva, say, script  # noqa: F401  (eva is a fixture)


def run_async(fn):
    return asyncio.run(fn())


# ---------------------------------------------------------------- speed
def test_ollama_is_reached_over_ipv4():
    """Nov 28: memory 1.8 s + embedding 1.8 s before every answer: Windows tries ::1 for 'localhost' first."""
    from core.settings import ipv4
    assert ipv4("http://localhost:11434") == "http://127.0.0.1:11434"
    assert ipv4("http://LOCALHOST/") == "http://127.0.0.1/"
    assert ipv4("http://192.168.1.5:11434") == "http://192.168.1.5:11434"
    from core.memory.cortex import OllamaEmbedder
    assert OllamaEmbedder(url="http://localhost:11434").url == "http://127.0.0.1:11434"


def test_the_same_sentence_is_embedded_once(tmp_path):
    from core.memory.cortex import Cortex
    calls = []

    def embed(texts):
        calls.append(texts)
        return [np.ones(8, dtype=np.float32)]
    c = Cortex(str(tmp_path / "c.db"), embedder=embed)
    a = c.embed_query("what time is it")
    b = c.embed_query("what time is it")
    assert a is b and len(calls) == 1


def test_haiku_asks_again_sooner():
    from core.claude import first_byte_timeout
    assert first_byte_timeout("claude-haiku-5-5", 60) <= 6.5          # was 11.4 s for a 60 KB turn
    assert first_byte_timeout("claude-haiku-5-5", 400) == 7.0
    assert first_byte_timeout("claude-sonnet-5-5", 60) > 10            # tasks keep their patience


@pytest.mark.one_brain
def test_a_slow_tool_says_one_moment(eva, monkeypatch):
    import core.orchestrator_hybrid as orch_mod
    monkeypatch.setattr(orch_mod, "ack_after", lambda: 0.0)
    script(eva, [Step(calls=[call("get_weather", day="tomorrow")]), Step(text="Light rain, sir.")])
    _, events = say(eva, "Do I need an umbrella?")
    assert [e["text"] for e in events if e["type"] == "ack"] == ["Checking the weather, sir."]


# ---------------------------------------------------------------- cost: her own tools instead of tasks
def test_restart_starts_a_helper_and_leaves(monkeypatch):
    from core.one import restart
    spawned, left = [], []
    out = restart.schedule(after_s=0.05, ports=[8001, 8443], spawn=spawned.append, exit_fn=lambda: left.append(1))
    time.sleep(0.2)
    assert out["ok"] and spawned[0][-2:] == ["--wait-port", "8001,8443"] and left == [1]
    assert risk.judge("restart_me", {})[0] == "tell"


def test_windows_reload_after_she_restarts():
    from fastapi.testclient import TestClient
    from interfaces.web import server_stream
    s = TestClient(server_stream.app).get("/api/status").json()
    assert s["boot"] and "beeps" in s
    html = Path("interfaces/web/eva.html").read_text(encoding="utf-8")
    assert "window.EVA_BOOT !== s.boot" in html and "location.reload()" in html


def test_a_file_she_made_goes_into_her_workshop_not_through_a_task(tmp_path, monkeypatch):
    import shutil
    import subprocess
    if not shutil.which("git"):
        pytest.skip("needs git")
    live = tmp_path / "Project" / "eva"
    (live / "interfaces" / "web").mkdir(parents=True)
    (live / "interfaces" / "web" / "eva.html").write_text("<html>purple</html>")
    git = lambda *a: subprocess.run(["git", *a], cwd=live, capture_output=True, text=True)    # noqa: E731
    git("init", "-q")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "base")
    monkeypatch.setattr(selfcode, "code_root", lambda: live)
    made = tmp_path / "EVA" / "room colour"
    made.mkdir(parents=True)
    (made / "eva_new.html").write_text("<html>room colours</html>")
    out = selfcode.import_file("room colour/eva_new.html", "interfaces/web/eva.html", "room colours")
    assert out["ok"] and (live / "interfaces" / "web" / "eva.html").read_text() == "<html>purple</html>"
    assert selfcode.diff()["files"] == ["interfaces/web/eva.html"]
    assert "private" in selfcode.import_file("room colour/eva_new.html", "config/secrets.env", "no")["error"]
    selfcode.reset()


def test_she_copies_files_in_her_folder(tmp_path):
    d = tmp_path / "EVA" / "room colour"
    d.mkdir(parents=True)
    (d / "index.html").write_text("x")
    out = json.loads(files.tool_copy_my_file("room colour/index.html", "room colour/index.backup.html")["result"])
    assert out["ok"] and (d / "index.backup.html").read_text() == "x"
    again = json.loads(files.tool_copy_my_file("room colour/index.html", "room colour/index.backup.html")["result"])
    assert "already exists" in again["error"]
    assert "code_import" in json.loads(files.tool_copy_my_file("room colour/index.html", "../../etc")["result"])["error"]


def test_tasks_are_for_big_jobs_and_send_fewer_pictures():
    from core.agent import runner
    from core.agent.tools import SCHEMAS as agent_schemas
    desc = next(t["function"]["description"] for t in agent_schemas if t["function"]["name"] == "task_start")
    assert "restart_me" in desc and "code_change" in desc and "copy_my_file" in desc
    assert runner.MAX_IMAGES == 2


def test_her_prompt_knows_where_her_window_is():
    from core.one.prompt import CORE
    assert "interfaces/web/eva.html" in CORE and "--violet" in CORE and "restart_me" in CORE
    assert "that yes is for your offer" in CORE
    assert "Never tack them" in CORE and "ask him in one short question" in CORE


# ---------------------------------------------------------------- only what he said
def test_tell_me_the_time_is_an_offer_and_no_half_sentences():
    from core.one.loop import _promises, split_sentences
    t = ("Sir, I haven't set one about checking my response time, and the only reminder I have is the 6 p.m. one "
         "about adding the sound to the app. If you want one for checking my response type, tell me the time and "
         "I'll set it.")
    assert not _promises(t)
    assert len(split_sentences(t)) == 2 and split_sentences(t)[0].endswith("to the app.")
    assert _promises("Checking your calendar now, sir.") and _promises("I'll open Trading 212.")


# ---------------------------------------------------------------- places, trains, music
@pytest.fixture
def pl(tmp_path, monkeypatch):
    p = places.Places(tmp_path / "places.json", tmp_path / "trail.jsonl")
    monkeypatch.setattr(places, "_places", p)
    return p


def _shops(monkeypatch, seen):
    from core import nearby

    def search(what, centre, radius):
        seen.append(centre)
        return [{"lat": centre[0] + 0.002, "lon": centre[1], "tags": {"name": "Albert Heijn", "addr:street": "Near"}}]
    monkeypatch.setattr(nearby, "search", search)


def test_the_nearest_shop_is_measured_from_where_he_is_unless_he_says_home(pl, monkeypatch):
    seen = []
    _shops(monkeypatch, seen)
    pl.update(51.5950, 4.7790, 15)                        # Breda Centraal
    pl.remember_at("home", 51.5800, 4.7600)
    places.tool_place_save("shop", "nearest Albert Heijn")
    assert seen[-1] == (51.5950, 4.7790)
    places.tool_place_save("shop", "Albert Heijn near my home")
    assert seen[-1] == (51.5800, 4.7600)
    places.tool_place_save("shop", "Albert Heijn", near="home")
    assert seen[-1] == (51.5800, 4.7600)


def test_a_shop_near_an_address(pl, monkeypatch):
    from core import nearby
    seen = []
    _shops(monkeypatch, seen)
    monkeypatch.setattr(nearby, "nominatim", lambda q, c, r: [{"lat": 51.57, "lon": 4.80, "tags": {"name": q}}])
    out = places.tool_place_save("shop", "Albert Heijn", near="Ginnekenweg 120")
    assert seen[-1] == (51.57, 4.80) and "Saved" in out["say"]


def test_no_home_saved_means_she_asks(pl, monkeypatch):
    _shops(monkeypatch, [])
    out = places.tool_place_save("shop", "Albert Heijn", near="home")
    assert "don't have your home saved" in out["say"]


def test_the_usual_route_is_named_as_an_assumption(monkeypatch):
    from datetime import datetime, timedelta
    from core import commute
    now = datetime(2026, 11, 28, 11, 57)
    monkeypatch.setattr(commute, "_key", lambda: "k")
    monkeypatch.setattr(commute, "_now", lambda: now)
    trip = {"dep": now + timedelta(minutes=22), "dep_now": now + timedelta(minutes=22), "arr_now": now + timedelta(minutes=86),
            "late": 0, "track": "3", "planned_track": "3", "cancelled": False, "to": "Nijmegen", "from": "Breda",
            "changes": 0, "busy": False, "status": "NORMAL"}
    monkeypatch.setattr(commute, "trips", lambda *a, **k: [trip])
    data = json.loads(commute.tool_train_times()["result"])
    assert "usual one" in data["note"] and "ask him" in data["note"]
    data = json.loads(commute.tool_train_times(to_station="Dordrecht")["result"])
    assert "note" not in data and data["route"].endswith("Dordrecht")


class FakeSp:
    def __init__(self, devices, now=None):
        self._devices, self._now, self.calls = devices, now or {}, []

    def devices(self):
        return list(self._devices)

    def now_playing(self):
        return dict(self._now)

    def resolve(self, what):
        return {"label": "your liked songs" if what == "my music" else what, "uris": ["u1"]}

    def req(self, method, path, **kw):
        self.calls.append((method, path, kw.get("params"), kw.get("json")))
        return {}

    def control(self, action, device=""):
        self.calls.append(("control", action, None, None))

    from core.spotify import Spotify as _S
    ensure_device = _S.ensure_device
    play_on = _S.play_on
    move_to = _S.move_to


def _spotify(monkeypatch, fake):
    from core import spotify as sp
    monkeypatch.setattr(sp, "connected", lambda: True)
    monkeypatch.setattr(sp, "get_spotify", lambda: fake)


def test_music_plays_where_he_asked_from(monkeypatch):
    import core.tools_native as tn
    fake = FakeSp([{"id": "pc", "name": "LEGION", "type": "Computer"}, {"id": "ph", "name": "Pixel", "type": "Smartphone"}])
    _spotify(monkeypatch, fake)
    monkeypatch.setattr(tn, "asked_from", lambda: "phone")
    out = tn.tool_spotify_play(what="some music")
    assert fake.calls[-1][:3] == ("PUT", "/me/player/play", {"device_id": "ph"}) and "Pixel" in out["say"]
    monkeypatch.setattr(tn, "asked_from", lambda: "phone")
    tn.tool_spotify_play(what="some music", device="computer")          # "play music on my computer"
    assert fake.calls[-1][2] == {"device_id": "pc"}


def test_spotify_opens_on_the_phone_when_it_isnt_running(monkeypatch):
    import core.tools_native as tn
    fake = FakeSp([])
    opened = []

    def opener(target):
        opened.append(target)
        fake._devices = [{"id": "ph", "name": "Pixel", "type": "Smartphone"}]
        return True
    _spotify(monkeypatch, fake)
    monkeypatch.setattr(tn, "asked_from", lambda: "phone")
    monkeypatch.setattr(tn, "_open_spotify", opener)
    monkeypatch.setattr("core.spotify.time.sleep", lambda s: None)
    out = tn.tool_spotify_play(what="music")
    assert opened == ["phone"] and fake.calls[-1][2] == {"device_id": "ph"} and "liked songs" in out["say"]


def test_when_spotify_cant_be_opened_she_says_so(monkeypatch):
    import core.tools_native as tn
    fake = FakeSp([])
    _spotify(monkeypatch, fake)
    monkeypatch.setattr(tn, "asked_from", lambda: "phone")
    monkeypatch.setattr(tn, "_open_spotify", lambda t: False)
    out = tn.tool_spotify_play(what="music")
    assert "isn't open on your phone" in out["say"]


def test_the_phone_app_can_open_spotify():
    for base in ("android", "android_overlay"):
        kt = Path(f"apps/eva_android/{base}/app/src/main/kotlin/nl/ionut/eva_android/DeviceActions.kt").read_text()
        assert '"open_uri" ->' in kt and 'startsWith("spotify:")' in kt
    assert "'ring', 'open']" in Path("interfaces/web/eva.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------- the phone: battery, one voice, windows
def test_the_phone_checks_in_less_often(monkeypatch):
    from datetime import datetime
    from core import device
    monkeypatch.setattr(device, "PENDING", [])
    assert device.poll_every(datetime(2026, 11, 28, 14, 0)) == 40
    assert device.poll_every(datetime(2026, 11, 28, 3, 0)) == 120
    device.queue_for_phone("ring_phone", {})
    assert device.poll_every(datetime(2026, 11, 28, 14, 0)) == 10


def test_proactive_lines_are_spoken_once(monkeypatch):
    from interfaces.web import server_stream as ss
    said = []

    class Conn:
        def __init__(self, name, heard):
            self.name, self.last_heard, self.connected_at = name, heard, 0.0

        async def proactive(self, text, widget=None, speak=True):
            said.append((self.name, speak))
    monkeypatch.setattr(ss, "CONNECTIONS", {Conn("pc", 10.0), Conn("phone", 99.0)})
    asyncio.run(ss.broadcast("Wait starts in 10 minutes."))
    assert sorted(said) == [("pc", False), ("phone", True)]


def test_away_from_home_means_a_shorter_window(pl):
    from interfaces.web import server_stream as ss
    pl.remember_at("home", 51.58, 4.76)
    assert not ss.away_from_home()                         # no fresh fix: assume home
    pl.update(51.5950, 4.7790, 15)
    assert ss.away_from_home()
    pl.update(51.58, 4.76, 15)
    assert not ss.away_from_home()


def test_a_phone_recording_without_eva_is_not_a_command():
    from interfaces.web.server_stream import heard_wake
    assert heard_wake("ZippZapp.") is None and heard_wake("Eva, play music") == "play music"


def test_a_chat_without_a_title_from_claude_gets_his_first_words(monkeypatch):
    from core import chats
    chat = {"turns": [{"role": "you", "text": "Remind me to buy milk when I pass Albert Heijn"},
                      {"role": "eva", "text": "Done."}], "titled": False}
    written = {}
    monkeypatch.setattr(chats, "get", lambda cid: chat)
    monkeypatch.setattr(chats, "_read", lambda cid: dict(chat))
    monkeypatch.setattr(chats, "_write", lambda c: written.update(c))
    monkeypatch.setattr(chats, "_cloud_ok", lambda: False)
    monkeypatch.setattr(chats, "THREADED", False)
    chats.make_title("abc")
    assert written["title"] == "Remind me to buy milk"


def test_beeps_when_she_starts_and_stops_listening():
    html = Path("interfaces/web/eva.html").read_text(encoding="utf-8")
    assert "function listenCue(dir)" in html and "listenCue('up'); }" in html and "listenCue('down')" in html
    from core.ui_settings import FIELDS
    keys = [k for name, items in FIELDS if name == "Listening" for k, *_ in items]
    assert "voice.beeps" in keys


def test_her_folder_tools_and_restart_are_cheap_and_logged():
    for t in ("code_import", "copy_my_file", "restart_me"):
        assert risk.judge(t, {})[0] == "tell"


# ---------------------------------------------------------------- v1.3.1 (Nov 29, 00:30 log)
def test_the_brain_switch_in_the_window_reaches_her_brain(monkeypatch, tmp_path):
    """00:33: he pressed 'auto' four times; she kept the 'local only' he had said by voice."""
    from fastapi.testclient import TestClient
    from core import one
    from core.brain import get_brain
    from interfaces.web import server_stream
    monkeypatch.setattr(one, "enabled", lambda: True)
    one.set_backend("local")
    c = TestClient(server_stream.app)
    assert c.post("/api/brain", json={"mode": "auto"}).status_code == 200
    assert one.backend_choice() == "local_first"
    c.post("/api/brain", json={"mode": "cloud"})
    assert one.backend_choice() == "cloud"
    assert get_brain().mode() == "cloud"


def test_local_first_hands_over_after_25_seconds():
    from core.one import DEFAULTS
    import yaml
    assert DEFAULTS["local_timeout_s"] == 25
    assert yaml.safe_load(Path("config/settings.yaml").read_text(encoding="utf-8"))["one"]["local_timeout_s"] == 25


def test_memory_notes_use_her_own_local_model(monkeypatch):
    """00:31: qwen2.5:3b sat half on the CPU next to qwen3.5:4b, because memory notes used the old small model."""
    import core.orchestrator_hybrid as orch_mod
    from core import one
    seen = {}

    async def fake(cortex, text, **kw):
        seen.update(kw)
        return []
    monkeypatch.setattr(orch_mod, "extract_and_store", fake)
    monkeypatch.setattr(one, "enabled", lambda: True)
    o = orch_mod.HybridOrchestrator.__new__(orch_mod.HybridOrchestrator)
    o.cfg = {"decision_model": "qwen2.5:3b-instruct", "base_url": "http://127.0.0.1:11434", "keep_alive": "30m"}
    o.cortex, o.bus = None, type("B", (), {"publish": lambda *a: None})()
    asyncio.run(o._extract("I like my coffee black"))
    assert seen["model"] == one.cfg()["local_model"] and seen["think"] is False


def test_a_real_request_after_the_phones_wake_word_still_runs():
    """00:36: 'Do you know where I am?' (its 'Hey Eva' fell before the recording) was dropped by v1.3."""
    import re
    src = Path("interfaces/web/server_stream.py").read_text(encoding="utf-8")
    assert "len(re.findall(r\"[A-Za-z']+\", text)) < 3" in src
    assert len(re.findall(r"[A-Za-z']+", "ZippZapp.")) < 3 <= len(re.findall(r"[A-Za-z']+", "Do you know where I am?"))


@pytest.mark.one_brain
def test_a_slow_local_step_hands_over_at_the_deadline(eva, monkeypatch):
    """v1.3.2, Nov 29 00:51: one local thinking step took 54 to 76 s in 'auto'; the limit was only checked between
    steps. Now the step itself has the deadline."""
    from core import one
    from core.one.backends import ScriptedBackend

    class Slow(ScriptedBackend):
        async def step(self, *a, **k):
            await asyncio.sleep(5)
            return Step(text="far too late")
    local = Slow([], "qwen3.5:4b")
    local.kind = "local"
    cloud = ScriptedBackend([Step(text="You're at home, sir.")], "claude-haiku-5-5")
    cloud.kind = "cloud"
    eva.brain().backend_override = [local, cloud]
    import core.one.loop as loop_mod
    real = loop_mod.cfg
    monkeypatch.setattr(loop_mod, "cfg", lambda: {**real(), "local_timeout_s": 0.3})
    t = time.time()
    reply, _ = say(eva, "where am I?")
    assert reply == "You're at home, sir." and time.time() - t < 3




def test_repeating_her_suggestion_later_is_him():
    stt = FakeSTT("Set a reminder for 6 pm tonight please")

    async def go():
        lst, log, clock = make(stt)
        lst.said("Should I set a reminder for 6 pm tonight?")
        await lst.set_speaking(True)
        await lst.set_speaking(False)
        clock.t += 12.0
        lst.arm(10)
        await lst.feed(speech(30) + silence(100))
        await lst.idle()
        return log["commands"]
    assert run_async(go) == ["Set a reminder for 6 pm tonight please"]
