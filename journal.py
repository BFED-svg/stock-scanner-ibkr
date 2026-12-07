import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, date
import config


@contextmanager
def db():
    """Підключення до БД, яке гарантовано закривається (і комітить/відкочує)."""
    conn = sqlite3.connect(config.DB_PATH, timeout=30)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCAN_EXTRA_COLUMNS = {
    "stop_loss": "REAL",
    "target_price": "REAL",
    "shares": "INTEGER",
    "rec_key": "TEXT",
    "is_winner": "INTEGER DEFAULT 0",
    "ret_5d": "REAL",    # фактична зміна ціни через 5 торгових днів після скану, %
    "ret_10d": "REAL",   # ... через 10 торгових днів, %
}


def init_db():
    with db() as conn:
        cur = conn.cursor()
        cur.execute('''
            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_time TEXT, ticker TEXT, region TEXT, price REAL,
                market_cap_b REAL, rsi REAL, atr_pct REAL, rel_volume REAL,
                rs_5d REAL, upside_pct REAL, days_to_earnings INTEGER,
                score INTEGER, news_summary TEXT
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS verdicts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_time TEXT, ai_verdict TEXT, winners_csv TEXT
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS portfolio (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT, buy_date TEXT, buy_price REAL, shares INTEGER,
                stop_loss REAL, target_price REAL, settled_date TEXT,
                status TEXT DEFAULT 'OPEN', sell_date TEXT, sell_price REAL, pnl_usd REAL
            )
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS paper_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT, buy_date TEXT, buy_price REAL, shares INTEGER,
                last_price REAL, last_price_time TEXT
            )
        ''')
        # Міграція зі старих баз (v6): додаємо нові колонки, якщо їх немає.
        existing = {r[1] for r in cur.execute("PRAGMA table_info(scans)")}
        for col, typ in SCAN_EXTRA_COLUMNS.items():
            if col not in existing:
                cur.execute(f"ALTER TABLE scans ADD COLUMN {col} {typ}")


def is_trading_day(d):
    return d.weekday() < 5 and d not in config.US_MARKET_HOLIDAYS


def calculate_settlement_date(buy_dt):
    """T+1 з урахуванням вихідних і свят біржі США."""
    d = buy_dt.date() if isinstance(buy_dt, datetime) else buy_dt
    d += timedelta(days=1)
    while not is_trading_day(d):
        d += timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def add_position(ticker, price, shares, stop_loss, target_price):
    init_db()
    now = datetime.now()
    with db() as conn:
        conn.execute('''
            INSERT INTO portfolio (ticker, buy_date, buy_price, shares, stop_loss, target_price, settled_date, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN')
        ''', (ticker, now.strftime("%Y-%m-%d %H:%M"), float(price), int(shares),
              float(stop_loss), float(target_price), calculate_settlement_date(now)))


def close_position(pos_id, sell_price):
    """Закриває позицію за реальною ціною виконання. Повертає чистий P&L або None, якщо позиції немає."""
    sell_price = float(sell_price)
    if sell_price <= 0:
        raise ValueError("Ціна продажу має бути більшою за 0")
    with db() as conn:
        cur = conn.cursor()
        cur.execute("SELECT buy_price, shares FROM portfolio WHERE id = ? AND status = 'OPEN'", (int(pos_id),))
        row = cur.fetchone()
        if not row:
            return None
        buy_price, shares = row
        net_pnl = round((sell_price - buy_price) * shares - config.IBKR_COMMISSION * 2, 2)
        cur.execute('''
            UPDATE portfolio SET status = 'CLOSED', sell_date = ?, sell_price = ?, pnl_usd = ?
            WHERE id = ?
        ''', (datetime.now().strftime("%Y-%m-%d %H:%M"), sell_price, net_pnl, int(pos_id)))
        return net_pnl


def get_open_positions():
    init_db()
    with db() as conn:
        return conn.execute(
            "SELECT id, ticker, buy_date, buy_price, shares, stop_loss, target_price, settled_date "
            "FROM portfolio WHERE status = 'OPEN' ORDER BY id"
        ).fetchall()


def get_closed_positions():
    init_db()
    with db() as conn:
        return conn.execute(
            "SELECT ticker, buy_date, buy_price, sell_date, sell_price, shares, pnl_usd "
            "FROM portfolio WHERE status = 'CLOSED' ORDER BY id DESC"
        ).fetchall()


def get_latest_verdict():
    init_db()
    with db() as conn:
        row = conn.execute("SELECT scan_time, ai_verdict FROM verdicts ORDER BY id DESC LIMIT 1").fetchone()
    return row if row else ("Ще не сканувалось", "Натисніть 'Сканувати весь світ ($50B+)', щоб запустити глобальний пошук переможців.")


def get_latest_scan():
    """(scan_time | None, [кандидати у форматі core], [переможці]) — останній збережений скан.
    52W-відстань у базі не зберігається, тому dist_52w = None."""
    init_db()
    with db() as conn:
        conn.row_factory = sqlite3.Row
        last = conn.execute("SELECT scan_time FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        if not last:
            return None, [], []
        rows = conn.execute("SELECT * FROM scans WHERE scan_time = ? ORDER BY score DESC, id", (last[0],)).fetchall()
    cands, winners = [], []
    for r in rows:
        c = {"ticker": r["ticker"], "region": r["region"], "price": r["price"], "market_cap_b": r["market_cap_b"],
             "rsi": r["rsi"], "atr_pct": r["atr_pct"], "rel_volume": r["rel_volume"], "rs_5d": r["rs_5d"],
             "upside_pct": r["upside_pct"], "rec_key": r["rec_key"], "dist_52w": None,
             "days_to_earnings": r["days_to_earnings"], "score": r["score"], "shares": r["shares"],
             "stop_loss": r["stop_loss"], "target_price": r["target_price"], "news": r["news_summary"] or ""}
        cands.append(c)
        if r["is_winner"]:
            winners.append(r["ticker"])
    return last[0], cands, winners


def save_scan(scan_time, candidates, winners):
    win = set(winners)
    with db() as conn:
        conn.executemany('''
            INSERT INTO scans (scan_time, ticker, region, price, market_cap_b, rsi, atr_pct, rel_volume, rs_5d,
                               upside_pct, days_to_earnings, score, news_summary,
                               stop_loss, target_price, shares, rec_key, is_winner)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', [(scan_time, c["ticker"], c["region"], c["price"], c["market_cap_b"], c["rsi"], c["atr_pct"],
               c["rel_volume"], c["rs_5d"], c["upside_pct"], c["days_to_earnings"], c["score"], c["news"],
               c["stop_loss"], c["target_price"], c["shares"], c["rec_key"], 1 if c["ticker"] in win else 0)
              for c in candidates])


def save_verdict(scan_time, verdict, winners):
    with db() as conn:
        conn.execute("INSERT INTO verdicts (scan_time, ai_verdict, winners_csv) VALUES (?, ?, ?)",
                     (scan_time, verdict, ",".join(winners)))


def fill_forward_returns(download_fn, today=None):
    """Дозаповнює ret_5d / ret_10d для старих сканів, щоб можна було оцінити, чи скоринг щось передбачає.

    download_fn(tickers, start_date) -> {ticker: pandas.Series закриттів з DatetimeIndex}.
    Повертає кількість оновлених рядків.
    """
    init_db()
    today = today or date.today()
    with db() as conn:
        rows = conn.execute(
            "SELECT id, ticker, scan_time, price FROM scans "
            "WHERE (ret_5d IS NULL OR ret_10d IS NULL) AND price > 0"
        ).fetchall()
    due = []
    for rid, ticker, scan_time, price in rows:
        try:
            d = datetime.strptime(scan_time[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if (today - d).days >= 8:  # 5 торгових днів ≈ 7+ календарних
            due.append((rid, ticker, d, price))
    if not due:
        return 0
    earliest = min(d for _, _, d, _ in due)
    series = download_fn(sorted({t for _, t, _, _ in due}), earliest)
    updated = 0
    with db() as conn:
        for rid, ticker, d, price in due:
            s = series.get(ticker)
            if s is None or len(s) == 0:
                continue
            after = s[[idx.date() > d for idx in s.index]]  # торгові дні ПІСЛЯ дати скану
            r5 = round((float(after.iloc[4]) / price - 1) * 100, 2) if len(after) >= 5 else None
            r10 = round((float(after.iloc[9]) / price - 1) * 100, 2) if len(after) >= 10 else None
            if r5 is None and r10 is None:
                continue
            conn.execute("UPDATE scans SET ret_5d = COALESCE(?, ret_5d), ret_10d = COALESCE(?, ret_10d) WHERE id = ?",
                         (r5, r10, rid))
            updated += 1
    return updated


# ───────────────────────── Паперові (тестові) угоди ─────────────────────────

def add_paper_trade(ticker, price, shares):
    price, shares = float(price), int(shares)
    if price <= 0 or shares < 1:
        raise ValueError("Ціна має бути > 0, кількість акцій ≥ 1")
    init_db()
    with db() as conn:
        conn.execute("INSERT INTO paper_trades (ticker, buy_date, buy_price, shares, last_price, last_price_time) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (ticker, datetime.now().strftime("%Y-%m-%d %H:%M"), price, shares, price,
                      datetime.now().strftime("%Y-%m-%d %H:%M")))


def get_paper_trades():
    """[(id, ticker, buy_date, buy_price, shares, last_price, last_price_time)]"""
    init_db()
    with db() as conn:
        return conn.execute("SELECT id, ticker, buy_date, buy_price, shares, last_price, last_price_time "
                            "FROM paper_trades ORDER BY id DESC").fetchall()


def update_paper_prices(prices):
    """prices: {ticker: price|None}. Зберігає останню відому ціну, щоб P&L було видно одразу при запуску."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    with db() as conn:
        for t, p in prices.items():
            if p:
                conn.execute("UPDATE paper_trades SET last_price = ?, last_price_time = ? WHERE ticker = ?", (float(p), now, t))


def delete_paper_trade(trade_id):
    with db() as conn:
        conn.execute("DELETE FROM paper_trades WHERE id = ?", (int(trade_id),))


def paper_pnl(buy_price, shares, price, commission=None):
    """(P&L $ з комісіями туди-назад, P&L % від вкладеного). Комісія — як у реальних угодах."""
    commission = config.IBKR_COMMISSION if commission is None else commission
    usd = (price - buy_price) * shares - commission * 2
    invested = buy_price * shares
    return round(usd, 2), round(usd / invested * 100, 2) if invested else 0.0
