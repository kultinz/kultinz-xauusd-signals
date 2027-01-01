"""Zero-dependency visual Web Setup Wizard for connecting personal Telegram bots."""

from __future__ import annotations

from dataclasses import replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

from app.bot import SignalBotRunner
from app.formatter import format_welcome_test_message
from app.onboarding import (
    BotConnectionStore,
    ConnectedBot,
    OnboardingValidationError,
    auto_detect_chat_id,
    sanitize_and_validate_bot_token,
    sanitize_and_validate_chat_id,
    verify_bot_token,
    verify_twelvedata_key,
)
from app.telegram_bot import MAIN_MENU_KEYBOARD, TelegramClient, TelegramError
from app.twelvedata import TwelveDataClient

logger = logging.getLogger(__name__)

_PORTAL_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>XAU/USD Gold Signal Bot — Easy Setup</title>
  <style>
    :root {
      --bg: #0f172a;
      --card: #1e293b;
      --card-2: #0b1220;
      --border: #334155;
      --text: #f8fafc;
      --muted: #94a3b8;
      --gold: #f59e0b;
      --gold-dark: #d97706;
      --green: #22c55e;
      --green-bg: rgba(34, 197, 94, 0.14);
      --red: #ef4444;
      --red-bg: rgba(239, 68, 68, 0.14);
      --blue: #38bdf8;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top right, #1e293b, #0f172a 55%);
      color: var(--text);
      line-height: 1.5;
    }
    .container {
      max-width: 820px;
      margin: 0 auto;
      padding: 24px 16px 56px;
    }
    header {
      text-align: center;
      margin-bottom: 24px;
    }
    header .badge {
      display: inline-block;
      background: rgba(245, 158, 11, 0.18);
      color: var(--gold);
      border: 1px solid rgba(245, 158, 11, 0.45);
      border-radius: 999px;
      padding: 4px 12px;
      font-size: 13px;
      font-weight: 600;
      margin-bottom: 8px;
    }
    h1 { margin: 4px 0 8px; font-size: 28px; }
    .subtitle { color: var(--muted); margin: 0; font-size: 15px; }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
      margin-bottom: 18px;
      box-shadow: 0 10px 30px rgba(0,0,0,0.25);
    }
    .card h2 {
      margin: 0 0 10px;
      font-size: 19px;
      display: flex;
      align-items: center;
      gap: 10px;
    }
    .step-num {
      display: inline-flex;
      width: 28px;
      height: 28px;
      align-items: center;
      justify-content: center;
      border-radius: 50%;
      background: var(--gold);
      color: #0f172a;
      font-weight: 800;
      font-size: 14px;
      flex-shrink: 0;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 12px;
      margin-top: 12px;
    }
    .stat {
      background: var(--card-2);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px;
    }
    .stat .label { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; }
    .stat .value { font-size: 18px; font-weight: 700; margin-top: 4px; }
    .buy { color: var(--green); }
    .sell { color: var(--red); }
    ol.guide { margin: 8px 0 14px; padding-left: 20px; color: #cbd5e1; font-size: 14px; }
    ol.guide li { margin-bottom: 6px; }
    label { display: block; font-size: 14px; font-weight: 600; margin-bottom: 6px; }
    input[type="text"], input[type="password"] {
      width: 100%;
      padding: 11px 12px;
      border-radius: 9px;
      border: 1px solid var(--border);
      background: var(--card-2);
      color: var(--text);
      font-size: 14px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    }
    input:focus { outline: 2px solid var(--gold); border-color: transparent; }
    .row { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 10px; }
    button {
      cursor: pointer;
      border: none;
      border-radius: 9px;
      padding: 10px 16px;
      font-size: 14px;
      font-weight: 700;
      transition: transform 0.08s ease, opacity 0.15s ease;
    }
    button:active { transform: translateY(1px); }
    button:disabled { opacity: 0.55; cursor: not-allowed; }
    .btn-primary { background: var(--gold); color: #0f172a; }
    .btn-primary:hover { background: var(--gold-dark); }
    .btn-secondary { background: #334155; color: var(--text); }
    .btn-secondary:hover { background: #475569; }
    .btn-success { background: var(--green); color: #052e16; }
    .feedback {
      margin-top: 10px;
      padding: 10px 12px;
      border-radius: 9px;
      font-size: 14px;
      display: none;
    }
    .feedback.ok { display: block; background: var(--green-bg); border: 1px solid rgba(34,197,94,0.45); color: #bbf7d0; }
    .feedback.err { display: block; background: var(--red-bg); border: 1px solid rgba(239,68,68,0.45); color: #fecaca; }
    .examples {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin: 10px 0 12px;
      font-size: 13px;
    }
    .ex { background: var(--card-2); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; }
    .ex code { color: #e2e8f0; word-break: break-all; }
    .hidden { display: none; }
    a { color: var(--blue); }
    .disclaimer {
      font-size: 12px;
      color: var(--muted);
      text-align: center;
      margin-top: 18px;
    }
    @media (max-width: 600px) { .examples { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div class="badge">XAU/USD Gold Signals • Zero-Tech Setup</div>
      <h1>Connect Your Own Telegram Bot</h1>
      <p class="subtitle">Follow these 3 simple steps so you get automatic BUY/SELL alerts with Stop Loss, TP1, and TP2 straight to your Telegram.</p>
    </header>

    <section class="card" id="status-card">
      <h2>Live Market &amp; Strategy Status</h2>
      <div class="grid">
        <div class="stat"><div class="label">Pair / Timeframe</div><div class="value" id="st-pair">XAU/USD (10min)</div></div>
        <div class="stat"><div class="label">Market Hours</div><div class="value" id="st-market">Checking...</div></div>
        <div class="stat"><div class="label">Current Signal</div><div class="value" id="st-action">Waiting...</div></div>
        <div class="stat"><div class="label">Stop Loss (SL)</div><div class="value" id="st-sl">—</div></div>
        <div class="stat"><div class="label">TP1 / TP2</div><div class="value" id="st-tp">—</div></div>
        <div class="stat"><div class="label">Historical Win Rate</div><div class="value" id="st-wr">—</div></div>
        <div class="stat"><div class="label">Connected Bots</div><div class="value" id="st-bots">0</div></div>
      </div>
    </section>

    <section class="card hidden" id="td-card">
      <h2><span class="step-num">!</span> Market Data Key Needed (Host Setup Only)</h2>
      <p class="subtitle">Before anyone can receive live gold prices, enter the free Twelve Data API key from <a href="https://twelvedata.com/" target="_blank" rel="noopener">twelvedata.com</a>.</p>
      <div class="row" style="margin-top:12px;">
        <input type="password" id="td-key-input" placeholder="Paste your Twelve Data API key here" />
        <button class="btn-primary" id="btn-save-td">Save &amp; Verify Market Key</button>
      </div>
      <div class="feedback" id="td-feedback"></div>
    </section>

    <section class="card">
      <h2><span class="step-num">1</span> Create Your Telegram Bot &amp; Paste Token</h2>
      <ol class="guide">
        <li>Open Telegram and search for <b>@BotFather</b> (it has a blue checkmark).</li>
        <li>Tap <b>Start</b>, then send <code>/newbot</code>.</li>
        <li>Give it any name (example: <i>My Gold Alerts</i>) and a username ending in <code>bot</code> (example: <i>mygold123_bot</i>).</li>
        <li>Copy the long <b>HTTP API Token</b> BotFather gives you and paste it below.</li>
      </ol>
      <div class="examples">
        <div class="ex"><b class="buy">RIGHT ✓</b><br /><code>123456789:ABCdefGHI_jklMNO-pqrSTUvwx</code></div>
        <div class="ex"><b class="sell">WRONG ✗</b><br /><code>@mygold123_bot</code> or <code>https://t.me/mygold123_bot</code></div>
      </div>
      <label for="bot-token">Your Telegram Bot Token</label>
      <input type="password" id="bot-token" placeholder="Paste token from @BotFather (contains a : colon)" autocomplete="off" />
      <div class="row">
        <button class="btn-primary" id="btn-verify-token">Verify Bot Token</button>
        <button class="btn-secondary" id="btn-toggle-token" type="button">Show/Hide</button>
      </div>
      <div class="feedback" id="token-feedback"></div>
    </section>

    <section class="card">
      <h2><span class="step-num">2</span> Press START in Your Bot &amp; Get Your Chat ID</h2>
      <ol class="guide">
        <li>Open your new bot in Telegram (<span id="bot-link-placeholder">search its @username</span>) and tap <b>START</b> (or send <code>hi</code>).</li>
        <li>Click <b>Auto-Detect My Chat ID</b> below — it fills your number automatically with zero mistakes!</li>
        <li><i>Alternative:</i> Message <b>@userinfobot</b> on Telegram and paste the numeric <b>Id</b> it sends back.</li>
      </ol>
      <div class="examples">
        <div class="ex"><b class="buy">RIGHT ✓</b><br /><code>987654321</code> (personal) or <code>-1001234567890</code> (channel)</div>
        <div class="ex"><b class="sell">WRONG ✗</b><br />Your <code>@username</code> or the numbers before <code>:</code> in your token</div>
      </div>
      <label for="chat-id">Your Telegram Chat ID</label>
      <input type="text" id="chat-id" placeholder="Numbers only (click Auto-Detect below)" autocomplete="off" />
      <div class="row">
        <button class="btn-secondary" id="btn-detect-chat">Auto-Detect My Chat ID</button>
      </div>
      <div class="feedback" id="chat-feedback"></div>
    </section>

    <section class="card">
      <h2><span class="step-num">3</span> Test &amp; Connect Your Bot</h2>
      <p class="subtitle">We will send a real welcome message with tappable menu buttons to your Telegram right now to prove everything works.</p>
      <label for="bot-label" style="margin-top:12px;">Nickname (optional)</label>
      <input type="text" id="bot-label" placeholder="e.g. Alex's Phone" />
      <div class="row">
        <button class="btn-success" id="btn-connect">Send Test Alert &amp; Connect My Bot</button>
      </div>
      <div class="feedback" id="connect-feedback"></div>
    </section>

    <section class="card">
      <h2>☁️ Want Your Bot Running 24/7 (Even When Your Phone/PC Is Off)?</h2>
      <p class="subtitle">Host your own copy free on <b>bot-hosting.net</b> in 3 quick steps — no coding needed:</p>
      <ol class="guide" style="margin-top:10px;">
        <li>Click the button below to create a <b>Python</b> deployment directly from GitHub.</li>
        <li>Open the <b>Environment</b> tab, add <code>TWELVE_DATA_API_KEY</code>, <code>TELEGRAM_BOT_TOKEN</code>, and <code>TELEGRAM_CHAT_ID</code> (check <i>Secret</i>).</li>
        <li>Click <b>Start</b> — your bot runs 24/7 in the cloud!</li>
      </ol>
      <div class="row">
        <a href="https://bot-hosting.net/deploy?source=github&amp;repo=kultinz/kultinz-xauusd-signals&amp;branch=main&amp;name=xauusd-gold-signals" target="_blank" rel="noopener" style="text-decoration:none;">
          <button type="button" class="btn-primary">Deploy Free 24/7 on bot-hosting.net ↗</button>
        </a>
      </div>
    </section>

    <p class="disclaimer">
      Alert-only tool — does not place trades or guarantee future profits. Historical win rates are simulations on recent market candles.
    </p>
  </div>

  <script>
    const tokenInput = document.getElementById("bot-token");
    const chatInput = document.getElementById("chat-id");
    const labelInput = document.getElementById("bot-label");

    function showFeedback(elId, ok, msg, hint) {
      const el = document.getElementById(elId);
      el.className = "feedback " + (ok ? "ok" : "err");
      el.textContent = hint ? `${msg} — Tip: ${hint}` : msg;
    }

    async function postJson(url, body) {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      return { ok: res.ok, data };
    }

    async function refreshStatus() {
      try {
        const res = await fetch("/api/status");
        const data = await res.json();
        document.getElementById("st-pair").textContent = `${data.symbol} (${data.interval})`;
        document.getElementById("st-bots").textContent = String(data.connected_bots_count);

        const marketEl = document.getElementById("st-market");
        if (data.market_open === false) {
          const reopen = data.next_market_open_utc ? ` (opens ${data.next_market_open_utc})` : "";
          marketEl.textContent = `CLOSED — ${data.market_status || "Market Closed"}${reopen}`;
          marketEl.className = "value sell";
        } else {
          marketEl.textContent = data.market_status || "OPEN";
          marketEl.className = "value buy";
        }

        const tdCard = document.getElementById("td-card");
        if (!data.market_feed_ready) {
          tdCard.classList.remove("hidden");
        } else {
          tdCard.classList.add("hidden");
        }

        if (data.latest_signal) {
          const s = data.latest_signal;
          const actionEl = document.getElementById("st-action");
          actionEl.textContent = `${s.action} (${s.confidence}%)`;
          actionEl.className = "value " + (s.action === "BUY" ? "buy" : s.action === "SELL" ? "sell" : "");
          document.getElementById("st-sl").textContent = Number(s.stop_loss).toFixed(2);
          document.getElementById("st-tp").textContent = `${Number(s.take_profit).toFixed(2)} / ${Number(s.take_profit_2).toFixed(2)}`;
        }
        if (data.win_rate && data.win_rate.closed_signals > 0) {
          document.getElementById("st-wr").textContent = `${data.win_rate.tp1_win_rate.toFixed(1)}% (${data.win_rate.tp1_wins}W/${data.win_rate.losses}L)`;
        }
      } catch (_err) {}
    }

    document.getElementById("btn-toggle-token").addEventListener("click", () => {
      tokenInput.type = tokenInput.type === "password" ? "text" : "password";
    });

    document.getElementById("btn-save-td").addEventListener("click", async () => {
      const apiKey = document.getElementById("td-key-input").value;
      const { ok, data } = await postJson("/api/save-twelvedata-key", { api_key: apiKey });
      if (ok) {
        showFeedback("td-feedback", true, `Market data connected! Latest XAU/USD price: ${Number(data.price).toFixed(2)}`);
        refreshStatus();
      } else {
        showFeedback("td-feedback", false, data.error || "Invalid key", data.hint);
      }
    });

    document.getElementById("btn-verify-token").addEventListener("click", async () => {
      const { ok, data } = await postJson("/api/verify-token", { bot_token: tokenInput.value });
      if (ok) {
        const handle = data.username ? `@${data.username}` : data.first_name;
        showFeedback("token-feedback", true, `Token verified! Bot found: ${handle}. Now proceed to Step 2.`);
        if (data.username) {
          const linkSpan = document.getElementById("bot-link-placeholder");
          linkSpan.textContent = "";
          const a = document.createElement("a");
          a.href = `https://t.me/${encodeURIComponent(data.username)}`;
          a.target = "_blank";
          a.rel = "noopener";
          a.textContent = `@${data.username}`;
          linkSpan.appendChild(a);
        }
      } else {
        showFeedback("token-feedback", false, data.error || "Could not verify token", data.hint);
      }
    });

    document.getElementById("btn-detect-chat").addEventListener("click", async () => {
      const { ok, data } = await postJson("/api/detect-chat-id", { bot_token: tokenInput.value });
      if (ok) {
        chatInput.value = data.chat_id;
        showFeedback("chat-feedback", true, `Found your Chat ID: ${data.chat_id} (${data.chat_title}). Now click Step 3!`);
      } else {
        showFeedback("chat-feedback", false, data.error || "Could not detect Chat ID", data.hint);
      }
    });

    document.getElementById("btn-connect").addEventListener("click", async () => {
      const btn = document.getElementById("btn-connect");
      btn.disabled = true;
      try {
        const { ok, data } = await postJson("/api/connect-bot", {
          bot_token: tokenInput.value,
          chat_id: chatInput.value,
          label: labelInput.value,
        });
        if (ok) {
          showFeedback("connect-feedback", true, data.message || "Connected! Check your Telegram for the welcome message.");
          tokenInput.value = "";
          refreshStatus();
        } else {
          showFeedback("connect-feedback", false, data.error || "Connection failed", data.hint);
        }
      } finally {
        btn.disabled = false;
      }
    });

    refreshStatus();
    setInterval(refreshStatus, 15000);
  </script>
</body>
</html>
"""


def _write_env_key(env_path: Path, key: str, value: str) -> None:
    lines: list[str] = []
    found = False
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith(f"{key}="):
                lines.append(f"{key}={value}")
                found = True
            else:
                lines.append(line)
    if not found:
        lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass


class WebPortalServer:
    """Background HTTP server serving the beginner-friendly setup wizard and JSON API."""

    def __init__(
        self,
        runner: SignalBotRunner,
        store: BotConnectionStore,
        host: str = "127.0.0.1",
        port: int = 8080,
        env_path: str = ".env",
    ) -> None:
        self.runner = runner
        self.store = store
        self.host = host
        self.port = port
        self.env_path = Path(env_path)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def bound_port(self) -> int:
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self.port

    def _build_handler(self) -> type[BaseHTTPRequestHandler]:
        portal = self

        class PortalHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                logger.debug("Web portal: " + format, *args)

            def _send_json(self, status: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any]:
                length_raw = self.headers.get("Content-Length", "0")
                try:
                    length = min(65536, max(0, int(length_raw)))
                except ValueError:
                    return {}
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, ValueError):
                    return {}
                return data if isinstance(data, dict) else {}

            def do_GET(self) -> None:  # noqa: N802
                if self.path in {"/", "/index.html"}:
                    body = _PORTAL_HTML.encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if self.path == "/api/status":
                    result = portal.runner.last_result
                    stats = portal.runner.last_stats
                    m_status = portal.runner.current_market_status()
                    s_status = portal.runner.current_session_status()
                    n_status = portal.runner.current_news_status()
                    active = portal.runner.active_trade
                    next_open_str = (
                        m_status.next_open_utc.strftime("%Y-%m-%d %H:%M UTC")
                        if m_status.next_open_utc is not None
                        else None
                    )
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "symbol": portal.runner.config.symbol,
                            "interval": portal.runner.config.candle_interval,
                            "market_feed_ready": portal.runner.market_client is not None,
                            "market_open": m_status.is_open,
                            "market_status": m_status.reason,
                            "next_market_open_utc": next_open_str,
                            "in_trading_session": s_status.in_session if s_status is not None else True,
                            "trading_session": s_status.label if s_status is not None else "24h All Sessions",
                            "news_blackout": n_status.is_blackout,
                            "news_status": n_status.reason,
                            "active_trade": (
                                {
                                    "direction": active.direction,
                                    "entry_price": active.entry_price,
                                    "stop_loss": active.stop_loss,
                                    "take_profit": active.take_profit,
                                    "take_profit_2": active.take_profit_2,
                                    "tp1_hit": active.tp1_hit,
                                    "status": active.status,
                                }
                                if active is not None and active.status == "OPEN"
                                else None
                            ),
                            "connected_bots_count": portal.runner.active_bot_count(),
                            "connected_bots": portal.runner.list_session_summaries(),
                            "latest_signal": (
                                {
                                    "action": result.action,
                                    "bias": result.bias,
                                    "confidence": result.confidence,
                                    "price": result.price,
                                    "stop_loss": result.stop_loss,
                                    "take_profit": result.take_profit,
                                    "take_profit_2": result.take_profit_2,
                                }
                                if result is not None
                                else None
                            ),
                            "win_rate": (
                                {
                                    "total_signals": stats.total_signals,
                                    "closed_signals": stats.closed_signals,
                                    "tp1_wins": stats.tp1_wins,
                                    "tp2_wins": stats.tp2_wins,
                                    "losses": stats.losses,
                                    "tp1_win_rate": stats.tp1_win_rate,
                                    "tp2_win_rate": stats.tp2_win_rate,
                                }
                                if stats is not None
                                else None
                            ),
                        },
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                payload = self._read_json()

                if self.path == "/api/save-twelvedata-key":
                    if portal.runner.market_client is not None:
                        self._send_json(
                            HTTPStatus.FORBIDDEN,
                            {
                                "error": "Market data key is already configured on this host.",
                                "hint": "To change it, update TWELVE_DATA_API_KEY in .env or host settings.",
                            },
                        )
                        return
                    api_key = str(payload.get("api_key", "")).strip()
                    if len(api_key) >= 2 and api_key[0] == api_key[-1] and api_key[0] in {'"', "'"}:
                        api_key = api_key[1:-1].strip()
                    try:
                        price = verify_twelvedata_key(api_key, symbol=portal.runner.config.symbol)
                    except OnboardingValidationError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, exc.to_dict())
                        return

                    _write_env_key(portal.env_path, "TWELVE_DATA_API_KEY", api_key)
                    new_config = replace(portal.runner.config, twelve_data_api_key=api_key)
                    portal.runner.set_market_client(TwelveDataClient(api_key=api_key), new_config)
                    self._send_json(HTTPStatus.OK, {"ok": True, "price": price})
                    return

                if self.path == "/api/verify-token":
                    raw_token = str(payload.get("bot_token", ""))
                    try:
                        info = verify_bot_token(raw_token)
                    except OnboardingValidationError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, exc.to_dict())
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, **info})
                    return

                if self.path == "/api/detect-chat-id":
                    raw_token = str(payload.get("bot_token", ""))
                    try:
                        detected = auto_detect_chat_id(raw_token)
                    except OnboardingValidationError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, exc.to_dict())
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True, **detected})
                    return

                if self.path == "/api/connect-bot":
                    raw_token = str(payload.get("bot_token", ""))
                    raw_chat = str(payload.get("chat_id", ""))
                    label = str(payload.get("label", "")).strip()
                    try:
                        token = sanitize_and_validate_bot_token(raw_token)
                        chat_id = sanitize_and_validate_chat_id(raw_chat, bot_token=token)
                        info = verify_bot_token(token)
                    except OnboardingValidationError as exc:
                        self._send_json(HTTPStatus.BAD_REQUEST, exc.to_dict())
                        return

                    client = TelegramClient(bot_token=token, default_chat_id=chat_id)
                    welcome_text = format_welcome_test_message(
                        portal.runner.config,
                        bot_username=info.get("username", ""),
                    )
                    try:
                        client.send_message(
                            welcome_text,
                            chat_id=chat_id,
                            reply_markup=MAIN_MENU_KEYBOARD,
                        )
                    except TelegramError as exc:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {
                                "step": "telegram",
                                "error": "Could not send test message to that Chat ID.",
                                "hint": "Make sure you opened your bot in Telegram and tapped START first. "
                                f"Details: {exc}",
                            },
                        )
                        return

                    record = portal.store.upsert_bot(
                        ConnectedBot(
                            bot_token=token,
                            chat_id=chat_id,
                            bot_username=info.get("username", ""),
                            label=label,
                            alerts_enabled=True,
                        )
                    )
                    portal.runner.register_bot_connection(record, drain_updates=True)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "message": f"Connected {record.label}! Check Telegram — your welcome message with buttons has arrived.",
                            "bot_username": record.bot_username,
                            "chat_id": record.chat_id,
                        },
                    )
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        return PortalHandler

    def start(self) -> None:
        """Start the HTTP server in a daemon thread."""
        self._httpd = ThreadingHTTPServer((self.host, self.port), self._build_handler())
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="web-setup-portal",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Web Setup Portal running at http://%s:%d",
            self.host,
            self.bound_port,
        )

    def stop(self) -> None:
        """Shut down the HTTP server cleanly."""
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
