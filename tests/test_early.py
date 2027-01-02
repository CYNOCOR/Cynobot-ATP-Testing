"""Opening Gemini early, daily numbers and unanswered questions. Run: PYTHONPATH=. python tests/test_early.py"""

import asyncio
import contextlib
import tempfile
import time
from datetime import date
from pathlib import Path
from unittest.mock import patch

from cyno import early, questions, stats, voice, wake

CONNECT_SECS = 0.5


class Gemini:
    """Stands in for Google's client: takes a while to open, and counts."""

    def __init__(self, fail=False):
        self.aio = self.live = self
        self.opened, self.closed, self.fail = 0, 0, fail

    @contextlib.asynccontextmanager
    async def connect(self, model, config):
        self.opened += 1
        await asyncio.sleep(CONNECT_SECS)
        if self.fail:
            raise OSError("no route")
        try:
            yield f"session {self.opened}"
        finally:
            self.closed += 1


def service(gemini, prompt="Hello"):
    llm = voice._make_llm("key", 0, prompt, wake.load_settings(), speak_first=False)
    llm._client = gemini
    return llm


async def _line(gemini, prompt="Hello"):
    llm = service(gemini, prompt)
    config = await llm.planned_config()
    line = early.EarlyLine(0, "key", prompt, early.same(config))
    line.task = asyncio.create_task(line.hold(gemini, "m", config))
    early.put(line)
    return line


async def _talk(llm):
    """What the service does with a connection: returns the session it got and how long it waited."""
    got, began = [], time.monotonic()

    async def run(config):
        async with llm._client.aio.live.connect(model="m", config=config) as s:
            got.append((s, time.monotonic() - began))

    llm._run_connection = run
    fresh = service(llm._client, "Hello")
    config = await fresh.planned_config()
    config.input_audio_transcription = None  # as the service hands it over; _finish_config fills it in
    began = time.monotonic()
    await llm._connection_task_handler(config)
    return got[0]


def test_an_early_line_is_used_once():
    async def run():
        g = Gemini()
        await _line(g)
        await asyncio.sleep(CONNECT_SECS + 0.1)
        llm = service(g)
        llm.early_line = early.take()
        session, waited = await _talk(llm)
        assert session == "session 1" and waited < 0.1, (session, waited)
        assert llm._client is g and llm.early_line is None
        await asyncio.sleep(0.05)
        assert g.opened == g.closed == 1, "the line must close with the conversation"
        assert early.take() is None
        # Still opening when the conversation starts: wait for it instead of opening a second one.
        await _line(g)
        await asyncio.sleep(CONNECT_SECS / 2)
        llm = service(g)
        llm.early_line = early.take()
        session, waited = await _talk(llm)
        assert session == "session 2" and waited < CONNECT_SECS * 0.8, (session, waited)

    asyncio.run(run())


def test_falls_back_to_a_new_line():
    async def run():
        for g, prompt in ((Gemini(fail=True), "Hello"), (Gemini(), "Another prompt")):
            await _line(g, prompt)
            line = early.take()
            g.fail = False if prompt != "Hello" else g.fail
            if prompt == "Hello":
                await asyncio.sleep(0.05)
            llm = service(Gemini())
            llm.early_line = line
            session, _ = await _talk(llm)
            assert session == "session 1" and llm._client.opened == 1
            await asyncio.sleep(CONNECT_SECS + 0.1)
            assert g.opened == 1 and (g.fail or g.closed == 1), "the unused line must close"

    asyncio.run(run())


def test_an_unused_line_closes_itself():
    async def run():
        g = Gemini()
        with patch.object(early, "KEEP_SECS", CONNECT_SECS + 0.2):
            await _line(g)
            await asyncio.sleep(CONNECT_SECS + 0.5)
        assert g.closed == 1 and early.waiting() is None

    asyncio.run(run())


def test_google_saying_a_key_is_bad_is_understood():
    from cyno import keys

    for text in ("1007 None. API key not valid. Please pass a valid API key.", "API key expired. Please renew the API key.", "403 PERMISSION_DENIED"):
        assert keys.classify_error(text) == "invalid", text
    assert keys.classify_error("429 RESOURCE_EXHAUSTED") == "quota"
    assert keys.classify_error("Connection reset by peer") is None


def test_questions_it_could_not_answer():
    questions.PATH = Path(tempfile.mkdtemp()) / "questions.json"
    sure = "You can apply at the Main Campus."
    unsure = "I'm not sure about that. Please ask the staff at the front desk."
    assert questions.not_known("How much is the computer science degree?", unsure)
    assert not questions.not_known("How do I apply for a degree?", sure)
    assert not questions.not_known("How much is it?", "Sorry, I didn't catch that. Ask the front desk?")
    assert not questions.not_known("My index number is lost, what do I do?", unsure)
    assert not questions.not_known("Thank you", unsure)
    a = questions.add("How much is the computer science degree?")
    b = questions.add("how much are computer science degrees")
    assert a["id"] == b["id"] and b["count"] == 2
    questions.add("Is there parking? Call me on 077 123 4567 or a.b@c.lk")
    texts = [q["text"] for q in questions.waiting()]
    assert texts[0].startswith("How much") and "077" not in texts[1] and "@" not in texts[1], texts
    questions.remove(a["id"])
    assert len(questions.waiting()) == 1
    assert questions.PATH.stat().st_mode & 0o777 == 0o600


def test_daily_numbers_survive_a_restart():
    stats.DAILY_PATH = Path(tempfile.mkdtemp()) / "daily.json"
    for waits in ((1.0, 1.0, 4.0), (1.0, 2.0)):
        s = stats.Stats()
        s.session_start()
        s.asked(by_wake=True)
        s.ready()
        for w in waits:
            s.heard()
            s._heard_at -= w
            s.bot_started()
        s.not_known()
        s.session_end()
    (today,) = stats.daily()
    assert today["day"] == date.today().isoformat()
    assert (today["sessions"], today["questions"], today["wakes"], today["unanswered"]) == (2, 5, 2, 2)
    assert today["reply_s"] == 1.0 and today["reply_slow_s"] == 4.0 and today["ready_s"] == 0.0


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print("ok ", name)
