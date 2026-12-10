"""Fast visual evidence extraction for the local tail probe."""

from __future__ import annotations

from pathlib import Path

from .frame_sampling import FrameSampler, open_sampling_capture


def detect_visual_tail(video_path: str | Path, sample_seconds: float = 0.25) -> dict:
    result = {
        "status": "unknown",
        "freeze_start_seconds": None,
        "freeze_duration_seconds": 0.0,
        "terminal_black_start_seconds": None,
        "terminal_black_duration_seconds": 0.0,
        "local_scene_cut_seconds": None,
        "signals": [],
    }
    try:
        import cv2
        import numpy as np
        cap = open_sampling_capture(video_path)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if not cap.isOpened() or total <= 0:
            cap.release()
            return result
        step = max(1, int(fps * sample_seconds))
        frames = []
        sampler = FrameSampler(cap, fps)
        try:
            for index in range(0, total, step):
                ok, frame = sampler.read(index)
                if ok:
                    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    frames.append((index / fps, cv2.resize(gray, (64, 36))))
        finally:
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
        signals = []
        if start is not None:
            duration = max(0.0, frames[-1][0] - start + sample_seconds)
            result.update({"freeze_start_seconds": round(start, 3), "freeze_duration_seconds": round(duration, 3)})
            signals.append("freeze")

        # A terminal black run is a stronger ending signal than a generic
        # stable frame.  Use mean luma plus an almost-black pixel ratio so a
        # dark dramatic scene does not look like a real black card.
        black = []
        for _time, gray in frames:
            black_ratio = float(np.mean(gray <= 24))
            black.append(float(np.mean(gray)) <= 28.0 and black_ratio >= 0.94)
        black_end = len(black)
        while black_end > 0 and black[black_end - 1]:
            black_end -= 1
        black_duration = (len(black) - black_end) * sample_seconds
        if black_duration >= 0.5:
            result.update(
                {
                    "terminal_black_start_seconds": round(frames[black_end][0], 3),
                    "terminal_black_duration_seconds": round(black_duration, 3),
                }
            )
            signals.append("terminal_black")

        # Keep the latest significant local change as weak evidence only.  It
        # must be corroborated during fusion, because ordinary dialogue cuts
        # are not necessarily an ending.
        if diffs:
            threshold = max(12.0, float(np.median(diffs)) * 3.0)
            cut_indices = [idx for idx, diff in enumerate(diffs, 1) if diff >= threshold]
            if cut_indices:
                result["local_scene_cut_seconds"] = round(frames[cut_indices[-1]][0], 3)
                signals.append("local_scene_cut")
        result["signals"] = signals
        return result
    except Exception as exc:
        result["error"] = str(exc)
        return result
