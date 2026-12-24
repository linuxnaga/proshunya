import csv
import io
from collections.abc import Iterator
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import prices
from .auth import current_owner
from .backtest import Outcome, run_backtest
from .config import settings
from .db import get_db
from .models import BacktestRun, Owner, WatchlistItem
from .prices import PriceError, clean_symbol
from .rules import Rules

MAX_SYMBOLS = 50
MAX_DAYS = 370

router = APIRouter(prefix="/api", dependencies=[Depends(current_owner)])


class SymbolList(BaseModel):
    symbols: list[str] = Field(max_length=MAX_SYMBOLS)


class CsvText(BaseModel):
    csv: str = Field(max_length=20_000_000)


class DateRange(BaseModel):
    start: date
    end: date


def http_client() -> Iterator[httpx.Client]:
    with httpx.Client(timeout=30) as client:
        yield client


def saved_rules(owner: Owner) -> Rules:
    return Rules.model_validate(owner.rules)


def lists_between(db: Session, start: date, end: date) -> dict[date, list[str]]:
    if end < start or (end - start).days > MAX_DAYS:
        raise HTTPException(422, "Choose a range of one year or less, with the start first")
    query = (
        select(WatchlistItem)
        .where(WatchlistItem.day.between(start, end))
        .order_by(WatchlistItem.day, WatchlistItem.position)
    )
    lists: dict[date, list[str]] = {}
    for item in db.scalars(query):
        lists.setdefault(item.day, []).append(item.symbol)
    if not lists:
        raise HTTPException(422, "There is no pre-market list in these dates")
    return lists


def replace_list(db: Session, day: date, symbols: list[str]) -> list[str]:
    if day.weekday() >= 5 and symbols:
        raise PriceError(f"{day} is a weekend day")
    unique = list(dict.fromkeys(clean_symbol(s) for s in symbols))
    if len(unique) > MAX_SYMBOLS:
        raise PriceError(f"{day} has more than {MAX_SYMBOLS} symbols")
    db.execute(delete(WatchlistItem).where(WatchlistItem.day == day))
    db.add_all(WatchlistItem(day=day, symbol=s, position=i) for i, s in enumerate(unique))
    return unique


@router.get("/rules")
def get_rules(owner: Owner = Depends(current_owner)) -> Rules:
    return saved_rules(owner)


@router.put("/rules")
def put_rules(
    rules: Rules, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)
) -> Rules:
    owner.rules = rules.model_dump(mode="json")
    db.commit()
    return rules


@router.get("/lists")
def get_lists(db: Session = Depends(get_db)) -> list[dict]:
    query = select(WatchlistItem).order_by(WatchlistItem.day.desc(), WatchlistItem.position)
    lists: dict[date, list[str]] = {}
    for item in db.scalars(query):
        lists.setdefault(item.day, []).append(item.symbol)
    return [{"day": day, "symbols": symbols} for day, symbols in lists.items()]


@router.put("/lists/{day}")
def put_list(day: date, body: SymbolList, db: Session = Depends(get_db)) -> dict:
    symbols = replace_list(db, day, body.symbols)
    db.commit()
    return {"day": day, "symbols": symbols}


@router.post("/lists/import")
def import_lists(body: CsvText, db: Session = Depends(get_db)) -> dict:
    """Columns: date,symbol. Each date in the file replaces that day's list."""
    reader = csv.DictReader(io.StringIO(body.csv.strip()))
    if not reader.fieldnames or not {"date", "symbol"} <= set(reader.fieldnames):
        raise PriceError("The file needs these columns: date, symbol")
    lists: dict[date, list[str]] = {}
    for number, line in enumerate(reader, start=2):
        try:
            day = date.fromisoformat((line["date"] or "").strip())
        except ValueError as e:
            raise PriceError(f"Line {number}: the date must look like 2026-12-24") from e
        lists.setdefault(day, []).append(line["symbol"] or "")
    for day, symbols in lists.items():
        replace_list(db, day, symbols)
    db.commit()
    return {"days": len(lists)}


@router.get("/prices")
def price_status(
    start: date,
    end: date,
    owner: Owner = Depends(current_owner),
    db: Session = Depends(get_db),
) -> dict:
    minutes = saved_rules(owner).max_hold_minutes
    rows = []
    for day, symbols in lists_between(db, start, end).items():
        bars, _ = prices.load_day(db, day, symbols, minutes)
        for symbol in symbols:
            problems = prices.find_problems(day, bars.get(symbol, []), minutes)
            rows.append({"day": day, "symbol": symbol, "problems": problems})
    return {"alpaca_ready": settings.alpaca_ready, "feed": settings.alpaca_feed, "rows": rows}


@router.post("/prices/import")
def import_prices(body: CsvText, db: Session = Depends(get_db)) -> dict:
    count = prices.store(db, prices.parse_csv(body.csv))
    db.commit()
    return {"bars": count}


@router.post("/prices/download")
def download_prices(
    body: DateRange,
    owner: Owner = Depends(current_owner),
    db: Session = Depends(get_db),
    client: httpx.Client = Depends(http_client),
) -> dict:
    if not settings.alpaca_ready:
        raise PriceError("Add your Alpaca paper keys to the .env file, then restart the app.")
    minutes = saved_rules(owner).max_hold_minutes
    count = 0
    for day, symbols in lists_between(db, body.start, body.end).items():
        real = [s for s in symbols if s not in prices.SAMPLE_SYMBOLS]
        if real:
            count += prices.store(db, list(prices.fetch_alpaca(client, day, real, minutes)))
            # Kept day by day, so an error part-way does not lose finished days.
            db.commit()
    return {"bars": count}


@router.post("/prices/sample")
def load_sample(db: Session = Depends(get_db)) -> dict:
    """Adds four weeks of made-up prices, on days that have no list of their own."""
    first = date(2026, 1, 5)
    weekdays = [d for i in range(28) if (d := first + timedelta(days=i)).weekday() < 5]
    taken = set(db.scalars(select(WatchlistItem.day).where(WatchlistItem.day.in_(weekdays))))
    ours = set(
        db.scalars(
            select(WatchlistItem.day).where(
                WatchlistItem.day.in_(weekdays),
                WatchlistItem.symbol.in_(prices.SAMPLE_SYMBOLS),
            )
        )
    )
    days = [d for d in weekdays if d not in taken or d in ours]
    prices.store(db, prices.sample_rows(days))
    for day in days:
        if day not in taken:
            replace_list(db, day, prices.SAMPLE_SYMBOLS)
    db.commit()
    return {"start": weekdays[0], "end": weekdays[-1], "days": len(days)}


def as_json(outcome: Outcome) -> dict:
    """Money stays exact by being stored as text."""
    return {
        key: value.isoformat()
        if isinstance(value, date)
        else str(value.quantize(Decimal("0.0001")))
        if isinstance(value, Decimal)
        else value
        for key, value in asdict(outcome).items()
    }


def describe(run: BacktestRun) -> dict:
    return {
        "id": run.id,
        "created_at": run.created_at,
        "start": run.start,
        "end": run.end,
        "summary": run.summary,
    }


@router.post("/backtests")
def create_backtest(
    body: DateRange, owner: Owner = Depends(current_owner), db: Session = Depends(get_db)
) -> dict:
    rules = saved_rules(owner)
    lists = lists_between(db, body.start, body.end)
    bars, sources = {}, set()
    for day, symbols in lists.items():
        bars[day], day_sources = prices.load_day(db, day, symbols, rules.max_hold_minutes)
        sources |= day_sources
    summary, outcomes = run_backtest(lists, bars, rules)
    run = BacktestRun(
        start=body.start,
        end=body.end,
        rules=rules.model_dump(mode="json"),
        summary=summary | {"sources": sorted(sources)},
        outcomes=[as_json(o) for o in outcomes],
    )
    db.add(run)
    db.commit()
    return describe(run)


@router.get("/backtests")
def list_backtests(db: Session = Depends(get_db)) -> list[dict]:
    query = select(BacktestRun).order_by(BacktestRun.id.desc()).limit(50)
    return [describe(run) for run in db.scalars(query)]


@router.get("/backtests/{run_id}")
def get_backtest(run_id: int, db: Session = Depends(get_db)) -> dict:
    run = db.get(BacktestRun, run_id)
    if run is None:
        raise HTTPException(404, "Backtest not found")
    return describe(run) | {"rules": run.rules, "outcomes": run.outcomes}
