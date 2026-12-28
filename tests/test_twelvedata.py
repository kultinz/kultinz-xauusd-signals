"""Unit tests for Twelve Data client and 5m->10m resampling."""

from __future__ import annotations

from datetime import datetime, timezone
import unittest
from unittest.mock import MagicMock

import requests

from app.twelvedata import (
    Candle,
    TwelveDataClient,
    TwelveDataError,
    parse_twelvedata_datetime,
    resample_5m_to_10m,
)


class TwelveDataTests(unittest.TestCase):
    def test_parse_datetime_formats(self) -> None:
        dt_full = parse_twelvedata_datetime("2026-12-28 14:35:00")
        self.assertEqual(dt_full, datetime(2026, 12, 28, 14, 35, 0, tzinfo=timezone.utc))
        dt_date = parse_twelvedata_datetime("2026-12-28")
        self.assertEqual(dt_date, datetime(2026, 12, 28, 0, 0, 0, tzinfo=timezone.utc))

    def test_resample_5m_to_10m_aggregates_ohlc_chronologically(self) -> None:
        bars_5m = [
            Candle(datetime(2026, 12, 28, 10, 15, tzinfo=timezone.utc), 2610.0, 2615.0, 2608.0, 2614.0),
            Candle(datetime(2026, 12, 28, 10, 5, tzinfo=timezone.utc), 2602.0, 2607.0, 2601.0, 2606.0),
            Candle(datetime(2026, 12, 28, 10, 10, tzinfo=timezone.utc), 2606.0, 2612.0, 2605.0, 2610.0),
            Candle(datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc), 2600.0, 2604.0, 2599.0, 2602.0),
        ]
        resampled = resample_5m_to_10m(bars_5m)
        self.assertEqual(len(resampled), 2)

        self.assertEqual(resampled[0].timestamp, datetime(2026, 12, 28, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(resampled[0].open, 2600.0)
        self.assertEqual(resampled[0].high, 2607.0)
        self.assertEqual(resampled[0].low, 2599.0)
        self.assertEqual(resampled[0].close, 2606.0)

        self.assertEqual(resampled[1].timestamp, datetime(2026, 12, 28, 10, 10, tzinfo=timezone.utc))
        self.assertEqual(resampled[1].open, 2606.0)
        self.assertEqual(resampled[1].high, 2615.0)
        self.assertEqual(resampled[1].low, 2605.0)
        self.assertEqual(resampled[1].close, 2614.0)

    def test_fetch_candles_10min_requests_5min_and_resamples(self) -> None:
        session = MagicMock()
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "status": "ok",
            "values": [
                {
                    "datetime": "2026-12-28 10:15:00",
                    "open": "2610.0",
                    "high": "2616.0",
                    "low": "2609.0",
                    "close": "2615.0",
                },
                {
                    "datetime": "2026-12-28 10:10:00",
                    "open": "2605.0",
                    "high": "2611.0",
                    "low": "2604.0",
                    "close": "2610.0",
                },
                {
                    "datetime": "2026-12-28 10:05:00",
                    "open": "2602.0",
                    "high": "2606.0",
                    "low": "2600.0",
                    "close": "2605.0",
                },
                {
                    "datetime": "2026-12-28 10:00:00",
                    "open": "2600.0",
                    "high": "2603.0",
                    "low": "2598.0",
                    "close": "2602.0",
                },
            ],
        }
        session.get.return_value = response

        client = TwelveDataClient(api_key="super-secret-key", session=session)
        candles = client.fetch_candles(symbol="XAU/USD", interval="10min", outputsize=2)

        self.assertEqual(len(candles), 2)
        self.assertLess(candles[0].timestamp, candles[1].timestamp)
        call_kwargs = session.get.call_args.kwargs
        self.assertEqual(call_kwargs["params"]["interval"], "5min")
        self.assertEqual(call_kwargs["params"]["timezone"], "UTC")
        self.assertEqual(call_kwargs["params"]["outputsize"], 8)

    def test_fetch_candles_native_interval_passes_through(self) -> None:
        session = MagicMock()
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "status": "ok",
            "values": [
                {
                    "datetime": "2026-12-28 10:15:00",
                    "open": "2610.0",
                    "high": "2612.0",
                    "low": "2609.0",
                    "close": "2611.0",
                },
                {
                    "datetime": "2026-12-28 10:00:00",
                    "open": "2605.0",
                    "high": "2611.0",
                    "low": "2604.0",
                    "close": "2610.0",
                },
            ],
        }
        session.get.return_value = response

        client = TwelveDataClient(api_key="key", session=session)
        candles = client.fetch_candles(symbol="XAU/USD", interval="15min", outputsize=2)

        self.assertEqual(len(candles), 2)
        call_kwargs = session.get.call_args.kwargs
        self.assertEqual(call_kwargs["params"]["interval"], "15min")
        self.assertEqual(call_kwargs["params"]["outputsize"], 2)

    def test_handles_http_200_error_payload(self) -> None:
        session = MagicMock()
        response = MagicMock()
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "status": "error",
            "code": 401,
            "message": "apikey parameter is incorrect",
        }
        session.get.return_value = response

        client = TwelveDataClient(api_key="bad-secret", session=session)
        with self.assertRaises(TwelveDataError) as ctx:
            client.fetch_candles(symbol="XAU/USD", interval="10min", outputsize=5)
        self.assertEqual(ctx.exception.code, 401)
        self.assertIn("401", str(ctx.exception))

    def test_redacts_api_key_on_request_exception(self) -> None:
        secret = "td-secret-xyz-123"
        session = MagicMock()
        session.get.side_effect = requests.ConnectionError(
            f"HTTPS error for https://api.twelvedata.com/time_series?apikey={secret}"
        )

        client = TwelveDataClient(api_key=secret, session=session)
        with self.assertRaises(TwelveDataError) as ctx:
            client.fetch_candles(symbol="XAU/USD", interval="10min", outputsize=5)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("***REDACTED***", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
