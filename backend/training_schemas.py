from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class TrainingTrade(BaseModel):
    id: UUID
    symbol: str
    setup: str
    state: Literal["opening", "open", "closed"]
    created_at: datetime
    closed_at: datetime | None
    details: dict


class TrainingStats(BaseModel):
    trades: int
    wins: int
    net_pnl: str
    weight: str


class TrainingPosition(TrainingTrade):
    tick_size: str | None
    mark_at: datetime | None
    current_price: str | None
    unrealized_pnl: str | None
    unrealized_pct: str | None


class TrainingOrder(BaseModel):
    id: UUID
    symbol: str
    side: Literal["BUY", "SELL"]
    created_at: datetime
    quantity: str | None
    filled_quantity: str | None
    price: str | None
    state: Literal["pending", "settled", "unfilled"]


class TrainingFill(BaseModel):
    order_id: UUID
    symbol: str
    side: Literal["BUY", "SELL"]
    quantity: str
    price: str
    filled_at: datetime


class TrainingNews(BaseModel):
    observed_at: datetime
    sentiment: dict


class TrainingOverview(BaseModel):
    sandbox: Literal["testnet", "demo"] | None
    enabled: bool
    status: str
    updated_at: datetime | None
    universe: list[str]
    symbol_mark_price: str | None
    positions: list[TrainingPosition]
    total_unrealized_pnl: str | None
    pending_orders: list[TrainingOrder]
    order_history: list[TrainingOrder]
    recent_fills: list[TrainingFill]
    by_symbol: dict[str, TrainingStats]
    by_setup: dict[str, TrainingStats]
    news: TrainingNews | None


class TrainingLessons(BaseModel):
    lessons: list[TrainingTrade]
