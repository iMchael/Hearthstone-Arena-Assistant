"""Non-modal, scrollable release notes shared by the Windows and macOS apps."""

import tkinter as tk
from tkinter import ttk

from arena_glass import (
    ACCENT, ACCENT_SURFACE, ALERT, BASE, FONT, HAIRLINE, MUTED, PANEL, TEXT,
    glass_frame, style_scrollbar,
)


class AnnouncementDialog:
    def __init__(self, root, *, on_close):
        self.root = root
        self.on_close = on_close
        self.window = None
        self._content = None

    def close(self):
        if self.window is not None:
            win, self.window = self.window, None
            self._content = None
            win.destroy()

    def _dismiss(self, _event=None):
        if self.window is not None:
            self.close()
            self.on_close()

    def _create(self):
        # A tray window may be withdrawn. An independent toplevel still works then.
        win = self.window = tk.Toplevel(self.root, bg=BASE)
        win.withdraw()
        win.title("炉石传说竞技场助手 · 更新公告")
        win.protocol("WM_DELETE_WINDOW", self._dismiss)
        win.bind("<Escape>", self._dismiss)
        if self.root.winfo_viewable() and self.root.attributes("-topmost"):
            win.attributes("-topmost", True)
        scale = max(1, win.winfo_fpixels("1i") / 96)

        def px(value):
            return round(scale * value)

        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        width, height = min(px(556), sw - 48), min(px(568), sh - 100)
        win.minsize(min(width, px(338)), min(height, px(260)))
        win.geometry(f"{width}x{height}+{(sw - width) // 2}+{max(24, (sh - height) // 2 - 16)}")

        tk.Frame(win, bg=ACCENT, height=px(3)).pack(fill="x")
        header = tk.Frame(win, bg=BASE)
        header.pack(fill="x", padx=px(20), pady=(px(14), px(12)))
        tk.Label(header, text="更新公告", font=(FONT, 16, "bold"), fg=TEXT, bg=BASE).pack(side="left")
        self._version = tk.Label(header, font=(FONT, 10), fg=ACCENT, bg=BASE,
                                 wraplength=px(183), justify="right")
        self._version.pack(side="right")

        footer = tk.Frame(win, bg=BASE)
        footer.pack(side="bottom", fill="x", padx=px(20), pady=px(14))
        tk.Button(footer, text="知道了", command=self._dismiss, font=(FONT, 10, "bold"),
                  bg=ACCENT, fg=BASE, activebackground=ACCENT_SURFACE, activeforeground=TEXT,
                  relief="flat", bd=0, padx=px(22), pady=px(6), cursor="hand2").pack(side="right")
        tk.Label(footer, text="可在主面板随时回看", bg=BASE, fg=MUTED, justify="left",
                 wraplength=px(178), font=(FONT, 9)).pack(side="left")

        box = glass_frame(win, edge=HAIRLINE)
        box.pack(fill="both", expand=True, padx=px(20))
        log = self._log = tk.Text(box, width=1, height=1, bg=PANEL, fg=TEXT, wrap="char",
                                  borderwidth=0, highlightthickness=0, relief="flat",
                                  padx=px(15), pady=px(10), spacing2=px(3), font=(FONT, 10),
                                  selectbackground=ACCENT_SURFACE, selectforeground=TEXT,
                                  cursor="arrow", takefocus=True)
        scroll = ttk.Scrollbar(box, command=log.yview, style=style_scrollbar(self.root))
        log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        log.pack(side="left", fill="both", expand=True)

        log.tag_configure("heading", font=(FONT, 12, "bold"), spacing1=px(15), spacing3=px(5))
        log.tag_configure("first", spacing1=px(2), foreground=ACCENT)
        log.tag_configure("date", foreground=MUTED, font=(FONT, 9))
        log.tag_configure("new", foreground=ALERT, font=(FONT, 9, "bold"))
        log.tag_configure("installed", foreground=ACCENT, font=(FONT, 9, "bold"))
        log.tag_configure("point", lmargin2=px(17), spacing1=px(3), spacing3=px(2),
                          tabs=(px(17),))
        log.tag_configure("dot", foreground=ACCENT)
        log.tag_configure("empty", foreground=MUTED)

    def show(self, entries, current):
        entries = tuple(entries)[:5]
        if self.window is None or not self.window.winfo_exists():
            self._create()
        if self._content != (entries, current):
            self._version.configure(text=f"当前版本 {current}")
            log = self._log
            log.configure(state="normal")
            log.delete("1.0", "end")
            for index, entry in enumerate(entries):
                heading = ("heading",) if index else ("heading", "first")
                log.insert("end", entry.version, heading)
                if entry.version == current.partition(" · ")[0]:
                    log.insert("end", "   已安装", "installed")
                elif not index:
                    log.insert("end", "   新版本", "new")
                log.insert("end", f"     {entry.date}\n", "date")
                for point in entry.points:
                    log.insert("end", "•\t", ("point", "dot"))
                    log.insert("end", f"{point}\n", "point")
            if not entries:
                log.insert("end", "暂无更新公告", "empty")
            log.configure(state="disabled")
            log.yview_moveto(0)
            self._content = (entries, current)
        self.window.deiconify()
        self.window.lift()
