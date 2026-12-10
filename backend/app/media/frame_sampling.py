"""Read exact requested frames using a bounded OpenCV decoder."""

from __future__ import annotations

from pathlib import Path

import cv2


def open_sampling_capture(path: str | Path) -> cv2.VideoCapture:
    if hasattr(cv2, "CAP_PROP_N_THREADS"):
        try:
            capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 4])
            if capture.isOpened():
                return capture
            capture.release()
        except cv2.error:
            pass
    return cv2.VideoCapture(str(path))
