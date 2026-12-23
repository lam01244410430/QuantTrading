from datetime import datetime
from itertools import product
from math import prod
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Union
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictInt,
    field_validator,
    model_serializer,
    model_validator,
)
from pydantic_core import PydanticCustomError

from quanttrading.validation import Rejected, parameters

from .sizing import ATR_PERIOD

Interval = Literal["15m", "1d"]
BacktestInterval = Literal["15m", "1h", "4h", "1d"]
MarketInterval = Literal["1m", "15m", "1h", "4h", "1d", "1w"]
DepthLimit = Annotated[
    int,
    Field(
        ge=5,
        le=50,
        json_schema_extra={"enum": [5, 10, 20, 50]},
    ),
]
Price = Annotated[str, Field(pattern=r"^[0-9]+(?:\.[0-9]+)?$")]
SignedDecimal = Annotated[str, Field(pattern=r"^-?[0-9]+(?:\.[0-9]+)?$")]
PaperSymbol = Literal[
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
]
PaperSide = Literal["BUY", "SELL"]
PaperOrderType = Literal["MARKET", "LIMIT", "STOP_LIMIT"]
PaperOrderStatus = Literal["open", "partially_filled", "filled", "cancelled"]
PaperQuantity = Annotated[str, Field(pattern=r"^[0-9]{1,10}(\.[0-9]{1,8})?$")]
PaperLimitPrice = Annotated[str, Field(pattern=r"^[0-9]{1,12}(?:\.[0-9]{1,8})?$")]
PaperStopPrice = Annotated[str, Field(pattern=r"^[0-9]{1,10}(\.[0-9]{1,8})?$")]
RunStatus = Literal["queued", "running", "succeeded", "failed"]
ChartTime = Annotated[int, Field(description="UTC Unix seconds")]


class Admin(BaseModel):
    username: str
    role: Literal["admin"] = "admin"


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Annotated[str, Field(min_length=1, max_length=128)]
    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)]


class LoginResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: Admin


class Candle(BaseModel):
    time: ChartTime
    open: Price
    high: Price
    low: Price
    close: Price
    volume: Price


class CandleList(BaseModel):
    symbol: str
    interval: MarketInterval
    candles: list[Candle]


class MarketQuote(BaseModel):
    symbol: str
    base_asset: str
    quote_asset: str
    last_price: Price | None
    change_24h_pct: SignedDecimal | None
    last_time: ChartTime | None


class MarketList(BaseModel):
    markets: list[MarketQuote]


class MarketDepth(BaseModel):
    symbol: PaperSymbol
    last_update_id: int
    bids: list[tuple[Price, Price]]
    asks: list[tuple[Price, Price]]


class MarketTrade(BaseModel):
    id: int
    price: Price
    qty: Price
    time: int
    side: PaperSide


class MarketTrades(BaseModel):
    symbol: PaperSymbol
    trades: list[MarketTrade]


class MarketTicker(BaseModel):
    symbol: PaperSymbol
    last_price: Price
    price_change: SignedDecimal
    price_change_pct: SignedDecimal
    high: Price
    low: Price
    volume: Price
    quote_volume: Price


class PaperOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: PaperSymbol
    side: PaperSide
    type: PaperOrderType
    quantity: PaperQuantity
    limit_price: PaperLimitPrice | None = None
    stop_price: PaperStopPrice | None = None

    @model_validator(mode="after")
    def validate_order(self) -> "PaperOrderRequest":
        if Decimal(self.quantity) <= 0:
            raise ValueError("quantity must be positive")
        if self.type == "LIMIT":
            if self.limit_price is None or Decimal(self.limit_price) <= 0:
                raise ValueError("limit price is required and must be positive")
            if "stop_price" in self.model_fields_set:
                raise ValueError("limit orders cannot include a stop price")
        elif self.type == "STOP_LIMIT":
            if self.limit_price is None or Decimal(self.limit_price) <= 0:
                raise ValueError("limit price is required and must be positive")
            if self.stop_price is None or Decimal(self.stop_price) <= 0:
                raise ValueError("stop price is required and must be positive")
        elif "limit_price" in self.model_fields_set or "stop_price" in self.model_fields_set:
            raise ValueError("market orders cannot include limit or stop prices")
        return self


class PaperBalance(BaseModel):
    asset: str
    free: Price
    locked: Price


class PaperAccount(BaseModel):
    balances: list[PaperBalance]
    equity_usdt: Price
    starting_usdt: Price
    pnl_usdt: SignedDecimal


class PaperBotCapital(BaseModel):
    """One bot measured on its own capital: its fills and hedges only (ADR 042)."""
    bot_id: UUID
    name: str
    status: str
    capital_usdt: Price
    cash_usdt: SignedDecimal
    holdings_usdt: SignedDecimal
    hedge_unrealized_usdt: SignedDecimal
    equity_usdt: SignedDecimal
    pnl_usdt: SignedDecimal
    return_pct: SignedDecimal
    fees_usdt: Price
    fills: int
    # Its cash went below zero: the shared account funded it beyond its capital.
    capital_exceeded: bool
    # An open hedge whose opening was never journaled; its opening fee is missing from cash.
    hedge_journal_gap: bool
    unmarked_symbols: list[str]


class PaperBotCapitalReport(BaseModel):
    bots: list[PaperBotCapital]
    allocated_capital_usdt: Price
    account_equity_usdt: Price
    account_pnl_usdt: SignedDecimal
    bots_pnl_usdt: SignedDecimal
    # Account P&L no bot explains: manual orders, deleted bots and journal gaps.
    unattributed_pnl_usdt: SignedDecimal


PaperRiskDecimal = Annotated[str, Field(pattern=r"^[0-9]{1,10}(\.[0-9]{1,8})?$")]


class PaperRiskSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_order_notional_usdt: PaperRiskDecimal
    max_position_pct: PaperRiskDecimal
    daily_loss_limit_usdt: PaperRiskDecimal
    max_hedge_margin_pct: PaperRiskDecimal

    @model_validator(mode="after")
    def validate_limits(self) -> "PaperRiskSettingsUpdate":
        if not Decimal(self.max_order_notional_usdt) <= Decimal("1000000") or Decimal(
            self.max_order_notional_usdt
        ) <= 0:
            raise ValueError("max order notional must be positive and at most 1000000")
        if not Decimal(self.daily_loss_limit_usdt) <= Decimal("1000000") or Decimal(
            self.daily_loss_limit_usdt
        ) <= 0:
            raise ValueError("daily loss limit must be positive and at most 1000000")
        if Decimal(self.max_position_pct) <= 0 or Decimal(self.max_position_pct) > 100:
            raise ValueError("max position percentage must be positive and at most 100")
        if Decimal(self.max_hedge_margin_pct) <= 0 or Decimal(self.max_hedge_margin_pct) > 100:
            raise ValueError("max hedge margin percentage must be positive and at most 100")
        return self


class PaperRiskStatus(BaseModel):
    max_order_notional_usdt: Price
    max_position_pct: Price
    daily_loss_limit_usdt: Price
    max_hedge_margin_pct: Price
    hedge_margin_usdt: Price | None
    hedge_margin_pct: Price | None
    halted: bool
    halted_at: datetime | None
    day_start_equity_usdt: Price
    equity_usdt: Price
    daily_pnl_usdt: SignedDecimal
    daily_loss_remaining_usdt: Price


class PaperRiskHaltStatus(PaperRiskStatus):
    cancelled_orders: int


BotInterval = Literal["1m", "15m", "1h", "4h", "1d"]


class SmaCrossParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fast: Annotated[int, Field(ge=2, le=200)] = 7
    slow: Annotated[int, Field(ge=3, le=400)] = 25

    @model_validator(mode="after")
    def validate_order(self):
        if self.fast >= self.slow:
            raise ValueError("fast must be less than slow")
        return self


class RsiReversionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period: Annotated[int, Field(ge=2, le=100)] = 14
    oversold: Annotated[int, Field(ge=1, le=49)] = 30
    overbought: Annotated[int, Field(ge=51, le=99)] = 70


class MaDeviationParams(BaseModel):
    """Percentages are distances below the moving average: enter at `entry_pct`, leave at `exit_pct` or `stop_pct`."""
    model_config = ConfigDict(extra="forbid")
    period: Annotated[int, Field(ge=5, le=200)] = 25
    entry_pct: Annotated[int, Field(ge=1, le=50)] = 5
    exit_pct: Annotated[int, Field(ge=0, le=49)] = 0
    stop_pct: Annotated[int, Field(ge=2, le=90)] = 10

    @model_validator(mode="after")
    def validate_order(self):
        if not self.exit_pct < self.entry_pct < self.stop_pct:
            raise ValueError("exit_pct must be less than entry_pct, and entry_pct less than stop_pct")
        return self


class BreakoutParams(BaseModel):
    """Enter above the highest close of the last `period` bars; leave below the lowest of the last `exit_period`."""
    model_config = ConfigDict(extra="forbid")
    period: Annotated[int, Field(ge=2, le=200)] = 20
    exit_period: Annotated[int, Field(ge=1, le=200)] = 10

    @model_validator(mode="after")
    def validate_order(self):
        if self.exit_period > self.period:
            raise ValueError("exit_period must not exceed period")
        return self


class MomentumParams(BaseModel):
    """Enter once the close is `entry_pct` above the close `period` bars ago; leave once it is `exit_pct` below it."""
    model_config = ConfigDict(extra="forbid")
    period: Annotated[int, Field(ge=1, le=200)] = 20
    entry_pct: Annotated[int, Field(ge=1, le=100)] = 5
    exit_pct: Annotated[int, Field(ge=0, le=50)] = 0


class ConsensusParams(BaseModel):
    """Entry size by agreeing strategies (share of free USDT), hard stop, and the Bitcoin one-hour drop guard."""
    model_config = ConfigDict(extra="forbid")
    tier1_pct: Annotated[int, Field(ge=1, le=100)] = 5
    tier2_pct: Annotated[int, Field(ge=1, le=100)] = 8
    tier3_pct: Annotated[int, Field(ge=1, le=100)] = 40
    stop_loss_pct: Annotated[int, Field(ge=1, le=90)] = 20
    btc_drop_bps: Annotated[int, Field(ge=50, le=5000)] = 250

    @model_validator(mode="after")
    def validate_order(self):
        if not self.tier1_pct <= self.tier2_pct <= self.tier3_pct:
            raise ValueError("tier percentages must not decrease")
        return self


# Percent of an entry's budget that one average bar move (ATR) may cost; sizes the entry by volatility.
RiskPct = Annotated[str, Field(pattern=r"^[0-9]{1,3}(?:\.[0-9]{1,2})?$")]


def check_risk_pct(value: str | None, strategy: str | None) -> None:
    if value is None:
        return
    if not 0 < Decimal(value) <= 100:
        raise ValueError("risk_pct must be above 0 and at most 100")
    if strategy == "consensus":
        raise ValueError("risk_pct: consensus sizes its entries by tier")


STRATEGY_PARAMS = {
    "sma_cross": SmaCrossParams,
    "rsi_reversion": RsiReversionParams,
    "ma_deviation": MaDeviationParams,
    "breakout": BreakoutParams,
    "momentum": MomentumParams,
    "consensus": ConsensusParams,
}
BacktestStrategy = Literal[
    "sma_cross", "rsi_reversion", "ma_deviation", "breakout", "momentum", "consensus",
]
Strategy = Literal[BacktestStrategy, "composite", "rotation"]


# Real-money bots (ADR 017): constants, not configuration.
LIVE_BOT_ENTRY_NOTIONAL_USDT = Decimal("10")
LIVE_BOT_CAPITAL_USDT = Decimal("50")
MIN_ORDER_NOTIONAL_USDT = Decimal("5")
ROTATION_POLICY_MAX_SYMBOL_WEIGHT = Decimal("0.45")
ROTATION_POLICY_MAX_TOTAL_WEIGHT = Decimal("0.90")


class PaperBotBase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, Field(min_length=1, max_length=64)]
    symbol: PaperSymbol
    interval: BotInterval
    order_notional_usdt: Annotated[str, Field(pattern=r"^[0-9]{1,10}(\.[0-9]{1,8})?$")]
    # `exchange` sends the bot's orders to the Binance sandbox instead of the paper account;
    # `live` sends fixed-size, research-approved bot orders to Binance mainnet (ADR 017).
    venue: Literal["paper", "exchange", "live"] = "paper"
    risk_pct: RiskPct | None = None
    # A walk-forward run of the same symbol, interval and strategy whose last window chose `params`.
    research_run_id: UUID | None = None
    password: SecretStr | None = None

    @model_validator(mode="after")
    def validate_values(self):
        check_risk_pct(self.risk_pct, getattr(self, "strategy", None))
        if self.research_run_id is not None and getattr(self, "strategy", None) == "consensus":
            raise ValueError("research_run_id: consensus has no walk-forward")
        if not self.name.isprintable() or not self.name.strip():
            raise ValueError("name must contain printable characters")
        amount = Decimal(self.order_notional_usdt)
        if amount < 10 or amount > 1_000_000:
            raise ValueError("order notional must be between 10 and 1000000")
        if self.venue == "live":
            if amount != LIVE_BOT_ENTRY_NOTIONAL_USDT:
                raise ValueError("a real-money bot uses the fixed entry size")
            if self.risk_pct is not None:
                raise ValueError("risk_pct: a real-money bot uses the fixed entry size")
        return self


class SmaCrossBotCreate(PaperBotBase):
    strategy: Literal["sma_cross"]
    params: SmaCrossParams = Field(default_factory=SmaCrossParams)


class RsiReversionBotCreate(PaperBotBase):
    strategy: Literal["rsi_reversion"]
    params: RsiReversionParams = Field(default_factory=RsiReversionParams)


class MaDeviationBotCreate(PaperBotBase):
    strategy: Literal["ma_deviation"]
    params: MaDeviationParams = Field(default_factory=MaDeviationParams)


class BreakoutBotCreate(PaperBotBase):
    strategy: Literal["breakout"]
    params: BreakoutParams = Field(default_factory=BreakoutParams)


class MomentumBotCreate(PaperBotBase):
    strategy: Literal["momentum"]
    params: MomentumParams = Field(default_factory=MomentumParams)


class ConsensusBotCreate(PaperBotBase):
    """`order_notional_usdt` is the ceiling of one entry; the tier decides the size below it."""
    strategy: Literal["consensus"]
    params: ConsensusParams = Field(default_factory=ConsensusParams)


class CompositeBotCreate(PaperBotBase):
    strategy: Literal["composite"]
    research_run_id: UUID

    @model_validator(mode="before")
    @classmethod
    def validate_composite_request(cls, value):
        if isinstance(value, dict):
            if "params" in value:
                raise ValueError("composite: parameters come from the research run")
            if "risk_pct" in value:
                raise ValueError("composite: risk_pct is not supported")
            if value.get("venue", "paper") != "paper":
                raise ValueError("composite: paper bots only")
            if value.get("research_run_id") is None:
                raise ValueError("composite: research run is required")
        return value


class BotResearch(BaseModel):
    """Out-of-sample result of the walk-forward run a bot's parameters come from."""
    run_id: UUID
    verdict: Literal["good", "weak", "bad"]
    approved: bool
    approval_reason: str | None
    out_of_sample_sharpe: SignedDecimal | None
    efficiency: SignedDecimal | None
    profitable_folds: int
    folds: int


class PaperBot(BaseModel):
    id: UUID
    name: str
    symbol: PaperSymbol
    interval: BotInterval
    strategy: Strategy
    params: dict[str, int]
    order_notional_usdt: Price
    status: Literal["running", "stopped"]
    position_qty: Price
    venue: Literal["paper", "exchange", "live"]
    risk_pct: SignedDecimal | None = None
    signal_spec: "CompositeSignalSpec | None" = None
    rotation_spec: "RotationRequest | None" = None
    # Strategy-local operator state: positions, targets, risk diagnostics and policy binding.
    state: dict = Field(default_factory=dict)
    # None: no walk-forward run backs the parameters (never linked, or the run was deleted).
    research: BotResearch | None = None
    last_candle_open_ts: datetime | None
    created_at: datetime
    orders_count: int


class PaperBotList(BaseModel):
    bots: list[PaperBot]


class PaperBotEvent(BaseModel):
    id: UUID
    bot_id: UUID
    candle_open_ts: datetime
    action: Literal["BUY", "SELL", "REJECTED"]
    order_id: UUID | None
    detail: str | None
    created_at: datetime


class PaperBotEventList(BaseModel):
    events: list[PaperBotEvent]


class BotMonitorDifference(BaseModel):
    time: ChartTime
    expected: Literal["BUY", "SELL"] | None
    actual: Literal["BUY", "SELL"] | None
    symbol: str | None = None
    leg: Literal["spot", "hedge"] | None = None


class BotMonitor(BaseModel):
    status: Literal["ok", "decay", "insufficient_data", "no_research", "unsupported"]
    reasons: list[Literal["sharpe", "ic"]]
    live_start: ChartTime | None
    live_bars: int | None
    gap: bool | None
    live_return_pct: SignedDecimal | None
    live_sharpe: SignedDecimal | None
    research_sharpe: SignedDecimal | None
    sharpe_z: SignedDecimal | None
    live_fills: int | None
    live_ic: SignedDecimal | None
    research_ic: SignedDecimal | None
    ic_z: SignedDecimal | None
    ic_pairs: int | None
    ic_horizon: int | None
    decisions_matched: int | None
    decisions_missed: int | None
    decisions_extra: int | None
    hedge_actions: int | None
    risk_exits: int | None
    differences: list[BotMonitorDifference]


class KnowledgeSourceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, Field(min_length=1, max_length=2048)]


class KnowledgeAskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, Field(min_length=3, max_length=1000)]


class KnowledgeCitation(BaseModel):
    n: Annotated[int, Field(ge=1)]
    source_id: UUID
    url: str
    title: str | None
    snippet: str


class KnowledgeAnswer(BaseModel):
    answer: str
    citations: list[KnowledgeCitation]
    model: str


class KnowledgeSource(BaseModel):
    id: UUID
    url: str
    title: str | None
    status: Literal["pending", "ingesting", "ready", "failed"]
    error: str | None
    chunks_count: int
    last_crawled_at: datetime | None
    created_at: datetime


class KnowledgeSourceList(BaseModel):
    sources: list[KnowledgeSource]


class KnowledgeRecrawlResponse(BaseModel):
    status: Literal["queued"] = "queued"


class KnowledgeQuery(BaseModel):
    id: UUID
    question: str
    answer: str
    citations: list[KnowledgeCitation]
    model: str
    created_at: datetime


class KnowledgeQueryHistory(BaseModel):
    queries: list[KnowledgeQuery]


class KnowledgeStatus(BaseModel):
    firecrawl_configured: bool
    vertex_configured: bool
    sources_ready: int
    chunks: int


class LagPercentiles(BaseModel):
    p50: float | None
    p95: float | None
    p99: float | None
    samples: int


class StreamLag(BaseModel):
    close_to_persisted: LagPercentiles
    relay: LagPercentiles
    consumer: LagPercentiles


class StreamCollector(BaseModel):
    connected: bool
    alive: bool
    heartbeat_age_seconds: float | None
    last_message_age_seconds: float | None
    reconnects: int
    bars_repaired: int


class StreamSeriesIssue(BaseModel):
    symbol: str
    timeframe: str
    status: Literal["backfilling", "gap", "stale"]
    last_closed_time: int | None


class StreamSeries(BaseModel):
    live: int
    backfilling: int
    gap: int
    stale: int
    not_live: list[StreamSeriesIssue]


class StreamOutbox(BaseModel):
    unpublished: int
    oldest_unpublished_age_seconds: float | None


class StreamGroup(BaseModel):
    name: str
    pending: int
    lag: int | None
    oldest_pending_age_seconds: float | None


class StreamRedis(BaseModel):
    entries: int
    over_max_entries: bool
    groups: list[StreamGroup]


class StreamDeadLetter(BaseModel):
    consumer_group: str
    message_id: str
    event_id: UUID | None
    error_code: str
    deliveries: int
    recorded_at: datetime


class StreamHealth(BaseModel):
    exchange: str
    market: str
    stream: str
    window_seconds: int
    collector: StreamCollector
    series: StreamSeries
    lag_seconds: StreamLag
    outbox: StreamOutbox
    redis: StreamRedis
    dead_letters: int
    recent_dead_letters: list[StreamDeadLetter]


class OpsCheck(BaseModel):
    key: str
    kind: Literal["telemetry", "data", "process", "decisions"]
    severity: Literal["warning", "critical"]
    detail: dict


class OpsAlert(OpsCheck):
    status: Literal["open", "resolved"]
    opened_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    reopen_count: int


class OpsAlerts(BaseModel):
    checked_at: datetime
    checks: list[OpsCheck]
    alerts: list[OpsAlert]


class DeploymentStatus(BaseModel):
    revision: str | None
    branch: str | None
    dirty: bool | None
    deployed_at: datetime | None
    migration_revision: str | None


class AuditLogEntry(BaseModel):
    id: int
    username: str
    action: str
    detail: dict
    created_at: datetime


class AuditLogList(BaseModel):
    entries: list[AuditLogEntry]


class PaperTradeOrder(BaseModel):
    id: UUID
    symbol: PaperSymbol
    side: PaperSide
    type: PaperOrderType
    quantity: Price
    limit_price: Price | None
    stop_price: Price | None
    triggered_at: datetime | None
    reserved: Price
    status: PaperOrderStatus
    created_at: datetime
    updated_at: datetime
    filled_quantity: Price = "0"
    fill_price: Price | None
    fee: Price | None
    filled_at: datetime | None
    bot_id: UUID | None = None


class PaperTradeFill(BaseModel):
    seq: int
    price: Price
    quantity: Price
    fee: Price
    liquidity: Literal["maker", "taker"]
    filled_at: datetime


class PaperTradeFillList(BaseModel):
    fills: list[PaperTradeFill]


class PaperTradeOrderList(BaseModel):
    orders: list[PaperTradeOrder]


class ExecutionCostRow(BaseModel):
    symbol: str | None = None
    interval: str | None = None
    fills: int
    slippage_bps_mean: SignedDecimal | None = None
    slippage_bps_median: SignedDecimal | None = None
    slippage_bps_p10: SignedDecimal | None = None
    slippage_bps_p90: SignedDecimal | None = None
    slippage_bps_stderr: Price | None = None
    fee_rate_mean: Price | None = None
    delay_seconds_median: SignedDecimal | None = None


class ExecutionCostBot(BaseModel):
    """One paper bot's trading costs in the window, in USDT: what its own fills and hedges cost it."""
    bot_id: UUID
    name: str | None = None
    fills: int
    measured_fills: int
    hedge_actions: int
    turnover_usdt: Price
    fees_usdt: Price
    # Against the next candle open, over the measured spot fills only; negative is price improvement.
    slippage_usdt: SignedDecimal
    # Hedge funding received (+) or paid (-).
    funding_usdt: SignedDecimal
    net_cost_usdt: SignedDecimal


class ExecutionCosts(BaseModel):
    lookback_days: int
    min_fills: int
    configured_maker_fee_rate: Price
    configured_taker_fee_rate: Price
    configured_slippage_bps: Price
    configured_depth_participation: Price
    overall: ExecutionCostRow
    rows: list[ExecutionCostRow]
    excluded_no_reference: int
    suggested_fee_rate: Price | None = None
    suggested_slippage_bps: Price | None = None
    bots: list[ExecutionCostBot] = []


WALK_FORWARD_MAX_BARS = 1000
WALK_FORWARD_BUDGET = 250_000
COMPOSITE_WALK_FORWARD_BUDGET = 125_000
RANGE_MAX_BARS = 10_000
INTERVAL_SECONDS = {"15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}

StudyInterval = Literal["15m", "1h", "4h", "1d"]
StudyFeatureName = Literal[
    "momentum", "volatility", "vol_adj_momentum", "ma_gap",
    "rsi", "range_position", "volume_ratio", "atr_share", "taker_buy_ratio", "funding_rate",
]
RotationFeatureName = StudyFeatureName | Literal["composite"]
STUDY_FEATURE_PERIODS = {
    "momentum": (1, 500),
    "volatility": (2, 500),
    "vol_adj_momentum": (2, 500),
    "ma_gap": (2, 500),
    "rsi": (2, 100),
    "range_position": (2, 500),
    "volume_ratio": (2, 500),
    "atr_share": (2, 100),
    "taker_buy_ratio": (1, 500),
    "funding_rate": (1, 500),
}
SIGNED_STUDY_FEATURES = {"momentum", "vol_adj_momentum", "ma_gap"}


def warmup_bars(strategy: str, params: dict) -> int:
    """Closes a strategy needs before its first decision."""
    if strategy == "sma_cross":
        return params["slow"] + 1
    return params["period"] if strategy == "ma_deviation" else params["period"] + 1


def parameter_grid(strategy: str, base: dict, grid: dict[str, list[int]]) -> list[dict]:
    """Every valid parameter set of the grid, in a fixed order; `base` fills the fixed ones."""
    model = STRATEGY_PARAMS[strategy]
    unknown = sorted(set(grid) - set(model.model_fields))
    if unknown:
        raise ValueError(f"unknown grid parameters: {', '.join(unknown)}")
    names = sorted(grid)
    combinations = []
    for values in product(*(sorted(set(grid[name])) for name in names)):
        try:
            combinations.append(model.model_validate({**base, **dict(zip(names, values))}).model_dump())
        except ValueError:
            continue
    return combinations


class WalkForwardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    train_bars: Annotated[int, Field(ge=50, le=900)] = 300
    test_bars: Annotated[int, Field(ge=10, le=500)] = 100
    objective: Literal["sharpe", "return"] = "sharpe"
    grid: Annotated[
        dict[str, Annotated[list[StrictInt], Field(min_length=1, max_length=20)]],
        Field(min_length=1, max_length=4),
    ]


class PortfolioRequest(BaseModel):
    """Several coins on one capital base; the first symbol is the request's `symbol`."""
    model_config = ConfigDict(extra="forbid")

    symbols: Annotated[list[PaperSymbol], Field(min_length=1, max_length=10)]
    weighting: Literal["equal", "inverse_volatility"] = "equal"
    rebalance_bars: Annotated[int, Field(ge=1, le=RANGE_MAX_BARS)] | None = None


class CompositeComponent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature: StudyFeatureName
    period: Annotated[StrictInt, Field(ge=1, le=500)]
    direction: Literal["high", "low"] = "high"

    @model_validator(mode="after")
    def validate_period(self) -> "CompositeComponent":
        minimum, maximum = RESEARCH_FEATURE_PERIODS[self.feature]
        if not minimum <= self.period <= maximum:
            raise ValueError(f"composite: {self.feature} period must be between {minimum} and {maximum}")
        return self


class CompositeScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: Annotated[list[CompositeComponent], Field(min_length=1, max_length=6)]
    weighting: Literal["equal", "ic"] = "equal"
    ic_horizon: Annotated[StrictInt, Field(ge=1, le=100)] = 5

    @model_validator(mode="after")
    def validate_components(self) -> "CompositeScore":
        pairs = [(component.feature, component.period) for component in self.components]
        if len(set(pairs)) != len(pairs):
            raise ValueError("composite: feature and period pairs must be distinct")
        return self


class CompositeStrategy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: CompositeScore
    zscore_bars: Annotated[StrictInt, Field(ge=10, le=500)] = 100
    entry: Annotated[str, Field(pattern=r"^-?[0-9](?:\.[0-9]{1,2})?$")] = "0.5"
    exit: Annotated[str, Field(pattern=r"^-?[0-9](?:\.[0-9]{1,2})?$")] = "0"

    @model_validator(mode="after")
    def validate_thresholds(self) -> "CompositeStrategy":
        entry, exit = Decimal(self.entry), Decimal(self.exit)
        if not -3 <= entry <= 3 or not -3 <= exit <= 3:
            raise ValueError("composite: entry and exit must be between -3 and 3")
        if exit > entry:
            raise ValueError("composite: exit must be less than or equal to entry")
        return self


class CompositeSignalSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    components: Annotated[list[CompositeComponent], Field(min_length=1, max_length=6)]
    weights: Annotated[list[SignedDecimal], Field(min_length=1, max_length=6)]
    zscore_bars: Annotated[StrictInt, Field(ge=10, le=500)]
    entry: Annotated[str, Field(pattern=r"^-?[0-9](?:\.[0-9]{1,2})?$")]
    exit: Annotated[str, Field(pattern=r"^-?[0-9](?:\.[0-9]{1,2})?$")]

    @model_validator(mode="after")
    def validate_weights(self) -> "CompositeSignalSpec":
        if len(self.components) != len(self.weights):
            raise ValueError("composite: signal weights must match components")
        entry, exit = Decimal(self.entry), Decimal(self.exit)
        if not -3 <= entry <= 3 or not -3 <= exit <= 3:
            raise ValueError("composite: entry and exit must be between -3 and 3")
        if exit > entry:
            raise ValueError("composite: exit must be less than or equal to entry")
        return self


class LogisticFeature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature: StudyFeatureName
    period: Annotated[StrictInt, Field(ge=1, le=500)]

    @model_validator(mode="after")
    def validate_period(self) -> "LogisticFeature":
        minimum, maximum = STUDY_FEATURE_PERIODS[self.feature]
        if not minimum <= self.period <= maximum:
            raise ValueError("logistic: feature period is outside the feature range")
        return self


class LogisticStrategy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    features: Annotated[list[LogisticFeature], Field(min_length=1, max_length=6)]
    horizon: Annotated[StrictInt, Field(ge=1, le=100)] = 5
    l2: Annotated[str, Field(pattern=r"^[0-9]+(?:\.[0-9]{1,4})?$")] = "0.1"
    entry: Annotated[str, Field(pattern=r"^-?[0-9](?:\.[0-9]{1,2})?$")] = "0.55"
    exit: Annotated[str, Field(pattern=r"^-?[0-9](?:\.[0-9]{1,2})?$")] = "0.50"

    @model_validator(mode="after")
    def validate_logistic(self) -> "LogisticStrategy":
        pairs = [(feature.feature, feature.period) for feature in self.features]
        if len(set(pairs)) != len(pairs):
            raise ValueError("logistic: feature and period pairs must be distinct")
        if not Decimal("0.0001") <= Decimal(self.l2) <= Decimal("100"):
            raise ValueError("logistic: l2 must be between 0.0001 and 100")
        if not Decimal("0.50") <= Decimal(self.entry) <= Decimal("0.99"):
            raise ValueError("logistic: entry must be between 0.50 and 0.99")
        if not Decimal("0.01") <= Decimal(self.exit) <= Decimal("0.99"):
            raise ValueError("logistic: exit must be between 0.01 and 0.99")
        if Decimal(self.exit) > Decimal(self.entry):
            raise ValueError("logistic: exit must be less than or equal to entry")
        return self


class HedgeConfig(BaseModel):
    """Short-BTC hedge overlay for a rotation backtest (design/short-hedge §6).

    Disabled unless `enabled` is true. One short BTCUSDT USDⓈ-M perpetual,
    1x isolated, notional capped at 50% of equity; opened only in a bad
    regime with no longs open, closed on a stop or a regime reclaim.
    `futures_fee_rate` is the real Binance USDⓈ-M taker fee for a regular
    (VIP0) account: 0.0005, verified 2026-12-10.

    Round-5 exit options (docs/research-deflated-sharpe-plan-round5.md),
    all optional and off by default so earlier configs run unchanged:
    `hedge_trailing_pct` closes the short when the BTC daily close rises
    that far above the lowest close since the position opened (the trough);
    `hedge_partial_pct` closes only that fraction on the trailing trigger
    (one-shot per position; the rest waits for stop/reclaim);
    `hedge_allow_longs` lets the rotation select longs while a hedge is
    open (overlay; the regime gate is bypassed only while hedge_qty > 0).
    """

    model_config = ConfigDict(extra="forbid")

    enabled: StrictBool = False
    hedge_pct: Decimal = Decimal("0.25")
    hedge_confirm_bars: Annotated[StrictInt, Field(ge=1, le=500)] = 3
    hedge_stop_pct: Decimal = Decimal("0.10")
    hedge_symbol: Literal["BTCUSDT"] = "BTCUSDT"
    futures_fee_rate: Decimal = Decimal("0.0005")
    hedge_trailing_pct: Decimal | None = None
    hedge_partial_pct: Decimal | None = None
    hedge_allow_longs: StrictBool = False

    @model_validator(mode="after")
    def validate_hedge(self) -> "HedgeConfig":
        if not Decimal("0") < self.hedge_pct <= Decimal("0.5"):
            raise ValueError("hedge_pct must be between 0 (exclusive) and 0.5")
        if self.hedge_stop_pct <= 0:
            raise ValueError("hedge_stop_pct must be positive")
        if self.futures_fee_rate < 0:
            raise ValueError("futures_fee_rate must not be negative")
        if self.hedge_trailing_pct is not None and self.hedge_trailing_pct <= 0:
            raise ValueError("hedge_trailing_pct must be positive")
        if self.hedge_partial_pct is not None:
            if self.hedge_trailing_pct is None:
                raise ValueError("hedge_partial_pct requires hedge_trailing_pct")
            if not Decimal("0") < self.hedge_partial_pct < 1:
                raise ValueError("hedge_partial_pct must be between 0 and 1")
        return self


class RiskGateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    var_limit: float = 0.03
    cvar_limit: float = 0.03
    stress_limit: float = 0.12

    @model_validator(mode="after")
    def validate_limits(self) -> "RiskGateConfig":
        if self.var_limit != 0.03 or self.cvar_limit not in (0.03, 0.04) or self.stress_limit != 0.12:
            raise ValueError("risk gate requires VaR 0.03, CVaR 0.03 or 0.04, and stress 0.12")
        return self


class RotationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: Annotated[list[PaperSymbol], Field(min_length=2, max_length=10)]
    feature: RotationFeatureName
    period: Annotated[StrictInt, Field(ge=1, le=500)] | None = None
    direction: Literal["high", "low"] = "high"
    top_k: Annotated[StrictInt, Field(ge=1, le=10)] = 2
    rebalance_bars: Annotated[StrictInt, Field(ge=1, le=500)] = 7
    weighting: Literal["equal", "inverse_volatility"] = "equal"
    absolute_filter: StrictBool = False
    regime_sma: Annotated[StrictInt, Field(ge=2, le=500)] | None = None
    composite: CompositeScore | None = None
    hedge: HedgeConfig | None = None
    # Policy v2 offline breadth/cap enforcement (plan v3 §7.2.9, draft
    # step-1b §5): breadth >= 8 at the anchor and every rebalance plus
    # post-fill cap reconciliation (45%/symbol, 90% total, 50% turnover).
    # Default False preserves the legacy engine behaviour for existing
    # callers; the quant-upgrade research path (Q7-B and the R2b-60
    # comparator) opts in through the same code path.
    enforce_policy_caps: StrictBool = False
    allocation: Literal["equal", "mean_variance"] = "equal"
    risk_aversion: float | None = None
    risk_gate: RiskGateConfig | None = None

    @model_serializer(mode="wrap")
    def serialize_rotation(self, handler: SerializerFunctionWrapHandler):
        """Preserve the stored and API representation of legacy rotation requests."""
        data = handler(self)
        if self.allocation == "equal":
            for name in ("allocation", "risk_aversion", "risk_gate"):
                data.pop(name, None)
        return data

    @model_validator(mode="after")
    def validate_rotation(self) -> "RotationRequest":
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("rotation symbols must be distinct")
        if self.feature == "composite":
            if self.period is not None:
                raise ValueError("composite: rotation period is not used")
            if self.composite is None:
                raise ValueError("composite: rotation score is required")
            if self.direction != "high":
                raise ValueError("composite: rotation direction must be high")
            if self.absolute_filter:
                raise ValueError("composite: rotation absolute_filter must be false")
        else:
            if self.period is None:
                raise ValueError("rotation: period is required for this feature")
            if self.composite is not None:
                raise ValueError("composite: rotation score requires the composite feature")
            minimum, maximum = STUDY_FEATURE_PERIODS[self.feature]
            if not minimum <= self.period <= maximum:
                raise ValueError(f"rotation period must be between {minimum} and {maximum}")
        if self.top_k > len(self.symbols):
            raise ValueError("rotation top_k cannot exceed the number of symbols")
        if self.absolute_filter and self.feature != "composite" and self.feature not in SIGNED_STUDY_FEATURES:
            raise ValueError("absolute_filter requires a signed feature")
        if self.regime_sma is not None and "BTCUSDT" not in self.symbols:
            raise ValueError("regime_sma requires BTCUSDT in the rotation symbols")
        if self.hedge is not None and self.hedge.enabled:
            if self.regime_sma is None:
                raise ValueError("hedge requires regime_sma")
            if self.hedge.hedge_symbol not in self.symbols:
                raise ValueError("hedge symbol must be in the rotation symbols")
        if self.enforce_policy_caps and len(self.symbols) < 8:
            raise ValueError("policy caps require at least 8 symbols")
        if self.allocation == "mean_variance":
            if self.risk_aversion not in (5, 15):
                raise ValueError("mean_variance requires risk_aversion of 5 or 15")
            if not self.enforce_policy_caps:
                raise ValueError("mean_variance requires enforce_policy_caps=True")
        elif self.risk_aversion is not None or self.risk_gate is not None:
            raise ValueError("risk_aversion and risk_gate require mean_variance allocation")
        return self


PaperBot.model_rebuild()


class RotationBotCreate(PaperBotBase):
    strategy: Literal["rotation"]
    rotation: RotationRequest
    research_run_id: UUID
    venue: Literal["paper", "exchange"] = "paper"

    @model_validator(mode="before")
    @classmethod
    def validate_rotation_request(cls, value):
        if isinstance(value, dict):
            if "params" in value:
                raise PydanticCustomError("rotation_bot_request", "rotation: parameters come from the research run")
            if "risk_pct" in value:
                raise PydanticCustomError("rotation_bot_request", "rotation: risk_pct is not supported")
            if value.get("venue") == "live":
                raise PydanticCustomError("rotation_bot_request", "rotation: paper and testnet bots only")
            rotation = value.get("rotation")
            feature = rotation.get("feature") if isinstance(rotation, dict) else getattr(rotation, "feature", None)
            if feature == "composite":
                raise PydanticCustomError("rotation_bot_request", "rotation: composite features are not supported")
            if feature in ("funding_rate", "taker_buy_ratio"):
                raise PydanticCustomError("rotation_bot_request", f"rotation: {feature} is not supported")
            if value.get("research_run_id") is None:
                raise PydanticCustomError("rotation_bot_request", "rotation: research run is required")
        return value

    @model_validator(mode="after")
    def validate_clock_symbol(self):
        if self.rotation.symbols[0] != self.symbol:
            raise PydanticCustomError("rotation_bot_request", "rotation: symbols must start with the bot symbol")
        if (
            self.rotation.enforce_policy_caps
            and Decimal(self.order_notional_usdt) * ROTATION_POLICY_MAX_SYMBOL_WEIGHT < MIN_ORDER_NOTIONAL_USDT
        ):
            raise PydanticCustomError(
                "rotation_bot_request", "rotation: policy-capped budget cannot fund the minimum order",
            )
        return self


PaperBotCreate = Annotated[
    Union[
        SmaCrossBotCreate, RsiReversionBotCreate, MaDeviationBotCreate, BreakoutBotCreate, MomentumBotCreate,
        ConsensusBotCreate, CompositeBotCreate, RotationBotCreate,
    ],
    Field(discriminator="strategy"),
]


ResearchSymbol = Annotated[str, Field(pattern=r"^[A-Z0-9]{2,15}USDT$")]
ResearchFeatureName = StudyFeatureName | Literal["open_interest_change", "basis"]
RESEARCH_FEATURE_PERIODS = {**STUDY_FEATURE_PERIODS, "open_interest_change": (1, 500), "basis": (1, 500)}


class ResearchCompositeComponent(CompositeComponent):
    """Composite component that may use offline-only positioning features (futures OI, basis)."""

    feature: ResearchFeatureName


class ResearchCompositeScore(CompositeScore):
    components: Annotated[list[ResearchCompositeComponent], Field(min_length=1, max_length=6)]


class ResearchRotationRequest(RotationRequest):
    """Offline research rotation over a registered universe wider than the paper symbols.

    Never accepted by the API or bots, which validate against RotationRequest and
    StudyFeatureName; the positioning features have no live data feed.
    """

    symbols: Annotated[list[ResearchSymbol], Field(min_length=2, max_length=30)]
    composite: ResearchCompositeScore | None = None


def rotation_parameter_grid(rotation: RotationRequest, grid: dict[str, list[int]]) -> list[dict[str, int]]:
    """Sorted rotation parameter combinations, with unsearched values fixed to the request."""
    names = sorted(grid)
    allowed = (
        {"top_k", "rebalance_bars"} if rotation.feature == "composite"
        else {"period", "top_k", "rebalance_bars"}
    )
    # Plan v3 §2.2/§2.3 (step-2 portfolio program): the mean-variance allocator
    # and the VaR/CVaR risk gate are searched per fold like any other rotation
    # parameter, so one walk-forward run can select them on train and trade OOS
    # with the selected tuple per fold. risk_aversion varies the allocator
    # (lambda in {5, 15}); cvar_limit_pct varies the risk-gate CVaR95 limit
    # (L in {3, 4} percent, mapped to 0.03/0.04). Both are integers so
    # WalkForwardRequest.grid (StrictInt) can express them.
    if rotation.feature != "composite" and rotation.allocation == "mean_variance":
        allowed = allowed | {"risk_aversion"}
        if rotation.risk_gate is not None:
            allowed = allowed | {"cvar_limit_pct"}
    unknown = sorted(set(names) - allowed)
    if unknown:
        prefix = "composite: " if rotation.feature == "composite" else ""
        raise ValueError(f"{prefix}unknown rotation grid parameters: {', '.join(unknown)}")
    for name in names:
        values = grid[name]
        if name == "period":
            if rotation.feature == "composite":
                raise ValueError("composite: rotation grid does not accept period")
            minimum, maximum = STUDY_FEATURE_PERIODS[rotation.feature]
        elif name == "top_k":
            minimum, maximum = 1, len(rotation.symbols)
        elif name == "risk_aversion":
            if rotation.allocation != "mean_variance":
                raise ValueError("rotation grid risk_aversion requires mean_variance allocation")
            if any(value not in (5, 15) for value in values):
                raise ValueError("rotation grid values for risk_aversion must be 5 or 15")
            minimum, maximum = 5, 15
        elif name == "cvar_limit_pct":
            if rotation.risk_gate is None:
                raise ValueError("rotation grid cvar_limit_pct requires a risk gate")
            if any(value not in (3, 4) for value in values):
                raise ValueError("rotation grid values for cvar_limit_pct must be 3 or 4")
            minimum, maximum = 3, 4
        else:
            minimum, maximum = 1, 500
        if any(not minimum <= value <= maximum for value in values):
            raise ValueError(f"rotation grid values for {name} must be between {minimum} and {maximum}")
    ordered_values = [sorted(set(grid[name])) for name in names]
    if prod(len(values) for values in ordered_values) > 24:
        prefix = "composite: " if rotation.feature == "composite" else ""
        raise ValueError(f"{prefix}rotation walk-forward grid may have at most 24 combinations")
    base = {
        "top_k": rotation.top_k,
        "rebalance_bars": rotation.rebalance_bars,
    }
    if rotation.feature != "composite":
        base["period"] = rotation.period
    if rotation.allocation == "mean_variance" and rotation.risk_aversion is not None:
        base["risk_aversion"] = int(rotation.risk_aversion)
    if rotation.risk_gate is not None:
        base["cvar_limit_pct"] = int(round(rotation.risk_gate.cvar_limit * 100))
    return [base | dict(zip(names, values, strict=True)) for values in product(*ordered_values)]


class BacktestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: Literal["SYNTH"] | PaperSymbol = "SYNTH"
    interval: BacktestInterval = "1d"
    starting_capital: Annotated[str, Field(pattern=r"^[0-9]{1,10}(?:\.[0-9]{1,2})?$")] = "10000.00"
    position_size: str = "50"
    fee_rate: Annotated[str, Field(pattern=r"^[0-9]{1,2}(?:\.[0-9]{1,8})?$")] = "0.001"
    strategy: BacktestStrategy | None = None
    params: dict[str, object] | None = None
    composite: CompositeStrategy | None = None
    logistic: LogisticStrategy | None = None
    allocation_pct: Annotated[str, Field(pattern=r"^[0-9]{1,3}(?:\.[0-9]{1,2})?$")] = "100"
    slippage_bps: Annotated[str, Field(pattern=r"^[0-9]{1,4}(?:\.[0-9]{1,2})?$")] = "0"
    walk_forward: WalkForwardRequest | None = None
    risk_pct: RiskPct | None = None
    portfolio: PortfolioRequest | None = None
    rotation: RotationRequest | None = None
    start_time: Annotated[int, Field(ge=0, le=253402300799, description="UTC Unix seconds")] | None = None
    end_time: Annotated[int, Field(ge=0, le=253402300799, description="UTC Unix seconds, exclusive")] | None = None

    @model_validator(mode="after")
    def validate_parameters(self) -> "BacktestRequest":
        try:
            parameters(
                self.starting_capital,
                self.position_size if self.symbol == "SYNTH" else "1",
                self.fee_rate,
            )
        except Rejected as exc:
            fields = ", ".join(issue.column for issue in exc.issues)
            raise ValueError(f"Out-of-range backtest parameters: {fields}") from exc
        allocation = Decimal(self.allocation_pct)
        if allocation < 1 or allocation > 100:
            raise ValueError("allocation percentage must be between 1 and 100")
        if Decimal(self.slippage_bps) > 1000:
            raise ValueError("slippage must be at most 1000 bps")
        if self.symbol == "SYNTH":
            if self.logistic is not None:
                raise ValueError("logistic: SYNTH does not accept logistic models")
            if Decimal(self.slippage_bps):
                raise ValueError("SYNTH does not accept slippage")
            if self.interval not in ("15m", "1d"):
                raise ValueError("SYNTH supports only 15m and 1d intervals")
            if self.strategy is not None or self.params is not None:
                raise ValueError("SYNTH does not accept strategy parameters")
            if self.walk_forward is not None:
                raise ValueError("SYNTH does not accept walk-forward")
            if self.start_time is not None or self.end_time is not None:
                raise ValueError("SYNTH does not accept a date range")
            if self.risk_pct is not None:
                raise ValueError("risk_pct: SYNTH does not accept volatility sizing")
            if self.portfolio is not None:
                raise ValueError("portfolio: SYNTH does not accept a portfolio")
            if self.rotation is not None:
                raise ValueError("rotation: SYNTH does not accept rotation")
            if self.composite is not None:
                raise ValueError("composite: SYNTH does not accept composite scores")
            return self
        if self.logistic is not None:
            forbidden = {
                key for key in ("strategy", "params", "portfolio", "rotation", "risk_pct", "composite")
                if getattr(self, key) is not None
            }
            if forbidden:
                raise ValueError("logistic: cannot be combined with other strategy fields")
            search = self.walk_forward
            if search is None:
                raise ValueError("logistic: walk-forward is required")
            history = WALK_FORWARD_MAX_BARS
            if self.start_time is not None or self.end_time is not None:
                if self.start_time is None or self.end_time is None:
                    raise ValueError("a date range needs both a start and an end")
                step = INTERVAL_SECONDS[self.interval]
                history = -(-self.end_time // step) - -(-self.start_time // step)
                if history < 2:
                    raise ValueError("date range must cover at least two bars")
                if history > RANGE_MAX_BARS:
                    raise ValueError(f"date range must cover at most {RANGE_MAX_BARS} bars")
            if search.train_bars + search.test_bars > history:
                raise ValueError(
                    f"train and test bars together must be at most {history}"
                    if self.start_time is None else "train and test bars together must fit in the date range"
                )
            unknown = sorted(set(search.grid) - {"zscore_bars"})
            if unknown:
                raise ValueError("logistic: walk-forward grid accepts zscore_bars only")
            candidates = sorted(set(search.grid["zscore_bars"]))
            if any(not 10 <= value <= 500 for value in candidates):
                raise ValueError("logistic: zscore_bars grid values must be between 10 and 500")
            longest = max(feature.period for feature in self.logistic.features) + max(candidates) - 1
            if search.train_bars < 2 * longest + 2 * self.logistic.horizon + 2:
                raise ValueError(
                    "logistic: train bars must cover twice the longest feature and z-score warm-up "
                    "plus the horizon purge and embargo"
                )
            folds = (history - search.train_bars) // search.test_bars
            if len(candidates) * folds * search.train_bars > COMPOSITE_WALK_FORWARD_BUDGET:
                raise ValueError("logistic: walk-forward search exceeds the 125,000 simulation budget")
            return self
        if self.composite is not None:
            forbidden = {
                key for key in ("strategy", "params", "portfolio", "rotation", "risk_pct", "logistic")
                if getattr(self, key) is not None
            }
            if forbidden:
                raise ValueError(f"composite: cannot be combined with {', '.join(sorted(forbidden))}")
            search = self.walk_forward
            score = self.composite.score
            if score.weighting == "ic" and search is None:
                raise ValueError("composite: IC weighting requires walk-forward")
            history = WALK_FORWARD_MAX_BARS
            if self.start_time is not None or self.end_time is not None:
                if self.start_time is None or self.end_time is None:
                    raise ValueError("a date range needs both a start and an end")
                step = INTERVAL_SECONDS[self.interval]
                history = -(-self.end_time // step) - -(-self.start_time // step)
                if history < 2:
                    raise ValueError("date range must cover at least two bars")
                if history > RANGE_MAX_BARS:
                    raise ValueError(f"date range must cover at most {RANGE_MAX_BARS} bars")
            if search is not None:
                if search.train_bars + search.test_bars > history:
                    raise ValueError(
                        f"train and test bars together must be at most {history}"
                        if self.start_time is None else "train and test bars together must fit in the date range"
                    )
                unknown = sorted(set(search.grid) - {"zscore_bars"})
                if unknown:
                    raise ValueError("composite: single-coin grid accepts zscore_bars only")
                candidates = sorted(set(search.grid["zscore_bars"]))
                if any(not 10 <= value <= 500 for value in candidates):
                    raise ValueError("composite: zscore_bars grid values must be between 10 and 500")
                longest = max(component.period for component in score.components) + max(candidates) - 1
                if search.train_bars < 2 * longest:
                    raise ValueError("composite: train bars must be at least twice the longest warm-up")
                if (
                    score.weighting == "ic"
                    and search.train_bars < 2 * longest + score.ic_horizon + 1
                ):
                    raise ValueError("composite: train bars must include the IC horizon and boundary bars")
                folds = (history - search.train_bars) // search.test_bars
                if len(candidates) * folds * search.train_bars > COMPOSITE_WALK_FORWARD_BUDGET:
                    raise ValueError("composite: walk-forward search exceeds the 125,000 simulation budget")
            return self
        if self.rotation is not None:
            forbidden = {
                key for key in ("strategy", "params", "portfolio", "risk_pct", "composite")
                if getattr(self, key) is not None
            }
            if forbidden:
                raise ValueError(f"rotation cannot be combined with {', '.join(sorted(forbidden))}")
            rotation = self.rotation
            if rotation.symbols[0] != self.symbol:
                raise ValueError("rotation: the first symbol must be the run's symbol")
            composite_score = rotation.composite if rotation.feature == "composite" else None
            if composite_score is not None and composite_score.weighting == "ic":
                if self.walk_forward is None:
                    raise ValueError("composite: IC weighting requires walk-forward")
                if len(rotation.symbols) < 3:
                    raise ValueError("composite: rotation IC weighting requires at least 3 symbols")
            history = WALK_FORWARD_MAX_BARS
            if self.start_time is not None or self.end_time is not None:
                if self.start_time is None or self.end_time is None:
                    raise ValueError("a date range needs both a start and an end")
                step = INTERVAL_SECONDS[self.interval]
                history = -(-self.end_time // step) - -(-self.start_time // step)
                if history < 2:
                    raise ValueError("date range must cover at least two bars")
                if history > RANGE_MAX_BARS:
                    raise ValueError(f"date range must cover at most {RANGE_MAX_BARS} bars")
            search = self.walk_forward
            if search is not None:
                if search.train_bars + search.test_bars > history:
                    raise ValueError(
                        f"train and test bars together must be at most {history}"
                        if self.start_time is None else "train and test bars together must fit in the date range"
                    )
                try:
                    combinations = rotation_parameter_grid(rotation, search.grid)
                except ValueError as exc:
                    raise ValueError(str(exc)) from exc
                longest_indicator = max(
                    (
                        max(candidate["period"] for candidate in combinations)
                        if rotation.feature != "composite"
                        else max(component.period for component in rotation.composite.components)
                    ),
                    rotation.regime_sma or 0,
                    ATR_PERIOD + 1 if rotation.weighting == "inverse_volatility" else 0,
                )
                if search.train_bars < 2 * longest_indicator:
                    raise ValueError("train bars must be at least twice the longest indicator period")
                if (
                    rotation.feature == "composite"
                    and composite_score.weighting == "ic"
                    and search.train_bars
                    < 2 * longest_indicator + composite_score.ic_horizon + 1
                ):
                    raise ValueError("composite: IC train bars must include the horizon and boundary")
                if (
                    rotation.feature == "composite"
                    and rotation.composite.weighting == "ic"
                    and len(rotation.symbols) < 3
                ):
                    raise ValueError("rotation.composite: IC weighting requires at least 3 symbols")
                folds = (history - search.train_bars) // search.test_bars
                budget = len(combinations) * folds * search.train_bars * len(rotation.symbols)
                if budget > 1_000_000:
                    raise ValueError("rotation walk-forward search exceeds the 1,000,000 simulation budget")
            return self
        check_risk_pct(self.risk_pct, self.strategy)
        if self.portfolio is not None:
            coins = self.portfolio.symbols
            if len(set(coins)) != len(coins):
                raise ValueError("portfolio: symbols must be different")
            if coins[0] != self.symbol:
                raise ValueError("portfolio: the first symbol must be the run's symbol")
            if self.strategy == "consensus":
                raise ValueError("portfolio: consensus sizes its entries by tier")
            if self.walk_forward is not None:
                raise ValueError("portfolio: walk-forward runs on one symbol")
            if self.portfolio.rebalance_bars is not None and self.risk_pct is not None:
                raise ValueError("portfolio: rebalancing and volatility sizing cannot be combined")
        history = WALK_FORWARD_MAX_BARS
        if self.start_time is not None or self.end_time is not None:
            if self.start_time is None or self.end_time is None:
                raise ValueError("a date range needs both a start and an end")
            # Candle opens in [start, end): opens sit on multiples of the interval.
            step = INTERVAL_SECONDS[self.interval]
            history = -(-self.end_time // step) - -(-self.start_time // step)
            if history < 2:
                raise ValueError("date range must cover at least two bars")
            if history > RANGE_MAX_BARS:
                raise ValueError(f"date range must cover at most {RANGE_MAX_BARS} bars")
        if self.strategy is None:
            raise ValueError("coin backtests require a strategy")
        if self.params is not None and any(type(value) is not int for value in self.params.values()):
            raise ValueError("strategy parameters must be integers")
        if self.params is None and "params" in self.model_fields_set:
            raise ValueError("strategy parameters cannot be null")
        model = STRATEGY_PARAMS[self.strategy]
        search = self.walk_forward
        if search is not None and self.strategy == "consensus":
            raise ValueError("consensus does not accept walk-forward")
        if search is None:
            self.params = model.model_validate(self.params or {}).model_dump()
            return self
        # Searched parameters replace the fixed ones, so only the combined sets are validated.
        unknown = sorted(set(self.params or {}) - set(model.model_fields))
        if unknown:
            raise ValueError(f"unknown strategy parameters: {', '.join(unknown)}")
        self.params = {name: field.default for name, field in model.model_fields.items()} | (self.params or {})
        if search.train_bars + search.test_bars > history:
            raise ValueError(
                f"train and test bars together must be at most {history}"
                if self.start_time is None else "train and test bars together must fit in the date range"
            )
        combinations = parameter_grid(self.strategy, self.params, search.grid)
        if not combinations:
            raise ValueError("walk-forward grid has no valid parameter set")
        if 2 * max(warmup_bars(self.strategy, candidate) for candidate in combinations) > search.train_bars:
            raise ValueError("train bars must be at least twice the longest indicator period")
        folds = (history - search.train_bars) // search.test_bars
        if len(combinations) * folds * search.train_bars > WALK_FORWARD_BUDGET:
            raise ValueError("walk-forward search is too large; use fewer grid values or folds")
        return self


class BacktestRun(BaseModel):
    id: UUID
    status: RunStatus
    created_at: datetime
    request: BacktestRequest


class BacktestList(BaseModel):
    runs: list[BacktestRun]


class BacktestSummary(BaseModel):
    contract_id: str
    disclaimer: str
    bars: int
    fills: int
    final_equity: Price
    final_position_units: Price
    gross_pnl: SignedDecimal
    net_pnl: SignedDecimal
    total_fees: Price
    max_drawdown: Price
    max_drawdown_peak_time: ChartTime | None
    max_drawdown_trough_time: ChartTime | None
    input_file: str
    input_sha256: str
    execution_model: str | None = None


class BacktestMetrics(BaseModel):
    return_pct: SignedDecimal | None
    max_drawdown_pct: SignedDecimal | None
    sharpe: SignedDecimal | None
    sortino: SignedDecimal | None = None
    round_trips: int
    win_rate: SignedDecimal | None
    exposure_pct: SignedDecimal | None
    buy_hold_return_pct: SignedDecimal | None

    @field_validator("round_trips", mode="before")
    @classmethod
    def normalize_legacy_round_trips(cls, value):
        if isinstance(value, str):
            try:
                decimal_value = Decimal(value)
            except InvalidOperation:
                return value
            if (
                decimal_value.is_finite()
                and decimal_value == decimal_value.to_integral_value()
            ):
                return int(decimal_value)
        return value


class EquityPoint(BaseModel):
    time: ChartTime
    cash: Price
    position_units: Price
    close: Price
    equity: Price
    peak: Price
    drawdown: Price


class SimulatedFill(BaseModel):
    id: int
    signal_time: ChartTime
    fill_time: ChartTime
    side: Literal["BUY", "SELL"]
    units: Price
    price: Price
    notional: Price
    fee: Price
    cash_after: Price
    # Portfolio runs only: the coin traded, and whether its signal or a rebalance caused the fill.
    symbol: str | None = None
    kind: Literal["signal", "rebalance", "hedge_open", "hedge_close"] | None = None


class WalkForwardSegment(BaseModel):
    return_pct: SignedDecimal
    sharpe: SignedDecimal | None
    max_drawdown_pct: SignedDecimal
    fills: int
    # Trading costs inside the window; None on stored runs from before they were recorded.
    # Returns are already net of all of them.
    fees: Price | None = None
    turnover: Price | None = None
    turnover_pct: Price | None = None
    slippage_cost: Price | None = None
    funding_pnl: SignedDecimal | None = None
    cost_pct: SignedDecimal | None = None


class WalkForwardFold(BaseModel):
    train_start: ChartTime
    test_start: ChartTime
    test_end: ChartTime
    params: dict[str, int]
    in_sample: WalkForwardSegment
    out_of_sample: WalkForwardSegment


class WalkForwardReport(BaseModel):
    train_bars: int
    test_bars: int
    objective: Literal["sharpe", "return"]
    combinations: int
    folds: list[WalkForwardFold]
    in_sample_sharpe: SignedDecimal | None
    out_of_sample_sharpe: SignedDecimal | None
    efficiency: SignedDecimal | None
    profitable_folds: int
    # Annualised variance of the train Sharpe across the tried parameter sets, mean over folds.
    sharpe_variance: SignedDecimal | None = None


class ResearchLabHoldout(WalkForwardSegment):
    bars: int
    start_time: ChartTime
    end_time: ChartTime


class ResearchLabCostScenario(WalkForwardSegment):
    fee_rate: Price
    slippage_bps: Price


class ResearchLabReport(BaseModel):
    walk_forward: WalkForwardReport
    holdout: ResearchLabHoldout
    frozen_params: dict[str, int]
    frozen_data_sha256: str
    frozen_at: str
    cost_scenarios: list[ResearchLabCostScenario]
    break_even_fee_rate: str | None
    break_even_slippage_bps: str | None


class Manifest(BaseModel):
    manifest_version: Literal[1]
    created_at: str
    config: dict
    config_sha256: str
    data_sha256: str
    code_version: str
    extra: dict
    data_fingerprint_v2: str | None = None
    policy_version: str | None = None
    freeze_sha256: str | None = None
    frozen_params_sha256: str | None = None


class Robustness(BaseModel):
    """Resampling statistics of a coin run; intervals are 5th to 95th percentile."""
    samples: int
    sharpe_low: SignedDecimal
    sharpe_high: SignedDecimal
    sharpe_p_value: SignedDecimal
    return_low_pct: SignedDecimal
    return_high_pct: SignedDecimal
    trades: int
    drawdown_median_pct: SignedDecimal | None
    drawdown_p95_pct: SignedDecimal | None
    trials: int
    deflated_sharpe: SignedDecimal | None


class HistoryCoverage(BaseModel):
    """The stored closed bars a run or a series covers."""
    first_time: ChartTime
    last_time: ChartTime
    bars: int
    missing_bars: int


STUDY_BUDGET = 3_200_000


class StudyFeature(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StudyFeatureName
    period: Annotated[StrictInt, Field(ge=1, le=500)]


class StudyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbols: Annotated[list[PaperSymbol], Field(min_length=1, max_length=10)]
    interval: StudyInterval
    start_time: Annotated[
        StrictInt, Field(ge=0, le=253402300799, description="UTC Unix seconds"),
    ] | None = None
    end_time: Annotated[
        StrictInt, Field(ge=0, le=253402300799, description="UTC Unix seconds, exclusive"),
    ] | None = None
    features: Annotated[list[StudyFeature], Field(min_length=1, max_length=8)]
    horizons: Annotated[list[Annotated[StrictInt, Field(ge=1, le=100)]], Field(min_length=1, max_length=4)]
    split_pct: Annotated[StrictInt, Field(ge=50, le=90)] = 70

    @model_validator(mode="after")
    def validate_study(self) -> "StudyRequest":
        if len(set(self.symbols)) != len(self.symbols):
            raise ValueError("symbols must be distinct")
        if len(set(self.horizons)) != len(self.horizons):
            raise ValueError("horizons must be distinct")
        keys = [(feature.name, feature.period) for feature in self.features]
        if len(set(keys)) != len(keys):
            raise ValueError("features must be distinct")
        for feature in self.features:
            minimum, maximum = STUDY_FEATURE_PERIODS[feature.name]
            if not minimum <= feature.period <= maximum:
                raise ValueError(f"{feature.name} period must be between {minimum} and {maximum}")

        range_bars = 1000
        if self.start_time is not None or self.end_time is not None:
            if self.start_time is None or self.end_time is None:
                raise ValueError("a date range needs both a start and an end")
            step = INTERVAL_SECONDS[self.interval]
            range_bars = -(-self.end_time // step) - -(-self.start_time // step)
            if range_bars < 2:
                raise ValueError("date range must cover at least two bars")
            if range_bars > RANGE_MAX_BARS:
                raise ValueError(f"date range must cover at most {RANGE_MAX_BARS} bars")
        budget = len(self.symbols) * range_bars * len(self.features) * len(self.horizons)
        if budget > STUDY_BUDGET:
            raise ValueError(f"study exceeds the {STUDY_BUDGET} calculation budget")
        return self


class StudyRun(BaseModel):
    id: UUID
    status: RunStatus
    created_at: datetime
    request: StudyRequest


class StudyList(BaseModel):
    studies: list[StudyRun]


class StudySegment(BaseModel):
    ic: SignedDecimal | None
    t_stat: SignedDecimal | None
    p_value: Price | None
    hit_rate: Price | None
    spread_pct: SignedDecimal | None
    samples: int


class StudyRow(BaseModel):
    feature: StudyFeatureName
    period: int
    horizon: int
    mode: Literal["time_series", "cross_section"]
    in_sample: StudySegment
    out_of_sample: StudySegment
    q_value: Price | None
    verdict: Literal["confirmed", "in_sample_only", "none"]


class StudyReport(BaseModel):
    bars: int
    symbols: int
    split_time: ChartTime
    history: HistoryCoverage
    tests: int
    rows: list[StudyRow]


class StudyDetail(StudyRun):
    result: StudyReport | None
    error: str | None


class PortfolioSymbol(BaseModel):
    symbol: str
    fills: int
    # Realised and unrealised, fees included.
    net_pnl: SignedDecimal
    # Mean share of the portfolio's equity held in this coin.
    average_weight_pct: SignedDecimal
    buy_hold_return_pct: SignedDecimal


class PortfolioReport(BaseModel):
    weighting: Literal["equal", "inverse_volatility"]
    rebalance_bars: int | None
    rebalances: int
    symbols: list[PortfolioSymbol]
    # Pearson correlation of per-bar close returns, in the order of `symbols`.
    correlation: list[list[SignedDecimal | None]]


class RotationRiskIntent(BaseModel):
    """One detailed-simulation spot decision (Vibe-Trading learnings item 1).

    Weights are capital fractions as decimal text. `proposed_weights` is
    the raw allocator target after the allocation coefficient, before the
    VaR scale, reduce-only, next-open and clipping gates; None means the
    decision exited or was blocked before a target existed. Spot
    allocator/gate intents only — hedge opens are not recorded here.
    """

    decision_bar_open_ts: ChartTime
    fold_index: int | None = None
    halted_before: bool
    reduce_only_before: bool
    pre_weights: dict[str, Price]
    proposed_weights: dict[str, Price] | None
    increase_symbols: list[str]
    executed_increase_symbols: list[str]
    reason: str | None = None


class RotationReport(BaseModel):
    feature: RotationFeatureName
    period: int | None
    direction: Literal["high", "low"]
    top_k: int
    absolute_filter: bool
    regime_sma: int | None
    decisions: int | None = None
    average_holdings: SignedDecimal
    cash_rebalances: int
    held_rebalances: dict[str, int]
    last_selection: list[str]
    # Hedge overlay (design/short-hedge §6); None when the hedge is disabled.
    hedge_fills: int | None = None
    hedge_realized_pnl: SignedDecimal | None = None
    hedge_funding_pnl: SignedDecimal | None = None
    hedge_max_adverse_excursion_pct: SignedDecimal | None = None
    hedge_bars_open: int | None = None
    # Policy v2 offline breadth/cap diagnostics (plan v3 §7.2.9); defaults
    # keep older results valid, and all stay at their defaults when
    # enforce_policy_caps is off.
    policy_caps_enforced: bool = False
    breadth_skipped_rebalances: int = 0
    breadth_skip_reasons: list[str] = []
    policy_notes: list[str] = []
    cap_breach_rebalances: int = 0
    turnover_breach_rebalances: int = 0
    post_fill_breach_pct: SignedDecimal | None = None
    max_pre_fill_drift_pct: SignedDecimal | None = None
    post_fill_reconciliation_sells: int = 0
    gate_eligible: bool | None = None
    allocation: str | None = None
    allocation_solver_failures: int | None = None
    allocation_fallback_rebalances: int | None = None
    # Item 1 evidence: rebalances that entered the solver block (the
    # solve-rate denominator) and per-decision spot risk intents. None
    # means not recorded (older reports, non-allocator runs); 0 / []
    # mean recorded with none eligible / none in scope.
    allocation_eligible_rebalances: int | None = None
    risk_intents: list[RotationRiskIntent] | None = None
    risk_halt_latched: bool | None = None

    @model_serializer(mode="wrap")
    def serialize_rotation(self, handler: SerializerFunctionWrapHandler):
        """Emit allocator diagnostics only for opt-in reports."""
        data = handler(self)
        if self.allocation is None:
            for name in (
                "allocation", "allocation_solver_failures", "allocation_fallback_rebalances",
                "allocation_eligible_rebalances", "risk_intents", "risk_halt_latched",
            ):
                data.pop(name, None)
        return data


class CompositeFoldReport(BaseModel):
    test_start: ChartTime
    ics: list[SignedDecimal | None]
    weights: list[SignedDecimal]


class CompositeReport(BaseModel):
    mode: Literal["cross_section", "time_series"]
    components: list[CompositeComponent]
    weighting: Literal["equal", "ic"]
    ic_horizon: int
    weights: list[SignedDecimal]
    folds: list[CompositeFoldReport] | None = None


class LogisticFoldReport(BaseModel):
    test_start: ChartTime
    train_samples: int
    positive_rate: SignedDecimal | None
    intercept: SignedDecimal | None
    coefficients: list[SignedDecimal] | None
    test_samples: int
    test_accuracy: SignedDecimal | None
    test_log_loss: SignedDecimal | None


class LogisticReport(BaseModel):
    features: list[LogisticFeature]
    horizon: int
    l2: SignedDecimal
    folds: list[LogisticFoldReport]
    test_samples: int
    test_accuracy: SignedDecimal | None
    test_log_loss: SignedDecimal | None
    baseline_log_loss: SignedDecimal | None


class BacktestResult(BaseModel):
    summary: BacktestSummary
    equity_curve: list[EquityPoint]
    fills: list[SimulatedFill]
    metrics: BacktestMetrics | None = None
    walk_forward: WalkForwardReport | None = None
    history: HistoryCoverage | None = None
    robustness: Robustness | None = None
    portfolio: PortfolioReport | None = None
    rotation: RotationReport | None = None
    composite: CompositeReport | None = None
    logistic: LogisticReport | None = None
    research_lab: ResearchLabReport | None = None
    manifest: Manifest | None = None


class BacktestDetail(BacktestRun):
    result: BacktestResult | None
    error: str | None


ExchangeMode = Literal["paper", "testnet", "live"]
LiveOrderType = Literal["MARKET", "LIMIT"]
LiveOrderStatus = Literal[
    "pending_submit", "new", "partially_filled", "filled", "cancelled", "rejected", "expired", "unknown",
]
LiveLimit = Annotated[str, Field(pattern=r"^[0-9]{1,7}(?:\.[0-9]{1,8})?$")]


class LiveOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: PaperSymbol
    side: PaperSide
    type: LiveOrderType
    quantity: PaperQuantity
    limit_price: PaperLimitPrice | None = None
    client_request_id: UUID | None = None

    @model_validator(mode="after")
    def validate_order(self) -> "LiveOrderRequest":
        if Decimal(self.quantity) <= 0:
            raise ValueError("quantity must be positive")
        if self.type == "LIMIT":
            if self.limit_price is None or Decimal(self.limit_price) <= 0:
                raise ValueError("limit price is required and must be positive")
        elif "limit_price" in self.model_fields_set:
            raise ValueError("market orders cannot include a limit price")
        return self


class LiveOrder(BaseModel):
    id: UUID
    mode: ExchangeMode
    client_order_id: str
    exchange_order_id: int | None
    symbol: PaperSymbol
    side: PaperSide
    type: LiveOrderType
    quantity: Price
    limit_price: Price | None
    status: LiveOrderStatus
    filled_quantity: Price
    quote_quantity: Price
    reject_reason: str | None
    bot_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class LiveOrderList(BaseModel):
    orders: list[LiveOrder]


class LiveFill(BaseModel):
    trade_id: int
    order_id: UUID
    symbol: PaperSymbol
    side: PaperSide
    price: Price
    quantity: Price
    fee: Price
    fee_asset: str
    filled_at: datetime


class LiveActivity(BaseModel):
    orders: list[LiveOrder]
    fills: list[LiveFill]


class LiveAccount(BaseModel):
    mode: ExchangeMode
    balances: list[PaperBalance]
    equity_usdt: Price


class LiveRiskSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    live_enabled: bool
    max_order_notional_usdt: LiveLimit
    max_position_notional_usdt: LiveLimit
    max_total_exposure_usdt: LiveLimit
    max_open_orders: Annotated[int, Field(ge=1, le=50)]
    daily_loss_limit_usdt: LiveLimit
    # Required when enabling orders or loosening any live risk limit.
    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)] | None = None

    @model_validator(mode="after")
    def validate_limits(self) -> "LiveRiskSettingsUpdate":
        for name in (
            "max_order_notional_usdt", "max_position_notional_usdt",
            "max_total_exposure_usdt", "daily_loss_limit_usdt",
        ):
            if Decimal(getattr(self, name)) <= 0:
                raise ValueError(f"{name} must be positive")
        return self


class PasswordConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)] | None = None


class PaperBotStatusRequest(PasswordConfirmation):
    research_run_id: UUID | None = None


class LiveRiskStatus(BaseModel):
    live_enabled: bool
    max_order_notional_usdt: Price
    max_position_notional_usdt: Price
    max_total_exposure_usdt: Price
    max_open_orders: int
    daily_loss_limit_usdt: Price
    halted: bool
    halted_at: datetime | None
    halt_reason: str | None


class LiveHaltStatus(LiveRiskStatus):
    cancelled_orders: int
    failed_cancels: int


class TradingControls(BaseModel):
    global_halt: bool
    exchange_halt: bool
    reason: str | None
    set_by: str | None
    set_at: datetime | None


class GlobalHaltStatus(TradingControls):
    cancelled_orders: int
    failed_cancels: int


class LiveCredentialsUpdate(BaseModel):
    """Write-only: the key and secret are never returned."""
    model_config = ConfigDict(extra="forbid")

    api_key: Annotated[SecretStr, Field(min_length=16, max_length=128)]
    api_secret: Annotated[SecretStr, Field(min_length=16, max_length=128)]
    password: Annotated[SecretStr, Field(min_length=1, max_length=1024)]

    @model_validator(mode="after")
    def validate_keys(self) -> "LiveCredentialsUpdate":
        for value in (self.api_key, self.api_secret):
            if not value.get_secret_value().isascii() or not value.get_secret_value().isalnum():
                raise ValueError("API key and secret must be letters and digits")
        return self


class LiveStatus(BaseModel):
    mode: ExchangeMode
    # "mainnet" (real money) only in `live` mode.
    sandbox: Literal["testnet", "demo", "mainnet"]
    credentials_configured: bool
    # "user": the caller's own stored key; "shared": the key from the environment.
    credentials_source: Literal["user", "shared"] | None = None
    credentials_key_hint: str | None = None
    credentials_storage: bool = False
    controls: TradingControls
    risk: LiveRiskStatus
    open_breaks: int
    reconciled_at: datetime | None


class ReconciliationBreak(BaseModel):
    id: UUID
    kind: str
    ref: str
    detail: dict
    created_at: datetime
    resolved_at: datetime | None


class ReconciliationBreakList(BaseModel):
    breaks: list[ReconciliationBreak]
