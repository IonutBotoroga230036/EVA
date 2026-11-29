"""Places (Nov 23): reminders and actions when you arrive or leave, "where did I park", and a history only if
you ask for one.

The phone (menu > Location: on, with Hands-free on) reports where it is every few minutes or after ~75 m. Here:
- your places: "remember this place as home", "this is the gym", "remember where I parked" (the place "car");
- rules: "remind me to buy milk when I leave work", "when I get home turn on the lights" (an action, decided now
  and done then, like 'in 10 minutes'), one-off unless you say "every time";
- visits: when you arrived at and left your named places (small, useful: "when did I get home?");
- the full trail only with "track my location" (off by default, kept 30 days, never leaves this PC).

Geofences have a margin so a jumpy fix doesn't make you "leave" home: you arrive inside the radius and leave
beyond radius + max(60 m, the fix's accuracy). Fixes worse than 250 m never trigger anything.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from loguru import logger

PATH = Path("data/places.json")
HISTORY = Path("data/location_history.jsonl")
KEEP_DAYS = 30
FRESH_S = 15 * 60
DEFAULT_RADIUS = {"home": 120, "work": 150, "car": 40}
_ALIASES = {"my car": "car", "the car": "car", "parking": "car", "where i parked": "car", "the gym": "gym",
            "uni": "university", "my house": "home", "the office": "work", "office": "work", "my work": "work",
            "house": "home", "the house": "home", "my home": "home", "my place": "home",     # v1.2: he saved "house"
            "my shop": "shop", "the shop": "shop", "my supermarket": "shop", "the supermarket": "shop",
            "my university": "university", "radboud": "university", "campus": "university"}


def meters(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(min(1.0, h)))


def place_name(text: str) -> str:
    t = re.sub(r"[^\w\s'-]", "", (text or "").lower()).strip()
    t = _ALIASES.get(t, t)
    t = re.sub(r"^(?:the|my|our)\s+", "", t)
    return _ALIASES.get(t, t)


def distance_words(m: float) -> str:
    if m < 1000:
        return f"{int(round(m / 10.0) * 10)} meters"
    km = m / 1000
    return f"{km:.1f} km" if km < 10 else f"{km:.0f} km"


# "when I get home", "when I leave work", "once I'm at the gym", "next time I'm at the supermarket"
_END = r"(?=[,.!?]|\s+(?:remind|turn|switch|play|stop|tell|send|text|set|start|pause|and|please|then)\b|$)"
_TRIGGER = re.compile(
    r"\b(?:when(?:ever)?|once|as soon as|the (?:next|moment) (?:time )?|next time|every time)\s+i(?:'m| am)?\s*"
    r"(?:(?P<home>(?:get|arrive|come|am|'m)?\s*(?:back\s+)?home)" + _END + r"|"
    r"(?P<verb>get (?:to |back (?:to )?)|arrive (?:at |in )|come (?:back )?to |reach|am at|'m at|at |leave|left|"
    r"go out of|exit|head out of|walk out of)\s*(?P<place>[\w' -]{2,40}?)" + _END + ")", re.I)


def split_trigger(text: str) -> tuple[str, Optional[str], Optional[str], bool]:
    """'remind me to buy milk when I leave work' -> ('remind me to buy milk', 'work', 'leave', once)."""
    m = _TRIGGER.search(text or "")
    if not m:
        return text, None, None, True
    verb = (m.group("verb") or "").lower()
    event = "leave" if re.match(r"leave|left|go out|exit|head out|walk out", verb) else "arrive"
    place = "home" if m.group("home") else place_name(m.group("place"))
    every = bool(re.search(r"\b(?:every time|whenever)\b", text, re.I))
    clean = (text[:m.start()] + " " + text[m.end():]).strip(" ,.?!")
    clean = re.sub(r"\s{2,}", " ", re.sub(r"^\s*(?:and|then)\s+", "", clean))
    return clean, place or None, event, not every


class Places:
    def __init__(self, path: Optional[Path] = None, history: Optional[Path] = None,
                 now: Callable[[], float] = time.time):
        self.path, self.history, self.now = Path(path or PATH), Path(history or HISTORY), now
        self._lock = threading.Lock()
        self.data = self._load()
        self.last: Optional[dict] = None            # the latest fix: memory only

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        d = {"places": {}, "rules": [], "visits": [], "inside": {}, "tracking": False, **d}
        if "house" in d["places"] and "home" not in d["places"]:      # v1.2: "house" is home
            d["places"]["home"] = d["places"].pop("house")
            if "house" in d["inside"]:
                d["inside"]["home"] = d["inside"].pop("house")
            for r in d["rules"]:
                if r.get("place") == "house":
                    r["place"] = "home"
        return d

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")

    # ------------------------------------------------------------ the phone reports
    def update(self, lat: float, lon: float, acc: float = 50.0, ts: Optional[float] = None) -> list[dict]:
        """A new fix. The rules that fired, each {"rule", "place", "event"}."""
        ts = float(ts or self.now())
        fired: list[dict] = []
        with self._lock:
            first = self.last is None and not self.data["inside"]
            self.last = {"lat": lat, "lon": lon, "acc": acc, "ts": ts}
            if self.data.get("tracking"):
                self._append_history(self.last)
            if acc > 250:
                return []
            for name, p in self.data["places"].items():
                d = meters((lat, lon), (p["lat"], p["lon"]))
                was = name in self.data["inside"]
                if not was and d <= p["radius"]:
                    self.data["inside"][name] = ts
                    if not first:
                        fired += self._event(name, "arrive", ts)
                elif was and d > p["radius"] + max(60.0, acc):
                    since = self.data["inside"].pop(name)
                    self.data["visits"] = (self.data["visits"] + [{"place": name, "from": since, "to": ts}])[-500:]
                    fired += self._event(name, "leave", ts)
            self._save()
        return fired

    def _event(self, place: str, event: str, ts: float) -> list[dict]:
        out, keep = [], []
        for r in self.data["rules"]:
            if r["place"] == place and r["event"] == event:
                out.append({"rule": dict(r), "place": place, "event": event})
                if not r.get("once", True):
                    keep.append(r)
            else:
                keep.append(r)
        self.data["rules"] = keep
        if out:
            logger.info(f"PLACES: {event} {place}: {len(out)} rule(s)")
        return out

    def watch_list(self) -> list[dict]:
        """v2.0.2: the places that have something to do when he arrives or leaves, for the phone to watch itself
        (Android's own proximity alerts), so an arrival doesn't wait for the next 3-minute location update."""
        with_rules = {r["place"] for r in self.data["rules"]}
        return [{"name": n, "lat": p["lat"], "lon": p["lon"], "radius": float(p.get("radius") or 0)}
                for n, p in self.data["places"].items() if n in with_rules and p.get("radius")]

    def crossed(self, name: str, entering: bool, ts: Optional[float] = None) -> list[dict]:
        """The phone says it crossed a watched place's edge. -> the rules that fired (each at most once per visit)."""
        ts = ts or self.now()
        name = place_name(name)
        with self._lock:
            if name not in self.data["places"]:
                return []
            was = name in self.data["inside"]
            fired: list[dict] = []
            if entering and not was:
                self.data["inside"][name] = ts
                fired = self._event(name, "arrive", ts)
            elif not entering and was:
                self.data["inside"].pop(name)
                fired = self._event(name, "leave", ts)
            self._save()
        return fired

    def _append_history(self, fix: dict) -> None:
        self.history.parent.mkdir(parents=True, exist_ok=True)
        with self.history.open("a", encoding="utf-8") as f:
            f.write(json.dumps({k: round(v, 6) if isinstance(v, float) else v for k, v in fix.items()}) + "\n")

    def prune_history(self) -> None:
        if not self.history.exists():
            return
        cut = self.now() - KEEP_DAYS * 86400
        lines = [ln for ln in self.history.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and json.loads(ln).get("ts", 0) >= cut]
        self.history.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")

    # ------------------------------------------------------------ what you ask
    def fresh(self) -> Optional[dict]:
        return self.last if self.last and self.now() - self.last["ts"] <= FRESH_S else None

    def remember(self, name: str, radius: Optional[float] = None) -> Optional[dict]:
        fix = self.fresh()
        if not fix:
            return None
        name = place_name(name)
        r = float(radius or DEFAULT_RADIUS.get(name, 100))
        with self._lock:
            self.data["places"][name] = {"lat": fix["lat"], "lon": fix["lon"], "radius": r, "saved": fix["ts"]}
            self.data["inside"][name] = fix["ts"]          # you're there now: no "arrived" for it
            self._save()
        return self.data["places"][name]

    def remember_at(self, name: str, lat: float, lon: float, radius: Optional[float] = None, label: str = "",
                    address: str = "") -> dict:
        """v1.2: a place he isn't at: "remember the nearest Albert Heijn as my shop"."""
        name = place_name(name)
        r = float(radius or DEFAULT_RADIUS.get(name, 80))
        with self._lock:
            self.data["places"][name] = {"lat": float(lat), "lon": float(lon), "radius": r, "saved": self.now(),
                                         **({"label": label} if label else {}), **({"address": address} if address else {})}
            self._save()
        return self.data["places"][name]

    def summary(self) -> str:
        """For her situation: his places and what happens there."""
        if not self.data["places"]:
            return ""
        w = self.where() if self.last else {"at": None}
        names = []
        for n, p in self.data["places"].items():
            extra = f" = {p['label']}" + (f", {p['address']}" if p.get("address") else "") if p.get("label") else ""
            names.append(n + extra + (" (he's there now)" if w.get("at") == n else ""))
        rules = [f"{r['event']} {r['place']}: " + (r.get("text") or "") + (f" [{r['tool']}]" if r.get("tool") else "")
                 for r in self.data["rules"]]
        f = self.facts() if self.last else {}
        now = (f" His phone's last fix: {f['distance_m']} m from {f['nearest']}, accurate to about {f['accuracy_m']} m, "
               f"{f['fix_minutes_old']} min old." if f.get("nearest") else "")
        return "His places: " + "; ".join(names) + (". When he gets there: " + "; ".join(rules) if rules else "") + now

    def forget(self, name: str) -> bool:
        name = place_name(name)
        with self._lock:
            gone = self.data["places"].pop(name, None)
            self.data["inside"].pop(name, None)
            self.data["rules"] = [r for r in self.data["rules"] if r["place"] != name]
            self._save()
        return gone is not None

    def add_rule(self, place: str, event: str, text: str, tool: str = "", args: Optional[dict] = None,
                 once: bool = True) -> dict:
        rule = {"id": uuid.uuid4().hex[:8], "place": place_name(place), "event": event, "text": text.strip(),
                "tool": tool, "args": args or {}, "once": once, "created": self.now()}
        with self._lock:
            self.data["rules"].append(rule)
            self._save()
        return rule

    def rules(self) -> list[dict]:
        return list(self.data["rules"])

    def where(self) -> dict:
        """{"at": place or None, "near": (place, meters) or None, "fix": fix or None}. "at" = inside a place's own
        radius. How to read a vague fix is hers to judge (v2.0): the facts go to her, no rule decides it here."""
        fix = self.fresh()
        if not fix:
            return {"at": None, "near": None, "fix": None}
        best = None
        for name, p in self.data["places"].items():
            d = meters((fix["lat"], fix["lon"]), (p["lat"], p["lon"]))
            if d <= p["radius"]:
                return {"at": name, "near": (name, d), "fix": fix}
            if name != "car" and (best is None or d < best[1]):
                best = (name, d)
        return {"at": None, "near": best, "fix": fix}

    def facts(self) -> dict:
        """Where he is, as facts for her: the nearest place, how far, and how good the fix is."""
        w = self.where()
        fix = w["fix"]
        if not fix:
            return {}
        out = {"at": w["at"], "accuracy_m": round(float(fix.get("acc") or 0)),
               "fix_minutes_old": round((self.now() - float(fix.get("ts") or self.now())) / 60, 1)}
        if w["near"]:
            out.update(nearest=w["near"][0], distance_m=round(w["near"][1]),
                       nearest_radius_m=round(float(self.data["places"][w["near"][0]].get("radius", 0))))
        return out

    def set_tracking(self, on: bool) -> None:
        with self._lock:
            self.data["tracking"] = bool(on)
            self._save()
        if not on and self.history.exists():
            self.history.unlink()                           # "stop tracking" also deletes the trail

    def at_time(self, when: datetime) -> Optional[dict]:
        if not self.history.exists():
            return None
        t, best = when.timestamp(), None
        for ln in self.history.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                f = json.loads(ln)
                if best is None or abs(f["ts"] - t) < abs(best["ts"] - t):
                    best = f
        return best if best and abs(best["ts"] - t) <= 3600 else None

    def last_visit(self, name: str, event: str = "arrive") -> Optional[float]:
        name = place_name(name)
        if event == "arrive" and name in self.data["inside"]:
            return self.data["inside"][name]
        vs = [v for v in self.data["visits"] if v["place"] == name]
        return (vs[-1]["from"] if event == "arrive" else vs[-1]["to"]) if vs else None

    def name_at(self, fix: dict) -> Optional[str]:
        for name, p in self.data["places"].items():
            if meters((fix["lat"], fix["lon"]), (p["lat"], p["lon"])) <= p["radius"]:
                return name
        return None


_places: Optional[Places] = None


def get_places() -> Places:
    global _places
    if _places is None:
        _places = Places()
    return _places


def phrase(event: str, place: str) -> str:
    """'get home', 'leave home', 'get to work', 'leave the gym'."""
    if place == "home":
        return "leave home" if event == "leave" else "get home"
    return f"leave {place}" if event == "leave" else f"get to {place}"


def maps_link(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"


def when_from_words(text: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """'yesterday at 3', 'at 9 this morning', '2 hours ago', 'Monday at 18:30' -> a past datetime, or None."""
    from datetime import timedelta
    from core.device import parse_clock
    now = now or datetime.now()
    t = (text or "").lower()
    m = re.search(r"(\d+|an?|half an?)\s*(hours?|minutes?|mins?)\s+ago", t)
    if m:
        n = {"a": 1, "an": 1}.get(m.group(1), 0.5 if m.group(1).startswith("half") else None)
        n = n if n is not None else int(m.group(1))
        return now - timedelta(hours=n) if m.group(2).startswith("h") else now - timedelta(minutes=n)
    day = now
    if "yesterday" in t:
        day = now - timedelta(days=1)
    else:
        for i, wd in enumerate(("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")):
            if wd in t:
                day = now - timedelta(days=(now.weekday() - i) % 7 or 7)
    hm = parse_clock(re.sub(r"\b(yesterday|today|this|last|on|monday|tuesday|wednesday|thursday|friday|saturday|"
                            r"sunday)\b", " ", t))
    if not hm:
        return None
    h, mi = hm
    if h < 12 and (re.search(r"\b(afternoon|evening|night|pm)\b", t) or
                   (h < 8 and not re.search(r"\b(morning|am)\b", t))):
        h += 12                                          # "at 3" means 15:00 unless you said morning
    out = day.replace(hour=h, minute=mi, second=0, microsecond=0)
    return out - timedelta(days=1) if out > now and day is now else out


# ------------------------------------------------------------ tools
NO_FIX = ("I don't know where your phone is right now, sir. Turn on Location in the E.V.A. app menu, with "
          "Hands-free on, and give it a minute.")


def tool_place_remember(name: str = "", **_):
    if not (name or "").strip():
        return {"result": json.dumps({"error": "no name"}), "say": "What should I call this place, sir?"}
    p = get_places().remember(name)
    if not p:
        return {"result": json.dumps({"error": "no fix"}), "say": NO_FIX, "exact": True}
    n = place_name(name)
    say = ("Got it, sir: I'll remember where you parked." if n == "car" else f"Got it, sir: this is {n} now.")
    return {"result": json.dumps({"place": n}), "say": say, "exact": True}


def tool_place_forget(name: str = "", **_):
    ok = get_places().forget(name)
    return {"result": json.dumps({"forgot": ok}), "exact": True,
            "say": f"Forgotten, sir: {place_name(name)}." if ok else f"I don't have a place called {name}, sir."}


def tool_where_am_i(place: str = "", **_):
    pl = get_places()
    target = place_name(place) if place else ""
    if target:
        p = pl.data["places"].get(target)
        if not p:
            return {"result": json.dumps({"error": "unknown place"}), "exact": True,
                    "say": (f"I don't have {target} saved, sir. When you're there, say 'remember this place as "
                            f"{target}'." if target != "car" else
                            "I don't know where you parked, sir. Next time, say 'remember where I parked'.")}
        link = maps_link(p["lat"], p["lon"])
        fix = pl.fresh()
        dist = f", {distance_words(meters((fix['lat'], fix['lon']), (p['lat'], p['lon'])))} from you" if fix else ""
        saved = datetime.fromtimestamp(p.get("saved", 0)).strftime("%H:%M on %A") if p.get("saved") else ""
        say = (f"You parked there at {saved}{dist}, sir. The map link is on your screen." if target == "car" else
               f"{target.capitalize()} is{dist or ' saved'}, sir.")
        return {"result": json.dumps({"place": target, "link": link}), "say": say, "exact": True,
                "widget": {"kind": "note", "title": target.capitalize(), "text": link}}
    precise = _fresh_fix()
    w = pl.where()
    if not w["fix"]:
        return {"result": json.dumps({"error": "no fix"}), "say": NO_FIX, "exact": True}
    f = pl.facts()
    if w["at"]:
        since = pl.data["inside"].get(w["at"])
        f["there_since"] = f"{datetime.fromtimestamp(since):%H:%M}" if since else None
    link = maps_link(w["fix"]["lat"], w["fix"]["lon"])
    # v2.0, Nov 29: the facts, not a verdict. A fix 130 m from home with 150 m accuracy may well be home; she
    # judges that, and says it the way a person would ("you're at home, or very close").
    f.update(link=link, precise_fix_just_now=precise,
             note="A phone fix is only accurate to about accuracy_m metres; judge for yourself what it means.")
    return {"result": json.dumps(f), "widget": {"kind": "note", "title": "Where you are", "text": link}}


def _fresh_fix(wait_s: float = 10.0) -> bool:
    """v2.0: when he asks where he is, the phone gets one precise (GPS) fix now instead of the battery-saving one.
    True when a new fix arrived in time."""
    try:
        from core import device
        if not device.phones("locate") or device.LOOP is None:
            return False
        pl = get_places()
        before = float((pl.last or {}).get("ts") or 0)
        if not device._ask("locate", "locate_now", {}).get("ok"):
            return False
        t0 = time.time()
        while time.time() - t0 < wait_s:
            if float((pl.last or {}).get("ts") or 0) > before:
                return True
            time.sleep(0.25)
    except Exception as e:
        logger.debug(f"PLACES: no precise fix ({e})")
    return False


def tool_place_reminder(place: str = "", event: str = "arrive", text: str = "", every_time: bool = False, **_):
    """For decisions that come without the sentence ("remind me when I get home to call Mom")."""
    if not place or not text:
        return {"result": json.dumps({"error": "missing"}), "say": "Which place, and what should I remind you of, sir?"}
    name = place_name(place)
    if name not in get_places().data["places"] and name != "car":
        return {"result": json.dumps({"error": "unknown place"}), "exact": True,
                "say": f"I don't know where {name} is yet, sir. When you're there, say 'remember this place as {name}'."}
    rule = get_places().add_rule(name, "leave" if str(event).startswith("leav") else "arrive",
                                 re.sub(r"^(?:to\s+)", "", text.strip()), once=not every_time)
    return {"result": json.dumps({"rule": rule["id"]}), "exact": True,
            "say": f"Okay, sir: when you {phrase(rule['event'], name)}, I'll remind you to {rule['text']}."}


_NEAR_HOME = re.compile(r"\s+(?:near|close to|by|around|next to)\s+(?:my\s+)?(?:home|house|place)\s*$", re.I)


def _centre(near: str):
    """Where to measure from: '' or 'here' = where he is now (else home, else the city), 'home', or an address."""
    from core import nearby
    n = (near or "").strip().lower()
    if n in ("", "here", "me", "where i am", "current"):
        return nearby.where()
    if n in ("home", "house", "my home", "my house"):
        home = get_places().data.get("places", {}).get("home")
        return ((home["lat"], home["lon"]), "home") if home else (None, "home")
    base, _how = nearby.where()
    try:
        hits = nearby.nominatim(near, base, 30000)
    except Exception:
        hits = []
    for h in hits:
        lat, lon = h.get("lat") or (h.get("center") or {}).get("lat"), h.get("lon") or (h.get("center") or {}).get("lon")
        if lat is not None:
            return (float(lat), float(lon)), near
    return None, near


def tool_place_save(name: str = "", find: str = "", radius_m: int = 0, near: str = "", **_):
    """v1.2: save a place from the map, not from where he is: "the nearest Albert Heijn is my shop".
    v1.3: measured from where he is unless he says near home or an address (Nov 28: he was at Centraal and wanted
    the one by his home)."""
    from core import nearby
    if not name or not find:
        return {"result": json.dumps({"error": "missing"}), "say": "Which place should I look for, and what should I call it, sir?"}
    if _NEAR_HOME.search(find):
        find, near = _NEAR_HOME.sub("", find), near or "home"
    centre, how = _centre(near)
    if centre is None:
        return {"result": json.dumps({"error": f"I don't know where {how} is"}), "exact": True,
                "say": ("I don't have your home saved yet, sir. Say 'remember this place as home' when you're there, "
                        "or give me the street.") if how == "home" else f"I couldn't find {how} on the map, sir."}
    what = nearby._clean_what(find)
    try:
        els = nearby.search(what, centre, 5000)
    except Exception as e:
        return {"result": json.dumps({"error": f"the map search failed: {e}"}), "exact": True,
                "say": "The map search isn't answering just now, sir. Try again in a minute."}
    best = None
    for el in els:
        tags = el.get("tags") or {}
        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        if lat is None or not tags.get("name"):
            continue
        d = meters(centre, (lat, lon))
        if best is None or d < best[0]:
            addr = " ".join(x for x in (tags.get("addr:street", ""), tags.get("addr:housenumber", "")) if x)
            best = (d, lat, lon, tags["name"], addr)
    if not best:
        return {"result": json.dumps({"error": f"no {what} within 5 km of {how}"}), "exact": True,
                "say": f"I couldn't find {what} within 5 kilometres of {how}, sir."}
    d, lat, lon, label, addr = best
    p = get_places().remember_at(name, lat, lon, radius_m or None, label, addr)
    n = place_name(name)
    return {"result": json.dumps({"place": n, "label": label, "address": addr, "distance_m": round(d),
                                  "from": how, "radius_m": p["radius"]}, ensure_ascii=False), "exact": True,
            "say": f"Saved, sir: {n} is the {label}{' on ' + addr if addr else ''}, {distance_words(d)} from {how}."}


def tool_place_action(place: str = "", event: str = "arrive", tool: str = "", args: Optional[dict] = None,
                      text: str = "", every_time: bool = True, **_):
    """v1.2: something she does when he arrives or leaves: read the shopping list at the shop, a mood at home."""
    if not place or not (tool or text):
        return {"result": json.dumps({"error": "missing"}), "say": "Which place, and what should I do there, sir?"}
    name = place_name(place)
    if name not in get_places().data["places"]:
        return {"result": json.dumps({"error": f"{name} isn't saved yet: place_remember when he's there, or "
                                               f"place_save to find it on the map"}), "exact": True}
    if tool:
        try:
            from core.one import risk
            from core.tools_native import REGISTRY
            known, belt = set(REGISTRY), None
            try:
                from core.orchestrator_hybrid import ToolBelt
                from skills.registry import get_registry
                belt = ToolBelt(get_registry(), None)
                known |= {t["function"]["name"] for t in get_registry().tool_schemas()}
            except Exception:
                pass
            if tool not in known:
                return {"result": json.dumps({"error": f"there's no tool called {tool}"})}
            level, why = risk.judge(tool, args or {}, belt)
            if level == "ask":
                return {"result": json.dumps({"error": f"{tool} needs his yes each time ({why}), so it can't run by "
                                                       f"itself when he arrives; use a reminder text instead"})}
        except Exception as e:
            return {"result": json.dumps({"error": str(e)})}
    ev = "leave" if str(event).startswith("leav") else "arrive"
    rule = get_places().add_rule(name, ev, re.sub(r"^(?:to\s+)", "", (text or "").strip()), tool or "",
                                 args if isinstance(args, dict) else {}, once=not every_time)
    what = text or tool.replace("_", " ")
    return {"result": json.dumps({"rule": rule["id"], "place": name, "event": ev, "tool": tool, "every_time": every_time}),
            "exact": True, "say": f"Okay, sir: {'every time' if every_time else 'next time'} you {phrase(ev, name)}, "
                                  f"I'll {('do this: ' + what) if tool else 'remind you: ' + what}."}


def tool_location_tracking(on: bool = True, **_):
    get_places().set_tracking(bool(on))
    say = ("Tracking on, sir. I'll keep where you've been on this PC for 30 days, so you can ask 'where was I "
           "yesterday at 3'. Say 'stop tracking my location' to stop and delete it." if on else
           "Tracking off, sir, and the trail is deleted. Your saved places and reminders still work.")
    return {"result": json.dumps({"tracking": bool(on)}), "say": say, "exact": True}


def tool_location_history(when: str = "", place: str = "", **_):
    pl = get_places()
    if place:
        t = pl.last_visit(place, "arrive")
        if not t:
            return {"result": json.dumps({"error": "no visit"}), "exact": True,
                    "say": f"I haven't seen you at {place_name(place)} yet, sir."}
        return {"result": json.dumps({"place": place_name(place), "arrived": t}), "exact": True,
                "say": f"You last got to {place_name(place)} at {datetime.fromtimestamp(t):%H:%M on %A}, sir."}
    if not pl.data.get("tracking"):
        return {"result": json.dumps({"error": "tracking off"}), "exact": True,
                "say": "I don't keep a trail unless you say 'track my location', sir. I only know your saved places."}
    dt = when_from_words(when)
    fix = pl.at_time(dt) if dt else None
    if not fix:
        return {"result": json.dumps({"error": "nothing then"}), "exact": True,
                "say": "I don't have where you were around then, sir."}
    name = pl.name_at(fix)
    link = maps_link(fix["lat"], fix["lon"])
    say = (f"Around {dt:%H:%M} you were at {name}, sir." if name else
           f"Around {dt:%H:%M} you were somewhere I don't have a name for, sir. The map link is on your screen.")
    return {"result": json.dumps({"link": link}), "say": say, "exact": True,
            "widget": {"kind": "note", "title": f"{dt:%A %H:%M}", "text": link}}


SCHEMAS = [
    {"type": "function", "function": {"name": "place_remember",
     "description": "Save where the phone is now as a named place ('remember this place as home', 'this is the gym', "
                    "'remember where I parked' = car).",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {"name": "place_forget", "description": "Forget a saved place.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {"name": "where_am_i",
     "description": "Where the user is now, or where a saved place is ('where am I', 'where did I park', 'how far "
                    "is home').",
     "parameters": {"type": "object", "properties": {"place": {"type": "string"}}}}},
    {"type": "function", "function": {"name": "place_reminder",
     "description": "A reminder for when the user arrives at or leaves a saved place ('remind me to buy milk when I "
                    "leave work').",
     "parameters": {"type": "object", "properties": {
         "place": {"type": "string"}, "event": {"type": "string", "enum": ["arrive", "leave"]},
         "text": {"type": "string", "description": "what to remind, e.g. 'buy milk'"},
         "every_time": {"type": "boolean"}}, "required": ["place", "event", "text"]}}},
    {"type": "function", "function": {"name": "place_save",
     "description": "Save a place found on the map: 'the nearest Albert Heijn is my shop', 'save the Radboud "
                    "campus as uni'. find: what to look for; name: what he calls it (shop, uni, gym...); near: "
                    "where to measure from, only if he says (home, or a street/address); otherwise from where he "
                    "is now.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "find": {"type": "string"},
                                                     "near": {"type": "string"}, "radius_m": {"type": "integer"}},
                    "required": ["name", "find"]}}},
    {"type": "function", "function": {"name": "place_action",
     "description": "Something to DO when he arrives at or leaves a saved place, every time unless he says once: "
                    "at the shop read his shopping list (tool shopping_list), at home set a mood (set_mood with "
                    "args), at uni something else. tool + args run then; text is said with it. The phone watches "
                    "the place itself, says the result and he also gets it as a Telegram text.",
     "parameters": {"type": "object", "properties": {
         "place": {"type": "string"}, "event": {"type": "string", "enum": ["arrive", "leave"]},
         "tool": {"type": "string"}, "args": {"type": "object"}, "text": {"type": "string"},
         "every_time": {"type": "boolean"}}, "required": ["place", "event"]}}},
    {"type": "function", "function": {"name": "location_tracking",
     "description": "Keep (on) or stop keeping and delete (off) a history of where the user has been.",
     "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]}}},
    {"type": "function", "function": {"name": "location_history",
     "description": "Where the user was at a past time, or when they last got to a place ('where was I yesterday "
                    "at 3', 'when did I get home').",
     "parameters": {"type": "object", "properties": {"when": {"type": "string"}, "place": {"type": "string"}}}}},
]
FUNCTIONS = {"place_remember": tool_place_remember, "place_forget": tool_place_forget, "where_am_i": tool_where_am_i,
             "place_reminder": tool_place_reminder, "location_tracking": tool_location_tracking,
             "location_history": tool_location_history, "place_save": tool_place_save,
             "place_action": tool_place_action}
GUARDS = {"place_remember": r"\b(remember|save|this is|call this|parked)\b",
          "place_forget": r"\b(forget|delete|remove)\b",
          "where_am_i": r"\b(where|how far|park(?:ed)?|distance)\b",
          "place_reminder": r"\b(when|once|next time|every time|whenever)\b",
          "location_tracking": r"\b(track|tracking|location history|trail)\b",
          "location_history": r"\b(where was i|when did i|last time i|yesterday|ago)\b",
          "place_save": r"\b(save|remember|is my|as my|call)\b",
          "place_action": r"\b(when|once|every time|whenever|arrive|get (?:to|home)|leave)\b"}
ACTIONS = {"place_remember", "place_forget", "place_reminder", "location_tracking", "place_save", "place_action"}
EXACT = set(FUNCTIONS) - {"where_am_i"}     # v2.0: where he is comes as facts; she says it
