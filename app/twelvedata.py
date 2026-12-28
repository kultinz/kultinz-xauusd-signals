"""Twelve Data API client with 5-minute to 10-minute UTC candle resampling."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TWELVE_DATA_TIME_SERIES_URL = "https://api.twelvedata.com/time_series"


def _build_retry_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=(502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


@dataclass(frozen=True)
class Candle:
    """OHLC candle normalized to UTC."""

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float


class TwelveDataError(RuntimeError):
    """Raised when fetching or parsing Twelve Data market candles fails."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


def _redact_secret(text: str, secret: str) -> str:
    if not secret:
        return text
    return text.replace(secret, "***REDACTED***")


def parse_twelvedata_datetime(raw: str) -> datetime:
    """Parse Twelve Data datetime strings ('YYYY-MM-DD HH:MM:SS' or 'YYYY-MM-DD') as UTC."""
    value = raw.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    raise TwelveDataError(f"Unexpected Twelve Data datetime format: {raw!r}.")


def resample_5m_to_10m(candles_5m: list[Candle]) -> list[Candle]:
    """Resample 5-minute candles into chronologically ordered 10-minute UTC buckets."""
    if not candles_5m:
        return []

    ordered = sorted(candles_5m, key=lambda candle: candle.timestamp)
    buckets: OrderedDict[datetime, list[Candle]] = OrderedDict()

    for candle in ordered:
        ts_utc = (
            candle.timestamp.replace(tzinfo=timezone.utc)
            if candle.timestamp.tzinfo is None
            else candle.timestamp.astimezone(timezone.utc)
        )
        bucket_ts = ts_utc.replace(
            minute=(ts_utc.minute // 10) * 10,
            second=0,
            microsecond=0,
        )
        buckets.setdefault(bucket_ts, []).append(candle)

    resampled: list[Candle] = []
    for bucket_ts, bars in buckets.items():
        resampled.append(
            Candle(
                timestamp=bucket_ts,
                open=bars[0].open,
                high=max(bar.high for bar in bars),
                low=min(bar.low for bar in bars),
                close=bars[-1].close,
            )
        )
    return resampled


def _parse_candle(entry: dict[str, Any]) -> Candle:
    try:
        return Candle(
            timestamp=parse_twelvedata_datetime(str(entry["datetime"])),
            open=float(entry["open"]),
            high=float(entry["high"]),
            low=float(entry["low"]),
            close=float(entry["close"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise TwelveDataError(f"Malformed candle payload from Twelve Data: {entry!r}.") from exc


class TwelveDataClient:
    """HTTP client for retrieving OHLC candles from Twelve Data."""

    def __init__(
        self,
        api_key: str,
        session: requests.Session | None = None,
        timeout: float = 15.0,
    ) -> None:
        self._api_key = api_key
        self._session = session or _build_retry_session()
        self._timeout = timeout

    def fetch_candles(
        self,
        symbol: str,
        interval: str = "10min",
        outputsize: int = 60,
    ) -> list[Candle]:
        """Fetch chronological OHLC candles, resampling 5min bars when interval is 10min."""
        if outputsize < 1:
            raise ValueError(f"outputsize must be >= 1, got {outputsize}.")

        should_resample_10m = interval == "10min"
        api_interval = "5min" if should_resample_10m else interval
        api_outputsize = (
            min(5000, outputsize * 2 + 4) if should_resample_10m else min(5000, outputsize)
        )

        params = {
            "symbol": symbol,
            "interval": api_interval,
            "outputsize": api_outputsize,
            "timezone": "UTC",
            "apikey": self._api_key,
        }

        try:
            response = self._session.get(
                TWELVE_DATA_TIME_SERIES_URL,
                params=params,
                timeout=self._timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            sanitized = _redact_secret(str(exc), self._api_key)
            raise TwelveDataError(f"Failed to fetch candles from Twelve Data: {sanitized}") from exc

        try:
            payload = response.json()
        except ValueError as exc:
            sanitized = _redact_secret(str(exc), self._api_key)
            raise TwelveDataError(f"Invalid JSON returned by Twelve Data: {sanitized}") from exc

        if not isinstance(payload, dict):
            raise TwelveDataError("Unexpected non-object JSON payload from Twelve Data.")

        if payload.get("status") == "error" or "values" not in payload:
            raw_code = payload.get("code")
            try:
                code = int(raw_code) if raw_code is not None else None
            except (TypeError, ValueError):
                code = None
            raw_message = str(payload.get("message", "Unknown API error"))
            message = _redact_secret(raw_message, self._api_key)
            raise TwelveDataError(
                f"Twelve Data API error ({code}): {message}",
                code=code,
            )

        raw_values = payload.get("values")
        if not isinstance(raw_values, list) or not raw_values:
            raise TwelveDataError(f"Twelve Data returned no candle values for {symbol}.")

        candles = [_parse_candle(item) for item in raw_values]
        candles.sort(key=lambda candle: candle.timestamp)

        if should_resample_10m:
            candles = resample_5m_to_10m(candles)

        return candles[-outputsize:]
