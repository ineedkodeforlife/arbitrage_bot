import json
import re

import requests

from config import CONFIG, get_proxies

GAMMA_MARKETS_URL = "https://gamma-api.polymarket.com/markets"
# Сервер жёстко ограничивает выдачу 100 записями за запрос независимо от
# запрошенного limit (проверено вживую: limit=500 всё равно возвращает 100) —
# PAGE_SIZE отражает это ограничение, а не желаемый размер страницы.
# Примечание: этот эндпоинт помечен Polymarket как deprecated (заголовок
# ответа: "use /markets/keyset"), но пока работает; при поломке — переходить
# на keyset-пагинацию.
PAGE_SIZE = 100
MAX_PAGES = 20

# Yes/No — предсказательные рынки (политика, крипта и т.п.), Over/Under —
# тоталы. Ни то ни другое не рынок "команда против команды".
BINARY_LABELS = {"yes", "no", "over", "under"}
# Гандикапы и "кто выйдет дальше" внешне похожи (исходы — те же названия
# команд), но это другой тип ставки, который нельзя сравнивать с обычным
# победителем матча как одну и ту же вилку.
SUB_MARKET_EXCLUDE = ["o/u", "spread:", "handicap", "team to advance"]
MAP_GAME_PATTERN = re.compile(r"\b(?:game|map)\s*(\d+)\b", re.IGNORECASE)
# Подтверждено вживую (страница реально грузится, не 404): https://polymarket.com/event/{event_slug}
EVENT_URL_TEMPLATE = "https://polymarket.com/event/{event_slug}"


def fetch_polymarket_events():
    """Тянет активные рынки Polymarket по ВСЕМ видам спорта, отсортированные
    по объёму. Матч "команда против команды" определяется структурно — ровно
    2 исхода, и это не Yes/No и не Over/Under — без списка ключевых слов по
    конкретным видам спорта/лигам, поэтому работает одинаково для футбола,
    тенниса, киберспорта и т.д."""
    markets = _fetch_markets()

    events = []
    for market in markets:
        question = market.get("question") or ""
        question_lower = question.lower()
        if any(kw in question_lower for kw in SUB_MARKET_EXCLUDE):
            continue

        outcomes = _parse_json_list(market.get("outcomes"))
        prices = _parse_json_list(market.get("outcomePrices"))
        if len(outcomes) != 2 or len(prices) != 2:
            continue
        if {o.strip().lower() for o in outcomes} & BINARY_LABELS:
            continue

        try:
            prob1, prob2 = float(prices[0]), float(prices[1])
        except (TypeError, ValueError):
            continue
        if prob1 <= 0 or prob2 <= 0:
            continue

        market_type = "h2h"
        map_match = MAP_GAME_PATTERN.search(question)
        if map_match:
            market_type = f"map{map_match.group(1)}_h2h"

        events.append({
            "source": "Polymarket",
            "external_id": market.get("id") or market.get("slug") or question,
            "team1": outcomes[0],
            "team2": outcomes[1],
            "commence_time": market.get("endDate"),
            "sport": _event_title(market),
            "market": market_type,
            # Polymarket отдаёт цену как вероятность (0..1), переводим в
            # десятичный коэффициент так же, как у букмекеров
            "price1": round(1 / prob1, 4),
            "price2": round(1 / prob2, 4),
            "url": _event_url(market),
        })

    return events


def _fetch_markets():
    markets = []
    offset = 0
    for _ in range(MAX_PAGES):
        response = requests.get(
            GAMMA_MARKETS_URL,
            params={
                "limit": PAGE_SIZE,
                "offset": offset,
                "active": "true",
                "closed": "false",
                "order": "volume24hr",
                "ascending": "false",
            },
            headers={"User-Agent": CONFIG["http_user_agent"]},
            timeout=CONFIG["http_timeout_seconds"],
            proxies=get_proxies(),
        )
        response.raise_for_status()
        batch = response.json()
        if not batch:
            break
        markets.extend(batch)
        # сдвигаем offset на РЕАЛЬНО полученное количество, а не на запрошенный
        # limit — иначе, раз сервер всё равно режет до 100, следующий запрос
        # пропускал бы записи 100-499
        offset += len(batch)
        if len(batch) < PAGE_SIZE:
            break
    return markets


def _event_title(market):
    events = market.get("events") or []
    if events and events[0].get("title"):
        return events[0]["title"]
    return "Sports"


def _event_url(market):
    events = market.get("events") or []
    event_slug = events[0].get("slug") if events else None
    slug = event_slug or market.get("slug")
    if not slug:
        return None
    return EVENT_URL_TEMPLATE.format(event_slug=slug)


def _parse_json_list(value):
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return []
