"""Questions Cynobot could not answer, so the team can teach it (data/questions.json, on this robot only).

Only the words of the question are kept: no sound, no name, no time of day. Emails and long numbers
are blanked out first, similar questions are counted together, and old ones are dropped.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import date, timedelta
from pathlib import Path

from cyno.files import save_json

PATH = Path(__file__).resolve().parent.parent / "data" / "questions.json"
KEEP_DAYS = 90
MAX_OPEN = 300

# Cynobot said it does not know. Not the same as mishearing, or declining something off limits.
UNKNOWN = re.compile(
    r"\b(front desk|i'?m not (?:quite |entirely )?sure|i (?:really )?(?:don'?t|do not) (?:know|have (?:that|any|the|details|information))|no information (?:on|about))\b",
    re.I,
)
MISHEARD = re.compile(r"\b(didn'?t (?:quite )?(?:catch|hear|understand)|say that again|repeat that)\b", re.I)
# Someone talking about themselves is not a question for the team to answer.
PERSONAL = re.compile(r"\b(my name is|i am called|call me|my (?:number|phone|email|address|id|index|results?|password|health|doctor))\b", re.I)
PRIVATE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\+?\d[\d\s-]{5,}\d")
_SKIP = {"the", "a", "an", "is", "are", "do", "does", "can", "you", "me", "tell", "please", "what", "where", "how", "when", "who", "of", "to", "in", "at", "for", "about", "i", "my", "hey", "cynox", "cynobot", "there", "and", "have", "it", "iit"}
_lock = threading.Lock()


def _words(text: str) -> set[str]:
    return {re.sub(r"s$", "", w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _SKIP}


def _load() -> list[dict]:
    try:
        return json.loads(PATH.read_text(encoding="utf-8")).get("questions", [])
    except (OSError, ValueError, AttributeError):
        return []


def _save(items: list[dict]) -> None:
    oldest = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    items = [q for q in items if q["last"] >= oldest]
    items.sort(key=lambda q: (q["last"], q["count"]), reverse=True)
    save_json(PATH, {"questions": items[:MAX_OPEN]}, private=True)


def not_known(question: str, reply: str) -> bool:
    """Did Cynobot just tell a visitor that it does not know?"""
    return bool(UNKNOWN.search(reply) and not MISHEARD.search(reply) and not PERSONAL.search(question) and len(_words(question)) >= 1 and len(question.split()) >= 3)


def add(question: str) -> dict:
    """Keep a question, or count it again if someone asked nearly the same before."""
    text = PRIVATE.sub("…", " ".join(question.split()))[:200].strip()
    words, today = _words(text), date.today().isoformat()
    with _lock:
        items = _load()
        for q in items:
            other = _words(q["text"])
            if words and other and len(words & other) / len(words | other) >= 0.6:
                q["count"] += 1
                q["last"] = today
                _save(items)
                return q
        new = {"id": max((q["id"] for q in items), default=0) + 1, "text": text, "count": 1, "first": today, "last": today}
        _save([new, *items])
        return new


def remove(question_id: int) -> None:
    """Answered (it is a fact now) or not worth answering."""
    with _lock:
        _save([q for q in _load() if q["id"] != int(question_id)])


def waiting() -> list[dict]:
    """Most asked first."""
    return sorted(_load(), key=lambda q: (q["count"], q["last"]), reverse=True)
