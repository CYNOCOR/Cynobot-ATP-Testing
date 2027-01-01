"""Unit tests for Cynobot's hybrid local + Gemini self-learning brain, memory, STT & TTS."""

import asyncio
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from cyno import assistant
from cyno.brain import HybridBrain, _clean_spoken, _parse_gemini_json
from cyno.memory import SemanticMemory
from cyno.tts_local import LocalSriLankanTTS, split_sentences


class TestSemanticMemory(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "learned_memory.db"
        # Use lexical fallback in unit tests so tests run offline & instantaneously.
        self.mem = SemanticMemory(db_path=self.db_path, use_embeddings=False)

    def tearDown(self):
        self._tmp.cleanup()

    def test_learn_search_dedup_and_delete(self):
        entry_id = self.mem.learn(
            canonical_question="Where is the IIT GP Square canteen?",
            answer="The GP Square canteen is on the ground floor near the main entrance.",
            category="campus",
            ttl_days=365,
            source_query="where is the canteen at gp square",
        )
        self.assertGreater(entry_id, 0)

        hits = self.mem.search("Where is the IIT GP Square canteen?", top_k=3)
        self.assertTrue(hits)
        self.assertEqual(hits[0].source, "learned")
        self.assertIn("ground floor", hits[0].answer)

        # Learning the same question again should update instead of duplicating.
        updated_id = self.mem.learn(
            canonical_question="Where is the IIT GP Square canteen?",
            answer="The GP Square canteen is on the first floor.",
            category="campus",
            ttl_days=365,
        )
        self.assertEqual(updated_id, entry_id)
        self.assertEqual(len(self.mem.list_learned()), 1)
        self.assertIn("first floor", self.mem.list_learned()[0]["answer"])

        self.mem.record_hit(hits[0])
        self.assertEqual(self.mem.stats()["total_local_hits"], 1)

        self.mem.delete_learned(entry_id)
        self.assertEqual(len(self.mem.list_learned()), 0)

    def test_unreviewed_answers_stay_out_of_strict_mode(self):
        q = "Where is the IIT GP Square canteen?"
        self.mem.learn(canonical_question=q, answer="The canteen is on the ninth floor, I think.")
        learned = lambda strict: [h for h in self.mem.search(q, top_k=9, confirmed_only=strict) if h.source == "learned"]
        self.assertFalse(learned(True), "nobody has confirmed this answer")
        self.assertTrue(learned(False))

    def test_an_approved_answer_lives_only_in_the_knowledge_base(self):
        """Otherwise correcting or deleting the fact would leave the old wording in use."""
        q = "Where is the IIT GP Square canteen?"
        entry_id = self.mem.learn(canonical_question=q, answer="It is on the ninth floor.")
        with patch("cyno.memory.knowledge.upsert", side_effect=lambda e: e):
            self.mem.approve_to_kb(entry_id)
        for strict in (True, False):
            self.assertFalse([h for h in self.mem.search(q, top_k=9, confirmed_only=strict) if h.source == "learned"])

    def test_searches_curated_knowledge_json(self):
        hits = self.mem.search("Informatics Institute of Technology", top_k=3)
        self.assertTrue(any(h.source == "kb" for h in hits))


class TestHybridBrain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "learned_memory.db"
        self.mem = SemanticMemory(db_path=self.db_path, use_embeddings=False)
        self.brain = HybridBrain(mem=self.mem)

    def tearDown(self):
        self._tmp.cleanup()

    def test_tier1_instant_hit_skips_llm_and_gemini(self):
        self.mem.learn(
            canonical_question="What is the IIT library Wi-Fi speed?",
            answer="The IIT library has high-speed fiber Wi-Fi for all registered students.",
            category="campus",
        )
        with (
            patch.object(self.brain, "_call_local_llm", new=AsyncMock()) as mock_local,
            patch.object(self.brain, "_call_gemini_and_learn", new=AsyncMock()) as mock_gem,
            patch("cyno.brain.assistant.load", return_value={**assistant.load(), "strict": False}),
        ):
            reply = asyncio.run(self.brain.answer("What is the IIT library Wi-Fi speed?"))
            self.assertEqual(reply.tier, "tier1_faq")
            self.assertIn("fiber Wi-Fi", reply.text)
            mock_local.assert_not_called()
            mock_gem.assert_not_called()

    def test_knows_what_day_it_is(self):
        year = str(datetime.now(ZoneInfo("Asia/Colombo")).year)
        self.assertIn(year, self.brain._build_system_prompt([]).split("It is now", 1)[1][:60])

    def test_offline_fallback_uses_local_llm(self):
        with (
            patch.object(self.brain, "_call_gemini_and_learn", new=AsyncMock(return_value=None)),
            patch.object(
                self.brain,
                "_call_local_llm",
                new=AsyncMock(return_value="You can ask the reception desk for guest passes."),
            ),
        ):
            reply = asyncio.run(self.brain.answer("How do visitors get a temporary parking pass?"))
            self.assertEqual(reply.tier, "tier2_local_llm")
            self.assertIn("guest passes", reply.text)

    def test_json_parser_and_cleaner(self):
        raw = '```json\n{"spoken_answer": "**Hello!** Welcome to IIT.", "should_learn": true}\n```'
        parsed = _parse_gemini_json(raw)
        self.assertTrue(parsed["should_learn"])
        self.assertEqual(_clean_spoken(parsed["spoken_answer"]), "Hello! Welcome to IIT.")


class TestTTSAndModuleImports(unittest.TestCase):
    def test_sentence_splitting(self):
        parts = split_sentences("Ayubowan! Welcome to IIT. How can I help you today?")
        self.assertEqual(
            parts,
            ["Ayubowan!", "Welcome to IIT.", "How can I help you today?"],
        )

    def test_missing_voice_model_reported_cleanly(self):
        tts = LocalSriLankanTTS(model_path="/tmp/does_not_exist_cynobot_lk.onnx")
        self.assertFalse(tts.is_model_available())

    def test_pipeline_and_server_imports(self):
        import cyno.hybrid_pipeline  # noqa: F401
        import cyno.server  # noqa: F401
        import cyno.stt_lobby  # noqa: F401
        import cyno.voice  # noqa: F401
        import cyno.voice_mode  # noqa: F401


class TestVoiceModeAndDemoRescue(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_path = None
        from cyno import voice_mode

        self._orig_path = voice_mode.MODE_PATH
        voice_mode.MODE_PATH = Path(self._tmp.name) / "voice_mode.json"

    def tearDown(self):
        from cyno import voice_mode

        voice_mode.MODE_PATH = self._orig_path
        self._tmp.cleanup()

    def test_toggle_between_hybrid_and_gemini_live(self):
        from cyno import voice_mode

        saved = voice_mode.save(mode="gemini_live", auto_rescue_to_gemini_live=True)
        self.assertEqual(saved["mode"], "gemini_live")
        mode, reason = voice_mode.resolve_session_mode(gemini_available=True)
        self.assertEqual(mode, "gemini_live")
        self.assertEqual(reason, "manual_gemini_live")

        # Switching to hybrid with missing TTS model triggers automatic demo rescue to Gemini Live.
        voice_mode.save(mode="hybrid", auto_rescue_to_gemini_live=True)
        with patch("cyno.tts_local.local_tts.is_model_available", return_value=False):
            mode, reason = voice_mode.resolve_session_mode(gemini_available=True)
            self.assertEqual(mode, "gemini_live")
            self.assertEqual(reason, "auto_rescue_missing_tts")

        # When local TTS model IS ready and RAM/CPU are healthy, hybrid runs!
        with (
            patch("cyno.tts_local.local_tts.is_model_available", return_value=True),
            patch("psutil.cpu_percent", return_value=25.0),
        ):
            mode, reason = voice_mode.resolve_session_mode(gemini_available=True)
            self.assertEqual(mode, "hybrid")
            self.assertEqual(reason, "hybrid_active")

    def test_never_picks_hybrid_without_its_voice(self):
        from cyno import voice_mode

        for rescue in (True, False):
            voice_mode.save(mode="hybrid", auto_rescue_to_gemini_live=rescue)
            with patch("cyno.tts_local.local_tts.is_model_available", return_value=False):
                for online in (True, False):
                    self.assertEqual(voice_mode.resolve_session_mode(gemini_available=online)[0], "gemini_live")

    def test_health_snapshot_fields(self):
        from cyno import voice_mode

        snap = voice_mode.health_snapshot(check_llm=False)
        self.assertIn("ram_free_gb", snap)
        self.assertIn("physical_cores", snap)
        self.assertIn("local_tts_ready", snap)



class TestWhenCynobotCannotTalk(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from cyno import voice_mode

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch.object(voice_mode, "MODE_PATH", Path(tmp.name) / "voice_mode.json")
        p.start()
        self.addCleanup(p.stop)
        t = patch("cyno.tts_local.local_tts.is_model_available", return_value=False)
        t.start()
        self.addCleanup(t.stop)

    async def _try(self, picked, online, bus):
        from cyno import keys, voice

        connection = AsyncMock()
        with (
            patch.object(keys, "pick_key", return_value=picked),
            patch.object(keys, "has_any_key", return_value=True),
            patch.object(voice, "is_online", AsyncMock(return_value=online)),
        ):
            await voice.run_voice_session(connection, bus)
        connection.disconnect.assert_awaited()

    async def test_says_why_every_time(self):
        from cyno.bus import StateBus

        for picked, online, reason in (((0, "k"), False, "no_internet"), (None, True, "quota_exhausted")):
            bus = StateBus()
            sent = []
            keep = bus.update

            async def update(_keep=keep, _sent=sent, **changes):
                _sent.append(changes.get("session_end", "-"))
                await _keep(**changes)

            bus.update = update
            await self._try(picked, online, bus)
            await self._try(picked, online, bus)
            self.assertEqual(sent, [None, reason, None, reason])   # the second visitor is told too
            self.assertEqual(bus.state["voice_status"], "OFFLINE")

    async def test_session_ends_when_wifi_drops(self):
        from types import SimpleNamespace

        from cyno import voice
        from cyno.bus import StateBus

        bus, runner = StateBus(), AsyncMock()
        bus.state["internet_online"] = False
        llm = SimpleNamespace(key_failure_kind=None, is_connected=True)   # the socket still looks open
        with patch.object(voice, "is_online", AsyncMock(return_value=False)):
            await asyncio.wait_for(voice._watch_gemini(llm, runner, bus), 6)
        runner.cancel.assert_awaited_once()
        self.assertEqual(bus.state["session_end"], "no_internet")

    async def test_short_blip_does_not_end_the_session(self):
        from types import SimpleNamespace

        from cyno import voice
        from cyno.bus import StateBus

        bus, runner = StateBus(), AsyncMock()
        bus.state["internet_online"] = False
        llm = SimpleNamespace(key_failure_kind=None, is_connected=True)
        with patch.object(voice, "is_online", AsyncMock(side_effect=[False, True] * 50)):
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(voice._watch_gemini(llm, runner, bus), 5)
        runner.cancel.assert_not_awaited()


class TestKeyFailoverInTextBrain(unittest.IsolatedAsyncioTestCase):
    async def test_used_up_key_hands_over_to_the_next(self):
        from types import SimpleNamespace

        from cyno import keys

        tried = []

        def client(api_key):
            def generate_content(**_):
                tried.append(api_key)
                if api_key == "first":
                    raise RuntimeError("429 RESOURCE_EXHAUSTED")
                return SimpleNamespace(text='{"spoken_answer": "The library is open.", "should_learn": false}', usage_metadata=None)

            return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))

        with (
            patch.object(keys, "_keys", ["first", "second"]),
            patch.object(keys, "_active_idx", 0),
            patch.object(keys, "_cooldowns", {}),
            patch.object(keys, "_invalid", set()),
            patch("google.genai.Client", side_effect=client),
        ):
            reply = await HybridBrain()._call_gemini_and_learn("Is the library open?", [], None)
        self.assertEqual(tried, ["first", "second"])
        self.assertEqual(reply.text, "The library is open.")


class TestWakeWordRecovers(unittest.IsolatedAsyncioTestCase):
    async def test_keeps_trying_until_the_model_loads(self):
        from cyno import wake
        from cyno.bus import StateBus

        calls = []

        def load():
            calls.append(1)
            wake._ready = len(calls) >= 3

        bus = StateBus()
        before = wake._ready
        try:
            wake._ready = False
            with (
                patch.object(wake, "_preload_sync", side_effect=load),
                patch.object(wake, "PRELOAD_RETRY_SECS", 0.01),
                patch.object(wake, "load_settings", return_value={"enabled": True}),
            ):
                await asyncio.wait_for(wake.start_preload(bus), 5)
        finally:
            wake._ready = before
        self.assertEqual(len(calls), 3)
        self.assertEqual(bus.state["wake_status"], "LISTENING")


if __name__ == "__main__":
    unittest.main()
