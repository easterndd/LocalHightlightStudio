"""
音频峰值检测（RMS 能量），用于高光评分。
若 FFmpeg 不可用，则生成合成峰值。
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core.logging import get_logger
from app.media.ffmpeg_utils import extract_audio_wav, ffmpeg_available

logger = get_logger(__name__)


@dataclass
class AudioPeak:
    """音频峰值片段。"""
    start: float
    end: float
    energy: float


async def detect_audio_peaks(video_path: Path, duration_sec: float, chunk_sec: float = 1.0) -> list[AudioPeak]:
    """
    检测音频能量峰值，将视频音频切分为等长片段并计算 RMS 能量。
    若 FFmpeg 不可用，返回模拟数据。
    """
    if not ffmpeg_available():
        return _synthetic_peaks(duration_sec, chunk_sec)

    try:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "audio.wav"
            await extract_audio_wav(video_path, wav_path)

            import wave

            with wave.open(str(wav_path), "rb") as wf:
                sample_rate = wf.getframerate()
                frames = wf.readframes(wf.getnframes())

            audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
            if audio.size == 0:
                return _synthetic_peaks(duration_sec, chunk_sec)

            chunk_size = max(int(sample_rate * chunk_sec), 1)
            peaks = []
            for idx in range(0, len(audio), chunk_size):
                chunk = audio[idx:idx + chunk_size]
                if chunk.size == 0:
                    continue
                rms = float(np.sqrt(np.mean(np.square(chunk))) / 32768.0)
                start = idx / sample_rate
                end = min(start + chunk_sec, duration_sec)
                peaks.append(AudioPeak(start=start, end=end, energy=rms))

            return peaks
    except Exception as e:
        logger.warning("audio_peak_detection_failed", error=str(e))
        return _synthetic_peaks(duration_sec, chunk_sec)


def _synthetic_peaks(duration_sec: float, chunk_sec: float) -> list[AudioPeak]:
    """生成模拟的音频峰值（用于无 FFmpeg 环境）。"""
    peaks = []
    start = 0.0
    while start < duration_sec:
        end = min(start + chunk_sec, duration_sec)
        # 模拟能量，随时间缓慢变化
        energy = 0.35 + 0.25 * (start / max(duration_sec, 1.0) % 1.0)
        peaks.append(AudioPeak(start=start, end=end, energy=energy))
        start = end
    return peaks