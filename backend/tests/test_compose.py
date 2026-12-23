import asyncio
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from os import environ
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
import yaml
from arq import create_pool
from sqlalchemy import delete, insert, select, text, update

from backend import auth, runs, worker_healthcheck
from backend.database import admins, audit_log, backtests, candles, create_engine, sessions
from backend.schemas import BacktestRequest
from backend.synthetic import FIXTURE

requires_compose = pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires the Compose backend")


@pytest.fixture
def client():
    with httpx.Client(base_url=environ["QT_TEST_API_URL"] + "/api/v1", timeout=5) as api:
        yield api


@requires_compose
def test_api_docs_are_disabled_by_default():
    with httpx.Client(base_url=environ["QT_TEST_API_URL"], timeout=5) as api:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert api.get(path).status_code == 404


def test_collector_environment_excludes_exchange_credentials():
    compose = yaml.safe_load((Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text())
    collector_env = compose["services"]["collector"]["environment"]
    api_env = compose["services"]["api"]["environment"]
    exchange_credentials = {
        "QT_CREDENTIALS_KEY",
        "QT_EXCHANGE_MODE",
        "QT_BINANCE_TESTNET_API_KEY",
        "QT_BINANCE_TESTNET_API_SECRET",
        "QT_BINANCE_SANDBOX",
        "QT_LIVE_TRADING",
        "QT_BINANCE_LIVE_API_KEY",
        "QT_BINANCE_LIVE_API_SECRET",
        "QT_FIRECRAWL_API_KEY",
        "QT_TELEGRAM_BOT_TOKEN",
    }
    assert exchange_credentials.isdisjoint(collector_env)
    assert api_env["QT_API_DOCS"] == "${QT_API_DOCS:-0}"
    assert compose["services"]["collector"]["healthcheck"]["test"] == [
        "CMD", "python", "-m", "backend.collector_healthcheck",
    ]


@requires_compose
def test_worker_container_health_sentinel_is_present():
    async def check():
        redis = await create_pool(runs.redis_settings())
        try:
            assert await redis.exists(worker_healthcheck.DOCKER_HEALTH_KEY) == 1
        finally:
            await redis.aclose()

    asyncio.run(check())


def login(api):
    response = api.post("/auth/login", json={
        "username": environ["QT_ADMIN_USERNAME"], "password": environ["QT_ADMIN_PASSWORD"],
    })
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()["access_token"]


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def headers(client):
    token = bearer(login(client))
    yield token
    assert client.post("/auth/logout", headers=token).status_code == 204


def database(operation):
    async def execute():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                return await operation(connection)
        finally:
            await engine.dispose()

    return asyncio.run(execute())


@pytest.fixture
def test_runs():
    ids = []
    yield ids
    if ids:
        async def remove_runs(connection):
            await connection.execute(delete(backtests).where(backtests.c.id.in_(ids)))

        database(remove_runs)


@requires_compose
def test_auth_verifies_claims_and_persisted_session(client):
    assert client.get("/auth/me").status_code == 401
    assert client.post("/auth/login", json={"username": auth.admin_username(), "password": "wrong"}).status_code == 401
    token = login(client)
    headers = bearer(token)
    assert client.get("/auth/me", headers=headers).json() == {"username": auth.admin_username(), "role": "admin"}
    claims = jwt.decode(token, auth.signing_key(), algorithms=["HS256"], issuer=auth.ISSUER, audience=auth.AUDIENCE)
    sid = auth.session_digest(UUID(claims["jti"]))

    async def stored_credentials(connection):
        stored = (await connection.execute(select(sessions.c.id, admins.c.password_hash).join(admins).where(
            sessions.c.id == sid,
        ))).one()
        return stored.id, stored.password_hash

    stored_id, password_hash = database(stored_credentials)
    assert stored_id == sid and stored_id not in (claims["jti"], token)
    assert password_hash != environ["QT_ADMIN_PASSWORD"]

    for changed in (
        {"aud": "wrong"}, {"iss": "wrong"}, {"exp": 1}, {"jti": str(uuid4())}, {"aud": [auth.AUDIENCE]},
    ):
        forged = jwt.encode(claims | changed, auth.signing_key(), algorithm="HS256")
        assert client.get("/auth/me", headers=bearer(forged)).status_code == 401
    wrong_algorithm = jwt.encode(claims, auth.signing_key(), algorithm="HS384")
    assert client.get("/auth/me", headers=bearer(wrong_algorithm)).status_code == 401

    expired_token = login(client)
    expired_claims = jwt.decode(
        expired_token, auth.signing_key(), algorithms=["HS256"], issuer=auth.ISSUER, audience=auth.AUDIENCE,
    )
    expired_sid = auth.session_digest(UUID(expired_claims["jti"]))

    async def expire_session(connection):
        await connection.execute(update(sessions).where(sessions.c.id == expired_sid).values(
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        ))

    database(expire_session)
    assert client.get("/auth/me", headers=bearer(expired_token)).status_code == 401
    assert client.post("/auth/logout", headers=headers).status_code == 204
    assert client.get("/auth/me", headers=headers).status_code == 401


@requires_compose
def test_timescale_candles(client, headers):
    async def hypertable(connection):
        return await connection.scalar(text(
            "SELECT count(*) FROM timescaledb_information.hypertables WHERE hypertable_name = 'candles'",
        ))

    assert database(hypertable) == 1
    assert client.get("/candles").status_code == 401
    assert client.get("/candles?symbol=FAKEUSDT", headers=headers).status_code == 404
    response = client.get("/candles?limit=2", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert (data["symbol"], data["interval"]) == ("SYNTH", "15m")
    series = data["candles"]
    assert len(series) == 2
    assert series[1]["time"] - series[0]["time"] == 900
    assert series[-1]["open"] == "103.00"
    assert series[-1]["volume"] == "800"


def terminal_result(client, headers, rid):
    deadline = monotonic() + 15
    while monotonic() < deadline:
        response = client.get(f"/backtests/{rid}", headers=headers)
        assert response.status_code == 200
        data = response.json()
        if data["status"] in ("failed", "succeeded"):
            return data
        sleep(0.1)
    pytest.fail("Backtest did not reach a terminal state")


@pytest.mark.parametrize("interval", ["1d", "15m"])
@requires_compose
def test_enqueue_worker_and_chart_result(client, headers, interval, test_runs):
    assert client.post("/backtests", json={"interval": interval}).status_code == 401
    response = client.post("/backtests", headers=headers, json={"interval": interval})
    assert response.status_code == 202
    run = response.json()
    rid = run["id"]
    test_runs.append(UUID(rid))
    assert run["status"] == "queued"
    listing = client.get("/backtests", headers=headers).json()["runs"]
    assert rid in {row["id"] for row in listing}
    result = terminal_result(client, headers, rid)
    assert result["status"] == "succeeded", result["error"]
    assert result["error"] is None
    detail = result["result"]
    assert detail["summary"]["net_pnl"] == "199.77"
    assert detail["summary"]["total_fees"] == "10.23"
    assert detail["summary"]["final_equity"] == "10199.77"
    assert (detail["summary"]["input_sha256"] == sha256(FIXTURE.read_bytes()).hexdigest()) == (interval == "1d")
    series = client.get(f"/candles?interval={interval}", headers=headers).json()["candles"]
    chart_times = [point["time"] for point in series]
    assert chart_times == [point["time"] for point in detail["equity_curve"]]
    for fill in detail["fills"]:
        idx = chart_times.index(fill["fill_time"])
        assert chart_times[idx - 1] == fill["signal_time"]
        assert series[idx]["open"] == fill["price"]

    async def duplicate_enqueue():
        redis = await create_pool(
            runs.redis_settings(), job_serializer=runs.serialize_job, job_deserializer=json.loads,
        )
        try:
            return await runs.enqueue_run(redis, UUID(rid))
        finally:
            await redis.aclose()

    assert asyncio.run(duplicate_enqueue()) is None
    assert client.get(f"/backtests/{rid}", headers=headers).json() == result


@requires_compose
def test_failed_simulation_persists_error(client, headers, test_runs):
    response = client.post("/backtests", headers=headers, json={"starting_capital": "1.00"})
    assert response.status_code == 202
    rid = response.json()["id"]
    test_runs.append(UUID(rid))
    data = terminal_result(client, headers, rid)
    assert (data["status"], data["error"], data["result"]) == ("failed", "E101_INSUFFICIENT_CASH", None)


@requires_compose
def test_rotation_worker_returns_reports_and_rejects_gapped_alignment(client, headers, test_runs):
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    symbols = ("BTCUSDT", "ETHUSDT")
    count = 80
    rows = []
    for symbol, rate in (("BTCUSDT", 0.02), ("ETHUSDT", 0.01)):
        close = 100.0
        for index in range(count):
            next_close = round(close * (1 + rate), 4)
            rows.append({
                "exchange": "binance",
                "market": "spot",
                "symbol": symbol,
                "timeframe": "1d",
                "open_ts": base + timedelta(days=index),
                "open": close,
                "high": max(close, next_close) + 1,
                "low": min(close, next_close) - 1,
                "close": next_close,
                "volume": 10,
                "is_closed": True,
                "signal": 0,
            })
            close = next_close
    stamps = [base + timedelta(days=index) for index in range(count)]
    original = []
    seeded = False

    async def seed():
        nonlocal seeded
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                original.extend(dict(row) for row in (
                    await connection.execute(select(candles).where(
                        candles.c.symbol.in_(symbols),
                        candles.c.timeframe == "1d",
                        candles.c.open_ts.in_(stamps),
                    ))
                ).mappings())
                await connection.execute(delete(candles).where(
                    candles.c.symbol.in_(symbols),
                    candles.c.timeframe == "1d",
                    candles.c.open_ts.in_(stamps),
                ))
                await connection.execute(insert(candles), rows)
            seeded = True
        finally:
            await engine.dispose()

    async def remove_one_bar():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                await connection.execute(delete(candles).where(
                    candles.c.symbol == "ETHUSDT",
                    candles.c.timeframe == "1d",
                    candles.c.open_ts == base + timedelta(days=30),
                ))
        finally:
            await engine.dispose()

    async def restore():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                await connection.execute(delete(candles).where(
                    candles.c.symbol.in_(symbols),
                    candles.c.timeframe == "1d",
                    candles.c.open_ts.in_(stamps),
                ))
                if original:
                    await connection.execute(insert(candles), original)
        finally:
            await engine.dispose()

    try:
        asyncio.run(seed())
        payload = {
            "symbol": "BTCUSDT",
            "interval": "1d",
            "start_time": int(base.timestamp()),
            "end_time": int((base + timedelta(days=count)).timestamp()),
            "rotation": {
                "symbols": list(symbols),
                "feature": "momentum",
                "period": 2,
                "top_k": 1,
                "rebalance_bars": 5,
            },
        }
        response = client.post("/backtests", headers=headers, json=payload)
        assert response.status_code == 202, response.text
        run_id = response.json()["id"]
        test_runs.append(UUID(run_id))
        result = terminal_result(client, headers, run_id)
        assert result["status"] == "succeeded", result["error"]
        assert result["result"]["rotation"]["feature"] == "momentum"
        assert [row["symbol"] for row in result["result"]["portfolio"]["symbols"]] == list(symbols)
        assert result["result"]["robustness"] is not None

        composite_rotation = {
            **payload,
            "rotation": {
                "symbols": list(symbols),
                "feature": "composite",
                "composite": {
                    "components": [{"feature": "momentum", "period": 2}],
                    "weighting": "equal",
                    "ic_horizon": 5,
                },
                "top_k": 1,
                "rebalance_bars": 5,
            },
        }
        response = client.post("/backtests", headers=headers, json=composite_rotation)
        assert response.status_code == 202, response.text
        composite_rotation_id = response.json()["id"]
        test_runs.append(UUID(composite_rotation_id))
        composite_rotation_result = terminal_result(client, headers, composite_rotation_id)
        assert composite_rotation_result["status"] == "succeeded", composite_rotation_result["error"]
        assert composite_rotation_result["result"]["rotation"]["feature"] == "composite"
        assert composite_rotation_result["result"]["composite"]["mode"] == "cross_section"
        assert composite_rotation_result["result"]["robustness"] is not None

        single_coin = {
            key: value for key, value in payload.items() if key != "rotation"
        } | {
            "composite": {
                "score": {
                    "components": [{"feature": "momentum", "period": 2}],
                    "weighting": "equal",
                    "ic_horizon": 5,
                },
                "zscore_bars": 10,
                "entry": "0",
                "exit": "0",
            },
        }
        response = client.post("/backtests", headers=headers, json=single_coin)
        assert response.status_code == 202, response.text
        single_coin_id = response.json()["id"]
        test_runs.append(UUID(single_coin_id))
        single_coin_result = terminal_result(client, headers, single_coin_id)
        assert single_coin_result["status"] == "succeeded", single_coin_result["error"]
        assert single_coin_result["result"]["composite"]["mode"] == "time_series"
        assert single_coin_result["result"]["robustness"] is not None

        asyncio.run(remove_one_bar())
        gapped = client.post("/backtests", headers=headers, json=payload)
        assert gapped.status_code == 202, gapped.text
        gap_id = gapped.json()["id"]
        test_runs.append(UUID(gap_id))
        failed = terminal_result(client, headers, gap_id)
        assert (failed["status"], failed["error"]) == ("failed", "data_gap")
    finally:
        if seeded:
            asyncio.run(restore())


@requires_compose
def test_worker_reconciles_lost_jobs_without_api_read(test_runs):
    queued, running = uuid4(), uuid4()
    test_runs.extend([queued, running])

    async def insert_stale_runs(connection):
        now = datetime.now(timezone.utc)
        for rid, status, started in (
            (queued, "queued", None),
            (running, "running", now - timedelta(seconds=runs.RUN_TTL + 1)),
        ):
            await connection.execute(insert(backtests).values(
                id=rid, username=auth.admin_username(), status=status, started_at=started,
                created_at=now - timedelta(seconds=runs.QUEUE_TTL + 1),
                request=BacktestRequest().model_dump(mode="json"),
            ))

    async def expired_rows(connection):
        result = await connection.execute(select(backtests.c.status, backtests.c.error).where(
            backtests.c.id.in_([queued, running]),
        ))
        return result.all()

    database(insert_stale_runs)

    async def enqueue_reconcile():
        redis = await create_pool(
            runs.redis_settings(), job_serializer=runs.serialize_job, job_deserializer=json.loads,
        )
        try:
            return await redis.enqueue_job("reconcile")
        finally:
            await redis.aclose()

    assert asyncio.run(enqueue_reconcile()) is not None
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if database(expired_rows) == [("failed", "job_expired")] * 2:
            return
        sleep(0.5)
    pytest.fail("Worker did not reconcile lost/expired jobs")


@requires_compose
def test_stream_health_requires_auth_and_reports_lag_percentiles(client, headers):
    assert client.get("/ops/stream-health").status_code == 401
    response = client.get("/ops/stream-health", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["stream"] == "qt:candles:binance:spot"
    assert set(body["lag_seconds"]) == {"close_to_persisted", "relay", "consumer"}
    assert set(body["lag_seconds"]["relay"]) == {"p50", "p95", "p99", "samples"}
    assert set(body["series"]) == {"live", "backfilling", "gap", "stale", "not_live"}
    assert {"connected", "alive", "heartbeat_age_seconds"} <= set(body["collector"])


@requires_compose
def test_ops_alerts_requires_auth_and_reports_checks_and_alerts(client, headers):
    assert client.get("/ops/alerts").status_code == 401
    response = client.get("/ops/alerts", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"checked_at", "checks", "alerts"}
    # CI runs with market sync, worker cron and collector off: nothing is expected, nothing alerts.
    assert body["checks"] == [] and body["alerts"] == []


@requires_compose
def test_ops_deployment_requires_auth_and_reports_migration(client, headers):
    assert client.get("/ops/deployment").status_code == 401
    response = client.get("/ops/deployment", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"revision", "branch", "dirty", "deployed_at", "migration_revision"}
    assert body["migration_revision"]
    # Provenance fields depend on the image build environment; parsing is pinned separately below.
    assert body["revision"] is None or isinstance(body["revision"], str)
    assert body["dirty"] is None or isinstance(body["dirty"], bool)


@requires_compose
def test_ops_audit_log_requires_auth_filters_and_redacts(client, headers):
    assert client.get("/ops/audit-log").status_code == 401

    async def insert_rows(connection):
        ids = (await connection.execute(insert(audit_log).values([
            {
                "username": "admin",
                "action": "test.audit",
                "detail": {
                    "reason": "first",
                    "nested": {"apiKey": "not-a-real-key", "ok": 1},
                },
            },
            {
                "username": "admin",
                "action": "test.audit",
                "detail": {"reason": "second", "password": "not-a-real-password", "key_hint": "1234"},
            },
            {
                "username": "other-admin",
                "action": "test.audit",
                "detail": {"reason": "hidden"},
            },
        ]).returning(audit_log.c.id))).scalars().all()
        return ids

    ids = database(insert_rows)
    try:
        response = client.get("/ops/audit-log?limit=2&action=test.audit", headers=headers)
        assert response.status_code == 200
        entries = response.json()["entries"]
        assert len(entries) == 2
        visible_ids = sorted(ids)[:2]
        older_id, newer_id = visible_ids
        assert [entry["id"] for entry in entries] == [newer_id, older_id]
        newest = entries[0]
        assert newest["detail"]["reason"] == "second"
        assert newest["detail"]["password"] == "[redacted]"
        assert newest["detail"]["key_hint"] == "1234"
        assert entries[1]["detail"]["nested"]["apiKey"] == "[redacted]"
        assert entries[1]["detail"]["nested"]["ok"] == 1

        before = client.get(f"/ops/audit-log?limit=5&action=test.audit&before_id={newer_id}", headers=headers)
        assert [entry["id"] for entry in before.json()["entries"]] == [older_id]
        assert client.get("/ops/audit-log?limit=0", headers=headers).status_code == 422
    finally:
        async def remove_rows(connection):
            await connection.execute(delete(audit_log).where(audit_log.c.id.in_(ids)))

        database(remove_rows)


def test_audit_detail_redaction_normalizes_separator_and_key_aliases():
    from backend.main import redact_audit_detail

    detail = {
        "api.key": "not-a-real-key",
        "access-key": "not-a-real-key",
        "PRIVATE_KEY": "not-a-real-key",
        "session cookie": "not-a-real-cookie",
        "nested": {"clientCredential": "not-a-real-credential"},
        "\u043fassword": "not-a-real-password",
        "\uff50assword": "not-a-real-password",
        "key_hint": "1234",
        "reason": "visible",
    }

    redacted = redact_audit_detail(detail)
    assert redacted["api.key"] == "[redacted]"
    assert redacted["access-key"] == "[redacted]"
    assert redacted["PRIVATE_KEY"] == "[redacted]"
    assert redacted["session cookie"] == "[redacted]"
    assert redacted["nested"]["clientCredential"] == "[redacted]"
    assert redacted["\u043fassword"] == "[redacted]"
    assert redacted["\uff50assword"] == "[redacted]"
    assert redacted["key_hint"] == "1234"
    assert redacted["reason"] == "visible"


@requires_compose
def test_backend_deployment_intervention_is_deduped(monkeypatch):
    from backend import main

    async def record():
        engine = create_engine()
        try:
            return await main.record_deployment_intervention(engine)
        finally:
            await engine.dispose()

    for name in ("QT_DEPLOY_REVISION", "QT_DEPLOY_BRANCH", "QT_DEPLOY_DIRTY", "QT_DEPLOYED_AT"):
        monkeypatch.delenv(name, raising=False)

    async def latest_before(connection):
        return await connection.scalar(select(audit_log.c.id).where(
            audit_log.c.action == "deployment.backend",
        ).order_by(audit_log.c.id.desc()).limit(1))

    before = database(latest_before)
    before_id = before or 0

    async def rows_after(connection):
        return (await connection.execute(
            select(audit_log.c.id, audit_log.c.detail).where(
                audit_log.c.action == "deployment.backend",
                audit_log.c.id > before_id,
            ).order_by(audit_log.c.id)
        )).mappings().all()

    assert asyncio.run(record()) is False
    assert database(rows_after) == []

    monkeypatch.setenv("QT_DEPLOY_REVISION", "abc123")
    monkeypatch.setenv("QT_DEPLOY_BRANCH", "main")
    monkeypatch.setenv("QT_DEPLOY_DIRTY", "0")
    monkeypatch.setenv("QT_DEPLOYED_AT", "2026-12-23T00:00:00Z")

    try:
        assert asyncio.run(record()) is True
        rows = database(rows_after)
        assert len(rows) == 1
        first = rows[0]["detail"]
        assert first["revision"] == "abc123"
        assert first["branch"] == "main"
        assert first["dirty"] is False
        assert first["deployed_at"] == "2026-12-23T00:00:00+00:00"
        assert first["migration_revision"]
        assert first["evidence_window"] == "split_or_invalidate_per_ADR039"
        assert first["reason"] == "backend deployment provenance observed at API startup"

        assert asyncio.run(record()) is False
        assert len(database(rows_after)) == 1

        monkeypatch.setenv("QT_DEPLOY_BRANCH", "release/main")
        assert asyncio.run(record()) is True
        rows = database(rows_after)
        assert len(rows) == 2
        assert rows[1]["detail"]["branch"] == "release/main"
    finally:
        async def remove_rows(connection):
            await connection.execute(delete(audit_log).where(
                audit_log.c.action == "deployment.backend",
                audit_log.c.id > before_id,
            ))

        database(remove_rows)


def test_deployment_environment_parsing(monkeypatch):
    from backend import main

    monkeypatch.setenv("QT_DEPLOY_REVISION", "abc123")
    monkeypatch.setenv("QT_DEPLOY_DIRTY", "1")
    assert main.deployment_text("QT_DEPLOY_REVISION") == "abc123"
    assert main.deployment_bool("QT_DEPLOY_DIRTY") is True
    monkeypatch.setenv("QT_DEPLOY_REVISION", "unknown")
    monkeypatch.setenv("QT_DEPLOY_DIRTY", "not-a-bool")
    assert main.deployment_text("QT_DEPLOY_REVISION") is None
    assert main.deployment_bool("QT_DEPLOY_DIRTY") is None
    monkeypatch.setenv("QT_DEPLOYED_AT", "2026-12-23T00:00:00Z")
    assert main.deployment_datetime("QT_DEPLOYED_AT") == datetime(2026, 12, 23, tzinfo=timezone.utc)
    monkeypatch.setenv("QT_DEPLOYED_AT", "not-a-date")
    assert main.deployment_datetime("QT_DEPLOYED_AT") is None


def test_caddy_routes_public_api_v1_to_backend():
    caddyfile = (Path(__file__).resolve().parents[2] / "deploy" / "caddy" / "Caddyfile").read_text()
    assert "handle /api/v1/*" in caddyfile
    api_block = caddyfile.split("handle /api/v1/*", 1)[1].split("}", 1)[0]
    assert "reverse_proxy api:8000" in api_block
    assert "reverse_proxy web:3000" in caddyfile


def test_api_trusts_bff_and_caddy_forwarding_hops():
    compose = yaml.safe_load((Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text())
    trusted = compose["services"]["api"]["environment"]["QT_TRUSTED_PROXY_CIDRS"]
    assert "${QT_WEB_BFF_IP:-172.30.0.10}/32" in trusted
    assert "${QT_CADDY_BFF_IP:-172.30.0.11}/32" in trusted
