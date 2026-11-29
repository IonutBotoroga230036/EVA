"""Screen brightness on his PC (v1.3.3, Nov 29). One call, no computer task.

Nov 29 02:08 and 09:40: "turn down the brightness" became "A little quieter, sir." six times, then two computer
tasks at 0.09 to 0.13 euro each dragged the Windows slider, and she told him to do it himself. Brightness is a
setting like the volume: she sets it in a split second.

Uses screen-brightness-control (0.27.2, June 2026): the laptop panel through WMI and external monitors through
DDC/CI, the same thing the Windows slider changes.
"""

from __future__ import annotations

import json
import re

from loguru import logger


def _sbc():
    import screen_brightness_control as sbc
    return sbc


def now() -> int | None:
    try:
        levels = _sbc().get_brightness()
        return int(levels[0]) if levels else None
    except Exception:
        return None


def tool_set_brightness(level: int | None = None, change: int | None = None, **_):
    """level: an exact 0-100. change: up or down by that much (+20, -20). One of the two."""
    try:
        sbc = _sbc()
    except Exception:
        return {"result": json.dumps({"error": "screen brightness needs the package screen-brightness-control "
                                               "(install_package can add it)"})}
    try:
        if level is None and change is None:
            change = 20
        if level is not None:
            target = max(0, min(100, int(float(level))))
        else:
            before = now()
            target = max(0, min(100, (before if before is not None else 50) + int(float(change))))
        sbc.set_brightness(target)
        after = now()
        shown = after if after is not None else target
        return {"result": json.dumps({"brightness": shown}),
                "say": f"Brightness at {shown}, sir." if shown not in (0, 100) else
                       ("Brightness all the way up, sir." if shown == 100 else "Brightness all the way down, sir."),
                "exact": True}
    except Exception as e:
        logger.warning(f"BRIGHTNESS: couldn't set it ({e})")
        return {"result": json.dumps({"error": f"this screen doesn't take brightness commands ({str(e)[:160]}); "
                                               f"open_settings 'display' shows the slider"})}


def from_words(text: str) -> dict | None:
    """'turn the brightness all the way up', 'dim my screen', 'brightness to 40' -> the call, or None."""
    t = (text or "").lower()
    if not re.search(r"\b(brightness|bright|brighter|dim|dimmer|darker)\b", t):
        return None
    if not re.search(r"\b(brightness|screen|monitor|display|brighter|dim|dimmer|darker)\b", t):
        return None                                   # "bright idea" is not a setting
    m = re.search(r"\b(?:to|at)\s+(\d{1,3})\s*(?:%|percent)?", t)
    if m:
        return {"level": int(m.group(1))}
    if re.search(r"\b(all the way|max(?:imum)?|full|fully|100)\b", t):
        return {"level": 0 if re.search(r"\b(down|lowest|min(?:imum)?|dim|darker)\b", t) else 100}
    if re.search(r"\b(down|lower|reduce|decrease|dim|dimmer|darker|less)\b", t):
        return {"change": -10 if re.search(r"\b(bit|little|tiny|slightly)\b", t) else -20}
    if re.search(r"\b(up|raise|increase|brighter|more|higher)\b", t):
        return {"change": 10 if re.search(r"\b(bit|little|tiny|slightly)\b", t) else 20}
    return None


SCHEMAS = [{"type": "function", "function": {
    "name": "set_brightness",
    "description": "Set his PC screen brightness right away: level 0 to 100, or change it by an amount (+20 "
                   "brighter, -20 darker). Never a computer task or the settings page for this.",
    "parameters": {"type": "object", "properties": {
        "level": {"type": "integer", "description": "Exact brightness 0-100 ('all the way up' = 100)."},
        "change": {"type": "integer", "description": "Relative change, e.g. 20 or -20."}}}}}]
FUNCTIONS = {"set_brightness": tool_set_brightness}
GUARDS = {"set_brightness": r"\b(brightness|bright|brighter|dim|dimmer|darker|screen|monitor|display)\b"}
ACTIONS = {"set_brightness"}
EXACT = {"set_brightness"}
