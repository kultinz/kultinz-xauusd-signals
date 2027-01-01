"""HTML-safe Telegram message formatters for high-confluence alerts, stats, and onboarding."""

from __future__ import annotations

from datetime import datetime, timezone
import html

from app.config import BotConfig
from app.lot_calculator import LotCalculation
from app.market_hours import MarketStatus, SessionStatus
from app.news_filter import NewsStatus
from app.signals import PerformanceRecap, RecapWindowStats, SignalResult, StrategyStats
from app.state_store import ActiveTrade, TradeFollowUpEvent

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

    if result.htf_trend and result.htf_trend != "N/A":
        lines.append(
            f"<b>1h Higher-Timeframe Trend:</b> <code>{html.escape(result.htf_trend)}</code>"
        )

    if result.confluence_checks:
        lines.append("")
        lines.append("<b>Checks Passed:</b>")
        for check in result.confluence_checks[:6]:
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
    session_status: SessionStatus | None = None,
    news_status: NewsStatus | None = None,
    active_trade: ActiveTrade | None = None,
    live_outcomes: tuple[int, int, int] | None = None,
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
    ]
    if session_status is not None:
        if session_status.in_session:
            lines.append(f"<b>Trading Session:</b> 🟢 {html.escape(session_status.label)}")
        else:
            next_sess = (
                f" (resumes {_fmt_utc(session_status.next_session_start_utc)})"
                if session_status.next_session_start_utc is not None
                else ""
            )
            lines.append(f"<b>Trading Session:</b> ⏸ {html.escape(session_status.label)}{next_sess}")
    if news_status is not None:
        if news_status.is_blackout:
            until_part = (
                f" (until {_fmt_utc(news_status.ends_at_utc)})"
                if news_status.ends_at_utc is not None
                else ""
            )
            lines.append(f"<b>News Filter:</b> ⛔ {html.escape(news_status.reason)}{until_part}")
        else:
            lines.append("<b>News Filter:</b> 🟢 Clear")
    if active_trade is not None and active_trade.status == "OPEN":
        tp_state = "TP1 hit • SL at BE" if active_trade.tp1_hit else f"TP1 {active_trade.take_profit:.2f}"
        lines.append(
            f"<b>Open Trade:</b> {html.escape(active_trade.direction)} @ "
            f"<code>{active_trade.entry_price:.2f}</code> ({tp_state})"
        )
    if live_outcomes is not None and sum(live_outcomes) > 0:
        tp1_w, tp2_w, sl_l = live_outcomes
        lines.append(f"<b>Tracked Follow-Ups:</b> {tp1_w} TP1 ({tp2_w} TP2) / {sl_l} SL")

    lines.extend(
        [
            f"<b>Your Push Alerts:</b> {alerts_state}",
            f"<b>Check Interval:</b> every {config.check_interval_seconds}s",
            f"<b>Uptime:</b> {_fmt_uptime(started_at, now)}",
            f"<b>Alerts Sent:</b> {alerts_sent}",
            f"<b>Last Check:</b> {_fmt_utc(last_checked_at)}",
            f"<b>Last Signal:</b> {last_summary}",
            f"<b>Next Scheduled Check:</b> {next_check_text}",
        ]
    )
    return "\n".join(lines)


def format_help_message(config: BotConfig) -> str:
    """Format button/command guide and active high-confluence strategy settings."""
    symbol = html.escape(config.symbol)
    interval = html.escape(config.candle_interval)
    htf_line = (
        f"• 1h higher-timeframe EMA{config.htf_ema_fast_period}/{config.htf_ema_slow_period} trend confirmation"
        if config.enable_htf_confirmation
        else "• 1h trend confirmation: optional (disabled)"
    )
    session_line = (
        f"• Active session filter: {config.session_start_hour_utc:02d}:00–{config.session_end_hour_utc:02d}:00 UTC"
        if config.enable_session_filter
        else "• Active session filter: 24h"
    )
    return "\n".join(
        [
            f"🤖 <b>{symbol} Signal Bot ({interval})</b>",
            "",
            "<b>Tap the buttons below (no commands to memorize!):</b>",
            "• <b>📊 Latest Signal</b> (<code>/signal</code>) — Price, SL, TP1 & TP2 now",
            "• <b>📈 Win Rate</b> (<code>/winrate</code>) — Recent historical accuracy stats",
            "• <b>📋 Recap</b> (<code>/recap</code>, <code>/daily</code>, <code>/weekly</code>) — Daily & weekly summary",
            "• <b>🧮 Lot Size</b> (<code>/lot 500 1</code>) — Safe position size calculator",
            "• <b>📰 News Filter</b> (<code>/news</code>) — High-impact USD news & session status",
            "• <b>🔔 Alerts ON/OFF</b> (<code>/mute</code> / <code>/unmute</code>) — Pause or resume alerts",
            "• <b>⚙️ Bot Status</b> (<code>/status</code>) — Uptime, open trade & last check",
            "• <b>❓ Help & Guide</b> (<code>/help</code>) — Show this guide",
            "",
            "<b>Active High-Confluence Strategy & Protections:</b>",
            f"• EMA {config.ema_fast_period}/{config.ema_slow_period}/{config.ema_trend_period} trend stack",
            (
                f"• ADX({config.adx_period}) ≥ {config.adx_min:g} trend filter + "
                f"RSI({config.rsi_period}) + MACD({config.macd_fast_period}/{config.macd_slow_period}/{config.macd_signal_period})"
            ),
            htf_line,
            session_line,
            "• Automatic TP1/TP2/Breakeven/SL follow-up alerts saved across restarts",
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


def _format_recap_section(title: str, stats: RecapWindowStats, is_gold: bool) -> list[str]:
    if stats.total_signals == 0:
        return [
            f"<b>{title}</b> ({html.escape(stats.label)})",
            "• No signals triggered in this window.",
        ]

    sign = "+" if stats.net_tp1_points >= 0 else "-"
    move_abs = abs(stats.net_tp1_points)
    unit_suffix = "/oz" if is_gold else " pts"
    lot_note = f" ({sign}${move_abs:.2f} on 0.01 lot)" if is_gold else ""
    return [
        f"<b>{title}</b> ({html.escape(stats.label)})",
        f"• <b>Signals Triggered:</b> {stats.total_signals} ({stats.buy_signals} BUY / {stats.sell_signals} SELL)",
        (
            f"• <b>TP1 Win Rate:</b> <code>{stats.tp1_win_rate:.1f}%</code> "
            f"({stats.tp1_wins}W / {stats.losses}L, {stats.open_signals} open)"
        ),
        f"• <b>TP2 Runner Hits:</b> {stats.tp2_wins} / {stats.closed_signals} closed",
        f"• <b>Net Move (TP1 vs SL):</b> <code>{sign}${move_abs:.2f}{unit_suffix}</code>{lot_note}",
    ]


def format_performance_recap_message(
    recap: PerformanceRecap,
    config: BotConfig,
    mode: str = "full",
    market_status: MarketStatus | None = None,
) -> str:
    """Format a daily/weekly walk-forward performance recap for Telegram."""
    symbol = html.escape(recap.symbol)
    interval = html.escape(recap.interval)
    is_gold = recap.symbol.strip().upper().startswith("XAU")

    if mode == "daily":
        header = f"📋 <b>{symbol} ({interval}) Daily Close Recap</b>"
    elif mode == "weekly":
        header = f"🏆 <b>{symbol} ({interval}) Weekly Performance Recap</b>"
    else:
        header = f"📋 <b>{symbol} ({interval}) Performance Recap</b>"

    lines = [
        header,
        f"<i>Latest Price:</i> <code>{recap.latest_price:.2f}</code> • <i>Candle:</i> {_fmt_utc(recap.latest_candle_time)}",
    ]
    if market_status is not None and not market_status.is_open:
        reopen = (
            f" • <b>Reopens:</b> {_fmt_utc(market_status.next_open_utc)}"
            if market_status.next_open_utc is not None
            else ""
        )
        lines.append(f"⏸ <b>Market Closed:</b> {html.escape(market_status.reason)}{reopen}")

    daily_lines = _format_recap_section("Daily Summary", recap.daily, is_gold)
    weekly_lines = _format_recap_section("Weekly Summary", recap.weekly, is_gold)

    lines.append("")
    if mode == "weekly":
        lines.extend(weekly_lines)
        lines.append("")
        lines.extend(daily_lines)
    else:
        lines.extend(daily_lines)
        lines.append("")
        lines.extend(weekly_lines)

    lines.extend(
        [
            "",
            f"<i>Simulated walk-forward across {recap.evaluated_candles} candles (conservative SL-first tie-break). "
            "Not financial advice — past performance never guarantees future results.</i>",
        ]
    )
    return "\n".join(lines)


def format_lot_calculation_message(calc: LotCalculation, config: BotConfig) -> str:
    """Format beginner-friendly position / lot size calculator output."""
    symbol = html.escape(calc.symbol)
    lines = [
        f"🧮 <b>{symbol} Safe Lot Size Calculator</b>",
        "",
        f"• <b>Account Balance:</b> <code>${calc.balance:,.2f}</code>",
        (
            f"• <b>Target Risk:</b> <code>{calc.risk_pct:g}%</code> "
            f"(<code>${calc.target_risk_amount:,.2f}</code> max loss)"
        ),
    ]

    if calc.entry_price is not None and calc.stop_loss_price is not None:
        action_note = f" ({html.escape(calc.signal_action)})" if calc.signal_action else ""
        lines.append(
            f"• <b>Setup{action_note}:</b> Entry <code>{calc.entry_price:.2f}</code> → "
            f"SL <code>{calc.stop_loss_price:.2f}</code> (<code>${calc.sl_distance:.2f}</code> distance)"
        )
    elif calc.entry_price is not None:
        lines.append(
            f"• <b>Custom SL Distance:</b> <code>${calc.sl_distance:.2f}</code> "
            f"(live price <code>{calc.entry_price:.2f}</code>)"
        )
    else:
        lines.append(f"• <b>Custom SL Distance:</b> <code>${calc.sl_distance:.2f}</code>")

    lines.extend(
        [
            "",
            (
                f"✅ <b>Recommended Lot Size:</b> <code>{calc.recommended_lots:.2f} lots</code> "
                f"<i>(1.00 lot = {calc.contract_size:g} units)</i>"
            ),
            (
                f"• <b>Risk if SL Hits:</b> <code>-${calc.actual_risk_amount:,.2f}</code> "
                f"(<code>{calc.actual_risk_pct:.2f}%</code> of balance)"
            ),
        ]
    )

    if calc.tp1_profit_amount is not None and calc.tp1_price is not None:
        lines.append(
            f"• <b>Profit at TP1 (<code>{calc.tp1_price:.2f}</code>):</b> "
            f"<code>+${calc.tp1_profit_amount:,.2f}</code>"
        )
    if calc.tp2_profit_amount is not None and calc.tp2_price is not None:
        lines.append(
            f"• <b>Profit at TP2 (<code>{calc.tp2_price:.2f}</code>):</b> "
            f"<code>+${calc.tp2_profit_amount:,.2f}</code>"
        )

    if calc.below_min_lot:
        lines.extend(
            [
                "",
                (
                    f"⚠️ <b>Small-Account Warning:</b> Standard broker minimum is <code>0.01 lot</code>, "
                    f"which risks <b>${calc.actual_risk_amount:,.2f} ({calc.actual_risk_pct:.1f}% of your balance)</b> "
                    f"instead of {calc.risk_pct:g}%."
                ),
                (
                    f"💡 <b>Cent Account Option:</b> Use <code>{calc.cent_lots:.2f} cent lots</code> "
                    "(or widen balance / lower SL distance) to stay within your target risk."
                ),
            ]
        )

    lines.extend(
        [
            "",
            "<i>Tap a Balance or Risk % button below to recalculate instantly, "
            "or send <code>/lot 350 1.5</code> (or <code>/lot 500 1 4.50</code>) for custom numbers.</i>",
            "<i>Estimate only — broker contract sizes and spreads may vary / not financial advice.</i>",
        ]
    )
    return "\n".join(lines)


def format_trade_followup_message(event: TradeFollowUpEvent, config: BotConfig) -> str:
    """Format an automatic TP1, TP2, breakeven, or stop-loss hit follow-up alert."""
    trade = event.trade
    symbol = html.escape(trade.symbol)
    direction = html.escape(trade.direction)
    sign = "+" if event.pnl_points >= 0 else "-"
    move_str = f"{sign}${abs(event.pnl_points):.2f}"
    candle_time_str = _fmt_utc(event.candle_time)

    if event.kind == "TP1_HIT":
        title = f"✅ <b>TP1 HIT — {direction} {symbol}</b>"
        action_note = (
            "💡 <i>Lock in partial profit and move your Stop Loss to Entry "
            f"(<code>{trade.entry_price:.2f}</code> / breakeven) while aiming for TP2 "
            f"(<code>{trade.take_profit_2:.2f}</code>).</i>"
        )
    elif event.kind == "TP2_HIT":
        title = f"🎯 <b>TP2 RUNNER HIT — {direction} {symbol}</b>"
        action_note = "<i>Full target reached — trade tracking closed.</i>"
    elif event.kind == "BREAKEVEN_HIT":
        title = f"🛡 <b>BREAKEVEN HIT — {direction} {symbol}</b>"
        action_note = "<i>Runner stopped safely at Entry after TP1 win — trade tracking closed.</i>"
    else:
        title = f"🛑 <b>STOP LOSS HIT — {direction} {symbol}</b>"
        action_note = "<i>Setup invalidated — trade tracking closed. Wait for the next high-confluence alert.</i>"

    return "\n".join(
        [
            title,
            "",
            f"• <b>Entry Price:</b> <code>{trade.entry_price:.2f}</code>",
            f"• <b>Trigger Level:</b> <code>{event.trigger_price:.2f}</code> ({move_str}/oz)",
            f"• <b>Candle Time:</b> {candle_time_str}",
            "",
            action_note,
            "<i>Alert only — manage your own orders / not financial advice.</i>",
        ]
    )


def format_news_status_message(
    news_status: NewsStatus,
    session_status: SessionStatus | None,
    active_trade: ActiveTrade | None,
    config: BotConfig,
    is_admin: bool = False,
) -> str:
    """Format USD news blackout status, session window, open trade, and upcoming events."""
    symbol = html.escape(config.symbol)
    lines = [
        f"📰 <b>{symbol} News &amp; Session Guard</b>",
        "",
    ]

    if news_status.is_blackout:
        until_text = (
            f" until <b>{_fmt_utc(news_status.ends_at_utc)}</b>"
            if news_status.ends_at_utc is not None
            else ""
        )
        lines.append(
            f"<b>News Blackout:</b> ⛔ PAUSED — {html.escape(news_status.reason)}{until_text}"
        )
    elif not config.enable_news_filter:
        lines.append("<b>News Blackout:</b> Disabled (<code>ENABLE_NEWS_FILTER=false</code>)")
    else:
        lines.append(
            f"<b>News Blackout:</b> 🟢 Clear (±{config.news_blackout_before_minutes}m/"
            f"{config.news_blackout_after_minutes}m around high-impact USD news)"
        )

    if session_status is None:
        lines.append("<b>Trading Session:</b> 24h (all sessions enabled)")
    elif session_status.in_session:
        lines.append(f"<b>Trading Session:</b> 🟢 {html.escape(session_status.label)}")
    else:
        next_sess = (
            f" (resumes {_fmt_utc(session_status.next_session_start_utc)})"
            if session_status.next_session_start_utc is not None
            else ""
        )
        lines.append(f"<b>Trading Session:</b> ⏸ {html.escape(session_status.label)}{next_sess}")

    if active_trade is not None and active_trade.status == "OPEN":
        tp_state = (
            "TP1 hit — monitoring BE / TP2"
            if active_trade.tp1_hit
            else f"monitoring TP1 {active_trade.take_profit:.2f} / SL {active_trade.stop_loss:.2f}"
        )
        lines.append(
            f"<b>Active Tracked Trade:</b> {html.escape(active_trade.direction)} @ "
            f"<code>{active_trade.entry_price:.2f}</code> ({tp_state})"
        )

    if news_status.upcoming_events:
        lines.append("")
        lines.append("<b>Upcoming High-Impact USD Events:</b>")
        for ev in news_status.upcoming_events[:5]:
            lines.append(f"• {_fmt_utc(ev.timestamp_utc)} — {html.escape(ev.title)}")
    else:
        lines.append("")
        lines.append("<i>No high-impact USD events queued in the next 14 days.</i>")

    if is_admin:
        lines.extend(
            [
                "",
                "<b>Admin Quick Controls:</b>",
                "• Tap a pause button below for surprise speeches/volatility",
                "• Or send <code>/news 60 Powell speech</code> • Resume with <code>/news off</code>",
            ]
        )
    return "\n".join(lines)
