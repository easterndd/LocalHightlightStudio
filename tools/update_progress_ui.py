"""Small native-feeling Tk progress window for the standalone update bridge."""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Callable


ProgressCallback = Callable[[int, str, str], None]
UpdateWork = Callable[[ProgressCallback], None]


def _short_detail(detail: str, limit: int = 92) -> str:
    value = str(detail or "").strip()
    if len(value) <= limit:
        return value
    return "…" + value[-(limit - 1):]


def run_update_progress(
    target_version: str,
    component_count: int,
    work: UpdateWork,
    *,
    icon_path: Path | None = None,
    restart_after: bool = True,
) -> Exception | None:
    """Run update work in a worker thread while Tk owns the UI thread."""
    import tkinter as tk
    from tkinter import ttk

    events: queue.Queue[tuple[str, object]] = queue.Queue()
    result: dict[str, Exception | None] = {"error": None}
    throttle_lock = threading.Lock()
    last_event = {"percent": -1, "status": "", "at": 0.0}

    root = tk.Tk()
    root.title("LocalHighlightStudio 更新")
    root.geometry("540x282")
    root.resizable(False, False)
    root.configure(background="#F7F9FC")
    root.protocol("WM_DELETE_WINDOW", lambda: None)
    if icon_path and icon_path.is_file():
        try:
            root.iconbitmap(default=str(icon_path))
        except tk.TclError:
            pass

    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    style.configure(
        "Update.Horizontal.TProgressbar",
        troughcolor="#E2E8F0",
        background="#2563EB",
        bordercolor="#E2E8F0",
        lightcolor="#2563EB",
        darkcolor="#2563EB",
        thickness=12,
    )
    style.configure(
        "Update.TButton",
        font=("Microsoft YaHei UI", 10),
        padding=(20, 7),
    )

    header = tk.Frame(root, background="#FFFFFF", height=72)
    header.pack(fill="x")
    header.pack_propagate(False)
    tk.Label(
        header,
        text="正在更新 LocalHighlightStudio",
        background="#FFFFFF",
        foreground="#0F172A",
        font=("Microsoft YaHei UI", 14, "bold"),
    ).pack(anchor="w", padx=28, pady=(15, 2))
    tk.Label(
        header,
        text=f"目标版本 {target_version}  ·  {component_count} 个组件",
        background="#FFFFFF",
        foreground="#64748B",
        font=("Microsoft YaHei UI", 9),
    ).pack(anchor="w", padx=28)

    content = tk.Frame(root, background="#F7F9FC")
    content.pack(fill="both", expand=True, padx=28, pady=(20, 18))

    status_var = tk.StringVar(value="正在准备更新")
    detail_var = tk.StringVar(value="正在初始化安全更新环境…")
    percent_var = tk.StringVar(value="0%")
    progress_var = tk.DoubleVar(value=0)

    status_label = tk.Label(
        content,
        textvariable=status_var,
        background="#F7F9FC",
        foreground="#0F172A",
        font=("Microsoft YaHei UI", 11, "bold"),
    )
    status_label.pack(anchor="w")

    progress_row = tk.Frame(content, background="#F7F9FC")
    progress_row.pack(fill="x", pady=(12, 0))
    progress = ttk.Progressbar(
        progress_row,
        style="Update.Horizontal.TProgressbar",
        orient="horizontal",
        mode="determinate",
        maximum=100,
        variable=progress_var,
    )
    progress.pack(side="left", fill="x", expand=True)
    tk.Label(
        progress_row,
        textvariable=percent_var,
        width=5,
        anchor="e",
        background="#F7F9FC",
        foreground="#334155",
        font=("Segoe UI", 9, "bold"),
    ).pack(side="right", padx=(12, 0))

    detail_label = tk.Label(
        content,
        textvariable=detail_var,
        background="#F7F9FC",
        foreground="#475569",
        font=("Microsoft YaHei UI", 9),
        justify="left",
        anchor="nw",
        wraplength=480,
        height=2,
    )
    detail_label.pack(fill="x", pady=(10, 0))

    footer = tk.Frame(content, background="#F7F9FC")
    footer.pack(fill="x", side="bottom")
    note_label = tk.Label(
        footer,
        text="更新过程中请勿关闭电脑或移动更新文件。",
        background="#F7F9FC",
        foreground="#64748B",
        font=("Microsoft YaHei UI", 8),
    )
    note_label.pack(side="left", anchor="s")
    close_button = ttk.Button(
        footer,
        text="关闭",
        style="Update.TButton",
        command=root.destroy,
    )

    def report(percent: int, status: str, detail: str = "") -> None:
        now = time.monotonic()
        percent = max(0, min(100, int(percent)))
        with throttle_lock:
            important = percent != last_event["percent"] or status != last_event["status"]
            if not important and now - float(last_event["at"]) < 0.1:
                return
            last_event.update(percent=percent, status=status, at=now)
        events.put(("progress", (percent, status, _short_detail(detail))))

    def worker() -> None:
        try:
            work(report)
        except Exception as exc:
            events.put(("error", exc))
        else:
            events.put(("done", None))

    def allow_close() -> None:
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        close_button.pack(side="right")
        close_button.focus_set()
        root.bind("<Escape>", lambda _event: root.destroy())

    def process_events() -> None:
        terminal = False
        latest_progress: tuple[int, str, str] | None = None
        while True:
            try:
                kind, payload = events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                latest_progress = payload  # type: ignore[assignment]
            elif kind == "done":
                progress_var.set(100)
                percent_var.set("100%")
                status_var.set("更新完成")
                detail_var.set(
                    "所有组件均已安装并校验成功，软件即将重新启动。"
                    if restart_after
                    else "所有组件均已安装并校验成功。"
                )
                status_label.configure(foreground="#15803D")
                note_label.configure(text="可以安全关闭此窗口。")
                root.after(1200, root.destroy)
                terminal = True
            elif kind == "error":
                error = payload if isinstance(payload, Exception) else RuntimeError(str(payload))
                result["error"] = error
                status_var.set("更新失败")
                detail_var.set(f"{error}\n更新器已尝试恢复原版本，请关闭后重试。")
                status_label.configure(foreground="#B91C1C")
                note_label.configure(text="如仍然失败，请保留更新包并联系技术支持。")
                allow_close()
                terminal = True
        if latest_progress is not None and not terminal:
            percent, status, detail = latest_progress
            progress_var.set(percent)
            percent_var.set(f"{percent}%")
            status_var.set(status)
            if detail:
                detail_var.set(detail)
        if not terminal:
            root.after(60, process_events)

    root.update_idletasks()
    screen_width = root.winfo_screenwidth()
    screen_height = root.winfo_screenheight()
    x = max(0, (screen_width - root.winfo_width()) // 2)
    y = max(0, (screen_height - root.winfo_height()) // 2)
    root.geometry(f"+{x}+{y}")
    root.attributes("-topmost", True)
    root.after(600, lambda: root.attributes("-topmost", False))
    root.after(120, lambda: threading.Thread(target=worker, name="update-worker", daemon=True).start())
    root.after(60, process_events)
    root.mainloop()
    return result["error"]
