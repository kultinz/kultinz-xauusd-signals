# Zero-Tech Step-by-Step Setup Guide

This guide walks you through connecting **your own personal Telegram bot** using your **Bot Token** and **Chat ID** — no coding experience needed.

---

## Option A — Easiest (Visual Web Setup Wizard)

1. **Double-click** `Start_Bot_Windows.bat` (Windows) or `Start_Bot_Mac_Linux.command` (Mac/Linux).
   - Or run: `python main.py --web`
2. Your browser opens automatically to `http://127.0.0.1:8080`.
3. Follow the 3 numbered cards on screen — the page checks your entries live and tells you immediately if anything is wrong.

---

## Option B — Guided Terminal Setup

Run:

```bash
python main.py --setup
```

The bot asks one question at a time, validates each answer, auto-detects your Chat ID, and sends a real test message to your phone.

---

## Detailed Breakdown (Avoid Every Common Mistake)

### Step 1: Get Your Own Telegram Bot Token

1. Open **Telegram** on your phone or computer.
2. Search for **`@BotFather`** (pick the official account with the **blue checkmark**).
3. Tap **Start**.
4. Send the message: `/newbot`
5. BotFather asks for a **name** (example: `My Gold Signals`). Send it.
6. BotFather asks for a **username** ending in `bot` (example: `alex_gold_signals_bot`). Send it.
7. BotFather replies with a long code labeled **HTTP API**. Copy that entire code.

| ✅ RIGHT | ❌ WRONG |
| --- | --- |
| `123456789:ABCdefGHI_jklMNO-pqrSTUvwxYZ` | `@alex_gold_signals_bot` (that's the username, not the token) |
| One single line, contains a `:` colon | `https://t.me/alex_gold_signals_bot` (that's a link, not the token) |

> **Tip:** Never share your Bot Token publicly.

---

### Step 2: Press START Inside Your New Bot

1. In BotFather's reply, tap the link to your new bot (for example `t.me/alex_gold_signals_bot`).
2. Tap **START** (or type `hi` and send it).
   - **Why?** Telegram blocks bots from messaging anyone who has not tapped **START** first!

---

### Step 3: Get Your Own Numeric Chat ID

- **Easiest method (recommended):** In the Web Setup Wizard (or `--setup`), click **Auto-Detect My Chat ID** after tapping **START** in Step 2. It grabs your exact number automatically.
- **Manual method (if hosting on bot-hosting.net):**
  1. Search for **`@userinfobot`** in Telegram and tap **Start**.
  2. Copy the number shown next to **`Id:`**.
  - For a **Telegram channel** instead of a private chat: add your new bot as an **Admin** of the channel, post any message in the channel, and use the channel's numeric ID (it starts with **`-100`**).

| ✅ RIGHT | ❌ WRONG |
| --- | --- |
| `987654321` (personal chat ID) | `@alex_trader` (never use an @username) |
| `-1001234567890` (group/channel ID) | `123456789` if that matches the first numbers before `:` in your Bot Token (**that's your bot's own ID, not yours!**) |

---

### Step 4: Verify With a Live Test Message

1. Click **Send Test Alert & Connect My Bot** in the Web Setup Wizard (or finish Step 3 in `--setup`).
2. Check Telegram — you should receive **"Connected Successfully!"** with **5 tappable buttons** at the bottom of your screen:
   - **📊 Latest Signal** — current XAU/USD price, Confluence %, **SL**, **TP1**, and **TP2**
   - **📈 Win Rate** — live walk-forward historical accuracy stats
   - **🔔 Alerts ON/OFF** — pause or resume automatic push alerts
   - **⚙️ Bot Status** — uptime, last check, and alert status
   - **❓ Help & Guide** — strategy overview and quick tips

---

## Common Mistakes Checklist

| Problem | Fix |
| --- | --- |
| "You entered a bot username or link instead of the API Token" | Copy the long code containing `:` from **@BotFather**, not `@yourbot`. |
| "No message found in @yourbot yet!" | Open **your own bot** (not @BotFather!) and tap **START**, then click Auto-Detect again. |
| "That number is your Bot's own ID" | Don't copy the first part of the Bot Token. Use Auto-Detect or `@userinfobot`. |
| "A Chat ID must be numbers only" | Remove `@` or letters; use digits only (with `-100` for channels). |
| Channel isn't receiving alerts | Make sure your bot is added to the channel as an **Administrator** with permission to post messages. |
| Twelve Data API error | Check that you signed up at [twelvedata.com](https://twelvedata.com/) and copied the full API key (free Basic plan includes 800 calls/day). |
