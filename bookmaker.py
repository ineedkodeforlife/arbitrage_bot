import re
import time
from datetime import datetime, timezone

import requests

from config import CONFIG, get_proxies

BASE_URL = "https://api.onchainfeed.org/api/v1/public/market-manager"
# bookmaker.xyz работает именно в этом окружении протокола Azuro — подтверждено
# по реальным запросам их собственного фронтенда.
ENVIRONMENT = "PolygonUSDT"
# API возвращает 409 без Origin/Referer, соответствующих реальному фронтенду
# (Azuro — общий бэкенд на много сайтов-клиентов, так он понимает, чьи данные
# отдавать).
FRONTEND_HEADERS = {
    "Origin": "https://bookmaker.xyz",
    "Referer": "https://bookmaker.xyz/",
    "Accept": "application/json, text/plain, */*",
}
PER_PAGE = 100
MAX_GAME_PAGES = 5
GAME_ID_BATCH_SIZE = 50
# Их шлюз время от времени отдаёт 409 на случайный запрос в пачке (не всегда
# один и тот же), похоже на временный rate-limit/флаки на стороне бэкенда —
# на живых прогонах повторный запрос почти всегда проходит.
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1.5

MAP_MARKET_PATTERN = re.compile(r"^Map (\d+) - Winner$", re.IGNORECASE)
# Подтверждено вживую (реальный слаг матча даёт другой контент страницы, чем
# несуществующий): https://bookmaker.xyz/{sport-slug}/{league-slug}/{game-slug}
GAME_URL_TEMPLATE = "https://bookmaker.xyz/{sport_slug}/{league_slug}/{game_slug}"


def fetch_bookmaker_events():
    """Тянет предматчевые игры bookmaker.xyz (протокол Azuro) по всем видам
    спорта, затем рынки "победитель матча"/"победитель карты" для них.
    Официальный публичный API, без ключа, без обхода защиты от ботов."""
    games = _fetch_games()
    if not games:
        return []

    games_by_id = {g["gameId"]: g for g in games if g.get("gameId")}
    game_ids = list(games_by_id.keys())

    events = []
    for i in range(0, len(game_ids), GAME_ID_BATCH_SIZE):
        batch_ids = game_ids[i:i + GAME_ID_BATCH_SIZE]
        conditions = _fetch_conditions(batch_ids)
        events.extend(_normalize_conditions(conditions, games_by_id))
    return events


def _request_with_retry(method, url, **kwargs):
    last_error = None
    for attempt in range(MAX_RETRIES):
        response = requests.request(method, url, **kwargs)
        if response.status_code != 409:
            response.raise_for_status()
            return response
        last_error = response
        if attempt < MAX_RETRIES - 1:
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    last_error.raise_for_status()


def _fetch_games():
    games = []
    for page in range(1, MAX_GAME_PAGES + 1):
        response = _request_with_retry(
            "GET",
            f"{BASE_URL}/games-by-filters",
            params={
                "gameState": "Prematch",
                "environment": ENVIRONMENT,
                "orderBy": "turnover",
                "orderDirection": "desc",
                "page": page,
                "perPage": PER_PAGE,
            },
            headers={"User-Agent": CONFIG["http_user_agent"], **FRONTEND_HEADERS},
            timeout=CONFIG["http_timeout_seconds"],
            proxies=get_proxies(),
        )
        batch = response.json().get("games") or []
        games.extend(batch)
        if len(batch) < PER_PAGE:
            break
    return games


def _fetch_conditions(game_ids):
    response = _request_with_retry(
        "POST",
        f"{BASE_URL}/conditions-by-game-ids",
        json={"gameIds": game_ids, "environment": ENVIRONMENT},
        headers={
            "User-Agent": CONFIG["http_user_agent"],
            "Content-Type": "application/json",
            **FRONTEND_HEADERS,
        },
        timeout=CONFIG["http_timeout_seconds"],
        proxies=get_proxies(),
    )
    return response.json().get("conditions") or []


def _normalize_conditions(conditions, games_by_id):
    events = []
    for condition in conditions:
        if condition.get("state") != "Active":
            continue

        market_type = _market_type(condition.get("title", ""))
        if not market_type:
            continue

        outcomes = condition.get("outcomes", [])
        if len(outcomes) != 2:
            continue
        if any(o.get("state") != "Active" or o.get("hidden") for o in outcomes):
            continue

        try:
            price1 = float(outcomes[0]["odds"])
            price2 = float(outcomes[1]["odds"])
        except (KeyError, TypeError, ValueError):
            continue
        if price1 <= 0 or price2 <= 0:
            continue

        game_id = (condition.get("game") or {}).get("gameId")
        game = games_by_id.get(game_id)
        if not game:
            continue

        events.append({
            "source": "Bookmaker.xyz",
            "external_id": condition.get("conditionId", ""),
            "team1": outcomes[0]["title"],
            "team2": outcomes[1]["title"],
            "commence_time": _to_iso(game.get("startsAt")),
            "sport": (game.get("sport") or {}).get("name", ""),
            "market": market_type,
            "price1": price1,
            "price2": price2,
            "url": _game_url(game),
        })
    return events


def _game_url(game):
    sport_slug = (game.get("sport") or {}).get("slug")
    league_slug = (game.get("league") or {}).get("slug")
    game_slug = game.get("slug")
    if not (sport_slug and league_slug and game_slug):
        return None
    return GAME_URL_TEMPLATE.format(sport_slug=sport_slug, league_slug=league_slug, game_slug=game_slug)


def _market_type(title):
    if title == "Match Winner":
        return "h2h"
    map_match = MAP_MARKET_PATTERN.match(title)
    if map_match:
        return f"map{map_match.group(1)}_h2h"
    return None


def _to_iso(unix_ts):
    if not unix_ts:
        return None
    try:
        return datetime.fromtimestamp(int(unix_ts), tz=timezone.utc).isoformat()
    except (ValueError, TypeError, OSError):
        return None
