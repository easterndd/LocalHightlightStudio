"""Fuse local audio/visual evidence into an explicit source boundary."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path

from .tail_audio_detector import detect_audio_tail
from .tail_probe import extract_tail_probe
from .tail_scene_detector import detect_tail_scene
from .tail_visual_detector import detect_visual_tail


def _fuse_boundary_candidates(candidates: list[dict], probe_start: float, probe_end: float) -> dict | None:
    """Choose a boundary from temporally corroborating, independent signals."""
    usable = [
        item for item in candidates
        if item.get("time") is not None and probe_start <= float(item["time"]) <= probe_end - 0.5
    ]
    if not usable:
        return None

    best = None
    for anchor in usable:
        nearby = [item for item in usable if abs(float(item["time"]) - float(anchor["time"])) <= 3.0]
        by_family = {}
        for item in nearby:
            family = str(item["family"])
            if family not in by_family or float(item["weight"]) > float(by_family[family]["weight"]):
                by_family[family] = item
        evidence = list(by_family.values())
        score = sum(float(item["weight"]) for item in evidence)
        families = len(by_family)
        # Start the tail at the earliest corroborating candidate so a cut into
        # an end card is not lost when a black/silence signal appears later.
        body_end = min(float(item["time"]) for item in evidence)
        candidate = {"score": score, "families": families, "body_end": body_end, "evidence": evidence}
        if best is None or (score, families, -body_end) > (best["score"], best["families"], -best["body_end"]):
            best = candidate

    if best is None:
        return None
    if best["families"] >= 2 and best["score"] >= 0.65:
        status, confidence = "reliable", min(0.95, 0.55 + best["score"] * 0.25)
    elif best["score"] >= 0.35:
        status, confidence = "conservative_local", min(0.70, 0.30 + best["score"] * 0.35)
    else:
        return None
    return {
        "boundary_status": status,
        "body_end_local_seconds": round(best["body_end"], 3),
        "confidence": round(confidence, 3),
        "evidence": [
            {"signal": item["signal"], "family": item["family"], "time": round(float(item["time"]), 3), "weight": item["weight"]}
            for item in best["evidence"]
        ],
    }


def _detect_tail_speech(audio_path: Path, duration: float) -> dict:
    try:
        from app.providers.sensevoice import transcribe_video_sync

        segments = transcribe_video_sync(audio_path, duration, enabled=True)
        speech = [item for item in segments if item.usable_for_highlight]
        last_speech_end = max((float(item.end) for item in speech), default=None)
        result = {
            "status": "ok",
            "last_speech_end_seconds": round(last_speech_end, 3) if last_speech_end is not None else None,
            "signals": [],
        }
        if speech and sum(item.end - item.start for item in speech) >= 3.0:
            result["language"] = speech[0].language
            result["language_probability"] = speech[0].language_probability
        if last_speech_end is not None and last_speech_end < duration - 1.2:
            result["signals"].append("sensevoice_speech_end")
        return result
    except Exception as exc:
        return {"status": "unknown", "signals": [], "error": str(exc)}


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
    duration = float(probe["probe_end_local_seconds"])
    start = float(probe["probe_start_local_seconds"])
    audio_path = probe.get("audio_path")
    sensevoice = {"status": "disabled", "signals": []}
    if enable_sensevoice and not audio_path:
        sensevoice = {"status": "unknown", "signals": [], "reason": "audio_probe_unavailable"}
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="tail-asr") as worker:
        # The ASR worker can use the GPU while detection reads the probe on CPU.
        # Keep the job's selected language in the worker's context.
        speech = (worker.submit(copy_context().run, _detect_tail_speech, Path(audio_path), duration - start)
                  if enable_sensevoice and audio_path else None)
        audio = detect_audio_tail(audio_path or "")
        visual = detect_visual_tail(probe["video_path"])
        scene = detect_tail_scene(probe["video_path"])
        if speech is not None:
            sensevoice = speech.result()

    semantic = {"status": "disabled", "signals": []}
    # Every usable candidate ends at least 0.5 s before the probe ends.
    # Dialogue this late vetoes any such cut, irrespective of the visual model score.
    last_speech_end = sensevoice.get("last_speech_end_seconds")
    terminal_dialogue = last_speech_end is not None and last_speech_end >= duration - start - 0.25
    if terminal_dialogue and (enable_yolo or enable_clip):
        semantic = {"status": "skipped", "signals": [], "reason": "terminal_dialogue"}
    elif enable_yolo or enable_clip:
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

    candidates: list[dict] = []
    if audio.get("terminal_silence_start_seconds") is not None and "terminal_silence" in audio.get("signals", []):
        candidates.append({"time": start + float(audio["terminal_silence_start_seconds"]), "signal": "terminal_silence", "family": "audio", "weight": 0.42})
    if visual.get("freeze_start_seconds") is not None:
        candidates.append({"time": start + float(visual["freeze_start_seconds"]), "signal": "freeze", "family": "visual", "weight": 0.30})
    if visual.get("terminal_black_start_seconds") is not None:
        candidates.append({"time": start + float(visual["terminal_black_start_seconds"]), "signal": "terminal_black", "family": "visual", "weight": 0.55})
    if visual.get("local_scene_cut_seconds") is not None:
        candidates.append({"time": start + float(visual["local_scene_cut_seconds"]), "signal": "local_scene_cut", "family": "scene", "weight": 0.24})
    if scene.get("scene_cut_seconds") is not None:
        candidates.append({"time": start + float(scene["scene_cut_seconds"]), "signal": "adaptive_scene_cut", "family": "scene", "weight": 0.30})
    if semantic.get("semantic_tail_start_seconds") is not None:
        candidates.append({"time": start + float(semantic["semantic_tail_start_seconds"]), "signal": "semantic_tail", "family": "semantic", "weight": 0.40})
    # A pause in the last line can occur at any ordinary scene cut. Only let
    # speech adjust a boundary the independent tail detectors already support.
    fused = _fuse_boundary_candidates(candidates, start, duration)
    if fused and last_speech_end is not None:
        speech_boundary = start + float(last_speech_end)
        if speech_boundary > float(fused["body_end_local_seconds"]) + 0.2:
            if speech_boundary >= duration - 0.5:
                fused = None
            else:
                fused["body_end_local_seconds"] = round(speech_boundary, 3)
                fused["evidence"].append({
                    "signal": "last_dialogue_protected", "family": "speech", "time": round(speech_boundary, 3), "weight": 0.0,
                })
    if fused:
        body_end = max(0.0, float(fused["body_end_local_seconds"]))
        # Keep a small lead-in so the tail asset is not cut on the first silent frame.
        tail_start = max(0.0, body_end - 0.20)
        evidence = fused.pop("evidence")
        return {"source": str(source),
                "body_end_local_seconds": round(body_end, 3), "tail_asset_start_local_seconds": round(tail_start, 3),
                "tail_visual_start_local_seconds": round(body_end, 3), "tail_end_local_seconds": round(duration, 3),
                "has_tail_ending": True, "tail_type": "+".join(item["signal"] for item in evidence),
                "reason": "multi_signal_tail_fusion", "probe": probe, "audio": audio,
                "visual": visual, "scene": scene, "semantic": semantic, "sensevoice": sensevoice,
                "boundary_evidence": evidence, **fused}
    if audio.get("status") == "unknown" and visual.get("status") == "unknown":
        return {"source": str(source), "boundary_status": "unresolved", "reason": "detectors_unavailable",
                "probe": probe, "audio": audio, "visual": visual,
                "scene": scene, "semantic": semantic, "sensevoice": sensevoice}
    # No evidence in the fixed local window is a valid result, not a failure.
    return {"source": str(source), "boundary_status": "confirmed_no_tail", "body_end_local_seconds": duration,
            "tail_asset_start_local_seconds": duration, "tail_visual_start_local_seconds": duration,
            "tail_end_local_seconds": duration, "has_tail_ending": False, "tail_type": "",
            "confidence": 0.80, "reason": "no_tail_signal_in_local_probe", "probe": probe,
            "audio": audio, "visual": visual, "scene": scene, "semantic": semantic,
            "sensevoice": sensevoice}
