"""Events that expire, rooms, and the wake word's second look. Run: PYTHONPATH=. python tests/test_campus.py"""

import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from cyno import campus, cards, knowledge, wake

NOON = datetime(2027, 2, 3, 12, 0)


def fresh():
    d = Path(tempfile.mkdtemp())
    campus.EVENTS_PATH, campus.ROOMS_PATH, campus.PLANS_DIR = d / "events.json", d / "rooms.json", d / "places"
    campus._cache.clear()


def at(moment):
    return patch.object(campus, "now", lambda: moment)


def event(title, start, hours=2, **more):
    return campus.save_event({"title": title, "start": start.isoformat(), "end": (start + timedelta(hours=hours)).isoformat(), **more})


def refused(change, words):
    try:
        change()
    except ValueError as e:
        assert words in str(e), e
        return
    raise AssertionError(f"should have been refused: {words}")


def test_an_event_comes_and_goes_by_itself():
    fresh()
    with at(NOON):
        event("Open Day", NOON, 4, place="Main Hall", about="Entry is free.", link="https://iit.ac.lk")
        event("Robot Workshop", NOON + timedelta(days=2))
        event("Graduation", NOON + timedelta(days=90))
        assert [e["title"] for e in campus.coming()] == ["Open Day", "Robot Workshop"], "too far ahead to talk about"
        card = campus.today_card()
        assert card["title"] == "Today at IIT" and [e["title"] for e in card["view"]["events"]] == ["Open Day"]
        fact = next(e for e in knowledge._entries(True) if e["id"] == "event_open_day")
        assert fact["answer"] == "Open Day is today, 12 PM to 4 PM, at Main Hall. Entry is free."
        assert "Open Day is today" in knowledge.as_prompt(True)
        assert knowledge.pick_card("what is on today", fact["answer"])[1]["id"] == "event_open_day"
        assert cards.view(fact)["qr"]["data"] == "https://iit.ac.lk"
        assert not any(e["id"].startswith("event_") for e in knowledge._load()), "never written into the campus facts"
    with at(NOON + timedelta(hours=5)):
        assert "Open Day" not in knowledge.as_prompt(True)
        assert campus.today_card()["title"] == "Coming up at IIT"
        assert "Friday 5 February" in campus.when(campus.events()[0])
        event("Talk", NOON + timedelta(days=1))
        assert "Open Day" not in campus.EVENTS_PATH.read_text(), "finished events leave the file"
        refused(lambda: event("Old", NOON - timedelta(days=9)), "already over")
        refused(lambda: event("Backwards", NOON + timedelta(days=1), -1), "end after")
        refused(lambda: event("Link", NOON + timedelta(days=1), link="javascript:alert(1)"), "http")
    with at(NOON + timedelta(days=400)):
        assert campus.today_card() is None and campus.facts() == []


def test_rooms_show_the_way():
    fresh()
    from PIL import Image

    src = Path(tempfile.mkdtemp()) / "Floor 3 (final).png"
    Image.new("RGB", (3000, 2000), "white").save(src)
    plan = campus.add_plan(src)
    with Image.open(campus.PLANS_DIR / plan) as im:
        assert max(im.size) == 1600
    room = campus.save_room({"name": "Lab 3", "floor": "3rd Floor", "building": "Main", "steps": "Take the lift\n\nTurn right", "plan": plan, "way": [[0.1, 0.5], [0.6, 0.5], [7, 7]]})
    assert room["steps"] == ["Take the lift", "Turn right"] and room["way"] == [[0.1, 0.5], [0.6, 0.5]]
    fact = next(e for e in knowledge._entries(True) if e["id"] == "room_lab_3")
    assert fact["answer"] == "Lab 3 is on the 3rd Floor of Main. Take the lift. Turn right."
    view = knowledge.card(fact)["view"]
    assert view["sign"]["floor"] == "3" and view["plan"]["image"] == f"places/{plan}"
    assert campus.floor_sign("Ground Floor") == "G" and campus.floor_sign("Upstairs") == ""
    (campus.PLANS_DIR / plan).unlink()
    assert "plan" not in campus.facts()[0]["view"], "a missing picture must not leave an empty card"
    refused(lambda: campus.save_room({"name": "Nowhere"}), "something to show")
    campus.delete_room("lab_3")
    assert campus.rooms() == []


def test_which_wake_words_are_checked_again():
    for clear in ("Hey Cynox, where is the library?", "Hello Cynobot", "Excuse me, hey Cynox"):
        assert wake.match_wake_phrase(clear) and not wake.doubtful(clear), clear
    for unsure in ("The Cynobot is next to the sink.", "Hey Cynobot, Sainobot, Sainobot", "Cynobot, a new phone last week"):
        assert wake.match_wake_phrase(unsure) and wake.doubtful(unsure), unsure
    for plain in ("Hey Simon, sign the box", "the signal box", "The science block"):
        assert wake.ordinary_words(plain), plain
    for real in ("Hey sign ox, how do I apply?", "Hello Signo Bot.", "Sign Knox"):
        assert not wake.ordinary_words(real), real


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print("ok ", name)
