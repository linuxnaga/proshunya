from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Numeric, String, func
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
