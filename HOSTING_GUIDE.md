# 24/7 Cloud Hosting Guide

Keep your **XAU/USD Gold Signal Bot** running around the clock — even when your phone or computer is turned off.

> **Need your Bot Token & Chat ID first?** Follow [SETUP_GUIDE.md](SETUP_GUIDE.md) so you don't make any copy-paste mistakes.

---

## Method 1 — Bot-Hosting.net (Free 24/7 • Recommended)

Works right from your **phone or PC browser** — no credit card required on the Free plan, and this bot only uses ~25 MB of the 256 MB RAM free allowance.

### Option 1A — 1-Click Deploy From GitHub (Easiest)

Click this link to pre-fill the deployment automatically:

**[Deploy on Bot-Hosting.net](https://bot-hosting.net/deploy?source=github&repo=kultinz/kultinz-xauusd-signals&branch=main&name=xauusd-gold-signals)**

1. Sign in (or create a free account) on **bot-hosting.net**.
2. Confirm the **Runtime** is **Python** (newest version).
3. Click **Launch deployment**.
4. Jump to **Step 3: Add Your Secrets** below.

### Option 1B — Manual GitHub Import

1. Open your **bot-hosting.net** dashboard and click **New deployment**.
2. Choose **Application** → click **Continue**.
3. Under **Source**, choose **GitHub**.
4. Paste the public repository URL:
   ```text
   https://github.com/kultinz/kultinz-xauusd-signals
   ```
5. Set **Branch** to `main` and leave **Pull automatically at every restart** checked (so future updates load automatically).
6. Under **Runtime**, choose **Python** (newest version).
7. Enter a deployment name (for example `xauusd-gold-signals`) and click **Launch deployment**.

### Option 1C — Upload a ZIP File

1. Download this repository as a `.zip` file from GitHub (**Code → Download ZIP**).
2. In **bot-hosting.net**, click **New deployment** → **Application** → **Archive**, pick **Python**, and upload the `.zip` file.
3. **Important:** Open the **Files** tab. If everything extracted inside a subfolder like `kultinz-xauusd-signals-main/`, select everything inside it, click **Move**, and choose **`/` (root)** so `main.py` and `requirements.txt` sit directly at the root.
4. Never upload `.venv/`, `.env`, or `data/` — `bot-hosting.net` installs `requirements.txt` automatically on every start.

---

### Check `Startup` Settings

1. Open **Startup** (under **More**, or from **Settings**).
2. Verify:
   - **Runtime:** `Python`
   - **Entry file:** `main.py` (or `app/main.py` — both work identically)
   - **Start command:** leave as `Default`
3. Click **Save and apply** if you changed anything.

---

### Add Your Secrets (Environment Tab)

1. Open the **Environment** tab in your deployment.
2. Click **Add variable** for each required key below (check **Secret** to keep your keys private):

| Key | Where to Get It | Example |
| --- | --- | --- |
| `TWELVE_DATA_API_KEY` | Free at [twelvedata.com](https://twelvedata.com/) | `a1b2c3d4e5...` |
| `TELEGRAM_BOT_TOKEN` | `@BotFather` → `/newbot` | `123456789:ABCdefGHI...` |
| `TELEGRAM_CHAT_ID` | `@userinfobot` (`Id:`) — or comma-separated IDs for multiple approved people | `987654321` or `987654321,111222333` |
| `ALLOWED_CHAT_IDS` *(optional)* | Extra comma-separated Chat IDs merged with `TELEGRAM_CHAT_ID` | `444555666,777888999` |
| `ADMIN_CHAT_ID` *(optional)* | Your personal Chat ID for 1-tap Approve/Decline buttons (defaults to first personal ID) | `987654321` |
| `ENABLE_ACCESS_REQUESTS` *(optional)* | Show **🙋 Request Access** to unapproved private users (`true` by default) | `true` |
| `RESPECT_MARKET_HOURS` *(optional)* | Pause automated checks & alerts when XAU/USD is closed (`true` by default) | `true` |
| `MAX_CANDLE_AGE_MINUTES` *(optional)* | Skip alerts if the latest candle is stale/frozen (`45` by default; `0` disables) | `45` |
| `ENABLE_DAILY_RECAP` / `ENABLE_WEEKLY_RECAP` *(optional)* | Auto-send Mon–Thu daily and Friday weekly session-close recaps (`true` by default) | `true` |
| `RECAP_CANDLE_OUTPUTSIZE` *(optional)* | Candles analyzed for `/recap` & weekly summary (`800` by default) | `800` |
| `LOT_CONTRACT_SIZE` *(optional)* | Units per `1.00` standard lot for `/lot` (`100` oz for gold) | `100` |
| `ENABLE_TP_SL_ALERTS` / `SIGNAL_STATE_FILE` *(optional)* | Auto TP1/TP2/BE/SL follow-ups saved across restarts (`true`, `data/signal_state.json`) | `true` |
| `ENABLE_HTF_CONFIRMATION` *(optional)* | Require `1h` EMA 9/21 trend alignment (`true` by default; 0 extra API calls) | `true` |
| `ENABLE_SESSION_FILTER` *(optional)* | Focus push alerts on London/NY hours (`07:00–20:00 UTC` by default) | `true` |
| `ENABLE_NEWS_FILTER` *(optional)* | Pause entries around high-impact USD news (`true` by default; NFP + live feed + `/news`) | `true` |

> **Tip (No Restarts Needed):** Anyone else who taps **START** on your bot stays blocked until you tap **✅ Approve** on their access request notification (or run `/allow <chat_id>` in Telegram). Tap **👥 Manage Users** anytime to remove someone.

#### Optional: Host the Multi-User Web Setup Wizard

Want other zero-tech users to visit your hosted page and connect **their own** Bot Token & Chat ID without touching bot-hosting.net? Add these variables in **Environment**:

| Key | Value |
| --- | --- |
| `ENABLE_WEB_PORTAL` | `true` |
| `WEB_HOST` | `0.0.0.0` |
| `WEB_PORT` | *(the port shown in your **Network / Ports** tab)* |

*(When `ENABLE_WEB_PORTAL=true`, `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are optional.)*

---

### Start & Keep It Online

1. Click **Start** at the top right.
2. Open the **Console** tab — wait for `pip install -r requirements.txt` to finish and confirm you see:
   ```text
   Starting XAU/USD (10min) signal bot; interval=600s ...
   ```
3. Check Telegram — your bot should send the **Online** message with tappable menu buttons (make sure you tapped **START** inside your own bot first!).
4. **Free plan tip:** Remember to click **Renew** on the **bot-hosting.net** dashboard every **4 days** to keep your free server active.
5. **Updating to the newest version:** With **Pull automatically at every restart** enabled, just click **Restart** (or open the **GitHub** tab and click **Pull now**).

---

### Bot-Hosting.net Troubleshooting

| Console Message | Fix |
| --- | --- |
| `Missing or placeholder required environment variable(s)` | Open the **Environment** tab, add `TWELVE_DATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_CHAT_ID`, then click **Start**. |
| `TELEGRAM_BOT_TOKEN looks like a bot username or link` | Paste the HTTP API Token containing `:` from `@BotFather`, not `@yourbot`. |
| `TELEGRAM_CHAT_ID matches your Bot's own ID` | Don't use the digits before `:` in your token. Send `/start` to `@userinfobot` for your real ID. |
| `No such file or directory: 'main.py'` | Move files out of the extracted subfolder into `/` root, or verify **Entry file** is `main.py`. |
| Bot is Running, but no Telegram message | Open **your new bot** in Telegram and tap **START**. For channels, add your bot as an **Admin**. |

---

## Method 2 — Railway.app (Included `railway.json`)

1. Push/fork this repo on GitHub.
2. On [railway.app](https://railway.app/), click **New Project → Deploy from GitHub repo** and select `kultinz/kultinz-xauusd-signals`.
3. Under **Variables**, add `TWELVE_DATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_CHAT_ID`.
4. Railway detects `railway.json` automatically and starts `python main.py` as a 24/7 worker.

---

## Method 3 — Render.com (Included `render.yaml`)

1. On [render.com](https://render.com/), click **New → Blueprint** (or **Background Worker**) and connect `kultinz/kultinz-xauusd-signals`.
2. Fill in `TWELVE_DATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_CHAT_ID`.
3. Render builds dependencies from `requirements.txt` and runs `python main.py`.

---

## Method 4 — Docker or Any Linux VPS

### Docker

```bash
git clone https://github.com/kultinz/kultinz-xauusd-signals.git
cd kultinz-xauusd-signals
cp .env.example .env
# Edit .env with your keys

docker build -t xauusd-signal-bot .
docker run -d --name xauusd-signal-bot --restart unless-stopped \
  --env-file .env \
  -v "$(pwd)/data:/app/data" \
  xauusd-signal-bot
```

*(For the Web Setup Wizard inside Docker, add `-e ENABLE_WEB_PORTAL=true -e WEB_HOST=0.0.0.0 -p 8080:8080`.)*

### Linux VPS (`systemd`)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Edit .env, then run via systemd with ExecStart=/path/to/.venv/bin/python /path/to/main.py
```
