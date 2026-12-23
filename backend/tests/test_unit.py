import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import jwt
from fastapi import HTTPException
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError
from sqlalchemy.exc import SQLAlchemyError

from backend import auth, market, runs, worker
from backend.arq_settings import worker_cron_jobs
from backend.main import app, create_backtest, session
from backend.schemas import Admin, BacktestRequest
from backend.synthetic import FIXTURE, fixture_rows, source_bytes


@pytest.mark.parametrize("body", [
    {"username": "admin", "password": {"value": "DO_NOT_REFLECT_THIS_SENTINEL"}},
    {"username": "admin", "password": "test-only", "DO_NOT_REFLECT_THIS_SENTINEL": "invalid"},
    {"username": "admin", "password": "DO_NOT_REFLECT_THIS_SENTINEL" * 100},
])
def test_invalid_login_never_echoes_or_logs_input(body, caplog):
    with caplog.at_level(logging.DEBUG):
        response = TestClient(app).post("/api/v1/auth/login", json=body)
    assert response.status_code == 422
    assert response.json() == {
        "detail": [{"loc": [], "type": "invalid_request", "msg": "Invalid request"}],
    }
    assert "DO_NOT_REFLECT_THIS_SENTINEL" not in response.text
    assert "DO_NOT_REFLECT_THIS_SENTINEL" not in caplog.text


def test_openapi_matches_published_contract():
    schema = Path(__file__).resolve().parents[1] / "openapi.json"
    assert app.openapi() == json.loads(schema.read_text())


def test_backtest_rejects_composite_strategy_without_composite_score(monkeypatch):
    monkeypatch.setitem(
        app.dependency_overrides,
        session,
        lambda: auth.Session(id="test-session", admin=Admin(username="unit_admin")),
    )
    response = TestClient(app).post("/api/v1/backtests", json={
        "symbol": "BTCUSDT",
        "strategy": "composite",
    })
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "invalid_request"


def test_worker_cron_jobs_can_be_disabled_for_compose_tests():
    assert worker_cron_jobs(disabled=True) == []
    active = worker_cron_jobs(disabled=False)
    assert len(active) == 9
    assert {job.name for job in active} >= {"cron:training_tick", "cron:training_news_tick", "cron:ops_health"}
    assert len({job.name for job in active}) == len(active)


def test_paper_order_openapi_documents_both_422_shapes():
    response_schema = app.openapi()["paths"]["/api/v1/paper/orders"]["post"]["responses"]["422"]
    any_of = response_schema["content"]["application/json"]["schema"]["anyOf"]
    assert any(item.get("$ref") == "#/components/schemas/HTTPValidationError" for item in any_of)
    detail_error = next(item for item in any_of if item.get("title") == "PaperOrderError")
    assert detail_error["properties"]["detail"]["type"] == "string"
    assert "detail" in detail_error["required"]


def test_depth_limit_query_accepts_allowed_integers_and_rejects_other_values(monkeypatch):
    live_data = AsyncMock(return_value={
        "symbol": "BTCUSDT",
        "last_update_id": 1,
        "bids": [["100", "1"]],
        "asks": [["101", "1"]],
    })
    monkeypatch.setattr(market, "live_market_data", live_data)
    monkeypatch.setattr(app.state, "market_client", object(), raising=False)
    monkeypatch.setattr(app.state, "redis", object(), raising=False)
    monkeypatch.setitem(
        app.dependency_overrides,
        session,
        lambda: auth.Session(id="test-session", admin=Admin(username="unit_admin")),
    )

    client = TestClient(app)
    response = client.get("/api/v1/markets/BTCUSDT/depth?limit=20")
    invalid = client.get("/api/v1/markets/BTCUSDT/depth?limit=15")

    assert response.status_code == 200
    assert live_data.await_args.args[-1] == 20
    assert invalid.status_code == 422
    parameter = next(
        item for item in app.openapi()["paths"]["/api/v1/markets/{symbol}/depth"]["get"]["parameters"]
        if item["name"] == "limit"
    )
    assert parameter["schema"]["enum"] == [5, 10, 20, 50]


def test_canonical_fixture_adapter():
    rows = [SimpleNamespace(**row) for row in fixture_rows() if row["timeframe"] == "1d"]
    raw = source_bytes(rows)
    assert raw == FIXTURE.read_bytes()
    result = worker.simulate_result(raw, BacktestRequest())
    assert result.summary.final_equity == "10199.77"
    assert result.summary.total_fees == "10.23"
    assert [fill.side for fill in result.fills] == ["BUY", "SELL"]
    assert all(fill.signal_time < fill.fill_time for fill in result.fills)


def test_password_hash_is_salted():
    first = auth.hash_password("test-only local credential")
    second = auth.hash_password("test-only local credential")
    assert first != second
    assert auth.verify_password("test-only local credential", first)
    assert not auth.verify_password("incorrect", first)


@pytest.mark.parametrize("encoded", [
    None,
    "test",
    "00:11",
    "00" * 16,
    ("00" * 16) + ":" + "11",
    ("00" * 16) + ":" + ("zz" * 32),
    ("00" * 16) + ":" + ("11" * 32) + ":extra",
])
def test_verify_password_rejects_malformed_stored_hash(encoded):
    assert not auth.verify_password("test-only local credential", encoded)


def test_verify_password_rejects_whitespace_hex_before_scrypt(monkeypatch):
    encoded = ("00" * 14 + "    ") + ":" + ("11" * 30 + "    ")

    def forbidden_digest(password, salt):
        raise AssertionError("malformed stored hash reached scrypt")

    monkeypatch.setattr(auth, "_digest", forbidden_digest)
    assert not auth.verify_password("test-only local credential", encoded)


@pytest.mark.parametrize("jti", [None, 1, [], {}])
def test_authenticate_rejects_nonstring_jti_without_server_error(monkeypatch, jti):
    monkeypatch.setenv("QT_ADMIN_USERNAME", "unit-admin")
    monkeypatch.setenv("QT_JWT_SECRET", "x" * 32)
    token = jwt.encode({
        "iss": auth.ISSUER,
        "aud": auth.AUDIENCE,
        "sub": "unit-admin",
        "jti": jti,
        "exp": 4102444800,
    }, auth.signing_key(), algorithm=auth.ALGORITHM)

    assert asyncio.run(auth.authenticate(None, token)) is None


@pytest.mark.parametrize("fails", ["initial_commit", "enqueue", "mark_failed"])
def test_enqueue_and_commit_order(monkeypatch, fails):
    engine, redis, run_id = object(), object(), object()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=engine, redis=redis)))
    session = SimpleNamespace(admin=Admin(username="unit_admin"))
    create = AsyncMock(return_value=SimpleNamespace(id=run_id))
    enqueue = AsyncMock(side_effect=ConnectionError)
    fail = AsyncMock()
    monkeypatch.setattr(runs, "create_run", create)
    monkeypatch.setattr(runs, "enqueue_run", enqueue)
    monkeypatch.setattr(runs, "fail_queued", fail)
    if fails == "initial_commit":
        create.side_effect = SQLAlchemyError
        with pytest.raises(SQLAlchemyError):
            asyncio.run(create_backtest(BacktestRequest(), request, session))
        enqueue.assert_not_awaited()
        fail.assert_not_awaited()
    else:
        if fails == "mark_failed":
            fail.side_effect = SQLAlchemyError
        with pytest.raises(HTTPException) as error:
            asyncio.run(create_backtest(BacktestRequest(), request, session))
        assert error.value.status_code == 503
        enqueue.assert_awaited_once_with(redis, run_id)
        fail.assert_awaited_once_with(engine, run_id, "queue_unavailable")


def test_job_computation_timeout(monkeypatch):
    class FakeEngine:
        async def __aenter__(self):
            await asyncio.sleep(1)

        async def __aexit__(self, *_):
            pass

        def connect(self):
            return self

    monkeypatch.setattr(runs, "JOB_TIMEOUT", 0.01)
    monkeypatch.setattr(runs, "claim_run", AsyncMock(return_value=BacktestRequest()))
    finish = AsyncMock()
    monkeypatch.setattr(runs, "finish_run", finish)
    engine = FakeEngine()
    rid = "d6c70b6c-3e53-4eac-8dad-c3f96382b79b"
    asyncio.run(worker.run_backtest({"engine": engine}, rid))
    assert finish.await_args.kwargs == {"error": "job_timeout"}
