"""Unit tests for high-confluence indicators, guaranteed SL/TP1/TP2, and win-rate tracker."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from app.config import BotConfig
from app.signals import (
    SignalAlertTracker,
    SignalResult,
    calculate_adx,
    calculate_atr,
    calculate_ema,
    calculate_macd,
    calculate_rsi,
    evaluate_signal,
    evaluate_strategy_win_rate,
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


def _make_buy_candles(count: int = 80) -> list[Candle]:
    # Gentle oscillating climb: keeps EMA9 > EMA21 > EMA50, ADX strong, RSI ~58-64, MACD > 0.
    closes: list[float] = []
    price = 2600.0
    pattern = [2.2, -1.3, 1.8, -1.1, 2.0, -1.2]
    for idx in range(count):
        if idx == 0:
            closes.append(price)
        else:
            price += pattern[idx % len(pattern)]
            closes.append(round(price, 2))
    # Ensure final bar is a clean bullish close above fast EMA.
    closes[-1] = round(closes[-2] + 2.4, 2)
    return _candles_from_closes(closes, spread=1.2)


def _make_sell_candles(count: int = 80) -> list[Candle]:
    closes: list[float] = []
    price = 2720.0
    pattern = [-2.2, 1.3, -1.8, 1.1, -2.0, 1.2]
    for idx in range(count):
        if idx == 0:
            closes.append(price)
        else:
            price += pattern[idx % len(pattern)]
            closes.append(round(price, 2))
    closes[-1] = round(closes[-2] - 2.4, 2)
    return _candles_from_closes(closes, spread=1.2)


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
        bias="BULLISH" if ema_fast >= ema_slow else "BEARISH",
        confidence=85 if action in {"BUY", "SELL"} else 45,
        price=2650.0,
        candle_time=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        + timedelta(minutes=minute_offset),
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        ema_trend=2640.0,
        rsi=58.0,
        adx=26.0,
        plus_di=28.0,
        minus_di=14.0,
        macd_hist=0.45,
        atr=4.0,
        stop_loss=2643.6 if action != "SELL" else 2656.4,
        take_profit=2653.0 if action != "SELL" else 2647.0,
        take_profit_2=2657.2 if action != "SELL" else 2642.8,
        is_crossover=False,
        confluence_checks=("EMA 9>21>50",),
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

    def test_calculate_macd_positive_in_uptrend(self) -> None:
        closes = [2600.0 + i * 1.5 for i in range(50)]
        macd_line, signal_line, hist = calculate_macd(closes)
        self.assertEqual(len(macd_line), len(signal_line))
        self.assertEqual(len(macd_line), len(hist))
        self.assertGreater(macd_line[-1], 0.0)
        self.assertAlmostEqual(hist[-1], macd_line[-1] - signal_line[-1])

    def test_calculate_adx_strong_in_trend_and_low_in_flat(self) -> None:
        trend_candles = _candles_from_closes([2600.0 + i * 2.0 for i in range(60)], spread=0.5)
        adx_trend, plus_di, minus_di = calculate_adx(trend_candles, period=14)
        self.assertGreater(adx_trend[-1], 25.0)
        self.assertGreater(plus_di[-1], minus_di[-1])

        flat_candles = _candles_from_closes([2600.0] * 60, spread=2.0)
        adx_flat, _, _ = calculate_adx(flat_candles, period=14)
        self.assertEqual(adx_flat[-1], 0.0)

    def test_evaluate_high_confluence_buy_signal(self) -> None:
        config = _make_config()
        result = evaluate_signal(_make_buy_candles(), config)
        self.assertEqual(result.action, "BUY")
        self.assertEqual(result.bias, "BULLISH")
        self.assertGreaterEqual(result.confidence, config.min_confidence)
        self.assertGreater(result.ema_fast, result.ema_slow)
        self.assertGreater(result.ema_slow, result.ema_trend)
        self.assertGreaterEqual(result.adx, config.adx_min)
        self.assertLess(result.stop_loss, result.price)
        self.assertGreater(result.take_profit, result.price)
        self.assertGreater(result.take_profit_2, result.take_profit)
        self.assertTrue(len(result.confluence_checks) >= 4)

    def test_evaluate_high_confluence_sell_signal(self) -> None:
        config = _make_config()
        result = evaluate_signal(_make_sell_candles(), config)
        self.assertEqual(result.action, "SELL")
        self.assertEqual(result.bias, "BEARISH")
        self.assertGreaterEqual(result.confidence, config.min_confidence)
        self.assertLess(result.ema_fast, result.ema_slow)
        self.assertLess(result.ema_slow, result.ema_trend)
        self.assertGreaterEqual(result.adx, config.adx_min)
        self.assertGreater(result.stop_loss, result.price)
        self.assertLess(result.take_profit, result.price)
        self.assertLess(result.take_profit_2, result.take_profit)
        self.assertTrue(len(result.confluence_checks) >= 4)

    def test_hold_overbought_still_always_provides_sl_tp1_tp2(self) -> None:
        closes = [2600.0 + i * 2.0 for i in range(70)]
        result = evaluate_signal(_candles_from_closes(closes), _make_config())
        self.assertEqual(result.action, "HOLD")
        self.assertEqual(result.bias, "BULLISH")
        self.assertIn("overbought", result.reason)
        self.assertIsNotNone(result.stop_loss)
        self.assertIsNotNone(result.take_profit)
        self.assertIsNotNone(result.take_profit_2)
        self.assertLess(result.stop_loss, result.price)
        self.assertGreater(result.take_profit, result.price)
        self.assertGreater(result.take_profit_2, result.take_profit)

    def test_hold_oversold_still_always_provides_sl_tp1_tp2(self) -> None:
        closes = [2700.0 - i * 2.0 for i in range(70)]
        result = evaluate_signal(_candles_from_closes(closes), _make_config())
        self.assertEqual(result.action, "HOLD")
        self.assertEqual(result.bias, "BEARISH")
        self.assertIn("oversold", result.reason)
        self.assertGreater(result.stop_loss, result.price)
        self.assertLess(result.take_profit, result.price)
        self.assertLess(result.take_profit_2, result.take_profit)

    def test_hold_low_adx_chop_still_provides_sl_tp1_tp2(self) -> None:
        start = datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
        candles: list[Candle] = []
        for idx in range(70):
            # Alternating symmetric bars produce balanced +DM and -DM -> low ADX.
            if idx % 2 == 0:
                candles.append(
                    Candle(
                        timestamp=start + timedelta(minutes=10 * idx),
                        open=2600.0,
                        high=2603.0,
                        low=2599.0,
                        close=2600.5,
                    )
                )
            else:
                candles.append(
                    Candle(
                        timestamp=start + timedelta(minutes=10 * idx),
                        open=2600.5,
                        high=2601.0,
                        low=2597.0,
                        close=2600.0,
                    )
                )
        result = evaluate_signal(candles, _make_config())
        self.assertEqual(result.action, "HOLD")
        self.assertLess(result.adx, 18.0)
        self.assertIsNotNone(result.stop_loss)
        self.assertIsNotNone(result.take_profit)
        self.assertIsNotNone(result.take_profit_2)

    def test_signal_alert_tracker_deduplicates_within_ema_wave(self) -> None:
        tracker = SignalAlertTracker()
        self.assertTrue(tracker.should_alert(_make_result("BUY", 0, 2652.0, 2648.0)))
        self.assertFalse(tracker.should_alert(_make_result("BUY", 10, 2653.0, 2649.0)))
        self.assertFalse(tracker.should_alert(_make_result("HOLD", 20, 2651.0, 2649.0)))
        self.assertFalse(tracker.should_alert(_make_result("BUY", 30, 2654.0, 2650.0)))
        self.assertFalse(tracker.should_alert(_make_result("HOLD", 40, 2649.0, 2650.0)))
        self.assertTrue(tracker.should_alert(_make_result("BUY", 50, 2652.0, 2650.0)))
        self.assertTrue(tracker.should_alert(_make_result("SELL", 60, 2648.0, 2650.0)))

    def test_evaluate_strategy_win_rate_counts_tp1_wins(self) -> None:
        candles = _make_buy_candles(count=120)
        stats = evaluate_strategy_win_rate(candles, _make_config(), max_hold_bars=24)
        self.assertEqual(stats.evaluated_candles, 120)
        self.assertGreaterEqual(stats.total_signals, 1)
        self.assertGreaterEqual(stats.closed_signals, 1)
        self.assertEqual(stats.closed_signals, stats.tp1_wins + stats.losses)
        self.assertGreaterEqual(stats.tp1_win_rate, 0.0)
        self.assertLessEqual(stats.tp1_win_rate, 100.0)


if __name__ == "__main__":
    unittest.main()
