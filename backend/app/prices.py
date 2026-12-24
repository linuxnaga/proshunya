"""Loading, checking and storing one-minute prices."""

import csv
import io
import random
from collections.abc import Iterable, Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .backtest import Bar
from .config import settings
from .market_time import NEW_YORK, market_open
from .models import MinuteBar

ALPACA_BARS_URL = "https://data.alpaca.markets/v2/stocks/bars"
MAX_PRICE = Decimal("1000000")
STALE_AFTER = 5
SAMPLE_SYMBOLS = ["ZZDEMOA", "ZZDEMOB", "ZZDEMOC"]


class PriceError(ValueError):
    """A problem the user can act on."""


def clean_symbol(raw: str) -> str:
    symbol = raw.strip().upper()
    if not symbol or len(symbol) > 12 or not symbol.replace(".", "").isascii():
        raise PriceError(f"'{raw[:20]}' is not a valid symbol")
    if not symbol.replace(".", "").isalnum() or not symbol[0].isalpha():
        raise PriceError(f"'{raw[:20]}' is not a valid symbol")
    return symbol


def make_row(symbol: str, ts: datetime, prices: Sequence, volume, source: str) -> dict:
    try:
        o, h, low, c = (Decimal(str(p)) for p in prices)
        vol = int(Decimal(str(volume)))
    except (InvalidOperation, ValueError, OverflowError) as e:
        raise PriceError(f"{symbol} at {ts}: a price or volume is not a number") from e
    if not all(p.is_finite() and 0 < p < MAX_PRICE for p in (o, h, low, c)):
        raise PriceError(f"{symbol} at {ts}: a price is out of range")
    if h < max(o, c, low) or low > min(o, c) or not 0 <= vol < 2**31:
        raise PriceError(f"{symbol} at {ts}: high, low or volume does not make sense")
    if ts.second or ts.microsecond:
        raise PriceError(f"{symbol} at {ts}: time must be a whole minute")
    return {
        "symbol": symbol, "ts": ts.astimezone(UTC), "open": o, "high": h, "low": low,
        "close": c, "volume": vol, "source": source,
    }  # fmt: skip


def parse_csv(text: str) -> list[dict]:
    """Columns: symbol,time,open,high,low,close,volume. A time without an offset is New York."""
    reader = csv.DictReader(io.StringIO(text.strip()))
    needed = ["symbol", "time", "open", "high", "low", "close", "volume"]
    if not reader.fieldnames or not set(needed) <= set(reader.fieldnames):
        raise PriceError("The file needs these columns: " + ", ".join(needed))
    rows = {}
    for number, line in enumerate(reader, start=2):
        if any(line[k] is None for k in needed):
            raise PriceError(f"Line {number} is missing a value")
        try:
            ts = datetime.fromisoformat(line["time"].strip())
        except ValueError as e:
            raise PriceError(f"Line {number}: the time is not valid") from e
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=NEW_YORK)
        row = make_row(
            clean_symbol(line["symbol"]),
            ts,
            [line[k] for k in ("open", "high", "low", "close")],
            line["volume"],
            "csv",
        )
        rows[row["symbol"], row["ts"]] = row
    if not rows:
        raise PriceError("The file has no prices")
    return list(rows.values())


def fetch_alpaca(
    client: httpx.Client, day: date, symbols: Iterable[str], minutes: int
) -> Iterator[dict]:
    """Downloads the minutes after the open for one day."""
    start = market_open(day)
    params = {
        "symbols": ",".join(symbols),
        "timeframe": "1Min",
        "start": start.isoformat(),
        "end": (start + timedelta(minutes=minutes)).isoformat(),
        "feed": settings.alpaca_feed,
        "limit": 10000,
        # Raw prices, because the 51-cent target applies to the price on that day.
        "adjustment": "raw",
    }
    headers = {
        "APCA-API-KEY-ID": settings.alpaca_key_id,
        "APCA-API-SECRET-KEY": settings.alpaca_secret_key.get_secret_value(),
    }
    while True:
        try:
            response = client.get(ALPACA_BARS_URL, params=params, headers=headers)
        except httpx.HTTPError as e:
            raise PriceError("Could not reach Alpaca. Try again in a minute.") from e
        if response.status_code in (401, 403):
            raise PriceError("Alpaca refused the request. Check the keys and the price feed.")
        if response.status_code == 429:
            raise PriceError("Alpaca's request limit was reached. Try again in a minute.")
        if response.status_code != 200:
            raise PriceError(f"Alpaca answered with an error ({response.status_code}).")
        body = response.json()
        for symbol, bars in (body.get("bars") or {}).items():
            for b in bars:
                yield make_row(
                    symbol,
                    datetime.fromisoformat(b["t"]),
                    [b["o"], b["h"], b["l"], b["c"]],
                    b["v"],
                    "alpaca",
                )
        token = body.get("next_page_token")
        if not token:
            return
        params["page_token"] = token


def sample_rows(days: Sequence[date]) -> list[dict]:
    """Made-up prices for trying the app without an account. They prove nothing."""
    rows = []
    for day in days:
        for symbol in SAMPLE_SYMBOLS:
            rng = random.Random(f"{day}-{symbol}")
            price = Decimal(rng.randint(2000, 9000)) / 100
            for minute in range(90):
                close = max(price + Decimal(rng.randint(-20, 20)) / 100, Decimal(1))
                high = max(price, close) + Decimal(rng.randint(0, 10)) / 100
                low = min(price, close) - Decimal(rng.randint(0, 10)) / 100
                ts = market_open(day) + timedelta(minutes=minute)
                volume = rng.randint(1000, 50000)
                rows.append(make_row(symbol, ts, [price, high, low, close], volume, "sample"))
                price = close
    return rows


def store(db: Session, rows: Sequence[dict]) -> int:
    for i in range(0, len(rows), 2000):
        statement = insert(MinuteBar).values(rows[i : i + 2000])
        fields = ("open", "high", "low", "close", "volume", "source")
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["symbol", "ts"],
                set_={f: statement.excluded[f] for f in fields},
            )
        )
    return len(rows)


def load_day(db: Session, day: date, symbols: Sequence[str], minutes: int):
    """Returns the bars per symbol and the sources they came from."""
    start = market_open(day)
    query = (
        select(MinuteBar)
        .where(
            MinuteBar.symbol.in_(symbols),
            MinuteBar.ts >= start,
            MinuteBar.ts <= start + timedelta(minutes=minutes),
        )
        .order_by(MinuteBar.symbol, MinuteBar.ts)
    )
    bars: dict[str, list[Bar]] = {}
    sources = set()
    for row in db.scalars(query):
        bars.setdefault(row.symbol, []).append(
            Bar(row.ts.astimezone(UTC), row.open, row.high, row.low, row.close)
        )
        sources.add(row.source)
    return bars, sources


def find_problems(day: date, bars: Sequence[Bar], minutes: int) -> list[str]:
    """Checks one symbol's bars from the open up to and including `minutes` later."""
    if not bars:
        return ["No prices"]
    problems = []
    if bars[0].ts != market_open(day):
        problems.append("No price for the opening minute")
    missing = minutes + 1 - len(bars)
    if missing > 0:
        problems.append(f"{missing} of {minutes + 1} minutes missing")
    repeats = longest = 1
    for before, after in zip(bars, bars[1:], strict=False):
        same = (before.open, before.high, before.low, before.close) == (
            after.open, after.high, after.low, after.close,
        )  # fmt: skip
        repeats = repeats + 1 if same else 1
        longest = max(longest, repeats)
    if longest >= STALE_AFTER:
        problems.append(f"Price frozen for {longest} minutes")
    return problems
