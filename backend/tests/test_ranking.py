from datetime import date, timedelta
from decimal import Decimal as D

import anthropic
import httpx
import pytest
from sqlalchemy import select

from app import ranking
from app.broker import AlpacaPaper, BrokerError
from app.db import SessionLocal
from app.market_time import market_open
from app.models import AiRanking, PaperDay, PaperTrade, WatchlistItem
from app.ranking import (
    Answer,
    AskFailed,
    InvalidAnswer,
    Reply,
    Score,
    ask_claude,
    check,
    gather_facts,
    rank,
    symbols_to_rank,
)
from app.trader import ensure_state

DAY = date(2026, 3, 2)
OPEN = market_open(DAY)
NOW = OPEN - timedelta(minutes=10)
SYMBOLS = ["AAA", "BBB", "CCC", "DDD"]


def answer(**scores):
    return Answer(scores=[Score(symbol=k, score=v, reason="Because") for k, v in scores.items()])


GOOD = answer(AAA=10, BBB=90, CCC=50, DDD=50)


@pytest.fixture
def db(owner):
    with SessionLocal() as db:
        ensure_state(db).enabled = True
        db.add_all(WatchlistItem(day=DAY, symbol=s, position=i) for i, s in enumerate(SYMBOLS))
        db.commit()
        yield db


def run(db, ask, times=(NOW, NOW), gather=lambda symbols, now: {s: {} for s in symbols}):
    clock = iter(times)
    return rank(db, SYMBOLS, lambda: next(clock), gather, ask)


def reply(system, question):
    return Reply(GOOD, "test-model", 10, 20)


def test_good_answer_is_ranked_and_saved(db, owner):
    owner.put("/api/rules", json=owner.get("/api/rules").json() | {"ai_picks": 2})
    db.rollback()
    row = run(db, reply)
    assert row.status == "ok"
    # Equal scores keep the order of the list.
    assert [(s["symbol"], s["picked"]) for s in row.scores] == [
        ("BBB", True),
        ("CCC", True),
        ("DDD", False),
        ("AAA", False),
    ]
    page = owner.get("/api/paper/rankings").json()
    assert page["rankings"][0]["model"] == "test-model"
    assert symbols_to_rank(db, NOW) == []


@pytest.mark.parametrize(
    "bad",
    [
        answer(AAA=1, BBB=2, CCC=3),
        answer(AAA=1, BBB=2, CCC=3, DDD=4, EEE=5),
        answer(AAA=1, BBB=2, CCC=3, DDD=101),
        Answer(scores=[*GOOD.scores[:3], GOOD.scores[0]]),
        Answer(scores=[*GOOD.scores[:3], Score(symbol="DDD", score=1, reason=" ")]),
    ],
)
def test_invalid_answers_are_recorded_and_not_used(db, bad):
    row = run(db, lambda s, q: Reply(bad, "m", 1, 1))
    assert (row.status, row.scores) == ("invalid", [])
    assert row.answer == bad.model_dump()
    assert symbols_to_rank(db, NOW + timedelta(minutes=2)) == SYMBOLS


def test_answer_after_the_open_is_not_used(db):
    row = run(db, reply, times=(NOW, OPEN))
    assert (row.status, row.scores) == ("invalid", [])


def test_faults_stop_after_three_attempts(db):
    def fail(error):
        def ask(system, question):
            raise error

        return ask

    for i, error in enumerate((AskFailed("down"), BrokerError("down"), RuntimeError("bug"))):
        now = NOW + timedelta(minutes=2 * (i - 1))
        assert symbols_to_rank(db, now) == SYMBOLS
        assert run(db, fail(error), times=(now, now)).status == "failed"
        # A short break in the connection must not use up every attempt.
        assert symbols_to_rank(db, now + timedelta(seconds=100)) == []
    assert symbols_to_rank(db, NOW + timedelta(minutes=5)) == []
    assert len(db.scalars(select(AiRanking)).all()) == 3


def test_only_runs_shortly_before_the_open_and_when_on(db):
    assert symbols_to_rank(db, OPEN - timedelta(minutes=16)) == []
    assert symbols_to_rank(db, OPEN - timedelta(minutes=3)) == []
    assert symbols_to_rank(db, OPEN) == []
    ensure_state(db).enabled = False
    db.commit()
    assert symbols_to_rank(db, NOW) == []


def test_a_changed_list_is_ranked_again(db):
    run(db, reply)
    db.add(WatchlistItem(day=DAY, symbol="EEE", position=9))
    db.commit()
    assert symbols_to_rank(db, NOW) == [*SYMBOLS, "EEE"]


def test_one_symbol_always_stays_unpicked():
    scores = check(answer(AAA=1, BBB=2), ["AAA", "BBB"], picks=20)
    assert [s["picked"] for s in scores] == [True, False]


def test_the_question_holds_the_rules_and_facts(db):
    seen = []

    def ask(system, question):
        seen.append((system, question))
        return reply(system, question)

    run(db, ask, gather=lambda symbols, now: {"AAA": {"last_close": 5}})
    system, question = seen[0]
    assert "$0.51 per share" in system and "after 30 minutes" in system
    assert '"last_close": 5' in question


def test_comparison_uses_the_same_trades(db, owner):
    run(db, reply)
    db.add(PaperDay(day=DAY, equity=100000, cash=100000, rules={}))
    db.flush()
    results = {"AAA": -20, "BBB": 10, "CCC": 5, "DDD": 0, "EEE": 999}
    for symbol, profit in results.items():
        db.add(
            PaperTrade(
                day=DAY,
                symbol=symbol,
                status="closed",
                shares=10,
                entry_price=D(100),
                profit=profit,
            )
        )
    db.commit()
    result = owner.get("/api/paper/rankings").json()["comparison"]
    # EEE was not ranked, so it is left out. The three picks are BBB, CCC and DDD.
    assert result["days"] == 1
    assert result["picked"] == {
        "trades": 3,
        "winners": 2,
        "net_profit": "15.00",
        "average_return_pct": "0.500",
    }
    assert result["others"]["net_profit"] == "-20.00"
    assert result["all"]["net_profit"] == "-5.00"


def test_facts_stop_at_the_present_moment():
    seen = []

    def handler(request):
        if request.url.path == "/v2/clock":
            stamp = {"timestamp": NOW.isoformat(), "is_open": False, "next_open": OPEN.isoformat()}
            return httpx.Response(200, json=stamp)
        seen.append(request.url)
        if request.url.path.endswith("/news"):
            item = {"created_at": "t", "headline": "H" * 999, "summary": "", "symbols": ["AAA"]}
            return httpx.Response(200, json={"news": [item] * 9})
        if request.url.params["timeframe"] == "1Day":
            bars = [{"h": 11, "l": 9, "c": 10 + i, "v": 100} for i in range(7)]
        else:
            bars = [{"h": 18, "l": 16, "c": 17.6, "v": 5}, {"h": 19, "l": 17, "c": 17.6, "v": 5}]
        return httpx.Response(200, json={"bars": {"AAA": bars}, "next_page_token": None})

    alpaca = AlpacaPaper(httpx.Client(transport=httpx.MockTransport(handler)))
    facts = gather_facts(alpaca, ["AAA", "BBB"], NOW)
    assert facts["BBB"] == {"news": []}
    assert facts["AAA"]["gap_from_last_close_percent"] == 10.0
    assert facts["AAA"]["change_over_5_days_percent"] == 45.45
    assert facts["AAA"]["premarket_volume"] == 10
    assert len(facts["AAA"]["news"]) == 5
    assert len(facts["AAA"]["news"][0]["headline"]) == 200
    assert {u.host for u in seen} == {"data.alpaca.markets"}
    assert [u.path for u in seen][-1] == "/v1beta1/news"
    assert seen[0].params["end"] == "2026-03-01T23:59:59-05:00"
    assert seen[1].params["end"] == seen[2].params["end"] == NOW.isoformat()


def test_no_ranking_on_a_holiday():
    tomorrow = (OPEN + timedelta(days=1)).isoformat()
    stamp = {"timestamp": NOW.isoformat(), "is_open": False, "next_open": tomorrow}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=stamp))
    with pytest.raises(BrokerError, match="closed today"):
        gather_facts(AlpacaPaper(httpx.Client(transport=transport)), ["AAA"], NOW)


def claude_says(monkeypatch, status, body):
    """Runs the real client library against a prepared answer."""
    library = anthropic.DefaultHttpxClient.__mro__[1].__module__.split(".")[0]
    http = __import__(library)
    seen = []

    def handler(request):
        seen.append(request)
        return http.Response(status, json=body)

    real = anthropic.Anthropic

    def client(**options):
        options["max_retries"] = 0
        return real(**options, http_client=http.Client(transport=http.MockTransport(handler)))

    monkeypatch.setattr(ranking.anthropic, "Anthropic", client)
    monkeypatch.setattr(ranking.settings, "anthropic_api_key", ranking.settings.alpaca_secret_key)
    return seen


def message(text, stop_reason="end_turn"):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": [{"type": "text", "text": text}] if text else [],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 11, "output_tokens": 22},
    }


def test_claude_request_and_answer(monkeypatch):
    seen = claude_says(monkeypatch, 200, message(GOOD.model_dump_json()))
    result = ask_claude("system", "question")
    assert result.answer == GOOD
    assert (result.model, result.input_tokens) == ("claude-opus-5-6", 11)
    assert seen[0].url.host == "api.anthropic.com"
    assert b"json_schema" in seen[0].content and b'"effort":"medium"' in seen[0].content


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ('{"scores": [', "max_tokens"),
        ("", "refusal"),
        ("", "schema_enforcement_failed"),
        (GOOD.model_dump_json(), "max_tokens"),
    ],
)
def test_incomplete_claude_answers_are_invalid(monkeypatch, text, reason):
    claude_says(monkeypatch, 200, message(text, reason))
    with pytest.raises(InvalidAnswer):
        ask_claude("system", "question")


@pytest.mark.parametrize("status", [401, 429, 500])
def test_claude_errors_are_explained(monkeypatch, status):
    body = {"type": "error", "error": {"type": "api_error", "message": "x"}}
    claude_says(monkeypatch, status, body)
    with pytest.raises(AskFailed):
        ask_claude("system", "question")
