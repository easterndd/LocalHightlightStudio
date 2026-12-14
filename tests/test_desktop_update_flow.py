"""Exercise the update actions with a running Qt event loop."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop"))

from PyQt6.QtGui import QAction  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMainWindow, QMessageBox, QProgressBar  # noqa: E402

from core.update_manager import ComponentUpdate  # noqa: E402
from ui import main_window  # noqa: E402


def wait_until(condition):
    deadline = time.monotonic() + 5
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(20)
    assert condition()


@pytest.fixture
def window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    widget = main_window.MainWindow.__new__(main_window.MainWindow)
    QMainWindow.__init__(widget)
    widget.project_root = str(tmp_path)
    widget._update_busy = False
    widget._update_handoff = None
    widget._update_committed = False
    widget._api_backend_controller = Mock()
    widget.is_processing = False
    widget.pipeline_controller = None
    widget.log_viewer = Mock()
    widget.save_config = Mock(return_value=True)
    widget.check_update_action = QAction(widget)
    widget.check_update_action.triggered.connect(lambda: widget.check_for_updates())
    widget._update_progress = QProgressBar(widget)
    widget.statusBar().addPermanentWidget(widget._update_progress)
    widget._update_progress.hide()
    monkeypatch.setattr(main_window, "resolve_update_feed_url", lambda _: "https://example.test/feed")
    monkeypatch.setattr(main_window, "fetch_update_feed", lambda _: {})
    monkeypatch.setattr(main_window, "available_updates", lambda *_: [
        ComponentUpdate("desktop", "1.1.12", "desktop.zip", 100, "digest", "1.1.11"),
    ])
    monkeypatch.setattr(main_window, "prepare_update_install", Mock())
    monkeypatch.setattr(main_window, "QApplication", SimpleNamespace(instance=lambda: Mock()))
    widget.show()
    yield widget
    widget.hide()
    widget.deleteLater()
    app.processEvents()


def test_download_keeps_window_open_and_restart_requires_confirmation(window, monkeypatch):
    finished = threading.Event()

    def download(_url, _updates, *, progress):
        progress(50)
        if not finished.wait(5):
            raise TimeoutError("test download did not complete")
        return [(Path("desktop.zip"), "digest")]

    question = Mock(side_effect=[QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No])
    quit_application = Mock()
    monkeypatch.setattr(main_window, "download_updates", download)
    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(main_window.QApplication, "instance", lambda: SimpleNamespace(quit=quit_application))
    window.check_update_action.trigger()
    try:
        wait_until(lambda: window._update_progress.value() == 50)
        assert window.isVisible()
        assert not window.check_update_action.isEnabled()
        assert question.call_args.args[1] == "发现新版本"
        window._api_backend_controller.stop.assert_not_called()
        quit_application.assert_not_called()
    finally:
        finished.set()
    wait_until(window.check_update_action.isEnabled)
    assert question.call_args.args[1] == "重启并安装更新"
    assert window.isVisible()
    main_window.prepare_update_install.assert_not_called()
    quit_application.assert_not_called()


def test_failed_download_stays_open_and_can_retry(window, monkeypatch):
    download = Mock(side_effect=OSError("download interrupted"))
    critical = Mock()
    monkeypatch.setattr(main_window, "download_updates", download)
    monkeypatch.setattr(QMessageBox, "question", Mock(return_value=QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "critical", critical)
    window.check_update_action.trigger()
    wait_until(lambda: critical.called)
    assert critical.call_args.args[1:] == ("更新下载失败", "download interrupted")
    assert window.check_update_action.isEnabled()
    assert window.isVisible()
    window._api_backend_controller.stop.assert_not_called()
    main_window.prepare_update_install.assert_not_called()


@pytest.mark.parametrize("result", ["ready", "rejected", "job_started", "stop_failed"])
def test_desktop_exits_only_when_updater_is_ready_and_idle(window, tmp_path, monkeypatch, result):
    handoff = tmp_path / "handoff"
    handoff.mkdir()
    process = Mock()
    process.poll.return_value = None
    main_window.prepare_update_install.return_value = (handoff, process)
    quit_application = Mock()
    critical = Mock()
    monkeypatch.setattr(QMessageBox, "question", Mock(return_value=QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "critical", critical)
    monkeypatch.setattr(main_window.QApplication, "instance", lambda: SimpleNamespace(quit=quit_application))
    window._set_update_busy(True)
    window._confirm_update_install([(Path("desktop.zip"), "digest")])
    QTest.qWait(200)
    quit_application.assert_not_called()
    window._api_backend_controller.stop.assert_not_called()
    if result == "rejected":
        (handoff / "error.txt").write_text("access denied", encoding="utf-8")
        process.poll.return_value = 1
    else:
        window.is_processing = result == "job_started"
        if result == "stop_failed":
            window._api_backend_controller.stop.side_effect = OSError("backend could not stop")
        (handoff / "ready").touch()

    wait_until(lambda: window._update_handoff is None)
    if result == "ready":
        assert (handoff / "proceed").exists()
        window._api_backend_controller.stop.assert_called_once()
        quit_application.assert_called_once()
    else:
        assert not (handoff / "proceed").exists()
        assert window.isVisible()
        assert window.check_update_action.isEnabled()
        quit_application.assert_not_called()
        if result == "stop_failed":
            window._api_backend_controller.stop.assert_called_once()
            assert critical.call_args.args[2] == "backend could not stop"
            assert (handoff / "cancel").exists()
        elif result == "rejected":
            window._api_backend_controller.stop.assert_not_called()
            assert critical.call_args.args[2] == "access denied"
        else:
            window._api_backend_controller.stop.assert_not_called()
            assert (handoff / "cancel").exists()
