"""Unit tests for XAU/USD market hours, US DST fallback, holidays, and stale-candle checks."""

from __future__ import annotations

from datetime import date, datetime, timezone
import unittest
from unittest.mock import patch

from app import market_hours
from app.market_hours import (
    _easter_sunday,
    _us_eastern_offset,
    get_market_status,
    interval_to_minutes,
    is_candle_stale,
)


class MarketHoursTests(unittest.TestCase):
    def test_regular_weekday_and_weekend_boundaries_est(self) -> None:
        # Winter EST (UTC-5): Friday 16:59 ET = 21:59 UTC (open); 17:00 ET = 22:00 UTC (closed)
        fri_open = get_market_status("XAU/USD", datetime(2026, 12, 18, 21, 59, tzinfo=timezone.utc))
        self.assertTrue(fri_open.is_open)

        fri_closed = get_market_status("XAU/USD", datetime(2026, 12, 18, 22, 0, tzinfo=timezone.utc))
        self.assertFalse(fri_closed.is_open)
        self.assertEqual(fri_closed.reason, "Weekend Close")
        self.assertEqual(fri_closed.next_open_utc, datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc))

        sat = get_market_status("XAU/USD", datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc))
        self.assertFalse(sat.is_open)
        self.assertEqual(sat.reason, "Weekend Close")
        self.assertEqual(sat.next_open_utc, datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc))

        sun_closed = get_market_status("XAU/USD", datetime(2026, 12, 20, 22, 59, tzinfo=timezone.utc))
        self.assertFalse(sun_closed.is_open)
        self.assertEqual(sun_closed.reason, "Weekend Close")
        self.assertEqual(sun_closed.next_open_utc, datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc))

        sun_open = get_market_status("XAU/USD", datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc))
        self.assertTrue(sun_open.is_open)

        # Forex pair follows the same close window
        eur_sat = get_market_status("EUR/USD", datetime(2026, 12, 19, 15, 0, tzinfo=timezone.utc))
        self.assertFalse(eur_sat.is_open)

    def test_daily_rollover_break_mon_to_thu(self) -> None:
        # Tuesday Dec 15, 2026 (EST): 16:59 ET = 21:59 UTC (open), 17:30 ET = 22:30 UTC (rollover), 18:00 ET = 23:00 UTC (open)
        before_break = get_market_status("XAU/USD", datetime(2026, 12, 15, 21, 59, tzinfo=timezone.utc))
        self.assertTrue(before_break.is_open)

        during_break = get_market_status("XAU/USD", datetime(2026, 12, 15, 22, 30, tzinfo=timezone.utc))
        self.assertFalse(during_break.is_open)
        self.assertIn("Rollover", during_break.reason)
        self.assertEqual(during_break.next_open_utc, datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc))

        after_break = get_market_status("XAU/USD", datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc))
        self.assertTrue(after_break.is_open)

    def test_holidays_new_years_christmas_good_friday_and_observed(self) -> None:
        # Friday Jan 1, 2027 -> closed until Sunday Jan 3, 2027 18:00 ET (23:00 UTC)
        nyd_2027 = get_market_status("XAU/USD", datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc))
        self.assertFalse(nyd_2027.is_open)
        self.assertEqual(nyd_2027.reason, "New Year's Day Holiday")
        self.assertEqual(nyd_2027.next_open_utc, datetime(2027, 1, 3, 23, 0, tzinfo=timezone.utc))

        # Dec 31, 2026 18:30 ET (23:30 UTC) opens into Jan 1, 2027 -> closed for New Year's Day
        nye_evening = get_market_status("XAU/USD", datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc))
        self.assertFalse(nye_evening.is_open)
        self.assertEqual(nye_evening.reason, "New Year's Day Holiday")
        self.assertEqual(nye_evening.next_open_utc, datetime(2027, 1, 3, 23, 0, tzinfo=timezone.utc))

        # Sunday Jan 1, 2023 -> Monday Jan 2 observed closed until Monday 18:00 ET (23:00 UTC)
        sun_nyd_2023 = get_market_status("XAU/USD", datetime(2023, 1, 1, 23, 30, tzinfo=timezone.utc))
        self.assertFalse(sun_nyd_2023.is_open)
        self.assertEqual(sun_nyd_2023.reason, "New Year's Day (Observed) Holiday")
        self.assertEqual(sun_nyd_2023.next_open_utc, datetime(2023, 1, 2, 23, 0, tzinfo=timezone.utc))

        mon_obs_2023 = get_market_status("XAU/USD", datetime(2023, 1, 2, 15, 0, tzinfo=timezone.utc))
        self.assertFalse(mon_obs_2023.is_open)
        self.assertEqual(mon_obs_2023.reason, "New Year's Day (Observed) Holiday")
        self.assertEqual(mon_obs_2023.next_open_utc, datetime(2023, 1, 2, 23, 0, tzinfo=timezone.utc))

        # Christmas Day 2026 (Friday Dec 25) -> closed until Sunday Dec 27 23:00 UTC
        xmas_2026 = get_market_status("XAU/USD", datetime(2026, 12, 25, 14, 0, tzinfo=timezone.utc))
        self.assertFalse(xmas_2026.is_open)
        self.assertEqual(xmas_2026.reason, "Christmas Day Holiday")
        self.assertEqual(xmas_2026.next_open_utc, datetime(2026, 12, 27, 23, 0, tzinfo=timezone.utc))

        # Good Friday 2027 (Easter Sunday is March 28, 2027 -> Good Friday is March 26, 2027)
        self.assertEqual(_easter_sunday(2027), date(2027, 3, 28))
        good_fri = get_market_status("XAU/USD", datetime(2027, 3, 26, 14, 0, tzinfo=timezone.utc))
        self.assertFalse(good_fri.is_open)
        self.assertEqual(good_fri.reason, "Good Friday Holiday")
        # DST is active on March 28, 2027 (EDT UTC-4) -> Sunday 18:00 ET = 22:00 UTC
        self.assertEqual(good_fri.next_open_utc, datetime(2027, 3, 28, 22, 0, tzinfo=timezone.utc))

    def test_us_dst_summer_and_fallback_offset(self) -> None:
        # Summer EDT (UTC-4): Friday July 10, 2026 16:59 ET = 20:59 UTC (open); 17:00 ET = 21:00 UTC (closed)
        summer_open = get_market_status("XAU/USD", datetime(2026, 7, 10, 20, 59, tzinfo=timezone.utc))
        self.assertTrue(summer_open.is_open)

        summer_closed = get_market_status("XAU/USD", datetime(2026, 7, 10, 21, 0, tzinfo=timezone.utc))
        self.assertFalse(summer_closed.is_open)
        self.assertEqual(summer_closed.next_open_utc, datetime(2026, 7, 12, 22, 0, tzinfo=timezone.utc))

        # Verify pure-Python fallback around spring forward (2026-03-08 07:00 UTC) and fall back (2026-11-01 06:00 UTC)
        self.assertEqual(_us_eastern_offset(datetime(2026, 3, 8, 6, 59, tzinfo=timezone.utc)).total_seconds(), -5 * 3600)
        self.assertEqual(_us_eastern_offset(datetime(2026, 3, 8, 7, 0, tzinfo=timezone.utc)).total_seconds(), -4 * 3600)
        self.assertEqual(_us_eastern_offset(datetime(2026, 11, 1, 5, 59, tzinfo=timezone.utc)).total_seconds(), -4 * 3600)
        self.assertEqual(_us_eastern_offset(datetime(2026, 11, 1, 6, 0, tzinfo=timezone.utc)).total_seconds(), -5 * 3600)

        with patch.object(market_hours, "_NY_TZ", None):
            fallback_summer = get_market_status("XAU/USD", datetime(2026, 7, 10, 21, 0, tzinfo=timezone.utc))
            self.assertFalse(fallback_summer.is_open)
            self.assertEqual(fallback_summer.next_open_utc, datetime(2026, 7, 12, 22, 0, tzinfo=timezone.utc))

    def test_crypto_24_7_stays_open_on_weekends(self) -> None:
        sat = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        for sym in ("BTC/USD", "ETH/USD", "SOLUSDT"):
            status = get_market_status(sym, sat)
            self.assertTrue(status.is_open)
            self.assertIn("24/7 Crypto", status.reason)

    def test_is_candle_stale_scaling_and_disable(self) -> None:
        now = datetime(2026, 12, 28, 14, 0, tzinfo=timezone.utc)
        self.assertEqual(interval_to_minutes("10min"), 10)
        self.assertEqual(interval_to_minutes("1h"), 60)
        self.assertEqual(interval_to_minutes("4h"), 240)

        # 10min interval: max age = max(45, 30) = 45m
        self.assertFalse(is_candle_stale(datetime(2026, 12, 28, 13, 15, tzinfo=timezone.utc), "10min", now, 45))
        self.assertTrue(is_candle_stale(datetime(2026, 12, 28, 13, 14, tzinfo=timezone.utc), "10min", now, 45))

        # 1h interval: max age = max(45, 180) = 180m
        self.assertFalse(is_candle_stale(datetime(2026, 12, 28, 11, 0, tzinfo=timezone.utc), "1h", now, 45))
        self.assertTrue(is_candle_stale(datetime(2026, 12, 28, 10, 59, tzinfo=timezone.utc), "1h", now, 45))

        # 4h interval: max age = max(45, 720) = 720m
        self.assertFalse(is_candle_stale(datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc), "4h", now, 45))
        self.assertTrue(is_candle_stale(datetime(2026, 12, 28, 1, 59, tzinfo=timezone.utc), "4h", now, 45))

        # Future candle timestamp or disabled threshold returns False
        self.assertFalse(is_candle_stale(datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc), "10min", now, 45))
        self.assertFalse(is_candle_stale(datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc), "10min", now, 0))


if __name__ == "__main__":
    unittest.main()
