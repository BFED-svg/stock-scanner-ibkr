import logging
import queue
import threading
import time
import webbrowser
from datetime import datetime
from tkinter import messagebox
import customtkinter as ctk
import yfinance as yf
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
import config
import core
import journal
import theme
from theme import (F, rc, button, card, BLUE, GREEN, RED, ORANGE, BG, CARD, CARD2, FILL, TEXT, SUBTEXT, SEP,
                   GREEN_TXT, RED_TXT, ORANGE_TXT, GREEN_TINT, RED_TINT, ORANGE_TINT, GRAY_TINT)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

ctk.set_appearance_mode(theme.load_mode())
ctk.set_default_color_theme("blue")

POSITION_CHECK_MS = 10 * 60 * 1000   # перевірка стопів/цілей відкритих позицій
SCAN_EVERY_N_CHECKS = 6              # повний скан = кожна 6-та перевірка (≈ раз на годину)
STALL_HINT_SEC = 15                  # якщо так довго немає нового кроку — показуємо пояснення, що це нормально


def fmt_elapsed(sec):
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


class StockScannerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        theme.init_fonts(self)
        self.title("Stock Scanner · IBKR v6.1")
        self.geometry("1360x840")
        self.minsize(1100, 700)
        self.configure(fg_color=BG)
        journal.init_db()
        self.latest_candidates = []
        self.winner_tickers = []
        self.auto_loop_active = False
        self._auto_job = None
        self._auto_ticks = 0
        self.scanning = False
        self._scan_started = 0.0
        self._last_progress_at = 0.0
        self._clock_job = None
        self._bar_target = 0.0
        self._bar_value = 0.0
        self.last_prices = {}
        self._alerted = set()
        self.ui_queue = queue.Queue()   # усі оновлення UI з потоків ідуть через чергу в головному потоці

        theme.apply_tree_style(self)
        self.create_widgets()
        self.style_trees()
        self.load_initial_data()
        self.after(100, self._drain_ui_queue)

    # ───────── безпечні виклики UI з потоків ─────────
    def ui_call(self, fn):
        self.ui_queue.put(fn)

    def _drain_ui_queue(self):
        try:
            while True:
                self.ui_queue.get_nowait()()
        except queue.Empty:
            pass
        except Exception:
            logging.exception("Помилка в UI-колбеку")
        self.after(100, self._drain_ui_queue)

    # ───────── побудова інтерфейсу ─────────
    def create_widgets(self):
        # Шапка
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 8))
        titles = ctk.CTkFrame(header, fg_color="transparent")
        titles.pack(side="left")
        ctk.CTkLabel(titles, text="Сканер акцій", font=F(30, "bold"), text_color=TEXT).pack(anchor="w")
        ctk.CTkLabel(titles, text="Interactive Brokers · США, Європа, Азія, Австралія · від $50 млрд",
                     font=F(13), text_color=SUBTEXT).pack(anchor="w")

        controls = ctk.CTkFrame(header, fg_color="transparent")
        controls.pack(side="right")
        self.scan_btn = button(controls, "Сканувати світ", self.start_scan_thread, "primary", height=44, width=180,
                               corner_radius=22, font=F(15, "bold"))
        self.scan_btn.pack(side="right")
        self.theme_btn = button(controls, "◐", self.toggle_theme, "tinted", width=44, height=44, corner_radius=22,
                                font=F(18))
        self.theme_btn.pack(side="right", padx=(0, 12))
        auto_box = ctk.CTkFrame(controls, fg_color=CARD, corner_radius=22, height=44)
        auto_box.pack(side="right", padx=(0, 12))
        self.auto_switch = ctk.CTkSwitch(auto_box, text="Авто-моніторинг", command=self.toggle_auto_loop,
                                         font=F(13), progress_color=GREEN, text_color=TEXT)
        self.auto_switch.pack(padx=16, pady=10)

        # Картка активності: спінер, статус, відсотки/час, прогрес-бар
        self.activity = card(self)
        self.activity.pack(fill="x", padx=24, pady=(4, 6))
        row = ctk.CTkFrame(self.activity, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(12, 12))
        self.spinner = theme.Spinner(row, bg_pair=CARD, size=26)
        self.spinner.pack(side="left", padx=(0, 12))
        text_col = ctk.CTkFrame(row, fg_color="transparent")
        text_col.pack(side="left", fill="x", expand=True)
        self.status_lbl = ctk.CTkLabel(text_col, text="Готово до сканування", font=F(14, "bold"), text_color=TEXT,
                                       anchor="w", justify="left")
        self.status_lbl.pack(anchor="w", fill="x")
        self.sub_lbl = ctk.CTkLabel(text_col, text="Пул $50B+, ціна $10–$150, IBKR Cash Account", font=F(12),
                                    text_color=SUBTEXT, anchor="w")
        self.sub_lbl.pack(anchor="w", fill="x")
        self.market_lbl = ctk.CTkLabel(row, text="Ринок: ще не скановано", font=F(12, "bold"), text_color=SUBTEXT,
                                       fg_color=GRAY_TINT, corner_radius=14, height=28)
        self.market_lbl.pack(side="right", padx=(12, 0), ipadx=10)
        self.timer_lbl = ctk.CTkLabel(row, text="", font=F(13, "bold"), text_color=BLUE, width=110, anchor="e")
        self.timer_lbl.pack(side="right")
        self.bar = ctk.CTkProgressBar(self.activity, height=6, corner_radius=3, progress_color=BLUE, fg_color=FILL)
        self.bar.set(0)   # показується лише під час скану

        # Вкладки (сегментований контрол)
        self.tabview = ctk.CTkTabview(
            self, fg_color="transparent", corner_radius=16, border_width=0,
            segmented_button_fg_color=FILL, segmented_button_selected_color=theme.SEG_SELECTED,
            segmented_button_selected_hover_color=theme.SEG_SELECTED, segmented_button_unselected_color=FILL,
            segmented_button_unselected_hover_color=FILL, text_color=TEXT)
        self.tabview.pack(fill="both", expand=True, padx=16, pady=(0, 12))
        try:
            self.tabview._segmented_button.configure(font=F(13, "bold"), height=34, corner_radius=12)
        except Exception:
            pass
        self.paper_tab_name = "Тест-угоди"
        self.tab_radar = self.tabview.add("Радар")
        self.tab_paper = self.tabview.add(self.paper_tab_name)
        self.tab_portfolio = self.tabview.add("Портфель")
        self.tab_history = self.tabview.add("Журнал")

        self.setup_radar_tab()
        self.setup_paper_tab()
        self.setup_portfolio_tab()
        self.setup_history_tab()

    def setup_radar_tab(self):
        tab = self.tab_radar
        tab.grid_columnconfigure(0, weight=5, uniform="r")
        tab.grid_columnconfigure(1, weight=4, uniform="r")
        tab.grid_rowconfigure(0, weight=1)

        left = card(tab)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(8, 0))
        ctk.CTkLabel(left, text="Кандидати", font=F(20, "bold"), text_color=TEXT).pack(anchor="w", padx=18, pady=(16, 0))
        ctk.CTkLabel(left, text="★ — вибір Gemini. Оберіть рядок, щоб відкрити деталі або створити тестову угоду.",
                     font=F(12), text_color=SUBTEXT).pack(anchor="w", padx=18, pady=(0, 6))

        cols = ("ticker", "region", "price", "cap", "rsi", "vol", "rs5d", "upside", "score")
        headers = ["ТІКЕР", "РЕГІОН", "ЦІНА $", "КАП $B", "RSI", "ОБСЯГ", "СИЛА 5Д", "ЦІЛЬ WS", "БАЛИ"]
        widths = [86, 96, 66, 66, 50, 62, 74, 74, 52]
        btns = ctk.CTkFrame(left, fg_color="transparent")
        btns.pack(side="bottom", fill="x", padx=14, pady=(0, 14))
        button(btns, "Деталі, графік і досьє", self.open_details_window, "primary").pack(side="left", expand=True, fill="x", padx=(0, 6))
        button(btns, "Якби я купив (тест)", self.paper_buy_selected_stock, "success").pack(side="left", expand=True, fill="x", padx=(6, 0))

        wrap, self.tree = theme.make_table(left, cols, headers, widths, height=8)
        wrap.pack(fill="both", expand=True, padx=14, pady=(0, 8))

        right = card(tab)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0), pady=(8, 0))
        ctk.CTkLabel(right, text="Висновок Gemini", font=F(20, "bold"), text_color=TEXT).pack(anchor="w", padx=18, pady=(16, 0))
        ctk.CTkLabel(right, text="Аналіз кандидатів і план угоди — це ідея, а не гарантія.", font=F(12),
                     text_color=SUBTEXT).pack(anchor="w", padx=18, pady=(0, 6))
        self.verdict_box = ctk.CTkTextbox(right, font=F(14), wrap="word", fg_color=CARD2, text_color=TEXT,
                                          corner_radius=12, border_width=0, activate_scrollbars=True)
        self.verdict_box.pack(fill="both", expand=True, padx=14, pady=(0, 14))

    def setup_paper_tab(self):
        tab = self.tab_paper
        summary = card(tab)
        summary.pack(fill="x", pady=(8, 8))
        ctk.CTkLabel(summary, text="Результат тестових угод", font=F(13), text_color=SUBTEXT).pack(anchor="w", padx=20, pady=(14, 0))
        self.paper_total_lbl = ctk.CTkLabel(summary, text="$0.00", font=F(38, "bold"), text_color=TEXT)
        self.paper_total_lbl.pack(anchor="w", padx=20)
        ctk.CTkLabel(summary, text="Гроші не витрачаються. P&L = (поточна ціна − вхід) × акцій − комісії IBKR туди-назад. "
                                   "Ціни оновлюються при кожному запуску.",
                     font=F(12), text_color=SUBTEXT, wraplength=1100, justify="left").pack(anchor="w", padx=20, pady=(0, 14))

        body = card(tab)
        body.pack(fill="both", expand=True)
        cols = ("id", "ticker", "date", "entry", "shares", "current", "pnl", "pct", "upd")
        headers = ["ID", "ТІКЕР", "ДАТА 'КУПІВЛІ'", "ВХІД $", "АКЦІЙ", "ЗАРАЗ $", "P&L $", "P&L %", "ЦІНА ОНОВЛЕНА"]
        widths = [45, 80, 140, 90, 70, 100, 100, 90, 150]
        wrap, self.paper_tree = theme.make_table(body, cols, headers, widths, height=10)
        wrap.pack(fill="both", expand=True, padx=14, pady=(14, 8))
        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", padx=14, pady=(0, 14))
        button(btns, "↻  Оновити ціни", self.refresh_paper_async, "tinted").pack(side="left", padx=(0, 8))
        button(btns, "Видалити обрану", self.delete_paper_selected, "danger").pack(side="left")

    def setup_portfolio_tab(self):
        tab = self.tab_portfolio
        banner = ctk.CTkFrame(tab, fg_color=ORANGE_TINT, corner_radius=14)
        banner.pack(fill="x", pady=(8, 8))
        ctk.CTkLabel(banner, text="Правило IBKR Cash Account.  Якщо акція куплена за нерозраховані кошти, не продавайте її "
                                  "раніше дати розрахунку (T+1) — інакше Good Faith Violation.",
                     font=F(13), text_color=ORANGE_TXT, wraplength=1150, justify="left").pack(anchor="w", padx=16, pady=12)

        body = card(tab)
        body.pack(fill="both", expand=True)
        cols = ("id", "ticker", "buy_date", "buy_price", "shares", "stop", "target", "settled", "current", "state")
        headers = ["ID", "ТІКЕР", "ДАТА КУПІВЛІ", "ВХІД $", "К-СТЬ", "СТОП $", "ЦІЛЬ $", "T+1", "ЗАРАЗ $", "СТАТУС"]
        widths = [45, 75, 130, 80, 60, 80, 80, 110, 80, 150]
        wrap, self.port_tree = theme.make_table(body, cols, headers, widths, height=10)
        wrap.pack(fill="both", expand=True, padx=14, pady=(14, 8))
        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", padx=14, pady=(0, 14))
        button(btns, "↻  Оновити ціни та стопи", self.refresh_positions_async, "tinted").pack(side="left", padx=(0, 8))
        button(btns, "Закрити позицію…", self.sell_selected_position, "danger").pack(side="left")

    def setup_history_tab(self):
        tab = self.tab_history
        body = card(tab)
        body.pack(fill="both", expand=True, pady=(8, 0))
        cols = ("ticker", "b_date", "b_price", "s_date", "s_price", "shares", "pnl")
        headers = ["ТІКЕР", "ДАТА КУПІВЛІ", "ЦІНА КУПІВЛІ", "ДАТА ПРОДАЖУ", "ЦІНА ПРОДАЖУ", "АКЦІЙ", "ЧИСТИЙ P&L $"]
        widths = [90, 150, 120, 150, 120, 80, 130]
        wrap, self.hist_tree = theme.make_table(body, cols, headers, widths, height=12)
        wrap.pack(fill="both", expand=True, padx=14, pady=(14, 8))
        self.hist_total_lbl = ctk.CTkLabel(body, text="", font=F(15, "bold"), text_color=TEXT)
        self.hist_total_lbl.pack(anchor="e", padx=20, pady=(0, 14))

    # ───────── тема ─────────
    def style_trees(self):
        """Кольори рядків-міток (залежать від світлої/темної теми)."""
        self.tree.tag_configure("winner", background=rc(GREEN_TINT), foreground=rc(GREEN_TXT))
        self.port_tree.tag_configure("stop", background=rc(RED_TINT), foreground=rc(RED_TXT))
        self.port_tree.tag_configure("target", background=rc(GREEN_TINT), foreground=rc(GREEN_TXT))
        self.paper_tree.tag_configure("profit", foreground=rc(GREEN_TXT))
        self.paper_tree.tag_configure("loss", foreground=rc(RED_TXT))

    def toggle_theme(self):
        new = "light" if ctk.get_appearance_mode() == "Dark" else "dark"
        ctk.set_appearance_mode(new)
        theme.save_mode(new)
        theme.apply_tree_style(self)
        self.style_trees()
        theme.Spinner.refresh_all()

    # ───────── дані ─────────
    def load_initial_data(self):
        scan_time, verdict = journal.get_latest_verdict()
        self.verdict_box.delete("1.0", "end")
        self.verdict_box.insert("1.0", f"Останнє оновлення: {scan_time}\n\n{verdict}")
        self.refresh_portfolio_tables()
        self.refresh_paper_table()
        self.refresh_paper_async()     # свіжі ціни при кожному запуску

    def refresh_portfolio_tables(self):
        for row in self.port_tree.get_children():
            self.port_tree.delete(row)
        for pos in journal.get_open_positions():
            pid, ticker, _bd, _bp, _sh, stop, target, _st = pos
            price = self.last_prices.get(ticker)
            state = core.position_state(price, stop, target) if price is not None else "—"
            tag = ("stop",) if "СТОП" in state else ("target",) if "ЦІЛЬ" in state else ()
            self.port_tree.insert("", "end", values=tuple(pos) + ("" if price is None else price, state), tags=tag)

        for row in self.hist_tree.get_children():
            self.hist_tree.delete(row)
        total = 0.0
        for h in journal.get_closed_positions():
            self.hist_tree.insert("", "end", values=h)
            total += h[6] or 0.0
        self.hist_total_lbl.configure(text=f"Загальний чистий P&L: ${total:+,.2f}",
                                      text_color=GREEN_TXT if total > 0 else RED_TXT if total < 0 else TEXT)

    # ───────── скан: статус, анімація, прогрес ─────────
    def set_status(self, title, sub=None):
        self.status_lbl.configure(text=title)
        if sub is not None:
            self.sub_lbl.configure(text=sub)

    def _begin_scan_ui(self):
        self.scanning = True
        self._scan_started = self._last_progress_at = time.time()
        self._bar_target = self._bar_value = 0.0
        self.bar.set(0)
        self.bar.pack(fill="x", padx=16, pady=(0, 14))
        self.spinner.start()
        self.scan_btn.configure(state="disabled", text="Сканування…")
        self.set_status("Починаємо сканування…", "Це може зайняти 1–3 хвилини. Вікно не зависло — індикатор крутиться.")
        self._clock_tick()

    def _end_scan_ui(self, ok=True):
        self.scanning = False
        if self._clock_job is not None:
            self.after_cancel(self._clock_job)
            self._clock_job = None
        self.spinner.show_idle(GREEN if ok else RED)
        self.bar.pack_forget()
        self.timer_lbl.configure(text="")
        self.scan_btn.configure(state="normal", text="Сканувати світ")

    def _clock_tick(self):
        """Кожні 100 мс: плавний прогрес-бар, таймер і підказка, якщо довго немає нового кроку."""
        if not self.scanning:
            return
        self._bar_value += (self._bar_target - self._bar_value) * 0.15
        self.bar.set(max(0.0, min(1.0, self._bar_value)))
        elapsed = time.time() - self._scan_started
        self.timer_lbl.configure(text=f"{int(self._bar_target * 100)}%  ·  {fmt_elapsed(elapsed)}")
        if time.time() - self._last_progress_at > STALL_HINT_SEC:
            self.sub_lbl.configure(text="Йде отримання даних із Yahoo/Gemini — це може тривати до хвилини. Програма працює.")
        self._clock_job = self.after(100, self._clock_tick)

    def on_progress(self, msg, frac=None):
        """Викликається з потоку скану → переносимо в головний потік через чергу."""
        def apply():
            if not self.scanning:
                return
            self._last_progress_at = time.time()
            self.set_status(msg, "Це може зайняти 1–3 хвилини. Вікно не зависло — індикатор крутиться.")
            if frac is not None:
                self._bar_target = max(self._bar_target, float(frac))
        self.ui_call(apply)

    def start_scan_thread(self, from_auto=False):
        if self.scanning:
            return
        self._begin_scan_ui()
        threading.Thread(target=self.run_scan_worker, daemon=True).start()

    def run_scan_worker(self):
        try:
            scan_time, cands, verdict, winners, market = core.run_full_scan(progress_cb=self.on_progress)
        except core.ScanBusy:
            self.ui_call(lambda: self._end_scan_ui(ok=True))
            return
        except Exception as e:
            logging.exception("Скан завершився помилкою")
            err = str(e)

            def show_error():
                self._end_scan_ui(ok=False)
                self.set_status("Помилка сканування", err[:140])
                messagebox.showerror("Помилка скану", f"Скан не вдався:\n{err}\n\nПеревірте інтернет-з'єднання та спробуйте ще раз.")
            self.ui_call(show_error)
            return

        self.latest_candidates = cands
        self.winner_tickers = winners

        def update_ui():
            self._bar_target = 1.0
            self.bar.set(1.0)
            for row in self.tree.get_children():
                self.tree.delete(row)
            for c in cands:
                is_win = c["ticker"] in winners
                self.tree.insert("", "end", values=(
                    f"★ {c['ticker']}" if is_win else c["ticker"], c["region"], c["price"], c["market_cap_b"],
                    c["rsi"], f"{c['rel_volume']}x", f"{c['rs_5d']:+.1f}%", f"{c['upside_pct']:+.1f}%", c["score"]),
                    tags=("winner",) if is_win else ())

            self.set_market_pill(market)
            self.verdict_box.delete("1.0", "end")
            self.verdict_box.insert("1.0", f"Час сканування: {scan_time}\n\n{verdict}")
            st = market.get("stats", {})
            win_str = ", ".join(winners) if winners else "немає"
            sub = f"Кандидатів: {len(cands)}  ·  Переможці: {win_str}  ·  Тривалість {fmt_elapsed(time.time() - self._scan_started)}"
            if not cands:
                sub += (f"  ·  Відсів: звіт<{config.MIN_DAYS_TO_EARNINGS}д={st.get('earnings_soon', 0)}, "
                        f"дата звіту невідома={st.get('earnings_unknown', 0)}, помилки={st.get('errors', 0)}")
            self._end_scan_ui(ok=True)
            self.set_status(f"Сканування завершено о {scan_time[11:16]}", sub)

        self.ui_call(update_ui)

    def set_market_pill(self, market):
        regime = market["regime"]
        if regime.startswith("ШТОРМ"):
            fg, txt = RED_TINT, RED_TXT
        elif regime.startswith("ОБЕРЕЖНИЙ"):
            fg, txt = ORANGE_TINT, ORANGE_TXT
        elif regime.startswith("СПОКІЙНИЙ"):
            fg, txt = GREEN_TINT, GREEN_TXT
        else:
            fg, txt = GRAY_TINT, SUBTEXT
        short = regime.split(" (")[0].capitalize()
        self.market_lbl.configure(text=f"  SPY 5д {market['spy_5d']:+.2f}%  ·  VIX {market['vix']}  ·  {short}  ",
                                  fg_color=fg, text_color=txt)

    def get_selected_candidate(self):
        selected = self.tree.selection()
        if not selected:
            return None
        raw_ticker = str(self.tree.item(selected[0], "values")[0]).replace("★", "").strip()
        return next((x for x in self.latest_candidates if x["ticker"] == raw_ticker), None)

    # ───────── деталі, графік, досьє ─────────
    def _modal(self, win):
        """grab_set одразу після створення вікна падає на частині систем — відкладаємо."""
        def do_grab():
            try:
                win.grab_set()
            except Exception:
                pass
        win.after(200, do_grab)

    def _kv_rows(self, parent, rows):
        for key, val, color in rows:
            r = ctk.CTkFrame(parent, fg_color="transparent")
            r.pack(fill="x", padx=16, pady=3)
            ctk.CTkLabel(r, text=key, font=F(13), text_color=SUBTEXT, anchor="w").pack(side="left")
            ctk.CTkLabel(r, text=val, font=F(13, "bold"), text_color=color or TEXT, anchor="e").pack(side="right")

    def open_details_window(self):
        cand = self.get_selected_candidate()
        if not cand:
            messagebox.showwarning("Увага", "Оберіть компанію в таблиці!")
            return

        win = ctk.CTkToplevel(self)
        win.title(f"{cand['ticker']} · {cand['region']}")
        win.geometry("1120x740")
        win.configure(fg_color=BG)
        self._modal(win)

        is_win = cand["ticker"] in self.winner_tickers
        left_col = ctk.CTkFrame(win, fg_color="transparent", width=390)
        left_col.pack(side="left", fill="y", padx=(14, 7), pady=14)
        left_col.pack_propagate(False)
        dossier_btn_holder = ctk.CTkFrame(left_col, fg_color="transparent")
        dossier_btn_holder.pack(side="bottom", fill="x", pady=(8, 0))
        left = ctk.CTkScrollableFrame(left_col, fg_color="transparent")
        left.pack(side="top", fill="both", expand=True)

        head = card(left)
        head.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(head, text=cand["ticker"], font=F(32, "bold"), text_color=TEXT).pack(anchor="w", padx=16, pady=(14, 0))
        ctk.CTkLabel(head, text=f"{cand['region']}  ·  кап. ${cand['market_cap_b']} млрд" + ("  ·  ★ вибір Gemini" if is_win else ""),
                     font=F(13), text_color=GREEN_TXT if is_win else SUBTEXT).pack(anchor="w", padx=16, pady=(0, 6))
        ctk.CTkLabel(head, text=f"${cand['price']}", font=F(26, "bold"), text_color=BLUE).pack(anchor="w", padx=16, pady=(0, 12))

        stats = card(left)
        stats.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(stats, text="Показники", font=F(15, "bold"), text_color=TEXT).pack(anchor="w", padx=16, pady=(12, 4))
        rs = cand["rs_5d"]
        self._kv_rows(stats, [
            ("Скоринг", f"{cand['score']} / 100", None),
            ("RSI (14)", str(cand["rsi"]), None),
            ("Відносний обсяг", f"{cand['rel_volume']}x", None),
            ("Сила vs S&P 500 (5д)", f"{rs:+.2f}%", GREEN_TXT if rs > 0 else RED_TXT),
            ("Ціль Волл-стріт", f"{cand['upside_pct']:+.1f}% ({cand['rec_key']})", None),
            ("До 52W high", f"{cand['dist_52w']}%", None),
            ("До звіту", f"{cand['days_to_earnings']} дн.", None),
        ])
        ctk.CTkLabel(stats, text="", height=6).pack()

        plan = card(left)
        plan.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(plan, text="План угоди (IBKR Cash)", font=F(15, "bold"), text_color=TEXT).pack(anchor="w", padx=16, pady=(12, 4))
        up = round((cand["target_price"] / cand["price"] - 1) * 100, 1)
        dn = round((cand["stop_loss"] / cand["price"] - 1) * 100, 1)
        self._kv_rows(plan, [
            ("Бюджет", f"${config.BUDGET_PER_TRADE:,.0f} · {cand['shares']} акцій", None),
            ("Ціль (ATR×3, не прогноз)", f"${cand['target_price']} (+{up}%)", GREEN_TXT),
            ("Стоп-лосс (ATR×1.5)", f"${cand['stop_loss']} ({dn}%)", RED_TXT),
        ])
        ctk.CTkLabel(plan, text="Стоп-ордер треба виставити на IBKR окремо — програма його не виконує.",
                     font=F(11), text_color=SUBTEXT, wraplength=330, justify="left").pack(anchor="w", padx=16, pady=(4, 12))

        news = card(left)
        news.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(news, text="Останні новини", font=F(15, "bold"), text_color=TEXT).pack(anchor="w", padx=16, pady=(12, 4))
        ctk.CTkLabel(news, text=cand["news"].replace(" | ", "\n\n"), font=F(12), text_color=SUBTEXT, wraplength=330,
                     justify="left").pack(anchor="w", padx=16, pady=(0, 12))

        info_text = (
            f"Регіон: {cand['region']}; ціна ${cand['price']}; капіталізація ${cand['market_cap_b']} млрд; скоринг {cand['score']}/100; "
            f"RSI {cand['rsi']}; відносний обсяг {cand['rel_volume']}x; сила vs S&P (5д) {rs:+.2f}%; ціль Волл-стріт "
            f"{cand['upside_pct']:+.1f}% ({cand['rec_key']}); до 52W high {cand['dist_52w']}%; днів до звіту {cand['days_to_earnings']}; "
            f"план: {cand['shares']} акцій, стоп ${cand['stop_loss']}, ціль ${cand['target_price']}; новини: {cand['news']}"
        )
        button(dossier_btn_holder, "Критичний аналіз з інтернету", lambda: self.open_dossier_window(cand, info_text),
               "primary", height=46).pack(fill="x")

        right = card(win)
        right.pack(side="right", fill="both", expand=True, padx=(7, 14), pady=14)
        loading = ctk.CTkLabel(right, text="Завантаження графіка…", font=F(14), text_color=SUBTEXT)
        loading.pack(pady=30)

        def fetch():
            try:
                df = yf.Ticker(cand["ticker"]).history(period="3mo")
                if df.empty:
                    raise ValueError("немає історичних даних")
                self.ui_call(lambda: draw(df))
            except Exception as e:
                msg = f"Не вдалося побудувати графік: {e}"
                self.ui_call(lambda: loading.configure(text=msg))

        def draw(df):
            if not win.winfo_exists():
                return
            loading.destroy()
            bg, fg, grid = rc(CARD), rc(TEXT), rc(SEP)
            sub, blue, green, red, orange = rc(SUBTEXT), rc(BLUE), rc(GREEN), rc(RED), rc(ORANGE)
            fig = Figure(figsize=(6.6, 5.2), dpi=100, facecolor=bg)
            ax = fig.add_subplot(111)
            ax.set_facecolor(bg)
            closes = df["Close"].tolist()
            x = list(range(len(closes)))
            ax.plot(x, closes, color=blue, linewidth=2.2, label="Ціна закриття")
            ax.fill_between(x, closes, min(closes), color=blue, alpha=0.08)
            ax.plot(x, df["Close"].rolling(window=50).mean().tolist(), color=orange, linewidth=1.4, linestyle="--", label="SMA 50")
            ax.axhline(cand["target_price"], color=green, linestyle="--", linewidth=1.4, label=f"Ціль ATR×3 ${cand['target_price']}")
            ax.axhline(cand["stop_loss"], color=red, linestyle="--", linewidth=1.4, label=f"Стоп ${cand['stop_loss']}")
            ax.set_title(f"{cand['ticker']} · 3 місяці та рівні плану", color=fg, fontsize=13, fontweight="bold", loc="left", pad=14)
            ax.tick_params(colors=sub, labelsize=9, length=0)
            for side in ("top", "right", "left", "bottom"):
                ax.spines[side].set_visible(False)
            ax.grid(True, color=grid, linewidth=0.8)
            ax.set_axisbelow(True)
            leg = ax.legend(facecolor=bg, edgecolor=grid, labelcolor=fg, loc="upper left", fontsize=9)
            leg.get_frame().set_linewidth(0.8)
            fig.tight_layout()
            canvas = FigureCanvasTkAgg(fig, master=right)
            canvas.draw()
            canvas.get_tk_widget().pack(fill="both", expand=True, padx=8, pady=8)

        threading.Thread(target=fetch, daemon=True).start()

    def open_dossier_window(self, cand, info_text):
        d_win = ctk.CTkToplevel(self)
        d_win.title(f"Досьє · {cand['ticker']}")
        d_win.geometry("1160x760")
        d_win.configure(fg_color=BG)
        self._modal(d_win)

        top = ctk.CTkFrame(d_win, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(16, 4))
        spin = theme.Spinner(top, bg_pair=BG, size=22)
        spin.pack(side="left", padx=(0, 10))
        spin.start()
        status_lbl = ctk.CTkLabel(top, text=f"Збираємо новини та ризики по {cand['ticker']}…", font=F(15, "bold"), text_color=TEXT)
        status_lbl.pack(side="left")

        cols_frame = ctk.CTkFrame(d_win, fg_color="transparent")
        cols_frame.pack(fill="both", expand=True, padx=14, pady=4)
        cols_frame.grid_columnconfigure((0, 1), weight=1, uniform="d")
        cols_frame.grid_rowconfigure(0, weight=1)

        def column(col, title, tint, txt_color):
            c = card(cols_frame)
            c.grid(row=0, column=col, sticky="nsew", padx=(0, 6) if col == 0 else (6, 0))
            ctk.CTkLabel(c, text=title, font=F(13, "bold"), text_color=txt_color, fg_color=tint, corner_radius=10,
                         height=30).pack(anchor="w", padx=14, pady=(14, 8), ipadx=10)
            box = ctk.CTkTextbox(c, font=F(13), wrap="word", fg_color=CARD2, text_color=TEXT, corner_radius=12, border_width=0)
            box.pack(fill="both", expand=True, padx=12, pady=(0, 12))
            return box

        left_box = column(0, "Мінуси, критика, ризики", RED_TINT, RED_TXT)
        right_box = column(1, "Плюси, драйвери, висновки", GREEN_TINT, GREEN_TXT)
        left_box.insert("1.0", "Завантаження…")
        right_box.insert("1.0", "Завантаження…")

        links_frame = ctk.CTkScrollableFrame(d_win, height=140, fg_color=CARD, corner_radius=16,
                                             label_text="Першоджерела — натисніть, щоб відкрити в браузері",
                                             label_font=F(12, "bold"), label_text_color=SUBTEXT, label_fg_color=CARD)
        links_frame.pack(fill="x", padx=14, pady=(6, 14))

        def load_dossier():
            try:
                minus_txt, plus_txt, links = core.get_deep_dossier(cand["ticker"], info_text)
            except Exception as e:
                minus_txt = plus_txt = f"Помилка: {e}"
                links = []

            def update_d_ui():
                if not d_win.winfo_exists():
                    return
                spin.show_idle(GREEN)
                status_lbl.configure(text=f"Аудит завершено · {cand['ticker']}")
                left_box.delete("1.0", "end")
                left_box.insert("1.0", minus_txt)
                right_box.delete("1.0", "end")
                right_box.insert("1.0", plus_txt)
                for title, url in links:
                    button(links_frame, title[:105], lambda u=url: webbrowser.open(u), "tinted", anchor="w",
                           height=32, font=F(12), corner_radius=10).pack(fill="x", pady=2, padx=4)

            self.ui_call(update_d_ui)

        threading.Thread(target=load_dossier, daemon=True).start()

    # ───────── тестові (паперові) угоди ─────────
    def paper_buy_selected_stock(self):
        cand = self.get_selected_candidate()
        if not cand:
            messagebox.showwarning("Увага", "Оберіть акцію в таблиці!")
            return
        dialog = ctk.CTkInputDialog(
            text=(f"{cand['ticker']}: ціна зараз ${cand['price']} (за планом {cand['shares']} шт.).\n"
                  "Скільки акцій 'купити' у тесті? Введіть число, наприклад 2\n"
                  "(або кількість і свою ціну входу через пробіл: 2 45.30)"),
            title="Якби я купив")
        raw = dialog.get_input()
        if raw is None or not raw.strip():
            return
        try:
            parts = raw.replace(",", ".").split()
            shares = int(parts[0])
            price = float(parts[1]) if len(parts) > 1 else cand["price"]
            journal.add_paper_trade(cand["ticker"], price, shares)
        except (ValueError, IndexError):
            messagebox.showerror("Помилка", "Введіть ціле число акцій ≥ 1 (і, за бажання, додатну ціну), наприклад: 2  або  2 45.30")
            return
        self.refresh_paper_table()
        self.tabview.set(self.paper_tab_name)
        self.refresh_paper_async()

    def refresh_paper_table(self):
        for row in self.paper_tree.get_children():
            self.paper_tree.delete(row)
        total = 0.0
        for tid, ticker, bdate, bprice, shares, last, last_time in journal.get_paper_trades():
            price = last if last else bprice
            usd, pct = journal.paper_pnl(bprice, shares, price)
            total += usd
            tag = ("profit",) if usd > 0 else ("loss",) if usd < 0 else ()
            self.paper_tree.insert("", "end", tags=tag, values=(
                tid, ticker, bdate, f"{bprice:.2f}", shares, f"{price:.2f}", f"{usd:+,.2f}", f"{pct:+.2f}%", last_time or "—"))
        self.paper_total_lbl.configure(text=f"{'+' if total > 0 else '−' if total < 0 else ''}${abs(total):,.2f}",
                                       text_color=GREEN_TXT if total > 0 else RED_TXT if total < 0 else TEXT)

    def refresh_paper_async(self):
        tickers = sorted({t[1] for t in journal.get_paper_trades()})
        if not tickers:
            return

        def work():
            prices = core.get_current_prices(tickers)

            def apply():
                journal.update_paper_prices(prices)
                self.refresh_paper_table()
            self.ui_call(apply)
        threading.Thread(target=work, daemon=True).start()

    def delete_paper_selected(self):
        sel = self.paper_tree.selection()
        if not sel:
            messagebox.showwarning("Увага", "Оберіть тестову угоду в таблиці!")
            return
        journal.delete_paper_trade(self.paper_tree.item(sel[0], "values")[0])
        self.refresh_paper_table()

    # ───────── портфель ─────────
    def buy_selected_stock(self):
        """Реальна купівля (облік). У v6.1 кнопку замінено на тестову угоду; метод лишено для повернення."""
        cand = self.get_selected_candidate()
        if not cand:
            messagebox.showwarning("Увага", "Оберіть акцію в таблиці!")
            return
        journal.add_position(cand["ticker"], cand["price"], cand["shares"], cand["stop_loss"], cand["target_price"])
        self.refresh_portfolio_tables()
        messagebox.showinfo("Додано в портфель", f"Запис про купівлю {cand['shares']} шт. {cand['ticker']} по ${cand['price']} створено в журналі.")

    def refresh_positions_async(self):
        tickers = sorted({p[1] for p in journal.get_open_positions()})
        if not tickers:
            return

        def work():
            prices = core.get_current_prices(tickers)
            self.ui_call(lambda: self._apply_prices(prices))
        threading.Thread(target=work, daemon=True).start()

    def _apply_prices(self, prices):
        self.last_prices.update({t: p for t, p in prices.items() if p is not None})
        self.refresh_portfolio_tables()
        alerts = []
        for pid, ticker, _bd, _bp, _sh, stop, target, _st in journal.get_open_positions():
            state = core.position_state(self.last_prices.get(ticker), stop, target)
            if ("СТОП" in state or "ЦІЛЬ" in state) and (pid, state) not in self._alerted:
                self._alerted.add((pid, state))
                alerts.append(f"{ticker} (ID {pid}): {state}, ціна ${self.last_prices[ticker]}")
        if alerts:
            self.bell()
            messagebox.showwarning("Увага: рівні плану досягнуто", "\n".join(alerts) +
                                   "\n\nПрограма нічого не продає — рішення та ордер на IBKR за вами.")

    def sell_selected_position(self):
        selected = self.port_tree.selection()
        if not selected:
            messagebox.showwarning("Увага", "Оберіть позицію для закриття!")
            return
        values = self.port_tree.item(selected[0], "values")
        pos_id, ticker, settled_date = int(values[0]), values[1], values[7]
        today_str = datetime.now().strftime("%Y-%m-%d")

        if today_str < settled_date:
            if not messagebox.askyesno(
                "Правило T+1 (IBKR)",
                f"Дата повного розрахунку (T+1) для {ticker} настане лише {settled_date}!\n"
                "Якщо ви купували цю акцію за нерозраховані кошти, продаж раніше цієї дати призведе до Good Faith Violation.\n\n"
                "Продовжити закриття позиції в журналі?"):
                return

        hint = self.last_prices.get(ticker) or core.get_current_prices([ticker]).get(ticker)
        hint_txt = f"Орієнтовна біржова ціна ≈ ${hint}" if hint else "Біржову ціну отримати не вдалося"
        dialog = ctk.CTkInputDialog(text=f"{hint_txt}\nВведіть РЕАЛЬНУ ціну виконання продажу {ticker} ($):", title="Ціна продажу")
        raw = dialog.get_input()
        if raw is None or not raw.strip():
            return
        try:
            sell_price = round(float(raw.strip().replace(",", ".")), 4)
            if sell_price <= 0:
                raise ValueError
        except ValueError:
            messagebox.showerror("Помилка", "Введіть коректну додатну ціну, наприклад 123.45")
            return

        pnl = journal.close_position(pos_id, sell_price)
        self.refresh_portfolio_tables()
        if pnl is None:
            messagebox.showwarning("Увага", "Позицію не знайдено або вона вже закрита.")
        else:
            messagebox.showinfo("Закрито", f"Позицію {ticker} закрито по ${sell_price}.\nЧистий P&L (з комісіями): ${pnl:+,.2f}")

    # ───────── авто-моніторинг ─────────
    def toggle_auto_loop(self):
        self.auto_loop_active = bool(self.auto_switch.get())
        if self._auto_job is not None:        # завжди скасовуємо старий таймер — без дублювання циклів
            self.after_cancel(self._auto_job)
            self._auto_job = None
        if self.auto_loop_active:
            self._auto_ticks = 0
            if not self.scanning:
                self.set_status("Авто-моніторинг увімкнено", "Стопи й цілі — кожні 10 хв, повний скан — щогодини.")
            self._auto_tick()
        elif not self.scanning:
            self.set_status("Авто-моніторинг вимкнено")

    def _auto_tick(self):
        if not self.auto_loop_active:
            return
        self.refresh_positions_async()
        self.refresh_paper_async()
        if self._auto_ticks % SCAN_EVERY_N_CHECKS == 0:
            self.start_scan_thread(from_auto=True)   # якщо скан уже йде — просто пропускається
        self._auto_ticks += 1
        self._auto_job = self.after(POSITION_CHECK_MS, self._auto_tick)


if __name__ == "__main__":
    app = StockScannerApp()
    app.mainloop()
