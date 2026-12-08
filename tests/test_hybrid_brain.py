"""Unit tests for Cynobot's hybrid local + Gemini self-learning brain, memory, STT & TTS."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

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
        ):
            reply = asyncio.run(self.brain.answer("What is the IIT library Wi-Fi speed?"))
            self.assertEqual(reply.tier, "tier1_faq")
            self.assertIn("fiber Wi-Fi", reply.text)
            mock_local.assert_not_called()
            mock_gem.assert_not_called()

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

    def test_health_snapshot_fields(self):
        from cyno import voice_mode

        snap = voice_mode.health_snapshot(check_llm=False)
        self.assertIn("ram_free_gb", snap)
        self.assertIn("physical_cores", snap)
        self.assertIn("local_tts_ready", snap)


if __name__ == "__main__":
    unittest.main()
