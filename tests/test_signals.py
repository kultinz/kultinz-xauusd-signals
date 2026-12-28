"""Unit tests for EMA/RSI/ATR calculations, signal evaluation, and deduplication."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from app.config import BotConfig
from app.signals import (
    SignalAlertTracker,
    SignalResult,
    calculate_atr,
    calculate_ema,
    calculate_rsi,
    evaluate_signal,
)
from app.twelvedata import Candle


def _make_config() -> BotConfig:
    return BotConfig(
        twelve_data_api_key="test-key",
        telegram_bot_token="test-token",
        telegram_chat_id="12345",
    )


def _candles_from_closes(closes: list[float], spread: float = 2.0) -> list[Candle]:
    start = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    candles: list[Candle] = []
    for idx, close in enumerate(closes):
        open_price = closes[idx - 1] if idx > 0 else close
        high = max(open_price, close) + spread
        low = min(open_price, close) - spread
        candles.append(
            Candle(
                timestamp=start + timedelta(minutes=10 * idx),
                open=open_price,
                high=high,
                low=low,
                close=close,
            )
        )
    return candles


def _make_result(
    action: str,
    minute_offset: int,
    ema_fast: float,
    ema_slow: float,
) -> SignalResult:
    return SignalResult(
        symbol="XAU/USD",
        interval="10min",
        action=action,
        price=2650.0,
        candle_time=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        + timedelta(minutes=minute_offset),
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        rsi=58.0,
        atr=4.0,
        stop_loss=2644.0 if action == "BUY" else (2656.0 if action == "SELL" else None),
        take_profit=2660.0 if action == "BUY" else (2640.0 if action == "SELL" else None),
        is_crossover=False,
        reason="test",
    )


class SignalTests(unittest.TestCase):
    def test_calculate_ema_values(self) -> None:
        series = calculate_ema([1.0, 2.0, 3.0, 4.0, 5.0], period=3)
        self.assertEqual(len(series), 3)
        self.assertAlmostEqual(series[0], 2.0)
        self.assertAlmostEqual(series[1], 3.0)
        self.assertAlmostEqual(series[2], 4.0)

    def test_calculate_rsi_flat_and_rising(self) -> None:
        flat_rsi = calculate_rsi([100.0] * 20, period=14)
        self.assertEqual(flat_rsi[-1], 50.0)
        rising_rsi = calculate_rsi([float(100 + i) for i in range(25)], period=14)
        self.assertEqual(rising_rsi[-1], 100.0)

    def test_calculate_atr_constant_range(self) -> None:
        candles = _candles_from_closes([2600.0] * 25, spread=2.5)
        atr_series = calculate_atr(candles, period=14)
        self.assertAlmostEqual(atr_series[-1], 5.0)

    def test_evaluate_buy_signal_with_atr_levels(self) -> None:
        # Oscillating slight uptrend keeps EMA9 > EMA21, price > EMA9, and RSI inside [50, 70).
        closes = [
            2600.0, 2602.0, 2599.0, 2601.0, 2603.0, 2600.0, 2602.0, 2604.0, 2601.0, 2603.0,
            2605.0, 2602.0, 2604.0, 2606.0, 2603.0, 2605.0, 2607.0, 2604.0, 2606.0, 2608.0,
            2605.0, 2607.0, 2609.0, 2606.0, 2608.0, 2610.0, 2607.0, 2609.0, 2611.0, 2608.0,
            2610.0, 2612.0, 2613.0, 2611.0, 2614.0,
        ]
        config = _make_config()
        result = evaluate_signal(_candles_from_closes(closes, spread=2.0), config)
        self.assertEqual(result.action, "BUY")
        self.assertGreater(result.ema_fast, result.ema_slow)
        self.assertGreater(result.price, result.ema_fast)
        self.assertGreaterEqual(result.rsi, config.rsi_buy_min)
        self.assertLess(result.rsi, config.rsi_overbought)
        self.assertIsNotNone(result.stop_loss)
        self.assertIsNotNone(result.take_profit)
        self.assertAlmostEqual(
            result.stop_loss,
            round(result.price - result.atr * config.atr_sl_multiplier, 2),
        )
        self.assertAlmostEqual(
            result.take_profit,
            round(result.price + result.atr * config.atr_tp_multiplier, 2),
        )

    def test_evaluate_sell_signal_with_atr_levels(self) -> None:
        # Oscillating slight downtrend keeps EMA9 < EMA21, price < EMA9, and RSI inside (30, 50].
        closes = [
            2700.0, 2698.0, 2701.0, 2699.0, 2697.0, 2700.0, 2698.0, 2696.0, 2699.0, 2697.0,
            2695.0, 2698.0, 2696.0, 2694.0, 2697.0, 2695.0, 2693.0, 2696.0, 2694.0, 2692.0,
            2695.0, 2693.0, 2691.0, 2694.0, 2692.0, 2690.0, 2693.0, 2691.0, 2689.0, 2692.0,
            2690.0, 2688.0, 2687.0, 2689.0, 2686.0,
        ]
        config = _make_config()
        result = evaluate_signal(_candles_from_closes(closes, spread=2.0), config)
        self.assertEqual(result.action, "SELL")
        self.assertLess(result.ema_fast, result.ema_slow)
        self.assertLess(result.price, result.ema_fast)
        self.assertGreater(result.rsi, config.rsi_oversold)
        self.assertLessEqual(result.rsi, config.rsi_sell_max)
        self.assertIsNotNone(result.stop_loss)
        self.assertIsNotNone(result.take_profit)
        self.assertAlmostEqual(
            result.stop_loss,
            round(result.price + result.atr * config.atr_sl_multiplier, 2),
        )
        self.assertAlmostEqual(
            result.take_profit,
            round(result.price - result.atr * config.atr_tp_multiplier, 2),
        )

    def test_hold_when_rsi_overbought(self) -> None:
        closes = [2600.0 + i * 2.0 for i in range(40)]
        result = evaluate_signal(_candles_from_closes(closes), _make_config())
        self.assertEqual(result.action, "HOLD")
        self.assertIsNone(result.stop_loss)
        self.assertIsNone(result.take_profit)
        self.assertIn("overbought", result.reason)

    def test_hold_when_rsi_oversold(self) -> None:
        closes = [2700.0 - i * 2.0 for i in range(40)]
        result = evaluate_signal(_candles_from_closes(closes), _make_config())
        self.assertEqual(result.action, "HOLD")
        self.assertIsNone(result.stop_loss)
        self.assertIsNone(result.take_profit)
        self.assertIn("oversold", result.reason)

    def test_hold_when_price_pulled_back_below_fast_ema(self) -> None:
        closes = [
            2600.0, 2602.0, 2599.0, 2601.0, 2603.0, 2600.0, 2602.0, 2604.0, 2601.0, 2603.0,
            2605.0, 2602.0, 2604.0, 2606.0, 2603.0, 2605.0, 2607.0, 2604.0, 2606.0, 2608.0,
            2605.0, 2607.0, 2609.0, 2606.0, 2608.0, 2610.0, 2607.0, 2609.0, 2611.0, 2608.0,
            2610.0, 2612.0, 2614.0, 2615.0, 2609.0,
        ]
        result = evaluate_signal(_candles_from_closes(closes), _make_config())
        self.assertEqual(result.action, "HOLD")
        self.assertGreater(result.ema_fast, result.ema_slow)
        self.assertLessEqual(result.price, result.ema_fast)
        self.assertIn("pulled back", result.reason)

    def test_signal_alert_tracker_deduplicates_within_ema_wave(self) -> None:
        tracker = SignalAlertTracker()
        # First BUY -> alert
        self.assertTrue(tracker.should_alert(_make_result("BUY", 0, 2652.0, 2648.0)))
        # Repeated BUY in same wave -> suppress
        self.assertFalse(tracker.should_alert(_make_result("BUY", 10, 2653.0, 2649.0)))
        # HOLD while EMA9 > EMA21 (wave continues) -> suppress
        self.assertFalse(tracker.should_alert(_make_result("HOLD", 20, 2651.0, 2649.0)))
        # BUY again in same wave -> still suppress
        self.assertFalse(tracker.should_alert(_make_result("BUY", 30, 2654.0, 2650.0)))
        # EMA wave resets (EMA9 <= EMA21) -> suppress HOLD, clear direction
        self.assertFalse(tracker.should_alert(_make_result("HOLD", 40, 2649.0, 2650.0)))
        # New BUY after reset -> alert
        self.assertTrue(tracker.should_alert(_make_result("BUY", 50, 2652.0, 2650.0)))
        # Flip directly to SELL -> alert
        self.assertTrue(tracker.should_alert(_make_result("SELL", 60, 2648.0, 2650.0)))


if __name__ == "__main__":
    unittest.main()
