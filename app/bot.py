"""Runtime loop and command dispatcher for the XAU/USD signal bot."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import signal
import time
from typing import Any

from app.config import BotConfig
from app.formatter import (
    format_help_message,
    format_signal_message,
    format_startup_message,
    format_status_message,
)
from app.signals import SignalAlertTracker, SignalResult, evaluate_signal
from app.telegram_bot import TelegramClient, TelegramError
from app.twelvedata import TwelveDataClient, TwelveDataError

logger = logging.getLogger(__name__)


class SignalBotRunner:
    """Coordinates scheduled signal checks and Telegram command handling."""

    def __init__(
        self,
        config: BotConfig,
        market_client: TwelveDataClient,
        telegram_client: TelegramClient | None = None,
    ) -> None:
        self.config = config
        self.market_client = market_client
        self.telegram_client = telegram_client

        self.started_at = datetime.now(timezone.utc)
        self.last_result: SignalResult | None = None
        self.last_checked_at: datetime | None = None
        self._last_checked_monotonic: float | None = None
        self._next_check_at: float | None = None
        self.alerts_sent = 0
        self.tracker = SignalAlertTracker()
        self.update_offset: int | None = None
        self._stop_requested = False

    def request_stop(self) -> None:
        """Signal the main loop to exit gracefully."""
        self._stop_requested = True

    def evaluate_now(self, use_cache: bool = False) -> SignalResult:
        """Fetch candles and compute the current signal, optionally reusing recent cache."""
        now_monotonic = time.monotonic()
        if (
            use_cache
            and self.last_result is not None
            and self._last_checked_monotonic is not None
            and (now_monotonic - self._last_checked_monotonic) < self.config.signal_cache_ttl_seconds
        ):
            return self.last_result

        candles = self.market_client.fetch_candles(
            symbol=self.config.symbol,
            interval=self.config.candle_interval,
            outputsize=self.config.candle_outputsize,
        )
        result = evaluate_signal(candles, self.config)
        self.last_result = result
        self.last_checked_at = datetime.now(timezone.utc)
        self._last_checked_monotonic = time.monotonic()
        return result

    def run_scheduled_check(self, dry_run: bool = False) -> tuple[SignalResult, bool]:
        """Run one signal check and push a Telegram alert if a new BUY/SELL wave starts."""
        result = self.evaluate_now(use_cache=False)
        should_send = self.tracker.should_alert(result)
        logger.info(
            "Signal check %s (%s): %s price=%.2f EMA%d=%.2f EMA%d=%.2f RSI=%.1f ATR=%.2f alert=%s",
            result.symbol,
            result.interval,
            result.action,
            result.price,
            self.config.ema_fast_period,
            result.ema_fast,
            self.config.ema_slow_period,
            result.ema_slow,
            result.rsi,
            result.atr,
            should_send,
        )

        alerted = False
        if should_send and not dry_run and self.telegram_client is not None:
            message = format_signal_message(result, self.config, heading_prefix="Signal Alert")
            self.telegram_client.send_message(message)
            self.alerts_sent += 1
            alerted = True
        return result, alerted

    def handle_telegram_update(self, update: dict[str, Any]) -> None:
        """Process one Telegram update if it comes from the authorized chat."""
        if self.telegram_client is None:
            return

        message = update.get("message") or update.get("channel_post")
        if not isinstance(message, dict):
            return

        chat = message.get("chat") or {}
        chat_id = str(chat.get("id", ""))
        if chat_id != str(self.config.telegram_chat_id):
            logger.debug("Ignoring update from unauthorized chat_id=%s", chat_id)
            return

        text = message.get("text")
        if not isinstance(text, str) or not text.strip().startswith("/"):
            return

        command = text.strip().split()[0].split("@")[0].lower()
        logger.info("Handling Telegram command: %s", command)

        if command in {"/start", "/help"}:
            self.telegram_client.send_message(
                format_help_message(self.config),
                chat_id=chat_id,
            )
            return

        if command == "/status":
            next_in = (
                max(0, int(self._next_check_at - time.monotonic()))
                if self._next_check_at is not None
                else None
            )
            self.telegram_client.send_message(
                format_status_message(
                    config=self.config,
                    started_at=self.started_at,
                    now=datetime.now(timezone.utc),
                    last_checked_at=self.last_checked_at,
                    last_result=self.last_result,
                    alerts_sent=self.alerts_sent,
                    next_check_in_seconds=next_in,
                ),
                chat_id=chat_id,
            )
            return

        if command in {"/signal", "/price"}:
            try:
                result = self.evaluate_now(use_cache=True)
            except (TwelveDataError, ValueError) as exc:
                logger.warning("Failed to evaluate /signal command: %s", exc)
                self.telegram_client.send_message(
                    f"⚠️ Could not fetch the latest {self.config.symbol} signal right now. Please try again shortly.",
                    chat_id=chat_id,
                )
                return

            self.telegram_client.send_message(
                format_signal_message(result, self.config, heading_prefix="Current Signal"),
                chat_id=chat_id,
            )
            return

        self.telegram_client.send_message(
            "Unknown command. Send /help to see available commands.",
            chat_id=chat_id,
        )

    def _sleep_interruptibly(self, seconds: float) -> None:
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_requested:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(1.0, remaining))

    def run_forever(self) -> None:
        """Run scheduled checks and Telegram command polling until interrupted."""
        def _handle_signal(signum: int, _frame: Any) -> None:
            logger.info("Received signal %s; shutting down gracefully.", signum)
            self.request_stop()

        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

        if self.telegram_client is not None and self.config.enable_telegram_commands:
            try:
                self.update_offset = self.telegram_client.drain_pending_updates()
            except TelegramError as exc:
                logger.warning("Could not drain pending Telegram updates on startup: %s", exc)

        if self.telegram_client is not None and self.config.send_startup_message:
            try:
                self.telegram_client.send_message(format_startup_message(self.config))
            except TelegramError as exc:
                logger.warning("Could not send startup message: %s", exc)

        self._next_check_at = time.monotonic()
        logger.info(
            "Starting %s (%s) signal bot; interval=%ss commands=%s",
            self.config.symbol,
            self.config.candle_interval,
            self.config.check_interval_seconds,
            self.config.enable_telegram_commands,
        )

        while not self._stop_requested:
            now_monotonic = time.monotonic()
            if now_monotonic >= self._next_check_at:
                try:
                    self.run_scheduled_check(dry_run=False)
                except (TwelveDataError, TelegramError, ValueError) as exc:
                    logger.error("Scheduled check failed: %s", exc)
                self._next_check_at = time.monotonic() + self.config.check_interval_seconds

            remaining = self._next_check_at - time.monotonic()
            if remaining <= 0:
                continue

            if self.telegram_client is not None and self.config.enable_telegram_commands:
                poll_timeout = min(15, max(0, int(remaining)))
                try:
                    updates = self.telegram_client.get_updates(
                        offset=self.update_offset,
                        timeout=poll_timeout,
                    )
                    for update in updates:
                        update_id = update.get("update_id")
                        if isinstance(update_id, int):
                            self.update_offset = update_id + 1
                        try:
                            self.handle_telegram_update(update)
                        except TelegramError as exc:
                            logger.error("Failed handling Telegram update: %s", exc)
                except TelegramError as exc:
                    logger.warning("Telegram polling error: %s", exc)
                    self._sleep_interruptibly(min(5.0, max(0.5, remaining)))
            else:
                self._sleep_interruptibly(min(15.0, remaining))
