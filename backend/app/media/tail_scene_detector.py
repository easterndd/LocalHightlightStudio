"""Optional PySceneDetect evidence for a short source-tail probe."""

from __future__ import annotations

from pathlib import Path


def detect_tail_scene(video_path: str | Path) -> dict:
    """Return the last shot change in *video_path* without making it required.

    This detector only analyses the already-created 30–45 second tail probe.
    If PySceneDetect or its decoder is unavailable, callers retain the other
    audio/visual signals instead of failing the job.
    """
    result = {
        "status": "unknown",
        "scene_cut_seconds": None,
        "signals": [],
    }
    try:
        from scenedetect import SceneManager, open_video
        from scenedetect.detectors import AdaptiveDetector

        video = open_video(str(video_path))
        manager = SceneManager()
        manager.add_detector(AdaptiveDetector(adaptive_threshold=3.0, min_scene_len=15))
        manager.detect_scenes(video)
        scenes = manager.get_scene_list()
        result["status"] = "ok"
        if len(scenes) >= 2:
            last_cut = float(scenes[-1][0].get_seconds())
            if last_cut > 0.25:
                result.update({"scene_cut_seconds": round(last_cut, 3), "signals": ["adaptive_scene_cut"]})
        return result
    except Exception as exc:
        result["error"] = str(exc)
        return result
