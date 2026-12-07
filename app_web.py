"""Stock Scanner IBKR — веб-версія (Streamlit). Запуск: streamlit run app_web.py"""
import inspect
import os
import time
from datetime import datetime

import streamlit as st

st.set_page_config(page_title="Stock Scanner IBKR", page_icon="📈", layout="wide",
                   initial_sidebar_state="collapsed")

# ───────────────────────── Секрети → змінні середовища (ДО імпорту config) ─────────────────────────
_SECRET_KEYS = ("GEMINI_API_KEY", "GEMINI_MODEL", "BUDGET_PER_TRADE", "IBKR_COMMISSION", "APP_PASSWORD",
                "SCANNER_DATA_DIR")


def _load_secrets_into_env():
    """Streamlit Cloud → Settings → Secrets. Змінні середовища, що вже задані, не перезаписуємо."""
    for key in _SECRET_KEYS:
        try:
            if key not in os.environ and key in st.secrets:
                os.environ[key] = str(st.secrets[key])
        except Exception:  # noqa: BLE001 — немає файлу secrets: це нормально для локального запуску
            pass


_load_secrets_into_env()
os.environ.setdefault("SCANNER_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))

import pandas as pd            # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import yfinance as yf          # noqa: E402

import config                  # noqa: E402
import core                    # noqa: E402
import journal                 # noqa: E402
import web_helpers             # noqa: E402

# config читає змінні один раз при імпорті, а секрети можуть змінитися без перезапуску сервера —
# тому на кожному запуску сторінки оновлюємо значення, що залежать від секретів.
config.GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
config.GEMINI_MODEL = os.environ.get("GEMINI_MODEL", config.GEMINI_MODEL).strip() or config.GEMINI_MODEL


def visible_secret_names():
    """Лише ІМЕНА секретів верхнього рівня (без значень) — для діагностики."""
    try:
        return sorted(str(k) for k in st.secrets.keys())
    except Exception:  # noqa: BLE001
        return []

st.markdown(
    """
    <style>
        header[data-testid="stHeader"] { display: none !important; }
        .block-container { padding-top: 1rem !important; padding-bottom: 2rem !important; max-width: 1300px !important; }
        div.stButton > button, div.stFormSubmitButton > button { font-weight: 600; border-radius: 10px; }
        @media (max-width: 768px) { .block-container { padding-left: .6rem !important; padding-right: .6rem !important; } }
    </style>
    """,
    unsafe_allow_html=True,
)


def _stretch(fn):
    """Нові версії Streamlit прибирають use_container_width на користь width='stretch'."""
    try:
        if "width" in inspect.signature(fn).parameters:
            return {"width": "stretch"}
    except (TypeError, ValueError):
        pass
    return {"use_container_width": True}


BTN, PLOT, TABLE = _stretch(st.button), _stretch(st.plotly_chart), _stretch(st.dataframe)


def esc(text):
    """Зовнішній текст (Gemini, новини) → безпечний для markdown: '$...$' інакше стає формулою."""
    return str(text if text is not None else "").replace("$", r"\$")


def num(x, default=0.0):
    try:
        return default if x is None or x != x else float(x)
    except (TypeError, ValueError):
        return default


def fmt_elapsed(sec):
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def flash(msg, kind="success"):
    """Повідомлення, що переживає st.rerun()."""
    st.session_state.setdefault("_flash", []).append((kind, msg))


def show_flash():
    for kind, msg in st.session_state.pop("_flash", []):
        getattr(st, kind, st.info)(esc(msg))


@st.cache_resource
def get_guard():
    return web_helpers.AuthGuard()


@st.cache_resource
def get_runner():
    return web_helpers.ScanRunner(core.run_full_scan)


# ───────────────────────── Вхід ─────────────────────────
def gate():
    if st.session_state.get("auth"):
        return
    st.title("🔐 Stock Scanner — вхід")
    expected = os.environ.get("APP_PASSWORD", "").strip()
    if not expected:
        st.error("Пароль доступу не задано, тому додаток закритий. У Streamlit Cloud відкрийте Settings → Secrets "
                 "і додайте рядок:  APP_PASSWORD = \"ваш-довгий-пароль\"")
        st.stop()
    guard = get_guard()
    wait = guard.locked_for()
    if wait:
        st.error(f"Забагато невдалих спроб. Спробуйте за {wait} с.")
    with st.form("login"):
        pwd = st.text_input("Пароль", type="password")
        submitted = st.form_submit_button("Увійти", type="primary", disabled=bool(wait))
    if submitted and not guard.locked_for():
        if web_helpers.password_ok(pwd, expected):
            guard.reset()
            st.session_state["auth"] = True
            st.rerun()
        else:
            guard.register_fail()
            st.error("Невірний пароль.")
    st.stop()


gate()

# ───────────────────────── Дані ─────────────────────────
runner = get_runner()


def current_scan():
    """(scan_time, кандидати, висновок, переможці, ринок|None): з пам'яті сервера або з бази."""
    res = runner.snapshot()["result"]
    if res:
        scan_time, cands, verdict, winners, market = res
        return scan_time, cands, verdict, winners, market
    scan_time, cands, winners = journal.get_latest_scan()
    _t, verdict = journal.get_latest_verdict()
    return scan_time, cands, verdict, winners, None


@st.cache_data(ttl=600, show_spinner=False)
def load_history(ticker):
    df = yf.Ticker(ticker).history(period="3mo")
    if df.empty:
        raise ValueError("немає історичних даних")
    return df[["Close"]]


def candidate_info_text(c):
    d52 = c.get("dist_52w")
    return (f"Регіон: {c['region']}; ціна ${c['price']}; капіталізація ${c['market_cap_b']} млрд; скоринг {c['score']}/100; "
            f"RSI {c['rsi']}; відносний обсяг {c['rel_volume']}x; сила vs S&P (5д) {num(c['rs_5d']):+.2f}%; "
            f"ціль Волл-стріт {num(c['upside_pct']):+.1f}% ({c.get('rec_key')}); "
            f"до 52W high {'н/д' if d52 is None else f'{d52}%'}; днів до звіту {c['days_to_earnings']}; "
            f"план: {c['shares']} акцій, стоп ${c['stop_loss']}, ціль ${c['target_price']}; новини: {c['news']}")


# ───────────────────────── Шапка і скан ─────────────────────────
st.title("📈 Сканер акцій")
st.caption("Interactive Brokers · США, Європа, Азія, Австралія · від $50 млрд. Це ідеї для аналізу, а не фінансова порада: "
           "програма нічого не купує і не продає.".replace("$", r"\$"))
show_flash()
if not config.has_gemini_key():
    names = visible_secret_names()
    raw = os.environ.get("GEMINI_API_KEY", "").strip()
    why = ("ключ є, але містить слово YOUR/ВСТАВТЕ — це схоже на заготовку, а не справжній ключ" if raw
           else "у Secrets немає рядка GEMINI_API_KEY на верхньому рівні (перевірте назву й що перед ним немає заголовка [...])")
    st.warning(f"GEMINI_API_KEY не підхопився: {why}. Імена секретів, які бачить додаток: "
               f"{', '.join(names) if names else 'жодного'}. Скан працюватиме, але без вибору переможців "
               "і «критичного аналізу».")

snap0 = runner.snapshot()
if st.button("🔍 Сканувати світ", type="primary", disabled=snap0["running"], **BTN):
    runner.start()
    st.session_state["was_running"] = True
    st.rerun()


@st.fragment(run_every=2 if snap0["running"] else None)
def scan_status():
    snap = runner.snapshot()
    if snap["running"]:
        st.session_state["was_running"] = True
        st.progress(min(max(snap["frac"], 0.0), 1.0),
                    text=esc(f"{snap['msg']}  ·  {fmt_elapsed(time.time() - snap['started'])}"))
        st.caption("Скан іде на сервері (1–3 хв). Якщо екран телефона заблокується — просто відкрийте сторінку ще раз.")
    elif st.session_state.pop("was_running", False):
        st.rerun()   # скан щойно завершився — перемалювати всю сторінку з новими даними
    elif snap["error"]:
        st.error(esc(f"Скан завершився помилкою: {snap['error']}"))


scan_status()

scan_time, cands, verdict, winners, market = current_scan()

tab_radar, tab_paper, tab_port, tab_journal = st.tabs(["📡 Радар", "🧪 Тест-угоди", "💼 Портфель", "📒 Журнал"])


# ───────────────────────── Радар ─────────────────────────
def render_details(c):
    is_win = c["ticker"] in winners
    price, stop, target = num(c["price"]), num(c["stop_loss"]), num(c["target_price"])
    shares = int(num(c["shares"], 1)) or 1

    st.subheader(f"{c['ticker']} · {c['region']}")
    st.caption(esc(f"кап. ${c['market_cap_b']} млрд" + ("  ·  ★ вибір Gemini" if is_win else "")))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Ціна", f"{price:.2f} $")
    m2.metric("Акцій за планом", shares)
    if price > 0 and target > 0:
        m3.metric("Ціль (ATR×3)", f"{target:.2f} $", f"{(target / price - 1) * 100:+.1f}%")
    if price > 0 and stop > 0:
        m4.metric("Стоп (ATR×1.5)", f"{stop:.2f} $", f"{(stop / price - 1) * 100:+.1f}%")
    st.caption("Стоп-ордер треба виставити на IBKR окремо — програма його не виконує. "
               f"Бюджет угоди: {config.BUDGET_PER_TRADE:,.0f} $.")

    d52 = c.get("dist_52w")
    rows = [("Скоринг", f"{c['score']} / 100"), ("RSI (14)", c["rsi"]), ("Відносний обсяг", f"{c['rel_volume']}x"),
            ("Сила vs S&P 500 (5д)", f"{num(c['rs_5d']):+.2f}%"),
            ("Ціль Волл-стріт", f"{num(c['upside_pct']):+.1f}% ({c.get('rec_key') or '—'})"),
            ("До 52W high", "н/д" if d52 is None else f"{d52}%"), ("До звіту", f"{c['days_to_earnings']} дн.")]
    st.markdown("\n".join(f"- **{k}:** {esc(v)}" for k, v in rows))

    try:
        hist = load_history(c["ticker"])
        fig = go.Figure()
        fig.add_scatter(x=hist.index, y=hist["Close"], name="Ціна закриття", line=dict(width=2.4))
        fig.add_scatter(x=hist.index, y=hist["Close"].rolling(50).mean(), name="SMA 50", line=dict(dash="dash"))
        if target > 0:
            fig.add_hline(y=target, line_dash="dash", line_color="#34C759", annotation_text=f"Ціль {target:.2f}")
        if stop > 0:
            fig.add_hline(y=stop, line_dash="dash", line_color="#FF3B30", annotation_text=f"Стоп {stop:.2f}")
        fig.update_layout(height=380, margin=dict(l=8, r=8, t=30, b=8), legend=dict(orientation="h", y=1.12),
                          title=f"{c['ticker']} · 3 місяці та рівні плану")
        st.plotly_chart(fig, **PLOT)
    except Exception as e:  # noqa: BLE001
        st.warning(esc(f"Не вдалося побудувати графік: {e}"))

    with st.expander("Останні новини"):
        st.markdown(esc(c["news"]).replace(" | ", "\n\n") or "—")

    st.markdown("**Дії**")
    a1, a2 = st.columns(2)
    with a1, st.form(f"paper_{c['ticker']}"):
        st.caption("🧪 Тестова угода — гроші не витрачаються")
        sh = st.number_input("Акцій", min_value=1, value=shares, step=1, key=f"p_sh_{c['ticker']}")
        pr = st.number_input("Ціна входу, $", min_value=0.01, value=max(price, 0.01), step=0.01, format="%.2f",
                             key=f"p_pr_{c['ticker']}")
        if st.form_submit_button("Якби я купив (тест)"):
            try:
                journal.add_paper_trade(c["ticker"], pr, int(sh))
                flash(f"Тестову угоду {c['ticker']} додано — дивіться вкладку «Тест-угоди».")
            except ValueError as e:
                flash(str(e), "error")
            st.rerun()
    with a2, st.form(f"real_{c['ticker']}"):
        st.caption("💼 Записати реальну купівлю (облік; ордер ви ставите на IBKR самі)")
        sh2 = st.number_input("Куплено акцій", min_value=1, value=shares, step=1, key=f"r_sh_{c['ticker']}")
        pr2 = st.number_input("Ціна виконання, $", min_value=0.01, value=max(price, 0.01), step=0.01, format="%.2f",
                              key=f"r_pr_{c['ticker']}")
        if st.form_submit_button("Записати в портфель"):
            if stop > 0 and target > 0:
                journal.add_position(c["ticker"], pr2, int(sh2), stop, target)
                flash(f"Купівлю {c['ticker']} записано в портфель.")
            else:
                flash("Для цього кандидата немає рівнів стопу/цілі — запис неможливий.", "error")
            st.rerun()

    key = f"dossier:{c['ticker']}"
    if st.button("🕵️ Критичний аналіз з інтернету (Gemini)", key=f"dos_btn_{c['ticker']}", **BTN):
        with st.spinner("Збираємо новини та ризики…"):
            try:
                st.session_state[key] = core.get_deep_dossier(c["ticker"], candidate_info_text(c))
            except Exception as e:  # noqa: BLE001
                st.session_state[key] = (f"Помилка: {e}", f"Помилка: {e}", [])
    if key in st.session_state:
        minus_txt, plus_txt, links = st.session_state[key]
        d1, d2 = st.columns(2)
        d1.markdown("#### 🔻 Мінуси, критика, ризики")
        d1.markdown(esc(minus_txt))
        d2.markdown("#### 🔺 Плюси, драйвери, висновки")
        d2.markdown(esc(plus_txt))
        st.markdown("**Першоджерела**")
        for title, url in links:
            if str(url).startswith(("http://", "https://")):
                st.link_button(str(title)[:100], url)


def render_radar():
    st.caption(f"Останній скан: {scan_time or 'ще не було'}  ·  час сервера (на Streamlit Cloud — UTC)")
    if market:
        c1, c2, c3 = st.columns(3)
        c1.metric("SPY, 5 днів", f"{market['spy_5d']:+.2f}%")
        c2.metric("VIX", market["vix"])
        c3.metric("Режим ринку", market["regime"].split(" (")[0].capitalize())
    stats = (market or {}).get("stats") or {}
    if stats:
        hint = web_helpers.funnel_hint(stats, len(cands))
        with st.expander("🔬 Воронка скану: на якому етапі відсіялись акції", expanded=not cands):
            if hint:
                st.warning(hint)
            st.dataframe(pd.DataFrame(web_helpers.funnel_rows(stats), columns=["Етап", "Компаній"]),
                         hide_index=True, **TABLE)

    st.subheader("Висновок Gemini")
    with st.container(border=True):
        st.markdown(esc(verdict))

    st.subheader("Кандидати")
    if not cands:
        st.info("Кандидатів немає. Натисніть «Сканувати світ».")
        return
    df = pd.DataFrame([{
        "★": "★" if c["ticker"] in winners else "", "Тікер": c["ticker"], "Регіон": c["region"],
        "Ціна $": c["price"], "Кап. $B": c["market_cap_b"], "RSI": c["rsi"], "Обсяг ×": c["rel_volume"],
        "Сила 5д %": c["rs_5d"], "Ціль WS %": c["upside_pct"], "Бали": c["score"]} for c in cands])
    st.dataframe(df, hide_index=True, **TABLE)

    labels = {c["ticker"]: f"{'★ ' if c['ticker'] in winners else ''}{c['ticker']} · {c['region']} · {c['score']} балів"
              for c in cands}
    pick = st.selectbox("Деталі кандидата", list(labels), format_func=labels.get)
    render_details(next(c for c in cands if c["ticker"] == pick))


# ───────────────────────── Тест-угоди ─────────────────────────
def render_paper():
    trades = journal.get_paper_trades()
    total = 0.0
    rows = []
    for tid, ticker, bdate, bprice, shares, last, last_time in trades:
        price = last if last else bprice
        usd, pct = journal.paper_pnl(bprice, shares, price)
        total += usd
        rows.append({"ID": tid, "Тікер": ticker, "Дата": bdate, "Вхід $": bprice, "Акцій": shares,
                     "Зараз $": price, "P&L $": usd, "P&L %": pct, "Ціна оновлена": last_time or "—"})
    st.metric("Результат тестових угод", f"{'+' if total > 0 else '−' if total < 0 else ''}{abs(total):,.2f} $")
    st.caption("Гроші не витрачаються. P&L = (поточна ціна − вхід) × акцій − комісії IBKR туди-назад.")
    if not rows:
        st.info("Тестових угод ще немає: оберіть кандидата на вкладці «Радар» і натисніть «Якби я купив».")
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, **TABLE)
    b1, b2 = st.columns(2)
    if b1.button("↻ Оновити ціни", key="paper_refresh", **BTN):
        with st.spinner("Оновлюємо ціни…"):
            journal.update_paper_prices(core.get_current_prices(sorted({r["Тікер"] for r in rows})))
        st.rerun()
    with b2, st.form("paper_delete"):
        ids = [r["ID"] for r in rows]
        del_id = st.selectbox("Видалити угоду", ids,
                              format_func=lambda i: next(f"ID {r['ID']} · {r['Тікер']} · {r['Акцій']} шт." for r in rows if r["ID"] == i))
        if st.form_submit_button("Видалити"):
            journal.delete_paper_trade(del_id)
            flash(f"Угоду ID {del_id} видалено.")
            st.rerun()


# ───────────────────────── Портфель ─────────────────────────
def render_portfolio():
    st.warning("Правило IBKR Cash Account: якщо акція куплена за нерозраховані кошти, не продавайте її раніше "
               "дати розрахунку (T+1) — інакше Good Faith Violation.")
    prices = st.session_state.setdefault("last_prices", {})
    positions = journal.get_open_positions()
    if not positions:
        st.info("Відкритих позицій немає. Додати: вкладка «Радар» → кандидат → «Записати в портфель».")
        return
    rows, alerts = [], []
    for pid, ticker, bdate, bprice, shares, stop, target, settled in positions:
        p = prices.get(ticker)
        state = core.position_state(p, stop, target) if p is not None else "—"
        if "СТОП" in state or "ЦІЛЬ" in state:
            alerts.append(f"{ticker} (ID {pid}): {state}, ціна {p} $")
        rows.append({"ID": pid, "Тікер": ticker, "Дата купівлі": bdate, "Вхід $": bprice, "Акцій": shares,
                     "Стоп $": stop, "Ціль $": target, "T+1": settled, "Зараз $": p, "Статус": state})
    if alerts:
        st.error("Увага: рівні плану досягнуто\n\n" + "\n".join(f"- {esc(a)}" for a in alerts) +
                 "\n\nПрограма нічого не продає — рішення та ордер на IBKR за вами.")
    st.dataframe(pd.DataFrame(rows), hide_index=True, **TABLE)
    if st.button("↻ Оновити ціни та стопи", key="port_refresh", **BTN):
        with st.spinner("Оновлюємо ціни…"):
            fresh = core.get_current_prices(sorted({r["Тікер"] for r in rows}))
        prices.update({t: p for t, p in fresh.items() if p is not None})
        st.rerun()

    with st.form("close_position"):
        st.markdown("**Закрити позицію в журналі** (після того, як ви продали на IBKR)")
        pos_id = st.selectbox("Позиція", [r["ID"] for r in rows],
                              format_func=lambda i: next(f"ID {r['ID']} · {r['Тікер']} · {r['Акцій']} шт. · вхід {r['Вхід $']}"
                                                         for r in rows if r["ID"] == i))
        row = next(r for r in rows if r["ID"] == pos_id)
        early = datetime.now().strftime("%Y-%m-%d") < str(row["T+1"])
        sell = st.number_input("Реальна ціна виконання продажу, $", min_value=0.0, value=float(row["Зараз $"] or 0.0),
                               step=0.01, format="%.2f")
        confirm = True
        if early:
            confirm = st.checkbox(f"Дата розрахунку T+1 для {row['Тікер']} — {row['T+1']}. Якщо купівля була за "
                                  "нерозраховані кошти, продаж раніше призведе до Good Faith Violation. Розумію і продовжую.")
        if st.form_submit_button("Закрити позицію"):
            if sell <= 0:
                flash("Введіть додатну ціну продажу.", "error")
            elif not confirm:
                flash("Підтвердіть застереження T+1 і спробуйте ще раз.", "error")
            else:
                pnl = journal.close_position(pos_id, sell)
                if pnl is None:
                    flash("Позицію не знайдено або вона вже закрита.", "warning")
                else:
                    flash(f"Позицію {row['Тікер']} закрито по {sell} $. Чистий P&L (з комісіями): {pnl:+,.2f} $")
            st.rerun()


# ───────────────────────── Журнал + резервні копії ─────────────────────────
def render_journal():
    closed = journal.get_closed_positions()
    total = sum((h[6] or 0.0) for h in closed)
    st.metric("Загальний чистий P&L", f"{total:+,.2f} $")
    if closed:
        st.dataframe(pd.DataFrame(closed, columns=["Тікер", "Дата купівлі", "Ціна купівлі", "Дата продажу",
                                                   "Ціна продажу", "Акцій", "Чистий P&L $"]), hide_index=True, **TABLE)
    else:
        st.info("Закритих угод ще немає.")

    st.divider()
    st.subheader("Резервна копія")
    st.warning("Файлова система Streamlit Cloud тимчасова: після перезапуску сервера база (портфель, тест-угоди, журнал) "
               "зникає. Робіть копію після важливих змін і відновлюйте її тут.")
    try:
        data = web_helpers.snapshot_db_bytes(config.DB_PATH)
    except Exception as e:  # noqa: BLE001
        data = b""
        st.error(esc(f"Не вдалося підготувати копію: {e}"))
    if data:
        st.download_button("⬇️ Завантажити копію бази", data,
                           file_name=f"stock_scanner_{datetime.now():%Y%m%d_%H%M}.db",
                           mime="application/octet-stream", **_stretch(st.download_button))
    up = st.file_uploader("Відновити з копії (.db)", type=["db", "sqlite", "sqlite3"])
    if up is not None and st.button("♻️ Відновити базу з цього файлу", **BTN):
        ok, msg = web_helpers.restore_backup(up.getvalue(), config.DB_PATH)
        if ok:
            journal.init_db()   # домігрувати схему, якщо копія зі старішої версії
        flash(msg, "success" if ok else "error")
        st.rerun()


with tab_radar:
    render_radar()
with tab_paper:
    render_paper()
with tab_port:
    render_portfolio()
with tab_journal:
    render_journal()
