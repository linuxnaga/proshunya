"""Runs the trader against a small stand-in for the broker and a clock the tests control."""

from datetime import date, datetime, timedelta
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import select

from app.broker import (
    Account,
    AlpacaPaper,
    BrokerError,
    MarketClock,
    OpeningTrades,
    Order,
    OrderRefused,
)
from app.db import SessionLocal
from app.market_time import market_open
from app.models import PaperEvent, PaperTrade, WatchlistItem
from app.rules import Rules
from app.trader import ensure_state, run_pass

DAY = date(2026, 3, 2)
OPEN = market_open(DAY)


class FakeBroker:
    """Refuses reused ids and selling shares that are not free, as the real one does."""

    def __init__(self):
        self.now = OPEN
        self.book: dict[str, Order] = {}
        self.sent: dict[str, dict] = {}
        self.prices = {"AAA": OpeningTrades(D("50.00"), D("50.00"))}
        self.held: set[str] = set()
        self.owned: dict[str, int] = {}
        self.blocked = False
        self.down = False
        self.lose_answers = False
        self.refuse_oco = False

    def account(self):
        self.check()
        return Account(D("100000"), D("100000"), self.blocked)

    def market_clock(self):
        return MarketClock(self.now, True)

    def check(self):
        if self.down:
            raise BrokerError("Could not reach Alpaca")

    def held_symbols(self):
        return self.held

    def opening_trades(self, symbols, start, end):
        return {s: self.prices[s] for s in symbols if s in self.prices}

    def orders(self, since):
        self.check()
        return dict(self.book)

    def cancel(self, order):
        self.check()
        for part in (order, *order.legs):
            if part.working:
                part.status = "canceled"

    def add(self, client_id, kind, legs=(), **sent):
        self.check()
        if client_id in self.book:
            return
        self.book[client_id] = Order(client_id, client_id, "new", kind, legs=list(legs))
        self.sent[client_id] = sent
        if self.lose_answers:
            raise BrokerError("Could not reach Alpaca")

    def buy(self, client_id, symbol, shares, trigger, limit):
        self.add(
            client_id, "stop_limit", symbol=symbol, shares=shares, trigger=trigger, limit=limit
        )

    def free(self, symbol):
        offered = sum(
            sent["shares"]
            for client_id, sent in self.sent.items()
            if sent["symbol"] == symbol and "-buy" not in client_id and self.book[client_id].working
        )
        return self.owned.get(symbol, 0) - offered

    def sell_at(self, client_id, symbol, shares, limit, stop):
        if self.refuse_oco:
            raise OrderRefused("Alpaca refused the request: no")
        assert client_id in self.book or shares <= self.free(symbol)
        leg = Order(client_id + "-leg", client_id + "-leg", "held", "stop")
        self.add(client_id, "limit", [leg], symbol=symbol, shares=shares, limit=limit, stop=stop)

    def sell_now(self, client_id, symbol, shares):
        assert client_id in self.book or shares <= self.free(symbol)
        self.add(client_id, "market", symbol=symbol, shares=shares)

    def fill(self, step, price, shares=None, leg=False, symbol="AAA"):
        client_id = f"proshunya-20260302-{symbol}-{step}"
        order, sent = self.book[client_id], self.sent[client_id]
        part = order.legs[0] if leg else order
        assert part.working
        part.filled = shares or sent["shares"]
        part.average_price = D(price)
        part.filled_at = self.now
        if part.filled == sent["shares"]:
            for other in (order, *order.legs):
                other.status = "filled" if other is part else "canceled"
        else:
            part.status = "partially_filled"
        change = part.filled if step == "buy" else -part.filled
        self.owned[symbol] = self.owned.get(symbol, 0) + change


class Desk:
    def __init__(self, db):
        self.db, self.broker = db, FakeBroker()

    def at(self, minutes=0, seconds=0):
        self.broker.now = OPEN + timedelta(minutes=minutes, seconds=seconds)
        run_pass(self.db, self.broker, self.broker.now)
        self.db.commit()

    def trade(self, symbol="AAA"):
        return self.db.get(PaperTrade, (DAY, symbol))

    def list(self, *symbols):
        self.db.add_all(WatchlistItem(day=DAY, symbol=s, position=i) for i, s in enumerate(symbols))
        self.db.commit()

    def enable(self, on=True):
        ensure_state(self.db).enabled = on
        self.db.commit()

    def buy(self):
        """Gets to a filled buy with its first sell order in place."""
        self.at(seconds=2)
        self.broker.fill("buy", "50.06")
        self.at(seconds=4)

    def steps(self):
        return [client_id.rsplit("-", 1)[1] for client_id in self.broker.book]


@pytest.fixture
def desk(owner):
    with SessionLocal() as db:
        desk = Desk(db)
        desk.enable()
        desk.list("AAA")
        yield desk


def test_take_profit(desk):
    desk.buy()
    assert desk.broker.sent["proshunya-20260302-AAA-buy"] == {
        "symbol": "AAA",
        "shares": 199,
        "trigger": D("50.05"),
        "limit": D("50.07"),
    }
    sent = desk.broker.sent["proshunya-20260302-AAA-target"]
    assert (sent["shares"], sent["limit"], sent["stop"]) == (199, D("50.57"), D("49.56"))
    desk.broker.fill("target", "50.57")
    desk.at(minutes=2)
    trade = desk.trade()
    assert (trade.status, trade.detail) == ("closed", "Take profit")
    assert trade.profit == D("0.51") * 199


def test_nothing_happens_before_the_open_or_when_off(desk):
    desk.at(minutes=-1)
    desk.enable(False)
    desk.at(seconds=5)
    desk.enable()
    desk.at(minutes=1)
    assert desk.broker.book == {}
    assert desk.trade() is None


def test_untriggered_buy_is_cancelled_after_one_minute(desk):
    desk.at(seconds=2)
    desk.at(seconds=58)
    assert desk.trade().status == "pending"
    desk.at(minutes=1)
    desk.at(minutes=1, seconds=2)
    assert (desk.trade().status, desk.steps()) == ("not_triggered", ["buy"])


def test_price_already_past_the_trigger_uses_a_limit_order(desk):
    desk.broker.prices["AAA"] = OpeningTrades(D("50.00"), D("50.40"))
    desk.at(seconds=2)
    sent = desk.broker.sent["proshunya-20260302-AAA-buy"]
    assert (sent["trigger"], sent["limit"]) == (None, D("50.07"))


def test_maximum_loss(desk):
    desk.buy()
    desk.broker.fill("target", "49.50", leg=True)
    desk.at(minutes=1)
    trade = desk.trade()
    assert (trade.status, trade.detail, trade.profit) == (
        "closed",
        "Maximum loss",
        D("-0.56") * 199,
    )


def test_breakeven_replaces_the_target_after_the_wait(desk):
    desk.buy()
    desk.at(minutes=4, seconds=50)
    assert desk.steps() == ["buy", "target"]
    desk.at(minutes=5, seconds=2)
    desk.at(minutes=5, seconds=4)
    assert desk.steps() == ["buy", "target", "breakeven"]
    sent = desk.broker.sent["proshunya-20260302-AAA-breakeven"]
    assert (sent["limit"], sent["stop"]) == (D("50.06"), D("49.56"))
    desk.broker.fill("breakeven", "50.06")
    desk.at(minutes=6)
    assert (desk.trade().detail, desk.trade().profit) == ("Break-even", 0)


def test_longest_hold_sells_at_market(desk):
    desk.buy()
    for seconds in range(300, 310, 2):
        desk.at(seconds=seconds)
    for seconds in range(1802, 1808, 2):
        desk.at(seconds=seconds)
    assert desk.steps() == ["buy", "target", "breakeven", "sell1"]
    desk.broker.fill("sell1", "49.90")
    desk.at(minutes=31)
    assert desk.trade().status == "closed"
    assert desk.trade().profit == D("-0.16") * 199


def test_part_filled_buy_is_cut_short_and_protected(desk):
    desk.at(seconds=2)
    desk.broker.fill("buy", "50.06", shares=40)
    desk.at(seconds=4)
    desk.at(seconds=6)
    assert desk.trade().shares == 40
    assert desk.broker.sent["proshunya-20260302-AAA-target"]["shares"] == 40


def test_part_filled_sale_sells_only_the_rest(desk):
    desk.buy()
    desk.broker.fill("target", "50.57", shares=99)
    desk.at(minutes=5, seconds=2)
    desk.at(minutes=5, seconds=4)
    assert desk.broker.sent["proshunya-20260302-AAA-breakeven"]["shares"] == 100
    desk.broker.fill("breakeven", "50.06")
    desk.at(minutes=6)
    assert desk.trade().profit == D("0.51") * 99


def test_stop_cancels_buys_but_keeps_sell_orders(desk):
    desk.db.add(WatchlistItem(day=DAY, symbol="BBB", position=1))
    desk.db.commit()
    desk.broker.prices["BBB"] = OpeningTrades(D("20"), D("20"))
    desk.buy()
    desk.enable(False)
    desk.at(seconds=6)
    desk.at(seconds=8)
    assert desk.trade("BBB").detail == "Cancelled when trading was stopped"
    assert desk.trade().status == "holding"
    assert desk.broker.book["proshunya-20260302-AAA-target"].working


def test_sell_everything(desk, owner):
    desk.buy()
    assert owner.post("/api/paper/sell-all").status_code == 204
    desk.db.rollback()
    desk.at(seconds=6)
    desk.at(seconds=8)
    desk.broker.fill("sell1", "50.00")
    desk.at(seconds=10)
    assert desk.trade().detail == "Sold by you"
    assert owner.get("/api/paper").json()["enabled"] is False


def test_refused_sell_order_falls_back_to_market(desk):
    desk.broker.refuse_oco = True
    desk.buy()
    assert desk.steps() == ["buy", "sell1"]


def test_sell_order_cancelled_elsewhere_falls_back_to_market(desk):
    desk.buy()
    desk.broker.cancel(desk.broker.book["proshunya-20260302-AAA-target"])
    desk.at(seconds=6)
    assert desk.steps() == ["buy", "target", "sell1"]


def test_a_failed_market_sale_is_tried_again(desk):
    desk.broker.refuse_oco = True
    desk.buy()
    desk.broker.book["proshunya-20260302-AAA-sell1"].status = "rejected"
    desk.at(seconds=6)
    desk.broker.fill("sell2", "50.00")
    desk.at(seconds=8)
    assert desk.trade().status == "closed"


def test_lost_answers_do_not_repeat_orders(desk):
    desk.broker.lose_answers = True
    desk.at(seconds=2)
    desk.at(seconds=4)
    assert desk.steps() == ["buy"]
    desk.broker.fill("buy", "50.06")
    with pytest.raises(BrokerError):
        desk.at(seconds=6)
    desk.at(seconds=8)
    assert desk.steps() == ["buy", "target"]
    assert desk.trade().status == "holding"


def test_unconfirmed_market_sale_keeps_its_id(desk):
    desk.broker.refuse_oco = True
    desk.at(seconds=2)
    desk.broker.fill("buy", "50.06")
    real = desk.broker.sell_now

    def unreachable(*_):
        raise BrokerError("Could not reach Alpaca")

    desk.broker.sell_now = unreachable
    for seconds in (4, 6):
        with pytest.raises(BrokerError):
            desk.at(seconds=seconds)
    desk.broker.sell_now = real
    desk.at(seconds=8)
    assert desk.steps() == ["buy", "sell1"]


def test_recovers_after_the_broker_was_unreachable(desk):
    desk.buy()
    desk.broker.down = True
    with pytest.raises(BrokerError):
        desk.at(minutes=10)
    desk.broker.down = False
    for seconds in range(1900, 1906, 2):
        desk.at(seconds=seconds)
    assert desk.steps()[-1] == "sell1"


def test_every_limit_blocks_the_order(desk, owner):
    desk.db.add(WatchlistItem(day=DAY, symbol="BBB", position=1))
    desk.db.add(WatchlistItem(day=DAY, symbol="CCC", position=2))
    desk.db.add(WatchlistItem(day=DAY, symbol="DDD", position=3))
    rules = Rules(max_position_pct="60", max_daily_loss_pct="0.7")
    owner.put("/api/rules", json=rules.model_dump(mode="json"))
    desk.db.commit()
    desk.db.expire_all()
    desk.broker.prices |= {
        # 60% of the account risks 623 of the 700 allowed, so AAA is the only one that fits.
        "BBB": OpeningTrades(D("50"), D("50")),
        "CCC": OpeningTrades(D("0.40"), D("0.40")),
        "DDD": OpeningTrades(D("50"), D("50")),
    }
    desk.broker.held = {"DDD"}
    desk.at(seconds=2)
    assert desk.trade().status == "pending"
    assert desk.trade("BBB").detail == "Not enough cash left today"
    assert desk.trade("CCC").detail == "Price is too low for the maximum loss"
    assert desk.trade("DDD").detail.startswith("The account already holds")
    assert desk.steps() == ["buy"]


def test_loss_limit_counts_orders_from_earlier_passes(desk, owner):
    owner.put("/api/rules", json=Rules(max_daily_loss_pct="0.15").model_dump(mode="json"))
    desk.db.expire_all()
    desk.db.add(WatchlistItem(day=DAY, symbol="BBB", position=1))
    desk.db.commit()
    desk.at(seconds=2)
    desk.broker.prices["BBB"] = OpeningTrades(D("50"), D("50"))
    desk.at(seconds=4)
    assert desk.trade("BBB").detail == "Would pass the daily loss limit"


def test_blocked_account_places_nothing(desk):
    desk.broker.blocked = True
    with pytest.raises(BrokerError, match="blocked"):
        desk.at(seconds=2)
    assert desk.broker.book == {}


def test_everything_is_written_in_the_journal(desk):
    desk.buy()
    texts = [e.text for e in desk.db.scalars(select(PaperEvent).order_by(PaperEvent.id))]
    assert texts[0].startswith("Opened at $50.00. Buying 199 shares")
    assert texts[1] == "Bought 199 shares at $50.0600"


def test_paper_page_needs_keys_and_a_sign_in(client, owner):
    assert owner.post("/api/paper/start").status_code == 422
    status = owner.get("/api/paper").json()
    assert (status["enabled"], status["running"]) == (False, False)
    client.cookies.clear()
    assert client.get("/api/paper/rankings").status_code == 401
    for path in ("start", "stop", "sell-all"):
        assert client.post(f"/api/paper/{path}").status_code == 401


def alpaca(handler):
    return AlpacaPaper(httpx.Client(transport=httpx.MockTransport(handler)))


def test_orders_only_go_to_the_paper_address():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={})

    broker = alpaca(handler)
    broker.buy("a", "AAA", 1, D("50.05"), D("50.07"))
    broker.sell_at("b", "AAA", 1, D("50.57"), D("49.56"))
    broker.sell_now("c", "AAA", 1)
    assert {r.url.host for r in seen} == {"paper-api.alpaca.markets"}
    assert b'"order_class":"oco"' in seen[1].content


def test_broker_answers_are_understood():
    refused = alpaca(lambda r: httpx.Response(422, json={"message": "bad price"}))
    with pytest.raises(OrderRefused, match="bad price"):
        refused.sell_now("a", "AAA", 1)
    repeated = alpaca(
        lambda r: httpx.Response(422, json={"message": "client_order_id must be unique"})
    )
    repeated.sell_now("a", "AAA", 1)
    limited = alpaca(lambda r: httpx.Response(429))
    with pytest.raises(BrokerError) as error:
        limited.sell_now("a", "AAA", 1)
    assert not isinstance(error.value, OrderRefused)


def test_order_and_price_replies_are_read():
    leg = {
        "id": "2", "client_order_id": "x", "status": "held", "type": "stop", "filled_qty": "0",
        "filled_avg_price": None, "filled_at": None, "legs": None,
    }  # fmt: skip
    parent = leg | {
        "id": "1", "client_order_id": "a", "status": "filled", "type": "limit",
        "filled_qty": "5", "filled_avg_price": "50.571", "filled_at": "2026-03-02T14:31:00.5Z",
        "legs": [leg],
    }  # fmt: skip

    def handler(request):
        if request.url.path == "/v2/orders":
            return httpx.Response(200, json=[parent])
        page = request.url.params.get("page_token")
        price = 50.3 if page else 50.1
        trades = {"AAA": [{"p": price}, {"p": price + 0.1}]}
        return httpx.Response(
            200, json={"trades": trades, "next_page_token": None if page else "n"}
        )

    broker = alpaca(handler)
    order = broker.orders(OPEN)["a"]
    assert (order.filled, order.average_price, order.working) == (5, D("50.571"), True)
    assert order.filled_at == datetime.fromisoformat("2026-03-02T14:31:00.5+00:00")
    found = broker.opening_trades(["AAA"], OPEN, OPEN)["AAA"]
    assert (found.first, found.latest) == (D("50.1"), D("50.4"))
