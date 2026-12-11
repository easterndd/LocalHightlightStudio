"""Exercise the normal isolated ASR path with at most 30 seconds of real speech."""
from __future__ import annotations

import argparse
import json
import subprocess
import tempfile
import wave
from pathlib import Path


def main(args: list[str] | None = None) -> int:
    from app.media.ffmpeg_utils import _ffmpeg_cmd
    from app.media.process_utils import hidden_process_kwargs
    from app.providers.sensevoice import asr_gpu_session, asr_job_language, _transcribe_faster_whisper_sync

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path)
    parser.add_argument("--language", default="auto")
    parser.add_argument("--report", type=Path, required=True)
    options = parser.parse_args(args)
    profile: dict = {}
    session_token = asr_gpu_session.set(profile)
    language_token = asr_job_language.set(options.language)
    try:
        if not options.media.is_file():
            raise FileNotFoundError(options.media)
        with tempfile.TemporaryDirectory(prefix="lhs_asr_selftest_") as directory:
            audio = Path(directory) / "speech.wav"
            extracted = subprocess.run([
                _ffmpeg_cmd(), "-nostdin", "-y", "-v", "error", "-i", str(options.media),
                "-t", "30", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio),
            ], capture_output=True, timeout=120, **hidden_process_kwargs())
            if extracted.returncode:
                raise RuntimeError(extracted.stderr.decode("utf-8", "replace")[-1000:])
            with wave.open(str(audio)) as wav:
                duration = wav.getnframes() / wav.getframerate()
            segments = _transcribe_faster_whisper_sync(audio, duration)
        payload = profile.get("last_result", {})
        passed = bool(segments) and payload.get("gpu_backend") in {"cuda", "rocm"}
        report = {
            "passed": passed, "gpu_backend": payload.get("gpu_backend", ""),
            "device": payload.get("device", ""), "compute_type": payload.get("compute_type", ""),
            "ctranslate2_version": payload.get("ctranslate2_version", ""),
            "language": payload.get("language", ""), "diagnostics": payload.get("diagnostics", {}),
            "segments": [{"start": s.start, "end": s.end, "text": s.text} for s in segments],
            "failed_gpu_precisions": profile.get("cuda", {}).get("failed", {}),
        }
        code = 0 if passed else 3
    except Exception as exc:
        report, code = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}, 2
    finally:
        asr_gpu_session.reset(session_token)
        asr_job_language.reset(language_token)
    options.report.parent.mkdir(parents=True, exist_ok=True)
    options.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
