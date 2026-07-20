import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

import requests

from config import CONFIG, get_proxies

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
# Подтверждено вживую (реальный тикер даёт другой контент страницы, чем
# несуществующий): https://kalshi.com/markets/{series_ticker}/{event_ticker}
EVENT_URL_TEMPLATE = "https://kalshi.com/markets/{series_ticker}/{event_ticker}"
# Публичный лимит запросов Kalshi нигде не документирован, но проверено вживую:
# при 15 параллельных воркерах на ~200 запросов ловим 429 (Too Many Requests)
# на трети из них, при 5 воркерах — единицы. 429 не даёт Retry-After (по их же
# документации), поэтому бэкофф экспоненциальный, без него такая серия просто
# молча выпадала бы из результатов цикла, создавая иллюзию "событий стало
# меньше", хотя это временный сбой запроса.
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1.5

# close_time/expiration_time у Kalshi — дедлайн РАСЧЁТА (обычно на 1-2 дня
# позже реального события, замечено на живых данных: разница ровно 48ч),
# а не время начала матча. Настоящее время начала зашито только текстом в
# rules_primary, например:
#   "...originally scheduled for Jul 20, 2026 at 9:00 AM EDT, then..."
#   "...originally scheduled for Jul 22, 2026 after 90 minutes..." (без времени суток)
SCHEDULE_PATTERN = re.compile(
    r"originally scheduled for ([A-Za-z]{3} \d{1,2}, \d{4})(?: at (\d{1,2}:\d{2} [AP]M) (\w+))?"
)
US_TZ_OFFSET_HOURS = {
    "EDT": -4, "EST": -5, "ET": -4,
    "CDT": -5, "CST": -6, "CT": -5,
    "MDT": -6, "MST": -7, "MT": -6,
    "PDT": -7, "PST": -8, "PT": -7,
    "UTC": 0, "GMT": 0,
}
# Серии с "MAP" в тикере (KXCS2MAP, KXDOTA2MAP, ...) — это конкретная карта
# внутри серии, номер карты зашит суффиксом в event_ticker (...-1, ...-2).
# Остальные ("GAME") — целый матч/игра целиком. Перепутать их — то же самое,
# что раньше сравнивать "победителя матча" с "победителем карты" на Fonbet:
# внешне одна и та же пара команд, а ставки принципиально разные.
MAP_EVENT_SUFFIX = re.compile(r"-(\d+)$")
# Категория Sports содержит и сезонные "кто победит в дивизионе"/мульти-лег
# комбо без ликвидности — от них отсекаемся фильтром тикеров ниже. Реальных
# "одна игра"/"победитель карты" серий среди них ~200 (проверено вживую), так
# что перебираем их ВСЕ, но параллельно — иначе 196 последовательных запросов
# растягивают один цикл опроса почти на 2 минуты. 5 — эмпирически подобранный
# баланс между скоростью и 429 от Kalshi (15 воркеров роняли 429 треть запросов).
SERIES_FETCH_WORKERS = 5


def _request_with_retry(url, params):
    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = requests.get(
                url,
                params=params,
                headers={"User-Agent": CONFIG["http_user_agent"]},
                timeout=CONFIG["http_timeout_seconds"],
                proxies=get_proxies(),
            )
            response.raise_for_status()
            return response
        except requests.exceptions.RequestException as e:
            last_error = e
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS * (2 ** attempt))
    raise last_error


def fetch_kalshi_events():
    """У Kalshi мало ликвидных рынков "команда против команды" в простом виде
    (чаще сезонные победители или мульти-лег комбо без ликвидности). Берём
    только события с ровно 2 открытыми рынками, где оба — простые одиночные
    Yes/No на команду (без запятых в названии — так отсекаются мульти-лег
    комбо-рынки, где title перечисляет много команд)."""
    series_tickers = _fetch_single_game_series_tickers()

    events = []
    failed = 0
    with ThreadPoolExecutor(max_workers=SERIES_FETCH_WORKERS) as executor:
        futures = [executor.submit(_fetch_series_events, ticker) for ticker in series_tickers]
        for future in as_completed(futures):
            try:
                events.extend(future.result())
            except Exception:
                failed += 1  # одна упавшая серия (таймаут и т.п. даже после ретраев) не должна терять остальные
    if failed:
        print(f"⚠️ Kalshi: {failed} из {len(series_tickers)} серий не ответили даже после ретраев")
    return events


def _fetch_single_game_series_tickers():
    response = _request_with_retry(f"{BASE_URL}/series", {"category": "Sports"})
    series = response.json().get("series") or []
    return [
        s["ticker"] for s in series
        if s.get("ticker") and (
            s.get("title", "").strip().endswith("Game")
            or "Map Winner" in s.get("title", "")
        )
    ]


def _fetch_series_events(series_ticker):
    response = _request_with_retry(
        f"{BASE_URL}/markets",
        {"series_ticker": series_ticker, "status": "open", "limit": 200},
    )
    markets = response.json().get("markets") or []

    by_event = {}
    for m in markets:
        by_event.setdefault(m.get("event_ticker"), []).append(m)

    events = []
    for event_ticker, event_markets in by_event.items():
        if len(event_markets) != 2:
            continue

        team_names = [m.get("yes_sub_title") or m.get("title", "") for m in event_markets]
        if any(not name or "," in name for name in team_names):
            continue

        prices, valid = [], True
        for m in event_markets:
            price = m.get("yes_ask_dollars") or m.get("yes_bid_dollars")
            try:
                price = float(price)
            except (TypeError, ValueError):
                valid = False
                break
            if price <= 0:
                valid = False
                break
            prices.append(price)
        if not valid:
            continue

        market_type = _market_type(series_ticker, event_ticker)
        if not market_type:
            continue

        events.append({
            "source": "Kalshi",
            "external_id": event_ticker,
            "team1": team_names[0],
            "team2": team_names[1],
            "commence_time": _extract_commence_time(event_markets[0].get("rules_primary", "")),
            "sport": series_ticker,
            "market": market_type,
            "price1": round(1 / prices[0], 4),
            "price2": round(1 / prices[1], 4),
            "url": EVENT_URL_TEMPLATE.format(
                series_ticker=series_ticker.lower(), event_ticker=event_ticker.lower()
            ),
        })
    return events


def _market_type(series_ticker, event_ticker):
    if "MAP" not in series_ticker.upper():
        return "h2h"
    map_match = MAP_EVENT_SUFFIX.search(event_ticker)
    if not map_match:
        return None  # серия "по картам", но номер карты не удалось определить — не рискуем
    return f"map{map_match.group(1)}_h2h"


def _extract_commence_time(rules_text):
    match = SCHEDULE_PATTERN.search(rules_text or "")
    if not match:
        return None

    date_str, time_str, tz_abbr = match.groups()
    if time_str and tz_abbr:
        offset_hours = US_TZ_OFFSET_HOURS.get(tz_abbr.upper())
        if offset_hours is None:
            return None
        try:
            naive = datetime.strptime(f"{date_str} {time_str}", "%b %d, %Y %I:%M %p")
        except ValueError:
            return None
        return naive.replace(tzinfo=timezone(timedelta(hours=offset_hours))).isoformat()

    try:
        naive = datetime.strptime(date_str, "%b %d, %Y")
    except ValueError:
        return None
    # только дата, без времени суток (типично для футбола/соккера) — берём
    # полдень UTC как условную середину дня, окно сопоставления (12ч) всё
    # равно даёт разумный запас
    return naive.replace(hour=12, tzinfo=timezone.utc).isoformat()
