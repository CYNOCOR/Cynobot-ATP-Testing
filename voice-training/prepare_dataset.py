"""Prepare a clean LJSpeech dataset from raw Sri Lankan female voice WAV recordings.

Usage:
    python voice-training/prepare_dataset.py \
        --input-dir voice-training/raw_wavs \
        --output-dir voice-training/dataset \
        --whisper-model distil-large-v3

What it does:
  1. Reads every .wav in --input-dir, converts to 22,050 Hz, 16-bit mono.
  2. Normalizes peak loudness to -3 dB.
  3. Splits on natural pauses (>0.45s silence) into 2.5s - 11.0s clips.
  4. Transcribes each clip with faster-whisper (with Sri Lankan + IIT vocabulary prompt).
  5. Writes LJSpeech-compatible `metadata.csv` (`clip_0001|Transcript text.`) and `wavs/`.

After running, ALWAYS review and fix any minor typos in `metadata.csv` before uploading to Colab!
"""

from __future__ import annotations

import argparse
import wave
from pathlib import Path

import numpy as np

from cyno.stt_lobby import IIT_SRILANKA_PROMPT

TARGET_SR = 22050


def read_wav_mono_float(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValueError(f"{path}: expected 16-bit PCM WAV (got {sw * 8}-bit)")
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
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
    max_clip_secs: float = 11.0,
    pad_secs: float = 0.12,
) -> list[np.ndarray]:
    frame = int(sr * 0.02)  # 20 ms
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


def write_wav_pcm16(path: Path, arr: np.ndarray, sr: int = TARGET_SR):
    pcm = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)


def main():
    parser = argparse.ArgumentParser(description="Prepare Sri Lankan voice dataset for Piper/Matcha TTS")
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--whisper-model", default="distil-large-v3")
    parser.add_argument("--cpu-threads", type=int, default=4)
    args = parser.parse_args()

    wavs_out = args.output_dir / "wavs"
    wavs_out.mkdir(parents=True, exist_ok=True)

    raw_files = sorted(args.input_dir.glob("*.wav"))
    if not raw_files:
        raise SystemExit(f"No .wav files found in {args.input_dir}")

    from faster_whisper import WhisperModel

    print(f"Loading faster-whisper {args.whisper_model} (INT8)...")
    model = WhisperModel(args.whisper_model, device="cpu", compute_type="int8", cpu_threads=args.cpu_threads)

    rows = []
    clip_num = 0
    total_secs = 0.0

    for raw_path in raw_files:
        print(f"Processing {raw_path.name}...")
        arr, sr = read_wav_mono_float(raw_path)
        arr = resample_linear(arr, sr, TARGET_SR)
        arr = normalize_peak(arr, target_db=-3.0)
        clips = slice_on_silence(arr, TARGET_SR)

        for clip in clips:
            clip_num += 1
            clip_id = f"lk_{clip_num:04d}"
            out_wav = wavs_out / f"{clip_id}.wav"
            write_wav_pcm16(out_wav, clip, TARGET_SR)
            total_secs += len(clip) / TARGET_SR

            clip_16k = resample_linear(clip, TARGET_SR, 16000)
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
    print(f"\nDone! Created {len(rows)} clips ({total_secs / 60:.1f} minutes) in {args.output_dir}")
    print(f"Next step: proofread {meta_path}, zip {args.output_dir}, and upload to Google Drive for Colab fine-tuning.")


if __name__ == "__main__":
    main()
