"""Тема в стилі iOS: системні кольори (світла/темна), округлі картки, шрифт SF/Segoe/Inter, спінер-індикатор."""
import json
import math
import os
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import customtkinter as ctk
import config

# (світла, темна) — як системні кольори iOS
BLUE = ("#007AFF", "#0A84FF")
GREEN = ("#34C759", "#30D158")
RED = ("#FF3B30", "#FF453A")
ORANGE = ("#FF9500", "#FF9F0A")
GREEN_TXT = ("#248A3D", "#30D158")      # темніший зелений для тексту на світлому фоні
RED_TXT = ("#D70015", "#FF453A")
BG = ("#F2F2F7", "#000000")             # фон вікна (systemGroupedBackground)
CARD = ("#FFFFFF", "#1C1C1E")           # картки
CARD2 = ("#F2F2F7", "#2C2C2E")          # вкладені блоки
FILL = ("#E5E5EA", "#2C2C2E")           # вторинні кнопки / доріжка сегментів
SEG_SELECTED = ("#FFFFFF", "#636366")
TEXT = ("#000000", "#FFFFFF")
SUBTEXT = ("#6C6C70", "#98989D")
SEP = ("#E5E5EA", "#38383A")
ORANGE_TXT = ("#9A5B00", "#FF9F0A")
ORANGE_TINT = ("#FFF4E0", "#3A2A0A")
GREEN_TINT = ("#E3F6E8", "#0F2A17")
RED_TINT = ("#FDE7E6", "#3A1513")
BLUE_TINT = ("#E5F1FF", "#0B2540")
GRAY_TINT = ("#EAEAEF", "#2C2C2E")

_FONT_CANDIDATES = ["SF Pro Display", "SF Pro Text", "SF UI Display", "Segoe UI Variable Display",
                    "Segoe UI", "Inter", "Helvetica Neue", "Helvetica", "Arial"]
FONT_FAMILY = "Arial"

SETTINGS_PATH = os.path.join(config.BASE_DIR, "settings.json")


def rc(pair):
    """Розв'язує (світла, темна) пару за поточним режимом."""
    if isinstance(pair, str):
        return pair
    return pair[1] if ctk.get_appearance_mode() == "Dark" else pair[0]


def init_fonts(root):
    global FONT_FAMILY
    try:
        have = set(tkfont.families(root))
        FONT_FAMILY = next((f for f in _FONT_CANDIDATES if f in have), "Arial")
    except tk.TclError:
        FONT_FAMILY = "Arial"


def F(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def load_mode():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            m = json.load(f).get("appearance", "system")
        return m if m in ("light", "dark", "system") else "system"
    except (OSError, ValueError, AttributeError):
        return "system"


def save_mode(mode):
    try:
        with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
            json.dump({"appearance": mode}, f)
    except OSError:
        pass


def button(parent, text, command, kind="primary", **kw):
    kinds = {
        "primary": dict(fg_color=BLUE, hover_color=("#0062CC", "#3395FF"), text_color="#FFFFFF"),
        "success": dict(fg_color=GREEN, hover_color=("#2DB34F", "#28B84C"), text_color="#FFFFFF"),
        "tinted": dict(fg_color=FILL, hover_color=("#D8D8DE", "#3A3A3C"), text_color=BLUE),
        "danger": dict(fg_color=FILL, hover_color=("#D8D8DE", "#3A3A3C"), text_color=RED),
        "plain": dict(fg_color="transparent", hover_color=FILL, text_color=BLUE),
    }
    opts = dict(corner_radius=12, height=40, font=F(14, "bold"), border_width=0)
    opts.update(kinds[kind])
    opts.update(kw)
    return ctk.CTkButton(parent, text=text, command=command, **opts)


def card(parent, **kw):
    opts = dict(fg_color=CARD, corner_radius=16, border_width=0)
    opts.update(kw)
    return ctk.CTkFrame(parent, **opts)


def apply_tree_style(root):
    """Плоскі ttk-таблиці в стилі iOS-списків; викликати після зміни теми."""
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except tk.TclError:
        pass
    bg, fg, sub, sel = rc(CARD), rc(TEXT), rc(SUBTEXT), rc(BLUE)
    st.configure("iOS.Treeview", background=bg, fieldbackground=bg, foreground=fg, rowheight=38, borderwidth=0,
                 relief="flat", font=(FONT_FAMILY, 12), lightcolor=bg, darkcolor=bg, bordercolor=bg)
    st.map("iOS.Treeview", background=[("selected", sel)], foreground=[("selected", "#FFFFFF")])
    st.configure("iOS.Treeview.Heading", background=bg, foreground=sub, relief="flat", borderwidth=0,
                 font=(FONT_FAMILY, 11, "bold"), padding=(4, 8), lightcolor=bg, darkcolor=bg, bordercolor=bg)
    st.map("iOS.Treeview.Heading", background=[("active", bg)], foreground=[("active", fg)])
    st.layout("iOS.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])   # без рамки та фокус-кільця


def make_table(parent, cols, headers, widths, height=12, anchors=None):
    wrap = ctk.CTkFrame(parent, fg_color="transparent")
    tree = ttk.Treeview(wrap, columns=cols, show="headings", height=height, style="iOS.Treeview", selectmode="browse")
    for i, (c, h, w) in enumerate(zip(cols, headers, widths)):
        tree.heading(c, text=h)
        tree.column(c, width=w, anchor=(anchors[i] if anchors else "center"), minwidth=40)
    sb = ctk.CTkScrollbar(wrap, command=tree.yview, width=10, button_color=("#C7C7CC", "#48484A"),
                          button_hover_color=("#AEAEB2", "#636366"), fg_color="transparent")
    tree.configure(yscrollcommand=sb.set)
    tree.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y", padx=(4, 0))
    return wrap, tree


def _blend(c1, c2, t):
    """t=0 → c1, t=1 → c2 (hex-кольори)."""
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


class Spinner(tk.Canvas):
    """iOS-подібний індикатор активності: 12 променів із «хвостом», що обертається.
    Крутиться в головному потоці через after(), тож зупинка = програма справді зависла."""
    SPOKES = 12
    instances = []   # усі спінери — щоб перемалювати при зміні теми


    def __init__(self, master, bg_pair=CARD, size=26):
        self.bg_pair, self.size = bg_pair, size
        super().__init__(master, width=size, height=size, highlightthickness=0, bd=0, bg=rc(bg_pair))
        self.step, self.job, self.idle_color = 0, None, GREEN
        c, r1, r2 = size / 2, size * 0.22, size * 0.46
        self.items = []
        for k in range(self.SPOKES):
            a = 2 * math.pi * k / self.SPOKES - math.pi / 2
            self.items.append(self.create_line(c + r1 * math.cos(a), c + r1 * math.sin(a),
                                               c + r2 * math.cos(a), c + r2 * math.sin(a),
                                               width=max(2, size // 9), capstyle="round"))
        self.dot = self.create_oval(c - size * 0.16, c - size * 0.16, c + size * 0.16, c + size * 0.16, width=0)
        Spinner.instances.append(self)
        self.show_idle()

    @classmethod
    def refresh_all(cls):
        alive = []
        for sp in cls.instances:
            try:
                if sp.winfo_exists():
                    sp.refresh_theme()
                    alive.append(sp)
            except tk.TclError:
                pass
        cls.instances = alive

    def refresh_theme(self):
        self.configure(bg=rc(self.bg_pair))
        self._paint()

    def _paint(self):
        if self.job is None:
            for it in self.items:
                self.itemconfigure(it, state="hidden")
            self.itemconfigure(self.dot, state="normal", fill=rc(self.idle_color))
            return
        self.itemconfigure(self.dot, state="hidden")
        bg, fg = rc(self.bg_pair), rc(BLUE)
        for k, it in enumerate(self.items):
            age = (self.step - k) % self.SPOKES            # 0 = «голова» хвоста
            self.itemconfigure(it, state="normal", fill=_blend(fg, bg, min(0.85, age / (self.SPOKES - 1) * 0.9)))

    def show_idle(self, color=GREEN):
        self.stop()
        self.idle_color = color
        self._paint()

    def start(self):
        if self.job is None:
            self.job = self.after(70, self._tick)
            self._paint()

    def _tick(self):
        self.step = (self.step + 1) % self.SPOKES
        self._paint()
        self.job = self.after(70, self._tick)

    def stop(self):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        self._paint()
