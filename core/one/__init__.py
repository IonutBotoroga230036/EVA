"""One brain (v1.0): one model decides every turn, with her tools, in her own words.

Before v1.0 a sentence went through regex reflexes, five understanding modes, a local decision step, guards, canned
confirmations and then maybe the mind. Each layer could swallow or misroute it (Nov 27: "Stop the task" was taken
as an answer to a waiting task; a failed search fell back to a 3B model that made up a price). Now:

    reflex (lights, volume, "stop")  ->  done, instantly
    everything else                  ->  the brain: thinks, calls tools, the risk judge decides what may just
                                         happen, the journal records every decision (and how to undo it)

The brain is the same loop with two backends (core/one/backends.py). v2.0 (Nov 29): ONE brain per turn, chosen up
front, no local attempt first:
    auto (default)  Claude Haiku 5.5; she switches herself to Sonnet (think_harder) to plan or build; when Claude
                    can't be reached (no key, no budget, no network) the local model answers instead
    cloud           Claude only
    local           Ollama on this PC (qwen3.5:4b): free, slower, nothing leaves the PC
"local_first" (v1.0 to v1.3) is read as auto.

one.mode: classic brings back the old routing for this version, in case something feels worse.
"""

from __future__ import annotations

from typing import Any

DEFAULTS: dict[str, Any] = {
    "mode": "one",                         # one | classic
    "backend": "auto",                     # auto | cloud | local  (v2.0; "local_first" = auto)
    "local_model": "qwen3.5:4b",
    "local_fallback_model": "",            # empty = inference.local.decision_model
    "local_think": True,                   # thinking steps on the local model (slower, better)
    "local_tools": 22,                     # tools shown to the local model each turn (it can ask for more)
    "local_ctx": 12288,
    "cloud_model": "claude-haiku-5-5",
    "hard_model": "claude-sonnet-5-5",
    "cloud_effort": "low",
    "max_steps": 8,
    "max_tokens": 3000,
    "history_turns": 10,
    # v2.0: instant only for the plain commands; everything else is her own decision
    "reflexes": ["lights_power", "lights_set", "set_volume", "set_brightness", "media_control", "spotify_volume",
                 "spotify_play", "task_cancel", "task_pause", "task_resume", "get_datetime", "phone_timer"],
}

# tools the brain never sees: routing leftovers of the old way, helpers only undo uses, and (v2.0) FORGE: a second
# builder that didn't know her tools (Nov 29 10:26 it refused a calendar skill "without calendar access")
HIDDEN = {"work_it_out", "set_conversation_mode", "think_deeply", "calendar_restore", "shopping_restore",
          "forge_build", "forge_status", "forge_install", "forge_discard", "forge_cancel", "forge_list",
          "archive_my_skill"}
CHOICES = ("auto", "cloud", "local")
_ALIAS = {"local_first": "auto", "claude": "cloud", "online": "cloud", "offline": "local", "automatic": "auto"}


def _norm(choice) -> str:
    c = str(choice or "").strip().lower()
    return _ALIAS.get(c, c)


def cfg() -> dict:
    try:
        from core.settings import get_settings
        return {**DEFAULTS, **(get_settings().get("one") or {})}
    except Exception:
        return dict(DEFAULTS)


def mode() -> str:
    m = str(cfg().get("mode") or "one").lower()
    return m if m in ("one", "classic") else "one"


def enabled() -> bool:
    return mode() == "one"


def backend_choice() -> str:
    """What he picked (settings or by voice): auto, cloud or local."""
    try:
        from core.brain import get_brain
        said = _norm((get_brain()._state().get("features") or {}).get("one"))
        if said in CHOICES:
            return said
    except Exception:
        pass
    b = _norm(cfg().get("backend") or "auto")
    return b if b in CHOICES else "auto"


def set_backend(choice: str) -> str:
    """'Eva, use local for everything' / the window: remembered with the other brain switches."""
    choice = _norm(choice)
    if choice not in CHOICES:
        raise ValueError("auto, cloud or local")
    from core.brain import get_brain
    b = get_brain()
    st = b._state()
    st.setdefault("features", {})["one"] = choice
    b._save(st)
    return choice
