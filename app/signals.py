"""Pure-Python high-confluence EMA/ADX/RSI/MACD/ATR signal engine and win-rate tracker."""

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


def calculate_macd(
    closes: list[float],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> tuple[list[float], list[float], list[float]]:
    """Calculate aligned MACD line, signal line, and histogram."""
    if fast < 1 or slow <= fast or signal < 1:
        raise ValueError(
            f"Invalid MACD periods (fast={fast}, slow={slow}, signal={signal})."
        )
    min_len = slow + signal - 1
    if len(closes) < min_len:
        raise ValueError(
            f"Need at least {min_len} closes for MACD({fast},{slow},{signal}), got {len(closes)}."
        )

    ema_fast = calculate_ema(closes, fast)
    ema_slow = calculate_ema(closes, slow)
    offset = slow - fast
    aligned_fast = ema_fast[offset:]
    macd_full = [f - s for f, s in zip(aligned_fast, ema_slow)]
    signal_line = calculate_ema(macd_full, signal)
    macd_line = macd_full[signal - 1 :]
    histogram = [m - s for m, s in zip(macd_line, signal_line)]
    return macd_line, signal_line, histogram


def calculate_adx(
    candles: list[Candle],
    period: int = 14,
) -> tuple[list[float], list[float], list[float]]:
    """Calculate Wilder's smoothed ADX, +DI, and -DI series (aligned)."""
    if period < 1:
        raise ValueError(f"ADX period must be >= 1, got {period}.")
    min_len = period * 2
    if len(candles) < min_len:
        raise ValueError(
            f"Need at least {min_len} candles for ADX({period}), got {len(candles)}."
        )

    tr_list: list[float] = []
    plus_dm_list: list[float] = []
    minus_dm_list: list[float] = []
    for idx in range(1, len(candles)):
        cur = candles[idx]
        prev = candles[idx - 1]
        up_move = cur.high - prev.high
        down_move = prev.low - cur.low

        plus_dm = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        minus_dm = down_move if (down_move > up_move and down_move > 0.0) else 0.0
        tr = max(
            cur.high - cur.low,
            abs(cur.high - prev.close),
            abs(cur.low - prev.close),
        )
        tr_list.append(tr)
        plus_dm_list.append(plus_dm)
        minus_dm_list.append(minus_dm)

    smoothed_tr = sum(tr_list[:period])
    smoothed_plus_dm = sum(plus_dm_list[:period])
    smoothed_minus_dm = sum(minus_dm_list[:period])

    def _di_and_dx(s_tr: float, s_plus: float, s_minus: float) -> tuple[float, float, float]:
        if s_tr == 0.0:
            return 0.0, 0.0, 0.0
        p_di = 100.0 * (s_plus / s_tr)
        m_di = 100.0 * (s_minus / s_tr)
        di_sum = p_di + m_di
        dx = 0.0 if di_sum == 0.0 else 100.0 * abs(p_di - m_di) / di_sum
        return p_di, m_di, dx

    plus_di_all: list[float] = []
    minus_di_all: list[float] = []
    dx_all: list[float] = []

    p_di, m_di, dx = _di_and_dx(smoothed_tr, smoothed_plus_dm, smoothed_minus_dm)
    plus_di_all.append(p_di)
    minus_di_all.append(m_di)
    dx_all.append(dx)

    for tr, p_dm, m_dm in zip(
        tr_list[period:], plus_dm_list[period:], minus_dm_list[period:]
    ):
        smoothed_tr = smoothed_tr - (smoothed_tr / period) + tr
        smoothed_plus_dm = smoothed_plus_dm - (smoothed_plus_dm / period) + p_dm
        smoothed_minus_dm = smoothed_minus_dm - (smoothed_minus_dm / period) + m_dm
        p_di, m_di, dx = _di_and_dx(smoothed_tr, smoothed_plus_dm, smoothed_minus_dm)
        plus_di_all.append(p_di)
        minus_di_all.append(m_di)
        dx_all.append(dx)

    adx_value = sum(dx_all[:period]) / period
    adx_series = [adx_value]
    for dx_item in dx_all[period:]:
        adx_value = ((adx_value * (period - 1)) + dx_item) / period
        adx_series.append(adx_value)

    aligned_plus_di = plus_di_all[period - 1 :]
    aligned_minus_di = minus_di_all[period - 1 :]
    return adx_series, aligned_plus_di, aligned_minus_di


@dataclass(frozen=True)
class SignalResult:
    """Computed signal, confluence score, indicator snapshot, and guaranteed SL/TP levels."""

    symbol: str
    interval: str
    action: str
    bias: str
    confidence: int
    price: float
    candle_time: datetime
    ema_fast: float
    ema_slow: float
    ema_trend: float
    rsi: float
    adx: float
    plus_di: float
    minus_di: float
    macd_hist: float
    atr: float
    stop_loss: float
    take_profit: float
    take_profit_2: float
    is_crossover: bool
    confluence_checks: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class StrategyStats:
    """Walk-forward historical performance summary across the evaluated candle window."""

    total_signals: int
    closed_signals: int
    tp1_wins: int
    tp2_wins: int
    losses: int
    open_signals: int
    tp1_win_rate: float
    tp2_win_rate: float
    evaluated_candles: int


def _min_candles_required(config: BotConfig) -> int:
    return (
        max(
            config.ema_trend_period,
            config.macd_slow_period + config.macd_signal_period,
            config.adx_period * 2 + 1,
            config.rsi_period + 1,
            config.atr_period + 1,
        )
        + 2
    )


def _compute_sl_tp(
    candles: list[Candle],
    bias: str,
    atr: float,
    config: BotConfig,
) -> tuple[float, float, float]:
    """Compute structural + ATR Stop Loss, TP1 (high-probability), and TP2 (runner)."""
    effective_atr = max(atr, 0.10)
    window = candles[-5:]
    price = candles[-1].close
    base_sl_dist = effective_atr * config.atr_sl_multiplier
    max_sl_dist = base_sl_dist * 1.35

    if bias == "BULLISH":
        swing_low = min(bar.low for bar in window)
        raw_sl_dist = max(price - swing_low + 0.25 * effective_atr, base_sl_dist)
        sl_dist = min(raw_sl_dist, max_sl_dist)
        stop_loss = min(round(price - sl_dist, 2), round(price - 0.01, 2))
        tp1 = max(
            round(price + effective_atr * config.atr_tp1_multiplier, 2),
            round(price + 0.01, 2),
        )
        tp2 = max(
            round(price + effective_atr * config.atr_tp2_multiplier, 2),
            round(tp1 + 0.01, 2),
        )
        return stop_loss, tp1, tp2

    swing_high = max(bar.high for bar in window)
    raw_sl_dist = max(swing_high - price + 0.25 * effective_atr, base_sl_dist)
    sl_dist = min(raw_sl_dist, max_sl_dist)
    stop_loss = max(round(price + sl_dist, 2), round(price + 0.01, 2))
    tp1 = min(
        round(price - effective_atr * config.atr_tp1_multiplier, 2),
        round(price - 0.01, 2),
    )
    tp2 = min(
        round(price - effective_atr * config.atr_tp2_multiplier, 2),
        round(tp1 - 0.01, 2),
    )
    return stop_loss, tp1, tp2


def _score_confluence(
    latest: Candle,
    ema_fast: float,
    ema_slow: float,
    ema_trend: float,
    rsi: float,
    adx: float,
    plus_di: float,
    minus_di: float,
    macd_line: float,
    macd_sig: float,
    macd_hist: float,
    prev_macd_hist: float,
    atr: float,
    config: BotConfig,
) -> tuple[int, tuple[str, ...], int, tuple[str, ...]]:
    """Score bullish and bearish confluence pillars on a 0-100 scale."""
    price = latest.close
    effective_atr = max(atr, 0.10)
    candle_range = latest.high - latest.low

    bull_score = 0
    bull_checks: list[str] = []
    bear_score = 0
    bear_checks: list[str] = []

    # 1. Trend Stack (25 pts)
    if price > ema_fast > ema_slow > ema_trend:
        bull_score += 25
        bull_checks.append(
            f"EMA {config.ema_fast_period}>{config.ema_slow_period}>{config.ema_trend_period} full bullish stack"
        )
    elif ema_fast > ema_slow and price > ema_trend:
        bull_score += 18
        bull_checks.append(
            f"Price above EMA{config.ema_trend_period} with EMA{config.ema_fast_period}>EMA{config.ema_slow_period}"
        )
    elif price > ema_trend:
        bull_score += 8
        bull_checks.append(f"Price above macro EMA{config.ema_trend_period}")

    if price < ema_fast < ema_slow < ema_trend:
        bear_score += 25
        bear_checks.append(
            f"EMA {config.ema_fast_period}<{config.ema_slow_period}<{config.ema_trend_period} full bearish stack"
        )
    elif ema_fast < ema_slow and price < ema_trend:
        bear_score += 18
        bear_checks.append(
            f"Price below EMA{config.ema_trend_period} with EMA{config.ema_fast_period}<EMA{config.ema_slow_period}"
        )
    elif price < ema_trend:
        bear_score += 8
        bear_checks.append(f"Price below macro EMA{config.ema_trend_period}")

    # 2. ADX + DI Trend Strength (20 pts)
    if plus_di > minus_di:
        if adx >= 25.0:
            bull_score += 20
            bull_checks.append(f"ADX {adx:.1f} strong bullish trend (+DI>{minus_di:.1f})")
        elif adx >= config.adx_min:
            bull_score += 15
            bull_checks.append(f"ADX {adx:.1f} trending (+DI dominant)")
        else:
            bull_score += 5
    if minus_di > plus_di:
        if adx >= 25.0:
            bear_score += 20
            bear_checks.append(f"ADX {adx:.1f} strong bearish trend (-DI>{plus_di:.1f})")
        elif adx >= config.adx_min:
            bear_score += 15
            bear_checks.append(f"ADX {adx:.1f} trending (-DI dominant)")
        else:
            bear_score += 5

    # 3. RSI Momentum Filter (20 pts)
    bull_sweet_hi = min(65.0, config.rsi_overbought - 1.0)
    if config.rsi_buy_min <= rsi <= bull_sweet_hi:
        bull_score += 20
        bull_checks.append(f"RSI {rsi:.1f} in bullish sweet spot")
    elif bull_sweet_hi < rsi < config.rsi_overbought:
        bull_score += 14
        bull_checks.append(f"RSI {rsi:.1f} bullish (approaching overbought)")

    bear_sweet_lo = max(35.0, config.rsi_oversold + 1.0)
    if bear_sweet_lo <= rsi <= config.rsi_sell_max:
        bear_score += 20
        bear_checks.append(f"RSI {rsi:.1f} in bearish sweet spot")
    elif config.rsi_oversold < rsi < bear_sweet_lo:
        bear_score += 14
        bear_checks.append(f"RSI {rsi:.1f} bearish (approaching oversold)")

    # 4. MACD Momentum (15 pts)
    if macd_hist > 0.0 and macd_hist >= prev_macd_hist:
        bull_score += 15
        bull_checks.append("MACD histogram rising above zero")
    elif macd_hist > 0.0 or (macd_line > macd_sig and macd_hist > prev_macd_hist):
        bull_score += 10
        bull_checks.append("MACD bullish momentum")

    if macd_hist < 0.0 and macd_hist <= prev_macd_hist:
        bear_score += 15
        bear_checks.append("MACD histogram falling below zero")
    elif macd_hist < 0.0 or (macd_line < macd_sig and macd_hist < prev_macd_hist):
        bear_score += 10
        bear_checks.append("MACD bearish momentum")

    # 5. Candle Close Confirmation (10 pts)
    if latest.close >= latest.open and (
        candle_range == 0.0 or (latest.close - latest.low) / candle_range >= 0.45
    ):
        bull_score += 10
        bull_checks.append("Bullish candle close confirmation")
    if latest.close <= latest.open and (
        candle_range == 0.0 or (latest.high - latest.close) / candle_range >= 0.45
    ):
        bear_score += 10
        bear_checks.append("Bearish candle close confirmation")

    # 6. Anti-Overextension Check (10 pts)
    if abs(price - ema_fast) <= 1.8 * effective_atr:
        bull_score += 10
        bear_score += 10
        bull_checks.append("Entry not overextended from fast EMA")
        bear_checks.append("Entry not overextended from fast EMA")

    return bull_score, tuple(bull_checks), bear_score, tuple(bear_checks)


def evaluate_signal(candles: list[Candle], config: BotConfig) -> SignalResult:
    """Evaluate BUY/SELL/HOLD using high-confluence filters and ALWAYS compute SL/TP1/TP2."""
    min_required = _min_candles_required(config)
    if len(candles) < min_required:
        raise ValueError(
            f"Need at least {min_required} candles to evaluate signal, got {len(candles)}."
        )

    closes = [candle.close for candle in candles]
    ema_fast_series = calculate_ema(closes, config.ema_fast_period)
    ema_slow_series = calculate_ema(closes, config.ema_slow_period)
    ema_trend_series = calculate_ema(closes, config.ema_trend_period)
    rsi_series = calculate_rsi(closes, config.rsi_period)
    atr_series = calculate_atr(candles, config.atr_period)
    macd_line_s, macd_sig_s, macd_hist_s = calculate_macd(
        closes,
        fast=config.macd_fast_period,
        slow=config.macd_slow_period,
        signal=config.macd_signal_period,
    )
    adx_s, plus_di_s, minus_di_s = calculate_adx(candles, period=config.adx_period)

    latest = candles[-1]
    price = latest.close
    ema_fast = ema_fast_series[-1]
    ema_slow = ema_slow_series[-1]
    ema_trend = ema_trend_series[-1]
    prev_ema_fast = ema_fast_series[-2]
    prev_ema_slow = ema_slow_series[-2]
    rsi = rsi_series[-1]
    atr = atr_series[-1]
    macd_line = macd_line_s[-1]
    macd_sig = macd_sig_s[-1]
    macd_hist = macd_hist_s[-1]
    prev_macd_hist = macd_hist_s[-2]
    adx = adx_s[-1]
    plus_di = plus_di_s[-1]
    minus_di = minus_di_s[-1]

    bullish_crossover = prev_ema_fast <= prev_ema_slow and ema_fast > ema_slow
    bearish_crossover = prev_ema_fast >= prev_ema_slow and ema_fast < ema_slow

    bull_score, bull_checks, bear_score, bear_checks = _score_confluence(
        latest=latest,
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        ema_trend=ema_trend,
        rsi=rsi,
        adx=adx,
        plus_di=plus_di,
        minus_di=minus_di,
        macd_line=macd_line,
        macd_sig=macd_sig,
        macd_hist=macd_hist,
        prev_macd_hist=prev_macd_hist,
        atr=atr,
        config=config,
    )

    buy_eligible = (
        ema_fast > ema_slow
        and price > ema_fast
        and price > ema_trend
        and config.rsi_buy_min <= rsi < config.rsi_overbought
        and adx >= config.adx_min
        and plus_di >= minus_di
        and bull_score >= config.min_confidence
    )
    sell_eligible = (
        ema_fast < ema_slow
        and price < ema_fast
        and price < ema_trend
        and config.rsi_oversold < rsi <= config.rsi_sell_max
        and adx >= config.adx_min
        and minus_di >= plus_di
        and bear_score >= config.min_confidence
    )

    if buy_eligible:
        sl, tp1, tp2 = _compute_sl_tp(candles, "BULLISH", atr, config)
        cross_note = "fresh bullish crossover" if bullish_crossover else "bullish trend continuation"
        return SignalResult(
            symbol=config.symbol,
            interval=config.candle_interval,
            action="BUY",
            bias="BULLISH",
            confidence=bull_score,
            price=price,
            candle_time=latest.timestamp,
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            ema_trend=ema_trend,
            rsi=rsi,
            adx=adx,
            plus_di=plus_di,
            minus_di=minus_di,
            macd_hist=macd_hist,
            atr=atr,
            stop_loss=sl,
            take_profit=tp1,
            take_profit_2=tp2,
            is_crossover=bullish_crossover,
            confluence_checks=bull_checks,
            reason=(
                f"High-confluence BUY ({bull_score}%): {cross_note}, ADX {adx:.1f}, "
                f"RSI {rsi:.1f}, and MACD confirming upside."
            ),
        )

    if sell_eligible:
        sl, tp1, tp2 = _compute_sl_tp(candles, "BEARISH", atr, config)
        cross_note = "fresh bearish crossover" if bearish_crossover else "bearish trend continuation"
        return SignalResult(
            symbol=config.symbol,
            interval=config.candle_interval,
            action="SELL",
            bias="BEARISH",
            confidence=bear_score,
            price=price,
            candle_time=latest.timestamp,
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            ema_trend=ema_trend,
            rsi=rsi,
            adx=adx,
            plus_di=plus_di,
            minus_di=minus_di,
            macd_hist=macd_hist,
            atr=atr,
            stop_loss=sl,
            take_profit=tp1,
            take_profit_2=tp2,
            is_crossover=bearish_crossover,
            confluence_checks=bear_checks,
            reason=(
                f"High-confluence SELL ({bear_score}%): {cross_note}, ADX {adx:.1f}, "
                f"RSI {rsi:.1f}, and MACD confirming downside."
            ),
        )

    bias = "BULLISH" if bull_score >= bear_score else "BEARISH"
    confidence = max(bull_score, bear_score)
    checks = bull_checks if bias == "BULLISH" else bear_checks
    sl, tp1, tp2 = _compute_sl_tp(candles, bias, atr, config)

    # Provide a specific, plain-English reason for waiting.
    if bias == "BULLISH":
        if rsi >= config.rsi_overbought:
            hold_reason = (
                f"Waiting (HOLD): Bullish bias ({confidence}%), but RSI {rsi:.1f} is overbought "
                f"(>= {config.rsi_overbought:g})."
            )
        elif adx < config.adx_min:
            hold_reason = (
                f"Waiting (HOLD): Market is ranging/choppy (ADX {adx:.1f} < {config.adx_min:g})."
            )
        elif price <= ema_trend:
            hold_reason = (
                f"Waiting (HOLD): Price {price:.2f} is still below macro EMA{config.ema_trend_period} "
                f"({ema_trend:.2f})."
            )
        elif price <= ema_fast:
            hold_reason = (
                f"Waiting (HOLD): Price {price:.2f} pulled back at/below EMA{config.ema_fast_period} "
                f"({ema_fast:.2f})."
            )
        elif ema_fast <= ema_slow:
            hold_reason = (
                f"Waiting (HOLD): EMA{config.ema_fast_period} has not crossed above "
                f"EMA{config.ema_slow_period} yet."
            )
        elif rsi < config.rsi_buy_min:
            hold_reason = (
                f"Waiting (HOLD): RSI {rsi:.1f} is below buy minimum ({config.rsi_buy_min:g})."
            )
        elif plus_di < minus_di:
            hold_reason = (
                f"Waiting (HOLD): Directional sellers still lead (+DI {plus_di:.1f} < -DI {minus_di:.1f})."
            )
        else:
            hold_reason = (
                f"Waiting (HOLD): Confluence {confidence}% is below required "
                f"{config.min_confidence}% threshold."
            )
    else:
        if rsi <= config.rsi_oversold:
            hold_reason = (
                f"Waiting (HOLD): Bearish bias ({confidence}%), but RSI {rsi:.1f} is oversold "
                f"(<= {config.rsi_oversold:g})."
            )
        elif adx < config.adx_min:
            hold_reason = (
                f"Waiting (HOLD): Market is ranging/choppy (ADX {adx:.1f} < {config.adx_min:g})."
            )
        elif price >= ema_trend:
            hold_reason = (
                f"Waiting (HOLD): Price {price:.2f} is still above macro EMA{config.ema_trend_period} "
                f"({ema_trend:.2f})."
            )
        elif price >= ema_fast:
            hold_reason = (
                f"Waiting (HOLD): Price {price:.2f} bounced at/above EMA{config.ema_fast_period} "
                f"({ema_fast:.2f})."
            )
        elif ema_fast >= ema_slow:
            hold_reason = (
                f"Waiting (HOLD): EMA{config.ema_fast_period} has not crossed below "
                f"EMA{config.ema_slow_period} yet."
            )
        elif rsi > config.rsi_sell_max:
            hold_reason = (
                f"Waiting (HOLD): RSI {rsi:.1f} is above sell maximum ({config.rsi_sell_max:g})."
            )
        elif minus_di < plus_di:
            hold_reason = (
                f"Waiting (HOLD): Directional buyers still lead (-DI {minus_di:.1f} < +DI {plus_di:.1f})."
            )
        else:
            hold_reason = (
                f"Waiting (HOLD): Confluence {confidence}% is below required "
                f"{config.min_confidence}% threshold."
            )

    return SignalResult(
        symbol=config.symbol,
        interval=config.candle_interval,
        action="HOLD",
        bias=bias,
        confidence=confidence,
        price=price,
        candle_time=latest.timestamp,
        ema_fast=ema_fast,
        ema_slow=ema_slow,
        ema_trend=ema_trend,
        rsi=rsi,
        adx=adx,
        plus_di=plus_di,
        minus_di=minus_di,
        macd_hist=macd_hist,
        atr=atr,
        stop_loss=sl,
        take_profit=tp1,
        take_profit_2=tp2,
        is_crossover=bullish_crossover or bearish_crossover,
        confluence_checks=checks,
        reason=hold_reason,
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


def evaluate_strategy_win_rate(
    candles: list[Candle],
    config: BotConfig,
    max_hold_bars: int = 24,
) -> StrategyStats:
    """Walk-forward backtest over recent candles simulating TP1 (breakeven runner) and SL."""
    min_required = _min_candles_required(config)
    if len(candles) <= min_required:
        return StrategyStats(
            total_signals=0,
            closed_signals=0,
            tp1_wins=0,
            tp2_wins=0,
            losses=0,
            open_signals=0,
            tp1_win_rate=0.0,
            tp2_win_rate=0.0,
            evaluated_candles=len(candles),
        )

    tracker = SignalAlertTracker()
    total_signals = 0
    tp1_wins = 0
    tp2_wins = 0
    losses = 0
    open_signals = 0

    for idx in range(min_required, len(candles)):
        result = evaluate_signal(candles[:idx], config)
        if not tracker.should_alert(result):
            continue

        total_signals += 1
        future_bars = candles[idx : min(len(candles), idx + max_hold_bars)]
        if not future_bars:
            open_signals += 1
            continue

        hit_tp1 = False
        hit_tp2 = False
        hit_sl = False
        entry_price = result.price

        for bar in future_bars:
            if result.action == "BUY":
                if not hit_tp1:
                    # Conservative tie-break: if one candle hits both SL and TP1, count SL first.
                    if bar.low <= result.stop_loss:
                        hit_sl = True
                        break
                    if bar.high >= result.take_profit:
                        hit_tp1 = True
                        if bar.high >= result.take_profit_2:
                            hit_tp2 = True
                            break
                else:
                    if bar.low <= entry_price:
                        break
                    if bar.high >= result.take_profit_2:
                        hit_tp2 = True
                        break
            else:
                if not hit_tp1:
                    if bar.high >= result.stop_loss:
                        hit_sl = True
                        break
                    if bar.low <= result.take_profit:
                        hit_tp1 = True
                        if bar.low <= result.take_profit_2:
                            hit_tp2 = True
                            break
                else:
                    if bar.high >= entry_price:
                        break
                    if bar.low <= result.take_profit_2:
                        hit_tp2 = True
                        break

        if hit_tp1:
            tp1_wins += 1
            if hit_tp2:
                tp2_wins += 1
        elif hit_sl:
            losses += 1
        else:
            open_signals += 1

    closed = tp1_wins + losses
    tp1_rate = round((tp1_wins / closed) * 100.0, 1) if closed > 0 else 0.0
    tp2_rate = round((tp2_wins / closed) * 100.0, 1) if closed > 0 else 0.0

    return StrategyStats(
        total_signals=total_signals,
        closed_signals=closed,
        tp1_wins=tp1_wins,
        tp2_wins=tp2_wins,
        losses=losses,
        open_signals=open_signals,
        tp1_win_rate=tp1_rate,
        tp2_win_rate=tp2_rate,
        evaluated_candles=len(candles),
    )
