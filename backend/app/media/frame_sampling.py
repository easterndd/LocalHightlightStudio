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


class FrameSampler:
    """Decode nearby frames in order and seek when the target is distant."""

    def __init__(self, capture: cv2.VideoCapture, fps: float) -> None:
        self.capture = capture
        self.max_forward = max(1, round(fps * 2))
        self.next_frame: int | None = 0

    def read(self, frame_index: int):
        if self.next_frame is not None and 0 <= frame_index - self.next_frame <= self.max_forward:
            for _ in range(frame_index - self.next_frame):
                if not self.capture.grab():
                    self.next_frame = None
                    break
        else:
            self.next_frame = None
        if self.next_frame is None and not self.capture.set(cv2.CAP_PROP_POS_FRAMES, frame_index):
            return False, None
        ok, frame = self.capture.read()
        self.next_frame = frame_index + 1 if ok else None
        return ok, frame
