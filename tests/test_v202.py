"""v2.0.2: the phone watches the places that have something to do (Android's own proximity alerts), an arrival is
also texted to him, and a message goes out through hands-free when no E.V.A. window is open. Nothing here touches a
real phone, Telegram, WhatsApp or location: all faked."""

import json
from pathlib import Path

from core import device, places

HOME = (51.5719, 4.7683)
SHOP = (51.5800, 4.7800)


def _shop_with_rule(every_time=True):
    pl = places.get_places()
    pl.update(*SHOP)
    pl.remember("my shop")
    pl.add_rule("my shop", "arrive", "your list", "shopping_list", {}, once=not every_time)
    pl.update(*HOME)
    return pl


def test_only_places_with_something_to_do_are_watched_with_their_own_radius():
    pl = _shop_with_rule()
    pl.update(*HOME)
    pl.remember("home")
    watch = pl.watch_list()
    assert [w["name"] for w in watch] == ["shop"]
    assert watch[0]["radius"] == pl.data["places"]["shop"]["radius"]


def test_crossing_the_edge_fires_once_per_visit_and_again_next_time():
    pl = _shop_with_rule(every_time=True)
    assert len(pl.crossed("my shop", True)) == 1
    assert pl.crossed("my shop", True) == []                  # still inside: not again
    assert pl.crossed("my shop", False) == []                  # leaving has no rule here
    assert len(pl.crossed("my shop", True)) == 1               # next visit: again (every time)
    assert pl.crossed("nowhere", True) == []


def test_a_once_rule_is_gone_after_it_fired():
    pl = _shop_with_rule(every_time=False)
    assert len(pl.crossed("my shop", True)) == 1
    pl.crossed("my shop", False)
    assert pl.crossed("my shop", True) == [] and pl.watch_list() == []


def _server(monkeypatch):
    import interfaces.web.server_stream as srv

    class TTS:
        def warm(self):
            return True

        def phrase(self, text):
            return None

        def synth(self, text):
            return b"RIFF-" + text.encode()
    said, texted = [], []

    async def broadcast(text, widget=None):
        said.append(text)
        return True

    class Bridge:
        async def notify(self, text, widget=None, buttons=None):
            texted.append(text)
            return True
    monkeypatch.setattr(srv, "get_tts", lambda: TTS())
    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "telegram_active", lambda: Bridge())
    return srv, said, texted


def test_the_phones_alert_runs_the_rule_says_it_and_texts_it(monkeypatch):
    from fastapi.testclient import TestClient
    from skills.shopping import tools as shop
    srv, said, texted = _server(monkeypatch)
    _shop_with_rule()
    shop.shopping_add(items="milk and eggs")                     # the temp vault, never his real list
    with TestClient(srv.app) as tc:
        r = tc.post("/api/phone/place", json={"place": "my shop", "entering": True}).json()
    assert "milk" in r["say"] and "eggs" in r["say"] and r["audio"] and said == [r["say"]] and texted == [r["say"]]
    assert [w["name"] for w in r["watch"]] == ["shop"]


def test_check_ins_and_location_updates_carry_the_watch_list(monkeypatch):
    from fastapi.testclient import TestClient
    srv, _, _ = _server(monkeypatch)
    _shop_with_rule()
    with TestClient(srv.app) as tc:
        assert [w["name"] for w in tc.get("/api/phone/poll").json()["watch"]] == ["shop"]
        r = tc.post("/api/phone/location", json={"lat": HOME[0], "lon": HOME[1], "acc": 20}).json()
    assert [w["name"] for w in r["watch"]] == ["shop"]


def test_a_reminder_from_a_location_update_is_texted_too(monkeypatch):
    from fastapi.testclient import TestClient
    srv, said, texted = _server(monkeypatch)
    pl = places.get_places()
    pl.update(*SHOP)
    pl.remember("my shop")
    pl.add_rule("my shop", "leave", "buy milk")
    with TestClient(srv.app) as tc:
        r = tc.post("/api/phone/location", json={"lat": HOME[0], "lon": HOME[1], "acc": 20}).json()
    assert r["say"] == "Reminder, sir: buy milk." and texted == [r["say"]]


def test_the_phone_app_watches_places_itself():
    for base in ("android", "android_overlay"):
        root = Path(f"apps/eva_android/{base}/app/src/main")
        kt = root / "kotlin/nl/ionut/eva_android"
        assert "addProximityAlert" in (kt / "EvaLocation.kt").read_text(encoding="utf-8")
        assert "/api/phone/place" in (kt / "PlaceAlert.kt").read_text(encoding="utf-8")
        assert 'EvaLocation.watch(this, res.optJSONArray("watch"))' in (kt / "WakeService.kt").read_text(
            encoding="utf-8")
        assert '<receiver android:name=".PlaceAlert"' in (root / "AndroidManifest.xml").read_text(encoding="utf-8")


# ---------------------------------------------------------------- messages without an open window
def test_a_message_goes_through_hands_free_when_no_window_is_open(monkeypatch):
    """Nov 29 14:12: 'message my mom' failed three times with 'no phone'."""
    import time
    from core import messages
    monkeypatch.setattr(device, "_ask", lambda cap, action, args: {"ok": False, "error": "no phone"})
    monkeypatch.setattr(messages, "reply_target", lambda to, app: None)
    monkeypatch.setattr(messages, "person", lambda who, c=None: "Mom")
    monkeypatch.setattr(messages, "aliases", lambda who, c=None: ["Mom"])
    monkeypatch.setattr(messages, "number_of", lambda who, c=None: "")
    device.PENDING.clear()
    device.LAST_POLL["ts"] = time.time() - 5                         # hands-free checked in a moment ago
    out = messages.tool_message_reply(to="Mom", text="Te iubesc.")
    assert json.loads(out["result"])["queued"] and "won't hear back" in out["say"]
    assert device.PENDING[0]["action"] == "send_message" and device.PENDING[0]["args"]["text"] == "Te iubesc."


def test_without_hands_free_it_still_says_the_phone_is_out_of_reach(monkeypatch):
    from core import messages
    monkeypatch.setattr(device, "_ask", lambda cap, action, args: {"ok": False, "error": "no phone"})
    monkeypatch.setattr(messages, "reply_target", lambda to, app: None)
    monkeypatch.setattr(messages, "person", lambda who, c=None: "Mom")
    device.PENDING.clear()
    device.LAST_POLL["ts"] = 0.0
    out = messages.tool_message_reply(to="Mom", text="hi")
    assert json.loads(out["result"])["error"] == "no phone" and not device.PENDING
