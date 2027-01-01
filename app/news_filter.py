"""High-impact USD economic news blackout filter (auto NFP, live calendar, custom events, manual pause)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import logging
import re
import time

import requests

from app.market_hours import _us_eastern_offset

logger = logging.getLogger(__name__)

FF_CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


@dataclass(frozen=True)
class NewsEvent:
    """Scheduled high-impact macro event timestamped in UTC."""

    title: str
    timestamp_utc: datetime
    currency: str = "USD"
    source: str = "schedule"


@dataclass(frozen=True)
class NewsStatus:
    """Current news blackout state and upcoming high-impact USD events."""

    is_blackout: bool
    reason: str
    ends_at_utc: datetime | None = None
    upcoming_events: tuple[NewsEvent, ...] = ()


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_monthly_nfp_utc(year: int, month: int) -> NewsEvent:
    """Compute US Non-Farm Payrolls release (first Friday 08:30 ET; shifts to 2nd Friday on Jan 1 / Jul 4)."""
    first_day = date(year, month, 1)
    offset_to_friday = (4 - first_day.weekday()) % 7
    release_date = first_day + timedelta(days=offset_to_friday)
    if (release_date.month, release_date.day) in {(1, 1), (7, 4)}:
        release_date += timedelta(days=7)

    # Probe noon UTC on release_date for exact US Eastern offset (EST -5 or EDT -4).
    probe_utc = datetime(
        release_date.year, release_date.month, release_date.day, 13, 0, tzinfo=timezone.utc
    )
    et_offset = _us_eastern_offset(probe_utc)
    local_release = datetime(
        release_date.year,
        release_date.month,
        release_date.day,
        8,
        30,
        tzinfo=timezone(et_offset),
    )
    return NewsEvent(
        title="US Non-Farm Payrolls (NFP)",
        timestamp_utc=local_release.astimezone(timezone.utc),
        currency="USD",
        source="nfp",
    )


def parse_custom_news_events(raw: str) -> list[NewsEvent]:
    """Parse comma/semicolon-separated `ISO_TIMESTAMP|Title` entries from NEWS_EVENTS_UTC."""
    text = raw.strip()
    if not text:
        return []
    events: list[NewsEvent] = []
    for entry in re.split(r"[,;]+", text):
        item = entry.strip()
        if not item:
            continue
        if "|" in item:
            ts_raw, title = item.split("|", 1)
            event_title = title.strip() or "Custom USD Event"
        else:
            ts_raw = item
            event_title = "Custom USD Event"

        ts_clean = ts_raw.strip()
        if ts_clean.endswith("Z"):
            ts_clean = ts_clean[:-1] + "+00:00"
        try:
            parsed_dt = _to_utc(datetime.fromisoformat(ts_clean))
        except ValueError:
            logger.warning("Ignoring malformed NEWS_EVENTS_UTC entry: %r", item)
            continue
        events.append(
            NewsEvent(
                title=event_title,
                timestamp_utc=parsed_dt,
                currency="USD",
                source="custom",
            )
        )
    return events


class NewsCalendarClient:
    """Best-effort cached fetcher for weekly high-impact USD news events."""

    def __init__(
        self,
        session: requests.Session | None = None,
        timeout: float = 5.0,
        cache_ttl_seconds: int = 21600,
        error_backoff_seconds: int = 1800,
    ) -> None:
        self._session = session or requests.Session()
        self._timeout = timeout
        self._cache_ttl_seconds = cache_ttl_seconds
        self._error_backoff_seconds = error_backoff_seconds
        self._cached_events: list[NewsEvent] = []
        self._last_fetch_monotonic: float | None = None
        self._next_retry_monotonic: float = 0.0

    def get_high_impact_usd_events(self) -> list[NewsEvent]:
        """Return cached high-impact USD events, refreshing at most every 6 hours."""
        now_mono = time.monotonic()
        if (
            self._last_fetch_monotonic is not None
            and (now_mono - self._last_fetch_monotonic) < self._cache_ttl_seconds
        ):
            return list(self._cached_events)
        if now_mono < self._next_retry_monotonic:
            return list(self._cached_events)

        try:
            response = self._session.get(FF_CALENDAR_URL, timeout=self._timeout)
            response.raise_for_status()
            payload = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Could not refresh live USD news calendar: %s", exc)
            self._next_retry_monotonic = now_mono + self._error_backoff_seconds
            return list(self._cached_events)

        if not isinstance(payload, list):
            self._next_retry_monotonic = now_mono + self._error_backoff_seconds
            return list(self._cached_events)

        parsed: list[NewsEvent] = []
        for row in payload:
            if not isinstance(row, dict):
                continue
            if str(row.get("country", "")).upper() != "USD":
                continue
            if str(row.get("impact", "")).lower() != "high":
                continue
            raw_date = str(row.get("date", "")).strip()
            if not raw_date:
                continue
            ts_clean = raw_date[:-1] + "+00:00" if raw_date.endswith("Z") else raw_date
            try:
                ts_utc = _to_utc(datetime.fromisoformat(ts_clean))
            except ValueError:
                continue
            title = str(row.get("title", "")).strip() or "High-Impact USD News"
            parsed.append(
                NewsEvent(
                    title=title,
                    timestamp_utc=ts_utc,
                    currency="USD",
                    source="calendar",
                )
            )

        self._cached_events = sorted(parsed, key=lambda ev: ev.timestamp_utc)
        self._last_fetch_monotonic = now_mono
        self._next_retry_monotonic = 0.0
        return list(self._cached_events)


def _deduplicate_events(events: list[NewsEvent]) -> list[NewsEvent]:
    ordered = sorted(events, key=lambda ev: ev.timestamp_utc)
    deduped: list[NewsEvent] = []
    for event in ordered:
        if deduped and abs((event.timestamp_utc - deduped[-1].timestamp_utc).total_seconds()) <= 300:
            # Prefer richer calendar/custom title over generic built-in title if timestamp matches.
            if deduped[-1].source == "nfp" and event.source != "nfp":
                deduped[-1] = event
            continue
        deduped.append(event)
    return deduped


def evaluate_news_status(
    now_utc: datetime | None = None,
    before_minutes: int = 20,
    after_minutes: int = 20,
    custom_events_raw: str = "",
    live_events: list[NewsEvent] | None = None,
    manual_pause_until: datetime | None = None,
    manual_reason: str = "",
) -> NewsStatus:
    """Determine if `now_utc` falls inside a USD news blackout or manual admin pause."""
    utc_now = _to_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)

    next_year = utc_now.year + (1 if utc_now.month == 12 else 0)
    next_month = 1 if utc_now.month == 12 else utc_now.month + 1
    combined = [
        compute_monthly_nfp_utc(utc_now.year, utc_now.month),
        compute_monthly_nfp_utc(next_year, next_month),
        *parse_custom_news_events(custom_events_raw),
        *(live_events or []),
    ]
    events = _deduplicate_events(combined)

    horizon_end = utc_now + timedelta(days=14)
    upcoming = tuple(
        ev
        for ev in events
        if (ev.timestamp_utc + timedelta(minutes=after_minutes)) > utc_now
        and ev.timestamp_utc <= horizon_end
    )[:5]

    if manual_pause_until is not None:
        pause_end = _to_utc(manual_pause_until)
        if utc_now < pause_end:
            reason = (
                f"Manual News Pause: {manual_reason.strip()}"
                if manual_reason.strip()
                else "Manual Admin News Pause"
            )
            return NewsStatus(
                is_blackout=True,
                reason=reason,
                ends_at_utc=pause_end,
                upcoming_events=upcoming,
            )

    for ev in events:
        window_start = ev.timestamp_utc - timedelta(minutes=before_minutes)
        window_end = ev.timestamp_utc + timedelta(minutes=after_minutes)
        if window_start <= utc_now <= window_end:
            return NewsStatus(
                is_blackout=True,
                reason=f"High-Impact USD News: {ev.title}",
                ends_at_utc=window_end,
                upcoming_events=upcoming,
            )

    return NewsStatus(
        is_blackout=False,
        reason="Clear",
        ends_at_utc=None,
        upcoming_events=upcoming,
    )
