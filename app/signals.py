"""Pure-Python EMA/RSI/ATR signal evaluation and alert deduplication."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.config import BotConfig
from app.twelvedata import Candle


def calculate_ema(values: list[float], period: int) -> list[float]:
    """Calculate Exponential Moving Average seeded with the initial SMA."""
    if period < 1:
        raise ValueError(f"EMA period must be >= 1, got {period}.")
    if len(values) < period:
        raise ValueError(f"Need at least {period} values for EMA({period}), got {len(values)}.")

    multiplier = 2.0 / (period + 1)
    ema_value = sum(values[:period]) / period
    series = [ema_value]

    for price in values[period:]:
        ema_value = (price - ema_value) * multiplier + ema_value
        series.append(ema_value)
    return series


def calculate_rsi(closes: list[float], period: int = 14) -> list[float]:
    """Calculate Wilder's smoothed Relative Strength Index."""
    if period < 1:
        raise ValueError(f"RSI period must be >= 1, got {period}.")
    if len(closes) <= period:
        raise ValueError(
            f"Need at least {period + 1} closes for RSI({period}), got {len(closes)}."
        )

    gains: list[float] = []
    losses: list[float] = []
    for idx in range(1, len(closes)):
        delta = closes[idx] - closes[idx - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def _to_rsi(gain: float, loss: float) -> float:
        if loss == 0.0:
            return 50.0 if gain == 0.0 else 100.0
        rs = gain / loss
        return 100.0 - (100.0 / (1.0 + rs))

    series = [_to_rsi(avg_gain, avg_loss)]
    for gain, loss in zip(gains[period:], losses[period:]):
        avg_gain = ((avg_gain * (period - 1)) + gain) / period
        avg_loss = ((avg_loss * (period - 1)) + loss) / period
        series.append(_to_rsi(avg_gain, avg_loss))
    return series


def calculate_atr(candles: list[Candle], period: int = 14) -> list[float]:
    """Calculate Wilder's smoothed Average True Range."""
    if period < 1:
        raise ValueError(f"ATR period must be >= 1, got {period}.")
    if len(candles) <= period:
        raise ValueError(
            f"Need at least {period + 1} candles for ATR({period}), got {len(candles)}."
        )

    true_ranges: list[float] = []
    for idx in range(1, len(candles)):
        current = candles[idx]
        prev_close = candles[idx - 1].close
        tr = max(
            current.high - current.low,
            abs(current.high - prev_close),
            abs(current.low - prev_close),
        )
        true_ranges.append(tr)

    atr_value = sum(true_ranges[:period]) / period
    series = [atr_value]
    for tr in true_ranges[period:]:
        atr_value = ((atr_value * (period - 1)) + tr) / period
        series.append(atr_value)
    return series


@dataclass(frozen=True)
class SignalResult:
    """Computed signal and indicator snapshot for the latest candle."""

    symbol: str
    interval: str
    action: str
    price: float
    candle_time: datetime
    ema_fast: float
    ema_slow: float
    rsi: float
    atr: float
    stop_loss: float | None
    take_profit: float | None
    is_crossover: bool
    reason: str


def evaluate_signal(candles: list[Candle], config: BotConfig) -> SignalResult:
    """Evaluate BUY/SELL/HOLD using EMA trend + RSI filter + ATR SL/TP levels."""
    min_required = max(config.ema_slow_period, config.rsi_period, config.atr_period) + 2
    if len(candles) < min_required:
        raise ValueError(
            f"Need at least {min_required} candles to evaluate signal, got {len(candles)}."
        )

    closes = [candle.close for candle in candles]
    ema_fast_series = calculate_ema(closes, config.ema_fast_period)
    ema_slow_series = calculate_ema(closes, config.ema_slow_period)
    rsi_series = calculate_rsi(closes, config.rsi_period)
    atr_series = calculate_atr(candles, config.atr_period)

    latest = candles[-1]
    price = latest.close
    ema_fast = ema_fast_series[-1]
    ema_slow = ema_slow_series[-1]
    prev_ema_fast = ema_fast_series[-2]
    prev_ema_slow = ema_slow_series[-2]
    rsi = rsi_series[-1]
    atr = atr_series[-1]

    bullish_crossover = prev_ema_fast <= prev_ema_slow and ema_fast > ema_slow
    bearish_crossover = prev_ema_fast >= prev_ema_slow and ema_fast < ema_slow

    if ema_fast > ema_slow:
        if price > ema_fast and config.rsi_buy_min <= rsi < config.rsi_overbought:
            stop_loss = round(price - atr * config.atr_sl_multiplier, 2)
            take_profit = round(price + atr * config.atr_tp_multiplier, 2)
            cross_note = "fresh bullish crossover" if bullish_crossover else "bullish trend alignment"
            return SignalResult(
                symbol=config.symbol,
                interval=config.candle_interval,
                action="BUY",
                price=price,
                candle_time=latest.timestamp,
                ema_fast=ema_fast,
                ema_slow=ema_slow,
                rsi=rsi,
                atr=atr,
                stop_loss=stop_loss,
                take_profit=take_profit,
                is_crossover=bullish_crossover,
                reason=(
                    f"EMA{config.ema_fast_period} > EMA{config.ema_slow_period} ({cross_note}), "
                    f"price above EMA{config.ema_fast_period}, and RSI {rsi:.1f} in buy zone "
                    f"({config.rsi_buy_min:g}-{config.rsi_overbought:g})."
                ),
            )
        if rsi >= config.rsi_overbought:
            hold_reason = (
                f"Bullish EMA alignment, but RSI {rsi:.1f} is overbought "
                f"(>= {config.rsi_overbought:g})."
            )
        elif price <= ema_fast:
            hold_reason = (
                f"Bullish EMA alignment, but price {price:.2f} pulled back at/below "
                f"EMA{config.ema_fast_period} ({ema_fast:.2f})."
            )
        else:
            hold_reason = (
                f"Bullish EMA alignment, but RSI {rsi:.1f} is below buy minimum "
                f"({config.rsi_buy_min:g})."
            )
        return SignalResult(
            symbol=config.symbol,
            interval=config.candle_interval,
            action="HOLD",
            price=price,
            candle_time=latest.timestamp,
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            rsi=rsi,
            atr=atr,
            stop_loss=None,
            take_profit=None,
            is_crossover=bullish_crossover,
            reason=hold_reason,
        )

    if ema_fast < ema_slow:
        if price < ema_fast and config.rsi_oversold < rsi <= config.rsi_sell_max:
            stop_loss = round(price + atr * config.atr_sl_multiplier, 2)
            take_profit = round(price - atr * config.atr_tp_multiplier, 2)
            cross_note = "fresh bearish crossover" if bearish_crossover else "bearish trend alignment"
            return SignalResult(
                symbol=config.symbol,
                interval=config.candle_interval,
                action="SELL",
                price=price,
                candle_time=latest.timestamp,
                ema_fast=ema_fast,
                ema_slow=ema_slow,
                rsi=rsi,
                atr=atr,
                stop_loss=stop_loss,
                take_profit=take_profit,
                is_crossover=bearish_crossover,
                reason=(
                    f"EMA{config.ema_fast_period} < EMA{config.ema_slow_period} ({cross_note}), "
                    f"price below EMA{config.ema_fast_period}, and RSI {rsi:.1f} in sell zone "
                    f"({config.rsi_oversold:g}-{config.rsi_sell_max:g})."
                ),
            )
        if rsi <= config.rsi_oversold:
            hold_reason = (
                f"Bearish EMA alignment, but RSI {rsi:.1f} is oversold "
                f"(<= {config.rsi_oversold:g})."
            )
        elif price >= ema_fast:
            hold_reason = (
                f"Bearish EMA alignment, but price {price:.2f} bounced at/above "
                f"EMA{config.ema_fast_period} ({ema_fast:.2f})."
            )
        else:
            hold_reason = (
                f"Bearish EMA alignment, but RSI {rsi:.1f} is above sell maximum "
                f"({config.rsi_sell_max:g})."
            )
        return SignalResult(
            symbol=config.symbol,
            interval=config.candle_interval,
            action="HOLD",
            price=price,
            candle_time=latest.timestamp,
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            rsi=rsi,
            atr=atr,
            stop_loss=None,
            take_profit=None,
            is_crossover=bearish_crossover,
            reason=hold_reason,
        )

    return SignalResult(
        symbol=config.symbol,
        interval=config.candle_interval,
        action="HOLD",
        price=price,
        candle_time=latest.timestamp,
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        rsi=rsi,
        atr=atr,
        stop_loss=None,
        take_profit=None,
        is_crossover=False,
        reason=(
            f"EMA{config.ema_fast_period} equals EMA{config.ema_slow_period} ({ema_fast:.2f}); "
            "no clear trend direction."
        ),
    )


class SignalAlertTracker:
    """Suppresses HOLD spam and duplicate BUY/SELL alerts within the same EMA trend wave."""

    def __init__(self) -> None:
        self.last_alert_direction: str | None = None
        self.last_alert_candle_time: datetime | None = None

    def should_alert(self, result: SignalResult) -> bool:
        """Return True only when a new actionable signal wave begins."""
        if self.last_alert_direction == "BUY" and result.ema_fast <= result.ema_slow:
            self.last_alert_direction = None
        elif self.last_alert_direction == "SELL" and result.ema_fast >= result.ema_slow:
            self.last_alert_direction = None

        if result.action not in {"BUY", "SELL"}:
            return False

        if result.action == self.last_alert_direction:
            return False

        if (
            self.last_alert_candle_time == result.candle_time
            and self.last_alert_direction == result.action
        ):
            return False

        self.last_alert_direction = result.action
        self.last_alert_candle_time = result.candle_time
        return True
