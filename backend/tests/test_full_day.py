"""Whole trading days against the pretend Alpaca, with and without trouble."""

import random
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select

from app.broker import AlpacaPaper, BrokerError
from app.db import SessionLocal
from app.market_time import market_open
from app.models import PaperTrade, WatchlistItem
from app.trader import ensure_state, run_pass

from .fake_alpaca import FakeAlpaca

DAY = date(2026, 12, 28)
OPEN = market_open(DAY)
SYMBOLS = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"]


@pytest.fixture
def day(owner):
    def start(listed=SYMBOLS, **options):
        with SessionLocal() as db:
            ensure_state(db).enabled = True
            db.add_all(WatchlistItem(day=DAY, symbol=s, position=i) for i, s in enumerate(listed))
            db.commit()
        return FakeAlpaca(now=OPEN - timedelta(seconds=5), opens=OPEN, symbols=SYMBOLS, **options)

    return start


def one_pass(alpaca) -> str | None:
    """Each pass starts from nothing but the database, as after a restart."""
    with SessionLocal() as db, alpaca.client() as client:
        try:
            run_pass(db, AlpacaPaper(client), alpaca.now)
        except BrokerError as e:
            return str(e)


def play(alpaca, until: int, step=lambda alpaca: 2):
    while alpaca.now < OPEN + timedelta(seconds=until):
        one_pass(alpaca)
        alpaca.advance(step(alpaca))


def saved_trades():
    with SessionLocal() as db:
        return db.scalars(select(PaperTrade).order_by(PaperTrade.symbol)).all()


def quick_then_slow(alpaca):
    """Full speed around the open, then fewer passes to keep the test short."""
    return 2 if alpaca.now < OPEN + timedelta(seconds=90) else 15


def check_the_books(alpaca, start_cash=D(100000)):
    trades = saved_trades()
    assert not alpaca.shorted
    assert not any(alpaca.owned.values()), "shares were left over"
    assert not any(t.status in ("pending", "holding") for t in trades)
    buys = [o.symbol for o in alpaca.orders if o.side == "buy"]
    assert len(buys) == len(set(buys))
    assert alpaca.protected("AAA") == 0
    result = sum((t.profit for t in trades if t.profit is not None), D(0))
    assert abs(result - (alpaca.cash - start_cash)) < D("0.05")
    return trades


@pytest.mark.parametrize("seed", range(4))
def test_calm_day(day, seed):
    alpaca = day(seed=seed, part_fill_rate=0.1)
    bare = 0
    while alpaca.now < OPEN + timedelta(minutes=33):
        one_pass(alpaca)
        for symbol, shares in alpaca.owned.items():
            bare = bare + 1 if shares > alpaca.protected(symbol) else 0
            assert bare < 60, "shares stayed without a sell order"
        alpaca.advance(quick_then_slow(alpaca))
    trades = check_the_books(alpaca)
    assert any(t.status == "closed" for t in trades)


@pytest.mark.parametrize("seed", range(8))
def test_bad_connection_and_restarts(day, seed):
    """A third of all requests fail, and the app is away for minutes at a time."""
    alpaca = day(seed=seed, fault_rate=0.33, part_fill_rate=0.2)
    away = random.Random(seed)

    def step(alpaca):
        return away.randint(60, 400) if away.random() < 0.04 else quick_then_slow(alpaca)

    play(alpaca, 45 * 60, step)
    alpaca.fault_rate = 0
    play(alpaca, 47 * 60)
    check_the_books(alpaca)


def test_stays_within_the_request_limit(day):
    alpaca = day(seed=1)
    play(alpaca, 100)
    busiest = max(
        sum(t <= other < t + timedelta(minutes=1) for other in alpaca.requests)
        for t in alpaca.requests
    )
    assert busiest < 150


def test_open_trades_are_followed_when_prices_are_unavailable(day):
    alpaca = day(listed=["AAA", "BBB"], seed=1)
    alpaca.advance(6)
    quiet = alpaca.trades.pop("BBB")
    one_pass(alpaca)
    alpaca.price["AAA"] = alpaca.orders[0].stop
    alpaca.match(alpaca.orders[0])
    alpaca.trades["BBB"] = quiet
    alpaca.data_down = True
    assert one_pass(alpaca)
    assert alpaca.protected("AAA") == alpaca.owned["AAA"] > 0


def test_one_wrong_symbol_does_not_stop_the_others(day):
    alpaca = day(listed=["AAA", "WRONG", "BBB"])
    alpaca.advance(6)
    one_pass(alpaca)
    one_pass(alpaca)
    assert {o.symbol for o in alpaca.orders} == {"AAA", "BBB"}
    wrong = next(t for t in saved_trades() if t.symbol == "WRONG")
    assert wrong.status == "rejected"


def test_nothing_is_bought_on_a_holiday(day):
    alpaca = day(holiday=True)
    # Even if a stray price shows up.
    alpaca.trades = {"AAA": [D(50)]}
    play(alpaca, 70)
    assert alpaca.orders == [] and saved_trades() == []


def test_nothing_is_bought_with_a_wrong_computer_clock(day):
    alpaca = day(clock_error=timedelta(seconds=20))
    alpaca.advance(6)
    assert "clock" in one_pass(alpaca)
    assert alpaca.orders == []
