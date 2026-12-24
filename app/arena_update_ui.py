"""Non-modal update prompt. All callbacks run on the Tk thread."""

import tkinter as tk
from tkinter import ttk

from arena_glass import (
    ACCENT, ACCENT_SURFACE, ALERT, BASE, FONT, MUTED, OUTLINE, PANEL, RAISED, TEXT,
    glass_frame, style_scrollbar,
)


def _size(count):
    return f"{count / 1048576:.1f} MB" if count >= 1048576 else f"{count / 1024:.0f} KB"


class UpdateDialog:
    install_label = "自动更新"
    offer_help = "更新完成后助手会自动重启，保留你的设置和对局记录。"
    progress_help = "下载完成后将校验安装包并自动重启助手。"

    def __init__(self, root, *, on_install, on_close, on_retry, on_cancel):
        self.root = root
        self.on_install = on_install
        self.on_close = on_close
        self.on_retry = on_retry
        self.on_cancel = on_cancel
        self.on_announcements = None
        self.window = None
        self.state = None

    def close(self):
        if self.window is not None:
            self.window.destroy()
            self.window = None
            self.state = None

    def _dismiss(self, _event=None):
        callback = self.on_cancel if self.state == "progress" else self.on_close
        self.close()
        callback()

    def _page(self, state, title, subtitle, *, dismiss="关闭", action=None):
        self.state = state
        scale = max(1, self.root.winfo_fpixels("1i") / 96)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        width = min(round(488 * scale), sw - 48)
        if self.window is None:
            # A transient of a withdrawn tray window would also be hidden.
            win = self.window = tk.Toplevel(self.root, bg=BASE)
            win.title("炉石传说竞技场助手 · 软件更新")
            win.resizable(False, False)
            win.protocol("WM_DELETE_WINDOW", self._dismiss)
            win.bind("<Escape>", self._dismiss)
            if self.root.winfo_viewable() and self.root.attributes("-topmost"):
                win.attributes("-topmost", True)
            win.geometry(f"+{(sw - width) // 2}+{max(32, (sh - round(400 * scale)) // 2)}")
        else:
            win = self.window
            for child in win.winfo_children():
                child.destroy()
            if win.state() == "iconic":
                win.state("normal")

        accent = ALERT if state == "error" else ACCENT
        tk.Frame(win, width=width, height=3, bg=accent).pack(fill="x")
        self.body = tk.Frame(win, bg=BASE)
        self.body.pack(fill="both", expand=True, padx=22, pady=18)
        self.wrap = width - 52
        self._label(title, color=accent, size=15, bold=True).pack(fill="x")
        self._label(subtitle, color=MUTED).pack(fill="x", pady=(5, 0))
        buttons = tk.Frame(win, bg=BASE)
        buttons.pack(fill="x", padx=22, pady=(0, 18))
        if action:
            self._button(buttons, *action, primary=True).pack(side="right", padx=(10, 0))
        self._button(buttons, dismiss, self._dismiss).pack(side="right")
        if state == "offer" and self.on_announcements:
            self._button(buttons, "更新公告", self.on_announcements).pack(side="left")

    def _label(self, text, *, color=TEXT, size=10, bold=False):
        return tk.Label(self.body, text=text, bg=BASE, fg=color, anchor="w", justify="left",
                        wraplength=self.wrap, font=(FONT, size, "bold" if bold else "normal"))

    @staticmethod
    def _button(parent, text, command, *, primary=False):
        return tk.Button(parent, text=text, command=command, font=(FONT, 10, "bold"),
                         bg=ACCENT if primary else RAISED, fg=BASE if primary else TEXT,
                         activebackground=ACCENT_SURFACE if primary else OUTLINE,
                         activeforeground=TEXT, relief="flat", bd=0, cursor="hand2", padx=17, pady=7)

    def _details(self, text):
        box = glass_frame(self.body, padx=10, pady=9)
        box.pack(fill="x", pady=(14, 0))
        height = self.root.winfo_screenheight() / self.root.winfo_fpixels("1i")
        notes = tk.Text(box, width=1, height=max(2, min(6, int(height) - 2)), wrap="char",
                        bg=PANEL, fg=TEXT, font=(FONT, 10), spacing3=3, relief="flat",
                        borderwidth=0, highlightthickness=0, cursor="arrow")
        scroll = ttk.Scrollbar(box, command=notes.yview, style=style_scrollbar(self.root))
        notes.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        notes.pack(side="left", fill="both", expand=True, padx=(0, 6))
        notes.insert("1.0", text.strip())
        notes.configure(state="disabled")

    def show_checking(self, current):
        self._page("checking", "正在检查更新…", f"当前版本 {current}   ·   正在连接 GitHub")

    def show_offer(self, current, latest, notes, size_bytes):
        size = f"   ·   下载 {_size(size_bytes)}" if size_bytes else ""
        self._page("offer", f"发现新版本 {latest}", f"当前版本 {current}   ·   GitHub{size}",
                   dismiss="稍后", action=(self.install_label, self.on_install))
        if notes.strip():
            self._details(notes)
        self._label(self.offer_help).pack(fill="x", pady=(12, 0))

    def show_progress(self, done, total):
        if self.state != "progress":
            self._page("progress", "正在下载更新", self.progress_help,
                       dismiss="取消下载")
            self.bar = ttk.Progressbar(self.body)
            self.bar.pack(fill="x", pady=(15, 4))
            self.progress = self._label("", color=ACCENT)
            self.progress.pack(fill="x")
        if total and total > 0:
            done = min(done, total)
            self.bar.configure(maximum=total, value=done)
            self.progress.configure(text=f"{done * 100 // total}%    ·    {_size(done)} / {_size(total)}")
        else:
            self.progress.configure(text=f"已下载 {_size(done)}")

    def show_current(self, current):
        self._page("current", "已是最新版本", f"当前版本 {current}")

    def show_error(self, message):
        self._page("error", "更新未完成", "请查看详细信息，或稍后重试。", action=("重试", self.on_retry))
        self._details(message)

    def show_waiting(self, message):
        self._page("waiting", "正在准备更新", message, dismiss="取消更新")
