# -*- coding: utf-8 -*-
"""
一机一码激活码注册机（可视化界面）。

授权方双击 LicenseGenerator.exe（由 build_license_generator.py 打包）运行，
输入客户端显示的机器码即可生成 AIHC-XXXX-XXXX-XXXX-XXXX 激活码。

生成算法与 backend/tools/generate_license.py、backend/app/core/license_crypto.py
完全一致（HMAC-SHA256），密钥永久固定，生成的激活码对所有打包版本永久有效。

也可直接用 python 运行：
    python backend/tools/license_generator_gui.py
"""
from __future__ import annotations

import hashlib
import hmac
import tkinter as tk
from datetime import datetime, timezone
from tkinter import ttk, messagebox

# 永久固定密钥，与 settings.py::license_hmac_secret / generate_license.py 完全一致。
LICENSE_HMAC_SECRET = "AI-HIGHLIGHT-CLIPPER-DEV-SECRET-2026"
VALID_EDITIONS = ("pro", "trial", "dev")


def generate_code(machine_id: str, edition: str = "pro", issued_date: str | None = None) -> str:
    """根据机器码生成 AIHC-XXXX-XXXX-XXXX-XXXX 形式激活码。"""
    normalized = machine_id.strip().upper().replace(" ", "")
    if not normalized:
        raise ValueError("机器码不能为空")
    if edition not in VALID_EDITIONS:
        raise ValueError(f"版本类型必须是 {VALID_EDITIONS} 之一")

    if issued_date is None:
        issued_date = datetime.now(timezone.utc).date().isoformat()

    payload = f"{normalized}|{edition}|{issued_date}"
    digest = hmac.new(
        LICENSE_HMAC_SECRET.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return (
        f"AIHC-{digest[0:4].upper()}-{digest[4:8].upper()}"
        f"-{digest[8:12].upper()}-{digest[12:16].upper()}"
    )


class LicenseGeneratorApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        root.title("AI 高光剪辑 - 激活码注册机")
        root.geometry("560x360")
        root.resizable(False, False)

        frame = ttk.Frame(root, padding=20)
        frame.pack(fill="both", expand=True)

        # 机器码
        ttk.Label(frame, text="机器码：").grid(row=0, column=0, sticky="w", pady=6)
        self.machine_id_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.machine_id_var, width=44).grid(
            row=0, column=1, columnspan=2, sticky="w", pady=6)
        ttk.Label(frame, text="格式 XXXX-XXXX-XXXX-XXXX（客户端许可证激活页显示）",
                  foreground="gray").grid(row=1, column=1, columnspan=2, sticky="w")

        # 版本类型
        ttk.Label(frame, text="版本类型：").grid(row=2, column=0, sticky="w", pady=6)
        self.edition_var = tk.StringVar(value="pro")
        ttk.Combobox(frame, textvariable=self.edition_var, values=list(VALID_EDITIONS),
                     state="readonly", width=10).grid(row=2, column=1, sticky="w", pady=6)

        # 签发日期
        ttk.Label(frame, text="签发日期：").grid(row=3, column=0, sticky="w", pady=6)
        self.date_var = tk.StringVar(value=datetime.now(timezone.utc).date().isoformat())
        ttk.Entry(frame, textvariable=self.date_var, width=14).grid(
            row=3, column=1, sticky="w", pady=6)
        ttk.Label(frame, text="YYYY-MM-DD（默认今天 UTC）",
                  foreground="gray").grid(row=3, column=2, sticky="w", pady=6)

        # 生成按钮
        self.gen_btn = ttk.Button(frame, text="生成激活码", command=self.on_generate)
        self.gen_btn.grid(row=4, column=0, columnspan=3, pady=12)

        # 结果
        ttk.Label(frame, text="激活码：").grid(row=5, column=0, sticky="w")
        self.result_var = tk.StringVar()
        self.result_entry = ttk.Entry(frame, textvariable=self.result_var,
                                      width=44, state="readonly")
        self.result_entry.grid(row=5, column=1, columnspan=2, sticky="w")

        self.copy_btn = ttk.Button(frame, text="复制到剪贴板", command=self.on_copy, state="disabled")
        self.copy_btn.grid(row=6, column=1, columnspan=2, sticky="w", pady=10)

        # 底部说明
        ttk.Label(frame, text="密钥永久固定，激活码对所有打包版本永久有效。",
                  foreground="gray").grid(row=7, column=0, columnspan=3, sticky="w")

    def on_generate(self) -> None:
        machine_id = self.machine_id_var.get().strip()
        edition = self.edition_var.get().strip()
        date = self.date_var.get().strip() or None
        if not machine_id:
            messagebox.showwarning("提示", "请输入机器码")
            return
        try:
            code = generate_code(machine_id, edition=edition, issued_date=date)
        except ValueError as exc:
            messagebox.showerror("错误", str(exc))
            return
        except Exception as exc:  # 日期格式错误等
            messagebox.showerror("错误", f"生成失败：{exc}")
            return
        self.result_var.set(code)
        self.copy_btn.config(state="normal")

    def on_copy(self) -> None:
        code = self.result_var.get()
        if not code:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(code)
        self.copy_btn.config(text="已复制 ✓")
        self.root.after(1200, lambda: self.copy_btn.config(text="复制到剪贴板"))


def main() -> int:
    root = tk.Tk()
    LicenseGeneratorApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
