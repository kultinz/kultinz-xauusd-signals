"""HTML-safe Telegram message formatters for high-confluence alerts, stats, and onboarding."""

from __future__ import annotations

from datetime import datetime, timezone
import html

from app.config import BotConfig
from app.market_hours import MarketStatus
from app.signals import SignalResult, StrategyStats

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


def _fmt_delta(target: float, entry: float) -> str:
    diff = target - entry
    sign = "+" if diff >= 0 else "-"
    return f"{sign}${abs(diff):.2f}"


def format_signal_message(
    result: SignalResult,
    config: BotConfig,
    heading_prefix: str = "Signal Alert",
    market_status: MarketStatus | None = None,
) -> str:
    """Format a signal result into HTML — ALWAYS showing Entry, SL, TP1, and TP2."""
    emoji = _ACTION_EMOJI.get(result.action, "⚪")
    symbol = html.escape(result.symbol)
    interval = html.escape(result.interval)
    prefix = html.escape(heading_prefix)
    action_label = "HOLD (WAIT)" if result.action == "HOLD" else html.escape(result.action)
    bias = html.escape(result.bias)
    reason = html.escape(result.reason)

    if result.action == "HOLD":
        confidence_line = (
            f"<b>Bias:</b> {bias} • <b>Confluence Confidence:</b> "
            f"<code>{result.confidence}%</code> (needs {config.min_confidence}%+)"
        )
        levels_header = f"<b>Reference Levels ({bias} Bias — wait for BUY/SELL alert):</b>"
    else:
        confidence_line = (
            f"🔥 <b>Confluence Confidence:</b> <code>{result.confidence}%</code>"
        )
        levels_header = "<b>Trade Levels:</b>"

    sl_delta = _fmt_delta(result.stop_loss, result.price)
    tp1_delta = _fmt_delta(result.take_profit, result.price)
    tp2_delta = _fmt_delta(result.take_profit_2, result.price)

    lines = [
        f"{emoji} <b>{prefix}: {action_label} — {symbol} ({interval})</b>",
        confidence_line,
    ]
    if market_status is not None and not market_status.is_open:
        reopen_part = (
            f" • <b>Reopens:</b> {_fmt_utc(market_status.next_open_utc)}"
            if market_status.next_open_utc is not None
            else ""
        )
        lines.extend(
            [
                f"⏸ <b>Market Closed:</b> {html.escape(market_status.reason)}{reopen_part}",
                "<i>Last closing snapshot — automatic push signals are paused until market opens.</i>",
            ]
        )
    lines.extend(
        [
            "",
            levels_header,
        f"• <b>Entry Price:</b> <code>{result.price:.2f}</code>",
        (
            f"• <b>Stop Loss (SL):</b> <code>{result.stop_loss:.2f}</code> "
            f"({sl_delta})"
        ),
        (
            f"• <b>Take Profit 1 (TP1 — High Prob):</b> "
            f"<code>{result.take_profit:.2f}</code> ({tp1_delta})"
        ),
        (
            f"• <b>Take Profit 2 (TP2 — Runner):</b> "
            f"<code>{result.take_profit_2:.2f}</code> ({tp2_delta})"
        ),
        "",
        f"<b>Candle Time:</b> {_fmt_utc(result.candle_time)}",
        (
            f"<b>EMA {config.ema_fast_period}/{config.ema_slow_period}/{config.ema_trend_period}:</b> "
            f"<code>{result.ema_fast:.2f}</code> / "
            f"<code>{result.ema_slow:.2f}</code> / "
            f"<code>{result.ema_trend:.2f}</code>"
        ),
        (
            f"<b>RSI ({config.rsi_period}):</b> <code>{result.rsi:.1f}</code> • "
            f"<b>ADX ({config.adx_period}):</b> <code>{result.adx:.1f}</code> "
            f"(+{result.plus_di:.1f}/-{result.minus_di:.1f})"
        ),
        (
            f"<b>MACD Hist:</b> <code>{result.macd_hist:+.3f}</code> • "
            f"<b>ATR ({config.atr_period}):</b> <code>{result.atr:.2f}</code>"
        ),
        ]
    )

    if result.confluence_checks:
        lines.append("")
        lines.append("<b>Checks Passed:</b>")
        for check in result.confluence_checks[:5]:
            lines.append(f"✓ {html.escape(check)}")

    lines.extend(
        [
            "",
            f"<b>Reason:</b> {reason}",
            "💡 <i>Risk Tip: Move SL to Entry (breakeven) once TP1 hits to protect your trade.</i>",
            "",
            "<i>Alert only — does not execute trades / not financial advice.</i>",
        ]
    )
    return "\n".join(lines)


def format_win_rate_message(stats: StrategyStats, config: BotConfig) -> str:
    """Format walk-forward historical win-rate statistics for Telegram."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)

    if stats.closed_signals == 0:
        summary_lines = [
            "Not enough closed signals inside the current candle window yet.",
            f"• <b>Signals Found:</b> {stats.total_signals} ({stats.open_signals} still open)",
        ]
    else:
        summary_lines = [
            f"• <b>TP1 Win Rate (Primary):</b> <code>{stats.tp1_win_rate:.1f}%</code> "
            f"({stats.tp1_wins}W / {stats.losses}L)",
            f"• <b>TP2 Runner Hit Rate:</b> <code>{stats.tp2_win_rate:.1f}%</code> "
            f"({stats.tp2_wins} / {stats.closed_signals} closed)",
            f"• <b>Open Signals:</b> {stats.open_signals} (Total triggered: {stats.total_signals})",
        ]

    lines = [
        f"📈 <b>{symbol} ({interval}) Strategy Win Rate</b>",
        f"<i>Walk-forward check on last {stats.evaluated_candles} candles</i>",
        "",
        *summary_lines,
        "",
        "<b>How This Strategy Targets High Accuracy:</b>",
        (
            f"• Only fires when EMA {config.ema_fast_period}/{config.ema_slow_period}/{config.ema_trend_period}, "
            f"ADX ≥ {config.adx_min:g}, RSI, MACD & candle close align ({config.min_confidence}%+ score)"
        ),
        (
            f"• Conservative TP1 (<code>{config.atr_tp1_multiplier:g}× ATR</code>) locks wins early; "
            f"SL moves to Entry for TP2 (<code>{config.atr_tp2_multiplier:g}× ATR</code>)"
        ),
        "",
        "<i>Historical simulation on recent market candles — future win rates are never guaranteed. "
        "Always manage your risk and never risk more than you can afford to lose.</i>",
    ]
    return "\n".join(lines)


def format_status_message(
    config: BotConfig,
    started_at: datetime,
    now: datetime,
    last_checked_at: datetime | None,
    last_result: SignalResult | None,
    alerts_sent: int,
    next_check_in_seconds: int | None = None,
    alerts_enabled: bool = True,
    market_status: MarketStatus | None = None,
) -> str:
    """Format runtime health and latest signal summary for /status."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)

    if last_result is not None:
        emoji = _ACTION_EMOJI.get(last_result.action, "⚪")
        last_summary = (
            f"{emoji} {html.escape(last_result.action)} ({last_result.confidence}%) @ "
            f"<code>{last_result.price:.2f}</code> | SL <code>{last_result.stop_loss:.2f}</code> | "
            f"TP1 <code>{last_result.take_profit:.2f}</code>"
        )
    else:
        last_summary = "No check completed yet"

    if market_status is None or market_status.is_open:
        market_hours_text = "🟢 OPEN"
        next_check_text = (
            f"in {max(0, int(next_check_in_seconds))}s"
            if next_check_in_seconds is not None
            else "Pending"
        )
    else:
        reason = html.escape(market_status.reason)
        opens_suffix = (
            f" (opens {_fmt_utc(market_status.next_open_utc)})"
            if market_status.next_open_utc is not None
            else ""
        )
        market_hours_text = f"⏸ CLOSED — {reason}{opens_suffix}"
        if config.respect_market_hours:
            next_check_text = (
                f"Paused until market opens ({_fmt_utc(market_status.next_open_utc)})"
                if market_status.next_open_utc is not None
                else "Paused while market closed"
            )
        else:
            next_check_text = (
                f"in {max(0, int(next_check_in_seconds))}s"
                if next_check_in_seconds is not None
                else "Pending"
            )

    alerts_state = "🔔 ON" if alerts_enabled else "🔕 PAUSED"

    lines = [
        f"📊 <b>{symbol} Signal Bot Status</b>",
        "",
        f"<b>Pair / Timeframe:</b> {symbol} ({interval})",
        f"<b>Market Hours:</b> {market_hours_text}",
        f"<b>Your Push Alerts:</b> {alerts_state}",
        f"<b>Check Interval:</b> every {config.check_interval_seconds}s",
        f"<b>Uptime:</b> {_fmt_uptime(started_at, now)}",
        f"<b>Alerts Sent:</b> {alerts_sent}",
        f"<b>Last Check:</b> {_fmt_utc(last_checked_at)}",
        f"<b>Last Signal:</b> {last_summary}",
        f"<b>Next Scheduled Check:</b> {next_check_text}",
    ]
    return "\n".join(lines)


def format_help_message(config: BotConfig) -> str:
    """Format button/command guide and active high-confluence strategy settings."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)
    return "\n".join(
        [
            f"🤖 <b>{symbol} Signal Bot ({interval})</b>",
            "",
            "<b>Tap the buttons below (no commands to memorize!):</b>",
            "• <b>📊 Latest Signal</b> (<code>/signal</code>) — Price, SL, TP1 & TP2 now",
            "• <b>📈 Win Rate</b> (<code>/winrate</code>) — Recent historical accuracy stats",
            "• <b>🔔 Alerts ON/OFF</b> (<code>/mute</code> / <code>/unmute</code>) — Pause or resume alerts",
            "• <b>⚙️ Bot Status</b> (<code>/status</code>) — Uptime & last check",
            "• <b>❓ Help & Guide</b> (<code>/help</code>) — Show this guide",
            "",
            "<b>Active High-Confluence Strategy:</b>",
            f"• EMA {config.ema_fast_period}/{config.ema_slow_period}/{config.ema_trend_period} trend stack",
            (
                f"• ADX({config.adx_period}) ≥ {config.adx_min:g} trend filter + "
                f"RSI({config.rsi_period}) + MACD({config.macd_fast_period}/{config.macd_slow_period}/{config.macd_signal_period})"
            ),
            f"• Minimum confidence: <code>{config.min_confidence}%</code> for push alerts",
            (
                f"• Always shows SL ({config.atr_sl_multiplier:g}× ATR + swing), "
                f"TP1 ({config.atr_tp1_multiplier:g}× ATR), and TP2 ({config.atr_tp2_multiplier:g}× ATR)"
            ),
            "",
            "<i>Alert only — does not execute trades / not financial advice. "
            "No strategy can guarantee 80–90% future wins in every market condition.</i>",
        ]
    )


def format_startup_message(
    config: BotConfig,
    market_status: MarketStatus | None = None,
) -> str:
    """Format bot startup announcement."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)
    lines = [
        f"✅ <b>{symbol} Signal Bot is Online</b>",
        (
            f"Monitoring {symbol} ({interval}) every {config.check_interval_seconds}s "
            f"with EMA {config.ema_fast_period}/{config.ema_slow_period}/{config.ema_trend_period} "
            f"+ ADX({config.adx_period}) + RSI({config.rsi_period}) + MACD."
        ),
        "Every signal always includes <b>Stop Loss</b>, <b>TP1</b>, and <b>TP2</b>.",
    ]
    if market_status is not None and not market_status.is_open and config.respect_market_hours:
        reopen = (
            f" Automatic alerts will resume at <b>{_fmt_utc(market_status.next_open_utc)}</b>."
            if market_status.next_open_utc is not None
            else ""
        )
        lines.append(
            f"⏸ Market is currently closed ({html.escape(market_status.reason)}).{reopen}"
        )
    lines.append("Tap the menu buttons below anytime!")
    return "\n".join(lines)


def format_welcome_test_message(config: BotConfig, bot_username: str = "") -> str:
    """Format friendly verification message sent when a user connects their own bot."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)
    handle = f" (@{html.escape(bot_username)})" if bot_username else ""
    return "\n".join(
        [
            f"🎉 <b>Connected Successfully!</b>{handle}",
            "",
            f"Your personal {symbol} ({interval}) Signal Bot is now linked to this chat.",
            "• You will receive automatic <b>BUY / SELL</b> alerts with <b>SL, TP1, and TP2</b>.",
            "• Use the buttons at the bottom of Telegram anytime — no coding needed!",
            "",
            "<i>Alert only — does not place trades or guarantee future win rates.</i>",
        ]
    )


def format_private_access_denied_message(
    config: BotConfig,
    chat_id: str,
    can_request: bool = True,
) -> str:
    """Format message shown to unapproved private users opening a private bot."""
    symbol = html.escape(config.symbol)
    safe_chat_id = html.escape(str(chat_id))
    action_line = (
        "Tap <b>🙋 Request Access</b> below to ask the bot owner to approve you, "
        "or send them your Chat ID above."
        if can_request
        else "Share your Chat ID above with the bot owner so they can add you to the approved list."
    )
    return "\n".join(
        [
            f"🔒 <b>Private {symbol} Signal Bot</b>",
            "",
            "This bot is restricted to approved members only.",
            f"Your Telegram Chat ID: <code>{safe_chat_id}</code>",
            "",
            action_line,
        ]
    )


def format_access_request_admin_message(
    chat_id: str,
    display_name: str,
    username: str = "",
) -> str:
    """Format notification sent to the admin when someone taps Request Access."""
    safe_name = html.escape(display_name.strip() or "Telegram User")
    safe_chat_id = html.escape(str(chat_id))
    lines = [
        "🔔 <b>New Bot Access Request</b>",
        "",
        f"<b>Name:</b> {safe_name}",
    ]
    if username.strip():
        clean_user = username.strip().lstrip("@")
        lines.append(f"<b>Username:</b> @{html.escape(clean_user)}")
    lines.extend(
        [
            f"<b>Chat ID:</b> <code>{safe_chat_id}</code>",
            "",
            "Tap a button below to give or deny access immediately:",
        ]
    )
    return "\n".join(lines)


def format_users_list_message(
    users: list[dict[str, object]],
    admin_chat_id: str,
    env_chat_ids: tuple[str, ...] = (),
) -> str:
    """Format approved user roster and admin management commands for /users."""
    lines = [
        f"👥 <b>Approved Bot Users ({len(users)})</b>",
        "",
    ]
    if not users:
        lines.append("No approved users found.")
    else:
        for user in users:
            cid = str(user.get("chat_id", ""))
            label = html.escape(str(user.get("label") or f"Chat {cid}"))
            alerts_on = bool(user.get("alerts_enabled", True))
            bell = "🔔" if alerts_on else "🔕"
            tags: list[str] = []
            if cid == str(admin_chat_id):
                tags.append("👑 Admin")
            if cid in env_chat_ids:
                tags.append(".env")
            tag_suffix = f" [{' • '.join(tags)}]" if tags else ""
            lines.append(f"{bell} <b>{label}</b> — <code>{html.escape(cid)}</code>{tag_suffix}")

    lines.extend(
        [
            "",
            "<b>Quick Commands:</b>",
            "• <code>/allow 123456789 Name</code> — Approve a specific person",
            "• <code>/revoke 123456789</code> — Remove a person (or tap Remove below)",
            "• <b>📢 Send to All</b> (or <code>/broadcast Your message</code>) — Message all users",
            "• <code>/dm 123456789 Your message</code> — Message one user",
            "",
            "<i>Anyone else who taps START on your bot can tap Request Access for 1-tap approval.</i>",
        ]
    )
    return "\n".join(lines)


def format_admin_broadcast_message(config: BotConfig, body: str) -> str:
    """Format an HTML-safe admin announcement sent to all approved users."""
    symbol = html.escape(config.symbol)
    safe_body = html.escape(body.strip())
    return f"📢 <b>{symbol} Bot Announcement</b>\n\n{safe_body}"


def format_admin_direct_message(config: BotConfig, body: str) -> str:
    """Format an HTML-safe direct message from the bot admin to one approved user."""
    symbol = html.escape(config.symbol)
    safe_body = html.escape(body.strip())
    return f"📩 <b>Message from {symbol} Bot Admin</b>\n\n{safe_body}"
