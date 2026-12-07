"""Тести веб-частини без Streamlit: python -m pytest tests -q"""
import os
import sqlite3
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config       # noqa: E402
import journal      # noqa: E402
import web_helpers  # noqa: E402


@pytest.fixture(autouse=True)
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "t.db"))


def wait_done(runner, timeout=3.0):
    t0 = time.time()
    while runner.snapshot()["running"] and time.time() - t0 < timeout:
        time.sleep(0.01)
    assert not runner.snapshot()["running"]


# ───── ScanRunner ─────
def test_runner_success_and_progress():
    def fake(progress_cb):
        progress_cb("крок 1", 0.4)
        progress_cb("крок 0", 0.2)          # прогрес не повертається назад
        return ("t", [], "v", [], {"regime": "x"})
    r = web_helpers.ScanRunner(fake)
    assert r.start() is True
    wait_done(r)
    s = r.snapshot()
    assert s["error"] is None and s["result"][2] == "v" and s["frac"] == 1.0 and s["finished"] > 0


def test_runner_rejects_second_start_while_running():
    gate = threading.Event()
    r = web_helpers.ScanRunner(lambda progress_cb: gate.wait(2) or ("t", [], "v", [], {}))
    assert r.start() is True
    assert r.start() is False
    assert r.snapshot()["running"] is True
    gate.set()
    wait_done(r)


def test_runner_error_is_reported_not_raised():
    def boom(progress_cb):
        raise RuntimeError("yahoo недоступний")
    r = web_helpers.ScanRunner(boom)
    r.start()
    wait_done(r)
    s = r.snapshot()
    assert "yahoo недоступний" in s["error"] and s["running"] is False
    assert r.start() is True                 # після помилки можна запустити знову
    wait_done(r)


# ───── Пароль ─────
def test_password_ok():
    assert web_helpers.password_ok("abc", "abc")
    assert not web_helpers.password_ok("abd", "abc")
    assert not web_helpers.password_ok("", "")           # порожній пароль не пускає
    assert not web_helpers.password_ok("x", None)


def test_auth_guard_locks_and_expires():
    now = [1000.0]
    g = web_helpers.AuthGuard(max_attempts=3, window=100, lock_seconds=60, clock=lambda: now[0])
    assert g.locked_for() == 0
    g.register_fail(); g.register_fail()
    assert g.locked_for() == 0
    g.register_fail()
    assert g.locked_for() == 60
    now[0] += 61
    assert g.locked_for() == 0
    g.register_fail(); g.register_fail()                 # лічильник почався з нуля
    assert g.locked_for() == 0


def test_auth_guard_old_failures_expire():
    now = [0.0]
    g = web_helpers.AuthGuard(max_attempts=3, window=10, lock_seconds=60, clock=lambda: now[0])
    g.register_fail(); g.register_fail()
    now[0] += 11
    g.register_fail()                                    # попередні вийшли за вікно
    assert g.locked_for() == 0


# ───── Резервні копії ─────
def test_backup_roundtrip(tmp_path):
    journal.add_paper_trade("AAPL", 100.0, 2)
    data = web_helpers.snapshot_db_bytes(config.DB_PATH)
    assert web_helpers.validate_backup(data) == (True, "OK")
    target = str(tmp_path / "restored" / "r.db")
    ok, _ = web_helpers.restore_backup(data, target)
    assert ok
    rows = sqlite3.connect(target).execute("SELECT ticker, shares FROM paper_trades").fetchall()
    assert rows == [("AAPL", 2)]


def test_restore_keeps_old_db_as_bak(tmp_path):
    journal.add_paper_trade("OLD", 10.0, 1)
    data = web_helpers.snapshot_db_bytes(config.DB_PATH)
    journal.add_paper_trade("NEW", 20.0, 1)
    ok, _ = web_helpers.restore_backup(data, config.DB_PATH)
    assert ok and os.path.exists(config.DB_PATH + ".bak")
    tickers = [r[1] for r in journal.get_paper_trades()]
    assert tickers == ["OLD"]
    bak = sqlite3.connect(config.DB_PATH + ".bak").execute("SELECT COUNT(*) FROM paper_trades").fetchone()[0]
    assert bak == 2


@pytest.mark.parametrize("bad", [b"", b"not a database at all", b"SQLite format 3\x00" + b"\x00" * 50])
def test_validate_rejects_garbage(bad):
    ok, _ = web_helpers.validate_backup(bad)
    assert ok is False


def test_validate_rejects_foreign_sqlite(tmp_path):
    p = tmp_path / "other.db"
    c = sqlite3.connect(p); c.execute("CREATE TABLE users (id INTEGER)"); c.commit(); c.close()
    ok, msg = web_helpers.validate_backup(p.read_bytes())
    assert ok is False and "scans" in msg


def test_restore_rejects_without_touching_db(tmp_path):
    journal.add_paper_trade("KEEP", 10.0, 1)
    ok, _ = web_helpers.restore_backup(b"junk", config.DB_PATH)
    assert not ok and [r[1] for r in journal.get_paper_trades()] == ["KEEP"]


# ───── journal.get_latest_scan ─────
def test_get_latest_scan():
    assert journal.get_latest_scan() == (None, [], [])
    base = {"region": "США", "price": 100.0, "market_cap_b": 90, "rsi": 50, "atr_pct": 2, "rel_volume": 1.2, "rs_5d": 1,
            "upside_pct": 10, "days_to_earnings": 30, "news": "n", "stop_loss": 95, "target_price": 110, "shares": 4,
            "rec_key": "BUY"}
    journal.save_scan("2026-11-01 10:00:00", [dict(base, ticker="OLD", score=99)], ["OLD"])
    journal.save_scan("2026-11-02 10:00:00", [dict(base, ticker="A", score=60), dict(base, ticker="B", score=80)], ["A"])
    t, cands, winners = journal.get_latest_scan()
    assert t == "2026-11-02 10:00:00"
    assert [c["ticker"] for c in cands] == ["B", "A"]        # за балами
    assert winners == ["A"] and cands[0]["news"] == "n" and cands[0]["dist_52w"] is None
