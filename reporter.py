import os
from datetime import datetime

from config import CONFIG


def render_report(opportunities):
    date_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    lines = [f"# 💰 Арбитраж букмекеров — {date_str}", ""]

    if not opportunities:
        lines.append("Вилок выше порога прибыли не найдено.")
        return "\n".join(lines) + "\n"

    lines.append(f"Найдено вилок: {len(opportunities)}")
    lines.append("")

    for opp in opportunities:
        lines.append(f"### {opp['match']} ({opp['sport']})")
        for bn in opp.get("bookmaker_names", []):
            match_text = f"{bn['bookmaker']}: {bn['team1']} vs {bn['team2']}"
            lines.append(f"- {match_text} — {bn['url']}" if bn.get("url") else f"- {match_text}")
        lines.append(f"- Начало: {opp['commence_time']}")
        lines.append(f"- Рынок: {opp['market_label']}")
        lines.append(f"- **Прибыль: {opp['profit_percent']}%**")
        lines.append(
            f"- Ставка {opp['total_stake']} суммарно -> гарантированная выплата "
            f"{opp['guaranteed_payout']}, чистая прибыль {opp['guaranteed_profit']}"
        )
        for o in opp["outcomes"]:
            lines.append(f"- {o['bet_label']}: коэф. {o['price']} у {o['bookmaker']} — поставить {o['stake']}")
        lines.append("")

    return "\n".join(lines)


def save_report(content: str):
    output_dir = CONFIG["output_dir"]
    os.makedirs(output_dir, exist_ok=True)
    date_str = datetime.now().strftime("%Y-%m-%d_%H-%M")
    filename = f"{output_dir}/arbitrage_report_{date_str}.md"

    with open(filename, "w", encoding="utf-8") as f:
        f.write(content)

    print(f"✅ Отчёт сохранён: {filename}")
    return filename
