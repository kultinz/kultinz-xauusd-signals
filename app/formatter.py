"""HTML-safe Telegram message formatters for alerts and bot commands."""

from __future__ import annotations

from datetime import datetime, timezone
import html

from app.config import BotConfig
from app.signals import SignalResult

_ACTION_EMOJI = {
    "BUY": "🟢",
    "SELL": "🔴",
    "HOLD": "⚪",
}


def _fmt_utc(ts: datetime | None) -> str:
    if ts is None:
        return "Never"
    utc_ts = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc)
    return utc_ts.strftime("%Y-%m-%d %H:%M UTC")


def _fmt_uptime(started_at: datetime, now: datetime) -> str:
    total_seconds = max(0, int((now - started_at).total_seconds()))
    days, rem = divmod(total_seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{seconds}s")
    return " ".join(parts)


def format_signal_message(
    result: SignalResult,
    config: BotConfig,
    heading_prefix: str = "Signal Alert",
) -> str:
    """Format a signal result into an HTML Telegram message."""
    emoji = _ACTION_EMOJI.get(result.action, "⚪")
    symbol = html.escape(result.symbol)
    interval = html.escape(result.interval)
    prefix = html.escape(heading_prefix)
    action = html.escape(result.action)
    reason = html.escape(result.reason)

    lines = [
        f"{emoji} <b>{prefix}: {action} — {symbol} ({interval})</b>",
        "",
        f"<b>Price:</b> <code>{result.price:.2f}</code>",
        f"<b>Candle Time:</b> {_fmt_utc(result.candle_time)}",
        (
            f"<b>EMA {config.ema_fast_period}/{config.ema_slow_period}:</b> "
            f"<code>{result.ema_fast:.2f}</code> / <code>{result.ema_slow:.2f}</code>"
        ),
        f"<b>RSI ({config.rsi_period}):</b> <code>{result.rsi:.1f}</code>",
        f"<b>ATR ({config.atr_period}):</b> <code>{result.atr:.2f}</code>",
    ]

    if result.stop_loss is not None and result.take_profit is not None:
        lines.extend(
            [
                "",
                (
                    f"<b>Ref Stop Loss ({config.atr_sl_multiplier:g}× ATR):</b> "
                    f"<code>{result.stop_loss:.2f}</code>"
                ),
                (
                    f"<b>Ref Take Profit ({config.atr_tp_multiplier:g}× ATR):</b> "
                    f"<code>{result.take_profit:.2f}</code>"
                ),
            ]
        )

    lines.extend(
        [
            "",
            f"<b>Reason:</b> {reason}",
            "",
            "<i>Alert only — does not execute trades / not financial advice.</i>",
        ]
    )
    return "\n".join(lines)


def format_status_message(
    config: BotConfig,
    started_at: datetime,
    now: datetime,
    last_checked_at: datetime | None,
    last_result: SignalResult | None,
    alerts_sent: int,
    next_check_in_seconds: int | None = None,
) -> str:
    """Format runtime health and latest signal summary for /status."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)

    if last_result is not None:
        emoji = _ACTION_EMOJI.get(last_result.action, "⚪")
        last_summary = (
            f"{emoji} {html.escape(last_result.action)} @ "
            f"<code>{last_result.price:.2f}</code> (RSI <code>{last_result.rsi:.1f}</code>)"
        )
    else:
        last_summary = "No check completed yet"

    next_check_text = (
        f"in {max(0, int(next_check_in_seconds))}s"
        if next_check_in_seconds is not None
        else "Pending"
    )

    lines = [
        f"📊 <b>{symbol} Signal Bot Status</b>",
        "",
        f"<b>Pair / Timeframe:</b> {symbol} ({interval})",
        f"<b>Check Interval:</b> every {config.check_interval_seconds}s",
        f"<b>Uptime:</b> {_fmt_uptime(started_at, now)}",
        f"<b>Alerts Sent:</b> {alerts_sent}",
        f"<b>Last Check:</b> {_fmt_utc(last_checked_at)}",
        f"<b>Last Signal:</b> {last_summary}",
        f"<b>Next Scheduled Check:</b> {next_check_text}",
    ]
    return "\n".join(lines)


def format_help_message(config: BotConfig) -> str:
    """Format command guide and active strategy settings for /help and /start."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)
    return "\n".join(
        [
            f"🤖 <b>{symbol} Signal Bot ({interval})</b>",
            "",
            "<b>Commands:</b>",
            "• /signal — Evaluate the latest market signal now",
            "• /price — Alias for /signal",
            "• /status — Show bot uptime, last check, and alerts sent",
            "• /help — Show this help message",
            "",
            "<b>Active Strategy:</b>",
            f"• EMA {config.ema_fast_period}/{config.ema_slow_period} trend alignment",
            (
                f"• RSI({config.rsi_period}) filter: "
                f"BUY {config.rsi_buy_min:g}–{config.rsi_overbought:g}, "
                f"SELL {config.rsi_oversold:g}–{config.rsi_sell_max:g}"
            ),
            (
                f"• ATR({config.atr_period}) levels: "
                f"SL {config.atr_sl_multiplier:g}×, TP {config.atr_tp_multiplier:g}×"
            ),
            "• Push alerts trigger only on new BUY/SELL waves (no HOLD spam).",
            "",
            "<i>Alert only — does not execute trades / not financial advice.</i>",
        ]
    )


def format_startup_message(config: BotConfig) -> str:
    """Format bot startup announcement."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)
    return "\n".join(
        [
            f"✅ <b>{symbol} Signal Bot is Online</b>",
            (
                f"Monitoring {symbol} ({interval}) every {config.check_interval_seconds}s "
                f"with EMA {config.ema_fast_period}/{config.ema_slow_period} + "
                f"RSI({config.rsi_period}) + ATR({config.atr_period})."
            ),
            "Send /signal for the latest read or /help for commands.",
        ]
    )
