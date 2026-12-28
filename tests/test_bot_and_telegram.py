"""Unit and integration tests for Telegram menus, multi-bot broadcast, and CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import requests

from app.bot import SignalBotRunner
from app.config import BotConfig
from app.main import main
from app.onboarding import BotConnectionStore, ConnectedBot
from app.telegram_bot import (
    BTN_ALERTS_TOGGLE,
    BTN_BOT_STATUS,
    BTN_HELP_GUIDE,
    BTN_LATEST_SIGNAL,
    BTN_WIN_RATE,
    TelegramClient,
    TelegramError,
)
from app.twelvedata import Candle


def _make_config() -> BotConfig:
    return BotConfig(
        twelve_data_api_key="td-key",
        telegram_bot_token="bot-token-secret",
        telegram_chat_id="123456",
        signal_cache_ttl_seconds=45,
    )


def _sample_buy_candles(count: int = 80) -> list[Candle]:
    start = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    pattern = [2.2, -1.3, 1.8, -1.1, 2.0, -1.2]
    price = 2600.0
    closes: list[float] = []
    for idx in range(count):
        if idx == 0:
            closes.append(price)
        else:
            price += pattern[idx % len(pattern)]
            closes.append(round(price, 2))
    closes[-1] = round(closes[-2] + 2.4, 2)

    candles: list[Candle] = []
    for idx, close in enumerate(closes):
        open_price = closes[idx - 1] if idx > 0 else close
        candles.append(
            Candle(
                timestamp=start + timedelta(minutes=10 * idx),
                open=open_price,
                high=max(open_price, close) + 1.2,
                low=min(open_price, close) - 1.2,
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

    def test_tappable_menu_buttons_and_cache_ttl(self) -> None:
        market = MagicMock()
        market.fetch_candles.return_value = _sample_buy_candles()
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        # Help button
        runner.handle_telegram_update(
            {"update_id": 1, "message": {"chat": {"id": 123456}, "text": BTN_HELP_GUIDE}}
        )
        self.assertIn("Latest Signal", telegram.send_message.call_args.args[0])

        # Status before check
        runner.handle_telegram_update(
            {"update_id": 2, "message": {"chat": {"id": 123456}, "text": BTN_BOT_STATUS}}
        )
        self.assertIn("No check completed yet", telegram.send_message.call_args.args[0])

        # Latest Signal button fetches candles once and includes Confluence, SL, TP1, TP2
        runner.handle_telegram_update(
            {"update_id": 3, "message": {"chat": {"id": 123456}, "text": BTN_LATEST_SIGNAL}}
        )
        self.assertEqual(market.fetch_candles.call_count, 1)
        signal_msg = telegram.send_message.call_args.args[0]
        self.assertIn("Current Signal: BUY", signal_msg)
        self.assertIn("Confluence Confidence", signal_msg)
        self.assertIn("Stop Loss (SL)", signal_msg)
        self.assertIn("Take Profit 1 (TP1", signal_msg)
        self.assertIn("Take Profit 2 (TP2", signal_msg)

        # Win Rate button reuses cached stats
        runner.handle_telegram_update(
            {"update_id": 4, "message": {"chat": {"id": 123456}, "text": BTN_WIN_RATE}}
        )
        self.assertEqual(market.fetch_candles.call_count, 1)
        self.assertIn("Strategy Win Rate", telegram.send_message.call_args.args[0])

        # Alerts ON/OFF toggles state twice
        runner.handle_telegram_update(
            {"update_id": 5, "message": {"chat": {"id": 123456}, "text": BTN_ALERTS_TOGGLE}}
        )
        self.assertIn("paused", telegram.send_message.call_args.args[0])
        runner.handle_telegram_update(
            {"update_id": 6, "message": {"chat": {"id": 123456}, "text": BTN_ALERTS_TOGGLE}}
        )
        self.assertIn("enabled", telegram.send_message.call_args.args[0])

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

    def test_multi_bot_broadcast_isolates_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            store.upsert_bot(ConnectedBot(bot_token="111111:AAA", chat_id="1001", label="Bot1"))
            store.upsert_bot(ConnectedBot(bot_token="222222:BBB", chat_id="1002", label="Bot2"))

            market = MagicMock()
            market.fetch_candles.return_value = _sample_buy_candles()
            config = BotConfig(
                twelve_data_api_key="td-key",
                connections_file=str(Path(tmpdir) / "bots.json"),
            )

            failing_client = MagicMock()
            failing_client.send_message.side_effect = TelegramError("bot blocked by user")
            ok_client = MagicMock()

            with patch("app.bot.TelegramClient", side_effect=[failing_client, ok_client]):
                runner = SignalBotRunner(config=config, market_client=market, connection_store=store)
                result, alerted = runner.run_scheduled_check()

            self.assertEqual(result.action, "BUY")
            self.assertTrue(alerted)
            self.assertEqual(runner.alerts_sent, 1)
            ok_client.send_message.assert_called_once()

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
        self.assertIn("Confluence Confidence", output)
        self.assertIn("Stop Loss (SL)", output)
        self.assertIn("Take Profit 1 (TP1", output)
        self.assertIn("Take Profit 2 (TP2", output)


if __name__ == "__main__":
    unittest.main()
