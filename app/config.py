"""Environment configuration loading and validation for the XAU/USD signal bot."""

from __future__ import annotations

from dataclasses import dataclass
import os

from dotenv import load_dotenv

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
    candle_outputsize: int = 60
    ema_fast_period: int = 9
    ema_slow_period: int = 21
    rsi_period: int = 14
    rsi_buy_min: float = 50.0
    rsi_overbought: float = 70.0
    rsi_oversold: float = 30.0
    rsi_sell_max: float = 50.0
    atr_period: int = 14
    atr_sl_multiplier: float = 1.5
    atr_tp_multiplier: float = 2.5
    send_startup_message: bool = True
    enable_telegram_commands: bool = True
    log_level: str = "INFO"
    signal_cache_ttl_seconds: int = 45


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


def _is_missing_or_placeholder(value: str) -> bool:
    return value.strip() in PLACEHOLDER_VALUES


def load_config(
    env_file: str | None = None,
    require_telegram: bool = True,
) -> BotConfig:
    """Load and validate bot configuration from environment variables and optional .env file."""
    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=True)
    else:
        load_dotenv(override=False)

    twelve_data_api_key = os.getenv("TWELVE_DATA_API_KEY", "").strip()
    telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    missing: list[str] = []
    if _is_missing_or_placeholder(twelve_data_api_key):
        missing.append("TWELVE_DATA_API_KEY")
    if require_telegram:
        if _is_missing_or_placeholder(telegram_bot_token):
            missing.append("TELEGRAM_BOT_TOKEN")
        if _is_missing_or_placeholder(telegram_chat_id):
            missing.append("TELEGRAM_CHAT_ID")

    if missing:
        raise ConfigError(
            "Missing or placeholder required environment variable(s): "
            + ", ".join(missing)
            + ". Copy .env.example to .env and fill in real values."
        )

    symbol = os.getenv("SYMBOL", "XAU/USD").strip() or "XAU/USD"
    candle_interval = os.getenv("CANDLE_INTERVAL", "10min").strip() or "10min"
    check_interval_seconds = _parse_int("CHECK_INTERVAL_SECONDS", 600)
    candle_outputsize = _parse_int("CANDLE_OUTPUTSIZE", 60)

    ema_fast_period = _parse_int("EMA_FAST_PERIOD", 9)
    ema_slow_period = _parse_int("EMA_SLOW_PERIOD", 21)
    rsi_period = _parse_int("RSI_PERIOD", 14)
    rsi_buy_min = _parse_float("RSI_BUY_MIN", 50.0)
    rsi_overbought = _parse_float("RSI_OVERBOUGHT", 70.0)
    rsi_oversold = _parse_float("RSI_OVERSOLD", 30.0)
    rsi_sell_max = _parse_float("RSI_SELL_MAX", 50.0)
    atr_period = _parse_int("ATR_PERIOD", 14)
    atr_sl_multiplier = _parse_float("ATR_SL_MULTIPLIER", 1.5)
    atr_tp_multiplier = _parse_float("ATR_TP_MULTIPLIER", 2.5)

    send_startup_message = _parse_bool("SEND_STARTUP_MESSAGE", True)
    enable_telegram_commands = _parse_bool("ENABLE_TELEGRAM_COMMANDS", True)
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
    if rsi_period < 2:
        raise ConfigError(f"RSI_PERIOD must be at least 2, got {rsi_period}.")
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
    if atr_tp_multiplier <= 0:
        raise ConfigError(
            f"ATR_TP_MULTIPLIER must be > 0, got {atr_tp_multiplier}."
        )

    min_outputsize = max(ema_slow_period, rsi_period, atr_period) + 10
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
        rsi_period=rsi_period,
        rsi_buy_min=rsi_buy_min,
        rsi_overbought=rsi_overbought,
        rsi_oversold=rsi_oversold,
        rsi_sell_max=rsi_sell_max,
        atr_period=atr_period,
        atr_sl_multiplier=atr_sl_multiplier,
        atr_tp_multiplier=atr_tp_multiplier,
        send_startup_message=send_startup_message,
        enable_telegram_commands=enable_telegram_commands,
        log_level=log_level,
    )
