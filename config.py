import os
from dotenv import load_dotenv

load_dotenv()

CONFIG = {
    # порог для уведомлений (консоль/отчёт) — только настоящие вилки
    "min_profit_percent": 1.0,
    # порог для дашборда — шире, чтобы видеть коэффициенты и близкие к вилке
    # ситуации (лёгкий отрицательный спред тоже показываем), но не весь шум
    "dashboard_min_profit_percent": -3.0,
    "total_stake": 10000,
    "output_dir": "data/reports",
    "state_file": "data/state.json",
    # Источники опрашиваются параллельно (см. main.py), поэтому цикл ограничен
    # самым медленным из них (Kalshi, ~200 своих внутренних запросов, ~40-60с),
    # а не суммой всех трёх. Пауза здесь — минимальная, только чтобы не
    # начинать новый цикл вплотную к завершению предыдущего; реальная частота
    # опроса определяется временем самого цикла, не этим числом.
    "poll_interval_seconds": 1,
    # если вилка на том же событии/рынке "дожила" до следующего опроса, но её
    # процент прибыли изменился меньше чем на это значение — считаем её той же
    # самой и не шлём повторное уведомление
    "profit_change_threshold": 0.5,
    "http_user_agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "http_timeout_seconds": 20,
    # Прокси для запросов к сайтам-источникам (Fonbet, Polymarket, ...).
    # Формат: "http://user:pass@host:port" или "socks5://host:port"
    # (для socks5 дополнительно нужен пакет PySocks: pip install pysocks).
    # Если не задан — запросы идут напрямую с твоего IP.
    "proxy_url": os.getenv("PROXY_URL"),
    "dashboard_port": 8765,
}


def get_proxies():
    """requests-совместимый словарь прокси, или None если PROXY_URL не задан."""
    proxy_url = CONFIG.get("proxy_url")
    if not proxy_url:
        return None
    return {"http": proxy_url, "https": proxy_url}
