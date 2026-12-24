from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from . import api, auth, paper_api
from .config import settings
from .db import engine
from .prices import PriceError

app = FastAPI(title="ProShunya", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(auth.router)
app.include_router(api.router)
app.include_router(paper_api.router)


@app.exception_handler(PriceError)
def price_error(_: Request, error: PriceError) -> JSONResponse:
    return JSONResponse({"detail": str(error)}, status_code=422)


@app.get("/api/health")
def health() -> dict:
    with engine.connect() as connection:
        connection.execute(text("select 1"))
    return {"ok": True}


if settings.static_dir and Path(settings.static_dir).is_dir():
    app.mount("/", StaticFiles(directory=settings.static_dir, html=True))
