from config import CONFIG


def filter_new_or_changed(opportunities, state):
    """Оставляет только те вилки, о которых ещё не сообщали, либо чей процент
    прибыли с прошлого опроса изменился заметно — чтобы не спамить в Telegram
    одной и той же вилкой каждые 90 минут, пока матч не начался."""
    threshold = CONFIG["profit_change_threshold"]
    to_notify = []

    for opp in opportunities:
        key = f"{opp['event_id']}:{opp['market']}"
        prev = state.get(key)
        if not prev or abs(opp["profit_percent"] - prev["profit_percent"]) >= threshold:
            to_notify.append(opp)
        state[key] = {
            "profit_percent": opp["profit_percent"],
            "commence_time": opp["commence_time"],
        }

    return to_notify
