"""Environment configuration loading and validation for the XAU/USD signal bot."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re

from dotenv import load_dotenv

_BOT_PREFIX_RE = re.compile(r"^bot(?=\d{6,16}:)", re.IGNORECASE)
_ENV_BOT_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]+$")
_ENV_CHAT_ID_RE = re.compile(r"^-?\d+$")

SUPPORTED_INTERVALS = {
    "1min",
    "5min",
    "10min",
    "15min",
    "30min",
    "45min",
    "1h",
    "2h",
    "4h",
    "8h",
    "1day",
    "1week",
    "1month",
}

PLACEHOLDER_VALUES = {
    "",
    "your_telegram_bot_token_here",
    "your_telegram_chat_id_here",
    "your_twelvedata_api_key_here",
}

VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


class ConfigError(ValueError):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class BotConfig:
    """Validated runtime settings for the signal bot."""

    twelve_data_api_key: str
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    symbol: str = "XAU/USD"
    candle_interval: str = "10min"
    check_interval_seconds: int = 600
    candle_outputsize: int = 200
    ema_fast_period: int = 9
    ema_slow_period: int = 21
    ema_trend_period: int = 50
    rsi_period: int = 14
    rsi_buy_min: float = 52.0
    rsi_overbought: float = 70.0
    rsi_oversold: float = 30.0
    rsi_sell_max: float = 48.0
    adx_period: int = 14
    adx_min: float = 18.0
    macd_fast_period: int = 12
    macd_slow_period: int = 26
    macd_signal_period: int = 9
    min_confidence: int = 75
    atr_period: int = 14
    atr_sl_multiplier: float = 1.6
    atr_tp1_multiplier: float = 0.75
    atr_tp2_multiplier: float = 1.8
    send_startup_message: bool = True
    enable_telegram_commands: bool = True
    log_level: str = "INFO"
    signal_cache_ttl_seconds: int = 45
    enable_web_portal: bool = False
    web_host: str = "127.0.0.1"
    web_port: int = 8080
    connections_file: str = "data/connected_bots.json"
    telegram_chat_ids: tuple[str, ...] = ()
    admin_chat_id: str = ""
    enable_access_requests: bool = True
    respect_market_hours: bool = True
    max_candle_age_minutes: int = 45
    enable_daily_recap: bool = True
    enable_weekly_recap: bool = True
    recap_candle_outputsize: int = 800
    lot_contract_size: float = 100.0
    enable_tp_sl_alerts: bool = True
    signal_state_file: str = "data/signal_state.json"
    enable_htf_confirmation: bool = True
    htf_ema_fast_period: int = 9
    htf_ema_slow_period: int = 21
    enable_session_filter: bool = True
    session_start_hour_utc: int = 7
    session_end_hour_utc: int = 20
    enable_news_filter: bool = True
    enable_live_news_feed: bool = True
    news_blackout_before_minutes: int = 20
    news_blackout_after_minutes: int = 20
    news_events_utc: str = ""

    def __post_init__(self) -> None:
        if self.telegram_chat_ids:
            ids = tuple(
                dict.fromkeys(str(cid).strip() for cid in self.telegram_chat_ids if str(cid).strip())
            )
            object.__setattr__(self, "telegram_chat_ids", ids)
            if not self.telegram_chat_id and ids:
                object.__setattr__(self, "telegram_chat_id", ids[0])
        elif self.telegram_chat_id:
            parsed = parse_chat_id_list(self.telegram_chat_id)
            object.__setattr__(self, "telegram_chat_ids", parsed)
            if parsed:
                object.__setattr__(self, "telegram_chat_id", parsed[0])

        if not self.admin_chat_id and self.telegram_chat_ids:
            first_private = next(
                (cid for cid in self.telegram_chat_ids if not cid.startswith("-")),
                self.telegram_chat_ids[0],
            )
            object.__setattr__(self, "admin_chat_id", first_private)


def _parse_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}.") from exc


def _parse_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}.") from exc


def _parse_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(
        f"{name} must be a boolean (true/false/1/0/yes/no/on/off), got {raw!r}."
    )


def _clean_secret(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        value = value[1:-1].strip()
    return value


def _is_missing_or_placeholder(value: str) -> bool:
    return value.strip() in PLACEHOLDER_VALUES


def parse_chat_id_list(raw: str) -> tuple[str, ...]:
    """Parse one or more Chat IDs separated by commas, semicolons, or whitespace."""
    cleaned = _clean_secret(raw)
    if not cleaned:
        return ()
    tokens = [part.strip() for part in re.split(r"[,;\s]+", cleaned) if part.strip()]
    result: list[str] = []
    for token in tokens:
        item = _clean_secret(token)
        if not item or _is_missing_or_placeholder(item):
            continue
        if item not in result:
            result.append(item)
    return tuple(result)


def _has_saved_connections(connections_file: str) -> bool:
    path = Path(connections_file)
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, list):
        return False
    return any(
        isinstance(item, dict)
        and str(item.get("bot_token", "")).strip()
        and str(item.get("chat_id", "")).strip()
        for item in data
    )


def load_config(
    env_file: str | None = None,
    require_telegram: bool = True,
    require_twelvedata: bool = True,
) -> BotConfig:
    """Load and validate bot configuration from environment variables and optional .env file."""
    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=True)
    else:
        load_dotenv(override=False)

    raw_td_key = _clean_secret(os.getenv("TWELVE_DATA_API_KEY", ""))
    raw_tg_token = _BOT_PREFIX_RE.sub("", _clean_secret(os.getenv("TELEGRAM_BOT_TOKEN", "")))
    primary_ids = parse_chat_id_list(os.getenv("TELEGRAM_CHAT_ID", ""))
    extra_ids = parse_chat_id_list(os.getenv("ALLOWED_CHAT_IDS", ""))
    raw_admin_chat = _clean_secret(os.getenv("ADMIN_CHAT_ID", ""))
    admin_chat_input = "" if _is_missing_or_placeholder(raw_admin_chat) else raw_admin_chat
    enable_access_requests = _parse_bool("ENABLE_ACCESS_REQUESTS", True)

    twelve_data_api_key = "" if _is_missing_or_placeholder(raw_td_key) else raw_td_key
    telegram_bot_token = "" if _is_missing_or_placeholder(raw_tg_token) else raw_tg_token

    combined_ids: list[str] = []
    if admin_chat_input:
        combined_ids.append(admin_chat_input)
    for cid in (*primary_ids, *extra_ids):
        if cid not in combined_ids:
            combined_ids.append(cid)
    telegram_chat_ids = tuple(combined_ids)
    telegram_chat_id = telegram_chat_ids[0] if telegram_chat_ids else ""
    resolved_admin_chat_id = admin_chat_input or next(
        (cid for cid in telegram_chat_ids if not cid.startswith("-")),
        telegram_chat_id,
    )

    connections_file = (
        os.getenv("CONNECTIONS_FILE", "data/connected_bots.json").strip()
        or "data/connected_bots.json"
    )

    raw_enable_web = os.getenv("ENABLE_WEB_PORTAL")
    if raw_enable_web is None or raw_enable_web.strip() == "":
        enable_web_portal = bool(os.getenv("PORT", "").strip())
    else:
        enable_web_portal = _parse_bool("ENABLE_WEB_PORTAL", False)

    web_host = os.getenv("WEB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    raw_web_port = os.getenv("WEB_PORT")
    if raw_web_port is None or raw_web_port.strip() == "":
        raw_port = os.getenv("PORT", "").strip()
        if raw_port:
            try:
                web_port = int(raw_port)
            except ValueError as exc:
                raise ConfigError(f"PORT must be an integer, got {raw_port!r}.") from exc
        else:
            web_port = 8080
    else:
        web_port = _parse_int("WEB_PORT", 8080)

    has_connections = _has_saved_connections(connections_file)

    missing: list[str] = []
    if require_twelvedata and not twelve_data_api_key:
        missing.append("TWELVE_DATA_API_KEY")
    if require_telegram and not enable_web_portal and not has_connections:
        if not telegram_bot_token:
            missing.append("TELEGRAM_BOT_TOKEN")
        if not telegram_chat_id:
            missing.append("TELEGRAM_CHAT_ID")

    if missing:
        raise ConfigError(
            "Missing or placeholder required environment variable(s): "
            + ", ".join(missing)
            + ". On bot-hosting.net, add them in the 'Environment' tab (with Secret checked). "
            "Locally, run `python main.py --web` or `python main.py --setup`."
        )

    if telegram_bot_token:
        if telegram_bot_token.startswith("@") or "t.me/" in telegram_bot_token.lower():
            raise ConfigError(
                "TELEGRAM_BOT_TOKEN looks like a bot username or link. "
                "Paste the HTTP API Token containing ':' from @BotFather."
            )
        if not _ENV_BOT_TOKEN_RE.match(telegram_bot_token):
            raise ConfigError(
                "TELEGRAM_BOT_TOKEN must be formatted like '123456789:ABCdef...' (digits, ':', token) "
                "with no spaces. Copy the full HTTP API Token from @BotFather."
            )

    bot_id = telegram_bot_token.split(":", 1)[0] if telegram_bot_token else ""
    for cid in telegram_chat_ids:
        if cid.startswith("@") or not _ENV_CHAT_ID_RE.match(cid):
            raise ConfigError(
                f"TELEGRAM_CHAT_ID entry {cid!r} must be numbers only (e.g. 987654321 or -1001234567890), "
                "not an @username. Message @userinfobot on Telegram to get your numeric ID."
            )
        if bot_id and cid == bot_id:
            raise ConfigError(
                "TELEGRAM_CHAT_ID matches your Bot's own ID (the digits before ':' in "
                "TELEGRAM_BOT_TOKEN). Use your personal Chat ID from @userinfobot instead."
            )

    symbol = os.getenv("SYMBOL", "XAU/USD").strip() or "XAU/USD"
    candle_interval = os.getenv("CANDLE_INTERVAL", "10min").strip() or "10min"
    check_interval_seconds = _parse_int("CHECK_INTERVAL_SECONDS", 600)
    candle_outputsize = _parse_int("CANDLE_OUTPUTSIZE", 200)

    ema_fast_period = _parse_int("EMA_FAST_PERIOD", 9)
    ema_slow_period = _parse_int("EMA_SLOW_PERIOD", 21)
    ema_trend_period = _parse_int("EMA_TREND_PERIOD", 50)
    rsi_period = _parse_int("RSI_PERIOD", 14)
    rsi_buy_min = _parse_float("RSI_BUY_MIN", 52.0)
    rsi_overbought = _parse_float("RSI_OVERBOUGHT", 70.0)
    rsi_oversold = _parse_float("RSI_OVERSOLD", 30.0)
    rsi_sell_max = _parse_float("RSI_SELL_MAX", 48.0)
    adx_period = _parse_int("ADX_PERIOD", 14)
    adx_min = _parse_float("ADX_MIN", 18.0)
    macd_fast_period = _parse_int("MACD_FAST_PERIOD", 12)
    macd_slow_period = _parse_int("MACD_SLOW_PERIOD", 26)
    macd_signal_period = _parse_int("MACD_SIGNAL_PERIOD", 9)
    min_confidence = _parse_int("MIN_CONFIDENCE", 75)
    atr_period = _parse_int("ATR_PERIOD", 14)
    atr_sl_multiplier = _parse_float("ATR_SL_MULTIPLIER", 1.6)
    atr_tp1_multiplier = _parse_float("ATR_TP1_MULTIPLIER", 0.75)

    raw_tp2 = os.getenv("ATR_TP2_MULTIPLIER")
    if raw_tp2 is None or raw_tp2.strip() == "":
        raw_legacy_tp = os.getenv("ATR_TP_MULTIPLIER")
        if raw_legacy_tp is not None and raw_legacy_tp.strip() != "":
            atr_tp2_multiplier = _parse_float("ATR_TP_MULTIPLIER", 1.8)
        else:
            atr_tp2_multiplier = 1.8
    else:
        atr_tp2_multiplier = _parse_float("ATR_TP2_MULTIPLIER", 1.8)

    send_startup_message = _parse_bool("SEND_STARTUP_MESSAGE", True)
    enable_telegram_commands = _parse_bool("ENABLE_TELEGRAM_COMMANDS", True)
    respect_market_hours = _parse_bool("RESPECT_MARKET_HOURS", True)
    max_candle_age_minutes = _parse_int("MAX_CANDLE_AGE_MINUTES", 45)
    enable_daily_recap = _parse_bool("ENABLE_DAILY_RECAP", True)
    enable_weekly_recap = _parse_bool("ENABLE_WEEKLY_RECAP", True)
    recap_candle_outputsize = _parse_int("RECAP_CANDLE_OUTPUTSIZE", 800)
    lot_contract_size = _parse_float("LOT_CONTRACT_SIZE", 100.0)
    enable_tp_sl_alerts = _parse_bool("ENABLE_TP_SL_ALERTS", True)
    signal_state_file = (
        os.getenv("SIGNAL_STATE_FILE", "data/signal_state.json").strip()
        or "data/signal_state.json"
    )
    enable_htf_confirmation = _parse_bool("ENABLE_HTF_CONFIRMATION", True)
    htf_ema_fast_period = _parse_int("HTF_EMA_FAST_PERIOD", 9)
    htf_ema_slow_period = _parse_int("HTF_EMA_SLOW_PERIOD", 21)
    enable_session_filter = _parse_bool("ENABLE_SESSION_FILTER", True)
    session_start_hour_utc = _parse_int("SESSION_START_HOUR_UTC", 7)
    session_end_hour_utc = _parse_int("SESSION_END_HOUR_UTC", 20)
    enable_news_filter = _parse_bool("ENABLE_NEWS_FILTER", True)
    enable_live_news_feed = _parse_bool("ENABLE_LIVE_NEWS_FEED", True)
    news_blackout_before_minutes = _parse_int("NEWS_BLACKOUT_BEFORE_MINUTES", 20)
    news_blackout_after_minutes = _parse_int("NEWS_BLACKOUT_AFTER_MINUTES", 20)
    news_events_utc = os.getenv("NEWS_EVENTS_UTC", "").strip()
    log_level = (os.getenv("LOG_LEVEL", "INFO").strip() or "INFO").upper()

    if candle_interval not in SUPPORTED_INTERVALS:
        supported = ", ".join(sorted(SUPPORTED_INTERVALS))
        raise ConfigError(
            f"Unsupported CANDLE_INTERVAL {candle_interval!r}. Supported: {supported}."
        )
    if check_interval_seconds < 10:
        raise ConfigError(
            f"CHECK_INTERVAL_SECONDS must be at least 10, got {check_interval_seconds}."
        )
    if ema_fast_period < 2:
        raise ConfigError(
            f"EMA_FAST_PERIOD must be at least 2, got {ema_fast_period}."
        )
    if ema_slow_period <= ema_fast_period:
        raise ConfigError(
            "EMA_SLOW_PERIOD must be greater than EMA_FAST_PERIOD "
            f"({ema_slow_period} <= {ema_fast_period})."
        )
    if ema_trend_period <= ema_slow_period:
        raise ConfigError(
            "EMA_TREND_PERIOD must be greater than EMA_SLOW_PERIOD "
            f"({ema_trend_period} <= {ema_slow_period})."
        )
    if rsi_period < 2:
        raise ConfigError(f"RSI_PERIOD must be at least 2, got {rsi_period}.")
    if adx_period < 2:
        raise ConfigError(f"ADX_PERIOD must be at least 2, got {adx_period}.")
    if not (0.0 <= adx_min <= 60.0):
        raise ConfigError(f"ADX_MIN must be between 0 and 60, got {adx_min}.")
    if macd_fast_period < 2:
        raise ConfigError(f"MACD_FAST_PERIOD must be at least 2, got {macd_fast_period}.")
    if macd_slow_period <= macd_fast_period:
        raise ConfigError(
            "MACD_SLOW_PERIOD must be greater than MACD_FAST_PERIOD "
            f"({macd_slow_period} <= {macd_fast_period})."
        )
    if macd_signal_period < 2:
        raise ConfigError(f"MACD_SIGNAL_PERIOD must be at least 2, got {macd_signal_period}.")
    if not (1 <= min_confidence <= 100):
        raise ConfigError(
            f"MIN_CONFIDENCE must be between 1 and 100, got {min_confidence}."
        )
    if atr_period < 2:
        raise ConfigError(f"ATR_PERIOD must be at least 2, got {atr_period}.")
    if not (
        0.0 <= rsi_oversold < rsi_sell_max <= rsi_buy_min < rsi_overbought <= 100.0
    ):
        raise ConfigError(
            "RSI thresholds must satisfy "
            "0 <= RSI_OVERSOLD < RSI_SELL_MAX <= RSI_BUY_MIN < RSI_OVERBOUGHT <= 100 "
            f"(got {rsi_oversold}, {rsi_sell_max}, {rsi_buy_min}, {rsi_overbought})."
        )
    if atr_sl_multiplier <= 0:
        raise ConfigError(
            f"ATR_SL_MULTIPLIER must be > 0, got {atr_sl_multiplier}."
        )
    if atr_tp1_multiplier <= 0:
        raise ConfigError(
            f"ATR_TP1_MULTIPLIER must be > 0, got {atr_tp1_multiplier}."
        )
    if atr_tp2_multiplier <= atr_tp1_multiplier:
        raise ConfigError(
            "ATR_TP2_MULTIPLIER must be greater than ATR_TP1_MULTIPLIER "
            f"({atr_tp2_multiplier} <= {atr_tp1_multiplier})."
        )
    if not (1 <= web_port <= 65535):
        raise ConfigError(f"WEB_PORT must be between 1 and 65535, got {web_port}.")

    min_outputsize = (
        max(
            ema_trend_period,
            macd_slow_period + macd_signal_period,
            adx_period * 2 + 1,
            rsi_period,
            atr_period,
        )
        + 5
    )
    if candle_outputsize < min_outputsize:
        raise ConfigError(
            f"CANDLE_OUTPUTSIZE must be at least {min_outputsize} for the configured "
            f"indicator periods, got {candle_outputsize}."
        )
    if candle_outputsize > 5000:
        raise ConfigError(
            f"CANDLE_OUTPUTSIZE must be <= 5000, got {candle_outputsize}."
        )
    if log_level not in VALID_LOG_LEVELS:
        allowed = ", ".join(sorted(VALID_LOG_LEVELS))
        raise ConfigError(f"LOG_LEVEL must be one of {allowed}, got {log_level!r}.")
    if max_candle_age_minutes < 0:
        raise ConfigError(
            f"MAX_CANDLE_AGE_MINUTES must be >= 0, got {max_candle_age_minutes}."
        )
    if recap_candle_outputsize < min_outputsize or recap_candle_outputsize > 5000:
        raise ConfigError(
            f"RECAP_CANDLE_OUTPUTSIZE must be between {min_outputsize} and 5000, "
            f"got {recap_candle_outputsize}."
        )
    if lot_contract_size <= 0:
        raise ConfigError(
            f"LOT_CONTRACT_SIZE must be > 0, got {lot_contract_size}."
        )
    if htf_ema_fast_period < 2:
        raise ConfigError(
            f"HTF_EMA_FAST_PERIOD must be at least 2, got {htf_ema_fast_period}."
        )
    if htf_ema_slow_period <= htf_ema_fast_period:
        raise ConfigError(
            "HTF_EMA_SLOW_PERIOD must be greater than HTF_EMA_FAST_PERIOD "
            f"({htf_ema_slow_period} <= {htf_ema_fast_period})."
        )
    if not (0 <= session_start_hour_utc <= 23) or not (0 <= session_end_hour_utc <= 23):
        raise ConfigError(
            "SESSION_START_HOUR_UTC and SESSION_END_HOUR_UTC must be between 0 and 23."
        )
    if not (0 <= news_blackout_before_minutes <= 240) or not (0 <= news_blackout_after_minutes <= 240):
        raise ConfigError(
            "NEWS_BLACKOUT_BEFORE_MINUTES and NEWS_BLACKOUT_AFTER_MINUTES must be between 0 and 240."
        )

    return BotConfig(
        twelve_data_api_key=twelve_data_api_key,
        telegram_bot_token=telegram_bot_token,
        telegram_chat_id=telegram_chat_id,
        symbol=symbol,
        candle_interval=candle_interval,
        check_interval_seconds=check_interval_seconds,
        candle_outputsize=candle_outputsize,
        ema_fast_period=ema_fast_period,
        ema_slow_period=ema_slow_period,
        ema_trend_period=ema_trend_period,
        rsi_period=rsi_period,
        rsi_buy_min=rsi_buy_min,
        rsi_overbought=rsi_overbought,
        rsi_oversold=rsi_oversold,
        rsi_sell_max=rsi_sell_max,
        adx_period=adx_period,
        adx_min=adx_min,
        macd_fast_period=macd_fast_period,
        macd_slow_period=macd_slow_period,
        macd_signal_period=macd_signal_period,
        min_confidence=min_confidence,
        atr_period=atr_period,
        atr_sl_multiplier=atr_sl_multiplier,
        atr_tp1_multiplier=atr_tp1_multiplier,
        atr_tp2_multiplier=atr_tp2_multiplier,
        send_startup_message=send_startup_message,
        enable_telegram_commands=enable_telegram_commands,
        log_level=log_level,
        enable_web_portal=enable_web_portal,
        web_host=web_host,
        web_port=web_port,
        connections_file=connections_file,
        telegram_chat_ids=telegram_chat_ids,
        admin_chat_id=resolved_admin_chat_id,
        enable_access_requests=enable_access_requests,
        respect_market_hours=respect_market_hours,
        max_candle_age_minutes=max_candle_age_minutes,
        enable_daily_recap=enable_daily_recap,
        enable_weekly_recap=enable_weekly_recap,
        recap_candle_outputsize=recap_candle_outputsize,
        lot_contract_size=lot_contract_size,
        enable_tp_sl_alerts=enable_tp_sl_alerts,
        signal_state_file=signal_state_file,
        enable_htf_confirmation=enable_htf_confirmation,
        htf_ema_fast_period=htf_ema_fast_period,
        htf_ema_slow_period=htf_ema_slow_period,
        enable_session_filter=enable_session_filter,
        session_start_hour_utc=session_start_hour_utc,
        session_end_hour_utc=session_end_hour_utc,
        enable_news_filter=enable_news_filter,
        enable_live_news_feed=enable_live_news_feed,
        news_blackout_before_minutes=news_blackout_before_minutes,
        news_blackout_after_minutes=news_blackout_after_minutes,
        news_events_utc=news_events_utc,
    )
