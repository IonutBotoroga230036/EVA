"""Her notes about him (v2.0, Nov 29): what she learned once and keeps, in her own words.

    note_write("calendar style", "He names blocks 'Brush Teeth', 'Shower'... a shower takes 15 minutes...")
    note_read("calendar style")

A fact ("his shop is the Albert Heijn on Ginnekenweg") is one line in her memory. A note is longer knowledge she
works out and reuses: how he structures a day, how he names things, how long things take him. Nov 29 she read his
past week five times in one morning because nothing kept what she had understood.

Files: data/notes/<topic>.md. The topics are listed in her situation every turn; she reads one when it matters.
Every write can be undone (the previous text comes back).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

DIR = Path("data/notes")
MAX_CHARS = 8000


def _slug(topic: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (topic or "").strip().lower()).strip("-")
    return s[:60]


def _path(topic: str) -> Path:
    return DIR / f"{_slug(topic)}.md"


def topics() -> list[str]:
    if not DIR.exists():
        return []
    return [p.stem.replace("-", " ") for p in sorted(DIR.glob("*.md"), key=lambda p: -p.stat().st_mtime)]


def read(topic: str) -> str:
    p = _path(topic)
    return p.read_text(encoding="utf-8") if _slug(topic) and p.exists() else ""


def tool_note_write(topic: str = "", text: str = "", add: bool = False, **_):
    slug = _slug(topic)
    if not slug or not (text or "").strip():
        return {"result": json.dumps({"error": "a topic and the text to keep"})}
    before = read(topic)
    new = (before.rstrip() + "\n\n" + text.strip()) if add and before else text.strip()
    DIR.mkdir(parents=True, exist_ok=True)
    _path(topic).write_text(new[:MAX_CHARS], encoding="utf-8")
    undo = ({"tool": "note_write", "args": {"topic": topic, "text": before}, "what": f"put the note '{topic}' back"}
            if before else {"tool": "note_forget", "args": {"topic": topic}, "what": f"remove the note '{topic}'"})
    return {"result": json.dumps({"topic": slug.replace("-", " "), "chars": len(new), "updated": time.time()}),
            "changes": [{"what": f"note: {slug.replace('-', ' ')}", "before": "(none)" if not before else
                         f"{len(before)} characters", "after": f"{len(new[:MAX_CHARS])} characters"}],
            "undo": undo}


def tool_note_read(topic: str = "", **_):
    text = read(topic)
    if not text:
        return {"result": json.dumps({"error": f"no note called '{topic}'", "notes": topics()})}
    return {"result": json.dumps({"topic": topic, "text": text}, ensure_ascii=False)}


def tool_note_forget(topic: str = "", **_):
    p = _path(topic)
    if not _slug(topic) or not p.exists():
        return {"result": json.dumps({"error": "no such note"})}
    before = p.read_text(encoding="utf-8")
    p.unlink()
    return {"result": json.dumps({"forgot": topic}),
            "undo": {"tool": "note_write", "args": {"topic": topic, "text": before}, "what": f"bring back '{topic}'"}}


SCHEMAS = [
    {"type": "function", "function": {
        "name": "note_write",
        "description": "Keep something you worked out about him for next time, under a topic: how he structures his "
                       "days and names his calendar blocks, how long things take him, how he likes things done. "
                       "Write it once, update it when you learn more (add=true appends). Not for one-line facts "
                       "(remember_fact).",
        "parameters": {"type": "object", "properties": {
            "topic": {"type": "string", "description": "a few words, e.g. 'calendar style'"},
            "text": {"type": "string"}, "add": {"type": "boolean"}}, "required": ["topic", "text"]}}},
    {"type": "function", "function": {
        "name": "note_read",
        "description": "Read one of your notes about him (the topics are in your situation).",
        "parameters": {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]}}},
]
FUNCTIONS = {"note_write": tool_note_write, "note_read": tool_note_read, "note_forget": tool_note_forget}
ACTIONS = {"note_write", "note_forget"}
