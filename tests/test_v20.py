"""v2.0: one brain per turn, nothing between her words and him, one way to grow, notes about him, location as facts.
Nothing here touches a real account, file, phone, Claude or Ollama: the brain is scripted, files are in a temp
folder."""

import json

import pytest

import core.one as one
from core.one import journal, made, notes, prompt
from core.one.backends import BackendError, ScriptedBackend, Step
from tests.test_v10 import call, eva, say, script  # noqa: F401  (eva is a fixture)

pytestmark = pytest.mark.one_brain


# ---------------------------------------------------------------- one brain per turn
def test_auto_is_the_default_and_local_first_means_auto(monkeypatch):
    monkeypatch.setattr(one, "cfg", lambda: {**one.DEFAULTS})
    assert one.DEFAULTS["backend"] == "auto"
    assert one.set_backend("local_first") == "auto" and one.backend_choice() == "auto"
    assert one.set_backend("claude") == "cloud"
    with pytest.raises(ValueError):
        one.set_backend("mars")


def test_auto_asks_claude_first_and_local_only_when_claude_is_out_of_reach(eva, monkeypatch):
    brain = eva.brain()
    monkeypatch.setattr(one, "backend_choice", lambda: "auto")
    monkeypatch.setattr(type(brain.cloud()), "available", lambda self: True)
    assert [b.kind for b in brain.plan()] == ["cloud", "local"]
    monkeypatch.setattr(one, "backend_choice", lambda: "local")
    assert [b.kind for b in brain.plan()] == ["local"]
    monkeypatch.setattr(one, "backend_choice", lambda: "auto")
    monkeypatch.setattr(type(brain.cloud()), "available", lambda self: False)
    assert [b.kind for b in brain.plan()] == ["local"]


def test_when_claude_cant_be_reached_the_local_model_answers(eva):
    cloud = ScriptedBackend([BackendError("budget used up")], "claude-haiku-5-5")
    cloud.kind = "cloud"
    local = ScriptedBackend([Step(text="Here, sir, from this PC.")], "qwen3.5:4b")
    local.kind = "local"
    eva.brain().backend_override = [cloud, local]
    reply, _ = say(eva, "hello?")
    assert reply == "Here, sir, from this PC."


def test_a_slow_answer_is_never_taken_away_from_her(eva):
    """v1.0 to v1.3 gave the local model 25 s, then started over with Claude. Now nothing hands over on time."""
    from core.one import tools
    assert "hand_to_cloud" not in tools.LOOP_NAMES and "local_timeout_s" not in one.DEFAULTS


# ---------------------------------------------------------------- nothing between her words and him
def test_her_words_are_spoken_as_they_come(eva):
    """Nov 29 09:26: a promise-like sentence held back everything after it, and the answer went silent."""
    b = script(eva, [Step(text="Let me check your calendar.", calls=[call("calendar_agenda", day="today")]),
                     Step(text="Three things today, sir. I'm moving nothing. Lunch is at noon.")])
    reply, events = say(eva, "what's on today?")
    spoken = "".join(e["text"] for e in events if e["type"] == "token")
    assert "Let me check your calendar." in spoken and "I'm moving nothing. Lunch is at noon." in spoken
    assert reply == "Three things today, sir. I'm moving nothing. Lunch is at noon."
    assert len(b.calls_seen) == 2                      # no check sent anything back to be rewritten


def test_her_answer_is_not_rewritten(eva):
    """Nov 29 10:41: a check sent a right answer back, her speech was repeated three times."""
    b = script(eva, [Step(text="Got it, sir. Leaving those entries as they are.")])
    reply, events = say(eva, "don't remove them")
    assert reply == "Got it, sir. Leaving those entries as they are." and len(b.calls_seen) == 1
    assert not any(e.get("replaced") for e in events if e["type"] == "final")


def test_no_em_dashes_reach_him(eva):
    script(eva, [Step(text="Done, sir — lights are off.")])
    reply, _ = say(eva, "make it dark in here")
    assert "—" not in reply


def test_only_plain_commands_are_instant():
    reflexes = set(one.DEFAULTS["reflexes"])
    assert {"lights_power", "set_volume", "set_brightness", "media_control", "task_cancel"} <= reflexes
    assert not reflexes & {"keep_listening", "phone_ring", "focus_mode", "set_mood", "do_not_disturb"}


def test_lets_talk_goes_to_her_not_a_listening_mode(eva):
    b = script(eva, [Step(text="Sure, sir. What's on your mind?")])
    reply, _ = say(eva, "Let's talk.")
    assert reply == "Sure, sir. What's on your mind?" and len(b.calls_seen) == 1


def test_deleting_from_his_calendar_is_a_change_he_can_undo():
    from core.one import risk
    assert risk.judge("calendar_delete", {"title": "Lunch"})[0] == "tell"
    assert risk.judge("message_reply", {})[0] == "ask"           # sending as him still asks
    assert risk.judge("task_start", {"budget_euros": 50})[0] == "ask"      # so does spending over the limit


# ---------------------------------------------------------------- one way to grow
CODE_V1 = 'def run(eva, day="today"):\n    out = eva.call("calendar_agenda", {"day": day})\n    return len(out.get("events", []))\n'
CODE_V2 = 'def run(eva, day="today"):\n    out = eva.call("calendar_agenda", day=day)\n    return {"count": len(out.get("events", []))}\n'


def test_a_skill_can_pass_a_dict_to_eva_call(eva):
    """Nov 29 10:26: 'Eva.call() takes 2 positional arguments but 3 were given'."""
    out = made.make("count_today", "count today's events", CODE_V1, None, {"day": "today"}, eva.belt.execute,
                    eva.belt.is_action, eva.belt.has)
    assert out["ok"] and out["value"] == 3


def test_the_same_name_replaces_and_the_old_version_is_archived(eva):
    made.make("count_today", "count", CODE_V1, None, {}, eva.belt.execute, eva.belt.is_action, eva.belt.has)
    out = made.make("count_today", "count better", CODE_V2, None, {}, eva.belt.execute, eva.belt.is_action,
                    eva.belt.has)
    assert out["ok"] and out["archived"] and made.code_of("count_today") == CODE_V2
    assert made.manifest("count_today")["version"] == 2
    assert [m["name"] for m in made.listing()] == ["count_today"]             # one tool, not two
    assert (made.DIR / "_archive" / out["archived"] / "skill.py").read_text(encoding="utf-8") == CODE_V1


def test_a_broken_new_version_keeps_the_working_one(eva):
    made.make("count_today", "count", CODE_V1, None, {}, eva.belt.execute, eva.belt.is_action, eva.belt.has)
    bad = 'def run(eva):\n    return int("all day")\n'
    out = made.make("count_today", "count", bad, None, {}, eva.belt.execute, eva.belt.is_action, eva.belt.has)
    assert not out["ok"] and out["kept"] and made.code_of("count_today") == CODE_V1


def test_replaces_archives_the_half_built_ones(eva):
    for n in ("day_structure_profile", "weekly_planner"):
        made.make(n, "old", CODE_V1, None, {}, eva.belt.execute, eva.belt.is_action, eva.belt.has)
    out = made.make("restructure_day", "plan a day", CODE_V2, None, {}, eva.belt.execute, eva.belt.is_action,
                    eva.belt.has, replaces=["skill_day_structure_profile", "weekly_planner"])
    assert {r["name"] for r in out["replaced"]} == {"day_structure_profile", "weekly_planner"}
    assert [m["name"] for m in made.listing()] == ["restructure_day"]
    assert len(list((made.DIR / "_archive").iterdir())) == 2                  # archived, never deleted


def test_he_sees_her_new_tool_and_its_code_and_undo_takes_it_back(eva):
    script(eva, [Step(calls=[call("make_skill", name="count_today", purpose="count today's events", code=CODE_V1,
                                  example_args={})]),
                 Step(text="Made it, sir: it counts today's events.")])
    _, events = say(eva, "make yourself a tool that counts today's events")
    card = next(e["data"] for e in events if e["type"] == "widget")
    assert "skill_count_today" in card["title"] and 'eva.call("calendar_agenda"' in card["text"]
    step = next(s for s in journal.recent(1)[0]["steps"] if s["tool"] == "make_skill")
    assert step["undo"]["tool"] == "archive_my_skill"
    from core.tools_native import REGISTRY
    out = REGISTRY["archive_my_skill"](**step["undo"]["args"])
    assert "aside" in out["say"] and made.manifest("count_today") is None


def test_undo_of_an_update_brings_back_the_previous_version(eva):
    from core.tools_native import REGISTRY
    made.make("count_today", "count", CODE_V1, None, {}, eva.belt.execute, eva.belt.is_action, eva.belt.has)
    out = made.make("count_today", "count better", CODE_V2, None, {}, eva.belt.execute, eva.belt.is_action,
                    eva.belt.has)
    REGISTRY["archive_my_skill"](bring_back_archived=out["archived"])
    assert made.code_of("count_today") == CODE_V1


def test_forge_is_not_hers_to_call_any_more(eva):
    names = {t["function"]["name"] for t in eva.brain()._all_schemas()}
    assert not names & {"forge_build", "forge_status", "archive_my_skill"} and "make_skill" not in names
    from core.one.tools import LOOP_TOOLS
    assert "make_skill" in {t["function"]["name"] for t in LOOP_TOOLS}


# ---------------------------------------------------------------- she knows what she can do
def test_her_instructions_carry_a_map_of_all_her_tools(eva):
    system = prompt.system(schemas=eva.brain()._all_schemas())
    assert "What you can do" in system and "calendar_delete" in system and "set_brightness" in system
    assert "Find a way" in system and "think_harder first" in system
    assert "hand_to_cloud" not in system


def test_think_harder_is_how_she_plans_and_builds():
    from core.one.tools import THINK_HARDER
    d = THINK_HARDER["function"]["description"]
    assert "Sonnet" in d and "making or fixing a tool" in d and "restructuring his day" in d


# ---------------------------------------------------------------- notes about him
def test_a_note_is_kept_listed_and_undone():
    from core.tools_native import REGISTRY
    out = REGISTRY["note_write"](topic="calendar style", text="Blocks are named 'Brush Teeth', 'Shower'.")
    assert notes.read("calendar style").startswith("Blocks are named") and "calendar style" in notes.topics()
    assert out["undo"]["tool"] == "note_forget"
    REGISTRY["note_write"](topic="calendar style", text="A shower takes 15 minutes.", add=True)
    assert "15 minutes" in notes.read("calendar style") and "Brush Teeth" in notes.read("calendar style")
    assert "calendar style" in json.loads(REGISTRY["note_read"](topic="calendar style")["result"])["topic"]
    REGISTRY[out["undo"]["tool"]](**out["undo"]["args"])
    assert notes.read("calendar style") == ""


def test_her_notes_are_in_her_situation():
    notes.tool_note_write("calendar style", "x")
    assert "Your notes about him (note_read): calendar style" in prompt.situation(None)


# ---------------------------------------------------------------- location as facts
def test_where_he_is_comes_as_facts_for_her_to_judge(tmp_path, monkeypatch):
    """Nov 29 01:19: at home, the fix 130 m off with poor accuracy; she said he wasn't at a saved place."""
    from core import places
    p = places.Places(tmp_path / "places.json")
    monkeypatch.setattr(places, "_places", p)
    p.remember_at("home", 51.5940, 4.8051, 80)
    p.update(51.5940 + 130 / 111_000, 4.8051, acc=150)
    out = places.tool_where_am_i()
    f = json.loads(out["result"])
    assert f["at"] is None and f["nearest"] == "home" and f["distance_m"] == 130 and f["accuracy_m"] == 150
    assert "judge for yourself" in f["note"] and "say" not in out
    assert "130 m from home, accurate to about 150 m" in p.summary()


def test_the_phone_is_asked_for_a_precise_fix_when_he_asks(tmp_path, monkeypatch):
    from core import device, places
    p = places.Places(tmp_path / "places.json")
    monkeypatch.setattr(places, "_places", p)
    p.remember_at("home", 51.5940, 4.8051, 80)
    import time
    p.update(51.5952, 4.8051, acc=150, ts=time.time() - 60)
    asked = []

    def ask(cap, action, args):
        asked.append((cap, action))
        p.update(51.5941, 4.8051, acc=8, ts=time.time())               # the GPS fix arrives
        return {"ok": True}
    monkeypatch.setattr(device, "phones", lambda cap: ["phone"] if cap == "locate" else [])
    monkeypatch.setattr(device, "LOOP", object())
    monkeypatch.setattr(device, "_ask", ask)
    f = json.loads(places.tool_where_am_i()["result"])
    assert asked == [("locate", "locate_now")] and f["precise_fix_just_now"] and f["at"] == "home"
    assert f["accuracy_m"] == 8


def test_the_phone_app_has_the_precise_fix_action():
    from pathlib import Path
    for base in ("android", "android_overlay"):
        root = Path(f"apps/eva_android/{base}/app/src/main/kotlin/nl/ionut/eva_android")
        assert '"locate_now" -> EvaLocation.precise(ctx)' in (root / "DeviceActions.kt").read_text(encoding="utf-8")
        assert "QUALITY_HIGH_ACCURACY" in (root / "EvaLocation.kt").read_text(encoding="utf-8")
    from core.device import PHONE_CAPS
    assert "locate" in PHONE_CAPS
