"""A pretend Alpaca that speaks HTTP, moves prices, fills orders and breaks on request.

It keeps the rules that matter for safety: ids are used once, shares cannot be offered twice,
cancelling takes a moment, and an order can still fill during that moment.
"""

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal as D
from itertools import count

import httpx

ENDED = {"filled", "canceled", "rejected"}


@dataclass
class FakeOrder:
    id: str
    client_id: str
    symbol: str
    side: str
    kind: str
    shares: int
    limit: D | None = None
    stop: D | None = None
    status: str = "new"
    triggered: bool = False
    filled: int = 0
    paid: D = D(0)
    filled_at: datetime | None = None
    sent_at: datetime | None = None
    cancel_at: datetime | None = None
    leg: "FakeOrder | None" = None

    def as_json(self) -> dict:
        average = self.paid / self.filled if self.filled else None
        return {
            "id": self.id,
            "client_order_id": self.client_id,
            "status": self.status,
            "type": self.kind,
            "filled_qty": str(self.filled),
            "filled_avg_price": str(average) if average is not None else None,
            # Alpaca sends nanoseconds.
            "filled_at": f"{self.filled_at:%Y-%m-%dT%H:%M:%S.%f}123Z" if self.filled_at else None,
            "legs": [self.leg.as_json()] if self.leg else None,
        }


@dataclass
class FakeAlpaca:
    now: datetime
    opens: datetime
    symbols: list[str]
    seed: int = 0
    # The chance that a request fails. Half of the failures lose only the answer.
    fault_rate: float = 0.0
    part_fill_rate: float = 0.0
    holiday: bool = False
    clock_error: timedelta = timedelta(0)
    data_down: bool = False
    cash: D = D(100000)
    owned: dict[str, int] = field(default_factory=dict)
    orders: list[FakeOrder] = field(default_factory=list)
    trades: dict[str, list[D]] = field(default_factory=dict)
    requests: list[datetime] = field(default_factory=list)
    shorted: bool = False

    def __post_init__(self):
        self.random = random.Random(self.seed)
        self.ids = count(1)
        self.price = {s: D(self.random.randint(1500, 9000)) / 100 for s in self.symbols}

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.answer))

    def advance(self, seconds: int) -> None:
        """Moves every price once a second and fills what those prices reach."""
        for _ in range(seconds):
            self.now += timedelta(seconds=1)
            if self.now < self.opens or self.holiday:
                continue
            for symbol in self.symbols:
                step = self.random.choice([-4, -2, -1, 0, 0, 1, 2, 4])
                self.price[symbol] = max(self.price[symbol] + D(step) / 100, D(1))
                self.trades.setdefault(symbol, []).append(self.price[symbol])
            for order in self.orders:
                self.match(order)

    def match(self, order: FakeOrder) -> None:
        price = self.price[order.symbol]
        leg = order.leg
        if leg and leg.status not in ENDED and price <= leg.stop:
            # The stop takes over whatever the limit order has not sold yet.
            leg.shares = order.shares - order.filled
            order.status = "canceled"
            self.fill(leg, price, leg.shares)
            return
        if order.status in ENDED:
            return
        if order.kind == "stop_limit" and price >= order.stop:
            order.triggered = True
        ready = order.kind == "market" or (
            price >= order.limit
            if order.side == "sell"
            else price <= order.limit and (order.kind == "limit" or order.triggered)
        )
        if ready:
            left = order.shares - order.filled
            part = left > 1 and self.random.random() < self.part_fill_rate
            self.fill(order, price, self.random.randint(1, left - 1) if part else left)
        if order.cancel_at and self.now >= order.cancel_at and order.status not in ENDED:
            order.status = "canceled"
            if leg:
                leg.status = "canceled"

    def fill(self, order: FakeOrder, price: D, shares: int) -> None:
        sign = 1 if order.side == "buy" else -1
        order.filled += shares
        order.paid += shares * price
        order.filled_at = self.now
        self.cash -= sign * shares * price
        self.owned[order.symbol] = self.owned.get(order.symbol, 0) + sign * shares
        self.shorted |= self.owned[order.symbol] < 0
        if order.filled == order.shares:
            order.status = "filled"
            if order.leg:
                order.leg.status = "canceled"
        elif order.status != "pending_cancel":
            order.status = "partially_filled"

    def protected(self, symbol: str) -> int:
        return sum(
            o.shares - o.filled
            for o in self.orders
            if o.symbol == symbol and o.side == "sell" and o.status not in ENDED
        )

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(self.now)
        if self.random.random() < self.fault_rate:
            if self.random.random() < 0.5:
                self.route(request)
                raise httpx.ReadTimeout("answer lost", request=request)
            return httpx.Response(self.random.choice([429, 500, 503]), json={"message": "busy"})
        return self.route(request)

    def route(self, request: httpx.Request) -> httpx.Response:
        def ok(body):
            return httpx.Response(200, json=body)

        def refuse(status, reason):
            return httpx.Response(status, json={"message": reason})

        path, query = request.url.path, request.url.params
        if path == "/v2/stocks/trades":
            if self.data_down:
                return httpx.Response(500)
            wanted = query["symbols"].split(",")
            if unknown := [s for s in wanted if s not in self.symbols]:
                return refuse(400, f"invalid symbol: {unknown[0]}")
            found = {s: [{"p": float(p)} for p in self.trades.get(s, [])] for s in wanted}
            return ok({"trades": {s: t for s, t in found.items() if t}, "next_page_token": None})
        if path == "/v2/clock":
            is_open = not self.holiday and self.now >= self.opens
            return ok(
                {
                    "timestamp": (self.now + self.clock_error).isoformat(),
                    "is_open": is_open,
                    "next_open": (self.opens + timedelta(days=is_open)).isoformat(),
                }
            )
        if path == "/v2/account":
            value = self.cash + sum(n * self.price[s] for s, n in self.owned.items())
            return ok(
                {
                    "equity": str(value),
                    "cash": str(self.cash),
                    "status": "ACTIVE",
                    "trading_blocked": False,
                    "account_blocked": False,
                }
            )
        if path == "/v2/positions":
            return ok([{"symbol": s} for s, n in self.owned.items() if n])
        if path.startswith("/v2/orders/"):
            order = next(o for o in self.orders if o.id == path.rsplit("/", 1)[1])
            if order.status in ENDED:
                return refuse(422, "order is not cancelable")
            order.status = "pending_cancel"
            order.cancel_at = order.cancel_at or self.now + timedelta(
                seconds=self.random.randint(0, 3)
            )
            return httpx.Response(204)
        if path == "/v2/orders" and request.method == "GET":
            if query["status"] == "open":
                return ok([{"symbol": o.symbol} for o in self.orders if o.status not in ENDED])
            since = datetime.fromisoformat(query["after"])
            return ok([o.as_json() for o in reversed(self.orders) if o.sent_at > since])
        assert path == "/v2/orders"
        return self.place(json.loads(request.content), ok, refuse)

    def place(self, body, ok, refuse) -> httpx.Response:
        symbol, shares = body["symbol"], int(body["qty"])
        if any(o.client_id == body["client_order_id"] for o in self.orders):
            return refuse(422, "client_order_id must be unique")
        if body["side"] == "sell" and shares > self.owned.get(symbol, 0) - self.protected(symbol):
            return refuse(403, "insufficient qty available for order")
        prices = [
            body.get("limit_price"),
            body.get("stop_price"),
            body.get("take_profit", {}).get("limit_price"),
            body.get("stop_loss", {}).get("stop_price"),
        ]
        if any(p and D(p) >= 1 and D(p) != D(p).quantize(D("0.01")) for p in prices):
            return refuse(422, "sub-penny increment")
        order = FakeOrder(
            id=str(next(self.ids)),
            client_id=body["client_order_id"],
            symbol=symbol,
            side=body["side"],
            kind=body["type"],
            shares=shares,
            limit=D(prices[0] or prices[2]) if prices[0] or prices[2] else None,
            stop=D(prices[1]) if prices[1] else None,
            sent_at=self.now,
        )
        if prices[3]:
            order.leg = FakeOrder(
                id=str(next(self.ids)),
                client_id=f"leg-{order.id}",
                symbol=symbol,
                side="sell",
                kind="stop",
                shares=shares,
                stop=D(prices[3]),
                status="held",
            )
        self.orders.append(order)
        return ok(order.as_json())
