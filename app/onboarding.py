"""Beginner-friendly validation, Chat ID auto-detection, and multi-bot registry."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
from typing import Any

import requests

from app.config import BotConfig, PLACEHOLDER_VALUES
from app.telegram_bot import TelegramClient, TelegramError
from app.twelvedata import TwelveDataClient, TwelveDataError

_BOT_TOKEN_RE = re.compile(r"^\d{6,16}:[A-Za-z0-9_-]{25,}$")
_CHAT_ID_RE = re.compile(r"^-?\d{4,16}$")
_BOT_PREFIX_RE = re.compile(r"^bot(?=\d{6,16}:)", re.IGNORECASE)


class OnboardingValidationError(ValueError):
    """Human-friendly onboarding validation error with step and fix hint."""

    def __init__(self, step: str, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.step = step
        self.hint = hint

    def to_dict(self) -> dict[str, str]:
        return {"step": self.step, "error": str(self), "hint": self.hint}


def _strip_quotes(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1].strip()
    return value


def sanitize_and_validate_bot_token(raw_token: str) -> str:
    """Clean common copy-paste mistakes and validate Telegram bot token format."""
    cleaned = _strip_quotes(raw_token)
    cleaned = _BOT_PREFIX_RE.sub("", cleaned)

    if not cleaned or cleaned in PLACEHOLDER_VALUES:
        raise OnboardingValidationError(
            step="token",
            message="Bot Token is empty.",
            hint="Open @BotFather in Telegram, send /newbot (or /mybots), and copy the HTTP API Token.",
        )

    if cleaned.startswith("@") or "t.me/" in cleaned.lower():
        raise OnboardingValidationError(
            step="token",
            message="You entered a bot username or link instead of the API Token.",
            hint="Open @BotFather and copy the long code with a colon (example: 123456789:ABCdefGHI_jklMNO-pqrSTUvwxYZ12345).",
        )

    if ":" not in cleaned:
        raise OnboardingValidationError(
            step="token",
            message="That does not look like a Telegram Bot Token (missing the ':' colon).",
            hint="A real token always has numbers, a colon (:), then letters/numbers (example: 123456789:ABCdef...).",
        )

    if not _BOT_TOKEN_RE.match(cleaned):
        raise OnboardingValidationError(
            step="token",
            message="The Bot Token format looks incomplete or has extra characters.",
            hint="Copy the entire token from @BotFather without spaces or extra words.",
        )

    return cleaned


def sanitize_and_validate_chat_id(
    raw_chat_id: str,
    bot_token: str | None = None,
) -> str:
    """Clean common copy-paste mistakes and validate Telegram numeric Chat ID."""
    cleaned = _strip_quotes(raw_chat_id)

    if not cleaned or cleaned in PLACEHOLDER_VALUES:
        raise OnboardingValidationError(
            step="chat_id",
            message="Chat ID is empty.",
            hint="Open your new bot in Telegram, tap START, then click 'Auto-Detect My Chat ID' (or get it from @userinfobot).",
        )

    if cleaned.startswith("@") or "t.me/" in cleaned.lower():
        raise OnboardingValidationError(
            step="chat_id",
            message="A Chat ID must be numbers only, not an @username or link.",
            hint="Use 'Auto-Detect My Chat ID' or send /start to @userinfobot to see your numeric ID (example: 123456789 or -1001234567890).",
        )

    if not _CHAT_ID_RE.match(cleaned):
        raise OnboardingValidationError(
            step="chat_id",
            message="Chat ID should contain only digits (and an optional leading '-' for groups/channels).",
            hint="Remove spaces or letters. Personal IDs look like 123456789; channels/supergroups start with -100.",
        )

    if bot_token:
        try:
            validated_token = sanitize_and_validate_bot_token(bot_token)
            bot_id = validated_token.split(":", 1)[0]
            if cleaned == bot_id:
                raise OnboardingValidationError(
                    step="chat_id",
                    message="That number is your Bot's own ID, not your personal Chat ID!",
                    hint="Telegram bots cannot message themselves. Open your bot in Telegram, tap START, and click 'Auto-Detect My Chat ID' (or ask @userinfobot).",
                )
        except OnboardingValidationError as exc:
            if exc.step == "chat_id":
                raise

    return cleaned


def verify_bot_token(
    raw_token: str,
    session: requests.Session | None = None,
) -> dict[str, str]:
    """Verify a Telegram Bot Token live via getMe."""
    token = sanitize_and_validate_bot_token(raw_token)
    client = TelegramClient(bot_token=token, default_chat_id="0", session=session, timeout=15.0)
    try:
        info = client.get_me()
    except TelegramError as exc:
        raise OnboardingValidationError(
            step="telegram",
            message="Telegram rejected this Bot Token.",
            hint="Double-check that you copied the full token from @BotFather and did not revoke it. "
            f"Details: {exc}",
        ) from exc

    return {
        "bot_id": str(info.get("id", "")),
        "username": str(info.get("username", "")),
        "first_name": str(info.get("first_name", "")),
    }


def _extract_chat_from_update(update: dict[str, Any]) -> dict[str, Any] | None:
    for key in ("message", "edited_message", "channel_post", "my_chat_member"):
        payload = update.get(key)
        if not isinstance(payload, dict):
            continue
        chat = payload.get("chat")
        if not isinstance(chat, dict):
            continue
        sender = payload.get("from")
        if isinstance(sender, dict) and sender.get("is_bot") is True and key == "message":
            continue
        if chat.get("id") is not None:
            return chat
    return None


def auto_detect_chat_id(
    raw_token: str,
    session: requests.Session | None = None,
) -> dict[str, str]:
    """Auto-detect the user's numeric Chat ID from recent updates sent to their bot."""
    bot_info = verify_bot_token(raw_token, session=session)
    token = sanitize_and_validate_bot_token(raw_token)
    client = TelegramClient(bot_token=token, default_chat_id="0", session=session, timeout=15.0)

    try:
        updates = client.get_updates(timeout=0)
    except TelegramError as exc:
        raise OnboardingValidationError(
            step="chat_id",
            message="Could not check Telegram for your Chat ID right now.",
            hint=str(exc),
        ) from exc

    for update in reversed(updates):
        chat = _extract_chat_from_update(update)
        if chat is None:
            continue
        chat_id = str(chat["id"])
        if chat_id == bot_info["bot_id"]:
            continue
        title = (
            str(chat.get("title") or "").strip()
            or " ".join(
                part
                for part in (
                    str(chat.get("first_name") or "").strip(),
                    str(chat.get("last_name") or "").strip(),
                )
                if part
            )
            or str(chat.get("username") or "").strip()
            or f"Chat {chat_id}"
        )
        return {
            "chat_id": chat_id,
            "chat_title": title,
            "chat_type": str(chat.get("type", "private")),
            "bot_username": bot_info["username"],
        }

    handle = f"@{bot_info['username']}" if bot_info["username"] else "your new bot"
    raise OnboardingValidationError(
        step="chat_id",
        message=f"No message found in {handle} yet!",
        hint=f"Open {handle} in Telegram, tap START (or send 'hi'), and click 'Auto-Detect My Chat ID' again.",
    )


def verify_twelvedata_key(
    api_key: str,
    symbol: str = "XAU/USD",
    session: requests.Session | None = None,
) -> float:
    """Verify a Twelve Data API key by fetching 2 recent candles and returning latest close."""
    cleaned = _strip_quotes(api_key)
    if not cleaned or cleaned in PLACEHOLDER_VALUES:
        raise OnboardingValidationError(
            step="twelvedata",
            message="Twelve Data API key is empty.",
            hint="Get a free API key at https://twelvedata.com/ and paste it here.",
        )

    client = TwelveDataClient(api_key=cleaned, session=session, timeout=15.0)
    try:
        candles = client.fetch_candles(symbol=symbol, interval="5min", outputsize=2)
    except TwelveDataError as exc:
        raise OnboardingValidationError(
            step="twelvedata",
            message="Twelve Data rejected this API key or market request.",
            hint=str(exc),
        ) from exc

    return candles[-1].close


@dataclass
class ConnectedBot:
    """Represents one connected user's Telegram bot and target Chat ID."""

    bot_token: str
    chat_id: str
    bot_username: str = ""
    label: str = ""
    alerts_enabled: bool = True
    connected_at: str = ""

    @property
    def masked_token(self) -> str:
        if ":" not in self.bot_token:
            return "****"
        prefix = self.bot_token.split(":", 1)[0]
        return f"{prefix}:****"

    @property
    def key(self) -> tuple[str, str]:
        return (self.bot_token, str(self.chat_id))


class BotConnectionStore:
    """Thread-safe JSON registry storing connected user bots with restrictive permissions."""

    def __init__(self, file_path: str = "data/connected_bots.json") -> None:
        self.file_path = Path(file_path)
        self._lock = threading.Lock()

    def _load_raw(self) -> list[ConnectedBot]:
        if not self.file_path.is_file():
            return []
        try:
            payload = json.loads(self.file_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(payload, list):
            return []

        items: list[ConnectedBot] = []
        for entry in payload:
            if not isinstance(entry, dict):
                continue
            token = str(entry.get("bot_token", "")).strip()
            chat_id = str(entry.get("chat_id", "")).strip()
            if not token or not chat_id:
                continue
            items.append(
                ConnectedBot(
                    bot_token=token,
                    chat_id=chat_id,
                    bot_username=str(entry.get("bot_username", "")).strip(),
                    label=str(entry.get("label", "")).strip(),
                    alerts_enabled=bool(entry.get("alerts_enabled", True)),
                    connected_at=str(entry.get("connected_at", "")).strip(),
                )
            )
        return items

    def _save_raw(self, items: list[ConnectedBot]) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.file_path.with_suffix(".tmp")
        data = json.dumps([asdict(item) for item in items], indent=2)
        tmp_path.write_text(data, encoding="utf-8")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, self.file_path)
        try:
            os.chmod(self.file_path, 0o600)
        except OSError:
            pass

    def list_bots(self, include_env_config: BotConfig | None = None) -> list[ConnectedBot]:
        """Return all stored bots merged with optional .env single-bot or multi-chat IDs."""
        with self._lock:
            items = self._load_raw()

        seen = {item.key for item in items}
        env_items: list[ConnectedBot] = []
        if include_env_config is not None and include_env_config.telegram_bot_token:
            env_chat_ids = include_env_config.telegram_chat_ids or (
                (str(include_env_config.telegram_chat_id),)
                if include_env_config.telegram_chat_id
                else ()
            )
            admin_id = str(include_env_config.admin_chat_id)
            for cid in env_chat_ids:
                env_key = (include_env_config.telegram_bot_token, str(cid))
                if env_key in seen:
                    continue
                seen.add(env_key)
                label = "Admin (.env)" if str(cid) == admin_id else "Allowed (.env)"
                env_items.append(
                    ConnectedBot(
                        bot_token=include_env_config.telegram_bot_token,
                        chat_id=str(cid),
                        label=label,
                        alerts_enabled=True,
                        connected_at="",
                    )
                )
        return env_items + items

    def upsert_bot(self, bot: ConnectedBot) -> ConnectedBot:
        """Insert or update a connected bot entry atomically."""
        with self._lock:
            items = self._load_raw()
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            record = ConnectedBot(
                bot_token=bot.bot_token,
                chat_id=str(bot.chat_id),
                bot_username=bot.bot_username,
                label=bot.label or (f"@{bot.bot_username}" if bot.bot_username else f"Chat {bot.chat_id}"),
                alerts_enabled=bot.alerts_enabled,
                connected_at=bot.connected_at or now_iso,
            )
            updated = False
            for idx, existing in enumerate(items):
                if existing.key == record.key:
                    items[idx] = record
                    updated = True
                    break
            if not updated:
                items.append(record)
            self._save_raw(items)
            return record

    def set_alerts_enabled(self, bot_token: str, chat_id: str, enabled: bool) -> bool:
        """Toggle push alerts for a specific connected bot; return True if updated."""
        target = (bot_token, str(chat_id))
        with self._lock:
            items = self._load_raw()
            for idx, existing in enumerate(items):
                if existing.key == target:
                    items[idx] = ConnectedBot(
                        bot_token=existing.bot_token,
                        chat_id=existing.chat_id,
                        bot_username=existing.bot_username,
                        label=existing.label,
                        alerts_enabled=enabled,
                        connected_at=existing.connected_at,
                    )
                    self._save_raw(items)
                    return True
        return False

    def remove_bot(self, bot_token: str, chat_id: str) -> bool:
        """Remove a bot connection from the store."""
        target = (bot_token, str(chat_id))
        with self._lock:
            items = self._load_raw()
            filtered = [item for item in items if item.key != target]
            if len(filtered) == len(items):
                return False
            self._save_raw(filtered)
            return True
