"""Допоміжна логіка веб-версії. Не залежить від Streamlit — тому легко тестується.

* ScanRunner  — запускає довгий скан у фоновому потоці, щоб він не зривався, коли телефон заблокує екран.
* AuthGuard   — спільний для всього сервера захист пароля від підбору.
* резервні копії SQLite — Streamlit Cloud не зберігає файли між перезапусками, тож базу можна вивантажити/відновити.
"""
import hmac
import math
import os
import sqlite3
import tempfile
import threading
import time


# ───────────────────────── Фоновий скан ─────────────────────────

class ScanRunner:
    """Один скан одночасно. Стан читається з будь-якої сесії через snapshot()."""

    def __init__(self, run_fn):
        self._run_fn = run_fn
        self._lock = threading.Lock()
        self._state = {"running": False, "msg": "", "frac": 0.0, "started": 0.0,
                       "finished": 0.0, "error": None, "result": None}

    def start(self):
        """True — скан запущено; False — він уже йде."""
        with self._lock:
            if self._state["running"]:
                return False
            self._state.update(running=True, msg="Починаємо сканування…", frac=0.0,
                               started=time.time(), finished=0.0, error=None)
        threading.Thread(target=self._work, daemon=True).start()
        return True

    def _progress(self, msg, frac=None):
        with self._lock:
            self._state["msg"] = str(msg)
            if frac is not None:
                self._state["frac"] = max(self._state["frac"], float(frac))

    def _work(self):
        try:
            result = self._run_fn(progress_cb=self._progress)
            with self._lock:
                self._state.update(result=result, frac=1.0)
        except Exception as e:  # noqa: BLE001 — показуємо користувачу, а не губимо в потоці
            with self._lock:
                self._state["error"] = f"{type(e).__name__}: {e}"
        finally:
            with self._lock:
                self._state.update(running=False, finished=time.time())

    def snapshot(self):
        with self._lock:
            return dict(self._state)


# ───────────────────────── Пароль ─────────────────────────

def password_ok(supplied, expected):
    """Порівняння за постійний час. Порожній очікуваний пароль ніколи не збігається."""
    if not expected:
        return False
    return hmac.compare_digest(str(supplied).encode("utf-8"), str(expected).encode("utf-8"))


class AuthGuard:
    """Спільний (на весь процес) лічильник невдалих спроб: після max_attempts помилок за window секунд
    вхід блокується для всіх на lock_seconds. Лічильник у сесії обходиться відкриттям нової вкладки."""

    def __init__(self, max_attempts=5, window=300.0, lock_seconds=60.0, clock=time.time):
        self.max_attempts, self.window, self.lock_seconds, self._clock = max_attempts, window, lock_seconds, clock
        self._fails = []
        self._lock_until = 0.0
        self._mutex = threading.Lock()

    def locked_for(self):
        """Скільки секунд лишилось блокування (0 — вхід дозволено)."""
        with self._mutex:
            return max(0, math.ceil(self._lock_until - self._clock()))

    def register_fail(self):
        with self._mutex:
            now = self._clock()
            self._fails = [t for t in self._fails if now - t < self.window] + [now]
            if len(self._fails) >= self.max_attempts:
                self._lock_until = now + self.lock_seconds
                self._fails = []

    def reset(self):
        with self._mutex:
            self._fails = []


# ───────────────────────── Резервні копії SQLite ─────────────────────────

REQUIRED_TABLES = {"scans", "portfolio"}
MAX_BACKUP_BYTES = 50 * 1024 * 1024
_SQLITE_MAGIC = b"SQLite format 3\x00"


def snapshot_db_bytes(db_path):
    """Узгоджена копія бази (через backup API) у байтах; порожньо, якщо бази ще немає."""
    if not os.path.exists(db_path):
        return b""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(db_path, timeout=30)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        os.remove(tmp)


def validate_backup(data):
    """(ok, повідомлення). Перевіряє, що це справна SQLite-база сканера."""
    if not data:
        return False, "Файл порожній."
    if len(data) > MAX_BACKUP_BYTES:
        return False, "Файл завеликий."
    if not data.startswith(_SQLITE_MAGIC):
        return False, "Це не база SQLite."
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        conn = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
        try:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return False, "База пошкоджена (integrity_check)."
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        return False, f"Не вдалося прочитати базу: {e}"
    finally:
        os.remove(tmp)
    missing = REQUIRED_TABLES - names
    if missing:
        return False, "Це не база сканера: немає таблиць " + ", ".join(sorted(missing)) + "."
    return True, "OK"


def restore_backup(data, db_path):
    """Замінює базу копією. Стару зберігає як <db>.bak. Повертає (ok, повідомлення)."""
    ok, msg = validate_backup(data)
    if not ok:
        return False, msg
    folder = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(folder, exist_ok=True)
    if os.path.exists(db_path):
        with open(db_path, "rb") as src, open(db_path + ".bak", "wb") as dst:
            dst.write(src.read())
    fd, tmp = tempfile.mkstemp(suffix=".db", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, db_path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return True, "Базу відновлено."


# ───────────────────────── Діагностика скану ─────────────────────────

FUNNEL_LABELS = [
    ("universe", "Компаній у списку"),
    ("download_errors", "Збоїв завантаження блоків котирувань"),
    ("no_data", "Немає або замало даних котирувань"),
    ("price_out", "Відсіяно за ціною (поза межами фільтра)"),
    ("price_pass", "Пройшли фільтр ціни"),
    ("cap_unknown", "Капіталізацію не вдалося дізнатися"),
    ("cap_small", "Капіталізація нижча за мінімум"),
    ("cap_pass", "Пройшли на етап 2"),
    ("non_usd", "Не в доларах"),
    ("earnings_soon", "Звіт занадто близько"),
    ("earnings_unknown", "Дату звіту не вдалося дізнатися"),
    ("unaffordable", "Бюджету не вистачає на 1 акцію"),
    ("errors", "Помилки обробки"),
]


def funnel_rows(stats):
    """[(етап, кількість)] у порядку проходження скану; відсутні лічильники = 0."""
    return [(label, int(stats.get(key, 0) or 0)) for key, label in FUNNEL_LABELS]


def funnel_hint(stats, n_candidates):
    """Коротке пояснення, на якому етапі всі відпали. None — якщо кандидати є або причина неочевидна."""
    if n_candidates > 0 or not stats:
        return None
    universe = int(stats.get("universe", 0) or 0)
    price_pass = int(stats.get("price_pass", 0) or 0)
    cap_pass = int(stats.get("cap_pass", 0) or 0)
    cap_unknown = int(stats.get("cap_unknown", 0) or 0)
    if universe and price_pass == 0:
        return ("Жодна акція не пройшла навіть фільтр ціни. Найімовірніше, Yahoo Finance не віддав котирування "
                f"серверу (немає даних: {int(stats.get('no_data', 0) or 0)}, "
                f"збоїв завантаження: {int(stats.get('download_errors', 0) or 0)}). Спробуйте пізніше.")
    if price_pass and cap_pass == 0 and cap_unknown * 2 >= price_pass:
        return (f"Для {cap_unknown} з {price_pass} акцій не вдалося дізнатися капіталізацію — схоже, Yahoo "
                "обмежує запити із сервера, тому їх відкинуто. Спробуйте пізніше.")
    if cap_pass:
        return (f"{cap_pass} компаній дійшли до етапу 2, але всі там відсіялись — причини в таблиці нижче.")
    return None
