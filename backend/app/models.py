from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

Price = Numeric(14, 4)


class Owner(Base):
    """The single person who uses this installation. The fixed id allows only one row."""

    __tablename__ = "owner"
    __table_args__ = (CheckConstraint("id = 1", name="only_one_owner"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False, default=1)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    rules: Mapped[dict] = mapped_column(JSONB, default=dict)


class LoginSession(Base):
    __tablename__ = "login_session"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("owner.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WatchlistItem(Base):
    """A symbol on the pre-market list of one trading day."""

    __tablename__ = "watchlist_item"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    position: Mapped[int]


class MinuteBar(Base):
    __tablename__ = "minute_bar"

    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    open: Mapped[Decimal] = mapped_column(Price)
    high: Mapped[Decimal] = mapped_column(Price)
    low: Mapped[Decimal] = mapped_column(Price)
    close: Mapped[Decimal] = mapped_column(Price)
    volume: Mapped[int]
    source: Mapped[str] = mapped_column(String(12))


class BacktestRun(Base):
    __tablename__ = "backtest_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    start: Mapped[date]
    end: Mapped[date]
    rules: Mapped[dict] = mapped_column(JSONB)
    summary: Mapped[dict] = mapped_column(JSONB)
    outcomes: Mapped[list] = mapped_column(JSONB)


class PaperState(Base):
    """One row: whether paper trading is on, and signs of life from the trader process."""

    __tablename__ = "paper_state"
    __table_args__ = (CheckConstraint("id = 1", name="only_one_state"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False, default=1)
    enabled: Mapped[bool] = mapped_column(default=False)
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    problem: Mapped[str | None] = mapped_column(Text)


class PaperDay(Base):
    """The account and rules as they were at the start of a trading day."""

    __tablename__ = "paper_day"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    equity: Mapped[Decimal] = mapped_column(Price)
    cash: Mapped[Decimal] = mapped_column(Price)
    rules: Mapped[dict] = mapped_column(JSONB)


class PaperTrade(Base):
    __tablename__ = "paper_trade"

    day: Mapped[date] = mapped_column(ForeignKey("paper_day.day"), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(12), primary_key=True)
    # pending, holding, closed, not_triggered, rejected
    status: Mapped[str] = mapped_column(String(16), index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    planned_shares: Mapped[int] = mapped_column(default=0)
    trigger_price: Mapped[Decimal | None] = mapped_column(Price)
    limit_price: Mapped[Decimal | None] = mapped_column(Price)
    # The price had already passed the trigger when the order was made.
    already_triggered: Mapped[bool] = mapped_column(default=False)
    shares: Mapped[int] = mapped_column(default=0)
    entry_price: Mapped[Decimal | None] = mapped_column(Price)
    entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_price: Mapped[Decimal | None] = mapped_column(Price)
    exited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    profit: Mapped[Decimal | None] = mapped_column(Price)
    sell_now: Mapped[bool] = mapped_column(default=False)
    sell_attempts: Mapped[int] = mapped_column(default=0)


class PaperEvent(Base):
    __tablename__ = "paper_event"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    symbol: Mapped[str | None] = mapped_column(String(12))
    text: Mapped[str] = mapped_column(Text)


class AiRanking(Base):
    """One attempt to score a day's list, with what Claude was told and what it answered."""

    __tablename__ = "ai_ranking"

    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # ok, invalid, failed
    status: Mapped[str] = mapped_column(String(8))
    problem: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(80))
    symbols: Mapped[list] = mapped_column(JSONB)
    facts: Mapped[dict] = mapped_column(JSONB)
    answer: Mapped[dict | None] = mapped_column(JSONB)
    scores: Mapped[list] = mapped_column(JSONB)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
