"""Small deterministic audio signals for local tail detection."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np


def detect_audio_tail(wav_path: str | Path, min_silence_seconds: float = 0.8) -> dict:
    result = {"status": "unknown", "terminal_silence_seconds": 0.0,
              "terminal_silence_start_seconds": None, "signals": []}
    if not wav_path:
        return result
    try:
        with wave.open(str(wav_path), "rb") as wav:
            rate = wav.getframerate()
            raw = wav.readframes(wav.getnframes())
        if not raw or rate <= 0:
            return result
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            return result
        frame = max(1, int(rate * 0.05))
        count = samples.size // frame
        rms = np.sqrt(np.mean(samples[:count * frame].reshape(count, frame) ** 2, axis=1) + 1e-12)
        db = 20.0 * np.log10(np.maximum(rms, 1e-6))
        quiet = db < -35.0
        end = len(quiet)
        while end > 0 and quiet[end - 1]:
            end -= 1
        silence = (len(quiet) - end) * 0.05
        result.update({"status": "ok", "terminal_silence_seconds": round(silence, 3),
                       "terminal_silence_start_seconds": round(end * 0.05, 3)})
        if silence >= min_silence_seconds:
            result["signals"].append("terminal_silence")
        return result
    except Exception as exc:
        result["error"] = str(exc)
        return result
