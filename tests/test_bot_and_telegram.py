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
    BTN_BROADCAST,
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
        open_now = datetime(2026, 12, 28, 13, 15, tzinfo=timezone.utc)

        result1, alerted1 = runner.run_scheduled_check(now=open_now)
        result2, alerted2 = runner.run_scheduled_check(now=open_now)

        self.assertIsNotNone(result1)
        self.assertIsNotNone(result2)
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
                result, alerted = runner.run_scheduled_check(
                    now=datetime(2026, 12, 28, 13, 15, tzinfo=timezone.utc)
                )

            self.assertIsNotNone(result)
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

    def test_multiple_env_chat_ids_all_receive_alerts(self) -> None:
        market = MagicMock()
        market.fetch_candles.return_value = _sample_buy_candles()
        telegram = MagicMock()
        config = BotConfig(
            twelve_data_api_key="td-key",
            telegram_bot_token="123456:tok",
            telegram_chat_id="1001,2002,-1003003",
        )
        with patch("app.bot.TelegramClient", return_value=telegram):
            runner = SignalBotRunner(config=config, market_client=market, telegram_client=telegram)
            result, alerted = runner.run_scheduled_check(
                now=datetime(2026, 12, 28, 13, 15, tzinfo=timezone.utc)
            )

        self.assertIsNotNone(result)
        self.assertEqual(result.action, "BUY")
        self.assertTrue(alerted)
        self.assertEqual(runner.alerts_sent, 3)
        sent_ids = [call.kwargs["chat_id"] for call in telegram.send_message.call_args_list]
        self.assertEqual(sent_ids, ["1001", "2002", "-1003003"])

    def test_private_access_request_approval_and_revoke_flow(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            market = MagicMock()
            market.fetch_candles.return_value = _sample_buy_candles()
            config = BotConfig(
                twelve_data_api_key="td-key",
                telegram_bot_token="123456:tok",
                telegram_chat_id="1001",
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            fake_tg = MagicMock()
            with patch("app.bot.TelegramClient", return_value=fake_tg):
                runner = SignalBotRunner(config=config, market_client=market, connection_store=store)

                # 1. Unapproved private user taps /start -> sees private screen + req_access button, no candles fetched.
                runner.dispatch_bot_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 5555, "type": "private"}, "text": "/start"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                market.fetch_candles.assert_not_called()
                sent_text = fake_tg.send_message.call_args.args[0]
                sent_markup = fake_tg.send_message.call_args.kwargs["reply_markup"]
                self.assertIn("Private XAU/USD Signal Bot", sent_text)
                self.assertIn("5555", sent_text)
                self.assertEqual(sent_markup["inline_keyboard"][0][0]["callback_data"], "req_access")

                # 2. Unapproved user taps Request Access -> notifies Admin (1001) with Approve/Decline buttons.
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 2,
                        "callback_query": {
                            "id": "cb1",
                            "data": "req_access",
                            "from": {"id": 5555, "first_name": "Sam", "username": "samgold"},
                            "message": {"chat": {"id": 5555}, "message_id": 10},
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertEqual(fake_tg.send_message.call_args.kwargs["chat_id"], "1001")
                admin_markup = fake_tg.send_message.call_args.kwargs["reply_markup"]
                self.assertEqual(admin_markup["inline_keyboard"][0][0]["callback_data"], "approve:5555")
                self.assertEqual(admin_markup["inline_keyboard"][0][1]["callback_data"], "decline:5555")

                # 3. Repeat Request Access tap inside cooldown does not re-spam admin.
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 3,
                        "callback_query": {
                            "id": "cb2",
                            "data": "req_access",
                            "from": {"id": 5555, "first_name": "Sam"},
                            "message": {"chat": {"id": 5555}, "message_id": 10},
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                fake_tg.send_message.assert_not_called()

                # 4. Non-admin cannot tap approve:5555.
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 4,
                        "callback_query": {
                            "id": "cb3",
                            "data": "approve:5555",
                            "from": {"id": 5555},
                            "message": {"chat": {"id": 5555}, "message_id": 11},
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertEqual(runner.active_bot_count(), 1)
                self.assertIn("Admin only", fake_tg.answer_callback_query.call_args.kwargs["text"])

                # 5. Admin approves 5555 -> persisted in store, welcome sent, user can tap Latest Signal.
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 5,
                        "callback_query": {
                            "id": "cb4",
                            "data": "approve:5555",
                            "from": {"id": 1001},
                            "message": {"chat": {"id": 1001}, "message_id": 12},
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertEqual(runner.active_bot_count(), 2)
                self.assertTrue(any(b.chat_id == "5555" for b in store.list_bots()))

                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 6,
                        "message": {"chat": {"id": 5555, "type": "private"}, "text": BTN_LATEST_SIGNAL},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertIn("Current Signal: BUY", fake_tg.send_message.call_args.args[0])

                # 6. Admin self-revoke is blocked; revoking 5555 removes them from active + store.
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 7,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": "/revoke 1001"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertIn("cannot remove your own admin", fake_tg.send_message.call_args.args[0])
                self.assertEqual(runner.active_bot_count(), 2)

                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 8,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": "/revoke 5555"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertEqual(runner.active_bot_count(), 1)
                self.assertFalse(any(b.chat_id == "5555" for b in store.list_bots()))

    def test_admin_allow_users_and_non_admin_restriction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            config = BotConfig(
                twelve_data_api_key="td-key",
                telegram_bot_token="123456:tok",
                telegram_chat_id="1001",
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            fake_tg = MagicMock()
            with patch("app.bot.TelegramClient", return_value=fake_tg):
                runner = SignalBotRunner(config=config, market_client=MagicMock(), connection_store=store)
                # Admin adds 7777 via /allow
                runner.dispatch_bot_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": "/allow 7777 Alex"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertEqual(runner.active_bot_count(), 2)

                # Non-admin (7777) cannot use /users or /allow
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 2,
                        "message": {"chat": {"id": 7777, "type": "private"}, "text": "/users"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertIn("Only the bot admin", fake_tg.send_message.call_args.args[0])

                # Admin runs /users -> sees both 1001 and 7777 + inline Remove button for 7777
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 3,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": "/users"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                text = fake_tg.send_message.call_args.args[0]
                markup = fake_tg.send_message.call_args.kwargs["reply_markup"]
                self.assertIn("1001", text)
                self.assertIn("7777", text)
                self.assertEqual(markup["inline_keyboard"][0][0]["callback_data"], "revoke:7777")

    def test_admin_broadcast_button_flow_and_html_escaping(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            # Add a second user with signal alerts paused — admin broadcast must still reach them.
            store.upsert_bot(
                ConnectedBot(
                    bot_token="123456:tok",
                    chat_id="2002",
                    label="User2",
                    alerts_enabled=True,
                )
            )
            store.upsert_bot(
                ConnectedBot(
                    bot_token="123456:tok",
                    chat_id="3003",
                    label="User3",
                    alerts_enabled=False,
                )
            )
            config = BotConfig(
                twelve_data_api_key="td-key",
                telegram_bot_token="123456:tok",
                telegram_chat_id="1001",
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            fake_tg = MagicMock()
            with patch("app.bot.TelegramClient", return_value=fake_tg):
                runner = SignalBotRunner(config=config, market_client=MagicMock(), connection_store=store)
                # Step 1: Admin taps Send to All button -> sees prompt + Cancel button
                runner.dispatch_bot_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": BTN_BROADCAST},
                    },
                    runner._token_sessions("123456:tok"),
                )
                prompt_text = fake_tg.send_message.call_args.args[0]
                prompt_markup = fake_tg.send_message.call_args.kwargs["reply_markup"]
                self.assertIn("2</b> approved user(s)", prompt_text)
                self.assertEqual(
                    prompt_markup["inline_keyboard"][0][0]["callback_data"],
                    "cancel_broadcast",
                )

                # Step 2: Admin sends plain multi-line text containing <, >, &
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 2,
                        "message": {
                            "chat": {"id": 1001, "type": "private"},
                            "text": "Gold news at 14:30 UTC!\nWatch <2650 & >2600.",
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                delivered_calls = [
                    call
                    for call in fake_tg.send_message.call_args_list
                    if call.kwargs["chat_id"] in {"2002", "3003"}
                ]
                self.assertEqual(
                    {call.kwargs["chat_id"] for call in delivered_calls},
                    {"2002", "3003"},
                )
                for call in delivered_calls:
                    body = call.args[0]
                    self.assertIn("Gold news at 14:30 UTC!\nWatch &lt;2650 &amp; &gt;2600.", body)
                    self.assertNotIn("<2650", body)

                # Receipt sent to Admin (not the announcement itself)
                admin_calls = [
                    call
                    for call in fake_tg.send_message.call_args_list
                    if call.kwargs["chat_id"] == "1001"
                ]
                self.assertEqual(len(admin_calls), 1)
                self.assertIn("Broadcast Sent!", admin_calls[0].args[0])
                self.assertIn("<b>2</b> user(s)", admin_calls[0].args[0])

    def test_admin_broadcast_cancel_and_menu_interrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            store.upsert_bot(ConnectedBot(bot_token="123456:tok", chat_id="2002", label="User2"))
            config = BotConfig(
                twelve_data_api_key="td-key",
                telegram_bot_token="123456:tok",
                telegram_chat_id="1001",
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            fake_tg = MagicMock()
            with patch("app.bot.TelegramClient", return_value=fake_tg):
                runner = SignalBotRunner(config=config, market_client=MagicMock(), connection_store=store)

                # Cancel via inline button
                runner.dispatch_bot_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": BTN_BROADCAST},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertIn(("123456:tok", "1001"), runner._pending_broadcasts)
                runner.dispatch_bot_update(
                    {
                        "update_id": 2,
                        "callback_query": {
                            "id": "cb_cancel",
                            "data": "cancel_broadcast",
                            "from": {"id": 1001},
                            "message": {"chat": {"id": 1001}, "message_id": 20},
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertNotIn(("123456:tok", "1001"), runner._pending_broadcasts)
                self.assertIn("cancelled", fake_tg.edit_message_text.call_args.kwargs["text"])

                # Auto-cancel when Admin taps another menu button instead of typing text
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 3,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": BTN_BROADCAST},
                    },
                    runner._token_sessions("123456:tok"),
                )
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 4,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": BTN_BOT_STATUS},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertNotIn(("123456:tok", "1001"), runner._pending_broadcasts)
                self.assertEqual(fake_tg.send_message.call_count, 1)
                self.assertEqual(fake_tg.send_message.call_args.kwargs["chat_id"], "1001")
                self.assertIn("Signal Bot Status", fake_tg.send_message.call_args.args[0])

    def test_broadcast_command_dm_non_admin_and_zero_recipients(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = BotConnectionStore(str(Path(tmpdir) / "bots.json"))
            config = BotConfig(
                twelve_data_api_key="td-key",
                telegram_bot_token="123456:tok",
                telegram_chat_id="1001",
                connections_file=str(Path(tmpdir) / "bots.json"),
            )
            fake_tg = MagicMock()
            with patch("app.bot.TelegramClient", return_value=fake_tg):
                runner = SignalBotRunner(config=config, market_client=MagicMock(), connection_store=store)

                # Zero recipients friendly notice
                runner.dispatch_bot_update(
                    {
                        "update_id": 1,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": "/broadcast Hello"},
                    },
                    runner._token_sessions("123456:tok"),
                )
                self.assertIn("No other approved users", fake_tg.send_message.call_args.args[0])

                # Add User 2002
                runner.dispatch_bot_update(
                    {
                        "update_id": 2,
                        "message": {"chat": {"id": 1001, "type": "private"}, "text": "/allow 2002 Bob"},
                    },
                    runner._token_sessions("123456:tok"),
                )

                # One-line /broadcast preserving newlines
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 3,
                        "message": {
                            "chat": {"id": 1001, "type": "private"},
                            "text": "/broadcast Line 1\nLine 2",
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                bob_call = next(
                    c for c in fake_tg.send_message.call_args_list if c.kwargs["chat_id"] == "2002"
                )
                self.assertIn("Line 1\nLine 2", bob_call.args[0])

                # /dm sends directly to 2002 and confirms to Admin
                fake_tg.reset_mock()
                runner.dispatch_bot_update(
                    {
                        "update_id": 4,
                        "message": {
                            "chat": {"id": 1001, "type": "private"},
                            "text": "/dm 2002 Private note\nfor Bob",
                        },
                    },
                    runner._token_sessions("123456:tok"),
                )
                bob_dm = next(
                    c for c in fake_tg.send_message.call_args_list if c.kwargs["chat_id"] == "2002"
                )
                admin_ack = next(
                    c for c in fake_tg.send_message.call_args_list if c.kwargs["chat_id"] == "1001"
                )
                self.assertIn("Private note\nfor Bob", bob_dm.args[0])
                self.assertIn("Message sent", admin_ack.args[0])

                # Non-admin rejected from /broadcast and /dm
                for cmd_text in ("/broadcast sneaky", "/dm 1001 hi"):
                    fake_tg.reset_mock()
                    runner.dispatch_bot_update(
                        {
                            "update_id": 5,
                            "message": {"chat": {"id": 2002, "type": "private"}, "text": cmd_text},
                        },
                        runner._token_sessions("123456:tok"),
                    )
                    self.assertIn("Only the bot admin", fake_tg.send_message.call_args.args[0])

    def test_scheduled_check_skips_api_and_alerts_when_market_closed(self) -> None:
        market = MagicMock()
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        closed_times = [
            datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc),  # Saturday
            datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc),  # New Year's Day
            datetime(2026, 12, 15, 22, 30, tzinfo=timezone.utc),  # Daily rollover break
        ]
        for closed_now in closed_times:
            result, alerted = runner.run_scheduled_check(now=closed_now)
            self.assertIsNone(result)
            self.assertFalse(alerted)

        market.fetch_candles.assert_not_called()
        telegram.send_message.assert_not_called()
        self.assertEqual(runner.alerts_sent, 0)

    def test_stale_candle_suppresses_alert_without_burning_wave(self) -> None:
        market = MagicMock()
        market.fetch_candles.return_value = _sample_buy_candles()  # Last candle: 2026-12-28 13:10 UTC
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        # Open Monday 14:30 UTC -> latest candle is 80 minutes old (> 45m threshold)
        stale_now = datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc)
        res_stale, alerted_stale = runner.run_scheduled_check(now=stale_now)
        self.assertIsNotNone(res_stale)
        self.assertEqual(res_stale.action, "BUY")
        self.assertFalse(alerted_stale)
        telegram.send_message.assert_not_called()
        self.assertIsNone(runner.tracker.last_alert_direction)

        # Once fresh timestamp arrives (13:15 UTC), the wave alerts properly
        fresh_now = datetime(2026, 12, 28, 13, 15, tzinfo=timezone.utc)
        res_fresh, alerted_fresh = runner.run_scheduled_check(now=fresh_now)
        self.assertIsNotNone(res_fresh)
        self.assertTrue(alerted_fresh)
        telegram.send_message.assert_called_once()

    def test_status_and_signal_show_market_closed_banner(self) -> None:
        from app.market_hours import MarketStatus

        closed_status = MarketStatus(
            is_open=False,
            reason="New Year's Day Holiday",
            next_open_utc=datetime(2027, 1, 3, 23, 0, tzinfo=timezone.utc),
        )
        market = MagicMock()
        market.fetch_candles.return_value = _sample_buy_candles()
        telegram = MagicMock()
        runner = SignalBotRunner(_make_config(), market, telegram)

        with patch.object(runner, "current_market_status", return_value=closed_status):
            runner.handle_telegram_update(
                {"update_id": 1, "message": {"chat": {"id": 123456}, "text": BTN_BOT_STATUS}}
            )
            status_msg = telegram.send_message.call_args.args[0]
            self.assertIn("CLOSED", status_msg)
            self.assertIn("New Year&#x27;s Day Holiday", status_msg)
            self.assertIn("2027-01-03 23:00 UTC", status_msg)
            self.assertIn("Paused until market opens", status_msg)

            runner.handle_telegram_update(
                {"update_id": 2, "message": {"chat": {"id": 123456}, "text": BTN_LATEST_SIGNAL}}
            )
            signal_msg = telegram.send_message.call_args.args[0]
            self.assertIn("Market Closed:", signal_msg)
            self.assertIn("2027-01-03 23:00 UTC", signal_msg)

    def test_cli_once_skips_when_market_closed(self) -> None:
        from app.market_hours import MarketStatus

        closed_status = MarketStatus(
            is_open=False,
            reason="Weekend Close",
            next_open_utc=datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc),
        )
        fake_market = MagicMock()
        stdout = io.StringIO()
        env = {
            "TWELVE_DATA_API_KEY": "td-key",
            "TELEGRAM_BOT_TOKEN": "123456:tok",
            "TELEGRAM_CHAT_ID": "987654",
        }
        with (
            patch.dict(os.environ, env, clear=True),
            patch("app.main.TwelveDataClient", return_value=fake_market),
            patch("app.main.TelegramClient", return_value=MagicMock()),
            patch("app.bot.get_market_status", return_value=closed_status),
            patch("sys.stdout", stdout),
        ):
            exit_code = main(["--once"])

        self.assertEqual(exit_code, 0)
        fake_market.fetch_candles.assert_not_called()
        out = stdout.getvalue()
        self.assertIn("Market closed (Weekend Close)", out)
        self.assertIn("2026-12-20 23:00 UTC", out)
        self.assertIn("skipped (market closed)", out)


if __name__ == "__main__":
    unittest.main()
