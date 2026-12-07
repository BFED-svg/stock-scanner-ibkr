import os
import sys
from datetime import date
from dotenv import load_dotenv

# Папка програми: поруч з .exe (PyInstaller) або поруч зі скриптами.
# Від неї залежать .env, база даних та кеш — а не від поточної папки запуску.
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

load_dotenv(os.path.join(BASE_DIR, ".env"))


def _float_env(name, default):
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# Назву моделі можна змінити в .env, якщо Google перейменує/зніме модель.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
BUDGET_PER_TRADE = _float_env("BUDGET_PER_TRADE", 500.0)
IBKR_COMMISSION = _float_env("IBKR_COMMISSION", 0.35)


def has_gemini_key():
    return bool(GEMINI_API_KEY) and "ВСТАВТЕ" not in GEMINI_API_KEY.upper() and "YOUR" not in GEMINI_API_KEY.upper()


MIN_MARKET_CAP = 50_000_000_000  # Мінімум $50 млрд
MIN_PRICE = 10.0                 # Мінімум $10
MAX_PRICE = 150.0                # Максимум $150
HOLD_HORIZON_DAYS = 14           # Горизонт утримання угоди (календарних днів)
# Звіт має бути ПОЗА горизонтом утримання, інакше позиція потрапить під гепи звітності.
MIN_DAYS_TO_EARNINGS = HOLD_HORIZON_DAYS + 1
SKIP_UNKNOWN_EARNINGS = True     # Якщо дату звіту не вдалося дізнатися — не брати акцію
PRE_SCREEN_LIMIT = 45            # Скільки кандидатів (вже з капіталізацією $50B+) іде на етап 2
MAX_CANDIDATES = 20              # Фінальний топ-20 кандидатів у таблиці
BLOCK_WINNERS_IN_STORM = True    # У режимі «ШТОРМ» не призначати переможців
MARKET_CAP_CACHE_DAYS = 7
CAP_LOOKUP_THREADS = 8

# Найбільші корпорації Європи, Азії, Австралії та Латинської Америки (ADR, що торгуються на біржах США).
# OTC-тікери (NTDOY, TCEHY, BYDDY) прибрано: вони часто недоступні/неліквідні на IBKR.
INTL_GIANTS = [
    # Європа
    "NVO", "ASML", "SAP", "SHEL", "AZN", "HSBC", "UL", "BP", "GSK", "DEO",
    "RIO", "RELX", "NGG", "BTI", "SAN", "BBVA", "ING", "UBS", "DB", "ABB",
    "SNY", "TTE", "EQNR", "ERIC", "NOK", "SPOT", "ARM", "STLA", "RACE", "NXPI",
    # Азія
    "TSM", "TM", "SONY", "MUFG", "SMFG", "HMC", "BABA", "PDD", "JD",
    "BIDU", "NTES", "NIO", "LI", "HDB", "IBN", "INFY", "WIT",
    "SE", "GRAB", "CPNG",
    # Австралія, Канада та Америка
    "BHP", "WDS", "FMG", "RY", "TD", "SHOP", "ENB", "CNQ", "CP", "CNI",
    "BMO", "BNS", "BCE", "MFC", "NU", "MELI", "VALE", "PBR", "ITUB", "ABEV", "AMX"
]

# Резервний список США на випадок недоступності Wikipedia.
FALLBACK_US_GIANTS = [
    "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "WMT", "JPM",
    "V", "MA", "UNH", "XOM", "ORCL", "PG", "COST", "JNJ", "HD", "BAC",
    "ABBV", "CRM", "KO", "MRK", "CVX", "PEP", "CSCO", "AMD", "TMO", "ACN",
    "LIN", "MCD", "ADBE", "ABT", "WFC", "DIS", "QCOM", "INTU", "TXN", "PM",
    "IBM", "VZ", "CMCSA", "NOW", "NEE", "AMGN", "PFE", "UBER", "HON", "CAT",
    "SPGI", "LOW", "UNP", "COP", "RTX", "GE", "INTC", "C", "SCHW", "KLAC",
    "PYPL", "MRVL", "SBUX", "NKE", "F", "GM", "DAL", "AAL"
]

# Вихідні дні біржі NYSE/Nasdaq (для дати розрахунку T+1). ОНОВЛЮЙТЕ щороку.
US_MARKET_HOLIDAYS = {
    date(2026, 1, 1), date(2026, 1, 19), date(2026, 2, 16), date(2026, 4, 3),
    date(2026, 5, 25), date(2026, 6, 19), date(2026, 7, 3), date(2026, 9, 7),
    date(2026, 11, 26), date(2026, 12, 25),
    date(2027, 1, 1), date(2027, 1, 18), date(2027, 2, 15), date(2027, 3, 26),
    date(2027, 5, 31), date(2027, 6, 18), date(2027, 7, 5), date(2027, 9, 6),
    date(2027, 11, 25), date(2027, 12, 24),
}

# Де лежать база й кеш. Десктоп: поруч із програмою. Веб-версія задає SCANNER_DATA_DIR (наприклад, ./data).
DATA_DIR = os.getenv("SCANNER_DATA_DIR", "").strip() or BASE_DIR
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    DATA_DIR = BASE_DIR

DB_PATH = os.path.join(DATA_DIR, "stock_scanner.db")
CAP_CACHE_PATH = os.path.join(DATA_DIR, "market_cap_cache.json")
