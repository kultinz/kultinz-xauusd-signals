"""Beginner-friendly position / lot size calculator for XAU/USD, metals, FX, and crypto."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

from app.signals import SignalResult

DEFAULT_LOT_BALANCE = 500.0
DEFAULT_LOT_RISK_PCT = 1.0
LOT_BALANCE_PRESETS: tuple[float, ...] = (50.0, 100.0, 200.0, 500.0, 1000.0, 2500.0, 5000.0, 10000.0)
LOT_RISK_PRESETS: tuple[float, ...] = (0.5, 1.0, 2.0, 3.0)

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


class LotCalculatorError(ValueError):
    """Raised when lot-size calculator input is invalid or incomplete."""


@dataclass(frozen=True)
class LotCalculation:
    """Computed lot size, actual risk, TP projections, and small-account guidance."""

    symbol: str
    balance: float
    risk_pct: float
    target_risk_amount: float
    entry_price: float | None
    stop_loss_price: float | None
    sl_distance: float
    tp1_price: float | None
    tp2_price: float | None
    tp1_distance: float | None
    tp2_distance: float | None
    signal_action: str | None
    signal_bias: str | None
    contract_size: float
    raw_lots: float
    recommended_lots: float
    below_min_lot: bool
    actual_risk_amount: float
    actual_risk_pct: float
    tp1_profit_amount: float | None
    tp2_profit_amount: float | None
    cent_lots: float


def resolve_contract_size(symbol: str, configured_size: float = 100.0) -> float:
    """Return broker contract size (units per 1.00 standard lot) for the instrument."""
    if configured_size > 0 and configured_size != 100.0:
        return configured_size

    clean = symbol.strip().upper()
    if "/" in clean:
        base, quote = clean.split("/", 1)
        base = base.strip()
        quote = quote.strip()
    elif len(clean) == 6 and clean.endswith("USD"):
        base, quote = clean[:3], "USD"
    else:
        base, quote = clean, ""

    if base == "XAU":
        return 100.0
    if base == "XAG":
        return 5000.0
    if base in _CRYPTO_BASES:
        return 1.0
    if quote == "USD" and len(base) == 3 and base not in {"XAU", "XAG"}:
        return 100000.0
    return configured_size if configured_size > 0 else 100.0


def _clean_number_token(token: str) -> float:
    cleaned = token.strip().strip("$%,").replace(",", "")
    value = float(cleaned)
    if math.isnan(value) or math.isinf(value):
        raise ValueError("non-finite number")
    return value


def parse_lot_arguments(
    raw_args: str,
    default_balance: float = DEFAULT_LOT_BALANCE,
    default_risk_pct: float = DEFAULT_LOT_RISK_PCT,
) -> tuple[float, float, float | None]:
    """Parse `/lot [balance] [risk%] [sl_price_or_distance]` into validated floats."""
    tokens = raw_args.strip().split()
    if not tokens:
        return default_balance, default_risk_pct, None
    if len(tokens) > 3:
        raise LotCalculatorError(
            "Usage: /lot <balance> [risk%] [sl_price_or_distance] — Example: /lot 500 1"
        )

    try:
        balance = _clean_number_token(tokens[0])
        risk_pct = _clean_number_token(tokens[1]) if len(tokens) >= 2 else default_risk_pct
        sl_override = _clean_number_token(tokens[2]) if len(tokens) == 3 else None
    except ValueError as exc:
        raise LotCalculatorError(
            "Usage: /lot <balance> [risk%] [sl_price_or_distance] — Example: /lot 500 1"
        ) from exc

    if not (1.0 <= balance <= 100_000_000.0):
        raise LotCalculatorError("Account balance must be between $1 and $100,000,000.")
    if not (0.1 <= risk_pct <= 25.0):
        raise LotCalculatorError(
            "Risk % must be between 0.1% and 25% (1%–2% is recommended)."
        )
    if sl_override is not None and sl_override <= 0:
        raise LotCalculatorError("Stop Loss price or distance must be greater than 0.")
    return balance, risk_pct, sl_override


def calculate_position_size(
    symbol: str,
    balance: float,
    risk_pct: float,
    signal: SignalResult | None = None,
    sl_override: float | None = None,
    contract_size: float = 100.0,
) -> LotCalculation:
    """Compute a conservative standard lot size plus cent-lot guidance for small accounts."""
    unit_size = resolve_contract_size(symbol, contract_size)

    if sl_override is not None:
        if signal is not None and sl_override >= signal.price * 0.5:
            entry_price: float | None = signal.price
            stop_loss_price: float | None = sl_override
            sl_distance = abs(signal.price - sl_override)
            tp1_price: float | None = signal.take_profit
            tp2_price: float | None = signal.take_profit_2
            tp1_distance: float | None = abs(signal.take_profit - signal.price)
            tp2_distance: float | None = abs(signal.take_profit_2 - signal.price)
            signal_action: str | None = signal.action
            signal_bias: str | None = signal.bias
        else:
            entry_price = signal.price if signal is not None else None
            stop_loss_price = None
            sl_distance = sl_override
            tp1_price = None
            tp2_price = None
            tp1_distance = None
            tp2_distance = None
            signal_action = signal.action if signal is not None else None
            signal_bias = signal.bias if signal is not None else None
    else:
        if signal is None:
            raise LotCalculatorError(
                "Live market signal is not available yet — enter your Stop Loss distance manually, e.g. /lot 500 1 4.50"
            )
        entry_price = signal.price
        stop_loss_price = signal.stop_loss
        sl_distance = abs(signal.price - signal.stop_loss)
        tp1_price = signal.take_profit
        tp2_price = signal.take_profit_2
        tp1_distance = abs(signal.take_profit - signal.price)
        tp2_distance = abs(signal.take_profit_2 - signal.price)
        signal_action = signal.action
        signal_bias = signal.bias

    if sl_distance < 0.05:
        raise LotCalculatorError("Stop Loss distance must be at least $0.05 away from entry.")

    target_risk = balance * (risk_pct / 100.0)
    raw_lots = target_risk / (sl_distance * unit_size)
    if raw_lots < 0.01 - 1e-9:
        below_min_lot = True
        recommended_lots = 0.01
    else:
        below_min_lot = False
        recommended_lots = round(math.floor(raw_lots * 100.0 + 1e-9) / 100.0, 2)

    actual_risk_amount = round(recommended_lots * unit_size * sl_distance, 2)
    actual_risk_pct = round((actual_risk_amount / balance) * 100.0, 2)
    tp1_profit = (
        round(recommended_lots * unit_size * tp1_distance, 2) if tp1_distance is not None else None
    )
    tp2_profit = (
        round(recommended_lots * unit_size * tp2_distance, 2) if tp2_distance is not None else None
    )
    cent_lots = round(max(0.01, math.floor(raw_lots * 10000.0 + 1e-9) / 100.0), 2)

    return LotCalculation(
        symbol=symbol,
        balance=balance,
        risk_pct=risk_pct,
        target_risk_amount=round(target_risk, 2),
        entry_price=entry_price,
        stop_loss_price=stop_loss_price,
        sl_distance=round(sl_distance, 2),
        tp1_price=tp1_price,
        tp2_price=tp2_price,
        tp1_distance=round(tp1_distance, 2) if tp1_distance is not None else None,
        tp2_distance=round(tp2_distance, 2) if tp2_distance is not None else None,
        signal_action=signal_action,
        signal_bias=signal_bias,
        contract_size=unit_size,
        raw_lots=raw_lots,
        recommended_lots=recommended_lots,
        below_min_lot=below_min_lot,
        actual_risk_amount=actual_risk_amount,
        actual_risk_pct=actual_risk_pct,
        tp1_profit_amount=tp1_profit,
        tp2_profit_amount=tp2_profit,
        cent_lots=cent_lots,
    )


def _format_balance_label(amount: float) -> str:
    if amount >= 1000:
        val = amount / 1000.0
        return f"${val:g}k"
    return f"${amount:g}"


def build_lot_calculator_keyboard(
    selected_balance: float,
    selected_risk_pct: float,
) -> dict[str, Any]:
    """Build inline preset buttons for instant one-tap lot-size recalculation."""
    bal_row_1: list[dict[str, str]] = []
    bal_row_2: list[dict[str, str]] = []
    for idx, amount in enumerate(LOT_BALANCE_PRESETS):
        label = _format_balance_label(amount)
        if math.isclose(amount, selected_balance, rel_tol=0.0, abs_tol=1e-6):
            label = f"✓ {label}"
        btn = {"text": label, "callback_data": f"lot_bal:{amount:g}"}
        if idx < 4:
            bal_row_1.append(btn)
        else:
            bal_row_2.append(btn)

    risk_row: list[dict[str, str]] = []
    for risk in LOT_RISK_PRESETS:
        label = f"{risk:g}%"
        if math.isclose(risk, selected_risk_pct, rel_tol=0.0, abs_tol=1e-6):
            label = f"✓ {label}"
        risk_row.append({"text": label, "callback_data": f"lot_risk:{risk:g}"})

    return {"inline_keyboard": [bal_row_1, bal_row_2, risk_row]}
