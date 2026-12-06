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


class TrainingNews(BaseModel):
    observed_at: datetime
    sentiment: dict


class TrainingOverview(BaseModel):
    sandbox: Literal["testnet", "demo"] | None
    enabled: bool
    status: str
    updated_at: datetime | None
    universe: list[str]
    positions: list[TrainingTrade]
    by_symbol: dict[str, TrainingStats]
    by_setup: dict[str, TrainingStats]
    news: TrainingNews | None


class TrainingLessons(BaseModel):
    lessons: list[TrainingTrade]
