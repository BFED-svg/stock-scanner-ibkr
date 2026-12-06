# Безголовий запуск скану (наприклад, GitHub Actions / планувальник). Ключ беремо з .env або зі змінних середовища.
import sys
import logging
import core

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        scan_time, cands, verdict, winners, market = core.run_full_scan(progress_cb=lambda msg, frac=None: print(msg))
    except core.ScanBusy:
        print("Скан уже виконується — пропущено")
        sys.exit(0)
    except Exception as e:
        print(f"ПОМИЛКА скану: {e}")
        sys.exit(1)
    print(f"Глобальне сканування завершено: {scan_time} | Ринок: {market['regime']} | "
          f"Кандидатів: {len(cands)} | Переможці: {winners}")
    print(verdict)
