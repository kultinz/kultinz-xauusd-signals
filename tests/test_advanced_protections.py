"""Tests for TP1/TP2/BE/SL follow-ups, persistent state, USD news filter, session filter, and 1h HTF confirmation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

import requests

from app.bot import SignalBotRunner
from app.config import BotConfig
from app.market_hours import get_session_status
from app.news_filter import (
    NewsCalendarClient,
    NewsEvent,
    compute_monthly_nfp_utc,
    evaluate_news_status,
    parse_custom_news_events,
)
from app.signals import (
    SignalResult,
    _walk_forward_signals,
    evaluate_signal,
    resample_candles_to_1h,
)
from app.state_store import (
    ActiveTrade,
    SignalStateStore,
    evaluate_active_trade_updates,
)
from app.telegram_bot import BTN_NEWS
from app.twelvedata import Candle


def _make_config(**overrides: object) -> BotConfig:
    defaults: dict[str, object] = {
        "twelve_data_api_key": "td-key",
        "telegram_bot_token": "123456:tok",
        "telegram_chat_id": "1001",
    }
    defaults.update(overrides)
    return BotConfig(**defaults)  # type: ignore[arg-type]


def _make_trend_candles(
    count: int = 80,
    start: datetime | None = None,
    step_pattern: list[float] | None = None,
    start_price: float = 2600.0,
) -> list[Candle]:
    base = start or datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc)
    pattern = step_pattern or [2.2, -1.3, 1.8, -1.1, 2.0, -1.2]
    price = start_price
    closes: list[float] = []
    for idx in range(count):
        if idx == 0:
            closes.append(price)
        else:
            price += pattern[idx % len(pattern)]
            closes.append(round(price, 2))
    candles: list[Candle] = []
    for idx, close in enumerate(closes):
        open_price = closes[idx - 1] if idx > 0 else close
        candles.append(
            Candle(
                timestamp=base + timedelta(minutes=10 * idx),
                open=open_price,
                high=max(open_price, close) + 1.2,
                low=min(open_price, close) - 1.2,
                close=close,
            )
        )
    return candles


def _make_signal(
    direction: str = "BUY",
    price: float = 2650.0,
    candle_time: datetime | None = None,
) -> SignalResult:
    ts = candle_time or datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
    if direction == "BUY":
        sl, tp1, tp2 = price - 4.0, price + 2.0, price + 5.0
    else:
        sl, tp1, tp2 = price + 4.0, price - 2.0, price - 5.0
    return SignalResult(
        symbol="XAU/USD",
        interval="10min",
        action=direction,
        bias="BULLISH" if direction == "BUY" else "BEARISH",
        confidence=85,
        price=price,
        candle_time=ts,
        ema_fast=price + (1.0 if direction == "BUY" else -1.0),
        ema_slow=price + (-1.0 if direction == "BUY" else 1.0),
        ema_trend=price + (-5.0 if direction == "BUY" else 5.0),
        rsi=58.0 if direction == "BUY" else 42.0,
        adx=26.0,
        plus_di=28.0 if direction == "BUY" else 14.0,
        minus_di=14.0 if direction == "BUY" else 28.0,
        macd_hist=0.45 if direction == "BUY" else -0.45,
        atr=2.5,
        stop_loss=sl,
        take_profit=tp1,
        take_profit_2=tp2,
        is_crossover=False,
        confluence_checks=("EMA 9>21>50",),
        reason="test",
    )


class TradeTrackingAndStateTests(unittest.TestCase):
    def test_buy_tp1_then_breakeven_and_sl_tie_break(self) -> None:
        t0 = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        trade = ActiveTrade.from_signal(_make_signal("BUY", 2650.0, t0), opened_at=t0)

        # Entry bar itself must never trigger follow-ups.
        self.assertEqual(
            evaluate_active_trade_updates(trade, [Candle(t0, 2645.0, 2660.0, 2640.0, 2650.0)]),
            [],
        )

        # Next bar hits TP1 (2652.0) but not TP2 (2655.0).
        t1 = t0 + timedelta(minutes=10)
        events1 = evaluate_active_trade_updates(trade, [Candle(t1, 2650.0, 2653.0, 2649.5, 2652.5)])
        self.assertEqual([e.kind for e in events1], ["TP1_HIT"])
        self.assertTrue(trade.tp1_hit)
        self.assertEqual(trade.status, "OPEN")

        # Re-evaluating same bar emits nothing new.
        self.assertEqual(
            evaluate_active_trade_updates(trade, [Candle(t1, 2650.0, 2653.0, 2649.5, 2652.5)]),
            [],
        )

        # Subsequent pullback to Entry triggers breakeven close.
        t2 = t0 + timedelta(minutes=20)
        events2 = evaluate_active_trade_updates(
            trade,
            [
                Candle(t1, 2650.0, 2653.0, 2649.5, 2652.5),
                Candle(t2, 2652.0, 2652.5, 2649.8, 2650.0),
            ],
        )
        self.assertEqual([e.kind for e in events2], ["BREAKEVEN_HIT"])
        self.assertEqual(trade.status, "BE_CLOSED")
        self.assertEqual(events2[0].pnl_points, 0.0)

        # Conservative SL-first tie-break when same candle touches both SL and TP1.
        trade_sl = ActiveTrade.from_signal(_make_signal("BUY", 2650.0, t0), opened_at=t0)
        events_sl = evaluate_active_trade_updates(
            trade_sl,
            [Candle(t1, 2650.0, 2654.0, 2645.0, 2651.0)],
        )
        self.assertEqual([e.kind for e in events_sl], ["SL_HIT"])
        self.assertEqual(trade_sl.status, "SL_LOSS")

    def test_sell_tp1_then_tp2_hit(self) -> None:
        t0 = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        trade = ActiveTrade.from_signal(_make_signal("SELL", 2650.0, t0), opened_at=t0)
        t1 = t0 + timedelta(minutes=10)
        t2 = t0 + timedelta(minutes=20)

        events1 = evaluate_active_trade_updates(trade, [Candle(t1, 2650.0, 2650.5, 2647.5, 2648.0)])
        self.assertEqual([e.kind for e in events1], ["TP1_HIT"])
        self.assertTrue(trade.tp1_hit)

        events2 = evaluate_active_trade_updates(trade, [Candle(t2, 2648.0, 2648.5, 2644.5, 2645.0)])
        self.assertEqual([e.kind for e in events2], ["TP2_HIT"])
        self.assertEqual(trade.status, "TP2_WIN")
        self.assertEqual(events2[0].pnl_points, 5.0)

    def test_state_persistence_prevents_duplicate_wave_and_tracks_tp1_across_restart(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = str(Path(tmpdir) / "signal_state.json")
            buy_candles = _make_trend_candles(count=80)
            buy_candles[-1] = Candle(
                buy_candles[-1].timestamp,
                buy_candles[-2].close,
                buy_candles[-2].close + 3.6,
                buy_candles[-2].close - 1.2,
                buy_candles[-2].close + 2.4,
            )
            open_now = buy_candles[-1].timestamp + timedelta(minutes=2)

            store1 = SignalStateStore(state_path)
            market1 = MagicMock()
            market1.fetch_candles.return_value = buy_candles
            tg1 = MagicMock()
            runner1 = SignalBotRunner(_make_config(), market1, tg1, state_store=store1)

            res1, alerted1 = runner1.run_scheduled_check(now=open_now)
            self.assertIsNotNone(res1)
            self.assertEqual(res1.action, "BUY")
            self.assertTrue(alerted1)
            self.assertIsNotNone(runner1.active_trade)
            tp1_target = runner1.active_trade.take_profit

            # Simulate bot-hosting.net restart with a fresh runner loading the same state file.
            store2 = SignalStateStore(state_path)
            market2 = MagicMock()
            market2.fetch_candles.return_value = buy_candles
            tg2 = MagicMock()
            runner2 = SignalBotRunner(_make_config(), market2, tg2, state_store=store2)

            _, alerted_dup = runner2.run_scheduled_check(now=open_now + timedelta(minutes=1))
            self.assertFalse(alerted_dup)
            tg2.send_message.assert_not_called()

            # Next candle hits TP1 (but not TP2) -> follow-up alert fires after restart!
            tp2_target = runner2.active_trade.take_profit_2  # type: ignore[union-attr]
            next_bar = Candle(
                timestamp=buy_candles[-1].timestamp + timedelta(minutes=10),
                open=buy_candles[-1].close,
                high=min(tp2_target - 0.1, tp1_target + 0.5),
                low=buy_candles[-1].close - 0.3,
                close=tp1_target + 0.2,
            )
            market2.fetch_candles.return_value = [*buy_candles, next_bar]
            runner2.run_scheduled_check(now=next_bar.timestamp + timedelta(minutes=2))
            self.assertTrue(any("TP1 HIT" in call.args[0] for call in tg2.send_message.call_args_list))
            self.assertEqual(runner2.tp1_wins_count, 1)


class NewsSessionAndHTFTests(unittest.TestCase):
    def test_nfp_holiday_shift_and_custom_events(self) -> None:
        # Jan 1, 2027 is Friday (New Year's Day) -> BLS NFP shifts to Friday Jan 8, 2027 08:30 EST = 13:30 UTC
        nfp_jan_2027 = compute_monthly_nfp_utc(2027, 1)
        self.assertEqual(nfp_jan_2027.timestamp_utc, datetime(2027, 1, 8, 13, 30, tzinfo=timezone.utc))

        # Summer July 2026: July 3 is Friday, wait check July 2025 where July 4 is Friday -> shifts to July 11 12:30 UTC (EDT)
        nfp_jul_2025 = compute_monthly_nfp_utc(2025, 7)
        self.assertEqual(nfp_jul_2025.timestamp_utc, datetime(2025, 7, 11, 12, 30, tzinfo=timezone.utc))

        # Custom event parsing ignores malformed entries safely
        events = parse_custom_news_events("2027-01-13T13:30:00Z|US CPI, bad_entry, 2027-01-27T19:00:00+00:00|FOMC")
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].title, "US CPI")
        self.assertEqual(events[1].title, "FOMC")

        status = evaluate_news_status(
            now_utc=datetime(2027, 1, 13, 13, 25, tzinfo=timezone.utc),
            before_minutes=20,
            after_minutes=20,
            custom_events_raw="2027-01-13T13:30:00Z|US CPI",
        )
        self.assertTrue(status.is_blackout)
        self.assertIn("US CPI", status.reason)

    def test_news_calendar_client_parses_and_handles_errors(self) -> None:
        session = MagicMock()
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = [
            {"title": "CPI m/m", "country": "USD", "impact": "High", "date": "2027-01-13T08:30:00-05:00"},
            {"title": "Minor USD", "country": "USD", "impact": "Low", "date": "2027-01-13T10:00:00-05:00"},
            {"title": "EUR Event", "country": "EUR", "impact": "High", "date": "2027-01-13T09:00:00-05:00"},
        ]
        session.get.return_value = resp
        client = NewsCalendarClient(session=session)
        events = client.get_high_impact_usd_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].title, "CPI m/m")
        self.assertEqual(events[0].timestamp_utc, datetime(2027, 1, 13, 13, 30, tzinfo=timezone.utc))

        # Network failure on a fresh client returns empty list cleanly without raising.
        bad_session = MagicMock()
        bad_session.get.side_effect = requests.ConnectionError("timeout")
        bad_client = NewsCalendarClient(session=bad_session)
        self.assertEqual(bad_client.get_high_impact_usd_events(), [])

    def test_session_filter_regular_and_wraparound(self) -> None:
        self.assertFalse(get_session_status(datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc), 7, 20).in_session)
        self.assertTrue(get_session_status(datetime(2026, 12, 28, 7, 0, tzinfo=timezone.utc), 7, 20).in_session)
        self.assertTrue(get_session_status(datetime(2026, 12, 28, 19, 59, tzinfo=timezone.utc), 7, 20).in_session)
        self.assertFalse(get_session_status(datetime(2026, 12, 28, 20, 0, tzinfo=timezone.utc), 7, 20).in_session)

        # Wrap-around overnight window (22:00 to 06:00 UTC)
        self.assertTrue(get_session_status(datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc), 22, 6).in_session)
        self.assertTrue(get_session_status(datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc), 22, 6).in_session)
        self.assertFalse(get_session_status(datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc), 22, 6).in_session)

    def test_runner_skips_flat_off_session_and_news_but_tracks_open_trade(self) -> None:
        cfg = _make_config(news_events_utc="2026-12-28T14:00:00Z|FOMC")
        market = MagicMock()
        tg = MagicMock()
        runner = SignalBotRunner(cfg, market, tg)

        # Off-session (03:00 UTC) & flat -> skips Twelve Data completely.
        _, alerted = runner.run_scheduled_check(now=datetime(2026, 12, 28, 3, 0, tzinfo=timezone.utc))
        self.assertFalse(alerted)
        market.fetch_candles.assert_not_called()

        # News blackout (13:55 UTC) & flat -> skips Twelve Data completely.
        _, alerted = runner.run_scheduled_check(now=datetime(2026, 12, 28, 13, 55, tzinfo=timezone.utc))
        self.assertFalse(alerted)
        market.fetch_candles.assert_not_called()

        # Open trade during news blackout -> still fetches to emit TP1 follow-up, blocks new entries.
        t0 = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        buy_candles = _make_trend_candles(count=80, start=datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc))
        entry_price = buy_candles[-1].close
        runner.active_trade = ActiveTrade(
            symbol="XAU/USD",
            interval="10min",
            direction="BUY",
            entry_price=entry_price,
            stop_loss=entry_price - 4.0,
            take_profit=entry_price + 1.5,
            take_profit_2=entry_price + 5.0,
            opened_candle_time=buy_candles[-2].timestamp.isoformat(),
            opened_at=t0.isoformat(),
            confidence=85,
        )
        buy_candles[-1] = Candle(
            buy_candles[-1].timestamp,
            entry_price,
            entry_price + 2.0,
            entry_price - 0.5,
            entry_price + 1.8,
        )
        market.fetch_candles.return_value = buy_candles
        _, alerted_new = runner.run_scheduled_check(now=buy_candles[-1].timestamp + timedelta(minutes=1))
        # Adjust time specifically into blackout to assert suppression
        runner.active_trade = ActiveTrade(
            symbol="XAU/USD",
            interval="10min",
            direction="BUY",
            entry_price=entry_price,
            stop_loss=entry_price - 4.0,
            take_profit=entry_price + 1.5,
            take_profit_2=entry_price + 5.0,
            opened_candle_time=datetime(2026, 12, 28, 13, 30, tzinfo=timezone.utc).isoformat(),
            opened_at=datetime(2026, 12, 28, 13, 30, tzinfo=timezone.utc).isoformat(),
            confidence=85,
        )
        bar_blackout = Candle(
            datetime(2026, 12, 28, 13, 50, tzinfo=timezone.utc),
            entry_price,
            entry_price + 2.0,
            entry_price - 0.2,
            entry_price + 1.7,
        )
        market.fetch_candles.return_value = [*buy_candles, bar_blackout]
        tg.reset_mock()
        _, alerted_blackout = runner.run_scheduled_check(now=datetime(2026, 12, 28, 13, 55, tzinfo=timezone.utc))
        self.assertFalse(alerted_blackout)
        self.assertTrue(any("TP1 HIT" in call.args[0] for call in tg.send_message.call_args_list))
        self.assertFalse(any("Signal Alert:" in call.args[0] for call in tg.send_message.call_args_list))

    def test_news_button_and_admin_pause_resume(self) -> None:
        cfg = _make_config()
        tg = MagicMock()
        runner = SignalBotRunner(cfg, MagicMock(), tg)
        sessions = runner._token_sessions("123456:tok")

        runner.handle_telegram_update({"update_id": 1, "message": {"chat": {"id": 1001}, "text": BTN_NEWS}})
        self.assertIn("News &amp; Session Guard", tg.send_message.call_args.args[0])
        self.assertIn("pause button", tg.send_message.call_args.args[0])

        # Admin manual pause via command
        tg.reset_mock()
        runner.handle_telegram_update(
            {"update_id": 2, "message": {"chat": {"id": 1001}, "text": "/news 45 CPI release"}}
        )
        self.assertTrue(runner.current_news_status().is_blackout)
        self.assertIn("CPI release", tg.send_message.call_args.args[0])

        # Resume via inline callback
        tg.reset_mock()
        runner.dispatch_bot_update(
            {
                "update_id": 3,
                "callback_query": {
                    "id": "cb_res",
                    "data": "news_resume",
                    "from": {"id": 1001},
                    "message": {"chat": {"id": 1001}, "message_id": 9},
                },
            },
            sessions,
        )
        self.assertIsNone(runner._manual_news_pause_until)

        # Non-admin denied pause
        tg.reset_mock()
        runner.dispatch_bot_update(
            {
                "update_id": 4,
                "callback_query": {
                    "id": "cb_no",
                    "data": "news_pause:60",
                    "from": {"id": 9999},
                    "message": {"chat": {"id": 9999}, "message_id": 10},
                },
            },
            sessions,
        )
        self.assertIsNone(runner._manual_news_pause_until)
        self.assertIn("Admin only", tg.answer_callback_query.call_args.kwargs["text"])

    def test_1h_htf_confirmation_blocks_counter_trend_and_matches_walk_forward(self) -> None:
        cfg = _make_config()
        # 200 bars of 10min = ~33 hourly bars (>= 21 required for 1h EMA21).
        # Build steady uptrend -> both 10min and 1h are bullish.
        up_candles = _make_trend_candles(count=200)
        up_candles[-1] = Candle(
            up_candles[-1].timestamp,
            up_candles[-2].close,
            up_candles[-2].close + 3.6,
            up_candles[-2].close - 1.2,
            up_candles[-2].close + 2.4,
        )
        self.assertGreaterEqual(len(resample_candles_to_1h(up_candles)), 21)
        res_up = evaluate_signal(up_candles, cfg)
        self.assertEqual(res_up.action, "BUY")
        self.assertEqual(res_up.htf_trend, "BULLISH")
        self.assertTrue(any("1h EMA9/21 bullish" in c for c in res_up.confluence_checks))

        # Exact O(N) walk-forward parity with evaluate_signal across 200 candles (including live 1h EMA).
        fast = _walk_forward_signals(up_candles, cfg, include_latest_bar=True)
        for end, sig in fast[::13] + [fast[-1]]:
            ref = evaluate_signal(up_candles[:end], cfg)
            self.assertEqual(sig, ref)

        # Build sharp downtrend for 140 bars, then a shorter 60-bar rebound -> 10m turns bullish while 1h EMA9 < EMA21.
        down_part = _make_trend_candles(
            count=140,
            step_pattern=[-4.5, 1.0, -4.0, 0.8],
            start_price=3000.0,
        )
        bounce_start = down_part[-1].timestamp + timedelta(minutes=10)
        bounce_part = _make_trend_candles(
            count=60,
            start=bounce_start,
            step_pattern=[2.2, -1.3, 1.8, -1.1, 2.0, -1.2],
            start_price=down_part[-1].close + 1.5,
        )
        bounce_part[-1] = Candle(
            bounce_part[-1].timestamp,
            bounce_part[-2].close,
            bounce_part[-2].close + 3.6,
            bounce_part[-2].close - 1.2,
            bounce_part[-2].close + 2.4,
        )
        counter_trend = [*down_part, *bounce_part]
        res_blocked = evaluate_signal(counter_trend, cfg)
        self.assertEqual(res_blocked.action, "HOLD")
        self.assertNotEqual(res_blocked.htf_trend, "BULLISH")
        self.assertIn("1h trend", res_blocked.reason)

        # With HTF disabled, the same setup evaluates as BUY.
        res_no_htf = evaluate_signal(counter_trend, _make_config(enable_htf_confirmation=False))
        self.assertEqual(res_no_htf.action, "BUY")


if __name__ == "__main__":
    unittest.main()
