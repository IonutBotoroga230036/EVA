"""v1.3.3: what his 29 Nov logs showed (brightness taken for volume, her phone voice taken for his, long answers
going silent, an expired Google sign-in, home 130 m off). Nothing here touches a real account, screen, file or
device: the brightness package, the Google sign-in and the token file are all fakes."""

import asyncio
import json
import sys
import types

import pytest

from core.one.backends import Step
from tests.test_listen import FakeSTT, make, silence, speech
from tests.test_v10 import call, eva, say, script  # noqa: F401  (eva is a fixture)


def run_async(fn):
    return asyncio.run(fn())


# ---------------------------------------------------------------- brightness is not the volume
@pytest.mark.parametrize("text,expected", [
    ("Turn down the brightness of my computer.", ("set_brightness", {"change": -20})),
    ("Turn down the brightness, not the sound.", ("set_brightness", {"change": -20})),
    ("raised the brightness of my computer all the way up.", ("set_brightness", {"level": 100})),
    ("set the brightness to 40", ("set_brightness", {"level": 40})),
    ("dim my screen a little", ("set_brightness", {"change": -10})),
])
def test_brightness_words_set_the_brightness(text, expected):
    from core.orchestrator_hybrid import ToolBelt, fast_path
    assert fast_path(text, ToolBelt(None, None)) == expected


@pytest.mark.parametrize("text", ["Can you turn down this? Can you?", "turn the music down", "lower the volume",
                                  "turn it up a bit", "volume down"])
def test_the_volume_reflex_still_works(text):
    from core.orchestrator_hybrid import ToolBelt, fast_path
    assert fast_path(text, ToolBelt(None, None))[0] == "media_control"


def test_turn_down_something_else_goes_to_the_brain():
    from core.orchestrator_hybrid import ToolBelt, fast_path
    assert fast_path("turn down the heating", ToolBelt(None, None)) is None
    assert fast_path("what a bright idea", ToolBelt(None, None)) is None


def test_set_brightness_uses_the_package_not_a_task(monkeypatch):
    from core import brightness
    state = {"level": 40, "sets": []}
    fake = types.SimpleNamespace(get_brightness=lambda: [state["level"]],
                                 set_brightness=lambda v: (state["sets"].append(v), state.update(level=v)))
    monkeypatch.setitem(sys.modules, "screen_brightness_control", fake)
    out = brightness.tool_set_brightness(change=-20)
    assert state["sets"] == [20] and json.loads(out["result"]) == {"brightness": 20} and "20" in out["say"]
    out = brightness.tool_set_brightness(level=130)
    assert state["sets"][-1] == 100 and out["say"] == "Brightness all the way up, sir."


def test_a_screen_without_brightness_control_says_so(monkeypatch):
    from core import brightness

    def boom(v):
        raise RuntimeError("no DDC/CI")
    monkeypatch.setitem(sys.modules, "screen_brightness_control",
                        types.SimpleNamespace(get_brightness=lambda: [], set_brightness=boom))
    assert "doesn't take brightness" in json.loads(brightness.tool_set_brightness(level=50)["result"])["error"]


def test_brightness_is_free_and_a_reflex():
    from core.one import DEFAULTS, risk
    from core.tools_native import REGISTRY, TOOL_SCHEMAS
    assert "set_brightness" in REGISTRY and any(s["function"]["name"] == "set_brightness" for s in TOOL_SCHEMAS)
    assert "set_brightness" in risk.TELL and "set_brightness" in DEFAULTS["reflexes"]


# ---------------------------------------------------------------- her voice on the phone
def test_her_reply_heard_by_the_phone_mic_is_not_his_even_when_the_window_opens():
    """Nov 29 01:13: phone, no echo cancellation. Her reply began while she spoke, the follow-up window opened when
    she finished, and the reply ('Albert Hygiene') was taken for his words."""
    stt = FakeSTT("You're at home, sir, about 490 meters from the nearest Albert Hygiene.")

    async def go():
        lst, log, clock = make(stt)
        lst.barge_mode = "wake"
        lst.said("You're at home, sir, about 490 metres from the nearest Albert Heijn.")
        await lst.set_speaking(True)
        await lst.feed(speech(60))                    # her voice, through the phone's speaker into its mic
        await lst.set_speaking(False)
        lst.arm(12)                                   # the follow-up window opens
        await lst.feed(speech(10) + silence(100))
        await lst.idle()
        return log["commands"]
    assert run_async(go) == []


def test_eva_said_over_her_voice_still_counts_after_she_stops():
    stt = FakeSTT("Albert Heijn Eva where am I")

    async def go():
        lst, log, clock = make(stt)
        lst.barge_mode = "wake"
        await lst.set_speaking(True)
        await lst.feed(speech(60))
        await lst.set_speaking(False)
        lst.arm(12)
        await lst.feed(speech(10) + silence(100))
        await lst.idle()
        return log["commands"]
    assert run_async(go) == ["where am I"]


def test_after_she_stops_his_words_are_his():
    stt = FakeSTT("what about tomorrow")

    async def go():
        lst, log, clock = make(stt)
        lst.barge_mode = "wake"
        await lst.set_speaking(True)
        await lst.set_speaking(False)
        lst.arm(12)
        await lst.feed(speech(30) + silence(100))
        await lst.idle()
        return log["commands"]
    assert run_async(go) == ["what about tomorrow"]


# ---------------------------------------------------------------- long answers are spoken to the end
@pytest.mark.one_brain
def test_a_long_answer_after_a_promise_like_sentence_is_spoken_whole(eva):
    """Nov 29 09:26: everything after a sentence like "I'm setting ..." waited for a tool call; none came, the wait
    was dropped, and he heard nothing of the rest."""
    script(eva, [Step(calls=[call("lights_power", on=True)]),
                 Step(text="Lights on, sir. I'm setting them warm for the evening. Enjoy the rest of your day.")])
    reply, events = say(eva, "make it cosy in here")
    spoken = "".join(e["text"] for e in events if e["type"] == "token")
    assert "Enjoy the rest of your day." in spoken and "I'm setting them warm" in spoken
    assert reply.endswith("Enjoy the rest of your day.")


# ---------------------------------------------------------------- Google sign-in expired
def test_an_expired_google_sign_in_opens_the_sign_in_page(tmp_path, monkeypatch):
    """Nov 29 09:17: invalid_grant on every call, and she sent him to 'Settings Security 2-Step Verification'."""
    from core import google_api
    from skills.calendar import tools as cal
    token = tmp_path / "token.json"
    token.write_text("{}", encoding="utf-8")
    opened = []
    monkeypatch.setattr(google_api, "TOKEN", token)
    monkeypatch.setattr(google_api, "credentials_present", lambda: True)
    monkeypatch.setattr(google_api, "start_auth_background", lambda: opened.append(1) or True)

    class Dead:
        def __getattr__(self, name):
            raise RuntimeError("('invalid_grant: Token has been expired or revoked.', {'error': 'invalid_grant'})")
    monkeypatch.setattr(cal, "get_google", lambda: Dead())
    out = cal.calendar_agenda("today")
    res = json.loads(out["result"])
    assert opened == [1] and res["error"] == "Google sign-in expired" and "sign-in page" in res["done_already"]
    assert not token.exists() and (tmp_path / "token.expired.json").exists()     # never refreshed again
    assert google_api._client is None


def test_other_google_errors_stay_errors(monkeypatch):
    from core import google_api
    from skills.calendar import tools as cal
    monkeypatch.setattr(google_api, "start_auth_background", lambda: pytest.fail("no sign-in for a timeout"))

    class Slow:
        def __getattr__(self, name):
            raise RuntimeError("timed out")
    monkeypatch.setattr(cal, "get_google", lambda: Slow())
    assert json.loads(cal.calendar_agenda("today")["result"]) == {"error": "timed out"}


# ---------------------------------------------------------------- home, with the fix's accuracy
def test_home_counts_when_the_fix_is_vague_enough_to_be_home(tmp_path):
    """Nov 29 01:19: at home, a fix 130 m off with 150 m accuracy, and she said he wasn't at a saved place."""
    from core.places import Places, meters
    p = Places(tmp_path / "places.json")
    p.remember_at("home", 51.5940, 4.8051, 80)
    lat = 51.5940 + 130 / 111_000
    assert round(meters((lat, 4.8051), (51.5940, 4.8051))) == 130
    p.update(lat, 4.8051, acc=150)
    assert p.where()["at"] == "home"
    p.update(lat, 4.8051, acc=10)                     # a sharp fix 130 m away: not home
    assert p.where()["at"] is None


# ---------------------------------------------------------------- small things
def test_a_finished_task_does_not_say_done_twice():
    import re
    say = "Done, sir. Brightness is now at 100, sir."
    assert re.sub(r"^\s*(?:done|finished|all done)[,.!]?\s*(?:sir[.!,]?)?\s*", "", say, flags=re.I) == \
        "Brightness is now at 100, sir."
    from pathlib import Path
    assert "(?:done|finished|all done)" in Path("core/agent/runner.py").read_text(encoding="utf-8")


def test_a_line_shown_in_one_window_and_said_in_another_is_written_once():
    from pathlib import Path
    src = Path("interfaces/web/server_stream.py").read_text(encoding="utf-8")
    assert 'if speak or not any(c is not self and getattr(c, "chat_id", None) == self.chat_id for c in CONNECTIONS)' \
        in src


def test_the_prompt_says_do_it_yourself_and_talk_first_when_he_wants_to_talk():
    from core.one.prompt import CORE
    assert "Never tell him to do something one of your tools can do" in CORE
    assert "build or change nothing until he says go" in CORE
