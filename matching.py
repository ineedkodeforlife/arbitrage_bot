import difflib
import re
from datetime import datetime, timedelta

# У Polymarket нет отдельного поля "время начала матча" — используется endDate
# (дедлайн разрешения рынка), который на практике оказывается систематически
# позже реального старта у Fonbet (на живых данных — стабильно на ~6 часов).
# Поэтому окно шире, чем хотелось бы для точного совпадения. Ложных склеек
# РАЗНЫХ матчей одной пары команд (форматы вроде "CS 2x2") это не создаёт,
# т.к. от них защищает отдельная проверка "один источник — не дважды в группе"
# ниже, а не это окно.
MATCH_TIME_WINDOW = timedelta(hours=12)
NAME_SIMILARITY_THRESHOLD = 0.6

# Один и тот же киберспортивный клуб часто выставляет команды в НЕСКОЛЬКИХ
# играх под одинаковым названием (напр. "RED Academy" в CS2 и в LoL) — по
# одним только именам команд их не отличить. sport-строки у источников не
# унифицированы (Bookmaker.xyz: "League of Legends", Kalshi: тикер вида
# "KXCS2MAP", Polymarket: заголовок вида "LoL: ..."), поэтому сверяем не сами
# строки, а извлечённое из них ключевое слово игры.
GAME_KEYWORDS = {
    "dota": "dota2", "dota2": "dota2",
    "lol": "lol", "league of legends": "lol",
    "cs2": "cs2", "csgo": "cs2", "cs:go": "cs2",
    "counter-strike": "cs2", "counter strike": "cs2",
    "valorant": "valorant",
    "overwatch": "overwatch",
    "rocket league": "rocketleague",
    "rainbow six": "r6", "r6": "r6",
    "call of duty": "cod", "cod": "cod",
}

# Разные источники по-разному дописывают/опускают эти общие слова у одной и той
# же команды ("Syntax" vs "Team Syntax", "Ilbirs" vs "Ilbirs eSports") — без их
# удаления такие пары получают заниженную схожесть и не находятся как один и
# тот же матч, хотя это одна и та же команда.
NOISE_WORDS = {"team", "esports", "esport", "gaming", "gg", "academy", "club", "the", "fc"}
_WORD_PATTERN = re.compile(r"[a-z0-9]+")


def group_into_events(records):
    """Группирует нормализованные записи с разных источников (Fonbet,
    Polymarket, ...) в один и тот же матч по схожести названий команд (учитывая,
    что источники могут перечислять команды в разном порядке) и близости
    времени начала. Матчи, которые видны только у одного источника, отбрасываются
    — без второй котировки арбитраж посчитать не из чего. Возвращает события в
    форме, которую ожидает arbitrage.py (event["bookmakers"][...]["markets"]...)."""
    groups = []
    for rec in records:
        placed = False
        for group in groups:
            # один источник не может "конкурировать сам с собой" — если source
            # уже представлен в группе, это либо дублирующийся под-рынок (см.
            # фильтр Game/Map в polymarket.py), либо другой матч той же пары
            # команд, попавший в окно по ошибке. В обоих случаях его нельзя
            # использовать как вторую независимую котировку для арбитража.
            if any(existing["source"] == rec["source"] for existing in group):
                continue
            # ОБЯЗАТЕЛЬНО одинаковый тип рынка (h2h / map1_h2h / map2_h2h /...).
            # Без этой проверки "победитель матча" у одного источника мог бы
            # склеиться с "победителем карты 1" у другого — те же команды, то
            # же время, но принципиально разные ставки. Это и была причина
            # прошлой ложной вилки на 40%.
            if group[0].get("market") != rec.get("market"):
                continue
            # разные игры одной и той же (по названию) организации — см.
            # GAME_KEYWORDS выше. Без этой проверки "RED Academy" в CS2 могла
            # склеиться с "RED Academy" в LoL — те же имена, близкое время, но
            # это два никак не связанных матча.
            if not _same_game(group[0], rec):
                continue
            if _teams_match(group[0], rec) and _times_close(group[0], rec):
                group.append(rec)
                placed = True
                break
        if not placed:
            groups.append([rec])

    events = []
    for group in groups:
        if len(group) < 2:
            continue

        base = group[0]
        market_type = base.get("market", "h2h")
        bookmakers = []
        for rec in group:
            price1, price2, orig_team1, orig_team2 = _align(rec, base)
            bookmakers.append({
                "title": rec["source"],
                # точное название команд у ЭТОГО источника (не общее "base"),
                # чтобы можно было скопировать и вбить в поиск именно так, как
                # называет эту команду конкретно этот букмекер
                "team1": orig_team1,
                "team2": orig_team2,
                "url": rec.get("url"),
                "markets": [{
                    "key": market_type,
                    "outcomes": [
                        {"name": base["team1"], "price": price1},
                        {"name": base["team2"], "price": price2},
                    ],
                }],
            })

        events.append({
            "id": "|".join(sorted(f"{r['source']}:{r['external_id']}" for r in group)),
            # человекочитаемая подпись типа рынка (Победа / Победа (карта N))
            # строится в arbitrage.py по market_type — здесь дублировать не нужно
            "sport_title": base.get("sport", ""),
            "home_team": base["team1"],
            "away_team": base["team2"],
            "commence_time": base.get("commence_time") or "",
            "bookmakers": bookmakers,
        })

    return events


def _align(rec, base):
    """Приводит цены и оригинальные названия команд записи rec к порядку
    команд base — источники могут перечислять команды матча в разном порядке."""
    if _similar(rec["team1"], base["team1"]) >= _similar(rec["team1"], base["team2"]):
        return rec["price1"], rec["price2"], rec["team1"], rec["team2"]
    return rec["price2"], rec["price1"], rec["team2"], rec["team1"]


def _teams_match(rec_a, rec_b):
    direct = (
        _similar(rec_a["team1"], rec_b["team1"]) >= NAME_SIMILARITY_THRESHOLD
        and _similar(rec_a["team2"], rec_b["team2"]) >= NAME_SIMILARITY_THRESHOLD
    )
    swapped = (
        _similar(rec_a["team1"], rec_b["team2"]) >= NAME_SIMILARITY_THRESHOLD
        and _similar(rec_a["team2"], rec_b["team1"]) >= NAME_SIMILARITY_THRESHOLD
    )
    return direct or swapped


def _times_close(rec_a, rec_b):
    time_a, time_b = rec_a.get("commence_time"), rec_b.get("commence_time")
    if not time_a or not time_b:
        return True  # нет данных о времени хотя бы у одной записи — не блокируем совпадение только из-за этого
    try:
        dt_a = datetime.fromisoformat(time_a.replace("Z", "+00:00"))
        dt_b = datetime.fromisoformat(time_b.replace("Z", "+00:00"))
    except ValueError:
        return True
    return abs(dt_a - dt_b) <= MATCH_TIME_WINDOW


def _game_keyword(sport_str):
    s = (sport_str or "").lower()
    for keyword, canonical in GAME_KEYWORDS.items():
        if keyword in s:
            return canonical
    return None


def _same_game(rec_a, rec_b):
    game_a, game_b = _game_keyword(rec_a.get("sport")), _game_keyword(rec_b.get("sport"))
    if game_a and game_b:
        return game_a == game_b
    return True  # игру не распознали хотя бы с одной стороны — не блокируем только по этому признаку


def _core_words(name):
    """Слова названия без общих "шумовых" (Team/Esports/Gaming/...), которые
    источники добавляют непоследовательно. Если после чистки не осталось ни
    одного слова (команда реально называется просто "Team" — вырожденный
    случай), откатываемся к неотфильтрованным словам."""
    words = _WORD_PATTERN.findall(name.lower())
    core = [w for w in words if w not in NOISE_WORDS]
    return core if core else words


def _similar(name_a, name_b):
    words_a, words_b = _core_words(name_a), _core_words(name_b)
    set_a, set_b = set(words_a), set(words_b)

    # Одно название — "усечённая" форма другого: американские команды часто
    # называют то с городом/регионом, то без ("Washington Mystics" vs
    # "Mystics", "Golden State Valkyries" vs "Valkyries"). SequenceMatcher
    # занижает такие пары из-за разницы в длине строк (0.58 для примера выше,
    # ниже порога 0.6) — если слова одной команды целиком содержатся в другой
    # и общее слово не случайно короткое, считаем совпадением напрямую.
    if set_a and set_b and (set_a <= set_b or set_b <= set_a):
        if any(len(w) >= 4 for w in set_a & set_b):
            return 1.0

    return difflib.SequenceMatcher(None, "".join(words_a), "".join(words_b)).ratio()
