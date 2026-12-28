"""CLI entrypoint supporting both `python app/main.py` and `python main.py`."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

# Ensure `from app...` imports work when invoked directly as `python app/main.py`.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.bot import SignalBotRunner
from app.config import ConfigError, load_config
from app.formatter import format_signal_message
from app.telegram_bot import TelegramClient, TelegramError
from app.twelvedata import TwelveDataClient, TwelveDataError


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


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments, initialize clients, and execute the bot."""
    args = _parse_args(argv)
    try:
        config = load_config(
            env_file=args.env_file,
            require_telegram=not args.dry_run,
        )
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    _configure_logging(config.log_level)

    market_client = TwelveDataClient(api_key=config.twelve_data_api_key)
    telegram_client = (
        None
        if args.dry_run
        else TelegramClient(
            bot_token=config.telegram_bot_token,
            default_chat_id=config.telegram_chat_id,
        )
    )
    runner = SignalBotRunner(
        config=config,
        market_client=market_client,
        telegram_client=telegram_client,
    )

    if args.once or args.dry_run:
        try:
            result, alerted = runner.run_scheduled_check(dry_run=args.dry_run)
        except (TwelveDataError, TelegramError, ValueError) as exc:
            logging.getLogger(__name__).error("Signal check failed: %s", exc)
            return 1
        print(format_signal_message(result, config, heading_prefix="Signal Check"))
        if not args.dry_run:
            status = "sent" if alerted else "not sent (HOLD or duplicate wave)"
            print(f"Telegram alert: {status}")
        return 0

    runner.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
