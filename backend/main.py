import json
import unicodedata
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from os import environ
from typing import Annotated
from uuid import UUID, uuid4

import httpx
from anyio import CapacityLimiter, WouldBlock
from arq import create_pool
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError
from sqlalchemy import insert, select, text
from sqlalchemy.exc import SQLAlchemyError

from . import auth, bot_capital, bots, credentials, events, exchange, execution_costs, history, knowledge, live, market, monitor, ops_health
from . import runs, streams, studies, trading
from . import training, training_store
from .database import audit_log, candles as candle_table, create_engine
from .login_throttle import HASH_CONCURRENCY, LoginThrottle
from .schemas import (
    BacktestInterval, ExecutionCosts, HistoryCoverage, PaperSymbol,
    Admin, BacktestDetail, BacktestList, BacktestRequest, BacktestRun,
    StudyDetail, StudyList, StudyRequest, StudyRun,
    Candle, CandleList, DepthLimit, LoginRequest, LoginResponse, MarketDepth, MarketInterval,
    MarketList, MarketTicker, MarketTrades, PaperOrderRequest, PaperOrderStatus, PaperTradeOrder,
    PaperTradeFillList, PaperTradeOrderList, PaperAccount, PaperRiskHaltStatus, PaperRiskSettingsUpdate, PaperRiskStatus,
    PaperBot, PaperBotCapitalReport, PaperBotCreate, PaperBotList, PaperBotEventList, BotMonitor,
    KnowledgeAnswer, KnowledgeAskRequest, KnowledgeQueryHistory, KnowledgeRecrawlResponse,
    KnowledgeSource, KnowledgeSourceCreate, KnowledgeSourceList, KnowledgeStatus, OpsAlerts, StreamHealth, DeploymentStatus, AuditLogList,
    GlobalHaltStatus, LiveAccount, LiveActivity, LiveHaltStatus, LiveOrder, LiveOrderList, LiveOrderRequest,
    LiveCredentialsUpdate, LiveRiskSettingsUpdate, LiveRiskStatus, LiveStatus, ReconciliationBreak, ReconciliationBreakList,
    TradingControls, PasswordConfirmation, PaperBotStatusRequest,
)
from .synthetic import candle_series, decimal_text
from .training_schemas import TrainingLessons, TrainingOverview
from quanttrading.engine import ACCOUNTING


@asynccontextmanager
async def lifespan(app: FastAPI):
    auth.admin_username()
    auth.signing_key()
    exchange.mode()
    app.state.login_throttle = LoginThrottle.from_env()
    app.state.login_capacity = CapacityLimiter(HASH_CONCURRENCY)
    engine = app.state.engine = create_engine()
    await record_deployment_intervention(engine)
    market_client = app.state.market_client = httpx.AsyncClient(timeout=5.0)
    credentials.master_key()
    app.state.accounts = credentials.Accounts(engine, market_client)
    try:
        redis = app.state.redis = await create_pool(
            runs.redis_settings(), job_serializer=runs.serialize_job, job_deserializer=json.loads,
        )
        try:
            yield
        finally:
            await redis.aclose()
    finally:
        await market_client.aclose()
        await engine.dispose()


app = FastAPI(
    title="QuantTrading Private API",
    version="0.1.0",
    description="Server-only API for public Binance Spot market data, historical Binance Spot coin backtests, and virtual paper trading.",
    lifespan=lifespan,
    docs_url="/docs" if environ.get("QT_API_DOCS") == "1" else None,
    redoc_url="/redoc" if environ.get("QT_API_DOCS") == "1" else None,
    openapi_url="/openapi.json" if environ.get("QT_API_DOCS") == "1" else None,
)
router = APIRouter(prefix="/api/v1")
bearer = HTTPBearer(bearerFormat="JWT", auto_error=False)
UNAUTHORIZED = {401: {"description": "Invalid credentials or expired, revoked, or missing session"}}
NOT_FOUND = {404: {"description": "Resource not found"}}
MARKET_UNAVAILABLE = {503: {"description": "Public market data unavailable"}}
LOGIN_RESPONSES = UNAUTHORIZED | {
    429: {
        "description": "Login rate limit exceeded",
        "headers": {"Retry-After": {
            "description": "Seconds until the rate-limit window resets",
            "schema": {"type": "integer", "minimum": 1},
        }},
        "content": {"application/json": {"example": {"detail": "Too many login attempts"}}},
    },
    503: {"description": "Login temporarily unavailable"},
}


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _error: RequestValidationError) -> JSONResponse:
    rotation_errors = [
        {key: error[key] for key in ("loc", "msg", "type")}
        for error in _error.errors() if error["type"] == "rotation_bot_request"
    ]
    return JSONResponse(
        status_code=422,
        content={"detail": rotation_errors or [{"loc": [], "msg": "Invalid request", "type": "invalid_request"}]},
    )


@app.get("/healthz", include_in_schema=False)
async def health(request: Request):
    async with request.app.state.engine.connect() as connection:
        await connection.execute(text("SELECT 1 FROM admins LIMIT 1"))
    await request.app.state.redis.ping()
    return {"status": "ok"}


def unauthorized():
    return HTTPException(401, detail="Invalid credentials or session", headers={"WWW-Authenticate": "Bearer"})


async def session(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> auth.Session:
    current = await auth.authenticate(request.app.state.engine, credentials.credentials) if credentials else None
    if current is None:
        raise unauthorized()
    return current


CurrentAdmin = Annotated[auth.Session, Depends(session)]


@router.post("/auth/login", tags=["auth"], responses=LOGIN_RESPONSES)
async def login(body: LoginRequest, request: Request, response: Response) -> LoginResponse:
    state = request.app.state
    try:
        retry_after = await state.login_throttle.retry_after(state.redis, request)
    except (RedisError, OSError):
        raise HTTPException(503, detail="Login temporarily unavailable") from None
    if retry_after:
        raise HTTPException(429, detail="Too many login attempts", headers={
            "Retry-After": str(retry_after), "Cache-Control": "no-store",
        })
    try:
        state.login_capacity.acquire_nowait()
    except WouldBlock:
        raise HTTPException(503, detail="Login temporarily unavailable") from None
    try:
        issued = await auth.issue_session(state.engine, body.username, body.password.get_secret_value())
    finally:
        state.login_capacity.release()
    if issued is None:
        raise unauthorized()
    response.headers["Cache-Control"] = "no-store"
    return issued


@router.post("/auth/logout", tags=["auth"], status_code=204, responses=UNAUTHORIZED)
async def logout(request: Request, admin: CurrentAdmin) -> Response:
    await auth.revoke_session(request.app.state.engine, admin.id)
    return Response(status_code=204)


@router.get("/auth/me", tags=["auth"], responses=UNAUTHORIZED)
async def me(admin: CurrentAdmin) -> Admin:
    return admin.admin


@router.get("/candles", tags=["candles"], responses=UNAUTHORIZED | NOT_FOUND)
async def candles(
    request: Request,
    _admin: CurrentAdmin,
    symbol: Annotated[str, Query(pattern=r"^[A-Z0-9._-]{1,16}$")] = "SYNTH",
    interval: MarketInterval = "15m",
    limit: Annotated[int, Query(ge=1, le=10000)] = 200,
    end: Annotated[
        int | None,
        Query(ge=0, le=253402300799, description="UTC Unix seconds"),
    ] = None,
    start: Annotated[
        int | None,
        Query(ge=0, le=253402300799, description="UTC Unix seconds"),
    ] = None,
) -> CandleList:
    if symbol != "SYNTH" and symbol not in market.SYMBOLS:
        raise HTTPException(404, detail="Candle series not found")
    if symbol == "SYNTH" and interval not in ("15m", "1d"):
        raise HTTPException(404, detail="Candle series not found")
    query = candle_series(symbol, interval, include_open=symbol != "SYNTH")
    if end is not None:
        query = query.where(
            candle_table.c.open_ts <= datetime.fromtimestamp(end, timezone.utc),
            candle_table.c.is_closed.is_(True),
        )
    if start is not None:
        query = query.where(candle_table.c.open_ts >= datetime.fromtimestamp(start, timezone.utc))
    query = query.order_by(candle_table.c.open_ts.desc()).limit(limit)
    async with request.app.state.engine.connect() as connection:
        rows = (await connection.execute(query)).all()
    if not rows:
        raise HTTPException(404, detail="Candle series not found")
    return CandleList(symbol=symbol, interval=interval, candles=[
        Candle(
            time=int(row.open_ts.timestamp()), open=decimal_text(row.open), high=decimal_text(row.high),
            low=decimal_text(row.low), close=decimal_text(row.close), volume=decimal_text(row.volume),
        )
        for row in reversed(rows)
    ])


@router.get("/candles/coverage", tags=["candles"], responses=UNAUTHORIZED | NOT_FOUND)
async def candle_coverage(
    request: Request,
    _admin: CurrentAdmin,
    symbol: PaperSymbol,
    interval: BacktestInterval,
) -> HistoryCoverage:
    """Stored closed history of a coin series, for choosing a backtest date range."""
    async with request.app.state.engine.connect() as connection:
        found = await history.coverage(connection, symbol, interval)
    if found is None:
        raise HTTPException(404, detail="Candle series not found")
    return HistoryCoverage(**found)


def _live_market_data(request: Request, kind: str, symbol: str, limit: int | None = None):
    if symbol not in market.SYMBOLS:
        raise HTTPException(404, detail="Market not found")
    return market.live_market_data(
        request.app.state.market_client,
        request.app.state.redis,
        kind,
        symbol,
        limit,
    )


@router.get(
    "/markets/{symbol}/depth",
    tags=["markets"],
    responses=UNAUTHORIZED | NOT_FOUND | MARKET_UNAVAILABLE,
)
async def market_depth(
    symbol: str,
    request: Request,
    _admin: CurrentAdmin,
    limit: DepthLimit = 20,
) -> MarketDepth:
    if limit not in (5, 10, 20, 50):
        raise HTTPException(422, detail="Invalid depth limit")
    try:
        return await _live_market_data(request, "depth", symbol, limit)
    except market.MarketDataUnavailable:
        raise HTTPException(503, detail="market_data_unavailable") from None


@router.get(
    "/markets/{symbol}/trades",
    tags=["markets"],
    responses=UNAUTHORIZED | NOT_FOUND | MARKET_UNAVAILABLE,
)
async def market_trades(
    symbol: str,
    request: Request,
    _admin: CurrentAdmin,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> MarketTrades:
    try:
        return await _live_market_data(request, "trades", symbol, limit)
    except market.MarketDataUnavailable:
        raise HTTPException(503, detail="market_data_unavailable") from None


@router.get(
    "/markets/{symbol}/ticker",
    tags=["markets"],
    responses=UNAUTHORIZED | NOT_FOUND | MARKET_UNAVAILABLE,
)
async def market_ticker(
    symbol: str,
    request: Request,
    _admin: CurrentAdmin,
) -> MarketTicker:
    try:
        return await _live_market_data(request, "ticker", symbol)
    except market.MarketDataUnavailable:
        raise HTTPException(503, detail="market_data_unavailable") from None


@router.get("/markets", tags=["markets"], responses=UNAUTHORIZED)
async def list_markets(request: Request, _admin: CurrentAdmin) -> MarketList:
    markets = []
    async with request.app.state.engine.connect() as connection:
        for symbol in market.SYMBOLS:
            latest = (await connection.execute(
                select(candle_table.c.close, candle_table.c.open_ts).where(
                    candle_table.c.exchange == market.EXCHANGE,
                    candle_table.c.market == market.MARKET,
                    candle_table.c.symbol == symbol,
                    candle_table.c.timeframe == "15m",
                ).order_by(candle_table.c.open_ts.desc()).limit(1)
            )).first()
            latest_1m_price = (await connection.execute(
                select(candle_table.c.close).where(
                    candle_table.c.exchange == market.EXCHANGE,
                    candle_table.c.market == market.MARKET,
                    candle_table.c.symbol == symbol,
                    candle_table.c.timeframe == "1m",
                ).order_by(candle_table.c.open_ts.desc()).limit(1)
            )).scalar_one_or_none()
            last_price = latest_1m_price if latest_1m_price is not None else latest.close if latest else None
            previous = None
            if latest is not None:
                previous = (await connection.execute(
                    select(candle_table.c.open).where(
                        candle_table.c.exchange == market.EXCHANGE,
                        candle_table.c.market == market.MARKET,
                        candle_table.c.symbol == symbol,
                        candle_table.c.timeframe == "15m",
                        candle_table.c.open_ts == latest.open_ts - timedelta(hours=24),
                    )
                )).scalar_one_or_none()
            change = None
            if last_price is not None and previous is not None and previous != 0:
                with localcontext(ACCOUNTING):
                    change = ((last_price - previous) / previous * Decimal("100")).quantize(Decimal("0.00000001"))
            markets.append({
                "symbol": symbol,
                "base_asset": market.base_asset(symbol),
                "quote_asset": market.QUOTE_ASSET,
                "last_price": decimal_text(last_price) if last_price is not None else None,
                "change_24h_pct": decimal_text(change) if change is not None else None,
                "last_time": int(latest.open_ts.timestamp()) if latest else None,
            })
    return MarketList(markets=markets)


@router.get("/paper/account", tags=["paper"], responses=UNAUTHORIZED)
async def paper_account(request: Request, admin: CurrentAdmin) -> PaperAccount:
    return await trading.get_account(request.app.state.engine, admin.admin.username)


@router.get("/paper/execution-costs", tags=["paper"], responses=UNAUTHORIZED)
async def paper_execution_costs(
    request: Request,
    admin: CurrentAdmin,
    lookback_days: Annotated[int, Query(ge=1, le=365)] = 90,
) -> ExecutionCosts:
    return await execution_costs.execution_costs(
        request.app.state.engine, admin.admin.username, lookback_days,
    )


@router.get("/paper/risk", tags=["paper"], responses=UNAUTHORIZED)
async def paper_risk(request: Request, admin: CurrentAdmin) -> PaperRiskStatus:
    return await trading.get_risk_status(request.app.state.engine, admin.admin.username)


@router.put("/paper/risk", tags=["paper"], responses=UNAUTHORIZED)
async def update_paper_risk(
    body: PaperRiskSettingsUpdate, request: Request, admin: CurrentAdmin,
) -> PaperRiskStatus:
    return await trading.update_risk_settings(request.app.state.engine, admin.admin.username, body)


@router.post("/paper/risk/halt", tags=["paper"], responses=UNAUTHORIZED)
async def halt_paper_risk(request: Request, admin: CurrentAdmin) -> PaperRiskHaltStatus:
    return await trading.halt_paper_trading(request.app.state.engine, admin.admin.username)


@router.post("/paper/risk/resume", tags=["paper"], responses=UNAUTHORIZED)
async def resume_paper_risk(request: Request, admin: CurrentAdmin) -> PaperRiskStatus:
    return await trading.resume_paper_trading(request.app.state.engine, admin.admin.username)


@router.get("/paper/bots", tags=["paper"], responses=UNAUTHORIZED)
async def list_paper_bots(request: Request, admin: CurrentAdmin) -> PaperBotList:
    return PaperBotList(bots=await bots.list_bots(request.app.state.engine, admin.admin.username))


@router.get("/paper/bots/capital", tags=["paper"], responses=UNAUTHORIZED)
async def paper_bot_capital(request: Request, admin: CurrentAdmin) -> PaperBotCapitalReport:
    return await bot_capital.capital_report(request.app.state.engine, admin.admin.username)


@router.post(
    "/paper/bots", tags=["paper"], status_code=201,
    responses=UNAUTHORIZED | {
        403: {"description": "Creating a live bot requires password confirmation"},
        429: {"description": "Password confirmation is rate-limited"},
    },
)
async def create_paper_bot(body: PaperBotCreate, request: Request, admin: CurrentAdmin) -> PaperBot:
    return await bots.create_bot(
        request.app.state.engine, admin.admin.username, body, redis=request.app.state.redis,
    )


@router.post(
    "/paper/bots/{id}/start", tags=["paper"],
    responses=UNAUTHORIZED | NOT_FOUND | {
        403: {"description": "Starting a live bot requires password confirmation"},
        429: {"description": "Password confirmation is rate-limited"},
    },
)
async def start_paper_bot(
    id: UUID, request: Request, admin: CurrentAdmin, body: PaperBotStatusRequest | None = None,
) -> PaperBot:
    return await bots.set_bot_status(
        request.app.state.engine, admin.admin.username, id, "running",
        redis=request.app.state.redis, password=body.password if body else None,
        research_run_id=body.research_run_id if body else None,
    )


@router.post("/paper/bots/{id}/stop", tags=["paper"], responses=UNAUTHORIZED | NOT_FOUND)
async def stop_paper_bot(
    id: UUID, request: Request, admin: CurrentAdmin, body: PaperBotStatusRequest | None = None,
) -> PaperBot:
    return await bots.set_bot_status(
        request.app.state.engine, admin.admin.username, id, "stopped",
        redis=request.app.state.redis, password=body.password if body else None,
    )


@router.delete("/paper/bots/{id}", tags=["paper"], status_code=204, responses=UNAUTHORIZED | NOT_FOUND)
async def delete_paper_bot(id: UUID, request: Request, admin: CurrentAdmin) -> Response:
    await bots.remove_bot(request.app.state.engine, admin.admin.username, id, await _exchange(request, admin))
    return Response(status_code=204)


@router.get("/paper/bots/{id}/events", tags=["paper"], responses=UNAUTHORIZED | NOT_FOUND)
async def paper_bot_events(
    id: UUID, request: Request, admin: CurrentAdmin,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaperBotEventList:
    return await bots.list_events(request.app.state.engine, admin.admin.username, id, limit)


@router.get("/paper/bots/{id}/monitor", tags=["paper"], responses=UNAUTHORIZED | NOT_FOUND)
async def paper_bot_monitor(id: UUID, request: Request, admin: CurrentAdmin) -> BotMonitor:
    return await monitor.bot_monitor(request.app.state.engine, admin.admin.username, id)


@router.post(
    "/paper/orders",
    tags=["paper"],
    status_code=201,
    responses=UNAUTHORIZED | {
        409: {
            "description": "Insufficient balance or paper risk limit reached",
            "content": {"application/json": {"schema": {
                "type": "object",
                "properties": {"detail": {"type": "string", "enum": [
                    "insufficient_balance", "risk_halted", "risk_order_notional",
                    "risk_daily_loss", "risk_position_limit",
                ]}},
                "required": ["detail"],
            }}},
        },
        422: {
            "description": "Validation error or minimum notional violation",
            "content": {"application/json": {"schema": {"anyOf": [
                {"$ref": "#/components/schemas/HTTPValidationError"},
                {
                    "title": "PaperOrderError",
                    "type": "object",
                    "properties": {"detail": {"type": "string"}},
                    "required": ["detail"],
                },
            ]}}},
        },
    },
)
async def create_paper_order(
    body: PaperOrderRequest,
    request: Request,
    admin: CurrentAdmin,
) -> PaperTradeOrder:
    return await trading.create_order(
        request.app.state.engine, admin.admin.username, body,
        trading.Books(request.app.state.redis, request.app.state.market_client),
    )


@router.get("/paper/orders", tags=["paper"], responses=UNAUTHORIZED)
async def list_paper_orders(
    request: Request,
    admin: CurrentAdmin,
    status: PaperOrderStatus | None = None,
    symbol: PaperSymbol | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PaperTradeOrderList:
    return await trading.list_orders(
        request.app.state.engine,
        admin.admin.username,
        status=status,
        symbol=symbol,
        limit=limit,
    )


@router.post(
    "/paper/orders/{id}/cancel",
    tags=["paper"],
    responses=UNAUTHORIZED | NOT_FOUND | {409: {"description": "Order is not open"}},
)
async def cancel_paper_order(id: UUID, request: Request, admin: CurrentAdmin) -> PaperTradeOrder:
    return await trading.cancel_order(request.app.state.engine, admin.admin.username, id)


@router.get("/paper/orders/{id}/fills", tags=["paper"], responses=UNAUTHORIZED | NOT_FOUND)
async def list_paper_order_fills(id: UUID, request: Request, admin: CurrentAdmin) -> PaperTradeFillList:
    return await trading.list_fills(request.app.state.engine, admin.admin.username, id)


LIVE_BLOCKED = UNAUTHORIZED | {
    409: {"description": "Exchange mode is paper, a halt is active, or a risk limit refused the order"},
    429: {"description": "Order rate limit exceeded"},
    503: {"description": "Exchange, credentials or rate limiter unavailable"},
}


@router.get("/live/status", tags=["live"], responses=UNAUTHORIZED)
async def live_status(request: Request, admin: CurrentAdmin) -> LiveStatus:
    return await live.get_status(request.app.state.engine, admin.admin.username)


async def _exchange(request: Request, admin):
    """The caller's exchange account: their own stored key, else the shared one."""
    return await request.app.state.accounts.adapter(admin.admin.username)


@router.put(
    "/live/credentials", tags=["live"],
    responses=LIVE_BLOCKED | {
        403: {"description": "Storing a key needs the account password"},
        422: {"description": "The sandbox refused the key (`credentials_rejected`) or the body is invalid"},
    },
)
async def update_live_credentials(body: LiveCredentialsUpdate, request: Request, admin: CurrentAdmin) -> LiveStatus:
    """Store the caller's own sandbox API key, encrypted. Refused while the caller has open exchange orders."""
    return await live.set_credentials(
        request.app.state.engine, request.app.state.redis, request.app.state.market_client,
        admin.admin.username, body,
    )


@router.delete("/live/credentials", tags=["live"], responses=LIVE_BLOCKED)
async def delete_live_credentials(request: Request, admin: CurrentAdmin) -> LiveStatus:
    return await live.delete_credentials(request.app.state.engine, admin.admin.username)


@router.get("/live/risk", tags=["live"], responses=UNAUTHORIZED)
async def live_risk(request: Request, admin: CurrentAdmin) -> LiveRiskStatus:
    return await live.get_risk(request.app.state.engine, admin.admin.username)


@router.put(
    "/live/risk", tags=["live"],
    responses=UNAUTHORIZED | {
        403: {"description": "Enabling exchange orders needs the account password"},
        429: {"description": "Too many password confirmations"},
    },
)
async def update_live_risk(body: LiveRiskSettingsUpdate, request: Request, admin: CurrentAdmin) -> LiveRiskStatus:
    return await live.update_risk(request.app.state.engine, request.app.state.redis, admin.admin.username, body)


@router.post("/live/risk/halt", tags=["live"], responses=UNAUTHORIZED)
async def halt_live_risk(request: Request, admin: CurrentAdmin) -> LiveHaltStatus:
    return await live.halt_user(
        request.app.state.engine, await _exchange(request, admin), admin.admin.username,
    )


@router.post(
    "/live/risk/resume", tags=["live"],
    responses=UNAUTHORIZED | {
        403: {"description": "Password confirmation required"},
        409: {"description": "Unresolved reconciliation breaks"},
        429: {"description": "Too many password confirmations"},
    },
)
async def resume_live_risk(
    request: Request, admin: CurrentAdmin, body: PasswordConfirmation | None = None,
) -> LiveRiskStatus:
    return await live.resume_user(
        request.app.state.engine, request.app.state.redis, admin.admin.username,
        body.password if body else None,
    )


@router.get("/live/account", tags=["live"], responses=LIVE_BLOCKED)
async def live_account(request: Request, admin: CurrentAdmin) -> LiveAccount:
    return await live.get_account(request.app.state.engine, await _exchange(request, admin))


@router.post("/live/orders", tags=["live"], status_code=201, responses=LIVE_BLOCKED)
async def create_live_order(body: LiveOrderRequest, request: Request, admin: CurrentAdmin) -> LiveOrder:
    adapter = live.require_adapter(await _exchange(request, admin))
    await live.admit(request.app.state.redis, admin.admin.username)
    return await live.place_order(
        request.app.state.engine, adapter, admin.admin.username, body, order_id=body.client_request_id,
    )


@router.get("/live/orders", tags=["live"], responses=UNAUTHORIZED)
async def list_live_orders(
    request: Request, admin: CurrentAdmin, limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> LiveOrderList:
    return await live.list_orders(request.app.state.engine, admin.admin.username, limit=limit)


@router.get("/live/activity", tags=["live"], responses=UNAUTHORIZED)
async def live_activity(
    request: Request, admin: CurrentAdmin, symbol: Annotated[str, Query(pattern=r"^[A-Z0-9]{2,32}$")],
) -> LiveActivity:
    return await live.sandbox_activity(request.app.state.engine, admin.admin.username, symbol)


@router.post("/live/orders/{id}/cancel", tags=["live"], responses=LIVE_BLOCKED | NOT_FOUND)
async def cancel_live_order(id: UUID, request: Request, admin: CurrentAdmin) -> LiveOrder:
    adapter = live.require_adapter(await _exchange(request, admin))
    await live.admit(request.app.state.redis, admin.admin.username)
    return await live.cancel_order(
        request.app.state.engine, adapter, admin.admin.username, id,
    )


@router.get("/live/reconciliation", tags=["live"], responses=UNAUTHORIZED)
async def live_reconciliation(request: Request, _admin: CurrentAdmin) -> ReconciliationBreakList:
    return await live.list_breaks(request.app.state.engine)


@router.post("/live/reconciliation/{id}/resolve", tags=["live"], responses=UNAUTHORIZED | NOT_FOUND)
async def resolve_live_break(id: UUID, request: Request, admin: CurrentAdmin) -> ReconciliationBreak:
    return await live.resolve_break(request.app.state.engine, admin.admin.username, id)


@router.post("/ops/trading-halt", tags=["ops"], responses=UNAUTHORIZED)
async def halt_all_trading(request: Request, admin: CurrentAdmin) -> GlobalHaltStatus:
    return await live.halt_global(request.app.state.engine, request.app.state.accounts, admin.admin.username)


@router.post(
    "/ops/trading-resume", tags=["ops"],
    responses=UNAUTHORIZED | {
        403: {"description": "Password confirmation required"},
        409: {"description": "Unresolved reconciliation breaks"},
        429: {"description": "Too many password confirmations"},
    },
)
async def resume_all_trading(
    request: Request, admin: CurrentAdmin, body: PasswordConfirmation | None = None,
) -> TradingControls:
    return await live.resume_global(
        request.app.state.engine, request.app.state.redis, admin.admin.username,
        body.password if body else None,
    )


@router.post(
    "/backtests",
    tags=["backtests"],
    status_code=202,
    responses=UNAUTHORIZED | {503: {"description": "Backtest queue unavailable"}},
)
async def create_backtest(body: BacktestRequest, request: Request, admin: CurrentAdmin) -> BacktestRun:
    engine = request.app.state.engine
    run = await runs.create_run(engine, uuid4(), admin.admin.username, body)
    try:
        await runs.enqueue_run(request.app.state.redis, run.id)
    except (RedisError, OSError):
        try:
            await runs.fail_queued(engine, run.id, "queue_unavailable")
        except SQLAlchemyError:
            pass
        raise HTTPException(503, detail="Backtest queue unavailable") from None
    return run


@router.get("/backtests", tags=["backtests"], responses=UNAUTHORIZED)
async def list_backtests(
    request: Request,
    admin: CurrentAdmin,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> BacktestList:
    return await runs.list_runs(request.app.state.engine, admin.admin.username, limit)


@router.get("/backtests/{id}", tags=["backtests"], responses=UNAUTHORIZED | NOT_FOUND)
async def get_backtest(id: UUID, request: Request, admin: CurrentAdmin) -> BacktestDetail:
    result = await runs.get_run(request.app.state.engine, admin.admin.username, id)
    if result is None:
        raise HTTPException(404, detail="Backtest run not found")
    return result


@router.post(
    "/studies",
    tags=["studies"],
    status_code=202,
    responses=UNAUTHORIZED | {503: {"description": "Study queue unavailable"}},
)
async def create_study(body: StudyRequest, request: Request, admin: CurrentAdmin) -> StudyRun:
    engine = request.app.state.engine
    study = await studies.create_study(engine, uuid4(), admin.admin.username, body)
    try:
        await studies.enqueue_study(request.app.state.redis, study.id)
    except (RedisError, OSError):
        try:
            await studies.fail_queued(engine, study.id, "queue_unavailable")
        except SQLAlchemyError:
            pass
        raise HTTPException(503, detail="Study queue unavailable") from None
    return study


@router.get("/studies", tags=["studies"], responses=UNAUTHORIZED)
async def list_studies(
    request: Request,
    admin: CurrentAdmin,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> StudyList:
    return await studies.list_studies(request.app.state.engine, admin.admin.username, limit)


@router.get("/studies/{id}", tags=["studies"], responses=UNAUTHORIZED | NOT_FOUND)
async def get_study(id: UUID, request: Request, admin: CurrentAdmin) -> StudyDetail:
    result = await studies.get_study(request.app.state.engine, admin.admin.username, id)
    if result is None:
        raise HTTPException(404, detail="Study not found")
    return result


@router.get("/training/status", tags=["training"], responses=UNAUTHORIZED)
async def training_status(
    request: Request, _admin: CurrentAdmin, symbol: Annotated[str | None, Query(pattern=r"^[A-Z0-9]{2,32}$")] = None,
) -> TrainingOverview:
    sandbox = training.current_sandbox()
    return TrainingOverview(**await training_store.overview(
        request.app.state.engine, sandbox, training.enabled(), bool(sandbox and exchange.credentials()), symbol=symbol,
    ))


@router.get("/training/lessons", tags=["training"], responses=UNAUTHORIZED)
async def training_lessons(
    request: Request, _admin: CurrentAdmin, limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TrainingLessons:
    return TrainingLessons(lessons=await training_store.lessons(
        request.app.state.engine, training.current_sandbox(), limit, offset,
    ))


@router.get("/knowledge/sources", tags=["knowledge"], responses=UNAUTHORIZED)
async def list_knowledge_sources(request: Request, _admin: CurrentAdmin) -> KnowledgeSourceList:
    return KnowledgeSourceList(sources=await knowledge.list_sources(request.app.state.engine))


@router.post(
    "/knowledge/sources",
    tags=["knowledge"],
    status_code=201,
    responses=UNAUTHORIZED | {409: {"description": "Source already exists or source limit reached"},
                              503: {"description": "Firecrawl or queue unavailable"}},
)
async def add_knowledge_source(
    body: KnowledgeSourceCreate, request: Request, admin: CurrentAdmin,
) -> KnowledgeSource:
    source = await knowledge.add_source(
        request.app.state.engine,
        request.app.state.redis,
        admin.admin.username,
        body.url,
    )
    return KnowledgeSource.model_validate(source)


@router.post(
    "/knowledge/sources/{id}/recrawl",
    tags=["knowledge"],
    status_code=202,
    responses=UNAUTHORIZED | NOT_FOUND | {503: {"description": "Firecrawl or queue unavailable"}},
)
async def recrawl_knowledge_source(
    id: UUID, request: Request, _admin: CurrentAdmin,
) -> KnowledgeRecrawlResponse:
    if not await knowledge.recrawl_source(request.app.state.engine, request.app.state.redis, id):
        raise HTTPException(404, detail="Knowledge source not found")
    return KnowledgeRecrawlResponse()


@router.delete(
    "/knowledge/sources/{id}",
    tags=["knowledge"],
    status_code=204,
    responses=UNAUTHORIZED | NOT_FOUND,
)
async def delete_knowledge_source(id: UUID, request: Request, _admin: CurrentAdmin) -> Response:
    if not await knowledge.delete_source(request.app.state.engine, id):
        raise HTTPException(404, detail="Knowledge source not found")
    return Response(status_code=204)


@router.post("/knowledge/ask", tags=["knowledge"], responses=UNAUTHORIZED | {429: {"description": "Ask rate limit exceeded"}, 503: {"description": "Vertex AI unavailable"}})
async def ask_knowledge(body: KnowledgeAskRequest, request: Request, admin: CurrentAdmin) -> KnowledgeAnswer:
    return await knowledge.ask(
        request.app.state.engine,
        request.app.state.redis,
        admin.admin.username,
        body.question,
    )


@router.get("/knowledge/queries", tags=["knowledge"], responses=UNAUTHORIZED)
async def list_knowledge_queries(
    request: Request,
    admin: CurrentAdmin,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> KnowledgeQueryHistory:
    return KnowledgeQueryHistory(
        queries=await knowledge.list_queries(request.app.state.engine, admin.admin.username, limit)
    )


@router.get("/knowledge/status", tags=["knowledge"], responses=UNAUTHORIZED)
async def knowledge_service_status(request: Request, _admin: CurrentAdmin) -> KnowledgeStatus:
    return KnowledgeStatus.model_validate(await knowledge.knowledge_status(request.app.state.engine))


@router.get("/ops/stream-health", tags=["ops"], responses=UNAUTHORIZED)
async def stream_health(request: Request, _admin: CurrentAdmin) -> StreamHealth:
    """Relay and consumer lag (p50/p95/p99), series gap state and Redis backlog of the exchange stream."""
    return StreamHealth.model_validate(await streams.stream_health(
        request.app.state.engine, request.app.state.redis,
        max_entries=int(environ.get("QT_STREAM_MAX_ENTRIES", 100_000)),
    ))


@router.get("/ops/alerts", tags=["ops"], responses=UNAUTHORIZED)
async def ops_alerts(request: Request, admin: CurrentAdmin) -> OpsAlerts:
    """Collector, worker and backup heartbeats, candle freshness and bot decisions: live checks and recorded alerts."""
    return OpsAlerts.model_validate(await ops_health.report(
        request.app.state.engine, request.app.state.redis, admin.admin.username))


def deployment_text(name: str) -> str | None:
    value = environ.get(name, "").strip()
    return None if not value or value == "unknown" else value


def deployment_bool(name: str) -> bool | None:
    value = environ.get(name, "").strip().lower()
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    return None


def deployment_datetime(name: str) -> datetime | None:
    value = deployment_text(name)
    if value is None:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


DEPLOYMENT_AUDIT_LOCK_KEY = 73039001


def _deployment_provenance() -> dict[str, object]:
    deployed_at = deployment_datetime("QT_DEPLOYED_AT")
    return {
        "revision": deployment_text("QT_DEPLOY_REVISION"),
        "branch": deployment_text("QT_DEPLOY_BRANCH"),
        "dirty": deployment_bool("QT_DEPLOY_DIRTY"),
        "deployed_at": deployed_at.isoformat() if deployed_at is not None else None,
    }


async def record_deployment_intervention(engine) -> bool:
    """Append one deduplicated audit row for the currently observed backend deployment."""
    provenance = _deployment_provenance()
    if all(value is None for value in provenance.values()):
        return False
    async with engine.begin() as connection:
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": DEPLOYMENT_AUDIT_LOCK_KEY},
        )
        migration_revision = await connection.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))
        detail = {
            **provenance,
            "migration_revision": migration_revision,
            "evidence_window": "split_or_invalidate_per_ADR039",
            "reason": "backend deployment provenance observed at API startup",
        }
        latest = await connection.scalar(
            select(audit_log.c.detail)
            .where(audit_log.c.action == "deployment.backend")
            .order_by(audit_log.c.id.desc())
            .limit(1)
        )
        if latest == detail:
            return False
        await connection.execute(insert(audit_log).values(
            username="system",
            action="deployment.backend",
            detail=detail,
        ))
        return True


@router.get("/ops/deployment", tags=["ops"], responses=UNAUTHORIZED)
async def deployment_status(request: Request, _admin: CurrentAdmin) -> DeploymentStatus:
    """Deploy-time source revision plus the live database migration revision."""
    async with request.app.state.engine.connect() as connection:
        migration_revision = await connection.scalar(text("SELECT version_num FROM alembic_version LIMIT 1"))
    return DeploymentStatus(
        revision=deployment_text("QT_DEPLOY_REVISION"),
        branch=deployment_text("QT_DEPLOY_BRANCH"),
        dirty=deployment_bool("QT_DEPLOY_DIRTY"),
        deployed_at=deployment_datetime("QT_DEPLOYED_AT"),
        migration_revision=migration_revision,
    )


SENSITIVE_AUDIT_KEY_PARTS = (
    "password", "passphrase", "secret", "token", "apikey", "accesskey",
    "privatekey", "session", "cookie", "credential",
)


def redact_audit_detail(value):
    if isinstance(value, dict):
        redacted = {}
        for key, item in value.items():
            normalized_key = unicodedata.normalize("NFKC", str(key)).casefold()
            normalized = "".join(
                character for character in normalized_key if character.isalnum())
            if not normalized_key.isascii() or any(
                part in normalized for part in SENSITIVE_AUDIT_KEY_PARTS
            ):
                redacted[key] = "[redacted]"
            else:
                redacted[key] = redact_audit_detail(item)
        return redacted
    if isinstance(value, list):
        return [redact_audit_detail(item) for item in value]
    return value


@router.get("/ops/audit-log", tags=["ops"], responses=UNAUTHORIZED)
async def ops_audit_log(
    request: Request,
    admin: CurrentAdmin,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    action: Annotated[str | None, Query(pattern=r"^[a-z0-9_.-]{1,48}$")] = None,
) -> AuditLogList:
    """Newest audit rows, redacting sensitive-looking or non-ASCII detail keys defensively."""
    query = (
        select(audit_log.c.id, audit_log.c.username, audit_log.c.action, audit_log.c.detail, audit_log.c.created_at)
        .order_by(audit_log.c.id.desc())
        .limit(limit)
    )
    query = query.where(audit_log.c.username.in_((admin.admin.username, "system")))
    if before_id is not None:
        query = query.where(audit_log.c.id < before_id)
    if action is not None:
        query = query.where(audit_log.c.action == action)
    async with request.app.state.engine.connect() as connection:
        rows = (await connection.execute(query)).mappings().all()
    return AuditLogList(entries=[
        {
            "id": row["id"],
            "username": row["username"],
            "action": row["action"],
            "detail": redact_audit_detail(row["detail"]),
            "created_at": row["created_at"],
        }
        for row in rows
    ])


@router.get("/events", tags=["ops"], responses={**UNAUTHORIZED, 200: {
    "content": {"text/event-stream": {"schema": {"type": "string"}}},
    "description": "Server-Sent Events: ready, order.updated, order.filled, bot.event, risk.halted, ops.alert.",
}}, response_class=StreamingResponse)
async def account_events(request: Request, admin: CurrentAdmin):
    """Refresh hints for the signed-in admin; the stream ends after ten minutes and the client reconnects."""
    return StreamingResponse(
        events.stream(request.app.state.engine, admin.admin.username),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


app.include_router(router)
