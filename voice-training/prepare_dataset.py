"""Future-proof dataset builder from 48 kHz 24-bit/16-bit master WAVs ("Record Once, Reuse Forever").

Usage:
    # For Piper / Matcha-TTS (22,050 Hz):
    python voice-training/prepare_dataset.py \
        --input-dir voice-training/masters_48k \
        --output-dir voice-training/dataset_22k \
        --profile piper

    # For future Next-Gen models (Qwen3-TTS / Chatterbox / F5-TTS / StyleTTS2 at 24,000 Hz):
    python voice-training/prepare_dataset.py \
        --input-dir voice-training/masters_48k \
        --output-dir voice-training/dataset_24k \
        --profile nextgen

Features:
  - Never modifies your original 48 kHz 24-bit master recordings.
  - Supports 16-bit AND 24-bit PCM WAV natively (zero extra audio library required).
  - Normalizes peak loudness to -3 dB, slices on natural pauses (2.0s - 11.5s).
  - Auto-exports `golden_reference_24k.wav` (10-15s studio reference for zero-shot models).
  - Auto-transcribes every clip with `faster-whisper` using the IIT + Sri Lankan prompt.
"""

from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

from cyno.stt_lobby import IIT_SRILANKA_PROMPT

PROFILE_SR = {
    "piper": 22050,
    "matcha": 22050,
    "nextgen": 24000,   # Qwen3-TTS, Chatterbox, F5-TTS, StyleTTS2, Kokoro
}


def read_wav_mono_float(path: Path) -> tuple[np.ndarray, int]:
    """Read 16-bit or 24-bit PCM WAV into float32 mono [-1.0, 1.0]."""
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())

    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 3:
        # Unpack 24-bit little-endian signed integers cleanly in NumPy.
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        ints = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        ints = np.where(ints >= 0x800000, ints - 0x1000000, ints)
        arr = ints.astype(np.float32) / 8388608.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"{path}: unsupported PCM sample width {sw * 8}-bit")

    if ch > 1:
        arr = arr.reshape(-1, ch).mean(axis=1)
    return arr, sr


def resample_linear(arr: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr:
        return arr
    n_out = int(round(len(arr) * dst_sr / src_sr))
    return np.interp(
        np.linspace(0, len(arr) - 1, n_out),
        np.arange(len(arr)),
        arr,
    ).astype(np.float32)


def normalize_peak(arr: np.ndarray, target_db: float = -3.0) -> np.ndarray:
    peak = float(np.max(np.abs(arr))) if len(arr) else 0.0
    if peak < 1e-6:
        return arr
    target = 10.0 ** (target_db / 20.0)
    return np.clip(arr * (target / peak), -1.0, 1.0)


def slice_on_silence(
    arr: np.ndarray,
    sr: int,
    rms_thresh: float = 0.012,
    min_silence_secs: float = 0.45,
    min_clip_secs: float = 2.0,
    max_clip_secs: float = 11.5,
    pad_secs: float = 0.12,
) -> list[np.ndarray]:
    frame = int(sr * 0.02)
    hop = frame
    energies = [
        float(np.sqrt(np.mean(arr[i : i + frame] ** 2)))
        for i in range(0, len(arr) - frame, hop)
    ]
    min_sil_frames = int(min_silence_secs / 0.02)
    pad_samples = int(pad_secs * sr)

    clips: list[np.ndarray] = []
    start_f = None
    sil_count = 0

    for idx, e in enumerate(energies):
        if e >= rms_thresh:
            if start_f is None:
                start_f = idx
            sil_count = 0
        elif start_f is not None:
            sil_count += 1
            if sil_count >= min_sil_frames:
                end_f = idx - sil_count + 1
                s = max(0, start_f * hop - pad_samples)
                t = min(len(arr), end_f * hop + pad_samples)
                dur = (t - s) / sr
                if min_clip_secs <= dur <= max_clip_secs:
                    clips.append(arr[s:t])
                start_f = None
                sil_count = 0

    if start_f is not None:
        s = max(0, start_f * hop - pad_samples)
        t = len(arr)
        dur = (t - s) / sr
        if min_clip_secs <= dur <= max_clip_secs:
            clips.append(arr[s:t])

    return clips


def write_wav_pcm16(path: Path, arr: np.ndarray, sr: int):
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)


def main():
    parser = argparse.ArgumentParser(description="Build future-proof TTS dataset from 48 kHz master WAVs")
    parser.add_argument("--input-dir", type=Path, required=True, help="Folder of untouched master WAVs")
    parser.add_argument("--output-dir", type=Path, required=True, help="Destination dataset folder")
    parser.add_argument("--profile", choices=list(PROFILE_SR), default="piper")
    parser.add_argument("--target-sr", type=int, default=None, help="Override target sample rate")
    parser.add_argument("--whisper-model", default="distil-large-v3")
    parser.add_argument("--cpu-threads", type=int, default=4)
    args = parser.parse_args()

    target_sr = args.target_sr or PROFILE_SR[args.profile]
    wavs_out = args.output_dir / "wavs"
    wavs_out.mkdir(parents=True, exist_ok=True)

    raw_files = sorted(args.input_dir.glob("*.wav"))
    if not raw_files:
        raise SystemExit(f"No .wav files found in {args.input_dir}")

    from faster_whisper import WhisperModel

    print(f"Profile={args.profile} ({target_sr} Hz) | Loading faster-whisper {args.whisper_model} (INT8)...")
    model = WhisperModel(args.whisper_model, device="cpu", compute_type="int8", cpu_threads=args.cpu_threads)

    rows = []
    clip_num = 0
    total_secs = 0.0
    golden_saved = False

    for raw_path in raw_files:
        print(f"Processing {raw_path.name}...")
        arr, sr = read_wav_mono_float(raw_path)
        arr_norm = normalize_peak(arr, target_db=-3.0)

        # If this is the dedicated Golden Reference take, export a crisp 24 kHz zero-shot reference too!
        if "golden" in raw_path.stem.lower() and not golden_saved:
            ref_24k = resample_linear(arr_norm, sr, 24000)
            write_wav_pcm16(args.output_dir / "golden_reference_24k.wav", ref_24k, 24000)
            golden_saved = True
            print(f"  -> Exported zero-shot golden_reference_24k.wav ({len(ref_24k)/24000:.1f}s)")

        arr_out = resample_linear(arr_norm, sr, target_sr)
        clips = slice_on_silence(arr_out, target_sr)

        for clip in clips:
            clip_num += 1
            clip_id = f"lk_{clip_num:04d}"
            out_wav = wavs_out / f"{clip_id}.wav"
            write_wav_pcm16(out_wav, clip, target_sr)
            total_secs += len(clip) / target_sr

            clip_16k = resample_linear(clip, target_sr, 16000)
            segs, _ = model.transcribe(
                clip_16k,
                language="en",
                beam_size=3,
                initial_prompt=IIT_SRILANKA_PROMPT,
            )
            text = " ".join(s.text.strip() for s in segs if s.text.strip()).strip()
            if text:
                rows.append(f"{clip_id}|{text}")

    meta_path = args.output_dir / "metadata.csv"
    meta_path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"\nDone! Created {len(rows)} clips ({total_secs / 60:.1f} mins) at {target_sr} Hz in {args.output_dir}")
    print(f"Next: proofread {meta_path}, zip {args.output_dir}, and keep {args.input_dir} backed up forever!")


if __name__ == "__main__":
    main()
