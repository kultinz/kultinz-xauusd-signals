"""Unit and integration tests for Telegram client, bot runner, and CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import os
import unittest
from unittest.mock import MagicMock, patch

import requests

from app.bot import SignalBotRunner
from app.config import BotConfig
from app.main import main
from app.telegram_bot import TelegramClient, TelegramError
from app.twelvedata import Candle


def _make_config() -> BotConfig:
    return BotConfig(
        twelve_data_api_key="td-key",
        telegram_bot_token="bot-token-secret",
        telegram_chat_id="123456",
        signal_cache_ttl_seconds=45,
    )


def _sample_buy_candles() -> list[Candle]:
    closes = [
        2600.0, 2602.0, 2599.0, 2601.0, 2603.0, 2600.0, 2602.0, 2604.0, 2601.0, 2603.0,
        2605.0, 2602.0, 2604.0, 2606.0, 2603.0, 2605.0, 2607.0, 2604.0, 2606.0, 2608.0,
        2605.0, 2607.0, 2609.0, 2606.0, 2608.0, 2610.0, 2607.0, 2609.0, 2611.0, 2608.0,
        2610.0, 2612.0, 2613.0, 2611.0, 2614.0,
    ]
    start = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    candles: list[Candle] = []
    for idx, close in enumerate(closes):
        open_price = closes[idx - 1] if idx > 0 else close
        candles.append(
            Candle(
                timestamp=start + timedelta(minutes=10 * idx),
                open=open_price,
                high=max(open_price, close) + 2.0,
                low=min(open_price, close) - 2.0,
                close=close,
            )
        )
    return candles


class TelegramAndBotTests(unittest.TestCase):
    def test_telegram_client_redacts_token_on_error(self) -> None:
        token = "999999:SUPER_SECRET_BOT_TOKEN"
        session = MagicMock()
        session.post.side_effect = requests.ConnectionError(
            f"Failed calling https://api.telegram.org/bot{token}/sendMessage"
        )
        client = TelegramClient(bot_token=token, default_chat_id="123456", session=session)
        with self.assertRaises(TelegramError) as ctx:
            client.send_message("hello")
        self.assertNotIn(token, str(ctx.exception))
        self.assertIn("***REDACTED***", str(ctx.exception))

    def test_drain_pending_updates_returns_next_offset(self) -> None:
        session = MagicMock()
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {"ok": True, "result": [{"update_id": 41}]}
        session.post.return_value = response

        client = TelegramClient(bot_token="tok", default_chat_id="123456", session=session)
        next_offset = client.drain_pending_updates()
        self.assertEqual(next_offset, 42)
        payload = session.post.call_args.kwargs["json"]
        self.assertEqual(payload["offset"], -1)
        self.assertEqual(payload["timeout"], 0)

    def test_ignores_unauthorized_chat_id(self) -> None:
        market = MagicMock()
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        runner.handle_telegram_update(
            {"update_id": 1, "message": {"chat": {"id": 999999}, "text": "/signal"}}
        )
        telegram.send_message.assert_not_called()
        market.fetch_candles.assert_not_called()

    def test_command_routing_and_signal_cache_ttl(self) -> None:
        market = MagicMock()
        market.fetch_candles.return_value = _sample_buy_candles()
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        # /help
        runner.handle_telegram_update(
            {"update_id": 1, "message": {"chat": {"id": 123456}, "text": "/help"}}
        )
        self.assertIn("/signal", telegram.send_message.call_args.args[0])

        # /status before any check
        runner.handle_telegram_update(
            {"update_id": 2, "message": {"chat": {"id": 123456}, "text": "/status"}}
        )
        self.assertIn("No check completed yet", telegram.send_message.call_args.args[0])

        # /signal@MyGoldBot fetches candles once
        runner.handle_telegram_update(
            {"update_id": 3, "message": {"chat": {"id": 123456}, "text": "/signal@MyGoldBot"}}
        )
        self.assertEqual(market.fetch_candles.call_count, 1)
        signal_msg = telegram.send_message.call_args.args[0]
        self.assertIn("Current Signal: BUY", signal_msg)
        self.assertIn("Ref Stop Loss", signal_msg)

        # Immediate /price reuses cached signal inside TTL window
        runner.handle_telegram_update(
            {"update_id": 4, "message": {"chat": {"id": 123456}, "text": "/price"}}
        )
        self.assertEqual(market.fetch_candles.call_count, 1)

        # /status after check reflects latest signal
        runner.handle_telegram_update(
            {"update_id": 5, "message": {"chat": {"id": 123456}, "text": "/status"}}
        )
        self.assertIn("BUY", telegram.send_message.call_args.args[0])

    def test_scheduled_check_pushes_only_once_per_wave(self) -> None:
        market = MagicMock()
        market.fetch_candles.return_value = _sample_buy_candles()
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        result1, alerted1 = runner.run_scheduled_check()
        result2, alerted2 = runner.run_scheduled_check()

        self.assertEqual(result1.action, "BUY")
        self.assertTrue(alerted1)
        self.assertEqual(result2.action, "BUY")
        self.assertFalse(alerted2)
        self.assertEqual(runner.alerts_sent, 1)
        self.assertEqual(telegram.send_message.call_count, 1)

    def test_cli_once_dry_run(self) -> None:
        fake_client = MagicMock()
        fake_client.fetch_candles.return_value = _sample_buy_candles()
        stdout = io.StringIO()

        with (
            patch.dict(os.environ, {"TWELVE_DATA_API_KEY": "td-key"}, clear=True),
            patch("app.main.TwelveDataClient", return_value=fake_client),
            patch("sys.stdout", stdout),
        ):
            exit_code = main(["--once", "--dry-run"])

        self.assertEqual(exit_code, 0)
        output = stdout.getvalue()
        self.assertIn("Signal Check: BUY", output)
        self.assertIn("XAU/USD (10min)", output)
        self.assertIn("Ref Take Profit", output)


if __name__ == "__main__":
    unittest.main()
