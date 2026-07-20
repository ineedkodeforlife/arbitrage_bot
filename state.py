import json
import os
from datetime import datetime, timezone

from config import CONFIG


def load_state():
    path = CONFIG["state_file"]
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def save_state(state):
    path = CONFIG["state_file"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


def prune_expired(state):
    """Убирает из состояния события, которые уже начались — они пропадут из
    ответа The Odds API, а их ключи иначе висели бы в файле вечно."""
    now = datetime.now(timezone.utc)
    kept = {}
    for key, entry in state.items():
        commence = entry.get("commence_time")
        if commence:
            try:
                dt = datetime.fromisoformat(commence.replace("Z", "+00:00"))
                if dt < now:
                    continue
            except ValueError:
                pass
        kept[key] = entry
    return kept
