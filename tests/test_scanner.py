"""Запуск: python -m pytest tests -q   (мережа не потрібна — усе замоковано)."""
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402
import core    # noqa: E402
import journal  # noqa: E402

NY = ZoneInfo("America/New_York")


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(config, "CAP_CACHE_PATH", str(tmp_path / "caps.json"))


def make_df(n=80, end="2026-11-20", start_price=50.0, drift=0.1, vol=1_000_000, seed=1):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=end, periods=n, tz="America/New_York")
    close = start_price + np.cumsum(rng.normal(drift, 0.5, n))
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close,
                         "Volume": vol * (1 + rng.random(n) * 0.2)}, index=idx)


# ───── T+1 / свята ─────
def test_settlement_skips_weekend_and_holiday():
    assert journal.calculate_settlement_date(datetime(2026, 11, 25)) == "2026-11-27"   # День подяки 26.11
    assert journal.calculate_settlement_date(datetime(2026, 12, 4)) == "2026-12-07"    # пʼятниця → понеділок
    assert journal.calculate_settlement_date(datetime(2026, 12, 24)) == "2026-12-28"   # Різдво 25.12 + вікенд
    assert journal.calculate_settlement_date(datetime(2026, 12, 7)) == "2026-12-08"


# ───── Gemini winners ─────
@pytest.mark.parametrize("text,expected", [
    ("WINNERS: AAPL, MSFT\nобґрунтування", ["AAPL", "MSFT"]),
    ("**WINNERS:** AAPL\nтекст", ["AAPL"]),
    ("WINNERS: NONE\nринок штормить", []),
    ("WINNERS: AAPL, MSFT, V\n", ["AAPL", "MSFT"]),            # максимум 2
    ("WINNERS: HACK, AAPL\n", ["AAPL"]),                       # невалідні тікери відкидаються
    ("Рекомендую F та V, бо Factors сильні", []),              # без рядка WINNERS — нічого не вгадуємо
])
def test_parse_winners(text, expected):
    _, w = core.parse_winners(text, {"AAPL", "MSFT", "V", "F"})
    assert w == expected


def test_parse_winners_strips_line():
    body, _ = core.parse_winners("WINNERS: AAPL\nрядок 2", {"AAPL"})
    assert body == "рядок 2"


def test_storm_blocks_winners_without_api(monkeypatch):
    monkeypatch.setattr(config, "BLOCK_WINNERS_IN_STORM", True)
    verdict, w = core.ask_gemini([{"ticker": "AAPL"}], {"regime": "ШТОРМ (Підвищений ризик)", "vix": 30, "spy_5d": -3})
    assert w == [] and "ШТОРМ" in verdict


# ───── Earnings ─────
class FakeStock:
    def __init__(self, cal=None, raises=False):
        self._cal, self._raises = cal, raises

    @property
    def calendar(self):
        if self._raises:
            raise RuntimeError("boom")
        return self._cal


TODAY = date(2026, 12, 6)


def test_earnings_future_date():
    s = FakeStock({"Earnings Date": [date(2026, 12, 20)]})
    assert core.get_days_to_earnings(s, today=TODAY) == 14


def test_earnings_timestamp_and_datetime():
    s = FakeStock({"Earnings Date": [pd.Timestamp("2026-12-30")]})
    assert core.get_days_to_earnings(s, today=TODAY) == 24


def test_earnings_unknown_is_none_not_999():
    assert core.get_days_to_earnings(FakeStock({}), today=TODAY) is None
    assert core.get_days_to_earnings(FakeStock(None), today=TODAY) is None
    assert core.get_days_to_earnings(FakeStock(raises=True), today=TODAY) is None
    assert core.get_days_to_earnings(FakeStock({"Earnings Date": [date(2026, 1, 1)]}), today=TODAY) is None  # лише минулі


def test_earnings_info_fallback():
    ts = datetime(2026, 12, 26, tzinfo=timezone.utc).timestamp()
    assert core.get_days_to_earnings(FakeStock({}), {"earningsTimestamp": ts}, today=TODAY) == 20


def test_filter_window_matches_horizon():
    assert config.MIN_DAYS_TO_EARNINGS > config.HOLD_HORIZON_DAYS


# ───── Індикатори / незавершена свічка ─────
def test_trim_incomplete_candle():
    df = make_df(end="2026-12-04")                          # п'ятниця
    during = datetime(2026, 12, 4, 11, 0, tzinfo=NY)
    after = datetime(2026, 12, 4, 17, 0, tzinfo=NY)
    next_day = datetime(2026, 12, 7, 11, 0, tzinfo=NY)
    assert len(core.trim_incomplete(df, during)) == len(df) - 1
    assert len(core.trim_incomplete(df, after)) == len(df)
    assert len(core.trim_incomplete(df, next_day)) == len(df)


def test_rel_volume_ignores_partial_today():
    df = make_df(end="2026-12-04", vol=1_000_000)
    df.iloc[-1, df.columns.get_loc("Volume")] = 50_000       # неповний об'єм сьогодні
    during = datetime(2026, 12, 4, 11, 0, tzinfo=NY)
    m = core.compute_metrics(df, 0.0, now=during)
    assert 0.8 < m["rel_vol"] < 1.3                            # а не ~0.05, як у v6
    m_after = core.compute_metrics(df, 0.0, now=datetime(2026, 12, 4, 17, 0, tzinfo=NY))
    assert m_after["rel_vol"] < 0.1


def test_indicators_ranges():
    m = core.compute_metrics(make_df(), 1.0, now=datetime(2026, 12, 6, tzinfo=NY))
    assert 0 <= m["rsi"] <= 100 and m["atr"] > 0
    assert m["rs_5d"] == pytest.approx(m["stock_5d"] - 1.0)


def test_metrics_none_on_short_history():
    assert core.compute_metrics(make_df(n=30), 0.0) is None


# ───── Кеш капіталізації ─────
def test_market_caps_cache(monkeypatch):
    calls = []
    monkeypatch.setattr(core, "_fetch_market_cap", lambda t: calls.append(t) or {"A": 9e10, "B": None}[t])
    cache = {}
    r1 = core.get_market_caps(["A", "B"], cache)
    assert r1 == {"A": 9e10, "B": None} and "A" in cache and "B" not in cache
    calls.clear()
    core.get_market_caps(["A"], cache)
    assert calls == []                                          # з кешу
    cache["A"]["ts"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    core.get_market_caps(["A"], cache)
    assert calls == ["A"]                                       # прострочений кеш — перезапит


# ───── Етап 1: капіталізація ДО обрізання ─────
def test_prescreen_cap_filter_before_limit(monkeypatch):
    tickers = [f"T{i}" for i in range(10)]
    frames = {t: make_df(seed=i) for i, t in enumerate(tickers)}
    data = pd.concat(frames, axis=1)                           # MultiIndex: (ticker, field)
    monkeypatch.setattr(core.yf, "download", lambda *a, **k: data)
    # лише T7, T8, T9 мають $50B+
    caps = {t: (9e10 if t in ("T7", "T8", "T9") else 1e9) for t in tickers}
    monkeypatch.setattr(core, "get_market_caps", lambda ts, cache: {t: caps[t] for t in ts})
    monkeypatch.setattr(config, "PRE_SCREEN_LIMIT", 3)
    monkeypatch.setattr(config, "MIN_PRICE", 0)
    monkeypatch.setattr(config, "MAX_PRICE", 10_000)
    stats = {}
    res = core.batch_prescreen(tickers, 0.0, stats=stats)
    assert sorted(r["ticker"] for r in res) == ["T7", "T8", "T9"]   # у v6 тут було б ~0–1
    assert stats["cap_small"] == 7


# ───── Журнал ─────
def test_position_lifecycle_and_validation():
    journal.add_position("AAPL", 100.0, 5, 95.0, 110.0)
    pid = journal.get_open_positions()[0][0]
    with pytest.raises(ValueError):
        journal.close_position(pid, 0)
    pnl = journal.close_position(pid, 110.0)
    assert pnl == pytest.approx(50 - 0.70)
    assert journal.close_position(pid, 120.0) is None          # повторне закриття заборонене
    assert journal.get_open_positions() == [] and len(journal.get_closed_positions()) == 1


def test_migration_from_v6_schema():
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("CREATE TABLE scans (id INTEGER PRIMARY KEY AUTOINCREMENT, scan_time TEXT, ticker TEXT, region TEXT, price REAL,"
                 " market_cap_b REAL, rsi REAL, atr_pct REAL, rel_volume REAL, rs_5d REAL, upside_pct REAL,"
                 " days_to_earnings INTEGER, score INTEGER, news_summary TEXT)")
    conn.commit(); conn.close()
    journal.init_db()
    journal.init_db()                                           # ідемпотентність
    cols = {r[1] for r in sqlite3.connect(config.DB_PATH).execute("PRAGMA table_info(scans)")}
    assert {"stop_loss", "ret_5d", "ret_10d", "is_winner"} <= cols


def test_forward_returns_backfill():
    journal.init_db()
    cand = {"ticker": "AAA", "region": "США", "price": 100.0, "market_cap_b": 90, "rsi": 50, "atr_pct": 2, "rel_volume": 1.2,
            "rs_5d": 1, "upside_pct": 10, "days_to_earnings": 30, "score": 80, "news": "", "stop_loss": 95,
            "target_price": 110, "shares": 4, "rec_key": "BUY"}
    journal.save_scan("2026-11-02 10:00:00", [cand], ["AAA"])
    idx = pd.bdate_range("2026-11-02", periods=15, tz="America/New_York")
    s = pd.Series(np.arange(100.0, 115.0), index=idx)           # 11-02 = 100, далі +1 щодня

    def fake_dl(tickers, start):
        return {"AAA": s}
    assert journal.fill_forward_returns(fake_dl, today=date(2026, 12, 6)) == 1
    row = sqlite3.connect(config.DB_PATH).execute("SELECT ret_5d, ret_10d, is_winner FROM scans").fetchone()
    assert row == (5.0, 10.0, 1)                                # 5-й та 10-й торговий день ПІСЛЯ скану
    assert journal.fill_forward_returns(fake_dl, today=date(2026, 12, 6)) == 0


def test_position_state():
    assert "СТОП" in core.position_state(94, 95, 110)
    assert "ЦІЛЬ" in core.position_state(111, 95, 110)
    assert "плані" in core.position_state(100, 95, 110)
    assert core.position_state(None, 95, 110) == "—"


# ───── Повний скан з моками ─────
class FakeTicker:
    INFO = {
        "GOOD": dict(marketCap=9e10, currency="USD", targetMeanPrice=70, recommendationKey="buy", fiftyTwoWeekHigh=80, country="United States"),
        "SOON": dict(marketCap=9e10, currency="USD", targetMeanPrice=70, recommendationKey="buy", fiftyTwoWeekHigh=80, country="United States"),
        "UNKN": dict(marketCap=9e10, currency="USD", targetMeanPrice=70, recommendationKey="buy", fiftyTwoWeekHigh=80, country="United States"),
        "EURO": dict(marketCap=9e10, currency="EUR", targetMeanPrice=70, recommendationKey="buy", fiftyTwoWeekHigh=80, country="Germany"),
    }
    CAL = {"GOOD": {"Earnings Date": [date.today() + timedelta(days=40)]},
           "SOON": {"Earnings Date": [date.today() + timedelta(days=10)]},
           "UNKN": {}, "EURO": {"Earnings Date": [date.today() + timedelta(days=40)]}}

    def __init__(self, t):
        self.t = t
        self.info = self.INFO[t]
        self.calendar = self.CAL[t]
        self.news = [{"content": {"title": "Headline\nwith   newline"}}]


def test_full_scan_end_to_end(monkeypatch):
    names = ["GOOD", "SOON", "UNKN", "EURO"]
    frames = {t: make_df(seed=i + 3) for i, t in enumerate(names)}
    data = pd.concat(frames, axis=1)
    monkeypatch.setattr(core, "get_market_regime", lambda: {"spy_5d": 0.5, "vix": 14.0, "regime": "СПОКІЙНИЙ (Сприятливий)"})
    monkeypatch.setattr(core, "get_global_universe", lambda progress_cb=None: names)
    monkeypatch.setattr(core.yf, "download", lambda *a, **k: data)
    monkeypatch.setattr(core, "get_market_caps", lambda ts, cache: {t: 9e10 for t in ts})
    monkeypatch.setattr(core.yf, "Ticker", FakeTicker)
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    monkeypatch.setattr(core, "ask_gemini", lambda top, m: ("WINNERS ok", [top[0]["ticker"]]))
    monkeypatch.setattr(journal, "fill_forward_returns", lambda *a, **k: 0)
    monkeypatch.setattr(config, "MIN_PRICE", 0)
    monkeypatch.setattr(config, "MAX_PRICE", 10_000)
    monkeypatch.setattr(config, "BUDGET_PER_TRADE", 10_000.0)

    scan_time, cands, verdict, winners, market = core.run_full_scan()
    assert [c["ticker"] for c in cands] == ["GOOD"]                 # SOON, UNKN (невідома дата), EURO (не USD) відсіяні
    st = market["stats"]
    assert st["earnings_soon"] == 1 and st["earnings_unknown"] == 1 and st["non_usd"] == 1
    c = cands[0]
    assert c["shares"] >= 1 and 0 < c["stop_loss"] < c["price"] < c["target_price"]
    assert "\n" not in c["news"]
    with sqlite3.connect(config.DB_PATH) as conn:
        assert conn.execute("SELECT ticker, shares, is_winner FROM scans").fetchall() == [("GOOD", c["shares"], 1)]
        assert conn.execute("SELECT winners_csv FROM verdicts").fetchone() == ("GOOD",)


def test_scan_lock_prevents_overlap():
    assert core._scan_lock.acquire(blocking=False)
    try:
        with pytest.raises(core.ScanBusy):
            core.run_full_scan()
    finally:
        core._scan_lock.release()


# ───── Тестові (паперові) угоди ─────
def test_paper_pnl_math():
    usd, pct = journal.paper_pnl(100.0, 2, 110.0)          # +20 − 0.70 комісій
    assert usd == pytest.approx(19.30) and pct == pytest.approx(9.65)
    usd, pct = journal.paper_pnl(100.0, 2, 90.0)
    assert usd == pytest.approx(-20.70) and pct < 0


def test_paper_trade_lifecycle_and_persisted_prices():
    journal.add_paper_trade("AAPL", 100.0, 2)
    journal.add_paper_trade("AAPL", 101.0, 1)
    journal.add_paper_trade("MSFT", 50.0, 3)
    with pytest.raises(ValueError):
        journal.add_paper_trade("X", 10.0, 0)
    with pytest.raises(ValueError):
        journal.add_paper_trade("X", -1, 1)
    # "перезапуск": дані та остання ціна лишаються в БД
    journal.update_paper_prices({"AAPL": 105.5, "MSFT": None})
    rows = {r[0]: r for r in journal.get_paper_trades()}
    assert len(rows) == 3
    aapl = [r for r in rows.values() if r[1] == "AAPL"]
    assert all(r[5] == 105.5 for r in aapl)                  # обидві угоди AAPL оновлено
    msft = [r for r in rows.values() if r[1] == "MSFT"][0]
    assert msft[5] == 50.0                                    # None не затирає останню ціну
    journal.delete_paper_trade(msft[0])
    assert len(journal.get_paper_trades()) == 2
