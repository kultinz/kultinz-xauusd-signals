# kultinz-xauusd-signals

[![Deploy Free 24/7 on bot-hosting.net](https://img.shields.io/badge/Deploy%20Free%2024%2F7-bot--hosting.net-f59e0b?style=for-the-badge)](https://bot-hosting.net/deploy?source=github&repo=kultinz/kultinz-xauusd-signals&branch=main&name=xauusd-gold-signals)

A lightweight, beginner-friendly Telegram alert bot for **XAU/USD (Gold)** signals powered by the **Twelve Data API**.

> **Honest Disclaimer:** This is an **alert-only** project. It does **not** place trades, execute orders, or guarantee future profits. No trading strategy can guarantee an 80–90% win rate in every market condition. This bot uses strict multi-indicator confluence filters plus a conservative `TP1` target (and a live walk-forward historical win-rate checker) to prioritize higher-probability setups.

---

## Features

- **Designed for 24/7 Bot Hosting:** Ready for one-click deployment on [bot-hosting.net](https://bot-hosting.net/) (free 256 MB RAM tier), plus included manifests for **Railway**, **Render**, **Docker**, and **Procfile** PaaS hosts.
- **High-Confluence Strategy (0–100% Score):** Combines **EMA 9 / 21 / 50**, **ADX(14) + DI**, **RSI(14)**, **MACD(12, 26, 9)**, **candle close confirmation**, and **anti-overextension checks**.
- **Always Provides Stop Loss, TP1 & TP2:** Every signal response (`BUY`, `SELL`, and `HOLD` reference bias) always shows **Entry**, **Stop Loss (`SL`)**, **Take Profit 1 (`TP1` — high-probability scalp target)**, and **Take Profit 2 (`TP2` — runner target)**.
- **Market-Closed & Holiday Protection:** Automatically pauses push alerts (and saves Twelve Data API calls) during weekends (Fri 17:00 – Sun 18:00 ET), the daily rollover break (Mon–Thu 17:00–18:00 ET), major holidays (New Year's Day, Good Friday, Christmas Day & Monday-observed holidays), and early-close stale feeds.
- **Automatic TP1 / TP2 / Breakeven / SL Follow-Ups + Persistent State:** Tracks each pushed signal and sends follow-up alerts when **TP1** (*move SL to Entry*), **TP2**, **Breakeven**, or **SL** hits — saved in `data/signal_state.json` so container restarts never duplicate alerts or lose open trades.
- **1h Trend Confirmation, Session & News Filters:** Confirms `10min` setups with locally resampled `1h` EMA 9/21 trend (zero extra API credits), focuses pushes on **London/NY peak hours (`07:00–20:00 UTC` / Ghana time)**, and pauses new entries around **high-impact USD news** (auto NFP, optional live calendar feed, custom events, and 1-tap Admin pause).
- **Daily & Weekly Performance Recap:** Sends automatic session-close summaries (Mon–Thu daily, Friday/pre-holiday weekly) and supports on-demand **📋 Recap** (`/recap`, `/daily`, `/weekly`).
- **Beginner Lot Size Calculator:** Tap **🧮 Lot Size** (or `/lot 500 1`) to calculate safe gold/FX lot sizes from the latest Stop Loss with 1-tap balance/risk preset buttons and small-account cent-lot warnings.
- **Live Historical Win-Rate Tracker:** Tap **📈 Win Rate** (or `/winrate`) to see walk-forward `TP1` and `TP2` hit rates across the recent 200-candle window.
- **Zero-Tech Self-Service Onboarding:** Every user can connect **their own Telegram Bot Token + Chat ID** using either:
  - the **Visual Web Setup Wizard** (`python main.py --web` or double-click launcher), or
  - the **Guided Terminal Wizard** (`python main.py --setup`),
  with **Auto-Detect Chat ID**, mistake-proof validation, and a live test message.
- **Tappable Telegram Menu Buttons:** No slash commands to memorize!

> **New to Telegram bots?** Read [SETUP_GUIDE.md](SETUP_GUIDE.md) for zero-tech Bot Token & Chat ID steps, and [HOSTING_GUIDE.md](HOSTING_GUIDE.md) for full 24/7 hosting instructions.

---

## Quick Start & 24/7 Hosting

### 1. Free 24/7 Cloud Hosting on Bot-Hosting.net (Recommended — Phone or PC)

1. Tap **[Deploy on Bot-Hosting.net](https://bot-hosting.net/deploy?source=github&repo=kultinz/kultinz-xauusd-signals&branch=main&name=xauusd-gold-signals)** (or click **New deployment → Application → GitHub** and paste `https://github.com/kultinz/kultinz-xauusd-signals`, branch `main`).
2. Keep **Runtime** set to **Python** and click **Launch deployment**.
3. Open **Startup** → verify **Entry file** is `main.py` (leave **Start command** as `Default`).
4. Open the **Environment** tab → click **Add variable** (check **Secret**) for:
   - `TWELVE_DATA_API_KEY` (free at [twelvedata.com](https://twelvedata.com/))
   - `TELEGRAM_BOT_TOKEN` (from `@BotFather`)
   - `TELEGRAM_CHAT_ID` (from `@userinfobot` — remember to tap **START** inside your own bot first!)
   - *(Optional multi-user Web Setup Portal)*: `ENABLE_WEB_PORTAL=true`, `WEB_HOST=0.0.0.0`, and `WEB_PORT=<port from Network/Ports tab>`.
5. Click **Start**! On the Free plan, click **Renew** every 4 days in the dashboard.

See [HOSTING_GUIDE.md](HOSTING_GUIDE.md) for ZIP upload steps, troubleshooting, and **Railway / Render / Docker / VPS** guides.

### 2. Double-Click Desktop Launchers (Run on Your PC)
- **Windows:** Double-click `Start_Bot_Windows.bat`
- **Mac / Linux:** Double-click `Start_Bot_Mac_Linux.command`

The launcher installs dependencies automatically, launches the bot, and opens `http://127.0.0.1:8080` in your browser once ready.

### 3. Other Always-On Cloud Hosts (Included Files)
- **Railway.app:** `railway.json` (24/7 Python worker)
- **Render.com:** `render.yaml` (background worker blueprint)
- **Docker / VPS:** `Dockerfile` & `.dockerignore`
- **Heroku / PaaS:** `Procfile` (`worker: python main.py`)

### 4. Command-Line Setup (Optional)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Option 1: Visual Web Setup Wizard
python main.py --web --open-browser

# Option 2: Interactive Terminal Setup Wizard
python main.py --setup

# Option 3: Classic .env config
cp .env.example .env
# edit .env, then test once without sending Telegram messages:
python main.py --once --dry-run
python main.py
```

### CLI Flags

- `--web`: Launch the visual step-by-step Web Setup Wizard alongside the signal bot (default `http://127.0.0.1:8080`).
- `--port PORT`: Override the Web Setup Wizard port.
- `--open-browser`: Automatically open the Web Setup Wizard in your browser once it is ready.
- `--setup`: Launch the interactive terminal setup wizard.
- `--once`: Run a single signal check and exit.
- `--dry-run`: Print the evaluated signal to stdout without requiring Telegram credentials.
- `--env-file PATH`: Load environment variables from a custom `.env` file.

---

## High-Confluence Signal Strategy

On each check (default: every `600` seconds / 10-minute UTC candles resampled from Twelve Data `5min` bars), each factor contributes to a **0–100% Confidence Score**:

| Pillar | Max Points | Purpose |
| --- | --- | --- |
| EMA 9 / 21 / 50 Trend Stack | 25 | Trades only with clear multi-timeframe direction |
| ADX(14) + DI Strength | 20 | Skips choppy, sideways markets (`ADX < 18`) |
| RSI(14) Sweet Spot | 20 | Avoids chasing overbought (`>= 70`) or oversold (`<= 30`) extremes |
| MACD (12, 26, 9) Momentum | 15 | Confirms momentum agrees with trend |
| Candle Close Confirmation | 10 | Confirms buyers/sellers closed strong |
| Anti-Overextension Check | 10 | Avoids entries stretched `> 1.8× ATR` from EMA 9 |

- **BUY / SELL push alert triggers** only when all hard safety gates align AND confidence reaches **`>= 75%`**.
- **Risk Management Levels (always shown on BUY, SELL, and HOLD reference):**
  - **Stop Loss (SL):** Structural 5-bar swing high/low + `1.6× ATR` floor (capped at `1.35×` base distance)
  - **TP1 (Primary Target):** `0.75× ATR` (move SL to Entry / breakeven once hit)
  - **TP2 (Runner Target):** `1.8× ATR`
- **No spam:** Automated push alerts trigger once per new signal wave; `HOLD` updates never spam your chat.

---

## Private Multi-User Access Control (Invite Specific People Only)

By default, your bot stays **locked to you** — strangers cannot read signals or commands. You can grant access to **specific people only** in two easy ways:

### Method 1 — 1-Tap Approval Right Inside Telegram (No Restart Needed!)
1. Give your friend the link to your Telegram bot and tell them to tap **START**.
2. They see a **Private Bot** message showing their numeric Chat ID and a **🙋 Request Access** button.
3. When they tap **🙋 Request Access**, **you (Admin)** get an instant notification with **✅ Approve** and **❌ Decline** buttons.
4. Tap **✅ Approve** — they immediately receive the welcome message, menu buttons, and live BUY/SELL alerts!
5. Anytime later, tap **👥 Manage Users** (or send `/users`) to see approved people, add someone with `/allow 123456789 Friend`, or remove someone with **❌ Remove** (`/revoke 123456789`).
6. Tap **📢 Send to All** (or send `/broadcast Your message`) to send an announcement to all approved users, or `/dm 123456789 Your message` to message one user directly.

### Method 2 — Multiple Chat IDs in `.env` / `bot-hosting.net`
Put comma-separated numeric Chat IDs in `TELEGRAM_CHAT_ID` (and/or `ALLOWED_CHAT_IDS`):

```env
TELEGRAM_CHAT_ID=987654321,111222333,-1001234567890
# Optional: pick which personal Chat ID receives approval buttons (defaults to first positive ID)
ADMIN_CHAT_ID=987654321
ENABLE_ACCESS_REQUESTS=true
```

---

## Telegram Buttons & Commands

| Button | Command | Action |
| --- | --- | --- |
| **📊 Latest Signal** | `/signal` or `/price` | Current price, Confidence %, **SL**, **TP1**, and **TP2** |
| **📈 Win Rate** | `/winrate` or `/stats` | Walk-forward historical TP1/TP2 win rate |
| **📋 Recap** | `/recap`, `/daily`, `/weekly` | Daily (last 24h) & weekly (last 5 trading days) summary |
| **🧮 Lot Size** | `/lot [balance] [risk%] [sl]` | Beginner position-size calculator with 1-tap preset buttons |
| **📰 News Filter** | `/news [mins] [reason]` / `/news off` | View USD news & session status (Admin: pause/resume alerts) |
| **🔔 Alerts ON/OFF** | `/mute` or `/unmute` | Pause or resume automatic push alerts |
| **⚙️ Bot Status** | `/status` | Uptime, alert state, last check, and latest signal |
| **👥 Manage Users** *(Admin)* | `/users`, `/allow <id> [name]`, `/revoke <id>` | View, approve, or remove specific people |
| **📢 Send to All** *(Admin)* | `/broadcast <msg>`, `/dm <id> <msg>`, `/cancel` | Send an announcement to all approved users (or DM one user) |
| **❓ Help & Guide** | `/help` or `/start` | Strategy overview and tappable menu |

Each bot ignores commands from anyone not on its approved list (unapproved private users only see the Private Bot / Request Access prompt on `/start` or `/request`).

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `TWELVE_DATA_API_KEY` | *(required)* | Free API key from [twelvedata.com](https://twelvedata.com/) |
| `TELEGRAM_BOT_TOKEN` | *(optional with `--web`)* | Single-bot token from `@BotFather` |
| `TELEGRAM_CHAT_ID` | *(optional with `--web`)* | Single ID or comma-separated numeric Chat IDs (`id1,id2,-100...`) |
| `ALLOWED_CHAT_IDS` | *(optional)* | Extra comma-separated allowed Chat IDs (merged with `TELEGRAM_CHAT_ID`) |
| `ADMIN_CHAT_ID` | *(first personal ID)* | Personal Chat ID that receives 1-tap approval requests & Admin menu |
| `ENABLE_ACCESS_REQUESTS` | `true` | Show the **🙋 Request Access** button to unapproved private users |
| `SYMBOL` | `XAU/USD` | Instrument symbol |
| `CANDLE_INTERVAL` | `10min` | `1min`, `5min`, `10min`, `15min`, `30min`, `45min`, `1h`, `2h`, `4h`, `8h`, `1day`, `1week`, `1month` |
| `CHECK_INTERVAL_SECONDS` | `600` | Seconds between scheduled checks (minimum `10`) |
| `CANDLE_OUTPUTSIZE` | `200` | Candles fetched per check (also powers `/winrate`) |
| `EMA_FAST_PERIOD` / `EMA_SLOW_PERIOD` / `EMA_TREND_PERIOD` | `9` / `21` / `50` | EMA trend stack periods |
| `RSI_PERIOD` | `14` | Wilder RSI period |
| `RSI_BUY_MIN` / `RSI_OVERBOUGHT` | `52` / `70` | Bullish RSI range |
| `RSI_OVERSOLD` / `RSI_SELL_MAX` | `30` / `48` | Bearish RSI range |
| `ADX_PERIOD` / `ADX_MIN` | `14` / `18` | ADX trend strength filter |
| `MACD_FAST_PERIOD` / `MACD_SLOW_PERIOD` / `MACD_SIGNAL_PERIOD` | `12` / `26` / `9` | MACD parameters |
| `MIN_CONFIDENCE` | `75` | Minimum 0–100% confluence score for push alerts |
| `ATR_PERIOD` | `14` | Wilder ATR period |
| `ATR_SL_MULTIPLIER` | `1.6` | Stop Loss ATR multiplier (paired with 5-bar swing) |
| `ATR_TP1_MULTIPLIER` | `0.75` | Primary high-probability Take Profit multiplier |
| `ATR_TP2_MULTIPLIER` | `1.8` | Runner Take Profit multiplier |
| `SEND_STARTUP_MESSAGE` | `true` | Send online notification on startup |
| `ENABLE_TELEGRAM_COMMANDS` | `true` | Enable button & command polling |
| `RESPECT_MARKET_HOURS` | `true` | Skip automated checks & alerts when market is closed (weekends, daily rollover, holidays, stale feed) |
| `MAX_CANDLE_AGE_MINUTES` | `45` | Max allowed latest candle age during open hours before treating feed as stale (`0` disables; auto-scales to `3× interval`) |
| `ENABLE_DAILY_RECAP` | `true` | Auto-send Mon–Thu session-close daily performance recap (`17:00 ET`) |
| `ENABLE_WEEKLY_RECAP` | `true` | Auto-send Friday (or pre-holiday Thursday) weekly performance recap |
| `RECAP_CANDLE_OUTPUTSIZE` | `800` | Candles fetched for `/recap` & weekly summary (1 API credit) |
| `LOT_CONTRACT_SIZE` | `100` | Units per `1.00` standard lot (`100` oz gold; auto-detected for XAG/FX/crypto when `100`) |
| `ENABLE_TP_SL_ALERTS` | `true` | Auto-send TP1 / TP2 / Breakeven / SL follow-up alerts |
| `SIGNAL_STATE_FILE` | `data/signal_state.json` | Gitignored JSON persisting wave, open trade, outcomes, and manual pauses |
| `ENABLE_HTF_CONFIRMATION` | `true` | Require locally resampled `1h` EMA 9/21 trend alignment (0 extra API credits) |
| `HTF_EMA_FAST_PERIOD` / `HTF_EMA_SLOW_PERIOD` | `9` / `21` | `1h` trend confirmation EMA periods |
| `ENABLE_SESSION_FILTER` | `true` | Push new alerts only during active London/NY liquidity window |
| `SESSION_START_HOUR_UTC` / `SESSION_END_HOUR_UTC` | `7` / `20` | Active UTC session hours (`07:00–20:00 UTC` = Ghana time) |
| `ENABLE_NEWS_FILTER` | `true` | Pause new entries around high-impact USD news (auto NFP + live feed + custom) |
| `ENABLE_LIVE_NEWS_FEED` | `true` | Best-effort cached weekly USD high-impact news feed (6h cache) |
| `NEWS_BLACKOUT_BEFORE_MINUTES` / `NEWS_BLACKOUT_AFTER_MINUTES` | `20` / `20` | Blackout window before/after high-impact USD news events |
| `NEWS_EVENTS_UTC` | *(empty)* | Optional comma-separated custom events (`2027-01-13T13:30:00Z|US CPI`) |
| `ENABLE_WEB_PORTAL` | `false` | Auto-enabled when `PORT` env var is set or `--web` is passed |
| `WEB_HOST` / `WEB_PORT` | `127.0.0.1` / `8080` | Web Setup Wizard bind host/port |
| `CONNECTIONS_FILE` | `data/connected_bots.json` | Local gitignored registry of connected/approved users |
| `LOG_LEVEL` | `INFO` | Logging level |

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)