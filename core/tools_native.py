"""
Built-in tools for E.V.A.

Each tool returns {"result": <JSON string for the model>, "widget": <optional UI card>,
"say": <optional exact spoken confirmation>}. When a turn used only actions that
returned "say", the orchestrator speaks those lines verbatim and skips the LLM:
faster, and she can never misreport what she did ("Volume set to 0" after a pause).

GUARDS: an action only runs if the user's words plausibly ask for it. This stops
a small model from opening a website because a sentence was cut off.
ACK_PHRASES give the "phone call" feel: a short line spoken the instant a tool is
chosen, before it runs. ACTION_TOOLS change the world (volume, media, apps); after a
successful action the orchestrator stops the tool loop instead of chaining more calls.

Descriptions are written for a 3B model: say exactly when to use the tool and
when NOT to, because the description is the only thing it knows about it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import webbrowser
from datetime import datetime
from urllib.parse import quote_plus, urlparse

from loguru import logger

from core.weather import fill_from_words, get_weather_report, spoken as weather_spoken

try:
    import pyautogui
    PYAUTOGUI_OK = True
except Exception:
    PYAUTOGUI_OK = False

try:
    from ddgs import DDGS
    SEARCH_OK = True
except Exception:
    try:
        from duckduckgo_search import DDGS
        SEARCH_OK = True
    except Exception:
        SEARCH_OK = False

HOME_CITY = os.environ.get("EVA_HOME_CITY", "Breda")

ACK_PHRASES = {            # v0.8: say what she's doing, not "let me check" every time (spoken after voice.acks.after_ms)
    "get_weather": "Checking the weather, sir.",
    "web_search": "Searching the web, sir.",
    "calendar_agenda": "Looking at your calendar, sir.",
    "calendar_free": "Looking at your calendar, sir.",
    "email_unread": "Checking your inbox, sir.",
    "email_important": "Checking your inbox, sir.",
    "train_times": "Checking the trains, sir.",
    "nearby": "Looking at the map, sir.",
    "show_images": "Finding pictures, sir.",
    "find_videos": "Finding videos, sir.",
    "spotify_play": "Right away, sir.",
    "open_app": "Opening it now, sir.",
    "open_website": "One moment, sir.",
    "media_control": None,        # instant; the confirmation is the answer
    "set_volume": None,
    "set_brightness": None,
    "get_datetime": None,
    "_default": "One moment, sir.",
}

ACTION_TOOLS = {"spotify_play", "media_control", "set_volume", "open_app", "open_website", "send_to_phone"}

# Information tools whose "say" line IS the answer (exact data, no LLM rephrasing).
EXACT_TOOLS = {"get_weather", "get_datetime", "calculate", "budget_status", "set_brain_mode", "set_conversation_mode",
               "convert_currency",
               "crypto_price"}

# Before a tool runs, the user's own words can fill or correct its arguments.
def _fill_spotify(args: dict, text: str) -> dict:
    out = dict(args)
    if out.get("device") and not re.search(r"\b(phone|mobile|laptop|computer|pc|desktop|speaker|tv|on (?:my|the))\b",
                                           text or "", re.I):
        out.pop("device")                            # a device you never mentioned
    return out


def _fill_level(args: dict, text: str) -> dict:
    """Volume is 0-100 whatever the model or Whisper made of it ("250" was "to fifty")."""
    out = dict(args)
    try:
        n = int(float(out.get("level", 0)))
    except (TypeError, ValueError):
        return out
    if 200 <= n <= 300:
        n -= 200
    out["level"] = max(0, min(100, n))
    return out


def _fill_currency(args: dict, text: str) -> dict:
    out = dict(args)
    for k in ("from_currency", "to_currency"):
        v = str(out.get(k) or "").strip().lower()
        if v in ("lay", "lays", "lei", "leu"):
            out[k] = "RON"
    return out


def _fill_media(args: dict, text: str) -> dict:
    """Nov 23: "turn off the music in 10 minutes" planned a TOGGLE, which would START music that was already off.
    Stop words pause, resume words play; the toggle stays only when the words don't say which."""
    out = dict(args)
    if out.get("action") in (None, "", "playpause"):
        t = (text or "").lower()
        if re.search(r"\b(stop|pause|turn (?:it |the music |that )?off|switch (?:it |the music )?off|kill|silence|"
                     r"shut (?:it |the music )?(?:up|off)|enough music)\b", t):
            out["action"] = "pause"
        elif re.search(r"\b(resume|unpause|continue|turn (?:it |the music )?(?:back )?on|start (?:it|the music) "
                       r"(?:again|back)|play (?:it )?again|back on)\b", t):
            out["action"] = "play"
    return out


ARG_FILLERS = {"get_weather": fill_from_words, "media_control": _fill_media, "spotify_play": _fill_spotify, "spotify_volume": _fill_level,
               "set_volume": _fill_level, "convert_currency": _fill_currency}

# The user's message must match before an action runs (case-insensitive search).
GUARDS = {
    "open_app": r"\b(open|launch|start|run|fire up|pull up)\b",
    "open_website": r"\b(open|go to|visit|pull up|show me|load|launch|browse)\b",
    "spotify_play": r"\b(play|music|song|songs|spotify|playlist|album|listen|artist|put on)\b",
    "set_volume": r"\b(volume|louder|quieter|loud|quiet|sound|hear|mute|unmute|max)\b",
    "media_control": r"\b(pause|stop|play|resume|skip|next|previous|back|mute|unmute|track|song|music)\b",
    "get_weather": r"\b(weather|temperature|rain|raining|snow|sunny|sun|cold|hot|warm|forecast|wind|degrees|"
                   r"umbrella|jacket|outside|storm|cloudy|freezing)\b",
    "calculate": r"\d|\b(square root|percent|plus|minus|times|divided)\b",
    "budget_status": r"\b(budget|spent|spend|spending|cost|costs|credit|credits|money)\b",
    "set_brain_mode": r"\b(local|offline|cloud|online|claude|auto|automatic)\b",
    "set_conversation_mode": r"\bconversation\b",
    "send_to_phone": r"\b(telegram|phone|text me|message me|send me)\b",
    "convert_currency": r"\b(euros?|eur|dollars?|usd|pounds?|gbp|lei|ron|yen|francs?|currency|exchange|convert)\b|[€$£]",
    "crypto_price": r"\b(bitcoin|btc|ethereum|eth|crypto|solana|sol|dogecoin|doge|cardano|ada|xrp|ripple)\b",
}

TOOL_SCHEMAS = [
    {"type": "function", "function": {
        "name": "get_datetime",
        "description": "Get the current local date and time. Use for any question about the time, date, or day.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "get_weather",
        "description": ("Current weather or a forecast up to 16 days ahead for any city or country. "
                        "Use for ANY weather question, including tomorrow, a weekday, or a specific time. "
                        "Never guess weather and never use web_search for weather."),
        "parameters": {"type": "object", "properties": {
            "city": {"type": "string", "description": f"City or country. Leave empty for {HOME_CITY}, or the city "
                                                      "discussed earlier in the conversation."},
            "day": {"type": "string", "description": "'today', 'tomorrow', a weekday like 'friday', "
                                                     "'in 3 days', or a date like '2026-09-30'. Empty means now."},
            "hour": {"type": "string", "description": "Optional time, copied EXACTLY as the user said it "
                                                      "('6', '6pm', '18:00', 'evening'). Never convert it."},
        }}}},
    {"type": "function", "function": {
        "name": "convert_currency",
        "description": "Convert money between currencies at today's ECB rate, e.g. 'what's that in euros'.",
        "parameters": {"type": "object", "properties": {
            "amount": {"type": "number"}, "from_currency": {"type": "string", "description": "e.g. USD"},
            "to_currency": {"type": "string", "description": "e.g. EUR"}}, "required": ["amount", "from_currency"]}}},
    {"type": "function", "function": {
        "name": "crypto_price",
        "description": "Current price of a cryptocurrency (bitcoin, ethereum, solana...).",
        "parameters": {"type": "object", "properties": {
            "coin": {"type": "string"}, "currency": {"type": "string", "description": "Default EUR."}},
            "required": ["coin"]}}},
    {"type": "function", "function": {
        "name": "send_to_phone",
        "description": "Send the user a message on their phone (Telegram).",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string", "description": "The message, in the user's words."}}, "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "set_conversation_mode",
        "description": "Turn the conversation lane on or off (warmer, longer answers when the user just wants to talk).",
        "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}}},
    {"type": "function", "function": {
        "name": "set_brain_mode",
        "description": "Switch where heavy thinking and skill-building run: cloud (Claude), local (private, free), or auto.",
        "parameters": {"type": "object", "properties": {
            "mode": {"type": "string", "enum": ["auto", "cloud", "local"]},
            "feature": {"type": "string", "enum": ["", "conversation", "planning", "thinking", "forge", "mind"],
                        "description": "Only this feature; empty for everything."}}, "required": ["mode"]}}},
    {"type": "function", "function": {
        "name": "budget_status",
        "description": "Report how much of the cloud budget (Claude API) has been spent today and this month.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {
        "name": "calculate",
        "description": "Calculate a math expression exactly: arithmetic, percentages, powers, square roots.",
        "parameters": {"type": "object", "properties": {
            "expression": {"type": "string", "description": "The math as the user said it, e.g. '15% of 80'."}},
            "required": ["expression"]}}},
    {"type": "function", "function": {
        "name": "web_search",
        "description": ("Search the web for current facts about the world: news, prices, people, events. "
                        "Do NOT use for greetings, small talk, weather, or questions about yourself."),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "A short, specific search query."}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "web_read",
        "description": "Read a public web page as text: the live number behind a search result (a stock quote, a "
                       "price), an article, a timetable. find = the words to look for, to get only those lines.",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}, "find": {"type": "string", "description": "e.g. 'NVDA price'"}},
            "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "spotify_play",
        "description": "Start music on Spotify: a genre, playlist, artist, or 'liked songs' if unspecified.",
        "parameters": {"type": "object", "properties": {
            "what": {"type": "string", "description": "What to play, e.g. 'jazz', 'The Weeknd', 'my chill playlist', 'liked songs'."},
            "device": {"type": "string", "description": "Only if the user names one: 'phone', 'computer', a speaker name."}},
            "required": ["what"]}}},
    {"type": "function", "function": {
        "name": "media_control",
        "description": ("Control what's playing: pause (stop, pause or turn off the music), play (resume, turn the "
                        "music back on: what was playing, not something new), playpause (toggle, only when it's "
                        "unclear), next, previous. Use 'mute' ONLY when the user literally says mute or unmute."),
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string",
                       "enum": ["pause", "play", "playpause", "next", "previous", "volup", "voldown", "mute"]}},
            "required": ["action"]}}},
    {"type": "function", "function": {
        "name": "set_volume",
        "description": ("Set the system volume to an exact level 0 to 100, and unmute. If the user complains "
                        "the volume is at 0 or they can't hear, they want it RAISED, not set to 0."),
        "parameters": {"type": "object", "properties": {
            "level": {"type": "integer", "description": "Target volume, 0 to 100."}},
            "required": ["level"]}}},
    {"type": "function", "function": {
        "name": "open_app",
        "description": "Open a desktop application (vscode, notepad, spotify, calculator, chrome, terminal, explorer).",
        "parameters": {"type": "object", "properties": {
            "app": {"type": "string", "description": "The application the user named, e.g. 'vscode'."}},
            "required": ["app"]}}},
    {"type": "function", "function": {
        "name": "open_website",
        "description": "Open a website in the browser when the user asks to open or go to a site.",
        "parameters": {"type": "object", "properties": {
            "site": {"type": "string", "description": "The site the user named, e.g. 'youtube', 'github.com', or a URL."}},
            "required": ["site"]}}},
]


# ------------------------------------------------------------------ tools
def tool_get_datetime(**_):
    now = datetime.now()
    return {"result": json.dumps({"time": now.strftime("%H:%M"), "date": now.strftime("%A, %B %d, %Y")}),
            "widget": {"kind": "clock", "time": now.strftime("%H:%M"), "date": now.strftime("%A, %d %B")},
            "say": f"It's {now:%H:%M} on {now:%A} the {now.day}{_ordinal(now.day)}, sir."}


def _ordinal(n: int) -> str:
    return "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


# ---------------------------------------------------------------- calculator (safe: AST, no eval)
import ast
import math
import operator as _op

_BIN = {ast.Add: _op.add, ast.Sub: _op.sub, ast.Mult: _op.mul, ast.Div: _op.truediv, ast.Pow: _op.pow,
        ast.Mod: _op.mod, ast.FloorDiv: _op.floordiv}
_FUN = {"sqrt": math.sqrt, "abs": abs, "round": round, "sin": math.sin, "cos": math.cos, "tan": math.tan,
        "log": math.log10, "ln": math.log, "exp": math.exp}
_CONST = {"pi": math.pi, "e": math.e}


def _normalize_math(text: str) -> str:
    t = (text or "").lower().strip().rstrip("?.!=")
    t = re.sub(r"^(what'?s|what is|how much is|calculate|compute|work out|eva,?)\s+", "", t)
    t = re.sub(r"(\d(?:[\d.]*))\s*%\s*of\s*", r"\1/100*", t)                 # 15% of 80
    t = re.sub(r"(\d(?:[\d.]*))\s*percent\s*of\s*", r"\1/100*", t)
    t = re.sub(r"square root of\s*([\d.]+)", r"sqrt(\1)", t)
    for word, sym in (("plus", "+"), ("minus", "-"), ("times", "*"), ("multiplied by", "*"),
                      ("divided by", "/"), ("over", "/"), ("to the power of", "**"), ("squared", "**2")):
        t = t.replace(word, sym)
    t = t.replace("×", "*").replace("x", "*").replace("÷", "/").replace("^", "**")
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)                                       # 1,000 -> 1000
    return t.replace(",", ".")


def safe_eval(expr: str) -> float:
    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            left, right = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(right) > 100:
                raise ValueError("exponent too large")
            return _BIN[type(n.op)](left, right)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            return ev(n.operand) if isinstance(n.op, ast.UAdd) else -ev(n.operand)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUN and len(n.args) <= 2:
            return _FUN[n.func.id](*[ev(a) for a in n.args])
        if isinstance(n, ast.Name) and n.id in _CONST:
            return _CONST[n.id]
        raise ValueError("unsupported expression")
    if len(expr) > 200:
        raise ValueError("expression too long")
    return ev(ast.parse(expr, mode="eval"))


def _fmt(v: float) -> str:
    """Plain digits, no group separators: '1024' is read as a number, '1 024' digit by digit."""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:.6g}" if isinstance(v, float) else str(v)


def tool_calculate(expression: str = "", **_):
    expr = _normalize_math(expression)
    try:
        value = safe_eval(expr)
    except ZeroDivisionError:
        return {"result": json.dumps({"error": "division by zero"}), "say": "That's a division by zero, sir."}
    except Exception as e:
        return {"result": json.dumps({"error": f"I couldn't calculate {expression!r} ({e})"})}
    shown = _fmt(value)
    return {"result": json.dumps({"expression": expr, "value": value}),
            "widget": {"kind": "note", "title": "Calculation", "text": f"{expression.strip()} = {shown}"},
            "say": f"That's {shown}, sir."}


def tool_get_weather(city: str = "", day: str = "", hour: str = "", **_):
    try:
        data = get_weather_report((city or HOME_CITY).strip(), day or None, hour or None)
    except Exception as e:
        logger.error(f"weather failed: {e}")
        data = {"error": str(e)}
    if "error" in data:
        return {"result": json.dumps(data), "say": weather_spoken(data)}
    return {"result": json.dumps(data), "widget": {"kind": "weather", **data}, "say": weather_spoken(data)}


SEARCH_BACKENDS = ("auto", "duckduckgo,brave", "bing,mojeek", "yahoo,startpage")    # ddgs 9.16 engines


def _search(query: str, backend: str = "auto") -> list[dict]:
    with DDGS() as d:
        return [{"title": r.get("title", ""), "snippet": r.get("body", ""), "url": r.get("href", "")}
                for r in d.text(query, max_results=6, backend=backend)]


def _search_any(query: str) -> tuple[list[dict], str]:
    """Nov 27: 'NVIDIA stock current price' came back 'No results found' from the auto engines three times in a
    row. Each engine group is tried in turn before giving up; ddgs raises when every engine in a group fails."""
    last = ""
    for backend in SEARCH_BACKENDS:
        try:
            results = _search(query) if backend == "auto" else _search(query, backend)
            if results:
                return results, backend
        except Exception as e:                       # DDGSException: "No results found." / rate limits
            last = str(e)[:160]
    return [], last


def _claude_search(query: str) -> list[dict]:
    """The last resort when every free engine failed: Claude's own web search (about a cent), if the cloud is
    allowed and the budget has room."""
    try:
        from core.forge_facts import WEB_SEARCH
        from core.claude import get_claude
        from core.understand.brains import cloud_allowed
        c = get_claude()
        if not (c.available() and cloud_allowed() and c.budget.can_spend(0.03)):
            return []
        out = c.message(system="Search the web and answer with up to 5 findings, one per line: title | url | the "
                               "key fact with its number and date if any. No other text.",
                        messages=[{"role": "user", "content": query}], model="claude-haiku-5-5", max_tokens=700,
                        tools=[dict(WEB_SEARCH, max_uses=2)], purpose="web search fallback")
        rows = []
        for line in (out.get("text") or "").splitlines():
            parts = [x.strip() for x in line.split("|")]
            if len(parts) >= 3 and parts[1].startswith("http"):
                rows.append({"title": parts[0][:160], "url": parts[1][:300], "snippet": " | ".join(parts[2:])[:400]})
        return rows[:5]
    except Exception as e:
        logger.debug(f"web search fallback failed: {e}")
        return []


def tool_web_search(query: str = "", **_):
    query = (query or "").strip()
    if not query:
        return {"result": json.dumps({"error": "no search query was given"})}
    if not SEARCH_OK:
        results, why = [], "search package not installed (pip install ddgs)"
    else:
        results, why = _search_any(query)
    via = "web"
    if not results:
        results = _claude_search(query)
        via = "claude web search"
    if not results:
        return {"result": json.dumps({"query": query, "results": [], "error": f"no results ({why or 'empty'})",
                                      "note": "say the search failed; don't guess"})}
    if via != "web":
        logger.info(f"web search: free engines failed; {via} answered")
    return {"result": json.dumps({"query": query, "results": results,
                                  "tip": "snippets can be old: for a live number, web_read the best result"})}


def tool_web_read(url: str = "", find: str = "", **_):
    """Read a public page as text (v1.0): the number behind a search result, an article, a timetable."""
    from core.agent.hands import _html_text, _public_url
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url if url else ""
    if not url or not _public_url(url):
        return {"result": json.dumps({"error": "only public http(s) pages"})}
    try:
        import httpx
        from urllib.parse import urljoin
        r = None
        for _ in range(4):
            r = httpx.get(url, timeout=12.0, follow_redirects=False, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) E.V.A./1.0", "Accept-Language": "en"})
            loc = r.headers.get("location") if 300 <= r.status_code < 400 else None
            if not loc:
                break
            url = urljoin(url, loc)
            if not _public_url(url):
                return {"result": json.dumps({"error": "that page redirects to a private address"})}
        if r is None or r.status_code >= 400:
            return {"result": json.dumps({"error": f"the page answered {getattr(r, 'status_code', '?')}", "url": url})}
        text = _html_text(r.text) if "html" in r.headers.get("content-type", "html") else r.text
        if find:                                       # the lines around what she's looking for, not the whole page
            words = [w for w in re.findall(r"\w+", find.lower()) if len(w) > 2]
            lines = [ln for ln in text.splitlines() if ln.strip()]
            hits = [i for i, ln in enumerate(lines) if any(w in ln.lower() for w in words)]
            if hits:
                keep = sorted({j for i in hits[:12] for j in range(max(0, i - 2), min(len(lines), i + 3))})
                text = "\n".join(lines[j] for j in keep)
        return {"result": json.dumps({"url": url, "text": text[:6000]})}
    except Exception as e:
        return {"result": json.dumps({"error": f"couldn't read it ({type(e).__name__})", "url": url})}


def asked_from() -> str:
    """v1.3: 'phone' when he's talking through the phone app, else 'computer'."""
    try:
        from core import device as _dv
        here = _dv.CURRENT.get()
        return "phone" if here is not None and (getattr(here, "device_caps", None) or ()) else "computer"
    except Exception:
        return "computer"


def _open_spotify(target: str) -> bool:
    """Open the Spotify app on the PC or the phone, so it shows up as a device. False: it couldn't."""
    if target in ("phone", "mobile"):
        from core import device as _dv
        out = _dv._ask("open", "open_uri", {"uri": "spotify:"})
        if not out.get("ok"):
            logger.info(f"SPOTIFY: couldn't open Spotify on the phone ({out.get('error')})")
        return bool(out.get("ok"))
    try:
        return bool(webbrowser.open("spotify:"))
    except Exception:
        return False


def tool_spotify_play(what: str = "", device: str = "", **_):
    what = (what or "").strip()
    from core import spotify as sp
    if sp.connected():
        try:
            client = sp.get_spotify()
            target = device or asked_from()         # v1.3: the device he asked from, unless he names another
            generic = re.fullmatch(r"(?:some |any |a bit of |my )?(?:music|songs?|something|tunes)?", what, re.I)
            kind = "smartphone" if target in ("phone", "mobile") else "computer"
            if re.fullmatch(r"(?:it|this|that|the music|this song|the song|resume|continue)", what, re.I) or generic:
                now = {}
                try:
                    now = client.now_playing()
                except Exception:
                    pass
                if now.get("title") and now.get("device"):
                    if now.get("device_type") == kind or (not device and target == "computer"
                                                            and now.get("device_type") not in ("smartphone",)):
                        if not now.get("is_playing"):
                            client.control("resume")
                        return {"result": json.dumps({"resumed": now["title"], "device": now["device"]}),
                                "say": "Resuming, sir." if not now.get("is_playing") else
                                f"It's already playing on {now['device']}, sir."}
                    dev = client.ensure_device(target, _open_spotify)     # move what he was listening to
                    name = client.move_to(dev)
                    return {"result": json.dumps({"moved_to": name, "song": now["title"]}),
                            "say": f"Playing it on {name}, sir."}
                what = "my music"                            # nothing to resume: his liked songs, where he asked
            dev = client.ensure_device(target, _open_spotify)
            out = client.play_on(what or "my music", dev)
            where = f" on {out['device']}" if device or target == "phone" else ""
            return {"result": json.dumps(out), "widget": {"kind": "nowplaying", "what": out["label"]},
                    "say": f"Playing {out['label']}{where}, sir."}
        except sp.PremiumRequired:
            logger.warning("SPOTIFY: Premium required for control; falling back to opening Spotify")
        except LookupError as e:
            return {"result": json.dumps({"error": str(e)}), "say": f"{str(e)[0].upper()}{str(e)[1:]}, sir."}
        except sp.NeedSpotifyAuth:
            return {"result": json.dumps({"error": "not signed in"}), "say": sp.auth_message()}
        except Exception as e:
            logger.warning(f"SPOTIFY: API play failed ({e}); falling back")
    what = what or "liked songs"
    try:
        webbrowser.open(f"spotify:search:{what.replace(' ', '%20')}")
        if PYAUTOGUI_OK:
            time.sleep(2.0)
            pyautogui.press("playpause")
        return {"result": json.dumps({"status": "playing on Spotify", "requested": what}),
                "widget": {"kind": "nowplaying", "what": what}, "say": f"Playing {what} on Spotify, sir."}
    except Exception as e:
        return {"result": json.dumps({"error": str(e)})}


def tool_media_control(action: str = "playpause", **_):
    keymap = {"playpause": "playpause", "next": "nexttrack", "previous": "prevtrack",
              "volup": "volumeup", "voldown": "volumedown", "mute": "volumemute"}
    from core import spotify as sp
    if sp.connected() and action in ("pause", "play", "playpause", "next", "previous"):
        try:
            sp.get_spotify().control({"playpause": "toggle", "play": "resume"}.get(action, action))
            says = {"playpause": "Done, sir.", "next": "Skipping ahead, sir.", "previous": "Going back a track, sir.",
                    "pause": "Paused, sir.", "play": "Playing, sir."}
            return {"result": json.dumps({"done": action, "via": "spotify"}), "say": says[action]}
        except Exception as e:
            # Nov 24: 'Restriction violated' = it's already in that state. The media key is a toggle: pressing
            # it then STARTED paused music ("kill my music" -> it played)
            if "Restriction violated" in str(e) and action in ("pause", "play"):
                logger.info(f"SPOTIFY: already {'paused' if action == 'pause' else 'playing'}; no media key")
                return {"result": json.dumps({"done": action, "via": "spotify", "already": True}),
                        "say": "It's already paused, sir." if action == "pause" else "It's already playing, sir."}
            if "no active" in str(e).lower() and action == "pause":
                # Nov 25: nothing plays on Spotify; play/pause is one key and would START it
                logger.info("SPOTIFY: nothing playing; no media key")
                return {"result": json.dumps({"done": "pause", "via": "spotify", "already": True}),
                        "say": "Nothing is playing on Spotify, sir."}
            logger.info(f"SPOTIFY: control via API failed ({e}); using media keys")
    if not PYAUTOGUI_OK:
        return {"result": json.dumps({"error": "media keys unavailable (pyautogui not installed)"})}
    try:
        pyautogui.press(keymap.get(action, "playpause"))       # without Spotify, pause and play are the one key
        says = {"playpause": "Done, sir.", "next": "Skipping ahead, sir.", "previous": "Going back a track, sir.",
                "volup": "A little louder, sir.", "voldown": "A little quieter, sir.", "mute": "Mute toggled, sir."}
        return {"result": json.dumps({"done": action}), "say": says.get(action, "Done, sir.")}
    except Exception as e:
        return {"result": json.dumps({"error": str(e)})}


def tool_set_volume(level: int = 50, **_):
    try:
        level = max(0, min(100, int(level)))
    except Exception:
        level = 50
    try:
        from comtypes import CoInitialize, CoUninitialize
        from pycaw.pycaw import AudioUtilities
        CoInitialize()
        try:
            device = AudioUtilities.GetSpeakers()
            try:
                ev = device.EndpointVolume                          # modern pycaw
            except AttributeError:                                  # legacy pycaw
                from ctypes import POINTER, cast
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import IAudioEndpointVolume
                ev = cast(device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None),
                          POINTER(IAudioEndpointVolume))
            ev.SetMasterVolumeLevelScalar(level / 100.0, None)
            if level > 0:
                ev.SetMute(0, None)       # a muted endpoint stays silent at any level
        finally:
            CoUninitialize()
        return {"result": json.dumps({"volume_set": level, "muted": level == 0}),
                "say": "Muted, sir." if level == 0 else f"Volume at {level}, sir."}
    except Exception as e:
        logger.error(f"set_volume failed: {e}")
        return {"result": json.dumps({"error": f"volume control failed: {e}"})}


_APPS = {"notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe", "vscode": "code",
         "vs code": "code", "visual studio code": "code", "spotify": "spotify:", "chrome": "chrome",
         "edge": "msedge", "explorer": "explorer.exe", "file explorer": "explorer.exe", "files": "explorer.exe",
         "terminal": "wt.exe", "powershell": "powershell.exe", "settings": "ms-settings:",
         "obsidian": "obsidian:", "discord": "discord:", "task manager": "taskmgr.exe", "paint": "mspaint.exe"}
_SITES = {"youtube": "https://youtube.com", "gmail": "https://mail.google.com", "google": "https://google.com",
          "github": "https://github.com", "calendar": "https://calendar.google.com", "maps": "https://maps.google.com",
          "google maps": "https://maps.google.com", "drive": "https://drive.google.com", "spotify": "https://open.spotify.com",
          "whatsapp": "https://web.whatsapp.com", "linkedin": "https://linkedin.com", "reddit": "https://reddit.com",
          "netflix": "https://netflix.com", "x": "https://x.com", "twitter": "https://x.com",
          "instagram": "https://instagram.com", "facebook": "https://facebook.com", "claude": "https://claude.ai",
          "outlook": "https://outlook.live.com", "notion": "https://notion.so", "wikipedia": "https://wikipedia.org",
          "amazon": "https://amazon.nl", "bol": "https://bol.com", "brightspace": "https://brightspace.ru.nl"}
_HOST = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
_SHELL_META = re.compile(r"[&|;<>^%$`\"'()]")
_TOOL_NAMES = {"open_app", "open_website", "spotify_play", "media_control", "set_volume", "web_search",
               "get_weather", "get_datetime"}


def resolve_site(site: str) -> tuple[str | None, str]:
    """-> (url, how). Known names, real URLs and real hostnames only; anything else goes
    through DuckDuckGo's first result instead of guessing www.<name>.com."""
    s = (site or "").strip().strip(".").lower()
    s = re.sub(r"^(the |my )", "", s)
    s = re.sub(r"\s+(website|site|page|web ?site)$", "", s).strip()
    if not s or s in _TOOL_NAMES or len(s) > 200:
        return None, "invalid"
    if s in _SITES:
        return _SITES[s], "known"
    if s.startswith(("http://", "https://")):
        host = (urlparse(s).hostname or "")
        return (site.strip(), "url") if _HOST.match(host) else (None, "invalid")
    bare = s.removeprefix("www.")
    if _HOST.match(bare):
        return f"https://{bare}", "domain"
    found = _official_site(site.strip())          # Nov 27: "Trading 212" opened a DuckDuckGo page, not the site
    if found:
        return found, "found"
    return f"https://duckduckgo.com/?q=%5C{quote_plus(site.strip())}", "search"   # "\\" = go to first result


def _official_site(name: str) -> str | None:
    """The site's own address from a quick search: the first result whose host carries the name's letters."""
    if not SEARCH_OK or os.environ.get("EVA_TESTING"):
        return None
    letters = re.sub(r"[^a-z0-9]", "", name.lower())
    try:
        results, _ = _search_any(f"{name} official site")
    except Exception:
        return None
    for r in results[:6]:
        host = (urlparse(r.get("url") or "").hostname or "").removeprefix("www.")
        if letters and letters[:6] in host.replace("-", "").replace(".", ""):
            return f"https://{host}"
    return None


def tool_open_app(app: str = "", **_):
    name = (app or "").strip().lower()
    if not name or name in _TOOL_NAMES or _SHELL_META.search(name):
        return {"result": json.dumps({"error": f"no valid app name was given ({app!r})"})}
    target = _APPS.get(name) or shutil.which(name)
    if target == "code" or name in ("code", "vscode", "vs code", "visual studio code"):
        from core.pc_tools import editor          # Nov 27: [WinError 2] for "code" (it's code.cmd, or not on PATH)
        target = editor()
    elif target and not target.endswith(":") and not os.path.isabs(target):
        target = shutil.which(target) or target   # PATHEXT: finds .cmd/.exe launchers by name
    if not target:
        return {"result": json.dumps({"error": f"I don't know an app called {app}"})}
    try:
        if target.endswith(":") and hasattr(os, "startfile"):
            os.startfile(target)                        # URI protocols like spotify: or ms-settings:
        elif target.endswith(":"):
            webbrowser.open(target)
        else:
            subprocess.Popen([target], shell=False)     # never shell=True with model-provided text
        return {"result": json.dumps({"opened": app}), "say": f"Opening {app}, sir."}
    except Exception as e:
        return {"result": json.dumps({"error": str(e)})}


def tool_open_website(site: str = "", **_):
    url, how = resolve_site(site)
    if not url:
        return {"result": json.dumps({"error": f"that isn't a website I can open ({site!r})"})}
    webbrowser.open(url)
    shown = site.strip() if how == "search" else (urlparse(url).hostname or url).removeprefix("www.")
    say = f"Opening the top result for {shown}, sir." if how == "search" else f"Opening {shown}, sir."
    return {"result": json.dumps({"opened": url, "how": how}), "say": say}


_CUR = {"euro": "EUR", "euros": "EUR", "eur": "EUR", "€": "EUR", "dollar": "USD", "dollars": "USD", "usd": "USD", "$": "USD",
        "pound": "GBP", "pounds": "GBP", "gbp": "GBP", "£": "GBP", "lay": "RON", "lays": "RON", "lei": "RON", "leu": "RON", "ron": "RON",
        "yen": "JPY", "jpy": "JPY", "franc": "CHF", "francs": "CHF", "chf": "CHF", "zloty": "PLN", "pln": "PLN"}
_COINS = {"bitcoin": "bitcoin", "btc": "bitcoin", "ethereum": "ethereum", "eth": "ethereum", "solana": "solana",
          "sol": "solana", "dogecoin": "dogecoin", "doge": "dogecoin", "cardano": "cardano", "ada": "cardano",
          "xrp": "ripple", "ripple": "ripple"}


def _code(c: str, default: str = "EUR") -> str:
    c = (c or "").strip().lower()
    return _CUR.get(c, c.upper() if re.fullmatch(r"[a-z]{3}", c) else default)


def _money(v: float) -> str:
    return f"{v:,.0f}" if v >= 1000 else f"{v:,.2f}"


def tool_convert_currency(amount: float = 0, from_currency: str = "USD", to_currency: str = "EUR", **_):
    import httpx
    src, dst = _code(from_currency, "USD"), _code(to_currency, "EUR")
    try:
        amount = float(str(amount).replace(",", ""))
        r = httpx.get("https://api.frankfurter.app/latest", params={"amount": amount, "from": src, "to": dst}, timeout=10)
        value = r.json()["rates"][dst]
    except Exception as e:
        return {"result": json.dumps({"error": f"no exchange rate ({e})"}), "say": "I couldn't get today's exchange rate, sir."}
    return {"result": json.dumps({"amount": amount, "from": src, "to": dst, "value": value, "source": "ECB via Frankfurter"}),
            "say": f"{_money(amount)} {src} is about {_money(value)} {dst} at today's rate, sir."}


def tool_crypto_price(coin: str = "bitcoin", currency: str = "EUR", **_):
    import httpx
    cid = _COINS.get((coin or "").strip().lower(), (coin or "bitcoin").strip().lower())
    cur = _code(currency, "EUR").lower()
    try:
        r = httpx.get("https://api.coingecko.com/api/v3/simple/price", params={"ids": cid, "vs_currencies": cur}, timeout=10)
        value = r.json()[cid][cur]
    except Exception as e:
        return {"result": json.dumps({"error": f"no price for {coin} ({e})"}), "say": f"I couldn't get a price for {coin}, sir."}
    names = {"EUR": "euros", "USD": "dollars", "GBP": "pounds", "RON": "lei"}
    return {"result": json.dumps({"coin": cid, "currency": cur.upper(), "price": value, "source": "CoinGecko"}),
            "say": f"{cid.capitalize()} is at {_money(value)} {names.get(cur.upper(), cur.upper())} right now, sir."}


def tool_send_to_phone(text: str = "", **_):
    from core.telegram_bridge import active, send_from_thread
    if not active():
        return {"result": json.dumps({"error": "Telegram not paired"}),
                "say": "Telegram isn't connected yet, sir. See the Telegram section in docs/CAPABILITIES.md."}
    text = (text or "").strip()
    if not text:
        return {"result": json.dumps({"error": "no text"}), "say": "What should the message say, sir?"}
    ok = send_from_thread(text)
    return ({"result": json.dumps({"sent": text}), "say": "Sent to your phone, sir."} if ok else
            {"result": json.dumps({"error": "send failed"}), "say": "Telegram didn't take the message, sir."})


FEATURE_WORDS = {"mind": r"\b(?:the |your )mind\b",
                 "forge": r"\b(forge|skill[- ]?build\w*|build(?:ing)? skills?|coding)\b",
                 "thinking": r"\b(think\w*|reasoning|deep thought)\b",
                 "planning": r"\b(plan\w*|multi-?step)\b",
                 "conversation": r"\b(conversation\w*|chat\w*|talking)\b",
                 "understanding": r"\b(understand\w*|decisions?|deciding|intent)\b"}
FEATURE_NAMES = {"forge": "FORGE", "thinking": "deep thinking", "planning": "planning", "conversation": "conversation",
                 "understanding": "understanding what you mean", "mind": "the mind (thinking things through)"}


def feature_from_words(text: str) -> str:
    for f, rx in FEATURE_WORDS.items():
        if re.search(rx, text or "", re.I):
            return f
    return ""


def tool_set_brain_mode(mode: str = "local", feature: str = "", **_):
    from core.brain import FEATURES, get_brain
    b = get_brain()
    if feature in FEATURES:
        mode = mode if mode in ("cloud", "local", "auto") else "local"
        b.set_feature(feature, mode)
        where = {"cloud": "Claude", "local": "local models only", "auto": "Claude when available, otherwise local"}[mode]
        note = " Note: Claude isn't available right now." if mode == "cloud" and not b.cloud_ready() else ""
        return {"result": json.dumps({"feature": feature, "mode": mode}),
                "say": f"Done, sir. {FEATURE_NAMES[feature][0].upper() + FEATURE_NAMES[feature][1:]} now uses {where}.{note}"}
    m = b.set_mode(mode)
    try:                                          # v1.0: the one brain follows "local only" / "use Claude"
        from core import one as _one
        if _one.enabled():
            _one.set_backend(m)
    except Exception:
        pass
    where = {"cloud": "Claude, in the cloud", "local": "local models only, nothing leaves this machine",
             "auto": "Claude when a key and budget are available, otherwise local"}[m]
    note = ""
    if m == "cloud" and not b.cloud_ready():
        note = " Note: Claude isn't available right now, so those jobs will fail until it is."
    return {"result": json.dumps({"mode": m}), "say": f"Done, sir. Heavy thinking now uses {where}.{note}"}


def tool_set_conversation_mode(on: bool = True, **_):
    from core import conversation
    conversation.set_enabled(bool(on))
    say = ("Conversation mode is on, sir. When you just want to talk, I'll answer like a conversation."
           if on else "Conversation mode is off, sir. I'll keep every answer short and to the point.")
    return {"result": json.dumps({"conversation": bool(on)}), "say": say}


def tool_budget_status(**_):
    from core.budget import get_budget
    s = get_budget().today_summary()
    return {"result": json.dumps(s),
            "say": (f"Today I've spent {s['spent']:.2f} of your {s['limit']:.2f} euro daily cloud budget, and "
                    f"{s['month_spent']:.2f} of {s['month_limit']:.0f} euros this month, sir. Local work is free.")}


REGISTRY = {
    "get_datetime": tool_get_datetime,
    "get_weather": tool_get_weather,
    "calculate": tool_calculate,
    "budget_status": tool_budget_status,
    "set_brain_mode": tool_set_brain_mode,
    "set_conversation_mode": tool_set_conversation_mode,
    "send_to_phone": tool_send_to_phone,
    "convert_currency": tool_convert_currency,
    "crypto_price": tool_crypto_price,
    "web_search": tool_web_search,
    "web_read": tool_web_read,
    "spotify_play": tool_spotify_play,
    "media_control": tool_media_control,
    "set_volume": tool_set_volume,
    "open_app": tool_open_app,
    "open_website": tool_open_website,
}


def snip(result: str | None, n: int = 220) -> str:
    """Short, single-line view of a tool result for the terminal log."""
    r = " ".join((result or "").split())
    return r if len(r) <= n else r[:n] + "..."


def execute_tool(name: str, args: dict, retries: int = 1) -> dict:
    """Run a built-in tool. Retries once on an exception, then fails honestly."""
    fn = REGISTRY.get(name)
    if fn is None:
        return {"result": json.dumps({"missing_skill": name}), "missing": True}
    last_err = None
    for attempt in range(retries + 1):
        try:
            out = fn(**(args or {}))
            if '"error"' in (out.get("result") or ""):
                logger.warning(f"TOOL {name}({args}) returned an error: {out.get('result')}")
            else:
                logger.info(f"TOOL {name}({args}) ok -> {snip(out.get('result'))}")
            return out
        except Exception as e:
            last_err = e
            logger.warning(f"TOOL {name} attempt {attempt + 1} failed: {e}")
    return {"result": json.dumps({"error": str(last_err)}), "failed": True}


def ack_for(name: str) -> str | None:
    return ACK_PHRASES.get(name, ACK_PHRASES["_default"])


# ------------------------------------------------------------ v0.3: phone alarms/timers (9c), actions later (10b)
def tool_later_list(**_):
    from datetime import datetime as _dt
    from core.later import get_later
    items = get_later().pending()
    if not items:
        return {"result": json.dumps({"planned": []}), "say": "Nothing is planned for later, sir."}
    parts = [f"at {_dt.fromtimestamp(i['due']):%H:%M}, {i['text']}" for i in items[:5]]
    return {"result": json.dumps({"planned": [i["text"] for i in items]}),
            "say": "Planned, sir: " + "; ".join(parts) + "."}


def tool_later_cancel(what: str = "", **_):
    from core.later import get_later
    item = get_later().cancel(what)
    if not item:
        return {"result": json.dumps({"error": "nothing matched"}), "say": "I have nothing like that planned, sir."}
    return {"result": json.dumps({"cancelled": item["text"]}), "say": f"Cancelled: {item['text']}, sir."}


from core import device as _device  # noqa: E402

TOOL_SCHEMAS += _device.SCHEMAS + [
    {"type": "function", "function": {"name": "later_list", "description": "What E.V.A. has planned to do later.",
     "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "later_cancel", "description": "Cancel something planned for later.",
     "parameters": {"type": "object", "properties": {"what": {"type": "string"}}}}},
]
REGISTRY.update(_device.FUNCTIONS)
REGISTRY.update({"later_list": tool_later_list, "later_cancel": tool_later_cancel})
GUARDS.update(_device.GUARDS)
GUARDS.update({"later_list": r"\b(later|planned|scheduled)\b",
               "later_cancel": r"\b(cancel|don'?t|never mind)\b.*\b(later|planned|scheduled)\b|\bcancel\b"})
ACTION_TOOLS |= {"phone_alarm", "phone_timer", "later_cancel", "phone_stay_dark", "phone_ask_unlock", "phone_volume",
                 "phone_ring"}
EXACT_TOOLS |= {"phone_alarm", "phone_timer", "later_list", "later_cancel", "phone_stay_dark", "phone_ask_unlock",
                "phone_volume", "phone_ring"}
ARG_FILLERS["phone_volume"] = _fill_level


# ---------------------------------------------------------------- keep listening (v0.3.1, Nov 22)
# "Eva, let's talk": after every answer she keeps listening for 30 s (instead of 12), even with music playing,
# until "that's all". Off by itself after 10 minutes without a turn.
TALK = {"on": False, "ts": 0.0}
TALK_WINDOW_MS = 30000


def talk_mode() -> bool:
    import time as _t
    if TALK["on"] and _t.time() - TALK["ts"] > 600:
        TALK["on"] = False
    return TALK["on"]


def touch_talk() -> None:
    import time as _t
    if TALK["on"]:
        TALK["ts"] = _t.time()


def tool_keep_listening(on: bool = True, **_):
    import time as _t
    TALK.update(on=bool(on), ts=_t.time())
    say = ("I'm listening, sir. Just talk; say 'that's all' when you're done." if on else "Alright, sir.")
    return {"result": json.dumps({"listening": bool(on)}), "say": say}


TOOL_SCHEMAS += [{"type": "function", "function": {
    "name": "keep_listening",
    "description": "Keep listening after every answer without the wake word ('let's talk', 'keep listening'), or "
                   "stop ('that's all', 'stop listening', 'we're done').",
    "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}}}]
REGISTRY["keep_listening"] = tool_keep_listening
GUARDS["keep_listening"] = r"\b(talk|listening|listen|chat|that'?s all|that'?s it|done|bye|goodbye)\b"
ACTION_TOOLS |= {"keep_listening"}
EXACT_TOOLS |= {"keep_listening"}


# ---------------------------------------------------------------- messages (v0.3.2, milestone 9c)
# WhatsApp and Instagram through your phone's notifications. Reading is private (waits for an unlock when the
# phone is locked); a reply is shown and read to you word for word, in Romanian for Mom, and sent only on yes.
from core import messages as _messages  # noqa: E402

TOOL_SCHEMAS += _messages.SCHEMAS
REGISTRY.update(_messages.FUNCTIONS)
GUARDS.update(_messages.GUARDS)
ARG_FILLERS["message_reply"] = _messages.fill_reply
ACTION_TOOLS |= {"message_reply"}
EXACT_TOOLS |= {"messages_check", "message_reply"}
CONFIRM_TOOLS = dict(_messages.CONFIRM)
ASK_TOOLS = dict(_messages.ASKS)            # "What should I tell Mom, sir?"

# ---------------------------------------------------------------- places (Nov 23)
from core import places as _places  # noqa: E402

TOOL_SCHEMAS += _places.SCHEMAS
REGISTRY.update(_places.FUNCTIONS)
GUARDS.update(_places.GUARDS)
ACTION_TOOLS |= _places.ACTIONS
EXACT_TOOLS |= _places.EXACT

# ---------------------------------------------------------------- screen brightness (v1.3.3, Nov 29)
from core import brightness as _brightness  # noqa: E402

TOOL_SCHEMAS += _brightness.SCHEMAS
REGISTRY.update(_brightness.FUNCTIONS)
GUARDS.update(_brightness.GUARDS)
ACTION_TOOLS |= _brightness.ACTIONS
EXACT_TOOLS |= _brightness.EXACT

# ---------------------------------------------------------------- meetings (Nov 23)
from core import meetings as _meetings  # noqa: E402

TOOL_SCHEMAS += _meetings.SCHEMAS
REGISTRY.update(_meetings.FUNCTIONS)
GUARDS.update(_meetings.GUARDS)
ACTION_TOOLS |= _meetings.ACTIONS
EXACT_TOOLS |= _meetings.EXACT
CONFIRM_TOOLS.update(_meetings.CONFIRM)          # Nov 23: to-dos go into reminders/calendar only after your yes
PRECHECK_TOOLS = dict(_meetings.PRECHECK)        # before "shall I go ahead?": nothing to do means no question
SLOW_FILLERS = {"message_reply"}

# ---------------------------------------------------------------- test mode (Nov 23 afternoon)
from core import testmode as _testmode  # noqa: E402

TOOL_SCHEMAS += _testmode.SCHEMAS
REGISTRY.update(_testmode.FUNCTIONS)
GUARDS.update(_testmode.GUARDS)
ACTION_TOOLS |= _testmode.ACTIONS
EXACT_TOOLS |= _testmode.EXACT

# ---------------------------------------------------------------- commute: NS trains and when to leave (Nov 23)
from core import commute as _commute  # noqa: E402

TOOL_SCHEMAS += _commute.SCHEMAS
REGISTRY.update(_commute.FUNCTIONS)
GUARDS.update(_commute.GUARDS)
EXACT_TOOLS |= _commute.EXACT
ARG_FILLERS.update(_commute.FILLERS)

# ---------------------------------------------------------------- focus mode during calendar events (Nov 23)
from core import focus as _focus  # noqa: E402

TOOL_SCHEMAS += _focus.SCHEMAS
REGISTRY.update(_focus.FUNCTIONS)
GUARDS.update(_focus.GUARDS)
ACTION_TOOLS |= _focus.ACTIONS
EXACT_TOOLS |= _focus.EXACT

# ---------------------------------------------------------------- v0.4: tasks (the agent lane) and permissions
from core.agent import tools as _agent_tools  # noqa: E402

TOOL_SCHEMAS += _agent_tools.SCHEMAS
REGISTRY.update(_agent_tools.FUNCTIONS)
GUARDS.update(_agent_tools.GUARDS)
ACTION_TOOLS |= _agent_tools.ACTIONS
EXACT_TOOLS |= _agent_tools.EXACT
CONFIRM_TOOLS.update(_agent_tools.CONFIRM)        # starting a task costs money; a standing yes changes the rules

# ---------------------------------------------------------------- v0.5: her hands on the PC (what's installed, open, install)
from core import pc_tools as _pc_tools  # noqa: E402

TOOL_SCHEMAS += _pc_tools.SCHEMAS
REGISTRY.update(_pc_tools.FUNCTIONS)
GUARDS.update(_pc_tools.GUARDS)
ACTION_TOOLS |= _pc_tools.ACTIONS
CONFIRM_TOOLS.update(_pc_tools.CONFIRM)           # installing changes the PC: always a yes first

# ---------------------------------------------------------------- v0.5: the mind (understanding can hand a sentence over)
from core import mind as _mind  # noqa: E402

TOOL_SCHEMAS.append(_mind.WORK_IT_OUT)
REGISTRY["work_it_out"] = lambda **_: {"result": json.dumps({"note": "the mind answers this"})}

# ---------------------------------------------------------------- v0.6: showing instead of guessing
from core import show as _show  # noqa: E402

TOOL_SCHEMAS += _show.SCHEMAS
REGISTRY.update(_show.FUNCTIONS)
GUARDS.update(_show.GUARDS)
ACK_PHRASES.update(_show.ACKS)

# ---------------------------------------------------------------- v0.6: projects
from core import projects as _projects  # noqa: E402

TOOL_SCHEMAS += _projects.SCHEMAS
REGISTRY.update(_projects.FUNCTIONS)
GUARDS.update(_projects.GUARDS)
ACTION_TOOLS |= _projects.ACTIONS
CONFIRM_TOOLS.update(_projects.CONFIRM)           # deleting a project always asks

# ---------------------------------------------------------------- v0.6: places near you, with opening hours
from core import nearby as _nearby  # noqa: E402

TOOL_SCHEMAS += _nearby.SCHEMAS
REGISTRY.update(_nearby.FUNCTIONS)
GUARDS.update(_nearby.GUARDS)
ACK_PHRASES.update(_nearby.ACKS)

# ---------------------------------------------------------------- v0.7: using your computer, Windows settings pages
from core import computer as _computer  # noqa: E402

TOOL_SCHEMAS += _computer.SCHEMAS
REGISTRY.update(_computer.FUNCTIONS)
GUARDS.update(_computer.GUARDS)
ACTION_TOOLS |= _computer.ACTIONS
CONFIRM_TOOLS.update(_computer.CONFIRM)          # using the mouse and keyboard asks first...
CONFIRM_UNLESS = dict(_computer.CONFIRM_UNLESS)   # ...unless the settings say 'Act without asking' (v0.8)

# ---------------------------------------------------------------- v0.7: chats (one memory across them)
from core import chats as _chats  # noqa: E402

TOOL_SCHEMAS += _chats.SCHEMAS
REGISTRY.update(_chats.FUNCTIONS)
GUARDS.update(_chats.GUARDS)

# ---------------------------------------------------------------- v0.9: her self-review
from core import review as _review  # noqa: E402

TOOL_SCHEMAS += _review.SCHEMAS
REGISTRY.update(_review.FUNCTIONS)
GUARDS.update(_review.GUARDS)

# ---------------------------------------------------------------- v1.0: the one brain's own tools
from core.one import tools as _one_tools  # noqa: E402

from core.one import files as _one_files  # noqa: E402

from core.one import notes as _one_notes  # noqa: E402
from core.one.made import tool_skill_archive as _archive_skill  # noqa: E402

TOOL_SCHEMAS += _one_tools.SCHEMAS + _one_files.SCHEMAS + _one_notes.SCHEMAS
REGISTRY.update(_one_tools.FUNCTIONS)
REGISTRY.update(_one_files.FUNCTIONS)
REGISTRY.update(_one_notes.FUNCTIONS)             # v2.0: her notes about him (note_forget: for undo only)
REGISTRY["archive_my_skill"] = _archive_skill     # v2.0: for undo only; a replaced tool is archived, never deleted
ACTION_TOOLS |= _one_tools.ACTIONS | _one_files.ACTIONS | _one_notes.ACTIONS | {"archive_my_skill"}
ACK_PHRASES.update({"web_read": "Reading the page, sir."})
CONFIRM_TOOLS.update({"run_my_script": _one_files.describe_run,          # classic routing: always a yes first
                      "adopt_skill": lambda a: f"make {a.get('name') or 'the script'} one of my skills"})

# ---------------------------------------------------------------- v1.2: her own code and console
from core import console as _console  # noqa: E402
from core.one import selfcode as _selfcode  # noqa: E402

TOOL_SCHEMAS += _selfcode.SCHEMAS + _console.SCHEMAS
REGISTRY.update(_selfcode.FUNCTIONS)
REGISTRY.update(_console.FUNCTIONS)
ACTION_TOOLS |= _selfcode.ACTIONS
CONFIRM_TOOLS.update({"code_apply": _selfcode.describe_apply})

# ---------------------------------------------------------------- v1.3: restarting herself; acks for slow work
from core.one import restart as _restart  # noqa: E402

TOOL_SCHEMAS += _restart.SCHEMAS
REGISTRY.update(_restart.FUNCTIONS)
ACTION_TOOLS |= _restart.ACTIONS
ACK_PHRASES.update({"task_start": "Setting that up, sir.", "code_test": "Running my tests, sir.",
                    "run_my_script": "Running it now, sir.", "install_package": "Installing it, sir.",
                    "code_find": "Looking in my code, sir.", "my_console": "Checking my console, sir."})

# ---------------------------------------------------------------- v1.1: his biography
from core import memoir as _memoir  # noqa: E402

TOOL_SCHEMAS += _memoir.SCHEMAS
REGISTRY.update(_memoir.FUNCTIONS)
ACTION_TOOLS |= _memoir.ACTIONS
