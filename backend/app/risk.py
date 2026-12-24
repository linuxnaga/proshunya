"""The one check every order must pass, in backtests and in paper trading."""

from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from .rules import Rules


@dataclass(frozen=True, slots=True)
class Plan:
    trigger: Decimal
    # The most that will be paid per share.
    entry: Decimal
    shares: int
    cash: Decimal
    # The largest planned loss.
    risk: Decimal


def to_tick(price: Decimal, rounding: str) -> Decimal:
    """US stocks trade in cents, or in hundredths of a cent below $1."""
    return price.quantize(Decimal("0.01") if price >= 1 else Decimal("0.0001"), rounding)


def plan_order(
    opening_price: Decimal,
    equity: Decimal,
    cash_left: Decimal,
    risk_left: Decimal,
    rules: Rules,
) -> Plan | str:
    """Returns the approved order, or the reason it was rejected."""
    trigger = to_tick(opening_price + rules.trigger_offset, ROUND_UP)
    entry = to_tick(trigger + rules.slippage, ROUND_UP)
    loss_per_share = rules.max_loss + rules.slippage
    if entry <= loss_per_share:
        return "Price is too low for the maximum loss"
    wanted = equity * rules.max_position_pct / 100 / entry
    shares = int(wanted.to_integral_value(ROUND_DOWN))
    if shares < 1:
        return "One share is above the position limit"
    if shares * entry > cash_left:
        return "Not enough cash left today"
    if shares * loss_per_share > risk_left:
        return "Would pass the daily loss limit"
    return Plan(trigger, entry, shares, shares * entry, shares * loss_per_share)
