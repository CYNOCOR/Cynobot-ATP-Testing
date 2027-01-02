"""Runtime counters for the control app (served at /api/stats), and a small total per day kept in
data/stats_daily.json so a change can be judged against the days before it. Counts only: nothing
anyone said. Written once at the end of each conversation."""

import json
import threading
import time
from collections import deque
from datetime import date
from pathlib import Path

from cyno.files import save_json

DAILY_PATH = Path(__file__).resolve().parent.parent / "data" / "stats_daily.json"
KEEP_DAYS = 120
STEP = 0.25  # delays are kept as "how many took about this long", which is enough for a median
_lock = threading.Lock()


def _read_daily() -> dict:
    try:
        return json.loads(DAILY_PATH.read_text(encoding="utf-8")).get("days", {})
    except (OSError, ValueError, AttributeError):
        return {}


def _typical(spread: dict, part: float = 0.5) -> float | None:
    """The delay that this part of them stayed under (0.5 = median)."""
    total, seen = sum(spread.values()), 0
    for step in sorted(spread, key=float):
        seen += spread[step]
        if seen >= total * part:
            return float(step)
    return None


def daily(days: int = 14) -> list[dict]:
    """The last days that had any conversations, newest first."""
    out = []
    for day, d in sorted(_read_daily().items(), reverse=True)[:days]:
        reply, ready = d.get("reply", {}), d.get("ready", {})
        out.append({
            "day": day, **{k: d.get(k, 0) for k in ("sessions", "questions", "wakes", "unanswered", "other_language")},
            "reply_s": _typical(reply), "reply_slow_s": _typical(reply, 0.9), "ready_s": _typical(ready),
        })
    return out


class Stats:
    def __init__(self):
        self.started_at = time.time()
        self.sessions = 0
        self.wake_triggers = 0  # conversations started by wake word ("Cynox" / "Cynobot")
        self.reconnects = 0  # sessions ended by the Gemini watchdog
        self.idle_ends = 0  # sessions ended because the visitor walked away
        self.turns = 0  # visitor questions heard
        self.kb_lookups = 0
        self.unanswered = 0  # questions Cynobot said it doesn't know
        self.other_language = 0  # visitors told that Sinhala and Tamil are coming soon
        self._day = self._empty()  # not yet added to the file
        self._asked_at: float | None = None  # when this conversation was asked for
        self.session_started_at: float | None = None
        self.session_mode: str | None = None
        self._heard_at: float | None = None
        self._delays = deque(maxlen=20)  # seconds from visitor transcript to Cyno speaking

    def session_start(self, mode: str = "ONLINE"):
        self.sessions += 1
        self._day["sessions"] += 1
        self.session_started_at, self.session_mode = time.time(), mode

    def session_end(self):
        self.session_started_at, self.session_mode, self._heard_at = None, None, None
        self._save_day()

    @staticmethod
    def _empty() -> dict:
        return {"sessions": 0, "questions": 0, "wakes": 0, "unanswered": 0, "other_language": 0, "reply": {}, "ready": {}}

    def asked(self, by_wake: bool):
        """The wake word was heard, or "Tap to talk" was pressed: time how long until Gemini is listening."""
        self._asked_at = time.time()
        if by_wake:
            self.wake_triggers += 1
            self._day["wakes"] += 1

    def ready(self):
        if self._asked_at is not None and time.time() - self._asked_at < 30:
            self._add("ready", time.time() - self._asked_at)
        self._asked_at = None

    def _add(self, kind: str, secs: float):
        step = str(round(round(secs / STEP) * STEP, 2))
        self._day[kind][step] = self._day[kind].get(step, 0) + 1

    def _save_day(self):
        """Add what happened since the last save to today's totals."""
        new, self._day = self._day, self._empty()
        if not any(new.values()):
            return
        try:
            with _lock:
                days = _read_daily()
                today = days.setdefault(date.today().isoformat(), self._empty())
                for k, v in new.items():
                    if isinstance(v, dict):
                        spread = today.setdefault(k, {})
                        for step, n in v.items():
                            spread[step] = spread.get(step, 0) + n
                    else:
                        today[k] = today.get(k, 0) + v
                for old in sorted(days)[:-KEEP_DAYS]:
                    del days[old]
                save_json(DAILY_PATH, {"days": days})
        except OSError:
            pass

    def heard(self):
        """Visitor speech transcribed; start timing the reply (first transcript piece of a turn)."""
        if self._heard_at is None:
            self.turns += 1
            self._day["questions"] += 1
            self._heard_at = time.time()

    def bot_started(self):
        if self._heard_at is not None:
            self._delays.append(time.time() - self._heard_at)
            self._add("reply", time.time() - self._heard_at)
            self._heard_at = None

    def not_known(self):
        self.unanswered += 1
        self._day["unanswered"] += 1

    def other_language_asked(self):
        self.other_language += 1
        self._day["other_language"] += 1

    def snapshot(self) -> dict:
        now = time.time()
        delays = list(self._delays)
        return {
            "uptime_s": round(now - self.started_at),
            "sessions": self.sessions,
            "wake_triggers": self.wake_triggers,
            "reconnects": self.reconnects,
            "idle_ends": self.idle_ends,
            "turns": self.turns,
            "kb_lookups": self.kb_lookups,
            "unanswered": self.unanswered,
            "session_mode": self.session_mode,
            "session_s": round(now - self.session_started_at) if self.session_started_at else None,
            "last_delay_s": round(delays[-1], 2) if delays else None,
            "avg_delay_s": round(sum(delays) / len(delays), 2) if delays else None,
        }


stats = Stats()
