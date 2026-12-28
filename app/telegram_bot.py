"""Minimal Telegram Bot API client with token redaction and long-polling support."""

from __future__ import annotations

from typing import Any

import requests

TELEGRAM_API_BASE = "https://api.telegram.org"


class TelegramError(RuntimeError):
    """Raised when a Telegram Bot API call fails."""


def _redact_token(text: str, token: str) -> str:
    if not token:
        return text
    return text.replace(token, "***REDACTED***")


class TelegramClient:
    """Lightweight HTTP wrapper around Telegram Bot API."""

    def __init__(
        self,
        bot_token: str,
        default_chat_id: str,
        session: requests.Session | None = None,
        timeout: float = 20.0,
    ) -> None:
        self._bot_token = bot_token
        self.default_chat_id = str(default_chat_id)
        self._session = session or requests.Session()
        self._timeout = timeout

    def _url(self, method: str) -> str:
        return f"{TELEGRAM_API_BASE}/bot{self._bot_token}/{method}"

    def _request(
        self,
        method: str,
        payload: dict[str, Any],
        timeout: float | None = None,
    ) -> Any:
        try:
            response = self._session.post(
                self._url(method),
                json=payload,
                timeout=self._timeout if timeout is None else timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            sanitized = _redact_token(str(exc), self._bot_token)
            raise TelegramError(f"Telegram API {method} request failed: {sanitized}") from exc

        try:
            data = response.json()
        except ValueError as exc:
            sanitized = _redact_token(str(exc), self._bot_token)
            raise TelegramError(f"Telegram API {method} returned invalid JSON: {sanitized}") from exc

        if not isinstance(data, dict) or not data.get("ok"):
            description = _redact_token(str(data.get("description", "Unknown error") if isinstance(data, dict) else data), self._bot_token)
            raise TelegramError(f"Telegram API {method} error: {description}")

        return data.get("result")

    def send_message(
        self,
        text: str,
        chat_id: str | None = None,
        parse_mode: str = "HTML",
    ) -> dict[str, Any]:
        """Send a message to the configured Telegram chat."""
        payload = {
            "chat_id": self.default_chat_id if chat_id is None else str(chat_id),
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": True,
        }
        result = self._request("sendMessage", payload)
        return result if isinstance(result, dict) else {}

    def get_updates(
        self,
        offset: int | None = None,
        timeout: int = 10,
    ) -> list[dict[str, Any]]:
        """Fetch incoming bot updates via long-polling."""
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "channel_post"],
        }
        if offset is not None:
            payload["offset"] = offset
        result = self._request("getUpdates", payload, timeout=max(self._timeout, timeout + 10))
        return result if isinstance(result, list) else []

    def drain_pending_updates(self) -> int | None:
        """Advance past stale queued updates on startup and return the next offset."""
        updates = self.get_updates(offset=-1, timeout=0)
        if not updates:
            return None
        last_update_id = updates[-1].get("update_id")
        if isinstance(last_update_id, int):
            return last_update_id + 1
        return None
