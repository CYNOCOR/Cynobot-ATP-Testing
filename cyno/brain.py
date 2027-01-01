"""3-Tier Hybrid Brain Router for Cynobot (Local FAQ -> Local 3B LLM -> Gemini Text + Self-Learn).

Keeps API cost near $0 and works 100% offline when IIT Wi-Fi drops:
  - Tier 1 (score >= 0.88): Instant return from knowledge.json / learned_memory.db (~15 ms).
  - Tier 2 (0.72 <= score < 0.88, or offline): Local llama.cpp server (Qwen2.5-3B-Instruct Q4_K_M)
    synthesizes a warm 1-2 sentence spoken reply from retrieved facts.
  - Tier 3 (score < 0.72 or complex question, when online): Gemini Text API (reusing cyno/keys.py
    key failover pool) returns spoken_answer + structured learnability metadata in ONE call.
    Reusable facts are saved asynchronously into cyno/memory.py so the next visitor gets
    answered locally at $0 cost.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from loguru import logger

from cyno import assistant, games, keys, knowledge
from cyno.memory import (
    TIER1_DIRECT_THRESHOLD,
    TIER2_LOCAL_RAG_THRESHOLD,
    MemoryMatch,
    SemanticMemory,
    memory as default_memory,
)

LOCAL_LLM_URL = os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:8081/v1/chat/completions")
LOCAL_LLM_MODEL = os.getenv("LOCAL_LLM_MODEL", "qwen2.5-3b-instruct")
GEMINI_TEXT_MODEL = os.getenv("GEMINI_TEXT_MODEL", "gemini-2.5-flash")

# Queries that must NEVER be cached/learned (live data, personal info, one-off commands).
_NON_LEARNABLE_RE = re.compile(
    r"\b(what time|current time|today'?s date|weather|temperature|score|news|"
    r"my name is|i am |i'm |remember me|right now|yesterday|tomorrow|joke)\b",
    re.I,
)

# Queries that signal multi-step reasoning or open-ended requests -> prefer Tier 3 if online.
_COMPLEX_HINT_RE = re.compile(
    r"\b(compare|difference between|explain why|how does .* work|write a|code|recommend|"
    r"step by step|pros and cons|calculate|solve)\b",
    re.I,
)

HYBRID_PERSONA = (
    "You are Cynobot (also called Cynox), the friendly female receptionist robot at the "
    "Informatics Institute of Technology (IIT) in Sri Lanka, built by Cynocor. "
    "Always reply in warm, natural, spoken English in 1 or 2 short sentences. "
    "Never use bullet points, markdown, emojis, or special formatting because your reply "
    "will be spoken aloud."
)

GEMINI_JSON_INSTRUCTION = """
Return ONLY a valid JSON object with these exact keys:
{
  "spoken_answer": "Warm, concise 1-2 sentence spoken English reply (no markdown, no bullets, no emojis).",
  "should_learn": true or false,
  "canonical_question": "Clean, standalone version of the question if should_learn is true, else empty string.",
  "category": "iit" or "campus" or "general",
  "ttl_days": 365
}

Rules for should_learn:
- Set should_learn = true ONLY if the answer is a reusable, factual answer useful for future visitors
  (e.g., general knowledge, academic guidance, technology explanations, campus/career info).
- Set should_learn = false for greetings, small talk, jokes, personal info, opinions,
  time-sensitive/live info (time, date, weather, news), or if you said you don't know / ask front desk.
"""


@dataclass
class BrainReply:
    text: str
    tier: str                      # "tier1_faq" | "tier2_local_llm" | "tier3_gemini" | "fallback"
    matched: MemoryMatch | None = None
    learned: bool = False


class HybridBrain:
    """Coordinates Tier 1 (FAQ), Tier 2 (local llama.cpp), and Tier 3 (Gemini + self-learn)."""

    def __init__(
        self,
        mem: SemanticMemory = default_memory,
        local_llm_url: str | None = None,
        local_llm_model: str | None = None,
        gemini_model: str | None = None,
    ):
        self.memory = mem
        self.local_llm_url = local_llm_url or os.getenv("LOCAL_LLM_URL", LOCAL_LLM_URL)
        self.local_llm_model = local_llm_model or os.getenv("LOCAL_LLM_MODEL", LOCAL_LLM_MODEL)
        self.gemini_model = gemini_model or os.getenv("GEMINI_TEXT_MODEL", GEMINI_TEXT_MODEL)

    async def answer(self, user_text: str, history: list[dict] | None = None) -> BrainReply:
        query = (user_text or "").strip()
        if not query:
            return BrainReply(text="", tier="fallback")

        strict = assistant.load()["strict"]
        matches = await asyncio.to_thread(
            self.memory.search, query, 3, strict, True
        )
        top = matches[0] if matches else None
        is_complex = bool(_COMPLEX_HINT_RE.search(query))

        # --- Tier 1: Direct high-confidence FAQ / learned memory hit ---
        if top and top.score >= TIER1_DIRECT_THRESHOLD and not is_complex:
            logger.info(
                f"[Brain Tier 1] Direct {top.source} hit (score={top.score:.2f}): {top.question!r}"
            )
            asyncio.create_task(asyncio.to_thread(self.memory.record_hit, top))
            return BrainReply(text=top.answer, tier="tier1_faq", matched=top)

        # --- Tier 2: Local 3B LLM RAG (medium match, or strict IIT match) ---
        if top and top.score >= TIER2_LOCAL_RAG_THRESHOLD and not is_complex:
            local_reply = await self._call_local_llm(query, matches, history)
            if local_reply:
                logger.info(f"[Brain Tier 2] Local LLM RAG answered (top_score={top.score:.2f})")
                asyncio.create_task(asyncio.to_thread(self.memory.record_hit, top))
                return BrainReply(text=local_reply, tier="tier2_local_llm", matched=top)

        # --- Tier 3: Gemini Text API + automatic self-learning ---
        gemini_reply = await self._call_gemini_and_learn(query, matches, history)
        if gemini_reply is not None:
            return gemini_reply

        # --- Offline / Quota Fallback: Local 3B LLM ---
        local_fallback = await self._call_local_llm(query, matches, history)
        if local_fallback:
            logger.info("[Brain Offline Fallback] Answered via local 3B LLM")
            return BrainReply(text=local_fallback, tier="tier2_local_llm", matched=top)

        if top and top.score >= 0.45:
            return BrainReply(text=top.answer, tier="tier1_faq", matched=top)

        return BrainReply(
            text="I'm not sure about that right now. Please check with the staff at the front desk.",
            tier="fallback",
        )

    def _build_system_prompt(self, matches: list[MemoryMatch], for_gemini: bool = False) -> str:
        facts_lines = []
        for m in matches:
            tag = "Campus KB" if m.source == "kb" else "Learned"
            facts_lines.append(f"- [{tag}] {m.question}: {m.answer}")
        facts_block = "\n".join(facts_lines) if facts_lines else "(No directly matching local facts.)"

        parts = [
            HYBRID_PERSONA,
            f"\nRelevant local facts:\n{facts_block}\n",
            assistant.today(),
            assistant.instructions_block(),
            games.prompt_block(online=for_gemini),
        ]
        if for_gemini:
            parts.append(GEMINI_JSON_INSTRUCTION)
        return "\n".join(p for p in parts if p)

    async def _call_local_llm(
        self,
        query: str,
        matches: list[MemoryMatch],
        history: list[dict] | None,
    ) -> str | None:
        """Call local OpenAI-compatible llama.cpp / Ollama server (non-blocking)."""
        messages = [{"role": "system", "content": self._build_system_prompt(matches, for_gemini=False)}]
        if history:
            messages.extend(history[-4:])
        messages.append({"role": "user", "content": query})

        payload = {
            "model": self.local_llm_model,
            "messages": messages,
            "temperature": assistant.temperature() or 0.3,
            "max_tokens": 110,
            "stream": False,
        }

        def _post() -> str | None:
            req = urllib.request.Request(
                self.local_llm_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=8.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    text = data["choices"][0]["message"]["content"].strip()
                    return _clean_spoken(text)
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, json.JSONDecodeError) as e:
                logger.debug(f"Local LLM unavailable ({e})")
                return None

        return await asyncio.to_thread(_post)

    async def _call_gemini_and_learn(
        self,
        query: str,
        matches: list[MemoryMatch],
        history: list[dict] | None,
    ) -> BrainReply | None:
        """Call Gemini Text API using cyno/keys.py failover pool and async-learn reusable facts."""
        system_prompt = self._build_system_prompt(matches, for_gemini=True)
        hist_text = ""
        if history:
            hist_text = "\n".join(
                f"{m['role'].capitalize()}: {m['content']}" for m in history[-4:]
            )
            hist_text = f"Recent conversation:\n{hist_text}\n\n"
        prompt = f"{hist_text}Visitor question: {query}"

        def _invoke(key_idx: int, api_key: str) -> str:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=self.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=assistant.temperature() or 0.4,
                    response_mime_type="application/json",
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            if usage:
                keys.record_tokens(
                    key_idx,
                    int(getattr(usage, "prompt_token_count", 0) or 0),
                    int(getattr(usage, "candidates_token_count", 0) or 0),
                )
            return resp.text or ""

        raw = None
        for _ in range(max(1, keys.count())):   # a used-up key hands over to the next one
            picked = keys.pick_key()
            if picked is None:
                return None
            try:
                raw = await asyncio.to_thread(_invoke, *picked)
                break
            except Exception as e:
                logger.warning(f"[Brain Tier 3] Gemini text call failed: {e}")
                kind = keys.classify_error(e)
                if kind is None or not keys.mark_failed(picked[0], kind, str(e)):
                    return None
        if raw is None:
            return None

        parsed = _parse_gemini_json(raw)
        spoken = _clean_spoken(parsed.get("spoken_answer") or raw)
        if not spoken:
            return None

        should_learn = (
            bool(parsed.get("should_learn"))
            and not _NON_LEARNABLE_RE.search(query)
            and not knowledge.DECLINE.search(spoken)
            and len(spoken.split()) >= 5
        )
        canonical_q = (parsed.get("canonical_question") or query).strip()
        category = str(parsed.get("category") or "general").strip().lower()
        ttl_days = int(parsed.get("ttl_days") or 365)

        if should_learn:
            async def _bg_learn():
                try:
                    await asyncio.to_thread(
                        self.memory.learn,
                        canonical_q,
                        spoken,
                        category,
                        ttl_days,
                        query,
                    )
                except Exception as exc:
                    logger.warning(f"Background self-learn failed: {exc}")

            asyncio.create_task(_bg_learn())

        logger.info(f"[Brain Tier 3] Gemini answered (should_learn={should_learn})")
        return BrainReply(
            text=spoken,
            tier="tier3_gemini",
            matched=matches[0] if matches else None,
            learned=should_learn,
        )


def _parse_gemini_json(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {"spoken_answer": text}
    except json.JSONDecodeError:
        return {"spoken_answer": text, "should_learn": False}


def _clean_spoken(text: str) -> str:
    text = re.sub(r"[*_`#]+", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


# Shared singleton
brain = HybridBrain()
