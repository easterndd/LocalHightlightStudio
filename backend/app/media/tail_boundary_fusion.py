"""Fuse local audio/visual evidence into an explicit source boundary."""

from __future__ import annotations

from pathlib import Path

from .tail_audio_detector import detect_audio_tail
from .tail_probe import extract_tail_probe
from .tail_visual_detector import detect_visual_tail


def detect_tail_boundary(
    source_path: str | Path,
    temp_dir: str | Path,
    probe_seconds: float = 30.0,
    enable_sensevoice: bool = True,
    enable_yolo: bool = True,
    enable_clip: bool = True,
) -> dict:
    source = Path(source_path)
    probe = extract_tail_probe(source, temp_dir, probe_seconds)
    if probe.get("status") != "ok":
        return {"source": str(source), "boundary_status": "unresolved", "reason": "probe_failed", "probe": probe}
    audio = detect_audio_tail(probe.get("audio_path", ""))
    visual = detect_visual_tail(probe["video_path"])
    semantic = {"status": "disabled", "signals": []}
    if enable_yolo or enable_clip:
        try:
            from app.providers.yolo_clip import analyze_tail_window
            semantic = analyze_tail_window(
                Path(probe["video_path"]),
                float(probe["probe_end_local_seconds"] - probe["probe_start_local_seconds"]),
                enable_yolo=enable_yolo,
                enable_clip=enable_clip,
            )
        except Exception as exc:
            semantic = {"status": "unknown", "signals": [], "error": str(exc)}

    sensevoice = {"status": "disabled", "signals": []}
    if enable_sensevoice:
        try:
            from app.providers.sensevoice import transcribe_video_sync
            tail_duration = float(probe["probe_end_local_seconds"] - probe["probe_start_local_seconds"])
            segments = transcribe_video_sync(Path(probe["video_path"]), tail_duration, enabled=True)
            last_speech_end = max((float(item.end) for item in segments), default=0.0)
            sensevoice = {
                "status": "ok",
                "last_speech_end_seconds": round(last_speech_end, 3),
                "signals": [],
            }
            if last_speech_end < tail_duration - 1.2:
                sensevoice["signals"].append("sensevoice_speech_end")
        except Exception as exc:
            sensevoice = {"status": "unknown", "signals": [], "error": str(exc)}

    signals = (
        list(audio.get("signals", []))
        + list(visual.get("signals", []))
        + list(semantic.get("signals", []))
        + list(sensevoice.get("signals", []))
    )
    duration = float(probe["probe_end_local_seconds"])
    start = float(probe["probe_start_local_seconds"])
    candidates = []
    if audio.get("terminal_silence_start_seconds") is not None and "terminal_silence" in audio.get("signals", []):
        candidates.append(start + float(audio["terminal_silence_start_seconds"]))
    if visual.get("freeze_start_seconds") is not None:
        candidates.append(start + float(visual["freeze_start_seconds"]))
    if semantic.get("semantic_tail_start_seconds") is not None:
        candidates.append(start + float(semantic["semantic_tail_start_seconds"]))
    speech_end = sensevoice.get("last_speech_end_seconds")
    if speech_end is not None and "sensevoice_speech_end" in sensevoice.get("signals", []):
        speech_candidate = start + float(speech_end)
        # ASR refines an independently detected tail; it does not cut a long
        # dramatic pause by itself.
        if candidates and min(abs(speech_candidate - item) for item in candidates) <= 3.0:
            candidates.append(speech_candidate)
    if candidates:
        body_end = max(0.0, min(candidates))
        # Keep a small lead-in so the tail asset is not cut on the first silent frame.
        tail_start = max(0.0, body_end - 0.20)
        return {"source": str(source), "boundary_status": "reliable" if len(signals) > 1 else "conservative_local",
                "body_end_local_seconds": round(body_end, 3), "tail_asset_start_local_seconds": round(tail_start, 3),
                "tail_visual_start_local_seconds": round(body_end, 3), "tail_end_local_seconds": round(duration, 3),
                "has_tail_ending": True, "tail_type": "+".join(signals), "confidence": 0.85 if len(signals) > 1 else 0.70,
                "reason": "local_ai_tail_fusion", "probe": probe, "audio": audio,
                "visual": visual, "semantic": semantic, "sensevoice": sensevoice}
    if audio.get("status") == "unknown" and visual.get("status") == "unknown":
        return {"source": str(source), "boundary_status": "unresolved", "reason": "detectors_unavailable",
                "probe": probe, "audio": audio, "visual": visual,
                "semantic": semantic, "sensevoice": sensevoice}
    # No evidence in the fixed local window is a valid result, not a failure.
    return {"source": str(source), "boundary_status": "confirmed_no_tail", "body_end_local_seconds": duration,
            "tail_asset_start_local_seconds": duration, "tail_visual_start_local_seconds": duration,
            "tail_end_local_seconds": duration, "has_tail_ending": False, "tail_type": "",
            "confidence": 0.80, "reason": "no_tail_signal_in_local_probe", "probe": probe,
            "audio": audio, "visual": visual, "semantic": semantic,
            "sensevoice": sensevoice}
