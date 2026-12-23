from os import environ

from sqlalchemy import (
    UUID, BigInteger, Boolean, CheckConstraint, Column, Date, DateTime, ForeignKey,
    Index, Integer, LargeBinary, MetaData, Numeric, SmallInteger, String, Table, Text, UniqueConstraint, func, text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import create_async_engine
from pgvector.sqlalchemy import Vector

metadata = MetaData()
admins = Table(
    "admins",
    metadata,
    Column("username", String(128), primary_key=True),
    Column("password_hash", String(128), nullable=False),
)
sessions = Table(
    "admin_sessions",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
)
candles = Table(
    "candles",
    metadata,
    Column("exchange", String(32), primary_key=True),
    Column("market", String(32), primary_key=True),
    Column("symbol", String(16), primary_key=True),
    Column("timeframe", String(8), primary_key=True),
    Column("open_ts", DateTime(timezone=True), primary_key=True),
    Column("open", Numeric, nullable=False),
    Column("high", Numeric, nullable=False),
    Column("low", Numeric, nullable=False),
    Column("close", Numeric, nullable=False),
    Column("volume", Numeric, nullable=False),
    Column("taker_buy_volume", Numeric),
    Column("is_closed", Boolean, nullable=False),
    Column("signal", SmallInteger, nullable=False),
)
funding_rates = Table(
    "funding_rates",
    metadata,
    Column("symbol", String(16), primary_key=True),
    Column("funding_time", DateTime(timezone=True), primary_key=True),
    Column("rate", Numeric, nullable=False),
)
backtests = Table(
    "backtest_runs",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("status", String(12), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("request", JSONB, nullable=False),
    Column("result", JSONB(none_as_null=True)),
    Column("error", String(64)),
)
Index("ix_backtest_runs_owner_created", backtests.c.username, backtests.c.created_at, backtests.c.id)

studies = Table(
    "alpha_studies",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("status", String(12), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("started_at", DateTime(timezone=True)),
    Column("request", JSONB, nullable=False),
    Column("result", JSONB(none_as_null=True)),
    Column("error", String(64)),
)
Index("ix_alpha_studies_owner_created", studies.c.username, studies.c.created_at, studies.c.id)

candle_identity = ("exchange", "market", "symbol", "timeframe", "open_ts")
candle_outbox = Table(
    "candle_outbox",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("exchange", String(32), nullable=False),
    Column("market", String(32), nullable=False),
    Column("symbol", String(16), nullable=False),
    Column("timeframe", String(8), nullable=False),
    Column("open_ts", DateTime(timezone=True), nullable=False),
    Column("published_at", DateTime(timezone=True)),
    Column("stream_message_id", String(64)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    UniqueConstraint(*candle_identity),
)
Index(
    "ix_candle_outbox_unpublished",
    candle_outbox.c.exchange,
    candle_outbox.c.market,
    candle_outbox.c.open_ts,
    candle_outbox.c.id,
    postgresql_where=candle_outbox.c.published_at.is_(None),
)
processed_candle_events = Table(
    "processed_candle_events",
    metadata,
    Column("event_id", ForeignKey("candle_outbox.id"), primary_key=True),
    Column("consumer_group", String(64), primary_key=True, server_default="paper-strategy"),
    Column("processed_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
candle_dead_letters = Table(
    "candle_dead_letters",
    metadata,
    Column("stream", String(128), primary_key=True),
    Column("consumer_group", String(64), primary_key=True, server_default="paper-strategy"),
    Column("message_id", String(64), primary_key=True),
    Column("event_id", UUID, index=True),
    Column("error_code", String(32), nullable=False),
    Column("deliveries", Integer, nullable=False),
    Column("recorded_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
market_series_state = Table(
    "market_series_state",
    metadata,
    Column("exchange", String(32), primary_key=True),
    Column("market", String(32), primary_key=True),
    Column("symbol", String(16), primary_key=True),
    Column("timeframe", String(8), primary_key=True),
    Column("status", String(12), nullable=False),
    Column("last_closed_open_ts", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint("status IN ('backfilling', 'live', 'gap')"),
)
paper_orders = Table(
    "paper_orders",
    metadata,
    Column("event_id", ForeignKey("candle_outbox.id"), primary_key=True),
    Column("side", String(4), nullable=False),
    Column("signal_time", DateTime(timezone=True), nullable=False),
    Column("quantity", Numeric, nullable=False),
    CheckConstraint("side IN ('BUY', 'SELL')"),
    CheckConstraint("quantity > 0"),
)
paper_fills = Table(
    "paper_fills",
    metadata,
    Column("order_id", ForeignKey("paper_orders.event_id"), primary_key=True),
    Column("fill_time", DateTime(timezone=True), nullable=False),
    Column("price", Numeric, nullable=False),
    Column("fee", Numeric, nullable=False),
    CheckConstraint("price > 0"),
)
paper_balances = Table(
    "paper_balances",
    metadata,
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True),
    Column("asset", String(16), primary_key=True),
    Column("free", Numeric, nullable=False, server_default="0"),
    Column("locked", Numeric, nullable=False, server_default="0"),
    CheckConstraint("free >= 0"),
    CheckConstraint("locked >= 0"),
)
paper_risk_settings = Table(
    "paper_risk_settings",
    metadata,
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True),
    Column("max_order_notional_usdt", Numeric, nullable=False, server_default="5000"),
    Column("max_position_pct", Numeric, nullable=False, server_default="50"),
    Column("daily_loss_limit_usdt", Numeric, nullable=False, server_default="500"),
    Column("max_hedge_margin_pct", Numeric, nullable=False, server_default="25"),
    Column("halted", Boolean, nullable=False, server_default="false"),
    Column("halted_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint("max_order_notional_usdt > 0 AND daily_loss_limit_usdt > 0"),
    CheckConstraint("max_position_pct > 0 AND max_position_pct <= 100"),
    CheckConstraint("max_hedge_margin_pct > 0 AND max_hedge_margin_pct <= 100"),
)
paper_equity_snapshots = Table(
    "paper_equity_snapshots",
    metadata,
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True),
    Column("day", Date, primary_key=True),
    Column("equity_usdt", Numeric, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
paper_bots = Table(
    "paper_bots",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("name", String(64), nullable=False),
    Column("symbol", String(16), nullable=False),
    Column("interval", String(8), nullable=False),
    Column("strategy", String(32), nullable=False),
    Column("params", JSONB, nullable=False),
    Column("signal_spec", JSONB),
    Column("rotation_spec", JSONB),
    Column("order_notional_usdt", Numeric, nullable=False),
    # The bot's own paper capital for performance accounting; fixed at creation (ADR 042).
    Column("capital_usdt", Numeric),
    Column("status", String(12), nullable=False),
    Column("position_qty", Numeric, nullable=False, server_default="0"),
    Column("venue", String(8), nullable=False, server_default="paper"),
    Column("state", JSONB, nullable=False, server_default="{}"),
    Column("risk_pct", Numeric),
    # The walk-forward run that chose the bot's parameters; gone when that run is deleted.
    Column("research_run_id", ForeignKey("backtest_runs.id", ondelete="SET NULL")),
    Column("last_candle_open_ts", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint("interval IN ('1m', '15m', '1h', '4h', '1d')", name="ck_paper_bots_interval"),
    CheckConstraint(
        "strategy IN ('sma_cross', 'rsi_reversion', 'ma_deviation', 'consensus', 'breakout', 'momentum', "
        "'composite', 'rotation')",
        name="ck_paper_bots_strategy",
    ),
    CheckConstraint("order_notional_usdt > 0"),
    CheckConstraint("status IN ('running', 'stopped')"),
    CheckConstraint("position_qty >= 0"),
    CheckConstraint("venue IN ('paper', 'exchange', 'live')", name="ck_paper_bots_venue"),
    CheckConstraint("risk_pct > 0 AND risk_pct <= 100", name="ck_paper_bots_risk_pct"),
    CheckConstraint("capital_usdt > 0", name="ck_paper_bots_capital_usdt"),
)
Index("ix_paper_bots_owner_created", paper_bots.c.username, paper_bots.c.created_at)

paper_trade_orders = Table(
    "paper_trade_orders",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("symbol", String(16), nullable=False),
    Column("side", String(4), nullable=False),
    Column("type", String(16), nullable=False),
    Column("quantity", Numeric, nullable=False),
    Column("limit_price", Numeric),
    Column("stop_price", Numeric),
    Column("triggered_at", DateTime(timezone=True)),
    Column("reserved", Numeric, nullable=False, server_default="0"),
    Column("status", String(16), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("filled_quantity", Numeric, nullable=False, server_default="0"),
    Column("fill_price", Numeric),
    Column("fee", Numeric),
    Column("filled_at", DateTime(timezone=True)),
    Column("bot_id", ForeignKey("paper_bots.id", ondelete="SET NULL")),
    CheckConstraint("side IN ('BUY', 'SELL')"),
    CheckConstraint("type IN ('MARKET', 'LIMIT', 'STOP_LIMIT')"),
    CheckConstraint("quantity > 0"),
    CheckConstraint("limit_price IS NULL OR limit_price > 0"),
    CheckConstraint(
        "(type = 'MARKET' AND limit_price IS NULL AND stop_price IS NULL) OR "
        "(type = 'LIMIT' AND limit_price IS NOT NULL AND stop_price IS NULL) OR "
        "(type = 'STOP_LIMIT' AND limit_price IS NOT NULL AND stop_price IS NOT NULL)",
    ),
    CheckConstraint("stop_price IS NULL OR stop_price > 0"),
    CheckConstraint("reserved >= 0"),
    CheckConstraint("status IN ('open', 'partially_filled', 'filled', 'cancelled')"),
    CheckConstraint("filled_quantity >= 0 AND filled_quantity <= quantity"),
)

paper_trade_fills = Table(
    "paper_trade_fills",
    metadata,
    Column("order_id", ForeignKey("paper_trade_orders.id", ondelete="CASCADE"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("price", Numeric, nullable=False),
    Column("quantity", Numeric, nullable=False),
    Column("fee", Numeric, nullable=False),
    Column("liquidity", String(5), nullable=False),
    Column("filled_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("price > 0 AND quantity > 0 AND fee >= 0"),
    CheckConstraint("liquidity IN ('maker', 'taker')"),
)
Index(
    "ix_paper_trade_orders_owner_created",
    paper_trade_orders.c.username,
    paper_trade_orders.c.created_at.desc(),
    paper_trade_orders.c.id,
)
# Append-only journal of paper-account balance movements (spot settlement
# batches and hedge open/funding/close), written in the same transaction as
# the balance move it records. bot_id/order_id carry no foreign key so the
# trace survives bot or order deletion; username likewise outlives the admin.
# free_delta/locked_delta are the USDT cash deltas; base-asset deltas for
# spot settlements live in detail. History before migration 0033 is not
# journaled and cannot be reconstructed from fills and hedge state alone.
paper_account_movements = Table(
    "paper_account_movements",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("event_key", String(160), nullable=False, unique=True),
    Column("username", String(128), nullable=False),
    Column("bot_id", UUID),
    Column("order_id", UUID),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    Column("kind", String(24), nullable=False),
    Column("free_delta", Numeric, nullable=False),
    Column("locked_delta", Numeric, nullable=False),
    Column("fee_usdt", Numeric, nullable=False, server_default="0"),
    Column("detail", JSONB, nullable=False),
    CheckConstraint(
        "kind IN ('spot_settlement', 'hedge_open', 'hedge_funding', 'hedge_close')",
        name="ck_paper_account_movements_kind",
    ),
    CheckConstraint("fee_usdt >= 0", name="ck_paper_account_movements_fee"),
)
Index(
    "ix_paper_account_movements_owner_occurred",
    paper_account_movements.c.username,
    paper_account_movements.c.occurred_at,
    paper_account_movements.c.id,
)
Index(
    "ix_paper_account_movements_bot_occurred",
    paper_account_movements.c.bot_id,
    paper_account_movements.c.occurred_at,
)
# Explicit stand-aside marks for paper rotation bots: one row per decision
# candle where the bot was due to rebalance, had sufficient data, and held
# and targeted nothing with the hedge closed and no intent waiting. Written
# in the decision transaction from migration 0034 onward only; earlier
# empty-target decisions left no mark and stay unknown, never inferred.
# bot_id carries no foreign key so the trace survives bot deletion.
paper_rotation_decisions = Table(
    "paper_rotation_decisions",
    metadata,
    Column("bot_id", UUID, nullable=False),
    Column("candle_open_ts", DateTime(timezone=True), nullable=False),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
    Column("outcome", String(24), nullable=False),
    Column("reason", String(64), nullable=False),
    CheckConstraint(
        "outcome IN ('stand_aside')",
        name="ck_paper_rotation_decisions_outcome",
    ),
    UniqueConstraint("bot_id", "candle_open_ts"),
)
paper_bot_events = Table(
    "paper_bot_events",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("bot_id", ForeignKey("paper_bots.id", ondelete="CASCADE"), nullable=False),
    Column("candle_open_ts", DateTime(timezone=True), nullable=False),
    Column("action", String(12), nullable=False),
    Column("order_id", ForeignKey("paper_trade_orders.id", ondelete="SET NULL")),
    Column("detail", String(64)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint("action IN ('BUY', 'SELL', 'REJECTED')"),
    UniqueConstraint("bot_id", "candle_open_ts"),
)

paper_bot_intents = Table(
    "paper_bot_intents",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("bot_id", ForeignKey("paper_bots.id", ondelete="CASCADE"), nullable=False),
    Column("exchange", String(32), nullable=False),
    Column("market", String(32), nullable=False),
    Column("symbol", String(32), nullable=False),
    Column("timeframe", String(8), nullable=False),
    Column("open_ts", DateTime(timezone=True), nullable=False),
    Column("action", String(4), nullable=False),
    Column("status", String(12), nullable=False, server_default="pending"),
    Column("order_id", ForeignKey("paper_trade_orders.id", ondelete="SET NULL")),
    Column("detail", String(64)),
    Column("target_notional", Numeric),
    Column("policy_version", String(64)),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("executed_at", DateTime(timezone=True)),
    CheckConstraint("action IN ('BUY', 'SELL')", name="ck_paper_bot_intents_action"),
    CheckConstraint(
        "status IN ('pending', 'placed', 'rejected', 'expired', 'cancelled')",
        name="ck_paper_bot_intents_status",
    ),
    UniqueConstraint(
        "bot_id", "exchange", "market", "symbol", "timeframe", "open_ts", "action",
        name="uq_paper_bot_intents_identity",
    ),
)
Index(
    "ix_paper_bot_intents_pending", paper_bot_intents.c.created_at,
    postgresql_where=paper_bot_intents.c.status == "pending",
)

knowledge_sources = Table(
    "knowledge_sources",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("url", Text, nullable=False, unique=True),
    Column("title", Text),
    Column("status", String(16), nullable=False),
    Column("error", String(64)),
    Column("content_sha256", String(64)),
    Column("embedding_model", String(128)),
    Column("ingest_generation", Integer, nullable=False, server_default="0"),
    Column("chunks_count", Integer, nullable=False, server_default="0"),
    Column("last_crawled_at", DateTime(timezone=True)),
    Column("created_by", ForeignKey("admins.username"), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint("status IN ('pending', 'ingesting', 'ready', 'failed')"),
)
Index("ix_knowledge_sources_status_crawled", knowledge_sources.c.status, knowledge_sources.c.last_crawled_at)

knowledge_chunks = Table(
    "knowledge_chunks",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("source_id", ForeignKey("knowledge_sources.id", ondelete="CASCADE"), nullable=False),
    Column("ord", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("embedding", Vector(768), nullable=False),
    UniqueConstraint("source_id", "ord"),
)
Index(
    "ix_knowledge_chunks_embedding",
    knowledge_chunks.c.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)

knowledge_queries = Table(
    "knowledge_queries",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("question", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("citations", JSONB, nullable=False),
    Column("model", String(128), nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
Index("ix_knowledge_queries_owner_created", knowledge_queries.c.username, knowledge_queries.c.created_at)

live_risk_settings = Table(
    "live_risk_settings",
    metadata,
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True),
    Column("live_enabled", Boolean, nullable=False, server_default="false"),
    Column("max_order_notional_usdt", Numeric, nullable=False, server_default="50"),
    Column("max_position_notional_usdt", Numeric, nullable=False, server_default="200"),
    Column("max_total_exposure_usdt", Numeric, nullable=False, server_default="500"),
    Column("max_open_orders", Integer, nullable=False, server_default="5"),
    Column("daily_loss_limit_usdt", Numeric, nullable=False, server_default="50"),
    Column("halted", Boolean, nullable=False, server_default="false"),
    Column("halted_at", DateTime(timezone=True)),
    Column("halt_reason", String(64)),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint(
        "max_order_notional_usdt > 0 AND max_position_notional_usdt > 0 AND "
        "max_total_exposure_usdt > 0 AND max_open_orders > 0 AND daily_loss_limit_usdt > 0",
        name="ck_live_risk_settings_positive",
    ),
)
live_equity_snapshots = Table(
    "live_equity_snapshots",
    metadata,
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True),
    Column("day", Date, primary_key=True),
    Column("sandbox", String(16), primary_key=True, server_default="testnet"),
    Column("equity_usdt", Numeric, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
# One row: what the Telegram notifier has already sent.
telegram_state = Table(
    "telegram_state",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("cursor", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("report_day", Date),
    CheckConstraint("id = 1", name="ck_telegram_state_single"),
)
trading_controls = Table(
    "trading_controls",
    metadata,
    Column("id", SmallInteger, primary_key=True),
    Column("global_halt", Boolean, nullable=False, server_default="false"),
    Column("reason", String(64)),
    Column("set_by", String(128)),
    Column("set_at", DateTime(timezone=True)),
    Column("adapter_failures", Integer, nullable=False, server_default="0"),
    Column("exchange_halt", Boolean, nullable=False, server_default="false"),
    Column("sandbox", String(16), nullable=False, server_default="testnet"),
    Column("reconciled_at", DateTime(timezone=True)),
    CheckConstraint("id = 1", name="ck_trading_controls_single_row"),
)
live_orders = Table(
    "live_orders",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), nullable=False),
    Column("mode", String(8), nullable=False),
    Column("client_order_id", String(36), nullable=False, unique=True),
    Column("exchange_order_id", BigInteger),
    Column("symbol", String(16), nullable=False),
    Column("side", String(4), nullable=False),
    Column("type", String(8), nullable=False),
    Column("quantity", Numeric, nullable=False),
    Column("limit_price", Numeric),
    Column("status", String(16), nullable=False),
    Column("filled_quantity", Numeric, nullable=False, server_default="0"),
    Column("quote_quantity", Numeric, nullable=False, server_default="0"),
    Column("reject_reason", String(64)),
    Column("bot_id", ForeignKey("paper_bots.id", ondelete="SET NULL"), index=True),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    CheckConstraint("mode IN ('testnet', 'live')", name="ck_live_orders_mode"),
    CheckConstraint("side IN ('BUY', 'SELL')", name="ck_live_orders_side"),
    CheckConstraint("type IN ('MARKET', 'LIMIT')", name="ck_live_orders_type"),
    CheckConstraint(
        "status IN ('pending_submit', 'new', 'partially_filled', 'filled', 'cancelled', "
        "'rejected', 'expired', 'unknown')",
        name="ck_live_orders_status",
    ),
    CheckConstraint("quantity > 0 AND filled_quantity >= 0", name="ck_live_orders_quantity"),
)
Index("ix_live_orders_owner_created", live_orders.c.username, live_orders.c.created_at)
live_fills = Table(
    "live_fills",
    metadata,
    Column("symbol", String(16), primary_key=True),
    Column("trade_id", BigInteger, primary_key=True),
    Column("order_id", ForeignKey("live_orders.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("price", Numeric, nullable=False),
    Column("quantity", Numeric, nullable=False),
    Column("fee", Numeric, nullable=False),
    Column("fee_asset", String(16), nullable=False),
    Column("liquidity", String(5), nullable=False),
    Column("traded_at", DateTime(timezone=True), nullable=False),
)
exchange_credentials = Table(
    "exchange_credentials",
    metadata,
    Column("username", ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True),
    Column("sandbox", String(16), nullable=False),
    # nonce || AES-256-GCM ciphertext, bound to (username, sandbox, column).
    Column("api_key", LargeBinary, nullable=False),
    Column("api_secret", LargeBinary, nullable=False),
    Column("key_hint", String(4), nullable=False),
    # The exchange's ID of the account behind the key; NULL when it is not known.
    Column("account_id", String(32)),
    Column("failures", Integer, nullable=False, server_default="0"),
    Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)
training_trades = Table(
    "training_trades", metadata,
    Column("id", UUID, primary_key=True),
    Column("sandbox", String(8), nullable=False),
    Column("account", String(64), nullable=False),
    Column("symbol", String(32), nullable=False),
    Column("setup", String(32), nullable=False),
    Column("state", String(12), nullable=False),
    Column("details", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("closed_at", DateTime(timezone=True)),
    CheckConstraint("sandbox IN ('testnet', 'demo')", name="ck_training_trade_sandbox"),
    CheckConstraint("state IN ('opening', 'open', 'closed', 'unfilled')", name="ck_training_trade_state"),
)
Index("ix_training_trade_closed", training_trades.c.sandbox, training_trades.c.account, training_trades.c.closed_at)
Index("ux_training_active_symbol", training_trades.c.sandbox, training_trades.c.account, training_trades.c.symbol,
      unique=True, postgresql_where=text("state IN ('opening', 'open')"))
training_orders = Table(
    "training_orders", metadata,
    Column("id", UUID, primary_key=True),
    Column("trade_id", UUID, ForeignKey("training_trades.id"), nullable=False, index=True),
    Column("side", String(4), nullable=False),
    Column("reason", String(32), nullable=False),
    Column("state", String(12), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("details", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    CheckConstraint("side IN ('BUY', 'SELL')", name="ck_training_order_side"),
    CheckConstraint("state IN ('pending', 'settled', 'unfilled')", name="ck_training_order_state"),
)
Index("ux_training_pending_order", training_orders.c.trade_id, unique=True, postgresql_where=text("state = 'pending'"))
training_state = Table(
    "training_state", metadata,
    Column("sandbox", String(8), primary_key=True),
    Column("account", String(64), nullable=False),
    Column("status", String(32), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("universe", JSONB, nullable=False),
    Column("marks", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
)
training_news = Table(
    "training_news", metadata,
    Column("sandbox", String(8), primary_key=True),
    Column("observed_at", DateTime(timezone=True), nullable=False),
    Column("sentiment", JSONB, nullable=False),
)
reconciliation_breaks = Table(
    "reconciliation_breaks",
    metadata,
    Column("id", UUID, primary_key=True),
    Column("username", String(128)),
    Column("kind", String(32), nullable=False),
    Column("ref", String(64), nullable=False),
    Column("detail", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
    Column("resolved_at", DateTime(timezone=True)),
)
Index(
    "uq_reconciliation_breaks_open", reconciliation_breaks.c.kind, reconciliation_breaks.c.ref,
    unique=True, postgresql_where=reconciliation_breaks.c.resolved_at.is_(None),
)
# One row per operational check key (backend/ops_health.py); reopened in place.
ops_alerts = Table(
    "ops_alerts",
    metadata,
    Column("key", String(96), primary_key=True),
    Column("kind", String(12), nullable=False),
    Column("severity", String(8), nullable=False),
    Column("status", String(8), nullable=False),
    Column("detail", JSONB, nullable=False),
    Column("opened_at", DateTime(timezone=True), nullable=False),
    Column("last_seen_at", DateTime(timezone=True), nullable=False),
    Column("resolved_at", DateTime(timezone=True)),
    Column("reopen_count", Integer, nullable=False, server_default="0"),
    Column("changed_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("kind IN ('telemetry', 'data', 'process', 'decisions')", name="ck_ops_alerts_kind"),
    CheckConstraint("severity IN ('warning', 'critical')", name="ck_ops_alerts_severity"),
    CheckConstraint(
        "(status = 'open' AND resolved_at IS NULL) OR (status = 'resolved' AND resolved_at IS NOT NULL)",
        name="ck_ops_alerts_status",
    ),
)


audit_log = Table(
    "audit_log",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("username", String(128), nullable=False),
    Column("action", String(48), nullable=False),
    Column("detail", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)


def database_url() -> str:
    return environ["QT_DATABASE_URL"]


def create_engine():
    return create_async_engine(database_url(), pool_pre_ping=True)
