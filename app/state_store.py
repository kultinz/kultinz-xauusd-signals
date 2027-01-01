"""Persistent signal wave state, active trade tracking, and TP1/TP2/SL follow-up detection."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any

from app.signals import SignalResult
from app.twelvedata import Candle


def _to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    text = str(raw).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return _to_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


@dataclass
class ActiveTrade:
    """Tracks the latest pushed BUY/SELL signal for automatic TP1/TP2/SL follow-ups."""

    symbol: str
    interval: str
    direction: str
    entry_price: float
    stop_loss: float
    take_profit: float
    take_profit_2: float
    opened_candle_time: str
    opened_at: str
    confidence: int
    tp1_hit: bool = False
    tp1_hit_candle_time: str = ""
    status: str = "OPEN"

    @classmethod
    def from_signal(
        cls,
        result: SignalResult,
        opened_at: datetime | None = None,
    ) -> ActiveTrade:
        now_utc = _to_utc(opened_at) if opened_at is not None else datetime.now(timezone.utc)
        return cls(
            symbol=result.symbol,
            interval=result.interval,
            direction=result.action,
            entry_price=result.price,
            stop_loss=result.stop_loss,
            take_profit=result.take_profit,
            take_profit_2=result.take_profit_2,
            opened_candle_time=_to_utc(result.candle_time).isoformat(),
            opened_at=now_utc.isoformat(),
            confidence=int(result.confidence),
            tp1_hit=False,
            tp1_hit_candle_time="",
            status="OPEN",
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ActiveTrade | None:
        try:
            direction = str(data["direction"]).upper()
            if direction not in {"BUY", "SELL"}:
                return None
            return cls(
                symbol=str(data["symbol"]),
                interval=str(data["interval"]),
                direction=direction,
                entry_price=float(data["entry_price"]),
                stop_loss=float(data["stop_loss"]),
                take_profit=float(data["take_profit"]),
                take_profit_2=float(data["take_profit_2"]),
                opened_candle_time=str(data["opened_candle_time"]),
                opened_at=str(data.get("opened_at") or data["opened_candle_time"]),
                confidence=int(data.get("confidence", 0)),
                tp1_hit=bool(data.get("tp1_hit", False)),
                tp1_hit_candle_time=str(data.get("tp1_hit_candle_time", "")),
                status=str(data.get("status", "OPEN")),
            )
        except (KeyError, TypeError, ValueError):
            return None


@dataclass(frozen=True)
class TradeFollowUpEvent:
    """Emitted when an active trade hits TP1, TP2, breakeven, or stop loss."""

    kind: str
    trade: ActiveTrade
    trigger_price: float
    candle_time: datetime
    pnl_points: float


def evaluate_active_trade_updates(
    trade: ActiveTrade,
    candles: list[Candle],
) -> list[TradeFollowUpEvent]:
    """Advance `trade` against candles strictly after its entry bar and emit follow-up events."""
    if trade.status != "OPEN" or not candles:
        return []
    opened_ts = _parse_iso_utc(trade.opened_candle_time)
    if opened_ts is None:
        return []

    post_bars = sorted(
        (bar for bar in candles if _to_utc(bar.timestamp) > opened_ts),
        key=lambda bar: _to_utc(bar.timestamp),
    )
    if not post_bars:
        return []

    events: list[TradeFollowUpEvent] = []

    if not trade.tp1_hit:
        for bar in post_bars:
            bar_ts = _to_utc(bar.timestamp)
            if trade.direction == "BUY":
                if bar.low <= trade.stop_loss:
                    trade.status = "SL_LOSS"
                    events.append(
                        TradeFollowUpEvent(
                            kind="SL_HIT",
                            trade=replace(trade),
                            trigger_price=trade.stop_loss,
                            candle_time=bar_ts,
                            pnl_points=round(trade.stop_loss - trade.entry_price, 2),
                        )
                    )
                    return events
                if bar.high >= trade.take_profit:
                    trade.tp1_hit = True
                    trade.tp1_hit_candle_time = bar_ts.isoformat()
                    if bar.high >= trade.take_profit_2:
                        trade.status = "TP2_WIN"
                        events.append(
                            TradeFollowUpEvent(
                                kind="TP2_HIT",
                                trade=replace(trade),
                                trigger_price=trade.take_profit_2,
                                candle_time=bar_ts,
                                pnl_points=round(trade.take_profit_2 - trade.entry_price, 2),
                            )
                        )
                        return events
                    events.append(
                        TradeFollowUpEvent(
                            kind="TP1_HIT",
                            trade=replace(trade),
                            trigger_price=trade.take_profit,
                            candle_time=bar_ts,
                            pnl_points=round(trade.take_profit - trade.entry_price, 2),
                        )
                    )
                    break
            else:
                if bar.high >= trade.stop_loss:
                    trade.status = "SL_LOSS"
                    events.append(
                        TradeFollowUpEvent(
                            kind="SL_HIT",
                            trade=replace(trade),
                            trigger_price=trade.stop_loss,
                            candle_time=bar_ts,
                            pnl_points=round(trade.entry_price - trade.stop_loss, 2),
                        )
                    )
                    return events
                if bar.low <= trade.take_profit:
                    trade.tp1_hit = True
                    trade.tp1_hit_candle_time = bar_ts.isoformat()
                    if bar.low <= trade.take_profit_2:
                        trade.status = "TP2_WIN"
                        events.append(
                            TradeFollowUpEvent(
                                kind="TP2_HIT",
                                trade=replace(trade),
                                trigger_price=trade.take_profit_2,
                                candle_time=bar_ts,
                                pnl_points=round(trade.entry_price - trade.take_profit_2, 2),
                            )
                        )
                        return events
                    events.append(
                        TradeFollowUpEvent(
                            kind="TP1_HIT",
                            trade=replace(trade),
                            trigger_price=trade.take_profit,
                            candle_time=bar_ts,
                            pnl_points=round(trade.entry_price - trade.take_profit, 2),
                        )
                    )
                    break

    if trade.tp1_hit and trade.status == "OPEN":
        tp1_ts = _parse_iso_utc(trade.tp1_hit_candle_time) or opened_ts
        runner_bars = [bar for bar in post_bars if _to_utc(bar.timestamp) > tp1_ts]
        for bar in runner_bars:
            bar_ts = _to_utc(bar.timestamp)
            if trade.direction == "BUY":
                if bar.low <= trade.entry_price:
                    trade.status = "BE_CLOSED"
                    events.append(
                        TradeFollowUpEvent(
                            kind="BREAKEVEN_HIT",
                            trade=replace(trade),
                            trigger_price=trade.entry_price,
                            candle_time=bar_ts,
                            pnl_points=0.0,
                        )
                    )
                    break
                if bar.high >= trade.take_profit_2:
                    trade.status = "TP2_WIN"
                    events.append(
                        TradeFollowUpEvent(
                            kind="TP2_HIT",
                            trade=replace(trade),
                            trigger_price=trade.take_profit_2,
                            candle_time=bar_ts,
                            pnl_points=round(trade.take_profit_2 - trade.entry_price, 2),
                        )
                    )
                    break
            else:
                if bar.high >= trade.entry_price:
                    trade.status = "BE_CLOSED"
                    events.append(
                        TradeFollowUpEvent(
                            kind="BREAKEVEN_HIT",
                            trade=replace(trade),
                            trigger_price=trade.entry_price,
                            candle_time=bar_ts,
                            pnl_points=0.0,
                        )
                    )
                    break
                if bar.low <= trade.take_profit_2:
                    trade.status = "TP2_WIN"
                    events.append(
                        TradeFollowUpEvent(
                            kind="TP2_HIT",
                            trade=replace(trade),
                            trigger_price=trade.take_profit_2,
                            candle_time=bar_ts,
                            pnl_points=round(trade.entry_price - trade.take_profit_2, 2),
                        )
                    )
                    break

    return events


@dataclass
class PersistedBotState:
    """Serialized runtime state surviving restarts on bot-hosting.net or Docker."""

    last_alert_direction: str | None = None
    last_alert_candle_time: str | None = None
    active_trade: ActiveTrade | None = None
    last_scheduled_recap_key: tuple[str, str] | None = None
    manual_news_pause_until: str | None = None
    manual_news_reason: str = ""
    tp1_wins: int = 0
    tp2_wins: int = 0
    sl_losses: int = 0
    be_closes: int = 0


class SignalStateStore:
    """Thread-safe atomic JSON persistence for signal wave & active trade state."""

    def __init__(self, file_path: str = "data/signal_state.json") -> None:
        self.file_path = Path(file_path)
        self._lock = threading.Lock()

    def load(self) -> PersistedBotState:
        with self._lock:
            if not self.file_path.is_file():
                return PersistedBotState()
            try:
                raw = json.loads(self.file_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return PersistedBotState()
            if not isinstance(raw, dict):
                return PersistedBotState()

            direction = raw.get("last_alert_direction")
            if direction not in {"BUY", "SELL"}:
                direction = None

            candle_time = raw.get("last_alert_candle_time")
            candle_time_str = str(candle_time) if isinstance(candle_time, str) and candle_time else None

            trade_raw = raw.get("active_trade")
            active_trade = ActiveTrade.from_dict(trade_raw) if isinstance(trade_raw, dict) else None

            recap_raw = raw.get("last_scheduled_recap_key")
            recap_key: tuple[str, str] | None = None
            if (
                isinstance(recap_raw, list)
                and len(recap_raw) == 2
                and all(isinstance(part, str) for part in recap_raw)
            ):
                recap_key = (recap_raw[0], recap_raw[1])

            pause_raw = raw.get("manual_news_pause_until")
            pause_until = str(pause_raw) if isinstance(pause_raw, str) and pause_raw else None

            return PersistedBotState(
                last_alert_direction=direction,
                last_alert_candle_time=candle_time_str,
                active_trade=active_trade,
                last_scheduled_recap_key=recap_key,
                manual_news_pause_until=pause_until,
                manual_news_reason=str(raw.get("manual_news_reason", "")),
                tp1_wins=max(0, int(raw.get("tp1_wins", 0) or 0)),
                tp2_wins=max(0, int(raw.get("tp2_wins", 0) or 0)),
                sl_losses=max(0, int(raw.get("sl_losses", 0) or 0)),
                be_closes=max(0, int(raw.get("be_closes", 0) or 0)),
            )

    def save(self, state: PersistedBotState) -> None:
        with self._lock:
            payload: dict[str, Any] = {
                "last_alert_direction": state.last_alert_direction,
                "last_alert_candle_time": state.last_alert_candle_time,
                "active_trade": state.active_trade.to_dict() if state.active_trade is not None else None,
                "last_scheduled_recap_key": (
                    list(state.last_scheduled_recap_key)
                    if state.last_scheduled_recap_key is not None
                    else None
                ),
                "manual_news_pause_until": state.manual_news_pause_until,
                "manual_news_reason": state.manual_news_reason,
                "tp1_wins": state.tp1_wins,
                "tp2_wins": state.tp2_wins,
                "sl_losses": state.sl_losses,
                "be_closes": state.be_closes,
            }
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self.file_path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
            os.replace(tmp_path, self.file_path)
            try:
                os.chmod(self.file_path, 0o600)
            except OSError:
                pass
