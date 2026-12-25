"""Alpaca's paper-trading account.

The address is fixed in the code on purpose. There is no setting that points this app at a
real-money account.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

import httpx

from .config import settings

PAPER_URL = "https://paper-api.alpaca.markets/v2"
DATA_URL = "https://data.alpaca.markets/v2"
FINISHED = {"filled", "canceled", "expired", "rejected", "replaced", "done_for_day"}


class BrokerError(Exception):
    """The request failed, and it is safe to try again."""


class OrderRefused(BrokerError):
    """The broker understood the request and said no."""


@dataclass(slots=True)
class Order:
    id: str
    client_id: str
    status: str
    kind: str
    filled: int = 0
    average_price: Decimal | None = None
    filled_at: datetime | None = None
    legs: list["Order"] = field(default_factory=list)

    @property
    def working(self) -> bool:
        return self.status not in FINISHED or any(leg.working for leg in self.legs)


@dataclass(frozen=True, slots=True)
class Account:
    equity: Decimal
    cash: Decimal
    blocked: bool


@dataclass(frozen=True, slots=True)
class MarketClock:
    now: datetime
    is_open: bool
    next_open: datetime | None = None


@dataclass(frozen=True, slots=True)
class OpeningTrades:
    first: Decimal
    latest: Decimal


class Broker(Protocol):
    def account(self) -> Account: ...
    def market_clock(self) -> MarketClock: ...
    def held_symbols(self) -> set[str]: ...
    def opening_trades(
        self, symbols: list[str], start: datetime, end: datetime
    ) -> dict[str, OpeningTrades]: ...
    def orders(self, since: datetime) -> dict[str, Order]: ...
    def cancel(self, order: Order) -> None: ...
    def buy(
        self, client_id: str, symbol: str, shares: int, trigger: Decimal | None, limit: Decimal
    ) -> None: ...
    def sell_at(
        self, client_id: str, symbol: str, shares: int, limit: Decimal, stop: Decimal
    ) -> None: ...
    def sell_now(self, client_id: str, symbol: str, shares: int) -> None: ...


def read_order(data: dict) -> Order:
    return Order(
        id=data["id"],
        client_id=data["client_order_id"],
        status=data["status"],
        kind=data["type"],
        filled=int(Decimal(data["filled_qty"] or 0)),
        average_price=Decimal(data["filled_avg_price"]) if data["filled_avg_price"] else None,
        filled_at=datetime.fromisoformat(data["filled_at"]) if data["filled_at"] else None,
        legs=[read_order(leg) for leg in data.get("legs") or []],
    )


class AlpacaPaper:
    def __init__(self, client: httpx.Client):
        self.client = client

    def request(self, method: str, url: str, **options) -> httpx.Response:
        headers = {
            "APCA-API-KEY-ID": settings.alpaca_key_id,
            "APCA-API-SECRET-KEY": settings.alpaca_secret_key.get_secret_value(),
        }
        try:
            response = self.client.request(method, url, headers=headers, **options)
        except httpx.HTTPError as e:
            raise BrokerError("Could not reach Alpaca") from e
        if response.status_code == 401:
            raise BrokerError("Alpaca refused the keys. Use keys from a paper account.")
        if response.status_code == 429:
            raise BrokerError("Alpaca's request limit was reached")
        if response.status_code in (400, 403, 404, 422):
            try:
                reason = str(response.json()["message"])[:200]
            except (ValueError, KeyError, TypeError):
                reason = f"error {response.status_code}"
            raise OrderRefused(f"Alpaca refused the request: {reason}")
        if not response.is_success:
            raise BrokerError(f"Alpaca answered with an error ({response.status_code})")
        return response

    def account(self) -> Account:
        data = self.request("GET", f"{PAPER_URL}/account").json()
        blocked = data["status"] != "ACTIVE" or data["trading_blocked"] or data["account_blocked"]
        return Account(Decimal(data["equity"]), Decimal(data["cash"]), blocked)

    def market_clock(self) -> MarketClock:
        data = self.request("GET", f"{PAPER_URL}/clock").json()
        return MarketClock(
            datetime.fromisoformat(data["timestamp"]),
            data["is_open"],
            datetime.fromisoformat(data["next_open"]),
        )

    def held_symbols(self) -> set[str]:
        """Symbols with a position or an open order."""
        positions = self.request("GET", f"{PAPER_URL}/positions").json()
        orders = self.request(
            "GET", f"{PAPER_URL}/orders", params={"status": "open", "limit": 500}
        ).json()
        return {item["symbol"] for item in [*positions, *orders]}

    def opening_trades(
        self, symbols: list[str], start: datetime, end: datetime
    ) -> dict[str, OpeningTrades]:
        params = {
            "symbols": ",".join(symbols),
            "start": start.isoformat(),
            "end": end.isoformat(),
            "feed": settings.alpaca_feed,
            "limit": 10000,
        }
        found: dict[str, OpeningTrades] = {}
        while True:
            data = self.request("GET", f"{DATA_URL}/stocks/trades", params=params).json()
            for symbol, trades in (data.get("trades") or {}).items():
                if trades:
                    # Floats from JSON are turned to text first, so 50.1 stays 50.1.
                    first, latest = (Decimal(str(trades[i]["p"])) for i in (0, -1))
                    earlier = found.get(symbol)
                    found[symbol] = OpeningTrades(earlier.first if earlier else first, latest)
            if not data.get("next_page_token"):
                return found
            params["page_token"] = data["next_page_token"]

    def orders(self, since: datetime) -> dict[str, Order]:
        """All orders since a time, by the id this app gave them."""
        params = {"status": "all", "after": since.isoformat(), "nested": "true", "limit": 500}
        data = self.request("GET", f"{PAPER_URL}/orders", params=params).json()
        return {order["client_order_id"]: read_order(order) for order in data}

    def cancel(self, order: Order) -> None:
        try:
            self.request("DELETE", f"{PAPER_URL}/orders/{order.id}")
        except OrderRefused:
            # It finished in the meantime. The next look at the orders shows how.
            pass

    def submit(self, client_id: str, symbol: str, shares: int, **order) -> None:
        body = {
            "client_order_id": client_id,
            "symbol": symbol,
            "qty": str(shares),
            "time_in_force": "day",
        }
        try:
            self.request("POST", f"{PAPER_URL}/orders", json=body | order)
        except OrderRefused as e:
            # An earlier attempt arrived although its answer was lost.
            if "client_order_id" not in str(e):
                raise

    def buy(
        self, client_id: str, symbol: str, shares: int, trigger: Decimal | None, limit: Decimal
    ) -> None:
        order = {"side": "buy", "type": "limit", "limit_price": str(limit)}
        if trigger is not None:
            order |= {"type": "stop_limit", "stop_price": str(trigger)}
        self.submit(client_id, symbol, shares, **order)

    def sell_at(
        self, client_id: str, symbol: str, shares: int, limit: Decimal, stop: Decimal
    ) -> None:
        """Sells at the limit or at the stop, whichever comes first."""
        self.submit(
            client_id,
            symbol,
            shares,
            side="sell",
            type="limit",
            order_class="oco",
            take_profit={"limit_price": str(limit)},
            stop_loss={"stop_price": str(stop)},
        )

    def sell_now(self, client_id: str, symbol: str, shares: int) -> None:
        self.submit(client_id, symbol, shares, side="sell", type="market")
