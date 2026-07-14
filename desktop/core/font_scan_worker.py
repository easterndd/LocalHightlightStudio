"""Background system-font scan for the watermark editor."""

from typing import List

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtSignal

from .font_discovery import get_font_list, refresh_fonts


class FontScanSignals(QObject):
    finished = pyqtSignal(str, list, str)


class FontScanWorker(QRunnable):
    def __init__(self, compatible_text: str, signals: FontScanSignals, force_refresh: bool = False):
        super().__init__()
        self.compatible_text = compatible_text or ""
        self.signals = signals
        self.force_refresh = force_refresh

    def run(self):
        try:
            if self.force_refresh:
                refresh_fonts()
            items: List[str] = get_font_list(self.compatible_text)
            self.signals.finished.emit(self.compatible_text, items, "")
        except Exception as exc:
            self.signals.finished.emit(self.compatible_text, [], str(exc))


class FontScanManager(QObject):
    finished = pyqtSignal(str, list, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pool = QThreadPool.globalInstance()
        self._worker = None

    def start(self, compatible_text: str = "", force_refresh: bool = False):
        signals = FontScanSignals()
        worker = FontScanWorker(compatible_text, signals, force_refresh)
        signals.finished.connect(
            lambda text, items, error, current=worker: self._on_finished(
                current, text, items, error
            )
        )
        self._worker = worker
        self._pool.start(worker)

    def _on_finished(self, worker, text, items, error):
        if worker is not self._worker:
            return
        self._worker = None
        self.finished.emit(text, items, error)

    def stop(self):
        self._worker = None


__all__ = ["FontScanManager"]
