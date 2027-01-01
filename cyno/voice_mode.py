"""Runtime Voice Engine mode & live-demo safety switch (data/voice_mode.json).

Allows instant switching between:
  - ``hybrid``: Local Sri Lankan female TTS + Lobby STT + Local Qwen2.5-3B + Gemini fallback & self-learn
  - ``gemini_live``: Current Gemini Live API-only approach (1-click Demo Rescue, zero restart needed)

Includes optional automatic CPU/RAM throttling rescue so a live demo never stalls.
"""

from __future__ import annotations

import gc
import json
import os
import urllib.request
from pathlib import Path

import psutil
from loguru import logger

MODE_PATH = Path(__file__).resolve().parent.parent / "data" / "voice_mode.json"

DEFAULTS = {
    "mode": "hybrid",                 # "hybrid" | "gemini_live"
    "auto_rescue_to_gemini_live": True,
    "min_free_ram_gb": 2.0,           # Protect your 2 GB spare RAM headroom
    "max_cpu_percent": 92.0,          # Rescue to Gemini Live if CPU is pegged
}


def load() -> dict:
    try:
        raw = json.loads(MODE_PATH.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        raw = {}
    env_mode = os.getenv("VOICE_PIPELINE_MODE", "").strip().lower()
    out = dict(DEFAULTS)
    if env_mode in ("hybrid", "gemini_live"):
        out["mode"] = env_mode
    for k in DEFAULTS:
        if k in raw:
            out[k] = raw[k]
    if out["mode"] not in ("hybrid", "gemini_live"):
        out["mode"] = "hybrid"
    return out


def save(
    mode: str | None = None,
    auto_rescue_to_gemini_live: bool | None = None,
    min_free_ram_gb: float | None = None,
    max_cpu_percent: float | None = None,
) -> dict:
    cfg = load()
    prev_mode = cfg["mode"]
    if mode is not None:
        m = str(mode).strip().lower()
        if m not in ("hybrid", "gemini_live"):
            raise ValueError("mode must be 'hybrid' or 'gemini_live'")
        cfg["mode"] = m
    if auto_rescue_to_gemini_live is not None:
        cfg["auto_rescue_to_gemini_live"] = bool(auto_rescue_to_gemini_live)
    if min_free_ram_gb is not None:
        cfg["min_free_ram_gb"] = max(0.5, float(min_free_ram_gb))
    if max_cpu_percent is not None:
        cfg["max_cpu_percent"] = min(99.0, max(50.0, float(max_cpu_percent)))

    MODE_PATH.parent.mkdir(parents=True, exist_ok=True)
    MODE_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")

    # If user switched to Gemini Live Only, release heavy local models to free RAM immediately.
    if prev_mode == "hybrid" and cfg["mode"] == "gemini_live":
        release_local_models()

    return cfg


def release_local_models():
    """Unload heavy local STT/TTS models from RAM when switching to Gemini Live Only."""
    try:
        from cyno.stt_lobby import lobby_transcriber
        from cyno.tts_local import local_tts

        lobby_transcriber.unload()
        local_tts.unload()
        gc.collect()
        logger.info("Released local STT/TTS models from RAM")
    except Exception as e:
        logger.debug(f"Model unload skipped: {e}")


def _local_llm_reachable(timeout: float = 0.4) -> bool:
    url = os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:8081/v1/chat/completions")
    health_url = url.split("/v1/")[0] + "/health"
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def health_snapshot(check_llm: bool = False) -> dict:
    """Live system + hybrid stack health for Cyno Control and auto-rescue decisions."""
    from cyno.tts_local import local_tts

    cfg = load()
    vm = psutil.virtual_memory()
    avail_gb = round(vm.available / (1024 ** 3), 2)
    total_gb = round(vm.total / (1024 ** 3), 2)
    used_gb = round((vm.total - vm.available) / (1024 ** 3), 2)
    cpu_pct = round(psutil.cpu_percent(interval=None), 1)
    phys_cores = psutil.cpu_count(logical=False) or os.cpu_count() or 4

    out = {
        **cfg,
        "ram_total_gb": total_gb,
        "ram_used_gb": used_gb,
        "ram_free_gb": avail_gb,
        "ram_ok": avail_gb >= float(cfg["min_free_ram_gb"]),
        "cpu_percent": cpu_pct,
        "physical_cores": phys_cores,
        "local_tts_ready": local_tts.is_model_available(),
        "local_tts_model": str(local_tts.model_path.name),
    }
    if check_llm:
        out["local_llm_online"] = _local_llm_reachable()
    return out


def resolve_session_mode(gemini_available: bool) -> tuple[str, str]:
    """Decide whether this voice session runs 'hybrid' or 'gemini_live'.

    Returns (chosen_mode, reason).
    """
    from cyno.tts_local import local_tts

    cfg = load()
    desired = cfg["mode"]

    if desired == "gemini_live":
        if gemini_available:
            return "gemini_live", "manual_gemini_live"
        if local_tts.is_model_available():
            return "hybrid", "offline_fallback_to_hybrid"
        return "gemini_live", "manual_gemini_live_offline"

    # Hybrid without its voice model would listen and never answer. Use Gemini Live instead; if that
    # is down too, run_voice_session tells the visitor why Cynobot can't talk.
    if not local_tts.is_model_available():
        logger.warning("Hybrid mode selected, but the local voice model is not installed -> using Gemini Live")
        return "gemini_live", "auto_rescue_missing_tts" if gemini_available else "no_voice_available"

    # Desired == "hybrid": check auto-rescue conditions if Gemini Live is available.
    if cfg.get("auto_rescue_to_gemini_live", True) and gemini_available:
        vm = psutil.virtual_memory()
        free_gb = vm.available / (1024 ** 3)
        if free_gb < float(cfg["min_free_ram_gb"]):
            logger.warning(
                f"Low free RAM ({free_gb:.2f} GB < {cfg['min_free_ram_gb']} GB) -> "
                "auto-rescuing to Gemini Live"
            )
            release_local_models()
            return "gemini_live", "auto_rescue_low_ram"

        cpu_pct = psutil.cpu_percent(interval=None)
        if cpu_pct >= float(cfg["max_cpu_percent"]):
            logger.warning(
                f"High CPU load ({cpu_pct:.0f}% >= {cfg['max_cpu_percent']}%) -> "
                "auto-rescuing to Gemini Live"
            )
            return "gemini_live", "auto_rescue_high_cpu"

    return "hybrid", "hybrid_active"
