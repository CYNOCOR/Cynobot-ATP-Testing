"""How well does "Hey Cynox" work on real recordings, and what does listening cost?

  python tools/wake_check.py <folder>            check the current settings
  python tools/wake_check.py <folder> --tune     also try other microphone settings and suggest the best

The folder holds 16 kHz mono WAV files. Put the wake word ones in names starting with "yes" and the
others with "no" (Cyno Control > Settings > Lobby recordings saves and labels them this way).
"""

import argparse
import asyncio
import os
import sys
import time
import wave
from pathlib import Path

os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from loguru import logger

logger.remove()

from cyno import wake

CHUNK = int(wake.SAMPLE_RATE * 0.0853) * 2


_heard: dict = {}
_listen = wake.WakeListener._transcribe_and_match


def _remember(self, pcm: bytes):
    """The settings being tried often check the same piece of sound: listen to it only once."""
    key = hash(pcm)
    if key not in _heard:
        _heard[key] = _listen(self, pcm)
    return _heard[key]


def read(path: Path) -> bytes:
    with wave.open(str(path)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (wake.SAMPLE_RATE, 1, 2):
            raise SystemExit(f"{path.name} must be 16 kHz, mono, 16-bit")
        return w.readframes(w.getnframes())


async def heard(pcm: bytes) -> bool:
    ear = wake.WakeListener()
    pcm = bytes(wake.BYTES_PER_SEC // 2) + pcm + bytes(wake.BYTES_PER_SEC)
    for i in range(0, len(pcm), CHUNK):
        if await ear.feed(pcm[i : i + CHUNK]):
            return True
    return False


def score(files: list[tuple[str, bytes]], show: bool = False) -> dict:
    missed, false, cpu, secs = [], [], time.process_time(), sum(len(p) for _, p in files) / wake.BYTES_PER_SEC
    for name, pcm in files:
        got = asyncio.run(heard(pcm))
        if name.lower().startswith("yes") != got:
            (false if got else missed).append(name)
    yes = sum(n.lower().startswith("yes") for n, _ in files)
    out = {"found": yes - len(missed), "of": yes, "false": len(false), "others": len(files) - yes, "cpu": (time.process_time() - cpu) / max(secs, 1)}
    if show:
        print(f"Wake word found {out['found']} of {yes}. Woken by mistake {len(false)} of {out['others']}. {out['cpu']:.2f} s of processor time per second of sound.")
        if missed:
            print("Missed:", ", ".join(missed))
        if false:
            print("By mistake:", ", ".join(false))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--tune", action="store_true")
    a = ap.parse_args()
    files = [(p.name, read(p)) for p in sorted(a.folder.glob("*.wav")) if p.name.lower().startswith(("yes", "no"))]
    if not files:
        raise SystemExit("No WAV files starting with yes or no in that folder.")
    wake._preload_sync()
    if not wake.is_ready():
        raise SystemExit(f"The wake word listener did not load: {wake.ready_error()}")
    now = wake.load_settings()
    score(files, show=True)
    if not a.tune:
        return
    wake.WakeListener._transcribe_and_match = _remember
    best = None
    load = wake.load_settings
    for gate in (0.006, 0.01, 0.015, 0.025, 0.04):
        for vad in (0.5, 0.65, 0.8):
            wake.load_settings = lambda g=gate, v=vad: {**now, "mic_gate": g, "vad_confidence": v}
            r = score(files)
            print(f"  loudness {gate:<6} voice {vad:<5} found {r['found']}/{r['of']}  by mistake {r['false']}/{r['others']}")
            # Waking by mistake annoys more than asking twice. On a tie, stay near what is set now.
            rank = (r["found"] - 2 * r["false"], -abs(gate - now["mic_gate"]) * 10 - abs(vad - now["vad_confidence"]))
            if best is None or rank > best[0]:
                best = (rank, gate, vad)
    wake.load_settings = load
    if (best[1], best[2]) == (now["mic_gate"], now["vad_confidence"]):
        print("The settings you have now are the best for these recordings.")
    else:
        print(f"Best here: loudness {best[1]}, voice {best[2]} (now {now['mic_gate']}, {now['vad_confidence']}). Set them in Cyno Control > Controls > Wake word.")


if __name__ == "__main__":
    main()
