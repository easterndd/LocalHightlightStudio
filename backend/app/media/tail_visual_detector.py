"""OpenCV-free-fallback visual freeze detector for the local tail probe."""

from __future__ import annotations

from pathlib import Path


def detect_visual_tail(video_path: str | Path, sample_seconds: float = 0.25) -> dict:
    result = {"status": "unknown", "freeze_start_seconds": None,
              "freeze_duration_seconds": 0.0, "signals": []}
    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(video_path))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if not cap.isOpened() or total <= 0:
            return result
        step = max(1, int(fps * sample_seconds))
        frames = []
        for index in range(0, total, step):
            cap.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = cap.read()
            if ok:
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                frames.append((index / fps, cv2.resize(gray, (64, 36))))
        cap.release()
        if len(frames) < 3:
            return result
        diffs = [float(np.mean(cv2.absdiff(frames[i - 1][1], frames[i][1]))) for i in range(1, len(frames))]
        stable = [d < 2.5 for d in diffs]
        run = 0
        start = None
        for i, value in enumerate(stable):
            run = run + 1 if value else 0
            if run >= max(4, int(1.5 / sample_seconds)):
                start = frames[i - run + 1][0]
                break
        result["status"] = "ok"
        if start is not None:
            duration = max(0.0, frames[-1][0] - start + sample_seconds)
            result.update({"freeze_start_seconds": round(start, 3),
                           "freeze_duration_seconds": round(duration, 3),
                           "signals": ["freeze"]})
        return result
    except Exception as exc:
        result["error"] = str(exc)
        return result
