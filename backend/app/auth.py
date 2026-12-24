import hashlib
import secrets
import time
from datetime import UTC, datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import LoginSession, Owner

COOKIE = "proshunya_session"
SESSION_DAYS = 14
MAX_FAILURES = 5
LOCK_SECONDS = 15 * 60

router = APIRouter(prefix="/api/auth")
hasher = PasswordHasher()
failures: list[float] = []


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")
    password: str = Field(min_length=1, max_length=200)


class NewOwner(Credentials):
    password: str = Field(min_length=12, max_length=200)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def current_owner(
    db: Session = Depends(get_db), token: str | None = Cookie(None, alias=COOKIE)
) -> Owner:
    session = db.get(LoginSession, hash_token(token)) if token else None
    if session is None or session.expires_at <= datetime.now(UTC):
        raise HTTPException(401, "Please sign in")
    return db.get_one(Owner, session.owner_id)


def start_session(db: Session, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    db.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
    db.add(
        LoginSession(
            token_hash=hash_token(token),
            owner_id=1,
            expires_at=now + timedelta(days=SESSION_DAYS),
        )
    )
    db.commit()
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_DAYS * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )


@router.get("/status")
def status(db: Session = Depends(get_db), token: str | None = Cookie(None, alias=COOKIE)) -> dict:
    try:
        email = current_owner(db, token).email
    except HTTPException:
        email = None
    return {"needs_setup": db.get(Owner, 1) is None, "email": email}


@router.post("/setup", status_code=204)
def setup(body: NewOwner, response: Response, db: Session = Depends(get_db)) -> None:
    """Creates the only account. Refused once an account exists."""
    if db.get(Owner, 1) is not None:
        raise HTTPException(409, "An account already exists")
    db.add(
        Owner(id=1, email=body.email.lower(), password_hash=hasher.hash(body.password), rules={})
    )
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, "An account already exists") from e
    start_session(db, response)


@router.post("/login", status_code=204)
def login(body: Credentials, response: Response, db: Session = Depends(get_db)) -> None:
    now = time.monotonic()
    failures[:] = [t for t in failures if now - t < LOCK_SECONDS]
    if len(failures) >= MAX_FAILURES:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    # Counted before the slow password check, so parallel guesses cannot slip through.
    failures.append(now)
    owner = db.get(Owner, 1)
    try:
        if owner is None or owner.email != body.email.lower():
            raise VerificationError
        hasher.verify(owner.password_hash, body.password)
    except VerificationError as e:
        raise HTTPException(401, "Wrong email or password") from e
    failures.clear()
    start_session(db, response)


@router.post("/logout", status_code=204)
def logout(
    response: Response,
    db: Session = Depends(get_db),
    token: str | None = Cookie(None, alias=COOKIE),
) -> None:
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == hash_token(token)))
        db.commit()
    response.delete_cookie(COOKIE)
