"""What the screens depend on: cards, a slow display, who may talk to the server, safe saving.
Run: PYTHONPATH=. python tests/test_screens.py"""

import asyncio
import json
import tempfile
from pathlib import Path

from cyno import bus, cards, files, games, knowledge

ROOT = Path(__file__).resolve().parent.parent


def test_every_fact_has_its_card():
    for e in knowledge._load():
        saved = cards._load().get(e["id"])
        assert saved, f"{e['id']} has no layout in data/cards.json"
        assert saved["for"] == cards.fingerprint(e), f"{e['id']} changed: update its layout, then run python -m cyno.cards"
        view = knowledge.card(e)["view"]
        files_used = [view.get("image")] + [p["photo"][0] for p in view.get("people", []) + view.get("places", []) if p.get("photo")]
        for name in filter(None, files_used):
            assert (knowledge.MEDIA_DIR / name).is_file(), f"{e['id']}: {name} is missing"


def test_cards_say_only_what_the_fact_says():
    """Every phone number, email and person on a card is in the fact Cynobot speaks from."""
    for e in knowledge._load():
        view, answer = knowledge.card(e)["view"], e["answer"]
        text = json.dumps(view, ensure_ascii=False)
        for found in cards.EMAIL.findall(text) + [p["name"] for p in view.get("people", [])] + [v for _, v in view.get("rows", []) if v.startswith("+")]:
            assert found in answer, f"{e['id']}: {found} is not in the fact"


def test_an_edited_fact_shows_the_new_words():
    e = dict(knowledge._load()[2])
    assert "rows" in cards.view(e)
    e["answer"] = "Call +94 11 222 3333 or write to hello@iit.ac.lk."
    assert cards.view(e) == {"text": e["answer"], "rows": [["Phone", "+94 11 222 3333"], ["Email", "hello@iit.ac.lk"]]}
    e["link"] = "https://www.iit.ac.lk/new"
    assert cards.view(e)["qr"]["data"] == e["link"]


def test_game_content():
    c = games.content()
    for q in c["riddles"] + c["quiz"]:
        assert 0 <= q["answer"] < len(q["options"]) and len(set(q["options"])) == len(q["options"]), q["q"]
    assert len(games.public_config(False)["memory"]) == len(c["memory"]) >= 8, "a Memory Match picture is missing"


def test_a_frozen_screen_does_not_hold_up_the_others():
    class Ws:
        def __init__(self, frozen):
            self.frozen, self.got = frozen, []

        async def accept(self):
            pass

        async def close(self):
            pass

        async def send_text(self, text):
            if self.frozen:
                await asyncio.sleep(60)
            self.got.append(json.loads(text)["state"]["theme"])

    async def run():
        b = bus.StateBus()
        good, bad = Ws(False), Ws(True)
        await b.connect(bad)
        await b.connect(good)
        for i in range(100):
            await asyncio.wait_for(b.update(theme=f"t{i}"), 0.5)
            await asyncio.sleep(0)
        await asyncio.sleep(0.05)
        assert good.got[-1] == "t99" and len(good.got) > 90, len(good.got)
        assert len(b._clients[bad]._waiting) <= bus._Screen.MAX_WAITING
        b.disconnect(bad), b.disconnect(good)

    asyncio.run(run())


def test_only_this_robot_may_use_the_server():
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from cyno import server

    ok = TestClient(server.app, base_url="http://localhost:7860")
    assert ok.get("/healthz").status_code == 200
    assert ok.post("/api/chest-ui", json={}, headers={"Origin": "http://localhost:7860"}).status_code == 200
    assert ok.post("/api/chest-ui", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert ok.post("/api/chest-ui", json={}, headers={"Origin": "null"}).status_code == 403
    assert TestClient(server.app, base_url="http://evil.example").get("/api/state").status_code == 403
    with ok.websocket_connect("ws://localhost/ws") as ws:
        assert ws.receive_json()["type"] == "CYNO_STATE_UPDATE"
    try:
        with ok.websocket_connect("ws://localhost/ws", headers={"Origin": "https://evil.example"}) as ws:
            ws.receive_json()
        raise AssertionError("a foreign page could listen")
    except WebSocketDisconnect:
        pass


def test_saving_is_whole_and_private():
    p = Path(tempfile.mkdtemp()) / "a.json"
    files.save_json(p, {"name": "සිංහල"}, private=True)
    assert json.loads(p.read_text(encoding="utf-8"))["name"] == "සිංහල"
    assert p.stat().st_mode & 0o777 == 0o600 and [x.name for x in p.parent.iterdir()] == ["a.json"]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print("ok ", name)
