# kultinz-xauusd-signals

A lightweight Telegram alert bot for **XAU/USD (Gold)** signals powered by the **Twelve Data API**.

> **Disclaimer:** This is an alert-only project. It does **not** place trades, execute orders, or provide financial advice.

## Features

- **10-minute XAU/USD candles** built by fetching Twelve Data `5min` UTC bars and resampling into 10-minute UTC OHLC buckets (since Twelve Data has no native `10min` endpoint). Native intervals like `5min`, `15min`, `1h`, and `1day` are also supported.
- **EMA 9 / EMA 21 + RSI-14 + ATR-14 strategy** with reference Stop-Loss and Take-Profit levels in every actionable alert.
- **Smart alert deduplication** — sends push alerts only when a new BUY/SELL wave begins (no `HOLD` spam and no repeated alerts inside the same uninterrupted EMA wave).
- **Interactive Telegram commands** locked to your configured `TELEGRAM_CHAT_ID`.
- **Lightweight footprint** — uses only `requests`, `python-dotenv`, and the Python standard library, fitting comfortably on `bot-hosting.net`'s 256 MB RAM free tier.
- **Secret-safe error logging** — redacts API keys and Telegram bot tokens from exception messages.

## Signal Strategy

On each check (default: every `600` seconds / 10 minutes), the bot evaluates the latest closed/current candle:

- **BUY:** `EMA 9 > EMA 21`, `price > EMA 9`, and `50 <= RSI(14) < 70`
  - Reference Stop Loss: `price - 1.5 × ATR(14)`
  - Reference Take Profit: `price + 2.5 × ATR(14)`
- **SELL:** `EMA 9 < EMA 21`, `price < EMA 9`, and `30 < RSI(14) <= 50`
  - Reference Stop Loss: `price + 1.5 × ATR(14)`
  - Reference Take Profit: `price - 2.5 × ATR(14)`
- **HOLD:** Any other condition (e.g., overbought/oversold RSI, pullback across EMA 9, or flat EMAs).

When an alert fires for a direction (`BUY` or `SELL`), subsequent checks in the same EMA wave are suppressed until the EMAs cross/reset or flip direction.

## Telegram Commands

| Command | Description |
| --- | --- |
| `/signal` | Evaluate and reply with the latest signal and indicator snapshot (cached for 45s) |
| `/price` | Alias for `/signal` |
| `/status` | Show uptime, pair/timeframe, last check time, last signal, and alerts sent |
| `/help` | Show available commands and active strategy thresholds |

Commands from any chat ID other than `TELEGRAM_CHAT_ID` are ignored.

## Local Setup

1. Create a Telegram bot with [@BotFather](https://t.me/BotFather) and get your bot token.
2. Get your `TELEGRAM_CHAT_ID` (for example, message your bot and check `getUpdates`, or use a chat ID bot).
3. Create a free API key at [Twelve Data](https://twelvedata.com/).
4. Copy `.env.example` to `.env` and fill in your credentials:

```bash
cp .env.example .env
```

5. Create a virtual environment and install dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

6. Test with a single dry-run (prints to stdout, does not send Telegram messages):

```bash
python main.py --once --dry-run
```

7. Run the bot continuously:

```bash
python main.py
# or
python app/main.py
```

### CLI Flags

- `--once`: Run a single signal check and exit (sends a Telegram alert only if a new BUY/SELL signal triggers).
- `--dry-run`: Print the evaluated signal to stdout without requiring Telegram credentials or sending messages.
- `--env-file PATH`: Load environment variables from a custom `.env` file path.

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | *(required)* | Bot token from BotFather |
| `TELEGRAM_CHAT_ID` | *(required)* | Authorized chat/channel ID for alerts and commands |
| `TWELVE_DATA_API_KEY` | *(required)* | Twelve Data API key |
| `SYMBOL` | `XAU/USD` | Instrument symbol |
| `CANDLE_INTERVAL` | `10min` | `1min`, `5min`, `10min`, `15min`, `30min`, `45min`, `1h`, `2h`, `4h`, `8h`, `1day`, `1week`, `1month` |
| `CHECK_INTERVAL_SECONDS` | `600` | Seconds between scheduled signal checks (minimum `10`) |
| `CANDLE_OUTPUTSIZE` | `60` | Number of target-timeframe candles to evaluate |
| `EMA_FAST_PERIOD` | `9` | Fast EMA period |
| `EMA_SLOW_PERIOD` | `21` | Slow EMA period (must be greater than fast EMA) |
| `RSI_PERIOD` | `14` | Wilder RSI period |
| `RSI_BUY_MIN` | `50` | Minimum RSI required for BUY |
| `RSI_OVERBOUGHT` | `70` | Upper RSI cap for BUY |
| `RSI_OVERSOLD` | `30` | Lower RSI floor for SELL |
| `RSI_SELL_MAX` | `50` | Maximum RSI allowed for SELL |
| `ATR_PERIOD` | `14` | Wilder ATR period |
| `ATR_SL_MULTIPLIER` | `1.5` | ATR multiplier for reference Stop Loss |
| `ATR_TP_MULTIPLIER` | `2.5` | ATR multiplier for reference Take Profit |
| `SEND_STARTUP_MESSAGE` | `true` | Send an online message to Telegram when the bot starts |
| `ENABLE_TELEGRAM_COMMANDS` | `true` | Enable long-polling for `/signal`, `/price`, `/status`, `/help` |
| `LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) |

## Deploying on bot-hosting.net

1. Create a Python deployment on [bot-hosting.net](https://bot-hosting.net/).
2. Upload `main.py`, `requirements.txt`, and the `app/` folder (do **not** upload `.venv/` or `.env`).
3. Keep the startup file set to **`main.py`** (or set it to `app/main.py` — both work identically).
4. In the hosting panel's **Environment Variables** section, add:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `TWELVE_DATA_API_KEY`
   - Any optional overrides from the table above.
5. Start the deployment. The host automatically installs packages from `requirements.txt` and launches the bot.

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

[MIT](LICENSE)