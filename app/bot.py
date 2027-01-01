"""Runtime loop, multi-user access control, broadcasting, and Telegram menu dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import signal
import threading
import time
from typing import Any

from app.config import BotConfig
from app.formatter import (
    format_access_request_admin_message,
    format_admin_broadcast_message,
    format_admin_direct_message,
    format_help_message,
    format_lot_calculation_message,
    format_news_status_message,
    format_performance_recap_message,
    format_private_access_denied_message,
    format_signal_message,
    format_startup_message,
    format_status_message,
    format_trade_followup_message,
    format_users_list_message,
    format_welcome_test_message,
    format_win_rate_message,
)
from app.lot_calculator import (
    DEFAULT_LOT_BALANCE,
    DEFAULT_LOT_RISK_PCT,
    LotCalculatorError,
    build_lot_calculator_keyboard,
    calculate_position_size,
    parse_lot_arguments,
)
from app.market_hours import (
    MarketStatus,
    SessionStatus,
    _is_24_7_crypto,
    get_market_status,
    get_session_status,
    is_candle_stale,
    scheduled_recap_kind,
    to_ny_time,
)
from app.news_filter import (
    NewsCalendarClient,
    NewsStatus,
    evaluate_news_status,
)
from app.onboarding import (
    BotConnectionStore,
    ConnectedBot,
    OnboardingValidationError,
    sanitize_and_validate_chat_id,
)
from app.signals import (
    PerformanceRecap,
    SignalAlertTracker,
    SignalResult,
    StrategyStats,
    evaluate_performance_recap,
    evaluate_signal,
    evaluate_strategy_win_rate,
)
from app.state_store import (
    ActiveTrade,
    PersistedBotState,
    SignalStateStore,
    _parse_iso_utc,
    evaluate_active_trade_updates,
)
from app.telegram_bot import (
    ADMIN_MENU_KEYBOARD,
    BTN_ALERTS_TOGGLE,
    BTN_BOT_STATUS,
    BTN_BROADCAST,
    BTN_HELP_GUIDE,
    BTN_LATEST_SIGNAL,
    BTN_LOT_CALCULATOR,
    BTN_MANAGE_USERS,
    BTN_NEWS,
    BTN_RECAP,
    BTN_WIN_RATE,
    MAIN_MENU_KEYBOARD,
    TelegramClient,
    TelegramError,
)
from app.twelvedata import Candle, TwelveDataClient, TwelveDataError

logger = logging.getLogger(__name__)

_ACCESS_REQUEST_COOLDOWN_SECONDS = 600.0
_PENDING_BROADCAST_TTL_SECONDS = 600.0


@dataclass
class _BotSession:
    record: ConnectedBot
    client: TelegramClient
    update_offset: int | None = None


class SignalBotRunner:
    """Coordinates scheduled signal checks, multi-user access control, and Telegram menus."""

    def __init__(
        self,
        config: BotConfig,
        market_client: TwelveDataClient | None = None,
        telegram_client: TelegramClient | None = None,
        connection_store: BotConnectionStore | None = None,
        state_store: SignalStateStore | None = None,
        news_client: NewsCalendarClient | None = None,
    ) -> None:
        self.config = config
        self.market_client = market_client
        self.telegram_client = telegram_client
        self.connection_store = connection_store
        self.state_store = state_store
        self.news_client = news_client

        self.started_at = datetime.now(timezone.utc)
        self.last_result: SignalResult | None = None
        self.last_stats: StrategyStats | None = None
        self.last_recap: PerformanceRecap | None = None
        self.last_candles: list[Candle] | None = None
        self.last_checked_at: datetime | None = None
        self._last_checked_monotonic: float | None = None
        self._last_recap_monotonic: float | None = None
        self._last_scheduled_recap_key: tuple[str, str] | None = None
        self._next_check_at: float | None = None
        self.alerts_sent = 0
        self.tracker = SignalAlertTracker()
        self.active_trade: ActiveTrade | None = None
        self._manual_news_pause_until: datetime | None = None
        self._manual_news_reason: str = ""
        self.tp1_wins_count = 0
        self.tp2_wins_count = 0
        self.sl_losses_count = 0
        self.be_closes_count = 0
        self.update_offset: int | None = None
        self._stop_requested = False
        self._lock = threading.RLock()
        self._sessions: dict[tuple[str, str], _BotSession] = {}
        # Maps requester_chat_id -> (last_request_monotonic, display_name, username)
        self._pending_requests: dict[str, tuple[float, str, str]] = {}
        # Maps admin session key (bot_token, chat_id) -> prompt started monotonic time
        self._pending_broadcasts: dict[tuple[str, str], float] = {}
        # Maps chat_id -> (balance, risk_pct) for the lot-size calculator
        self._user_lot_prefs: dict[str, tuple[float, float]] = {}

        if self.state_store is not None:
            saved = self.state_store.load()
            self.tracker.last_alert_direction = saved.last_alert_direction
            if saved.last_alert_candle_time:
                self.tracker.last_alert_candle_time = _parse_iso_utc(saved.last_alert_candle_time)
            if saved.active_trade is not None and saved.active_trade.status == "OPEN":
                self.active_trade = saved.active_trade
            self._last_scheduled_recap_key = saved.last_scheduled_recap_key
            if saved.manual_news_pause_until:
                self._manual_news_pause_until = _parse_iso_utc(saved.manual_news_pause_until)
            self._manual_news_reason = saved.manual_news_reason
            self.tp1_wins_count = saved.tp1_wins
            self.tp2_wins_count = saved.tp2_wins
            self.sl_losses_count = saved.sl_losses
            self.be_closes_count = saved.be_closes

        if self.connection_store is not None:
            for record in self.connection_store.list_bots(include_env_config=self.config):
                self._sessions[record.key] = _BotSession(
                    record=record,
                    client=TelegramClient(
                        bot_token=record.bot_token,
                        default_chat_id=record.chat_id,
                    ),
                )
        elif self.telegram_client is not None:
            token = self.config.telegram_bot_token or "__single_client__"
            chat_ids = self.config.telegram_chat_ids or (
                (str(self.config.telegram_chat_id or self.telegram_client.default_chat_id),)
            )
            admin_id = str(self.config.admin_chat_id or chat_ids[0])
            for cid in chat_ids:
                label = "Admin" if str(cid) == admin_id else "Allowed"
                record = ConnectedBot(
                    bot_token=token,
                    chat_id=str(cid),
                    label=label,
                    alerts_enabled=True,
                )
                self._sessions[record.key] = _BotSession(
                    record=record,
                    client=self.telegram_client,
                )

    def request_stop(self) -> None:
        """Signal the main loop to exit gracefully."""
        self._stop_requested = True

    def set_market_client(self, market_client: TwelveDataClient, new_config: BotConfig) -> None:
        """Attach or update market client dynamically (e.g. after Web Portal key entry)."""
        with self._lock:
            self.market_client = market_client
            self.config = new_config
            self.last_candles = None
            self.last_stats = None
            self.last_recap = None
            self._last_checked_monotonic = None
            self._last_recap_monotonic = None
            self._next_check_at = time.monotonic()

    def register_bot_connection(
        self,
        record: ConnectedBot,
        drain_updates: bool = False,
        client_override: TelegramClient | None = None,
    ) -> None:
        """Register or update a live Telegram bot session after onboarding or approval."""
        with self._lock:
            if record.key in self._sessions:
                self._sessions[record.key].record = record
            else:
                client = client_override or TelegramClient(
                    bot_token=record.bot_token,
                    default_chat_id=record.chat_id,
                )
                update_offset: int | None = None
                if drain_updates:
                    try:
                        update_offset = client.drain_pending_updates()
                    except TelegramError as exc:
                        logger.warning(
                            "Could not drain pending updates for newly connected bot %s: %s",
                            record.label or record.chat_id,
                            exc,
                        )
                self._sessions[record.key] = _BotSession(
                    record=record,
                    client=client,
                    update_offset=update_offset,
                )

    def revoke_bot_connection(self, bot_token: str, chat_id: str) -> tuple[bool, bool]:
        """Remove a chat ID from live sessions and persistent store.

        Returns (removed_from_active, is_in_env).
        """
        cid = str(chat_id)
        key = (bot_token, cid)
        removed = False
        with self._lock:
            if key in self._sessions:
                del self._sessions[key]
                removed = True
        if self.connection_store is not None:
            if self.connection_store.remove_bot(bot_token, cid):
                removed = True
        is_in_env = (
            bot_token == self.config.telegram_bot_token
            and cid in self.config.telegram_chat_ids
        )
        return removed, is_in_env

    def _admin_chat_id_for_token(self, bot_token: str) -> str:
        if (
            bot_token in {self.config.telegram_bot_token, "__single_client__"}
            and self.config.admin_chat_id
        ):
            return str(self.config.admin_chat_id)
        with self._lock:
            token_sessions = [
                s for s in self._sessions.values() if s.record.bot_token == bot_token
            ]
        for s in token_sessions:
            if not str(s.record.chat_id).startswith("-"):
                return str(s.record.chat_id)
        return str(token_sessions[0].record.chat_id) if token_sessions else ""

    def _is_admin_session(self, session: _BotSession) -> bool:
        admin_id = self._admin_chat_id_for_token(session.record.bot_token)
        return bool(admin_id) and str(session.record.chat_id) == admin_id

    def _keyboard_for_session(self, session: _BotSession) -> dict[str, Any]:
        return ADMIN_MENU_KEYBOARD if self._is_admin_session(session) else MAIN_MENU_KEYBOARD

    def _private_admin_session(self, token_sessions: list[_BotSession]) -> _BotSession | None:
        if not token_sessions:
            return None
        admin_id = self._admin_chat_id_for_token(token_sessions[0].record.bot_token)
        if not admin_id or admin_id.startswith("-"):
            return None
        for s in token_sessions:
            if str(s.record.chat_id) == admin_id:
                return s
        return None

    def _token_sessions(self, bot_token: str) -> list[_BotSession]:
        with self._lock:
            return [s for s in self._sessions.values() if s.record.bot_token == bot_token]

    def list_session_summaries(self) -> list[dict[str, Any]]:
        """Return safe non-secret summaries of connected bots for web status display."""
        with self._lock:
            return [
                {
                    "label": session.record.label or f"Chat {session.record.chat_id}",
                    "bot_username": session.record.bot_username,
                    "chat_id": session.record.chat_id,
                    "alerts_enabled": session.record.alerts_enabled,
                    "connected_at": session.record.connected_at,
                    "masked_token": session.record.masked_token,
                }
                for session in self._sessions.values()
            ]

    def active_bot_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def current_market_status(self, now_utc: datetime | None = None) -> MarketStatus:
        """Return whether the configured symbol's market is currently open."""
        return get_market_status(symbol=self.config.symbol, now_utc=now_utc)

    def current_session_status(self, now_utc: datetime | None = None) -> SessionStatus | None:
        """Return active London/NY session status, or None if disabled or 24/7 crypto."""
        if not self.config.enable_session_filter or _is_24_7_crypto(self.config.symbol):
            return None
        return get_session_status(
            now_utc=now_utc,
            start_hour_utc=self.config.session_start_hour_utc,
            end_hour_utc=self.config.session_end_hour_utc,
        )

    def current_news_status(self, now_utc: datetime | None = None) -> NewsStatus:
        """Return USD high-impact news blackout status (including any manual admin pause)."""
        if not self.config.enable_news_filter:
            if self._manual_news_pause_until is not None:
                return evaluate_news_status(
                    now_utc=now_utc,
                    before_minutes=0,
                    after_minutes=0,
                    manual_pause_until=self._manual_news_pause_until,
                    manual_reason=self._manual_news_reason,
                )
            return NewsStatus(is_blackout=False, reason="Disabled", ends_at_utc=None)
        live_events = (
            self.news_client.get_high_impact_usd_events()
            if self.news_client is not None
            else []
        )
        return evaluate_news_status(
            now_utc=now_utc,
            before_minutes=self.config.news_blackout_before_minutes,
            after_minutes=self.config.news_blackout_after_minutes,
            custom_events_raw=self.config.news_events_utc,
            live_events=live_events,
            manual_pause_until=self._manual_news_pause_until,
            manual_reason=self._manual_news_reason,
        )

    def _save_state(self) -> None:
        if self.state_store is None:
            return
        candle_ts_str = (
            self.tracker.last_alert_candle_time.isoformat()
            if self.tracker.last_alert_candle_time is not None
            else None
        )
        pause_str = (
            self._manual_news_pause_until.isoformat()
            if self._manual_news_pause_until is not None
            else None
        )
        self.state_store.save(
            PersistedBotState(
                last_alert_direction=self.tracker.last_alert_direction,
                last_alert_candle_time=candle_ts_str,
                active_trade=self.active_trade,
                last_scheduled_recap_key=self._last_scheduled_recap_key,
                manual_news_pause_until=pause_str,
                manual_news_reason=self._manual_news_reason,
                tp1_wins=self.tp1_wins_count,
                tp2_wins=self.tp2_wins_count,
                sl_losses=self.sl_losses_count,
                be_closes=self.be_closes_count,
            )
        )

    def _news_admin_keyboard(self, news_status: NewsStatus) -> dict[str, Any]:
        rows: list[list[dict[str, str]]] = [
            [
                {"text": "⏸ Pause 30m", "callback_data": "news_pause:30"},
                {"text": "⏸ Pause 1h", "callback_data": "news_pause:60"},
                {"text": "⏸ Pause 2h", "callback_data": "news_pause:120"},
            ]
        ]
        if self._manual_news_pause_until is not None and news_status.is_blackout:
            rows.append([{"text": "▶️ Resume Alerts Now", "callback_data": "news_resume"}])
        return {"inline_keyboard": rows}

    def _broadcast_to_alerts_enabled(self, message: str) -> bool:
        sent_any = False
        with self._lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            if not session.record.alerts_enabled:
                continue
            try:
                session.client.send_message(
                    message,
                    chat_id=session.record.chat_id,
                    reply_markup=self._keyboard_for_session(session),
                )
                sent_any = True
            except TelegramError as exc:
                logger.warning(
                    "Failed sending notification to %s: %s",
                    session.record.label or session.record.chat_id,
                    exc,
                )
        return sent_any

    def _is_cache_fresh(self, now_utc: datetime | None = None) -> bool:
        if self.last_result is None or self._last_checked_monotonic is None:
            return False
        effective_ttl = self.config.signal_cache_ttl_seconds
        if self.config.respect_market_hours and not self.current_market_status(now_utc).is_open:
            effective_ttl = max(effective_ttl, 900)
        return (time.monotonic() - self._last_checked_monotonic) < effective_ttl

    def evaluate_now(self, use_cache: bool = False) -> SignalResult:
        """Fetch candles and compute the current signal, optionally reusing recent cache."""
        with self._lock:
            if use_cache and self._is_cache_fresh() and self.last_result is not None:
                return self.last_result
            if self.market_client is None:
                raise TwelveDataError("Market data API key is not configured yet.")

            candles = self.market_client.fetch_candles(
                symbol=self.config.symbol,
                interval=self.config.candle_interval,
                outputsize=self.config.candle_outputsize,
            )
            result = evaluate_signal(candles, self.config)
            stats = evaluate_strategy_win_rate(candles, self.config)
            self.last_candles = candles
            self.last_result = result
            self.last_stats = stats
            self.last_checked_at = datetime.now(timezone.utc)
            self._last_checked_monotonic = time.monotonic()
            return result

    def evaluate_win_rate(self, use_cache: bool = True) -> StrategyStats:
        """Return walk-forward strategy win-rate statistics, reusing cached candles if fresh."""
        with self._lock:
            if use_cache and self._is_cache_fresh() and self.last_stats is not None:
                return self.last_stats
            self.evaluate_now(use_cache=False)
            assert self.last_stats is not None
            return self.last_stats

    def run_scheduled_check(
        self,
        dry_run: bool = False,
        now: datetime | None = None,
    ) -> tuple[SignalResult | None, bool]:
        """Run one signal check: gate closed hours/news/session, track TP/SL hits, and push new waves."""
        check_now = now or datetime.now(timezone.utc)
        if not dry_run and self.config.respect_market_hours:
            market_status = self.current_market_status(check_now)
            if not market_status.is_open:
                next_open_str = (
                    market_status.next_open_utc.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                    if market_status.next_open_utc is not None
                    else "unknown"
                )
                logger.info(
                    "Market closed (%s); next open %s — skipping signal check.",
                    market_status.reason,
                    next_open_str,
                )
                return self.last_result, False

        session_status = self.current_session_status(check_now)
        news_status = self.current_news_status(check_now)
        has_open_trade = (
            self.config.enable_tp_sl_alerts
            and self.active_trade is not None
            and self.active_trade.status == "OPEN"
        )

        # Avoid wasting API calls when flat and outside active session or during USD news blackout.
        if not dry_run and not has_open_trade:
            if session_status is not None and not session_status.in_session:
                logger.info("Outside active trading session (%s); skipping check.", session_status.label)
                return self.last_result, False
            if news_status.is_blackout:
                logger.info("News blackout active (%s); skipping check.", news_status.reason)
                return self.last_result, False

        result = self.evaluate_now(use_cache=False)

        if (
            not dry_run
            and self.config.respect_market_hours
            and is_candle_stale(
                result.candle_time,
                self.config.candle_interval,
                now_utc=check_now,
                max_age_minutes=self.config.max_candle_age_minutes,
            )
        ):
            logger.warning(
                "Latest %s (%s) candle %s is stale relative to %s — market likely closed early; skipping alert.",
                result.symbol,
                result.interval,
                result.candle_time.isoformat(),
                check_now.isoformat(),
            )
            return result, False

        # Always advance and notify open-trade TP1/TP2/BE/SL hits (even during news or off-session).
        if not dry_run and has_open_trade and self.active_trade is not None and self.last_candles:
            events = evaluate_active_trade_updates(self.active_trade, self.last_candles)
            if events:
                for event in events:
                    if event.kind == "TP1_HIT":
                        self.tp1_wins_count += 1
                    elif event.kind == "TP2_HIT":
                        self.tp1_wins_count += 1
                        self.tp2_wins_count += 1
                    elif event.kind == "BREAKEVEN_HIT":
                        self.be_closes_count += 1
                    elif event.kind == "SL_HIT":
                        self.sl_losses_count += 1
                    followup_msg = format_trade_followup_message(event, self.config)
                    self._broadcast_to_alerts_enabled(followup_msg)
                if self.active_trade.status != "OPEN":
                    self.active_trade = None
                self._save_state()

        if not dry_run:
            if session_status is not None and not session_status.in_session:
                logger.info("Outside active session (%s); suppressing new signal entry.", session_status.label)
                return result, False
            if news_status.is_blackout:
                logger.info("News blackout active (%s); suppressing new signal entry.", news_status.reason)
                return result, False

        prev_wave = (self.tracker.last_alert_direction, self.tracker.last_alert_candle_time)
        should_send = self.tracker.should_alert(result)
        logger.info(
            "Signal check %s (%s): %s (%d%%) htf=%s price=%.2f SL=%.2f TP1=%.2f TP2=%.2f alert=%s",
            result.symbol,
            result.interval,
            result.action,
            result.confidence,
            result.htf_trend,
            result.price,
            result.stop_loss,
            result.take_profit,
            result.take_profit_2,
            should_send,
        )

        alerted = False
        if should_send and not dry_run:
            if self.config.enable_tp_sl_alerts:
                self.active_trade = ActiveTrade.from_signal(result, opened_at=check_now)
            message = format_signal_message(result, self.config, heading_prefix="Signal Alert")
            with self._lock:
                sessions = list(self._sessions.values())
            for session in sessions:
                if not session.record.alerts_enabled:
                    continue
                try:
                    session.client.send_message(
                        message,
                        chat_id=session.record.chat_id,
                        reply_markup=self._keyboard_for_session(session),
                    )
                    self.alerts_sent += 1
                    alerted = True
                except TelegramError as exc:
                    logger.warning(
                        "Failed sending alert to %s: %s",
                        session.record.label or session.record.chat_id,
                        exc,
                    )
            self._save_state()
        elif not dry_run and (self.tracker.last_alert_direction, self.tracker.last_alert_candle_time) != prev_wave:
            self._save_state()
        return result, alerted

    def evaluate_recap(self, use_cache: bool = True) -> PerformanceRecap:
        """Compute daily/weekly walk-forward performance recap with caching."""
        with self._lock:
            ttl = (
                1800
                if (self.config.respect_market_hours and not self.current_market_status().is_open)
                else 300
            )
            if (
                use_cache
                and self.last_recap is not None
                and self._last_recap_monotonic is not None
                and (time.monotonic() - self._last_recap_monotonic) < ttl
            ):
                return self.last_recap
            if self.market_client is None:
                raise TwelveDataError("Market data API key is not configured yet.")

            outputsize = max(self.config.candle_outputsize, self.config.recap_candle_outputsize)
            candles = self.market_client.fetch_candles(
                symbol=self.config.symbol,
                interval=self.config.candle_interval,
                outputsize=outputsize,
            )
            recap = evaluate_performance_recap(candles, self.config)
            self.last_recap = recap
            self._last_recap_monotonic = time.monotonic()
            return recap

    def maybe_send_scheduled_recap(self, now: datetime | None = None) -> str | None:
        """Broadcast daily or weekly close recap once per trading session close."""
        check_now = now or datetime.now(timezone.utc)
        if self.market_client is None:
            return None
        kind = scheduled_recap_kind(self.config.symbol, check_now)
        if kind is None:
            return None
        if kind == "daily" and not self.config.enable_daily_recap:
            return None
        if kind == "weekly" and not self.config.enable_weekly_recap:
            return None

        recap_key = (to_ny_time(check_now).date().isoformat(), kind)
        if self._last_scheduled_recap_key == recap_key:
            return None

        recap = self.evaluate_recap(use_cache=False)
        message = format_performance_recap_message(
            recap,
            self.config,
            mode=kind,
            market_status=self.current_market_status(check_now),
        )
        self._broadcast_to_alerts_enabled(message)
        self._last_scheduled_recap_key = recap_key
        self._save_state()
        logger.info("Sent scheduled %s recap for %s", kind, recap_key[0])
        return kind

    def _parse_action_from_text(self, raw_text: str) -> str:
        stripped = raw_text.strip()
        if stripped == BTN_LATEST_SIGNAL:
            return "/signal"
        if stripped == BTN_WIN_RATE:
            return "/winrate"
        if stripped == BTN_RECAP:
            return "/recap"
        if stripped == BTN_LOT_CALCULATOR:
            return "/lot"
        if stripped == BTN_NEWS:
            return "/news"
        if stripped == BTN_ALERTS_TOGGLE:
            return "/toggle_alerts"
        if stripped == BTN_BOT_STATUS:
            return "/status"
        if stripped == BTN_HELP_GUIDE:
            return "/help"
        if stripped == BTN_MANAGE_USERS:
            return "/users"
        if stripped == BTN_BROADCAST:
            return "/broadcast"
        if stripped.startswith("/"):
            return stripped.split()[0].split("@")[0].lower()
        return ""

    def _broadcast_recipients(self, admin_session: _BotSession) -> list[_BotSession]:
        admin_key = admin_session.record.key
        if admin_session.record.bot_token in {
            self.config.telegram_bot_token,
            "__single_client__",
        }:
            with self._lock:
                candidates = list(self._sessions.values())
        else:
            candidates = self._token_sessions(admin_session.record.bot_token)
        return [s for s in candidates if s.record.key != admin_key]

    def _broadcast_admin_message(self, admin_session: _BotSession, raw_body: str) -> None:
        body = raw_body.strip()
        keyboard = self._keyboard_for_session(admin_session)
        if not body:
            admin_session.client.send_message(
                "Usage: <code>/broadcast Your message here</code> (or tap <b>📢 Send to All</b>).",
                chat_id=admin_session.record.chat_id,
                reply_markup=keyboard,
            )
            return
        if len(body) > 3800:
            admin_session.client.send_message(
                "⚠️ Message is too long (max 3,800 characters). Please shorten or split it.",
                chat_id=admin_session.record.chat_id,
                reply_markup=keyboard,
            )
            return

        recipients = self._broadcast_recipients(admin_session)
        if not recipients:
            admin_session.client.send_message(
                "ℹ️ No other approved users are connected yet (only you, the Admin). "
                "Add users via <b>👥 Manage Users</b> or <code>/allow &lt;chat_id&gt;</code> first.",
                chat_id=admin_session.record.chat_id,
                reply_markup=keyboard,
            )
            return

        formatted = format_admin_broadcast_message(self.config, body)
        delivered = 0
        failed = 0
        for recipient in recipients:
            try:
                recipient.client.send_message(
                    formatted,
                    chat_id=recipient.record.chat_id,
                    reply_markup=self._keyboard_for_session(recipient),
                )
                delivered += 1
            except TelegramError as exc:
                failed += 1
                logger.warning(
                    "Admin broadcast failed for %s: %s",
                    recipient.record.label or recipient.record.chat_id,
                    exc,
                )

        summary_tail = f" ({failed} failed)." if failed else "."
        admin_session.client.send_message(
            f"✅ <b>Broadcast Sent!</b>\nDelivered to <b>{delivered}</b> user(s){summary_tail}",
            chat_id=admin_session.record.chat_id,
            reply_markup=keyboard,
        )

    def _send_users_list(self, session: _BotSession) -> None:
        token = session.record.bot_token
        admin_id = self._admin_chat_id_for_token(token)
        token_sessions = self._token_sessions(token)
        users_data = [
            {
                "chat_id": s.record.chat_id,
                "label": s.record.label or f"Chat {s.record.chat_id}",
                "alerts_enabled": s.record.alerts_enabled,
            }
            for s in token_sessions
        ]
        env_ids = self.config.telegram_chat_ids if token == self.config.telegram_bot_token else ()
        text = format_users_list_message(users_data, admin_id, env_ids)

        inline_rows: list[list[dict[str, str]]] = []
        for s in token_sessions:
            cid = str(s.record.chat_id)
            if cid == admin_id:
                continue
            short_label = (s.record.label or f"Chat {cid}")[:18]
            inline_rows.append(
                [{"text": f"❌ Remove {short_label} ({cid})", "callback_data": f"revoke:{cid}"}]
            )

        reply_markup: dict[str, Any] = (
            {"inline_keyboard": inline_rows} if inline_rows else self._keyboard_for_session(session)
        )
        session.client.send_message(
            text,
            chat_id=session.record.chat_id,
            reply_markup=reply_markup,
        )

    def _approve_chat_id(
        self,
        bot_token: str,
        target_chat_id: str,
        label: str,
        notifier: TelegramClient,
    ) -> ConnectedBot:
        record = ConnectedBot(
            bot_token=bot_token,
            chat_id=str(target_chat_id),
            label=label.strip() or f"User {target_chat_id}",
            alerts_enabled=True,
        )
        if self.connection_store is not None:
            record = self.connection_store.upsert_bot(record)
        shared_override = notifier if bot_token == "__single_client__" else None
        self.register_bot_connection(
            record,
            drain_updates=False,
            client_override=shared_override,
        )
        self._pending_requests.pop(str(target_chat_id), None)
        try:
            notifier.send_message(
                format_welcome_test_message(self.config),
                chat_id=str(target_chat_id),
                reply_markup=MAIN_MENU_KEYBOARD,
            )
        except TelegramError as exc:
            logger.warning("Could not send approval welcome to chat_id=%s: %s", target_chat_id, exc)
        return record

    def _handle_callback_query(
        self,
        callback: dict[str, Any],
        token_sessions: list[_BotSession],
    ) -> None:
        if not token_sessions:
            return
        primary = token_sessions[0]
        bot_token = primary.record.bot_token
        cb_id = str(callback.get("id", ""))
        data = str(callback.get("data", ""))
        msg = callback.get("message") or {}
        chat = msg.get("chat") or {}
        clicker_chat_id = str(chat.get("id", ""))
        message_id = msg.get("message_id")
        from_user = callback.get("from") or {}

        def _safe_answer(text: str, show_alert: bool = False) -> None:
            if not cb_id:
                return
            try:
                primary.client.answer_callback_query(cb_id, text=text, show_alert=show_alert)
            except TelegramError:
                pass

        if data == "req_access":
            if any(str(s.record.chat_id) == clicker_chat_id for s in token_sessions):
                _safe_answer("You already have access!")
                return
            if not self.config.enable_access_requests:
                _safe_answer("Access requests are disabled.", show_alert=True)
                return
            admin_session = self._private_admin_session(token_sessions)
            if admin_session is None:
                _safe_answer(
                    "Please send your Chat ID directly to the bot owner.",
                    show_alert=True,
                )
                return

            now_mono = time.monotonic()
            existing = self._pending_requests.get(clicker_chat_id)
            if existing is not None and (now_mono - existing[0]) < _ACCESS_REQUEST_COOLDOWN_SECONDS:
                _safe_answer("Request already sent! Please wait for approval.")
                return

            display_name = " ".join(
                part
                for part in (
                    str(from_user.get("first_name") or "").strip(),
                    str(from_user.get("last_name") or "").strip(),
                )
                if part
            ) or str(from_user.get("username") or "").strip() or f"Chat {clicker_chat_id}"
            username = str(from_user.get("username") or "").strip()
            self._pending_requests[clicker_chat_id] = (now_mono, display_name, username)

            admin_text = format_access_request_admin_message(
                chat_id=clicker_chat_id,
                display_name=display_name,
                username=username,
            )
            admin_keyboard = {
                "inline_keyboard": [
                    [
                        {"text": "✅ Approve", "callback_data": f"approve:{clicker_chat_id}"},
                        {"text": "❌ Decline", "callback_data": f"decline:{clicker_chat_id}"},
                    ]
                ]
            }
            admin_session.client.send_message(
                admin_text,
                chat_id=admin_session.record.chat_id,
                reply_markup=admin_keyboard,
            )
            if isinstance(message_id, int):
                try:
                    primary.client.edit_message_text(
                        chat_id=clicker_chat_id,
                        message_id=message_id,
                        text=(
                            "⏳ <b>Access request sent to the bot admin!</b>\n"
                            "You will receive a welcome message here as soon as they approve you."
                        ),
                    )
                except TelegramError:
                    pass
            _safe_answer("Request sent to bot admin!")
            return

        if data.startswith(("approve:", "decline:", "revoke:")):
            admin_id = self._admin_chat_id_for_token(bot_token)
            if not admin_id or clicker_chat_id != admin_id:
                _safe_answer("🔒 Admin only.", show_alert=True)
                return

            action, target_id = data.split(":", 1)
            target_id = target_id.strip()

            if action == "approve":
                pending = self._pending_requests.get(target_id)
                label = pending[1] if pending is not None else f"User {target_id}"
                record = self._approve_chat_id(bot_token, target_id, label, primary.client)
                result_text = (
                    f"✅ <b>Approved:</b> {record.label} (<code>{target_id}</code>)\n"
                    "They now have full access to signals and alerts."
                )
                if isinstance(message_id, int):
                    try:
                        primary.client.edit_message_text(
                            chat_id=clicker_chat_id,
                            message_id=message_id,
                            text=result_text,
                        )
                    except TelegramError:
                        primary.client.send_message(result_text, chat_id=clicker_chat_id)
                else:
                    primary.client.send_message(result_text, chat_id=clicker_chat_id)
                _safe_answer("User approved!")
                return

            if action == "decline":
                self._pending_requests.pop(target_id, None)
                result_text = f"❌ <b>Declined access for Chat ID</b> <code>{target_id}</code>."
                if isinstance(message_id, int):
                    try:
                        primary.client.edit_message_text(
                            chat_id=clicker_chat_id,
                            message_id=message_id,
                            text=result_text,
                        )
                    except TelegramError:
                        primary.client.send_message(result_text, chat_id=clicker_chat_id)
                try:
                    primary.client.send_message(
                        "Sorry, your access request for this private bot was declined.",
                        chat_id=target_id,
                    )
                except TelegramError:
                    pass
                _safe_answer("Request declined.")
                return

            if action == "revoke":
                if target_id == admin_id:
                    _safe_answer("You cannot remove your own admin Chat ID.", show_alert=True)
                    return
                removed, is_in_env = self.revoke_bot_connection(bot_token, target_id)
                if removed:
                    note = (
                        "\n<i>Note: Also remove this ID from TELEGRAM_CHAT_ID in .env / "
                        "bot-hosting.net so it does not re-appear after a restart.</i>"
                        if is_in_env
                        else ""
                    )
                    reply = f"🗑 <b>Removed Chat ID</b> <code>{target_id}</code>.{note}"
                    _safe_answer("User removed.")
                else:
                    reply = f"Chat ID <code>{target_id}</code> was not in the active list."
                    _safe_answer("User not found.")
                primary.client.send_message(reply, chat_id=clicker_chat_id)
                return

        if data == "cancel_broadcast":
            admin_id = self._admin_chat_id_for_token(bot_token)
            if not admin_id or clicker_chat_id != admin_id:
                _safe_answer("🔒 Admin only.", show_alert=True)
                return
            self._pending_broadcasts.pop((bot_token, clicker_chat_id), None)
            cancel_text = "❌ <b>Broadcast cancelled.</b>"
            if isinstance(message_id, int):
                try:
                    primary.client.edit_message_text(
                        chat_id=clicker_chat_id,
                        message_id=message_id,
                        text=cancel_text,
                    )
                except TelegramError:
                    primary.client.send_message(cancel_text, chat_id=clicker_chat_id)
            else:
                primary.client.send_message(cancel_text, chat_id=clicker_chat_id)
            _safe_answer("Broadcast cancelled.")
            return

        if data.startswith(("lot_bal:", "lot_risk:")):
            if not any(str(s.record.chat_id) == clicker_chat_id for s in token_sessions):
                _safe_answer("🔒 Private bot.", show_alert=True)
                return
            action, raw_val = data.split(":", 1)
            try:
                val = float(raw_val)
            except ValueError:
                _safe_answer("Invalid selection.", show_alert=True)
                return

            saved_bal, saved_risk = self._user_lot_prefs.get(
                clicker_chat_id,
                (DEFAULT_LOT_BALANCE, DEFAULT_LOT_RISK_PCT),
            )
            if action == "lot_bal":
                if not (1.0 <= val <= 100_000_000.0):
                    _safe_answer("Invalid balance.", show_alert=True)
                    return
                bal, risk = val, saved_risk
            else:
                if not (0.1 <= val <= 25.0):
                    _safe_answer("Invalid risk %.", show_alert=True)
                    return
                bal, risk = saved_bal, val

            self._user_lot_prefs[clicker_chat_id] = (bal, risk)
            try:
                signal_result = self.evaluate_now(use_cache=True)
            except (TwelveDataError, ValueError):
                signal_result = self.last_result

            try:
                calc = calculate_position_size(
                    symbol=self.config.symbol,
                    balance=bal,
                    risk_pct=risk,
                    signal=signal_result,
                    contract_size=self.config.lot_contract_size,
                )
            except LotCalculatorError as exc:
                _safe_answer(str(exc)[:180], show_alert=True)
                return

            updated_text = format_lot_calculation_message(calc, self.config)
            updated_markup = build_lot_calculator_keyboard(bal, risk)
            if isinstance(message_id, int):
                try:
                    primary.client.edit_message_text(
                        chat_id=clicker_chat_id,
                        message_id=message_id,
                        text=updated_text,
                        reply_markup=updated_markup,
                    )
                except TelegramError as exc:
                    if "message is not modified" not in str(exc).lower():
                        primary.client.send_message(
                            updated_text,
                            chat_id=clicker_chat_id,
                            reply_markup=updated_markup,
                        )
            else:
                primary.client.send_message(
                    updated_text,
                    chat_id=clicker_chat_id,
                    reply_markup=updated_markup,
                )
            _safe_answer(f"Updated: ${bal:g} @ {risk:g}% risk")
            return

        if data.startswith("news_pause:") or data == "news_resume":
            admin_id = self._admin_chat_id_for_token(bot_token)
            if not admin_id or clicker_chat_id != admin_id:
                _safe_answer("🔒 Admin only.", show_alert=True)
                return
            if data == "news_resume":
                self._manual_news_pause_until = None
                self._manual_news_reason = ""
                ack = "News pause cleared — alerts resumed."
            else:
                try:
                    mins = max(5, min(720, int(data.split(":", 1)[1])))
                except ValueError:
                    _safe_answer("Invalid duration.", show_alert=True)
                    return
                self._manual_news_pause_until = datetime.now(timezone.utc) + timedelta(minutes=mins)
                self._manual_news_reason = f"Admin pause ({mins}m)"
                ack = f"New alerts paused for {mins}m."
            self._save_state()

            n_status = self.current_news_status()
            s_status = self.current_session_status()
            updated_text = format_news_status_message(
                news_status=n_status,
                session_status=s_status,
                active_trade=self.active_trade,
                config=self.config,
                is_admin=True,
            )
            markup = self._news_admin_keyboard(n_status)
            if isinstance(message_id, int):
                try:
                    primary.client.edit_message_text(
                        chat_id=clicker_chat_id,
                        message_id=message_id,
                        text=updated_text,
                        reply_markup=markup,
                    )
                except TelegramError as exc:
                    if "message is not modified" not in str(exc).lower():
                        primary.client.send_message(
                            updated_text,
                            chat_id=clicker_chat_id,
                            reply_markup=markup,
                        )
            else:
                primary.client.send_message(
                    updated_text,
                    chat_id=clicker_chat_id,
                    reply_markup=markup,
                )
            _safe_answer(ack)
            return

    def dispatch_bot_update(
        self,
        update: dict[str, Any],
        token_sessions: list[_BotSession],
    ) -> None:
        """Route one polled update (authorized command, callback button, or private request)."""
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            try:
                self._handle_callback_query(callback, token_sessions)
            except TelegramError as exc:
                logger.error("Failed handling Telegram callback_query: %s", exc)
            return

        msg = update.get("message") or update.get("channel_post")
        if not isinstance(msg, dict) or not token_sessions:
            return

        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id", ""))
        for candidate in token_sessions:
            if str(candidate.record.chat_id) == chat_id:
                try:
                    self.handle_telegram_update(update, session=candidate)
                except TelegramError as exc:
                    logger.error("Failed handling Telegram update: %s", exc)
                return

        # Unapproved user: respond ONLY to /start or /request in private chats.
        chat_type = str(chat.get("type", "private"))
        text = msg.get("text")
        if chat_type != "private" or not isinstance(text, str):
            return
        cmd = text.strip().split()[0].split("@")[0].lower() if text.strip().startswith("/") else ""
        if cmd not in {"/start", "/request"}:
            return

        admin_session = self._private_admin_session(token_sessions)
        can_request = self.config.enable_access_requests and admin_session is not None
        reply_markup: dict[str, Any] | None = (
            {
                "inline_keyboard": [
                    [{"text": "🙋 Request Access", "callback_data": "req_access"}]
                ]
            }
            if can_request
            else None
        )
        try:
            token_sessions[0].client.send_message(
                format_private_access_denied_message(self.config, chat_id, can_request=can_request),
                chat_id=chat_id,
                reply_markup=reply_markup,
            )
        except TelegramError as exc:
            logger.warning("Could not send private access notice to chat_id=%s: %s", chat_id, exc)

    def handle_telegram_update(
        self,
        update: dict[str, Any],
        session: _BotSession | None = None,
    ) -> None:
        """Process one Telegram update from an authorized chat (command or button tap)."""
        target_session = session
        if target_session is None:
            with self._lock:
                if not self._sessions:
                    return
                target_session = next(iter(self._sessions.values()))

        message = update.get("message") or update.get("channel_post")
        if not isinstance(message, dict):
            return

        chat = message.get("chat") or {}
        chat_id = str(chat.get("id", ""))
        if chat_id != str(target_session.record.chat_id):
            logger.debug("Ignoring update from unauthorized chat_id=%s", chat_id)
            return

        text = message.get("text")
        if not isinstance(text, str):
            return

        command = self._parse_action_from_text(text)
        keyboard = self._keyboard_for_session(target_session)
        session_key = target_session.record.key

        if session_key in self._pending_broadcasts and self._is_admin_session(target_session):
            started_mono = self._pending_broadcasts[session_key]
            if (time.monotonic() - started_mono) >= _PENDING_BROADCAST_TTL_SECONDS:
                self._pending_broadcasts.pop(session_key, None)
            elif command == "/cancel":
                self._pending_broadcasts.pop(session_key, None)
                target_session.client.send_message(
                    "❌ <b>Broadcast cancelled.</b>",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return
            elif command != "":
                self._pending_broadcasts.pop(session_key, None)
            else:
                self._pending_broadcasts.pop(session_key, None)
                self._broadcast_admin_message(target_session, text)
                return

        if not command:
            return

        logger.info("Handling Telegram action: %s (chat_id=%s)", command, chat_id)

        if command == "/cancel":
            self._pending_broadcasts.pop(session_key, None)
            target_session.client.send_message(
                "ℹ️ Nothing to cancel.",
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command in {"/broadcast", "/announce", "/sendall", "/dm", "/msg"}:
            if not self._is_admin_session(target_session):
                target_session.client.send_message(
                    "🔒 Only the bot admin can send user announcements.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            if command in {"/broadcast", "/announce", "/sendall"}:
                stripped = text.strip()
                if stripped == BTN_BROADCAST:
                    body = ""
                else:
                    lstripped = text.lstrip()
                    first_token = lstripped.split()[0]
                    body = lstripped[len(first_token):].strip()

                if body:
                    self._broadcast_admin_message(target_session, body)
                    return

                recipients = self._broadcast_recipients(target_session)
                if not recipients:
                    target_session.client.send_message(
                        "ℹ️ No other approved users are connected yet (only you, the Admin). "
                        "Add users via <b>👥 Manage Users</b> or <code>/allow &lt;chat_id&gt;</code> first.",
                        chat_id=chat_id,
                        reply_markup=keyboard,
                    )
                    return

                self._pending_broadcasts[session_key] = time.monotonic()
                target_session.client.send_message(
                    f"📢 <b>Send Message to All Users</b>\n\n"
                    f"Type and send your announcement now — it will be delivered to all "
                    f"<b>{len(recipients)}</b> approved user(s).\n\n"
                    "<i>Tap ❌ Cancel below (or send /cancel) if you change your mind.</i>",
                    chat_id=chat_id,
                    reply_markup={
                        "inline_keyboard": [
                            [{"text": "❌ Cancel", "callback_data": "cancel_broadcast"}]
                        ]
                    },
                )
                return

            # /dm or /msg
            lstripped = text.lstrip()
            first_token = lstripped.split()[0]
            rest = lstripped[len(first_token):].strip()
            dm_parts = rest.split(None, 1)
            if len(dm_parts) < 2 or not dm_parts[1].strip():
                target_session.client.send_message(
                    "Usage: <code>/dm 123456789 Your message here</code>",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return
            target_raw, dm_body = dm_parts[0], dm_parts[1]
            try:
                target_id = sanitize_and_validate_chat_id(
                    target_raw,
                    bot_token=target_session.record.bot_token,
                )
            except OnboardingValidationError as exc:
                target_session.client.send_message(
                    f"⚠️ {exc}\n<i>Tip: {exc.hint}</i>",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            recipient_session = None
            with self._lock:
                recipient_session = self._sessions.get((target_session.record.bot_token, target_id))
            if recipient_session is None:
                for candidate in self._broadcast_recipients(target_session):
                    if str(candidate.record.chat_id) == target_id:
                        recipient_session = candidate
                        break

            if recipient_session is None:
                target_session.client.send_message(
                    f"⚠️ Chat ID <code>{target_id}</code> is not in your approved users list.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            try:
                recipient_session.client.send_message(
                    format_admin_direct_message(self.config, dm_body),
                    chat_id=recipient_session.record.chat_id,
                    reply_markup=self._keyboard_for_session(recipient_session),
                )
                target_session.client.send_message(
                    f"✅ Message sent to <code>{target_id}</code>.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
            except TelegramError as exc:
                logger.warning("Admin DM failed for %s: %s", target_id, exc)
                target_session.client.send_message(
                    f"⚠️ Could not deliver message to <code>{target_id}</code>: {exc}",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
            return

        if command in {"/users", "/allow", "/revoke", "/remove", "/kick"}:
            if not self._is_admin_session(target_session):
                target_session.client.send_message(
                    "🔒 Only the bot admin can manage approved users.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            if command == "/users":
                self._send_users_list(target_session)
                return

            parts = text.strip().split()
            if command == "/allow":
                if len(parts) < 2:
                    target_session.client.send_message(
                        "Usage: <code>/allow 123456789 Optional Name</code>",
                        chat_id=chat_id,
                        reply_markup=keyboard,
                    )
                    return
                try:
                    new_chat_id = sanitize_and_validate_chat_id(
                        parts[1],
                        bot_token=target_session.record.bot_token,
                    )
                except OnboardingValidationError as exc:
                    target_session.client.send_message(
                        f"⚠️ {exc}\n<i>Tip: {exc.hint}</i>",
                        chat_id=chat_id,
                        reply_markup=keyboard,
                    )
                    return
                label = " ".join(parts[2:]).strip() or f"User {new_chat_id}"
                record = self._approve_chat_id(
                    target_session.record.bot_token,
                    new_chat_id,
                    label,
                    target_session.client,
                )
                target_session.client.send_message(
                    f"✅ Approved <b>{record.label}</b> (<code>{new_chat_id}</code>).\n"
                    "If they haven't tapped START on your bot yet, ask them to open it and tap START.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            # /revoke, /remove, /kick
            if len(parts) < 2:
                target_session.client.send_message(
                    "Usage: <code>/revoke 123456789</code>",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return
            revoke_id = parts[1].strip()
            if revoke_id == str(target_session.record.chat_id):
                target_session.client.send_message(
                    "⚠️ You cannot remove your own admin Chat ID.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return
            removed, is_in_env = self.revoke_bot_connection(
                target_session.record.bot_token,
                revoke_id,
            )
            if removed:
                note = (
                    "\n<i>Note: Also remove this ID from TELEGRAM_CHAT_ID in .env / "
                    "bot-hosting.net so it does not re-appear after a restart.</i>"
                    if is_in_env
                    else ""
                )
                target_session.client.send_message(
                    f"🗑 Removed Chat ID <code>{revoke_id}</code>.{note}",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
            else:
                target_session.client.send_message(
                    f"Chat ID <code>{revoke_id}</code> was not found in the approved list.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
            return

        if command in {"/start", "/help"}:
            target_session.client.send_message(
                format_help_message(self.config),
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command == "/toggle_alerts":
            new_state = not target_session.record.alerts_enabled
            self._set_session_alerts(target_session, new_state)
            reply = (
                "🔔 <b>Push alerts enabled.</b> You will receive new high-confluence BUY/SELL alerts."
                if new_state
                else "🔕 <b>Push alerts paused.</b> You can still tap <b>📊 Latest Signal</b> anytime."
            )
            target_session.client.send_message(
                reply,
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command == "/mute":
            self._set_session_alerts(target_session, False)
            target_session.client.send_message(
                "🔕 <b>Push alerts paused.</b> Send /unmute or tap <b>🔔 Alerts ON/OFF</b> to resume.",
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command == "/unmute":
            self._set_session_alerts(target_session, True)
            target_session.client.send_message(
                "🔔 <b>Push alerts enabled.</b>",
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command == "/status":
            now_utc = datetime.now(timezone.utc)
            next_in = (
                max(0, int(self._next_check_at - time.monotonic()))
                if self._next_check_at is not None
                else None
            )
            target_session.client.send_message(
                format_status_message(
                    config=self.config,
                    started_at=self.started_at,
                    now=now_utc,
                    last_checked_at=self.last_checked_at,
                    last_result=self.last_result,
                    alerts_sent=self.alerts_sent,
                    next_check_in_seconds=next_in,
                    alerts_enabled=target_session.record.alerts_enabled,
                    market_status=self.current_market_status(now_utc),
                    session_status=self.current_session_status(now_utc),
                    news_status=self.current_news_status(now_utc),
                    active_trade=self.active_trade,
                    live_outcomes=(self.tp1_wins_count, self.tp2_wins_count, self.sl_losses_count),
                ),
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command in {"/news", "/events"}:
            stripped = text.strip()
            if stripped == BTN_NEWS:
                raw_args = ""
            else:
                parts = stripped.split(None, 1)
                raw_args = parts[1].strip() if len(parts) > 1 else ""

            is_admin = self._is_admin_session(target_session)
            if raw_args:
                if not is_admin:
                    target_session.client.send_message(
                        "🔒 Only the bot admin can pause or resume news alerts.",
                        chat_id=chat_id,
                        reply_markup=keyboard,
                    )
                    return
                arg_parts = raw_args.split(None, 1)
                first_arg = arg_parts[0].lower()
                if first_arg in {"off", "clear", "resume", "cancel"}:
                    self._manual_news_pause_until = None
                    self._manual_news_reason = ""
                    self._save_state()
                    target_session.client.send_message(
                        "▶️ <b>Manual news pause cleared.</b> Automated alerts resumed.",
                        chat_id=chat_id,
                        reply_markup=keyboard,
                    )
                    return
                try:
                    mins = int(first_arg)
                    if not (5 <= mins <= 720):
                        raise ValueError("range")
                except ValueError:
                    target_session.client.send_message(
                        "Usage: <code>/news 60 Powell speech</code> (5–720 minutes) or <code>/news off</code>.",
                        chat_id=chat_id,
                        reply_markup=keyboard,
                    )
                    return
                reason = arg_parts[1].strip() if len(arg_parts) > 1 else f"Admin pause ({mins}m)"
                self._manual_news_pause_until = datetime.now(timezone.utc) + timedelta(minutes=mins)
                self._manual_news_reason = reason
                self._save_state()

            n_status = self.current_news_status()
            s_status = self.current_session_status()
            reply_markup = self._news_admin_keyboard(n_status) if is_admin else keyboard
            target_session.client.send_message(
                format_news_status_message(
                    news_status=n_status,
                    session_status=s_status,
                    active_trade=self.active_trade,
                    config=self.config,
                    is_admin=is_admin,
                ),
                chat_id=chat_id,
                reply_markup=reply_markup,
            )
            return

        if command in {"/winrate", "/stats"}:
            try:
                stats = self.evaluate_win_rate(use_cache=True)
            except (TwelveDataError, ValueError) as exc:
                logger.warning("Failed to compute /winrate: %s", exc)
                target_session.client.send_message(
                    f"⚠️ Could not calculate {self.config.symbol} win-rate stats right now. Please try again shortly.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return
            target_session.client.send_message(
                format_win_rate_message(stats, self.config),
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command in {"/recap", "/daily", "/weekly"}:
            mode = "daily" if command == "/daily" else "weekly" if command == "/weekly" else "full"
            try:
                recap = self.evaluate_recap(use_cache=True)
            except (TwelveDataError, ValueError) as exc:
                logger.warning("Failed to compute %s: %s", command, exc)
                target_session.client.send_message(
                    f"⚠️ Could not build the {self.config.symbol} performance recap right now. Please try again shortly.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return
            target_session.client.send_message(
                format_performance_recap_message(
                    recap,
                    self.config,
                    mode=mode,
                    market_status=self.current_market_status(),
                ),
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        if command in {"/lot", "/lotsize", "/calc", "/position"}:
            stripped = text.strip()
            if stripped == BTN_LOT_CALCULATOR:
                raw_args = ""
            else:
                parts = stripped.split(None, 1)
                raw_args = parts[1].strip() if len(parts) > 1 else ""

            saved_bal, saved_risk = self._user_lot_prefs.get(
                chat_id,
                (DEFAULT_LOT_BALANCE, DEFAULT_LOT_RISK_PCT),
            )
            try:
                balance, risk_pct, sl_override = parse_lot_arguments(
                    raw_args,
                    default_balance=saved_bal,
                    default_risk_pct=saved_risk,
                )
            except LotCalculatorError as exc:
                target_session.client.send_message(
                    f"⚠️ {exc}",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            try:
                signal_result = self.evaluate_now(use_cache=True)
            except (TwelveDataError, ValueError):
                signal_result = self.last_result

            try:
                calc = calculate_position_size(
                    symbol=self.config.symbol,
                    balance=balance,
                    risk_pct=risk_pct,
                    signal=signal_result,
                    sl_override=sl_override,
                    contract_size=self.config.lot_contract_size,
                )
            except LotCalculatorError as exc:
                target_session.client.send_message(
                    f"⚠️ {exc}",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            self._user_lot_prefs[chat_id] = (balance, risk_pct)
            target_session.client.send_message(
                format_lot_calculation_message(calc, self.config),
                chat_id=chat_id,
                reply_markup=build_lot_calculator_keyboard(balance, risk_pct),
            )
            return

        if command in {"/signal", "/price"}:
            try:
                result = self.evaluate_now(use_cache=True)
            except (TwelveDataError, ValueError) as exc:
                logger.warning("Failed to evaluate /signal command: %s", exc)
                target_session.client.send_message(
                    f"⚠️ Could not fetch the latest {self.config.symbol} signal right now. Please try again shortly.",
                    chat_id=chat_id,
                    reply_markup=keyboard,
                )
                return

            target_session.client.send_message(
                format_signal_message(
                    result,
                    self.config,
                    heading_prefix="Current Signal",
                    market_status=self.current_market_status(),
                ),
                chat_id=chat_id,
                reply_markup=keyboard,
            )
            return

        target_session.client.send_message(
            "Unknown command. Tap one of the menu buttons below or send /help.",
            chat_id=chat_id,
            reply_markup=keyboard,
        )

    def _set_session_alerts(self, session: _BotSession, enabled: bool) -> None:
        with self._lock:
            session.record.alerts_enabled = enabled
        if self.connection_store is not None:
            self.connection_store.set_alerts_enabled(
                session.record.bot_token,
                session.record.chat_id,
                enabled,
            )

    def _sleep_interruptibly(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_requested:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(1.0, remaining))

    def _poll_connected_bots(self, max_wait_seconds: float) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
        if not sessions:
            self._sleep_interruptibly(min(2.0, max_wait_seconds))
            return

        # Group by bot_token so multiple chat IDs sharing one bot only poll getUpdates once.
        by_token: dict[str, list[_BotSession]] = {}
        for session in sessions:
            by_token.setdefault(session.record.bot_token, []).append(session)

        poll_timeout = (
            min(10, max(0, int(max_wait_seconds))) if len(by_token) == 1 else 0
        )

        for bot_token, token_sessions in by_token.items():
            primary = token_sessions[0]
            try:
                updates = primary.client.get_updates(
                    offset=primary.update_offset,
                    timeout=poll_timeout,
                )
            except TelegramError as exc:
                logger.warning("Telegram polling error: %s", exc)
                continue

            for update in updates:
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    next_offset = update_id + 1
                    for shared in self._token_sessions(bot_token):
                        shared.update_offset = next_offset
                current_token_sessions = self._token_sessions(bot_token)
                self.dispatch_bot_update(update, current_token_sessions)

        if len(by_token) > 1 or poll_timeout == 0:
            self._sleep_interruptibly(min(2.0, max(0.5, max_wait_seconds)))

    def run_forever(self, register_signals: bool = True) -> None:
        """Run scheduled checks and Telegram menu polling until interrupted."""
        if register_signals:
            def _handle_signal(signum: int, _frame: Any) -> None:
                logger.info("Received signal %s; shutting down gracefully.", signum)
                self.request_stop()

            signal.signal(signal.SIGINT, _handle_signal)
            signal.signal(signal.SIGTERM, _handle_signal)

        with self._lock:
            initial_sessions = list(self._sessions.values())

        if self.config.enable_telegram_commands:
            polled_tokens: set[str] = set()
            for session in initial_sessions:
                if session.record.bot_token in polled_tokens:
                    continue
                polled_tokens.add(session.record.bot_token)
                try:
                    offset = session.client.drain_pending_updates()
                    for shared in self._token_sessions(session.record.bot_token):
                        shared.update_offset = offset
                    if session is initial_sessions[0]:
                        self.update_offset = offset
                except TelegramError as exc:
                    logger.warning("Could not drain pending Telegram updates on startup: %s", exc)

        if self.config.send_startup_message:
            startup_text = format_startup_message(
                self.config,
                market_status=self.current_market_status(),
            )
            for session in initial_sessions:
                if not session.record.alerts_enabled:
                    continue
                try:
                    session.client.send_message(
                        startup_text,
                        chat_id=session.record.chat_id,
                        reply_markup=self._keyboard_for_session(session),
                    )
                except TelegramError as exc:
                    logger.warning("Could not send startup message: %s", exc)

        self._next_check_at = time.monotonic()
        logger.info(
            "Starting %s (%s) signal bot; interval=%ss bots=%d commands=%s",
            self.config.symbol,
            self.config.candle_interval,
            self.config.check_interval_seconds,
            len(initial_sessions),
            self.config.enable_telegram_commands,
        )

        while not self._stop_requested:
            now_monotonic = time.monotonic()
            if self.market_client is not None and now_monotonic >= self._next_check_at:
                try:
                    self.run_scheduled_check(dry_run=False)
                except (TwelveDataError, TelegramError, ValueError) as exc:
                    logger.error("Scheduled check failed: %s", exc)
                try:
                    self.maybe_send_scheduled_recap()
                except (TwelveDataError, TelegramError, ValueError) as exc:
                    logger.error("Scheduled recap failed: %s", exc)
                self._next_check_at = time.monotonic() + self.config.check_interval_seconds

            remaining = (
                self._next_check_at - time.monotonic()
                if self.market_client is not None
                else 2.0
            )
            if remaining <= 0 and self.market_client is not None:
                continue

            if self.config.enable_telegram_commands:
                self._poll_connected_bots(max_wait_seconds=max(0.5, remaining))
            else:
                self._sleep_interruptibly(min(15.0, max(0.5, remaining)))
