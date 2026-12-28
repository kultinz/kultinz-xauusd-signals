"""Runtime loop, multi-bot broadcasting, and tappable Telegram menu dispatcher."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import signal
import threading
import time
from typing import Any

from app.config import BotConfig
from app.formatter import (
    format_help_message,
    format_signal_message,
    format_startup_message,
    format_status_message,
    format_win_rate_message,
)
from app.onboarding import BotConnectionStore, ConnectedBot
from app.signals import (
    SignalAlertTracker,
    SignalResult,
    StrategyStats,
    evaluate_signal,
    evaluate_strategy_win_rate,
)
from app.telegram_bot import (
    BTN_ALERTS_TOGGLE,
    BTN_BOT_STATUS,
    BTN_HELP_GUIDE,
    BTN_LATEST_SIGNAL,
    BTN_WIN_RATE,
    MAIN_MENU_KEYBOARD,
    TelegramClient,
    TelegramError,
)
from app.twelvedata import Candle, TwelveDataClient, TwelveDataError

logger = logging.getLogger(__name__)


@dataclass
class _BotSession:
    record: ConnectedBot
    client: TelegramClient
    update_offset: int | None = None


class SignalBotRunner:
    """Coordinates scheduled signal checks, multi-bot broadcasting, and Telegram menus."""

    def __init__(
        self,
        config: BotConfig,
        market_client: TwelveDataClient | None = None,
        telegram_client: TelegramClient | None = None,
        connection_store: BotConnectionStore | None = None,
    ) -> None:
        self.config = config
        self.market_client = market_client
        self.telegram_client = telegram_client
        self.connection_store = connection_store

        self.started_at = datetime.now(timezone.utc)
        self.last_result: SignalResult | None = None
        self.last_stats: StrategyStats | None = None
        self.last_candles: list[Candle] | None = None
        self.last_checked_at: datetime | None = None
        self._last_checked_monotonic: float | None = None
        self._next_check_at: float | None = None
        self.alerts_sent = 0
        self.tracker = SignalAlertTracker()
        self.update_offset: int | None = None
        self._stop_requested = False
        self._lock = threading.RLock()
        self._sessions: dict[tuple[str, str], _BotSession] = {}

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
            chat_id = str(self.config.telegram_chat_id or self.telegram_client.default_chat_id)
            record = ConnectedBot(
                bot_token=token,
                chat_id=chat_id,
                label="Primary",
                alerts_enabled=True,
            )
            self._sessions[record.key] = _BotSession(record=record, client=self.telegram_client)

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
            self._last_checked_monotonic = None
            self._next_check_at = time.monotonic()

    def register_bot_connection(
        self,
        record: ConnectedBot,
        drain_updates: bool = False,
    ) -> None:
        """Register or update a live Telegram bot session after onboarding."""
        with self._lock:
            if record.key in self._sessions:
                self._sessions[record.key].record = record
            else:
                client = TelegramClient(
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

    def _is_cache_fresh(self) -> bool:
        return (
            self.last_result is not None
            and self._last_checked_monotonic is not None
            and (time.monotonic() - self._last_checked_monotonic) < self.config.signal_cache_ttl_seconds
        )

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

    def run_scheduled_check(self, dry_run: bool = False) -> tuple[SignalResult, bool]:
        """Run one signal check and broadcast a Telegram alert if a new BUY/SELL wave starts."""
        result = self.evaluate_now(use_cache=False)
        should_send = self.tracker.should_alert(result)
        logger.info(
            "Signal check %s (%s): %s (%d%%) price=%.2f SL=%.2f TP1=%.2f TP2=%.2f alert=%s",
            result.symbol,
            result.interval,
            result.action,
            result.confidence,
            result.price,
            result.stop_loss,
            result.take_profit,
            result.take_profit_2,
            should_send,
        )

        alerted = False
        if should_send and not dry_run:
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
                        reply_markup=MAIN_MENU_KEYBOARD,
                    )
                    self.alerts_sent += 1
                    alerted = True
                except TelegramError as exc:
                    logger.warning(
                        "Failed sending alert to %s: %s",
                        session.record.label or session.record.chat_id,
                        exc,
                    )
        return result, alerted

    def _parse_action_from_text(self, raw_text: str) -> str:
        stripped = raw_text.strip()
        if stripped == BTN_LATEST_SIGNAL:
            return "/signal"
        if stripped == BTN_WIN_RATE:
            return "/winrate"
        if stripped == BTN_ALERTS_TOGGLE:
            return "/toggle_alerts"
        if stripped == BTN_BOT_STATUS:
            return "/status"
        if stripped == BTN_HELP_GUIDE:
            return "/help"
        if stripped.startswith("/"):
            return stripped.split()[0].split("@")[0].lower()
        return ""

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
        if not command:
            return

        logger.info("Handling Telegram action: %s (chat_id=%s)", command, chat_id)

        if command in {"/start", "/help"}:
            target_session.client.send_message(
                format_help_message(self.config),
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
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
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        if command == "/mute":
            self._set_session_alerts(target_session, False)
            target_session.client.send_message(
                "🔕 <b>Push alerts paused.</b> Send /unmute or tap <b>🔔 Alerts ON/OFF</b> to resume.",
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        if command == "/unmute":
            self._set_session_alerts(target_session, True)
            target_session.client.send_message(
                "🔔 <b>Push alerts enabled.</b>",
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        if command == "/status":
            next_in = (
                max(0, int(self._next_check_at - time.monotonic()))
                if self._next_check_at is not None
                else None
            )
            target_session.client.send_message(
                format_status_message(
                    config=self.config,
                    started_at=self.started_at,
                    now=datetime.now(timezone.utc),
                    last_checked_at=self.last_checked_at,
                    last_result=self.last_result,
                    alerts_sent=self.alerts_sent,
                    next_check_in_seconds=next_in,
                    alerts_enabled=target_session.record.alerts_enabled,
                ),
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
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
                    reply_markup=MAIN_MENU_KEYBOARD,
                )
                return
            target_session.client.send_message(
                format_win_rate_message(stats, self.config),
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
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
                    reply_markup=MAIN_MENU_KEYBOARD,
                )
                return

            target_session.client.send_message(
                format_signal_message(result, self.config, heading_prefix="Current Signal"),
                chat_id=chat_id,
                reply_markup=MAIN_MENU_KEYBOARD,
            )
            return

        target_session.client.send_message(
            "Unknown command. Tap one of the menu buttons below or send /help.",
            chat_id=chat_id,
            reply_markup=MAIN_MENU_KEYBOARD,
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

        for token_sessions in by_token.values():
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
                    for shared in token_sessions:
                        shared.update_offset = next_offset
                msg = update.get("message") or update.get("channel_post")
                if not isinstance(msg, dict):
                    continue
                chat_id = str((msg.get("chat") or {}).get("id", ""))
                for candidate in token_sessions:
                    if str(candidate.record.chat_id) == chat_id:
                        try:
                            self.handle_telegram_update(update, session=candidate)
                        except TelegramError as exc:
                            logger.error("Failed handling Telegram update: %s", exc)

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
                    session.update_offset = session.client.drain_pending_updates()
                    if session is initial_sessions[0]:
                        self.update_offset = session.update_offset
                except TelegramError as exc:
                    logger.warning("Could not drain pending Telegram updates on startup: %s", exc)

        if self.config.send_startup_message:
            startup_text = format_startup_message(self.config)
            for session in initial_sessions:
                if not session.record.alerts_enabled:
                    continue
                try:
                    session.client.send_message(
                        startup_text,
                        chat_id=session.record.chat_id,
                        reply_markup=MAIN_MENU_KEYBOARD,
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
