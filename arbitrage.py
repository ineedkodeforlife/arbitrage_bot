import re

_MAP_MARKET_PATTERN = re.compile(r"^map(\d+)_h2h$")


def _market_label(market_key):
    """Человекочитаемое русское описание типа рынка — то, "на что ставить",
    для отчёта/консоли/дашборда, вместо машинного ключа вида "map2_h2h"."""
    map_match = _MAP_MARKET_PATTERN.match(market_key)
    if map_match:
        return f"Победа (карта {map_match.group(1)})"
    return "Победа"


def find_arbitrage_opportunities(events, min_profit_percent=1.0, total_stake=10000):
    """Только настоящие вилки (прибыль >= min_profit_percent) — используется для
    уведомлений/дедупликации, где ложные срабатывания на околонулевой марже
    нежелательны."""
    comparisons = compute_all_comparisons(events, total_stake)
    opportunities = [c for c in comparisons if c["profit_percent"] >= min_profit_percent]
    opportunities.sort(key=lambda o: o["profit_percent"], reverse=True)
    return opportunities


def compute_all_comparisons(events, total_stake=10000):
    """Для каждого события и рынка берёт ЛУЧШИЙ коэффициент на каждый исход среди
    всех букмекеров и считает расклад по ставкам — БЕЗ фильтра по порогу прибыли.
    Используется дашбордом, чтобы показать вообще все совпавшие между источниками
    рынки (включая отрицательную маржу), как в профессиональных surebet-сервисах."""
    comparisons = []
    for event in events:
        for market_key in _market_keys(event):
            comparison = _check_market(event, market_key, total_stake)
            if comparison:
                comparisons.append(comparison)

    comparisons.sort(key=lambda o: o["profit_percent"], reverse=True)
    return comparisons


def _market_keys(event):
    keys = set()
    for bookmaker in event.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            keys.add(market["key"])
    return keys


def _check_market(event, market_key, total_stake):
    best_by_outcome = {}
    # точное название матча у КАЖДОГО букмекера отдельно — источники называют
    # команды по-разному (сокращения, с городом/без), и для быстрого поиска
    # события на сайте букмекера нужно его собственное написание, а не общее
    # (нормализованное для сопоставления) название
    bookmaker_names = []
    for bookmaker in event.get("bookmakers", []):
        market = next((m for m in bookmaker.get("markets", []) if m["key"] == market_key), None)
        if not market:
            continue
        bookmaker_names.append({
            "bookmaker": bookmaker.get("title", "?"),
            "team1": bookmaker.get("team1", ""),
            "team2": bookmaker.get("team2", ""),
            "url": bookmaker.get("url"),
        })
        for outcome in market.get("outcomes", []):
            name = outcome["name"]
            price = outcome["price"]
            current = best_by_outcome.get(name)
            if not current or price > current["price"]:
                best_by_outcome[name] = {"price": price, "bookmaker": bookmaker.get("title", "?")}

    # у рынка должно быть хотя бы 2 исхода, и каждый исход должен быть покрыт
    # хотя бы одним букмекером, иначе вилку посчитать нельзя
    if len(best_by_outcome) < 2:
        return None

    implied_sum = sum(1 / o["price"] for o in best_by_outcome.values())
    # profit_percent = реальная доходность от суммы ставок ((выплата - ставка) / ставка),
    # а не (1 - implied_sum) — те две величины расходятся, а в отчёте должна быть
    # только одна цифра, совпадающая с guaranteed_profit ниже.
    profit_percent = (1 / implied_sum - 1) * 100

    guaranteed_payout = round(total_stake / implied_sum, 2)
    market_label = _market_label(market_key)
    outcomes = []
    for name, o in best_by_outcome.items():
        stake = round(total_stake * (1 / o["price"]) / implied_sum, 2)
        outcomes.append({
            "name": name,
            "bookmaker": o["bookmaker"],
            "price": o["price"],
            "stake": stake,
            "bet_label": f"{market_label}: {name}",
        })

    return {
        "event_id": event.get("id", ""),
        "sport": event.get("sport_title", event.get("sport_key", "")),
        "match": f"{event.get('home_team', '')} vs {event.get('away_team', '')}",
        "commence_time": event.get("commence_time", ""),
        "market": market_key,
        "market_label": market_label,
        "profit_percent": round(profit_percent, 2),
        "outcomes": outcomes,
        "bookmaker_names": bookmaker_names,
        "total_stake": total_stake,
        "guaranteed_payout": guaranteed_payout,
        "guaranteed_profit": round(guaranteed_payout - total_stake, 2),
    }
