"""Unit and integration tests for the performance recap and lot size calculator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import MagicMock

from app.bot import SignalBotRunner
from app.config import BotConfig
from app.lot_calculator import (
    LotCalculatorError,
    build_lot_calculator_keyboard,
    calculate_position_size,
    parse_lot_arguments,
    resolve_contract_size,
)
from app.market_hours import scheduled_recap_kind
from app.signals import (
    SignalResult,
    _walk_forward_signals,
    evaluate_performance_recap,
    evaluate_signal,
)
from app.telegram_bot import BTN_LOT_CALCULATOR, BTN_RECAP
from app.twelvedata import Candle


def _make_config() -> BotConfig:
    return BotConfig(
        twelve_data_api_key="td-key",
        telegram_bot_token="123456:tok",
        telegram_chat_id="1001",
    )


def _sample_candles(count: int = 160) -> list[Candle]:
    start = datetime(2026, 12, 22, 0, 0, tzinfo=timezone.utc)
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


def _sample_signal(price: float = 2650.0, sl: float = 2646.0) -> SignalResult:
    return SignalResult(
        symbol="XAU/USD",
        interval="10min",
        action="BUY",
        bias="BULLISH",
        confidence=85,
        price=price,
        candle_time=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
        ema_fast=2649.0,
        ema_slow=2647.0,
        ema_trend=2640.0,
        rsi=58.0,
        adx=26.0,
        plus_di=28.0,
        minus_di=14.0,
        macd_hist=0.45,
        atr=2.5,
        stop_loss=sl,
        take_profit=price + 2.0,
        take_profit_2=price + 4.5,
        is_crossover=False,
        confluence_checks=("EMA 9>21>50",),
        reason="test",
    )


class LotCalculatorTests(unittest.TestCase):
    def test_contract_size_auto_detection_and_override(self) -> None:
        self.assertEqual(resolve_contract_size("XAU/USD"), 100.0)
        self.assertEqual(resolve_contract_size("XAG/USD"), 5000.0)
        self.assertEqual(resolve_contract_size("EUR/USD"), 100000.0)
        self.assertEqual(resolve_contract_size("BTC/USD"), 1.0)
        self.assertEqual(resolve_contract_size("XAU/USD", configured_size=10.0), 10.0)

    def test_standard_lot_calculation_and_tp_profits(self) -> None:
        calc = calculate_position_size(
            symbol="XAU/USD",
            balance=1000.0,
            risk_pct=1.0,
            signal=_sample_signal(price=2650.0, sl=2646.0),
        )
        self.assertFalse(calc.below_min_lot)
        self.assertEqual(calc.sl_distance, 4.0)
        self.assertEqual(calc.recommended_lots, 0.02)
        self.assertEqual(calc.actual_risk_amount, 8.0)
        self.assertEqual(calc.actual_risk_pct, 0.8)
        self.assertEqual(calc.tp1_profit_amount, 4.0)
        self.assertEqual(calc.tp2_profit_amount, 9.0)

    def test_small_account_warns_and_shows_cent_lots(self) -> None:
        calc = calculate_position_size(
            symbol="XAU/USD",
            balance=50.0,
            risk_pct=1.0,
            signal=_sample_signal(price=2650.0, sl=2646.0),
        )
        self.assertTrue(calc.below_min_lot)
        self.assertEqual(calc.recommended_lots, 0.01)
        self.assertEqual(calc.actual_risk_amount, 4.0)
        self.assertEqual(calc.actual_risk_pct, 8.0)
        self.assertEqual(calc.cent_lots, 0.12)

    def test_parse_arguments_and_overrides(self) -> None:
        self.assertEqual(parse_lot_arguments(""), (500.0, 1.0, None))
        self.assertEqual(parse_lot_arguments("$1,000 2%"), (1000.0, 2.0, None))
        self.assertEqual(parse_lot_arguments("250 1.5 2645"), (250.0, 1.5, 2645.0))
        with self.assertRaises(LotCalculatorError):
            parse_lot_arguments("0.5 1")
        with self.assertRaises(LotCalculatorError):
            parse_lot_arguments("500 50")
        with self.assertRaises(LotCalculatorError):
            parse_lot_arguments("abc")

        # SL override as exact price vs distance vs offline fallback
        price_override = calculate_position_size(
            "XAU/USD", 1000.0, 1.0, signal=_sample_signal(2650.0, 2646.0), sl_override=2645.0
        )
        self.assertEqual(price_override.stop_loss_price, 2645.0)
        self.assertEqual(price_override.sl_distance, 5.0)
        self.assertEqual(price_override.recommended_lots, 0.02)

        dist_offline = calculate_position_size(
            "XAU/USD", 1000.0, 1.0, signal=None, sl_override=5.0
        )
        self.assertIsNone(dist_offline.entry_price)
        self.assertIsNone(dist_offline.tp1_profit_amount)
        self.assertEqual(dist_offline.recommended_lots, 0.02)

        kb = build_lot_calculator_keyboard(1000.0, 2.0)
        flat_texts = [btn["text"] for row in kb["inline_keyboard"] for btn in row]
        self.assertIn("✓ $1k", flat_texts)
        self.assertIn("✓ 2%", flat_texts)


class RecapAndBotIntegrationTests(unittest.TestCase):
    def test_walk_forward_signals_matches_evaluate_signal(self) -> None:
        cfg = _make_config()
        candles = _sample_candles(120)
        fast = _walk_forward_signals(candles, cfg, include_latest_bar=True)
        self.assertGreater(len(fast), 10)
        for end, sig in fast[::7] + [fast[-1]]:
            ref = evaluate_signal(candles[:end], cfg)
            self.assertEqual(sig, ref)

    def test_evaluate_performance_recap_windows(self) -> None:
        cfg = _make_config()
        # 200 x 10m = ~33h; enough to verify daily (<=24h) <= weekly (<=7d)
        candles = _sample_candles(200)
        recap = evaluate_performance_recap(candles, cfg)
        self.assertEqual(recap.evaluated_candles, 200)
        self.assertLessEqual(recap.daily.total_signals, recap.weekly.total_signals)
        self.assertEqual(
            recap.weekly.total_signals,
            recap.weekly.buy_signals + recap.weekly.sell_signals,
        )
        self.assertEqual(
            recap.weekly.closed_signals,
            recap.weekly.tp1_wins + recap.weekly.losses,
        )

    def test_scheduled_recap_kind_rules(self) -> None:
        # Normal Tuesday 17:10 ET (22:10 UTC in EST) -> daily
        self.assertEqual(
            scheduled_recap_kind("XAU/USD", datetime(2026, 12, 15, 22, 10, tzinfo=timezone.utc)),
            "daily",
        )
        # Normal Friday 17:10 ET (22:10 UTC in EST) -> weekly
        self.assertEqual(
            scheduled_recap_kind("XAU/USD", datetime(2026, 12, 18, 22, 10, tzinfo=timezone.utc)),
            "weekly",
        )
        # Thursday Dec 31, 2026 17:10 ET (next day Friday Jan 1, 2027 is holiday) -> weekly
        self.assertEqual(
            scheduled_recap_kind("XAU/USD", datetime(2026, 12, 31, 22, 10, tzinfo=timezone.utc)),
            "weekly",
        )
        # Holiday Friday Jan 1, 2027 17:10 ET -> None
        self.assertIsNone(
            scheduled_recap_kind("XAU/USD", datetime(2027, 1, 1, 22, 10, tzinfo=timezone.utc))
        )
        # Open Tuesday 12:00 ET -> None
        self.assertIsNone(
            scheduled_recap_kind("XAU/USD", datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc))
        )

    def test_bot_recap_button_commands_and_scheduled_dedup(self) -> None:
        cfg = _make_config()
        market = MagicMock()
        market.fetch_candles.return_value = _sample_candles(200)
        telegram = MagicMock()
        runner = SignalBotRunner(cfg, market, telegram)

        # Button tap
        runner.handle_telegram_update(
            {"update_id": 1, "message": {"chat": {"id": 1001}, "text": BTN_RECAP}}
        )
        self.assertIn("Performance Recap", telegram.send_message.call_args.args[0])
        self.assertEqual(market.fetch_candles.call_count, 1)

        # /daily and /weekly reuse recap cache
        runner.handle_telegram_update(
            {"update_id": 2, "message": {"chat": {"id": 1001}, "text": "/daily"}}
        )
        self.assertIn("Daily Close Recap", telegram.send_message.call_args.args[0])
        runner.handle_telegram_update(
            {"update_id": 3, "message": {"chat": {"id": 1001}, "text": "/weekly"}}
        )
        self.assertIn("Weekly Performance Recap", telegram.send_message.call_args.args[0])
        self.assertEqual(market.fetch_candles.call_count, 1)

        # Scheduled weekly recap fires once per close window
        telegram.reset_mock()
        fri_close = datetime(2026, 12, 18, 22, 10, tzinfo=timezone.utc)
        self.assertEqual(runner.maybe_send_scheduled_recap(now=fri_close), "weekly")
        self.assertIsNone(runner.maybe_send_scheduled_recap(now=fri_close))
        self.assertEqual(telegram.send_message.call_count, 1)
        self.assertIn("Weekly Performance Recap", telegram.send_message.call_args.args[0])

    def test_bot_lot_button_command_callbacks_and_privacy(self) -> None:
        cfg = _make_config()
        market = MagicMock()
        market.fetch_candles.return_value = _sample_candles(120)
        telegram = MagicMock()
        runner = SignalBotRunner(cfg, market, telegram)

        # Button tap opens calculator with default $500 / 1%
        runner.handle_telegram_update(
            {"update_id": 1, "message": {"chat": {"id": 1001}, "text": BTN_LOT_CALCULATOR}}
        )
        sent = telegram.send_message.call_args.args[0]
        self.assertIn("Safe Lot Size Calculator", sent)
        self.assertIn("$500.00", sent)
        self.assertEqual(market.fetch_candles.call_count, 1)

        # Custom /lot command saves user preferences
        runner.handle_telegram_update(
            {"update_id": 2, "message": {"chat": {"id": 1001}, "text": "/lot $1,000 2%"}}
        )
        sent = telegram.send_message.call_args.args[0]
        self.assertIn("$1,000.00", sent)
        self.assertIn("2%", sent)
        self.assertEqual(runner._user_lot_prefs["1001"], (1000.0, 2.0))

        # Inline balance & risk callbacks edit in place with zero extra candle fetches
        sessions = runner._token_sessions("123456:tok")
        telegram.reset_mock()
        runner.dispatch_bot_update(
            {
                "update_id": 3,
                "callback_query": {
                    "id": "cb_bal",
                    "data": "lot_bal:2500",
                    "from": {"id": 1001},
                    "message": {"chat": {"id": 1001}, "message_id": 55},
                },
            },
            sessions,
        )
        edited = telegram.edit_message_text.call_args.kwargs["text"]
        self.assertIn("$2,500.00", edited)
        self.assertEqual(runner._user_lot_prefs["1001"], (2500.0, 2.0))
        self.assertEqual(market.fetch_candles.call_count, 1)

        # Unauthorized user cannot tap lot calculator callbacks
        telegram.reset_mock()
        runner.dispatch_bot_update(
            {
                "update_id": 4,
                "callback_query": {
                    "id": "cb_unauth",
                    "data": "lot_bal:5000",
                    "from": {"id": 9999},
                    "message": {"chat": {"id": 9999}, "message_id": 56},
                },
            },
            sessions,
        )
        telegram.edit_message_text.assert_not_called()
        self.assertIn("Private bot", telegram.answer_callback_query.call_args.kwargs["text"])


if __name__ == "__main__":
    unittest.main()
