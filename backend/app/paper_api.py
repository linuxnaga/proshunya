from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .auth import current_owner
from .config import settings
from .db import get_db
from .models import AiRanking, PaperEvent, PaperState, PaperTrade
from .ranking import compare
from .trader import ensure_state, note

router = APIRouter(prefix="/api/paper", dependencies=[Depends(current_owner)])

TRADE_FIELDS = (
    "day", "symbol", "status", "detail", "planned_shares", "shares", "trigger_price",
    "entry_price", "exit_price", "profit",
)  # fmt: skip


@router.get("")
def status(db: Session = Depends(get_db)) -> dict:
    state = ensure_state(db)
    now = datetime.now(UTC)
    trades = db.scalars(
        select(PaperTrade).order_by(PaperTrade.day.desc(), PaperTrade.symbol).limit(200)
    )
    events = db.scalars(select(PaperEvent).order_by(PaperEvent.id.desc()).limit(50))
    return {
        "alpaca_ready": settings.alpaca_ready,
        "enabled": state.enabled,
        "running": state.seen_at is not None and now - state.seen_at < timedelta(seconds=60),
        "problem": state.problem,
        "trades": [
            {
                name: str(value) if (value := getattr(t, name)) is not None else None
                for name in TRADE_FIELDS
            }
            for t in trades
        ],
        "events": [{"id": e.id, "at": e.at, "symbol": e.symbol, "text": e.text} for e in events],
    }


@router.get("/rankings")
def rankings(db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(select(AiRanking).order_by(AiRanking.id.desc())).all()
    trades = db.scalars(select(PaperTrade).where(PaperTrade.status == "closed")).all()
    return {
        "claude_ready": settings.claude_ready,
        "comparison": compare(rows, trades),
        "rankings": [
            {
                "id": r.id,
                "day": r.day,
                "created_at": r.created_at,
                "status": r.status,
                "problem": r.problem,
                "model": r.model,
                "scores": r.scores,
            }
            for r in rows[:30]
        ],
    }


def switch(db: Session, enabled: bool, message: str) -> None:
    ensure_state(db)
    db.execute(update(PaperState).values(enabled=enabled))
    note(db, datetime.now(UTC), None, message)
    db.commit()


@router.post("/start", status_code=204)
def start(db: Session = Depends(get_db)) -> None:
    if not settings.alpaca_ready:
        raise HTTPException(
            422, "Add your Alpaca paper keys to the .env file, then restart the app."
        )
    switch(db, True, "Paper trading started")


@router.post("/stop", status_code=204)
def stop(db: Session = Depends(get_db)) -> None:
    """Blocks new buys. The trader cancels waiting ones and keeps the sell orders."""
    switch(db, False, "Paper trading stopped")


@router.post("/sell-all", status_code=204)
def sell_all(db: Session = Depends(get_db)) -> None:
    db.execute(
        update(PaperTrade)
        .where(PaperTrade.status.in_(["pending", "holding"]))
        .values(sell_now=True)
    )
    switch(db, False, "Stopped, and asked to sell everything")
