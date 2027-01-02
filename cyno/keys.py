"""Gemini API key pool with automatic quota failover and daily token tracking.

Keys are stored only in .env (gitignored):
  GOOGLE_API_KEY=<primary key>
  GOOGLE_API_KEYS=<backup key 2>,<backup key 3>,...

When any key hits a Gemini quota / rate-limit error (429 / RESOURCE_EXHAUSTED),
it is placed on cooldown and Cyno automatically switches to the next healthy key.
Per-key daily usage (sessions, turns, tokens) is persisted in data/usage.json
using only a short hash/hint — raw API keys are never logged or written to JSON.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

from cyno.files import save_json

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / ".env"
USAGE_PATH = ROOT / "data" / "usage.json"

QUOTA_COOLDOWN_SECS = 60 * 60  # retry an exhausted free-tier key after 1 hour (or manual reset)

_QUOTA_ERR_RE = re.compile(
    r"(?:429|resource[_\s-]?exhausted|quota|rate[_\s-]?limit|too many requests|exceeded your current quota|billing)",
    re.I,
)
_AUTH_ERR_RE = re.compile(
    r"(?:401|403|api[_\s-]?key[_\s-]?invalid|invalid api key|api key (?:is )?(?:not valid|expired|not found)|permission[_\s-]?denied|unauthenticated)",
    re.I,
)

_lock = threading.Lock()
_keys: list[str] = []
_active_idx: int = 0
_cooldowns: dict[str, float] = {}  # key_id -> monotonic timestamp until usable again
_invalid: set[str] = set()  # key_id marked invalid
_reasons: dict[str, str] = {}  # key_id -> last error summary
_switches_today: int = 0


_key_id_cache: dict[str, str] = {}
_usage_cache: dict | None = None
_usage_sig: tuple[int, int] | None = None


def _key_id(key: str) -> str:
    kid = _key_id_cache.get(key)
    if kid is None:
        kid = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
        _key_id_cache[key] = kid
    return kid


def _key_hint(key: str) -> str:
    return f"…{key[-4:]}" if len(key) >= 8 else "…"


def _parse_keys_from_env() -> list[str]:
    raw: list[str] = []
    primary = (os.getenv("GOOGLE_API_KEY") or "").strip()
    if primary:
        raw.append(primary)
    extras = (os.getenv("GOOGLE_API_KEYS") or "").strip()
    if extras:
        for part in re.split(r"[\s,;]+", extras):
            k = part.strip()
            if k:
                raw.append(k)
    # Deduplicate while preserving order.
    seen: set[str] = set()
    out: list[str] = []
    for k in raw:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def reload_from_env() -> list[str]:
    """Re-read .env and refresh the in-memory key pool (hot-reload without server restart)."""
    global _keys, _active_idx
    if ENV_PATH.is_file():
        load_dotenv(ENV_PATH, override=True)
    with _lock:
        old_active = _keys[_active_idx] if 0 <= _active_idx < len(_keys) else None
        _keys = _parse_keys_from_env()
        if old_active and old_active in _keys:
            _active_idx = _keys.index(old_active)
        else:
            _active_idx = 0
        # Drop stale cooldown/invalid entries for removed keys.
        valid_ids = {_key_id(k) for k in _keys}
        for kid in list(_cooldowns):
            if kid not in valid_ids:
                _cooldowns.pop(kid, None)
        _invalid.intersection_update(valid_ids)
        return list(_keys)


def _ensure_loaded():
    if not _keys:
        reload_from_env()


def count() -> int:
    _ensure_loaded()
    with _lock:
        return len(_keys)


def has_any_key() -> bool:
    return count() > 0


def _is_healthy_locked(key: str, now: float) -> bool:
    kid = _key_id(key)
    if kid in _invalid:
        return False
    until = _cooldowns.get(kid, 0.0)
    if until > now:
        return False
    if until and until <= now:
        _cooldowns.pop(kid, None)
        _reasons.pop(kid, None)
    return True


def pick_key() -> tuple[int, str] | None:
    """Return (index, api_key) for the best available healthy key, or None if all are exhausted/missing."""
    global _active_idx
    _ensure_loaded()
    now = time.monotonic()
    with _lock:
        if not _keys:
            return None
        n = len(_keys)
        for offset in range(n):
            idx = (_active_idx + offset) % n
            if _is_healthy_locked(_keys[idx], now):
                _active_idx = idx
                return idx, _keys[idx]
        return None


def classify_error(err: Exception | str) -> str | None:
    """Return 'quota', 'invalid', or None if not a key-level error."""
    msg = str(err or "")
    if _QUOTA_ERR_RE.search(msg):
        return "quota"
    if _AUTH_ERR_RE.search(msg):
        return "invalid"
    return None


def mark_failed(index: int, kind: str, reason: str = "") -> bool:
    """Mark key `index` as quota-exhausted or invalid and advance to next key.

    Returns True if another healthy backup key is available immediately.
    """
    global _active_idx, _switches_today
    _ensure_loaded()
    now = time.monotonic()
    with _lock:
        if not (0 <= index < len(_keys)):
            return False
        key = _keys[index]
        kid = _key_id(key)
        hint = _key_hint(key)
        if kind == "invalid":
            _invalid.add(kid)
            _reasons[kid] = reason[:140] or "Invalid API key"
            logger.error(f"Gemini Key #{index + 1} ({hint}) is invalid: {_reasons[kid]}")
        else:
            _cooldowns[kid] = now + QUOTA_COOLDOWN_SECS
            _reasons[kid] = reason[:140] or "Quota / rate limit reached"
            logger.warning(f"Gemini Key #{index + 1} ({hint}) hit quota/rate limit: {_reasons[kid]}")

        # Try to rotate to the next healthy key.
        n = len(_keys)
        for offset in range(1, n):
            nxt = (index + offset) % n
            if _is_healthy_locked(_keys[nxt], now):
                _active_idx = nxt
                _switches_today += 1
                logger.info(f"Switched to backup Gemini Key #{nxt + 1} ({_key_hint(_keys[nxt])})")
                return True
        logger.error("All configured Gemini API keys are currently exhausted or invalid")
        return False


def reset_cooldowns():
    """Clear all quota cooldowns and invalid flags (e.g., after daily reset or operator override)."""
    global _active_idx
    with _lock:
        _cooldowns.clear()
        _invalid.clear()
        _reasons.clear()
        _active_idx = 0
    logger.info("Cleared all Gemini API key cooldowns")


# ---- Daily token & session usage persistence (data/usage.json) -----------------------


def _usage_file_sig() -> tuple[int, int] | None:
    try:
        st = USAGE_PATH.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _load_usage_file() -> dict:
    global _usage_cache, _usage_sig
    today = date.today().isoformat()
    sig = _usage_file_sig()
    if _usage_cache is not None and _usage_cache.get("date") == today and sig == _usage_sig:
        return _usage_cache
    try:
        data = json.loads(USAGE_PATH.read_text(encoding="utf-8"))
        if data.get("date") == today:
            _usage_cache = data
            _usage_sig = sig
            return data
    except (OSError, ValueError):
        pass
    fresh = {"date": today, "total_sessions": 0, "total_turns": 0, "total_tokens": 0, "keys": {}}
    _usage_cache = fresh
    _usage_sig = sig
    return fresh


def _save_usage_file(data: dict):
    global _usage_cache, _usage_sig
    try:
        USAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        save_json(USAGE_PATH, data)
        _usage_cache = data
        _usage_sig = _usage_file_sig()
    except OSError:
        pass


def record_session(index: int):
    _ensure_loaded()
    with _lock:
        if not (0 <= index < len(_keys)):
            return
        kid = _key_id(_keys[index])
        hint = _key_hint(_keys[index])
        data = _load_usage_file()
        data["total_sessions"] = int(data.get("total_sessions", 0)) + 1
        entry = data["keys"].setdefault(kid, {"hint": hint, "sessions": 0, "turns": 0, "tokens": 0})
        entry["hint"] = hint
        entry["sessions"] = int(entry.get("sessions", 0)) + 1
        _save_usage_file(data)


def record_tokens(index: int, prompt_tokens: int = 0, response_tokens: int = 0, total_tokens: int = 0):
    _ensure_loaded()
    added = int(total_tokens or (int(prompt_tokens or 0) + int(response_tokens or 0)))
    if added <= 0:
        return
    with _lock:
        if not (0 <= index < len(_keys)):
            return
        kid = _key_id(_keys[index])
        hint = _key_hint(_keys[index])
        data = _load_usage_file()
        data["total_turns"] = int(data.get("total_turns", 0)) + 1
        data["total_tokens"] = int(data.get("total_tokens", 0)) + added
        entry = data["keys"].setdefault(kid, {"hint": hint, "sessions": 0, "turns": 0, "tokens": 0})
        entry["hint"] = hint
        entry["turns"] = int(entry.get("turns", 0)) + 1
        entry["tokens"] = int(entry.get("tokens", 0)) + added
        _save_usage_file(data)


def status_snapshot() -> dict:
    """Safe status summary for Cyno Control (never includes raw API keys)."""
    _ensure_loaded()
    now = time.monotonic()
    with _lock:
        usage = _load_usage_file()
        items = []
        healthy_count = 0
        for idx, k in enumerate(_keys):
            kid = _key_id(k)
            u = usage.get("keys", {}).get(kid, {})
            if kid in _invalid:
                st = "invalid"
                cooldown_s = 0
            elif _cooldowns.get(kid, 0.0) > now:
                st = "exhausted"
                cooldown_s = int(_cooldowns[kid] - now)
            else:
                st = "active" if idx == _active_idx else "ready"
                cooldown_s = 0
                healthy_count += 1
            items.append(
                {
                    "index": idx,
                    "label": f"Key #{idx + 1}",
                    "primary": idx == 0,
                    "hint": _key_hint(k),
                    "status": st,
                    "cooldown_s": cooldown_s,
                    "reason": _reasons.get(kid, ""),
                    "sessions": int(u.get("sessions", 0)),
                    "turns": int(u.get("turns", 0)),
                    "tokens": int(u.get("tokens", 0)),
                }
            )
        return {
            "total": len(_keys),
            "healthy": healthy_count,
            "active_index": _active_idx if _keys else None,
            "switches_today": _switches_today,
            "usage_today": {
                "date": usage.get("date"),
                "sessions": int(usage.get("total_sessions", 0)),
                "turns": int(usage.get("total_turns", 0)),
                "tokens": int(usage.get("total_tokens", 0)),
            },
            "keys": items,
        }
