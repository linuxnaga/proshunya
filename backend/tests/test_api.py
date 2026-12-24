from datetime import date

import httpx
import pytest
from pydantic import SecretStr

from app.api import http_client
from app.backtest import Bar
from app.config import settings
from app.main import app
from app.market_time import market_open
from app.prices import PriceError, find_problems, parse_csv

from .conftest import OWNER

DAY = "2026-03-02"
HEADER = "symbol,time,open,high,low,close,volume\n"


def test_only_one_account_can_be_created(owner):
    assert owner.get("/api/auth/status").json() == {
        "needs_setup": False,
        "email": OWNER["email"],
    }
    other = {"email": "x@example.com", "password": "another password"}
    assert owner.post("/api/auth/setup", json=other).status_code == 409


def test_short_password_is_refused(client):
    body = {"email": "x@example.com", "password": "short"}
    assert client.post("/api/auth/setup", json=body).status_code == 422


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/rules"),
        ("PUT", "/api/rules"),
        ("GET", "/api/lists"),
        ("PUT", f"/api/lists/{DAY}"),
        ("POST", "/api/lists/import"),
        ("GET", "/api/prices"),
        ("POST", "/api/prices/import"),
        ("POST", "/api/prices/download"),
        ("POST", "/api/prices/sample"),
        ("GET", "/api/backtests"),
        ("POST", "/api/backtests"),
        ("GET", "/api/backtests/1"),
    ],
)
def test_everything_needs_a_sign_in(client, method, path):
    assert client.request(method, path).status_code == 401


def test_sign_out_and_in(owner):
    old = owner.cookies["proshunya_session"]
    assert owner.post("/api/auth/logout").status_code == 204
    owner.cookies.set("proshunya_session", old)
    assert owner.get("/api/rules").status_code == 401
    owner.cookies.clear()
    assert owner.post("/api/auth/login", json=OWNER).status_code == 204
    assert owner.get("/api/rules").status_code == 200


def test_repeated_wrong_passwords_are_locked_out(owner):
    wrong = OWNER | {"password": "wrong"}
    codes = [owner.post("/api/auth/login", json=wrong).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    assert owner.post("/api/auth/login", json=OWNER).status_code == 429


def test_rules_are_saved(owner):
    rules = owner.get("/api/rules").json()
    assert rules["take_profit"] == "0.51"
    assert owner.put("/api/rules", json=rules | {"take_profit": "0.75"}).status_code == 200
    assert owner.get("/api/rules").json()["take_profit"] == "0.75"
    bad = rules | {"max_hold_minutes": 3}
    assert owner.put("/api/rules", json=bad).status_code == 422


def test_lists_keep_order_and_drop_repeats(owner):
    body = {"symbols": ["msft", "AAPL", "MSFT", "BRK.B"]}
    saved = owner.put(f"/api/lists/{DAY}", json=body).json()
    assert saved["symbols"] == ["MSFT", "AAPL", "BRK.B"]
    assert owner.get("/api/lists").json() == [saved]
    assert owner.put(f"/api/lists/{DAY}", json={"symbols": ["../x"]}).status_code == 422
    assert owner.put("/api/lists/2026-03-01", json={"symbols": ["AAPL"]}).status_code == 422
    assert owner.get("/api/lists").json() == [saved]


def test_list_import_is_all_or_nothing(owner):
    bad = "date,symbol\n2026-03-02,AAPL\n2026-13-02,MSFT"
    assert owner.post("/api/lists/import", json={"csv": bad}).status_code == 422
    assert owner.get("/api/lists").json() == []
    good = "date,symbol\n2026-03-02,AAPL\n2026-03-03,MSFT"
    assert owner.post("/api/lists/import", json={"csv": good}).json() == {"days": 2}


def test_csv_prices_run_through_to_a_backtest(owner):
    owner.put(f"/api/lists/{DAY}", json={"symbols": ["AAPL", "MSFT"]})
    text = HEADER + (
        f"AAPL,{DAY} 09:30,50.00,50.10,49.95,50.05,100\n"
        f"AAPL,{DAY} 09:31,50.05,50.70,50.00,50.60,100\n"
    )
    assert owner.post("/api/prices/import", json={"csv": text}).json() == {"bars": 2}
    assert owner.post("/api/prices/import", json={"csv": text}).json() == {"bars": 2}

    status = owner.get("/api/prices", params={"start": DAY, "end": DAY}).json()
    assert [r["problems"] for r in status["rows"]] == [["29 of 31 minutes missing"], ["No prices"]]

    run = owner.post("/api/backtests", json={"start": DAY, "end": DAY}).json()
    assert run["summary"]["net_profit"] == "101.49"
    assert run["summary"]["no_data"] == 1
    assert run["summary"]["sources"] == ["csv"]
    saved = owner.get(f"/api/backtests/{run['id']}").json()
    assert saved["outcomes"][0]["entry_price"] == "50.0700"
    assert owner.get("/api/backtests").json()[0]["id"] == run["id"]


def test_backtest_needs_a_list_and_a_sensible_range(owner):
    for start, end in [(DAY, DAY), ("2026-03-03", DAY), ("2020-01-01", DAY)]:
        response = owner.post("/api/backtests", json={"start": start, "end": end})
        assert response.status_code == 422


def test_sample_prices_leave_real_lists_alone(owner):
    owner.put("/api/lists/2026-01-06", json={"symbols": ["AAPL"]})
    sample = owner.post("/api/prices/sample").json()
    assert sample["days"] == 19
    assert owner.post("/api/prices/sample").json() == sample
    lists = {x["day"]: x["symbols"] for x in owner.get("/api/lists").json()}
    assert lists["2026-01-06"] == ["AAPL"]
    dates = {"start": sample["start"], "end": sample["end"]}
    runs = [owner.post("/api/backtests", json=dates).json() for _ in range(2)]
    assert runs[0]["summary"] == runs[1]["summary"]
    assert runs[0]["summary"]["trades"] > 0
    assert runs[0]["summary"]["sources"] == ["sample"]


@pytest.mark.parametrize(
    "line",
    [
        "AAPL,not a time,1,1,1,1,1",
        "AAPL,2026-03-02 09:30,1,1,1,x,1",
        "AAPL,2026-03-02 09:30,1,1,1,NaN,1",
        "AAPL,2026-03-02 09:30,2,1,1,1,1",
        "AAPL,2026-03-02 09:30,-1,1,-1,1,1",
        "AAPL,2026-03-02 09:30:15,1,1,1,1,1",
        "AAPL,2026-03-02 09:30,1,1",
        "=CMD(),2026-03-02 09:30,1,1,1,1,1",
    ],
)
def test_bad_price_lines_are_refused(line):
    with pytest.raises(PriceError):
        parse_csv(HEADER + line)


def test_frozen_prices_are_found():
    line = f"AAPL,{DAY} 09:%d,1,1,1,1,0\n"
    rows = parse_csv(HEADER + "".join(line % m for m in range(30, 36)))
    bars = [Bar(r["ts"], r["open"], r["high"], r["low"], r["close"]) for r in rows]
    assert bars[0].ts == market_open(date.fromisoformat(DAY))
    assert find_problems(date.fromisoformat(DAY), bars, 5) == ["Price frozen for 6 minutes"]


def use_alpaca(monkeypatch, handler):
    monkeypatch.setattr(settings, "alpaca_key_id", "test-id")
    monkeypatch.setattr(settings, "alpaca_secret_key", SecretStr("test-secret"))
    app.dependency_overrides[http_client] = lambda: httpx.Client(
        transport=httpx.MockTransport(handler)
    )


def test_download_without_keys_explains_what_to_do(owner):
    owner.put(f"/api/lists/{DAY}", json={"symbols": ["AAPL"]})
    response = owner.post("/api/prices/download", json={"start": DAY, "end": DAY})
    assert response.status_code == 422
    assert ".env" in response.json()["detail"]


def test_download_follows_pages(owner, monkeypatch):
    seen = []

    def handler(request):
        seen.append(request)
        page = request.url.params.get("page_token")
        minute = 31 if page else 30
        bar = {"t": f"{DAY}T14:{minute}:00Z", "o": 50, "h": 50.1, "l": 49.9, "c": 50, "v": 10}
        return httpx.Response(
            200, json={"bars": {"AAPL": [bar]}, "next_page_token": None if page else "next"}
        )

    use_alpaca(monkeypatch, handler)
    owner.put(f"/api/lists/{DAY}", json={"symbols": ["AAPL", "ZZDEMOA"]})
    response = owner.post("/api/prices/download", json={"start": DAY, "end": DAY})
    assert response.json() == {"bars": 2}
    assert len(seen) == 2
    assert seen[0].url.host == "data.alpaca.markets"
    assert seen[0].url.params["symbols"] == "AAPL"
    assert seen[0].url.params["start"] == f"{DAY}T14:30:00+00:00"
    assert seen[0].headers["APCA-API-KEY-ID"] == "test-id"


@pytest.mark.parametrize("code", [401, 403, 429, 500])
def test_download_errors_do_not_show_the_keys(owner, monkeypatch, code):
    use_alpaca(monkeypatch, lambda request: httpx.Response(code, text="test-secret"))
    owner.put(f"/api/lists/{DAY}", json={"symbols": ["AAPL"]})
    response = owner.post("/api/prices/download", json={"start": DAY, "end": DAY})
    assert response.status_code == 422
    assert "test-secret" not in response.text
