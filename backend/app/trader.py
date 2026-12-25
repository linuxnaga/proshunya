"""Runs the OTOCO rules on the paper account. Start with `python -m app.trader`.

Each pass compares the saved trades with the broker's orders and takes the next step. Every
order has a fixed id made from the day, symbol and step, so a restart or a lost answer cannot
place the same order twice.
"""

import logging
import threading
import time
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal

import httpx
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from .broker import AlpacaPaper, Broker, BrokerError, OpeningTrades, Order, OrderRefused
from .config import settings
from .db import SessionLocal, engine
from .market_time import NEW_YORK, market_open
from .models import Owner, PaperDay, PaperEvent, PaperState, PaperTrade, WatchlistItem
from .prices import SAMPLE_SYMBOLS
from .ranking import ask_claude, gather_facts, rank, symbols_to_rank
from .risk import plan_order, to_tick
from .rules import Rules

SECONDS_BETWEEN_PASSES = 2
TRIGGER_WINDOW = timedelta(minutes=1)
LARGEST_CLOCK_ERROR = timedelta(seconds=5)
LOCK_ID = 5102520
log = logging.getLogger("trader")


def note(db: Session, now: datetime, symbol: str | None, message: str) -> None:
    db.add(PaperEvent(at=now, symbol=symbol, text=message))
    log.info("%s %s", symbol or "-", message)


def order_id(trade: PaperTrade, step: str) -> str:
    return f"proshunya-{trade.day:%Y%m%d}-{trade.symbol}-{step}"


def run_pass(db: Session, broker: Broker, now: datetime) -> None:
    """One look at everything. Raises BrokerError at the end if something went wrong."""
    today = now.astimezone(NEW_YORK).date()
    opened = market_open(today)
    problems: list[str] = []
    state = db.get_one(PaperState, 1)
    db.refresh(state)
    if state.enabled and opened <= now < opened + TRIGGER_WINDOW:
        try:
            open_trades(db, broker, now, today)
        except BrokerError as e:
            # Trouble with new orders must not keep the open ones from being followed.
            problems.append(str(e))
            db.rollback()

    active = db.scalars(
        select(PaperTrade)
        .where(PaperTrade.status.in_(["pending", "holding"]))
        .order_by(PaperTrade.day, PaperTrade.symbol)
        .execution_options(populate_existing=True)
    ).all()
    orders = broker.orders(market_open(active[0].day)) if active else {}
    for trade in active:
        symbol = trade.symbol
        try:
            if trade.status == "pending":
                follow_entry(db, broker, now, trade, orders, state.enabled)
            if trade.status == "holding":
                follow_exit(db, broker, now, trade, orders)
        except BrokerError as e:
            # One symbol's trouble must not keep the others from being closed.
            problems.append(f"{symbol}: {e}")
        except Exception:
            problems.append(f"{symbol}: unexpected error. See the trader's log")
            log.exception("%s failed", symbol)
            db.rollback()
        db.commit()
    if problems:
        raise BrokerError("; ".join(problems))


def open_trades(db: Session, broker: Broker, now: datetime, today: date) -> None:
    """Checks and places the buy orders. A symbol is handled once its first trade is seen."""
    listed = db.scalars(
        select(WatchlistItem.symbol)
        .where(WatchlistItem.day == today)
        .order_by(WatchlistItem.position)
    ).all()
    done = {t.symbol: t for t in db.scalars(select(PaperTrade).where(PaperTrade.day == today))}
    waiting = [s for s in listed if s not in done and s not in SAMPLE_SYMBOLS]
    if not waiting:
        return

    start = db.get(PaperDay, today)
    if start is None:
        clock = broker.market_clock()
        if abs(clock.now - now) > LARGEST_CLOCK_ERROR:
            raise BrokerError("This computer's clock is wrong, so no orders were placed")
        if not clock.is_open:
            return
        account = broker.account()
        if account.blocked:
            raise BrokerError("Alpaca has blocked trading on this account")
        rules = Rules.model_validate(db.get_one(Owner, 1).rules)
        start = PaperDay(
            day=today,
            equity=account.equity,
            cash=min(account.cash, account.equity),
            rules=rules.model_dump(mode="json"),
        )
        db.add(start)
        db.commit()
    rules = Rules.model_validate(start.rules)

    reserved = [t for t in done.values() if t.status != "rejected"]
    cash_left = start.cash - sum(t.planned_shares * t.limit_price for t in reserved)
    risk_left = start.equity * rules.max_daily_loss_pct / 100 - sum(
        t.planned_shares * (rules.max_loss + rules.slippage) for t in reserved
    )
    trades = first_trades(db, broker, now, today, waiting)
    if not trades:
        return
    held = broker.held_symbols()
    for symbol in waiting:
        seen = trades.get(symbol)
        if seen is None:
            continue
        plan = (
            "The account already holds or is ordering this symbol"
            if symbol in held
            else plan_order(seen.first, start.equity, cash_left, risk_left, rules)
        )
        if isinstance(plan, str):
            db.add(PaperTrade(day=today, symbol=symbol, status="rejected", detail=plan))
            note(db, now, symbol, f"Rejected: {plan}")
            db.commit()
            continue
        cash_left -= plan.cash
        risk_left -= plan.risk
        trade = PaperTrade(
            day=today,
            symbol=symbol,
            status="pending",
            planned_shares=plan.shares,
            trigger_price=plan.trigger,
            limit_price=plan.entry,
            already_triggered=seen.latest >= plan.trigger,
        )
        db.add(trade)
        note(
            db,
            now,
            symbol,
            f"Opened at ${seen.first}. Buying {plan.shares} shares from ${plan.trigger}, "
            f"paying at most ${plan.entry}",
        )
        # Saved before sending, so an order can never exist without a record of it.
        db.commit()
        send_buy(db, broker, now, trade)


def first_trades(
    db: Session, broker: Broker, now: datetime, today: date, symbols: list[str]
) -> dict[str, OpeningTrades]:
    """Alpaca refuses the whole request over one unknown symbol, so each is then tried alone."""
    opened = market_open(today)
    try:
        return broker.opening_trades(symbols, opened, now)
    except OrderRefused:
        found = {}
        for symbol in symbols:
            try:
                found |= broker.opening_trades([symbol], opened, now)
            except OrderRefused as e:
                db.add(PaperTrade(day=today, symbol=symbol, status="rejected", detail=str(e)))
                note(db, now, symbol, f"Rejected: {e}")
                db.commit()
        return found


def send_buy(db: Session, broker: Broker, now: datetime, trade: PaperTrade) -> None:
    trigger = None if trade.already_triggered else trade.trigger_price
    try:
        broker.buy(
            order_id(trade, "buy"), trade.symbol, trade.planned_shares, trigger, trade.limit_price
        )
    except OrderRefused as e:
        finish(db, now, trade, "rejected", str(e))
        db.commit()
    except BrokerError as e:
        # It may have arrived. The next pass looks for it.
        log.warning("%s buy order: %s", trade.symbol, e)


def finish(db: Session, now: datetime, trade: PaperTrade, status: str, detail: str) -> None:
    trade.status = status
    trade.detail = detail
    note(db, now, trade.symbol, detail)


def follow_entry(
    db: Session,
    broker: Broker,
    now: datetime,
    trade: PaperTrade,
    orders: dict[str, Order],
    enabled: bool,
) -> None:
    deadline = market_open(trade.day) + TRIGGER_WINDOW
    order = orders.get(order_id(trade, "buy"))
    if order is None:
        if enabled and now < deadline:
            send_buy(db, broker, now, trade)
        elif now > deadline + timedelta(minutes=1):
            finish(db, now, trade, "not_triggered", "The buy order never reached the broker")
        return
    if order.working:
        # A part-filled buy is cut short, because its shares have no stop order yet.
        if now >= deadline or not enabled or order.filled:
            broker.cancel(order)
        return
    if order.filled == 0:
        if order.status == "rejected":
            finish(db, now, trade, "rejected", "The broker rejected the buy order")
        elif now >= deadline:
            finish(db, now, trade, "not_triggered", "Cancelled after the first minute")
        else:
            finish(db, now, trade, "not_triggered", "Cancelled when trading was stopped")
        return
    trade.status = "holding"
    trade.shares = order.filled
    trade.entry_price = order.average_price
    trade.entered_at = order.filled_at or now
    note(db, now, trade.symbol, f"Bought {trade.shares} shares at ${order.average_price:.4f}")


def follow_exit(
    db: Session, broker: Broker, now: datetime, trade: PaperTrade, orders: dict[str, Order]
) -> None:
    rules = Rules.model_validate(db.get_one(PaperDay, trade.day).rules)
    exits = {
        step: order
        for step in ("target", "breakeven", *(f"sell{n + 1}" for n in range(trade.sell_attempts)))
        if (order := orders.get(order_id(trade, step)))
    }
    if record_sale(db, now, trade, exits):
        return

    held_for = now - trade.entered_at
    if (
        trade.sell_now
        or trade.sell_attempts
        or held_for >= timedelta(minutes=rules.max_hold_minutes)
    ):
        wanted = "sell"
    elif held_for >= timedelta(minutes=rules.breakeven_after_minutes):
        wanted = "breakeven"
    else:
        wanted = "target"

    working = [(step, order) for step, order in exits.items() if order.working]
    if working:
        # Shares can only be offered once, so the old order must be gone before the next.
        for step, order in working:
            if not step.startswith(wanted):
                broker.cancel(order)
        return

    remaining = trade.shares - sum(sold for _, _, sold, _ in sales(exits))
    if wanted != "sell" and wanted not in exits:
        price = trade.entry_price + (rules.take_profit if wanted == "target" else 0)
        stop = to_tick(trade.entry_price - rules.max_loss, ROUND_DOWN)
        try:
            broker.sell_at(
                order_id(trade, wanted), trade.symbol, remaining, to_tick(price, ROUND_UP), stop
            )
            return
        except OrderRefused as e:
            note(db, now, trade.symbol, f"{e}. Selling at the market price instead")
    elif wanted != "sell":
        note(db, now, trade.symbol, "The sell order ended early. Selling at the market price")

    # A new id is used only when the last one is known to have ended. If its answer was lost,
    # sending the same id again cannot sell the shares twice.
    if trade.sell_attempts == 0 or f"sell{trade.sell_attempts}" in exits:
        trade.sell_attempts += 1
        db.commit()
    broker.sell_now(order_id(trade, f"sell{trade.sell_attempts}"), trade.symbol, remaining)


def sales(exits: dict[str, Order]) -> list[tuple[str, datetime | None, int, Decimal]]:
    """Every fill so far as (reason, time, shares, price)."""
    found = []
    for step, order in exits.items():
        reason = {"target": "Take profit", "breakeven": "Break-even"}.get(step, "Sold at market")
        for part in (order, *order.legs):
            if part.filled:
                stopped = "stop" in part.kind
                found.append(
                    (
                        "Maximum loss" if stopped else reason,
                        part.filled_at,
                        part.filled,
                        part.average_price,
                    )
                )
    return found


def record_sale(db: Session, now: datetime, trade: PaperTrade, exits: dict[str, Order]) -> bool:
    """Closes the trade once every share is sold."""
    fills = sales(exits)
    sold = sum(shares for _, _, shares, _ in fills)
    if sold < trade.shares:
        return False
    proceeds = sum((shares * price for _, _, shares, price in fills), Decimal(0))
    reason, at, _, _ = max(fills, key=lambda f: f[1] or now)
    if reason == "Sold at market":
        reason = "Sold by you" if trade.sell_now else "Longest hold or failed sell order"
    if sold > trade.shares:
        extra = sold - trade.shares
        note(db, now, trade.symbol, f"Sold {extra} shares too many. Check the Alpaca account")
    trade.exit_price = proceeds / sold
    trade.exited_at = at or now
    trade.profit = (trade.exit_price - trade.entry_price) * trade.shares
    trade.status = "closed"
    trade.detail = reason
    note(db, now, trade.symbol, f"{reason}: sold {sold} shares, result ${trade.profit:.2f}")
    return True


def report(db: Session, now: datetime, problem: str | None) -> None:
    db.execute(update(PaperState).values(seen_at=now, problem=problem))
    db.commit()


def ensure_state(db: Session) -> PaperState:
    state = db.get(PaperState, 1)
    if state is None:
        state = PaperState(id=1, enabled=False)
        db.add(state)
        db.commit()
    return state


def rank_in_background(symbols: list[str]) -> threading.Thread:
    """Claude can take a minute to answer, and open trades must not wait for that."""

    def work() -> None:
        with SessionLocal() as db, httpx.Client(timeout=15) as client:
            alpaca = AlpacaPaper(client)
            rank(
                db,
                symbols,
                lambda: datetime.now(UTC),
                lambda names, now: gather_facts(alpaca, names, now),
                ask_claude,
            )

    thread = threading.Thread(target=work, name="ranking", daemon=True)
    thread.start()
    return thread


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with engine.connect() as guard, httpx.Client(timeout=10) as client:
        guard.execution_options(isolation_level="AUTOCOMMIT")
        if not guard.scalar(text("select pg_try_advisory_lock(:id)"), {"id": LOCK_ID}):
            raise SystemExit("Another trader is already running")
        broker = AlpacaPaper(client)
        ranking: threading.Thread | None = None
        while True:
            # Losing this connection also loses the lock, so the process must end then.
            guard.execute(text("select 1"))
            now = datetime.now(UTC)
            with SessionLocal() as db:
                ensure_state(db)
                problem = None
                if settings.alpaca_ready:
                    try:
                        run_pass(db, broker, now)
                    except BrokerError as e:
                        problem = str(e)
                        log.warning("%s", e)
                    except Exception:
                        problem = "Unexpected error. See the trader's log."
                        log.exception("Pass failed")
                    db.rollback()
                report(db, now, problem)
                idle = ranking is None or not ranking.is_alive()
                if settings.alpaca_ready and settings.claude_ready and idle:
                    if symbols := symbols_to_rank(db, now):
                        ranking = rank_in_background(symbols)
            time.sleep(SECONDS_BETWEEN_PASSES)


if __name__ == "__main__":
    main()
