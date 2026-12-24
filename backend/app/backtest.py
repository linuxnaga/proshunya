"""Replays the OTOCO rules on one-minute prices.

One-minute bars hide the order of prices inside the minute. Where that matters, this code
takes the worse outcome: if the stop and a profit exit both fit in one bar, the stop wins.
It does no input or output, so the same bars and rules always give the same result.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Literal

from .market_time import market_open
from .rules import Rules

ZERO = Decimal(0)
CENT = Decimal("0.01")

Status = Literal["traded", "not_triggered", "rejected", "no_data"]


@dataclass(frozen=True, slots=True)
class Bar:
    ts: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True, slots=True)
class Exit:
    ts: datetime
    price: Decimal
    reason: Literal["take_profit", "break_even", "max_loss", "time_limit", "data_ended"]


@dataclass(frozen=True, slots=True)
class Outcome:
    day: date
    symbol: str
    status: Status
    detail: str
    shares: int = 0
    entry_price: Decimal | None = None
    exit_price: Decimal | None = None
    exit_at: datetime | None = None
    minutes_held: int | None = None
    profit: Decimal = ZERO


def find_exit(bars: Sequence[Bar], entry: Decimal, rules: Rules) -> Exit:
    """`bars` starts with the bar in which the buy order filled."""
    entered = bars[0].ts
    stop = entry - rules.max_loss
    target = entry + rules.take_profit
    breakeven_from = entered + timedelta(minutes=rules.breakeven_after_minutes)
    time_limit = entered + timedelta(minutes=rules.max_hold_minutes)

    for i, bar in enumerate(bars):
        waiting_for_breakeven = bar.ts >= breakeven_from
        limit = entry if waiting_for_breakeven else target
        # The entry bar opened before the buy, so its opening price cannot be an exit.
        if i > 0:
            if bar.open <= stop:
                return Exit(bar.ts, max(bar.open - rules.slippage, ZERO), "max_loss")
            if bar.open >= limit:
                if waiting_for_breakeven:
                    price = max(entry, bar.open - rules.slippage)
                    return Exit(bar.ts, price, "break_even")
                return Exit(bar.ts, bar.open, "take_profit")
            if bar.ts >= time_limit:
                return Exit(bar.ts, max(bar.open - rules.slippage, ZERO), "time_limit")
        if bar.low <= stop:
            return Exit(bar.ts, max(stop - rules.slippage, ZERO), "max_loss")
        # A limit order is only sure to fill once the price trades beyond it.
        if bar.high > limit:
            reason = "break_even" if waiting_for_breakeven else "take_profit"
            return Exit(bar.ts, limit, reason)

    last = bars[-1]
    return Exit(last.ts, max(last.close - rules.slippage, ZERO), "data_ended")


def run_day(
    day: date,
    symbols: Sequence[str],
    bars: Mapping[str, Sequence[Bar]],
    equity: Decimal,
    rules: Rules,
) -> list[Outcome]:
    """Trades one day's list in order. All orders are open at once, so each approved order
    reserves its cash and its largest planned loss even if it never triggers."""
    opened = market_open(day)
    cash_left = equity
    risk_left = equity * rules.max_daily_loss_pct / 100
    outcomes = []

    for symbol in symbols:
        day_bars = [b for b in bars.get(symbol, ()) if b.ts >= opened]
        if not day_bars or day_bars[0].ts != opened:
            outcomes.append(Outcome(day, symbol, "no_data", "No price for the opening minute"))
            continue

        first = day_bars[0]
        trigger = first.open + rules.trigger_offset
        entry = trigger + rules.slippage
        loss_per_share = rules.max_loss + rules.slippage
        if entry <= loss_per_share:
            outcomes.append(
                Outcome(day, symbol, "rejected", "Price is too low for the maximum loss")
            )
            continue

        wanted = equity * rules.max_position_pct / 100 / entry
        shares = int(wanted.to_integral_value(ROUND_DOWN))
        if shares < 1:
            outcomes.append(
                Outcome(day, symbol, "rejected", "One share is above the position limit")
            )
            continue
        if shares * entry > cash_left:
            outcomes.append(Outcome(day, symbol, "rejected", "Not enough cash left today"))
            continue
        if shares * loss_per_share > risk_left:
            outcomes.append(Outcome(day, symbol, "rejected", "Would pass the daily loss limit"))
            continue
        cash_left -= shares * entry
        risk_left -= shares * loss_per_share

        if first.high < trigger:
            outcomes.append(
                Outcome(day, symbol, "not_triggered", "Cancelled after the first minute")
            )
            continue

        exit_ = find_exit(day_bars, entry, rules)
        outcomes.append(
            Outcome(
                day=day,
                symbol=symbol,
                status="traded",
                detail=exit_.reason,
                shares=shares,
                entry_price=entry,
                exit_price=exit_.price,
                exit_at=exit_.ts,
                minutes_held=int((exit_.ts - opened).total_seconds() // 60),
                profit=(exit_.price - entry) * shares,
            )
        )
    return outcomes


def run_backtest(
    lists: Mapping[date, Sequence[str]],
    bars: Mapping[date, Mapping[str, Sequence[Bar]]],
    rules: Rules,
) -> tuple[dict, list[Outcome]]:
    equity = peak = rules.starting_cash
    max_drawdown = ZERO
    outcomes: list[Outcome] = []
    for day in sorted(lists):
        results = run_day(day, lists[day], bars.get(day, {}), equity, rules)
        outcomes.extend(results)
        equity += sum((o.profit for o in results), ZERO)
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak * 100)
    return summarise(outcomes, len(lists), rules.starting_cash, equity, max_drawdown), outcomes


def summarise(
    outcomes: Sequence[Outcome],
    days: int,
    start: Decimal,
    end: Decimal,
    max_drawdown: Decimal,
) -> dict:
    trades = [o for o in outcomes if o.status == "traded"]
    gains = [o.profit for o in trades if o.profit > 0]
    losses = [o.profit for o in trades if o.profit < 0]
    exits: dict[str, int] = {}
    for trade in trades:
        exits[trade.detail] = exits.get(trade.detail, 0) + 1

    def money(value: Decimal) -> str:
        return str(value.quantize(CENT))

    def average(values: Sequence[Decimal]) -> str | None:
        return money(sum(values, ZERO) / len(values)) if values else None

    return {
        "days": days,
        "trades": len(trades),
        "winners": len(gains),
        "losers": len(losses),
        "not_triggered": sum(o.status == "not_triggered" for o in outcomes),
        "rejected": sum(o.status == "rejected" for o in outcomes),
        "no_data": sum(o.status == "no_data" for o in outcomes),
        "win_rate_pct": (
            str((Decimal(len(gains)) * 100 / len(trades)).quantize(Decimal("0.1")))
            if trades
            else None
        ),
        "average_gain": average(gains),
        "average_loss": average(losses),
        "average_result": average([t.profit for t in trades]),
        "net_profit": money(end - start),
        "final_equity": money(end),
        "max_drawdown_pct": money(max_drawdown),
        "exits": dict(sorted(exits.items())),
    }
