import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_lock = threading.Lock()
_state = {"comparisons": [], "records_by_source": {}, "last_poll_utc": None}

DEFAULT_TOTAL_STAKE = 10000


def update_dashboard(comparisons, records_by_source):
    with _lock:
        _state["comparisons"] = comparisons
        _state["records_by_source"] = records_by_source
        _state["last_poll_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _snapshot():
    with _lock:
        return {
            "comparisons": list(_state["comparisons"]),
            "records_by_source": dict(_state["records_by_source"]),
            "last_poll_utc": _state["last_poll_utc"],
        }


def _render_page():
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>Arbitrage Bot</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ font-family: system-ui, sans-serif; background: #0f1115; color: #eee; padding: 24px; }}
  h1 {{ margin-bottom: 4px; }}
  h2 {{ margin-top: 32px; border-bottom: 1px solid #333; padding-bottom: 6px; }}
  .meta {{ color: #888; font-size: 14px; margin-bottom: 16px; }}

  .calculator {{
    display: flex; align-items: center; gap: 12px; background: #1a1d24;
    border: 1px solid #333; border-radius: 8px; padding: 14px 18px; margin-bottom: 20px;
    max-width: 420px;
  }}
  .calculator label {{ font-size: 14px; color: #ccc; white-space: nowrap; }}
  .calculator input {{
    background: #0f1115; border: 1px solid #444; color: #fff; border-radius: 6px;
    padding: 8px 10px; font-size: 16px; width: 160px;
  }}

  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ border: 1px solid #2a2d34; padding: 8px 10px; text-align: left; vertical-align: middle; }}
  th {{ background: #1c1f26; }}
  a {{ color: #7fb8ff; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .event-cell {{ font-weight: 600; }}
  .event-cell .source-line {{ display: block; margin-bottom: 2px; }}
  .profit-cell {{ font-weight: 700; text-align: center; }}
  .profit-pos {{ color: #4caf50; }}
  .profit-neg {{ color: #e05252; }}
  .stake-cell {{ font-weight: 600; }}
  .empty {{ text-align: center; color: #666; padding: 24px; }}
  tbody tr:nth-of-type(4n+3), tbody tr:nth-of-type(4n) {{ background: #14161b; }}
</style>
</head>
<body>
  <h1>Arbitrage Bot — Все виды спорта</h1>
  <p class="meta" id="meta">Загрузка...</p>

  <div class="calculator">
    <label for="totalStake">Сумма для расчёта ставок:</label>
    <input type="number" id="totalStake" value="{DEFAULT_TOTAL_STAKE}" min="0" step="100">
  </div>

  <h2>Совпадения между источниками</h2>
  <table id="comparisonsTable">
    <thead>
      <tr><th>Событие</th><th>Прибыль</th><th>Букмекер</th><th>Исход</th><th>Коэф.</th><th>Ставка</th></tr>
    </thead>
    <tbody id="comparisonsBody"><tr><td colspan="6" class="empty">Загрузка...</td></tr></tbody>
  </table>

  <div id="sourceSections"></div>

<script>
let lastData = null;

function fetchState() {{
  fetch('/api/state')
    .then(r => r.json())
    .then(data => {{ lastData = data; render(); }})
    .catch(() => {{}});
}}

function render() {{
  if (!lastData) return;
  document.getElementById('meta').textContent =
    'Последний опрос: ' + (lastData.last_poll_utc || 'ещё не было') +
    ' · Совпадений между источниками: ' + lastData.comparisons.length;
  renderComparisons(lastData.comparisons);
  renderSources(lastData.records_by_source);
}}

function currentStake() {{
  const v = parseFloat(document.getElementById('totalStake').value);
  return (isFinite(v) && v > 0) ? v : 0;
}}

function eventCellHtml(c) {{
  const lines = (c.bookmaker_names || []).map(bn => {{
    const text = `${{bn.bookmaker}}: ${{bn.team1}} vs ${{bn.team2}}`;
    const inner = bn.url
      ? `<a href="${{bn.url}}" target="_blank" rel="noopener">${{text}}</a>`
      : text;
    return `<span class="source-line">${{inner}}</span>`;
  }}).join('');
  return lines + `<span class="meta">${{c.sport}}</span>`;
}}

function renderComparisons(comparisons) {{
  const body = document.getElementById('comparisonsBody');
  if (!comparisons.length) {{
    body.innerHTML = '<tr><td colspan="6" class="empty">Совпадений сейчас нет</td></tr>';
    return;
  }}

  const stake = currentStake();
  let html = '';
  for (const c of comparisons) {{
    const impliedSum = c.outcomes.reduce((sum, o) => sum + 1 / o.price, 0);
    const profitClass = c.profit_percent >= 0 ? 'profit-pos' : 'profit-neg';
    const rows = c.outcomes.length;
    c.outcomes.forEach((o, i) => {{
      const betStake = impliedSum > 0 ? (stake * (1 / o.price) / impliedSum) : 0;
      html += '<tr>';
      if (i === 0) {{
        html += `<td class="event-cell" rowspan="${{rows}}">${{eventCellHtml(c)}}</td>`;
        html += `<td class="profit-cell ${{profitClass}}" rowspan="${{rows}}">${{c.profit_percent.toFixed(2)}}%</td>`;
      }}
      html += `<td>${{o.bookmaker}}</td>`;
      html += `<td>${{o.bet_label}}</td>`;
      html += `<td>${{o.price}}</td>`;
      html += `<td class="stake-cell">${{betStake.toFixed(2)}}</td>`;
      html += '</tr>';
    }});
  }}
  body.innerHTML = html;
}}

function marketLabel(marketKey) {{
  const mapMatch = /^map(\\d+)_h2h$/.exec(marketKey || 'h2h');
  return mapMatch ? `Победа (карта ${{mapMatch[1]}})` : 'Победа';
}}

function renderSources(recordsBySource) {{
  const container = document.getElementById('sourceSections');
  let html = '';
  for (const [name, records] of Object.entries(recordsBySource)) {{
    html += `<h2>${{name}} — все найденные события (${{records.length}})</h2>`;
    html += '<table><thead><tr><th>Команда 1</th><th>Команда 2</th><th>Рынок</th>' +
            '<th>Коэф. 1</th><th>Коэф. 2</th><th>Начало / Спорт</th><th>Ссылка</th></tr></thead><tbody>';
    if (!records.length) {{
      html += '<tr><td colspan="7" class="empty">Событий нет</td></tr>';
    }} else {{
      for (const r of records) {{
        const link = r.url ? `<a href="${{r.url}}" target="_blank" rel="noopener">открыть</a>` : '';
        html += `<tr><td>${{r.team1}}</td><td>${{r.team2}}</td><td>${{marketLabel(r.market)}}</td>` +
                `<td>${{r.price1}}</td><td>${{r.price2}}</td>` +
                `<td>${{r.commence_time || ''}}<br><span class="meta">${{r.sport || ''}}</span></td>` +
                `<td>${{link}}</td></tr>`;
      }}
    }}
    html += '</tbody></table>';
  }}
  container.innerHTML = html;
}}

document.getElementById('totalStake').addEventListener('input', render);
fetchState();
setInterval(fetchState, 4000);
</script>
</body>
</html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/state"):
            body = json.dumps(_snapshot()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        html = _render_page().encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)

    def log_message(self, format, *args):
        pass  # не засоряем консоль служебными логами HTTP-сервера


def start_dashboard(port):
    server = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"🖥️  Дашборд: http://127.0.0.1:{port}\n")
    return server
