import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor

from bookmaker import fetch_bookmaker_events
from polymarket import fetch_polymarket_events
from kalshi import fetch_kalshi_events
from matching import group_into_events
from arbitrage import compute_all_comparisons
from reporter import render_report, save_report
from state import load_state, save_state, prune_expired
from dedup import filter_new_or_changed
from dashboard import start_dashboard, update_dashboard
from config import CONFIG

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

SOURCES = [
    ("Bookmaker.xyz", fetch_bookmaker_events),
    ("Polymarket", fetch_polymarket_events),
    ("Kalshi", fetch_kalshi_events),
]


def fetch_all_records():
    """Опрашивает все источники ПАРАЛЛЕЛЬНО (это независимые сетевые запросы к
    разным сервисам) — иначе самый медленный источник (Kalshi, ~200 своих
    внутренних запросов) складывался бы со временем остальных, а не был бы
    потолком общего времени цикла. Если один источник упал (сеть, смена
    формата ответа), остальные всё равно попадают в этот цикл."""
    records_by_source = {}
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as executor:
        futures = {executor.submit(fetch_fn): name for name, fetch_fn in SOURCES}
        for future in futures:
            name = futures[future]
            try:
                source_records = future.result()
                print(f"✅ {name}: {len(source_records)} событий")
                records_by_source[name] = source_records
            except Exception:
                print(f"❌ {name}: ошибка при получении данных")
                traceback.print_exc()
                records_by_source[name] = []
    return records_by_source


def main():
    print("🚀 Запуск Arbitrage Bot (непрерывный режим, все виды спорта)...\n")
    poll_interval_seconds = CONFIG["poll_interval_seconds"]
    state = load_state()
    start_dashboard(CONFIG["dashboard_port"])

    while True:
        try:
            print("🌐 Опрашиваем источники...")
            records_by_source = fetch_all_records()
            records = [r for source_records in records_by_source.values() for r in source_records]

            print("🔗 Сопоставляем матчи между источниками...")
            events = group_into_events(records)
            print(f"✅ Матчей минимум с 2 источниками: {len(events)}")

            print("🔍 Считаем расклад по всем совпавшим рынкам...")
            comparisons = compute_all_comparisons(events, total_stake=CONFIG["total_stake"])
            # уведомления — только настоящие вилки (порог min_profit_percent)
            opportunities = [c for c in comparisons if c["profit_percent"] >= CONFIG["min_profit_percent"]]
            opportunities.sort(key=lambda c: c["profit_percent"], reverse=True)
            print(f"✅ Найдено вилок: {len(opportunities)}")

            # дашборд — шире (вплоть до умеренного минуса), чтобы видеть
            # коэффициенты и близкие к вилке ситуации, но не весь шум совсем
            # убыточных сравнений
            dashboard_comparisons = [
                c for c in comparisons if c["profit_percent"] >= CONFIG["dashboard_min_profit_percent"]
            ]
            update_dashboard(dashboard_comparisons, records_by_source)

            state = prune_expired(state)
            to_notify = filter_new_or_changed(opportunities, state)
            save_state(state)

            if to_notify:
                report_text = render_report(to_notify)
                save_report(report_text)
                print(f"\n{report_text}\n")
            else:
                print("Новых или изменившихся вилок нет.")

        except Exception:
            print("❌ Ошибка в цикле опроса:")
            traceback.print_exc()

        print(f"⏳ Спим {CONFIG['poll_interval_seconds']} секунд...\n")
        time.sleep(poll_interval_seconds)


if __name__ == "__main__":
    main()
