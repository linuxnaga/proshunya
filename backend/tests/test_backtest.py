from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from app.backtest import Bar, run_backtest, run_day
from app.market_time import market_open
from app.rules import Rules

DAY = date(2026, 3, 2)
RULES = Rules()
# Opening at 50.00 gives a trigger of 50.05, an entry of 50.07 after slippage,
# a target of 50.58 and a stop of 49.57.
ENTRY = D("50.07")
FLAT = ("50.00", "50.02", "49.98", "50.00")
TRIGGERED = ("50.00", "50.10", "49.95", "50.05")


def make_bars(*prices, day=DAY, skip=()):
    return [
        Bar(market_open(day) + timedelta(minutes=i), *(D(x) for x in p))
        for i, p in enumerate(prices)
        if i not in skip
    ]


def trade(*prices, rules=RULES, skip=()):
    bars = {"AAA": make_bars(*prices, skip=skip)}
    return run_day(DAY, ["AAA"], bars, D("100000"), rules)[0]


def test_cancels_when_not_triggered_in_first_minute():
    outcome = trade(FLAT, ("50.00", "60.00", "50.00", "60.00"))
    assert outcome.status == "not_triggered"
    assert outcome.profit == 0


def test_needs_the_opening_minute():
    assert trade(TRIGGERED, TRIGGERED, skip=[0]).status == "no_data"
    assert run_day(DAY, ["AAA"], {}, D("100000"), RULES)[0].status == "no_data"


def test_take_profit():
    outcome = trade(TRIGGERED, ("50.05", "50.70", "50.00", "50.60"))
    assert (outcome.detail, outcome.entry_price, outcome.exit_price) == (
        "take_profit",
        ENTRY,
        D("50.58"),
    )
    # 10% of 100,000 buys 199 whole shares at 50.07.
    assert outcome.shares == 199
    assert outcome.profit == D("0.51") * 199


def test_target_must_be_traded_through():
    outcome = trade(TRIGGERED, ("50.05", "50.58", "50.00", "50.50"))
    assert outcome.detail == "data_ended"


def test_gap_above_target_gets_the_opening_price():
    outcome = trade(TRIGGERED, ("51.00", "51.10", "50.90", "51.00"))
    assert (outcome.detail, outcome.exit_price) == ("take_profit", D("51.00"))


def test_stop_wins_when_one_bar_reaches_both():
    outcome = trade(TRIGGERED, ("50.05", "50.90", "49.00", "50.00"))
    assert (outcome.detail, outcome.exit_price) == ("max_loss", D("49.55"))


def test_gap_below_stop_loses_more_than_planned():
    outcome = trade(TRIGGERED, ("48.00", "48.10", "47.90", "48.00"))
    assert (outcome.detail, outcome.exit_price) == ("max_loss", D("47.98"))


def test_breakeven_exit_after_the_wait():
    outcome = trade(TRIGGERED, *[FLAT] * 4, ("50.00", "50.20", "49.95", "50.10"))
    assert (outcome.detail, outcome.exit_price, outcome.minutes_held) == ("break_even", ENTRY, 5)
    assert outcome.profit == 0


def test_breakeven_price_is_ignored_before_the_wait():
    outcome = trade(TRIGGERED, ("50.00", "50.20", "49.95", "50.10"))
    assert outcome.detail == "data_ended"


def test_breakeven_can_end_in_a_loss_at_the_time_limit():
    outcome = trade(TRIGGERED, *[FLAT] * 40)
    assert (outcome.detail, outcome.minutes_held) == ("time_limit", 30)
    assert outcome.exit_price == D("49.98")
    assert outcome.profit < 0


def test_time_limit_uses_the_clock_when_minutes_are_missing():
    outcome = trade(TRIGGERED, *[FLAT] * 40, skip=range(3, 33))
    assert (outcome.detail, outcome.minutes_held) == ("time_limit", 33)


def test_daily_loss_limit_blocks_later_orders():
    rules = Rules(max_daily_loss_pct="0.25")
    symbols = ["AAA", "BBB", "CCC"]
    results = run_day(DAY, symbols, {s: make_bars(FLAT) for s in symbols}, D("100000"), rules)
    # Each order risks 199 * 0.52 = 103.48 of the 250 allowed.
    assert [o.status for o in results] == ["not_triggered", "not_triggered", "rejected"]
    assert results[2].detail == "Would pass the daily loss limit"


def test_never_spends_more_than_the_cash():
    rules = Rules(max_position_pct="60", max_daily_loss_pct="100")
    results = run_day(
        DAY, ["AAA", "BBB"], {s: make_bars(TRIGGERED) for s in ("AAA", "BBB")}, D("100000"), rules
    )
    assert results[0].status == "traded"
    assert results[1].detail == "Not enough cash left today"


def test_rejects_prices_that_do_not_fit_the_limits():
    assert trade(("0.30", "0.40", "0.30", "0.40")).status == "rejected"
    assert trade(("20000", "20001", "19999", "20000")).status == "rejected"


def test_repeat_runs_match_and_equity_carries_over():
    next_day = DAY + timedelta(days=1)
    lists = {next_day: ["AAA"], DAY: ["AAA"]}
    bars = {
        DAY: {"AAA": make_bars(TRIGGERED, ("50.05", "50.70", "50.00", "50.60"))},
        next_day: {"AAA": make_bars(TRIGGERED, ("48", "48", "48", "48"), day=next_day)},
    }
    first = run_backtest(lists, bars, RULES)
    assert first == run_backtest(lists, bars, RULES)
    summary, outcomes = first
    assert [o.day for o in outcomes] == [DAY, next_day]
    assert summary["win_rate_pct"] == "50.0"
    total = sum(o.profit for o in outcomes)
    assert D(summary["net_profit"]) == total.quantize(D("0.01"))
    assert D(summary["max_drawdown_pct"]) > 0


def test_a_high_win_rate_can_still_lose():
    days = [DAY + timedelta(days=i) for i in range(5)]
    win = (TRIGGERED, ("50.05", "50.70", "50.00", "50.60"))
    crash = (TRIGGERED, ("45", "45", "45", "45"))
    bars = {d: {"AAA": make_bars(*win, day=d)} for d in days[:4]}
    bars[days[4]] = {"AAA": make_bars(*crash, day=days[4])}
    summary, _ = run_backtest({d: ["AAA"] for d in days}, bars, RULES)
    assert summary["win_rate_pct"] == "80.0"
    assert D(summary["net_profit"]) < 0


def test_market_open_follows_daylight_saving():
    assert market_open(date(2026, 1, 5)).hour == 14
    assert market_open(date(2026, 7, 6)).hour == 13


def test_rules_reject_nonsense():
    with pytest.raises(ValidationError):
        Rules(max_hold_minutes=5, breakeven_after_minutes=5)
    with pytest.raises(ValidationError):
        Rules(take_profit="0")
    with pytest.raises(ValidationError):
        Rules(leverage=2)
