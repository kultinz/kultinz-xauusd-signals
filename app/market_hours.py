"""Market hours, major holiday schedule, and stale-candle detection for XAU/USD and forex."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    _NY_TZ: ZoneInfo | None = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    _NY_TZ = None

_CRYPTO_BASES = {
    "BTC",
    "ETH",
    "SOL",
    "BNB",
    "XRP",
    "ADA",
    "DOGE",
    "LTC",
    "DOT",
    "AVAX",
    "LINK",
    "MATIC",
    "POL",
    "TRX",
    "SHIB",
    "TON",
    "SUI",
}

_INTERVAL_MINUTES = {
    "1min": 1,
    "5min": 5,
    "10min": 10,
    "15min": 15,
    "30min": 30,
    "45min": 45,
    "1h": 60,
    "2h": 120,
    "4h": 240,
    "8h": 480,
    "1day": 1440,
    "1week": 10080,
    "1month": 43200,
}


@dataclass(frozen=True)
class MarketStatus:
    """Snapshot describing whether a trading instrument's market is currently open."""

    is_open: bool
    reason: str
    next_open_utc: datetime | None = None


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _us_eastern_offset(utc_dt: datetime) -> timedelta:
    """Compute US Eastern UTC offset without external tzdata (2nd Sun Mar 07:00 UTC to 1st Sun Nov 06:00 UTC)."""
    utc = _ensure_utc(utc_dt)
    dst_start_date = _nth_weekday_of_month(utc.year, 3, 6, 2)
    dst_end_date = _nth_weekday_of_month(utc.year, 11, 6, 1)
    dst_start_utc = datetime(
        dst_start_date.year, dst_start_date.month, dst_start_date.day, 7, 0, tzinfo=timezone.utc
    )
    dst_end_utc = datetime(
        dst_end_date.year, dst_end_date.month, dst_end_date.day, 6, 0, tzinfo=timezone.utc
    )
    if dst_start_utc <= utc < dst_end_utc:
        return timedelta(hours=-4)
    return timedelta(hours=-5)


def _utc_to_ny(utc_dt: datetime) -> datetime:
    utc = _ensure_utc(utc_dt)
    if _NY_TZ is not None:
        return utc.astimezone(_NY_TZ)
    return utc.astimezone(timezone(_us_eastern_offset(utc)))


def _is_24_7_crypto(symbol: str) -> bool:
    clean = symbol.strip().upper()
    if not clean:
        return False
    if "/" in clean:
        base = clean.split("/", 1)[0].strip()
        return base in _CRYPTO_BASES
    for suffix in ("USDT", "USD"):
        if clean.endswith(suffix) and len(clean) > len(suffix):
            base = clean[: -len(suffix)]
            if base in _CRYPTO_BASES:
                return True
    return False


def _easter_sunday(year: int) -> date:
    """Compute Easter Sunday using the Anonymous Gregorian algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _full_close_holiday_name(trade_date: date) -> str | None:
    if (trade_date.month, trade_date.day) == (1, 1):
        return "New Year's Day Holiday"
    if (trade_date.month, trade_date.day) == (1, 2) and trade_date.weekday() == 0:
        return "New Year's Day (Observed) Holiday"
    if trade_date == _easter_sunday(trade_date.year) - timedelta(days=2):
        return "Good Friday Holiday"
    if (trade_date.month, trade_date.day) == (12, 25):
        return "Christmas Day Holiday"
    if (trade_date.month, trade_date.day) == (12, 26) and trade_date.weekday() == 0:
        return "Christmas Day (Observed) Holiday"
    return None


def _closed_reason_ny(ny_dt: datetime) -> str | None:
    wd = ny_dt.weekday()
    hr = ny_dt.hour
    today = ny_dt.date()
    tomorrow = today + timedelta(days=1)

    if wd == 5:  # Saturday
        return "Weekend Close"
    if wd == 6:  # Sunday
        if hr < 18:
            return "Weekend Close"
        return _full_close_holiday_name(tomorrow)
    if wd == 4:  # Friday
        if hr >= 17:
            return "Weekend Close"
        return _full_close_holiday_name(today)

    # Monday–Thursday
    if hr < 17:
        return _full_close_holiday_name(today)
    if hr == 17:
        return (
            _full_close_holiday_name(tomorrow)
            or _full_close_holiday_name(today)
            or "Daily Rollover Break (17:00–18:00 ET)"
        )
    # hr >= 18 opens the next trading date's session
    return _full_close_holiday_name(tomorrow)


def get_market_status(
    symbol: str = "XAU/USD",
    now_utc: datetime | None = None,
) -> MarketStatus:
    """Return whether the market for `symbol` is currently open and the next UTC reopen time."""
    utc_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    if _is_24_7_crypto(symbol):
        return MarketStatus(is_open=True, reason="Open (24/7 Crypto)", next_open_utc=None)

    reason = _closed_reason_ny(_utc_to_ny(utc_now))
    if reason is None:
        return MarketStatus(is_open=True, reason="Open", next_open_utc=None)

    candidate = utc_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    next_open: datetime | None = None
    for _ in range(192):
        if _closed_reason_ny(_utc_to_ny(candidate)) is None:
            next_open = candidate
            break
        candidate += timedelta(hours=1)

    return MarketStatus(is_open=False, reason=reason, next_open_utc=next_open)


def interval_to_minutes(interval: str) -> int:
    """Convert a supported Twelve Data interval string into minutes."""
    return _INTERVAL_MINUTES.get(interval.strip().lower(), 10)


def is_candle_stale(
    latest_candle_time: datetime,
    interval: str,
    now_utc: datetime | None = None,
    max_age_minutes: int = 45,
) -> bool:
    """Return True when the latest candle timestamp is too old (e.g. halted or early-close feed)."""
    if max_age_minutes <= 0:
        return False
    utc_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    candle_utc = _ensure_utc(latest_candle_time)
    if utc_now <= candle_utc:
        return False
    effective_max_age = max(max_age_minutes, interval_to_minutes(interval) * 3)
    return (utc_now - candle_utc) > timedelta(minutes=effective_max_age)


def to_ny_time(now_utc: datetime | None = None) -> datetime:
    """Convert a UTC timestamp (default: now) into America/New_York time with DST fallback."""
    utc_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    return _utc_to_ny(utc_now)


def scheduled_recap_kind(
    symbol: str = "XAU/USD",
    now_utc: datetime | None = None,
) -> str | None:
    """Return 'weekly', 'daily', or None if `now_utc` falls inside the session close recap window."""
    utc_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    if _is_24_7_crypto(symbol):
        if utc_now.hour == 0:
            return "weekly" if utc_now.weekday() == 0 else "daily"
        return None

    ny_dt = _utc_to_ny(utc_now)
    if ny_dt.weekday() not in {0, 1, 2, 3, 4} or ny_dt.hour != 17:
        return None
    if _full_close_holiday_name(ny_dt.date()) is not None:
        return None
    if ny_dt.weekday() == 4:
        return "weekly"
    if (
        ny_dt.weekday() == 3
        and _full_close_holiday_name(ny_dt.date() + timedelta(days=1)) is not None
    ):
        return "weekly"
    return "daily"


@dataclass(frozen=True)
class SessionStatus:
    """Describes whether the current UTC hour lies inside the active trading session window."""

    in_session: bool
    label: str
    next_session_start_utc: datetime | None = None


def get_session_status(
    now_utc: datetime | None = None,
    start_hour_utc: int = 7,
    end_hour_utc: int = 20,
) -> SessionStatus:
    """Return whether `now_utc` is inside the configured London/NY session window."""
    utc_now = _ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    if start_hour_utc == end_hour_utc:
        return SessionStatus(in_session=True, label="24h All Sessions", next_session_start_utc=None)

    window_str = f"{start_hour_utc:02d}:00–{end_hour_utc:02d}:00 UTC"
    if start_hour_utc < end_hour_utc:
        active = start_hour_utc <= utc_now.hour < end_hour_utc
    else:
        active = utc_now.hour >= start_hour_utc or utc_now.hour < end_hour_utc

    if active:
        return SessionStatus(
            in_session=True,
            label=f"London/NY Active ({window_str})",
            next_session_start_utc=None,
        )

    next_start = utc_now.replace(hour=start_hour_utc, minute=0, second=0, microsecond=0)
    if next_start <= utc_now:
        next_start += timedelta(days=1)
    return SessionStatus(
        in_session=False,
        label=f"Outside Active Session ({window_str})",
        next_session_start_utc=next_start,
    )
