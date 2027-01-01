"""CLI entrypoint supporting `python app/main.py`, `python main.py`, `--setup`, and `--web`."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
import webbrowser

# Ensure `from app...` imports work when invoked directly as `python app/main.py`.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.bot import SignalBotRunner
from app.config import ConfigError, load_config
from app.formatter import format_signal_message, format_welcome_test_message
from app.news_filter import NewsCalendarClient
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
from app.state_store import SignalStateStore
from app.telegram_bot import MAIN_MENU_KEYBOARD, TelegramClient, TelegramError
from app.twelvedata import TwelveDataClient, TwelveDataError
from app.web import WebPortalServer, _write_env_key


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="XAU/USD Telegram signal alert bot powered by Twelve Data."
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single signal evaluation and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the evaluated signal to stdout without sending Telegram messages.",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Run the interactive mistake-proof terminal setup wizard.",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Start the visual Web Setup Wizard alongside the signal bot.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Override port for the Web Setup Wizard (default: 8080).",
    )
    parser.add_argument(
        "--open-browser",
        action="store_true",
        help="Open the Web Setup Wizard in the default browser once ready.",
    )
    parser.add_argument(
        "--env-file",
        default=None,
        help="Path to an optional .env file to load.",
    )
    return parser.parse_args(argv)


def _configure_logging(level_name: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        stream=sys.stdout,
        force=True,
    )


def run_cli_setup_wizard(env_file: str | None = None) -> int:
    """Interactive terminal setup wizard guiding zero-tech users step-by-step."""
    env_path = Path(env_file or ".env")
    print("\n=== XAU/USD Gold Signal Bot — Easy Step-by-Step Setup ===\n")

    # Step 1: Twelve Data API key
    print("STEP 1 of 3 — Market Data Key (Free from https://twelvedata.com/)")
    while True:
        td_key = input("Paste your Twelve Data API key: ").strip()
        if len(td_key) >= 2 and td_key[0] == td_key[-1] and td_key[0] in {'"', "'"}:
            td_key = td_key[1:-1].strip()
        try:
            price = verify_twelvedata_key(td_key)
            print(f"  ✓ Market data works! Live XAU/USD price: {price:.2f}\n")
            break
        except OnboardingValidationError as exc:
            print(f"  ✗ {exc}")
            if exc.hint:
                print(f"    Tip: {exc.hint}")

    # Step 2: Telegram Bot Token
    print("STEP 2 of 3 — Your Telegram Bot Token (from @BotFather)")
    print("  1. Open @BotFather in Telegram, send /newbot, and copy the HTTP API Token.")
    print("  2. RIGHT example: 123456789:ABCdefGHI_jklMNO-pqrSTUvwx")
    print("  3. WRONG example: @mygold_bot or https://t.me/mygold_bot")
    while True:
        raw_token = input("Paste your Bot Token: ").strip()
        try:
            bot_token = sanitize_and_validate_bot_token(raw_token)
            info = verify_bot_token(bot_token)
            handle = f"@{info['username']}" if info.get("username") else info.get("first_name", "your bot")
            print(f"  ✓ Verified! Connected to {handle}\n")
            break
        except OnboardingValidationError as exc:
            print(f"  ✗ {exc}")
            if exc.hint:
                print(f"    Tip: {exc.hint}")

    # Step 3: Telegram Chat ID
    print("STEP 3 of 3 — Your Telegram Chat ID")
    print(f"  First open {handle} in Telegram and tap START (or send 'hi').")
    config_preview = load_config(
        env_file=str(env_path) if env_path.is_file() else None,
        require_telegram=False,
        require_twelvedata=False,
    )
    while True:
        raw_chat = input("Press ENTER to auto-detect your Chat ID (or type it manually): ").strip()
        try:
            if not raw_chat:
                detected = auto_detect_chat_id(bot_token)
                chat_id = detected["chat_id"]
                print(f"  ✓ Auto-detected Chat ID: {chat_id} ({detected['chat_title']})")
            else:
                chat_id = sanitize_and_validate_chat_id(raw_chat, bot_token=bot_token)
            client = TelegramClient(bot_token=bot_token, default_chat_id=chat_id)
            client.send_message(
                format_welcome_test_message(config_preview, bot_username=info.get("username", "")),
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            print("  ✓ Welcome message with menu buttons sent to your Telegram!\n")
            break
        except OnboardingValidationError as exc:
            print(f"  ✗ {exc}")
            if exc.hint:
                print(f"    Tip: {exc.hint}")
        except TelegramError as exc:
            print(f"  ✗ Could not send test message: {exc}")
            print(f"    Tip: Open {handle} in Telegram, tap START, and try again.")

    _write_env_key(env_path, "TWELVE_DATA_API_KEY", td_key)
    _write_env_key(env_path, "TELEGRAM_BOT_TOKEN", bot_token)
    _write_env_key(env_path, "TELEGRAM_CHAT_ID", chat_id)

    store = BotConnectionStore(config_preview.connections_file)
    store.upsert_bot(
        ConnectedBot(
            bot_token=bot_token,
            chat_id=chat_id,
            bot_username=info.get("username", ""),
            label=f"@{info.get('username')}" if info.get("username") else f"Chat {chat_id}",
            alerts_enabled=True,
        )
    )
    print(f"All done! Saved to {env_path} and {config_preview.connections_file}.")
    print("Run `python main.py` (or double-click the launcher) to start receiving signals.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, initialize clients, and execute the bot or setup wizard."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(line_buffering=True)
            except Exception:
                pass

    args = _parse_args(argv)
    if args.setup:
        return run_cli_setup_wizard(env_file=args.env_file)

    web_mode = args.web
    try:
        config = load_config(
            env_file=args.env_file,
            require_telegram=not (args.dry_run or web_mode),
            require_twelvedata=not web_mode,
        )
    except ConfigError as exc:
        if not args.once and not args.dry_run and not web_mode:
            print(f"Configuration error: {exc}", file=sys.stderr)
            print("Easy fix:", file=sys.stderr)
            print(
                "  • Hosting on bot-hosting.net? Open the 'Environment' tab, click 'Add variable' "
                "for TWELVE_DATA_API_KEY, TELEGRAM_BOT_TOKEN, and TELEGRAM_CHAT_ID, then click Start.",
                file=sys.stderr,
            )
            print("  • Running locally? Run `python main.py --web` for the visual setup wizard", file=sys.stderr)
            print("  • Or run `python main.py --setup` for the guided terminal wizard", file=sys.stderr)
            print("  • Or double-click Start_Bot_Windows.bat / Start_Bot_Mac_Linux.command", file=sys.stderr)
            return 1
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    _configure_logging(config.log_level)

    market_client = (
        TwelveDataClient(api_key=config.twelve_data_api_key)
        if config.twelve_data_api_key
        else None
    )
    store = BotConnectionStore(config.connections_file)

    if args.once or args.dry_run:
        telegram_client = (
            None
            if args.dry_run or not config.telegram_bot_token
            else TelegramClient(
                bot_token=config.telegram_bot_token,
                default_chat_id=config.telegram_chat_id,
            )
        )
        state_store = None if args.dry_run else SignalStateStore(config.signal_state_file)
        news_client = (
            NewsCalendarClient()
            if (not args.dry_run and config.enable_news_filter and config.enable_live_news_feed)
            else None
        )
        runner = SignalBotRunner(
            config=config,
            market_client=market_client,
            telegram_client=telegram_client,
            connection_store=None if args.dry_run else store,
            state_store=state_store,
            news_client=news_client,
        )
        market_status = runner.current_market_status()
        try:
            result, alerted = runner.run_scheduled_check(dry_run=args.dry_run)
        except (TwelveDataError, TelegramError, ValueError) as exc:
            logging.getLogger(__name__).error("Signal check failed: %s", exc)
            return 1
        if result is None:
            reopen_str = (
                market_status.next_open_utc.strftime("%Y-%m-%d %H:%M UTC")
                if market_status.next_open_utc is not None
                else "unknown"
            )
            print(
                f"Market closed ({market_status.reason}) — reopens {reopen_str}.\n"
                "Telegram alert: skipped (market closed)"
            )
            return 0
        print(
            format_signal_message(
                result,
                config,
                heading_prefix="Signal Check",
                market_status=market_status,
            )
        )
        if not args.dry_run:
            status = "sent" if alerted else "not sent (HOLD, filtered, stale feed, or duplicate wave)"
            print(f"Telegram alert: {status}")
        return 0

    state_store = SignalStateStore(config.signal_state_file)
    news_client = (
        NewsCalendarClient()
        if (config.enable_news_filter and config.enable_live_news_feed)
        else None
    )
    runner = SignalBotRunner(
        config=config,
        market_client=market_client,
        connection_store=store,
        state_store=state_store,
        news_client=news_client,
    )

    portal: WebPortalServer | None = None
    if web_mode or config.enable_web_portal:
        port = args.port if args.port is not None else config.web_port
        portal = WebPortalServer(
            runner=runner,
            store=store,
            host=config.web_host,
            port=port,
            env_path=args.env_file or ".env",
        )
        portal.start()
        browser_host = (
            "127.0.0.1" if config.web_host in {"0.0.0.0", "::"} else config.web_host
        )
        portal_url = f"http://{browser_host}:{portal.bound_port}"
        print(f"\nOpen the easy setup page in your browser: {portal_url}\n")
        if args.open_browser:
            try:
                webbrowser.open(portal_url)
            except Exception:
                pass

    try:
        runner.run_forever()
    finally:
        if portal is not None:
            portal.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
