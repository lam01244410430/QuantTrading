import pytest
from pydantic import TypeAdapter, ValidationError

from backend.schemas import (
    CompositeBotCreate, ConsensusBotCreate, MaDeviationBotCreate, PaperBotCreate, PaperBotStatusRequest,
    RsiReversionBotCreate, SmaCrossBotCreate,
)


BOT_REQUEST = TypeAdapter(PaperBotCreate)


def test_bot_status_accepts_an_optional_research_run_uuid():
    run_id = "f6b4d7b1-46fc-4f83-9c38-fb5c30a4a71d"
    assert str(PaperBotStatusRequest(research_run_id=run_id).research_run_id) == run_id
    with pytest.raises(ValidationError):
        PaperBotStatusRequest(research_run_id="latest")


def test_bot_parameter_defaults_are_strategy_specific():
    sma = BOT_REQUEST.validate_python({
        "name": "BTC bot", "symbol": "BTCUSDT", "interval": "15m",
        "strategy": "sma_cross", "order_notional_usdt": "100",
    })
    assert isinstance(sma, SmaCrossBotCreate)
    assert sma.params.model_dump() == {"fast": 7, "slow": 25}
    rsi = BOT_REQUEST.validate_python({
        "name": "RSI bot", "symbol": "ETHUSDT", "interval": "1h",
        "strategy": "rsi_reversion", "order_notional_usdt": "10",
    })
    assert isinstance(rsi, RsiReversionBotCreate)
    assert rsi.params.model_dump() == {"period": 14, "oversold": 30, "overbought": 70}
    dip = {"name": "Dip bot", "symbol": "ETHUSDT", "interval": "1h",
           "strategy": "ma_deviation", "order_notional_usdt": "10"}
    deviation = BOT_REQUEST.validate_python(dip)
    assert isinstance(deviation, MaDeviationBotCreate)
    assert deviation.params.model_dump() == {"period": 25, "entry_pct": 5, "exit_pct": 0, "stop_pct": 10}
    channel = BOT_REQUEST.validate_python({**dip, "strategy": "breakout"})
    assert channel.params.model_dump() == {"period": 20, "exit_period": 10}
    trend = BOT_REQUEST.validate_python({**dip, "strategy": "momentum"})
    assert trend.params.model_dump() == {"period": 20, "entry_pct": 5, "exit_pct": 0}
    for strategy, params in (("breakout", {"exit_period": 21}), ("breakout", {"period": 1}),
                             ("momentum", {"entry_pct": 0}), ("momentum", {"exit_period": 5})):
        with pytest.raises(ValidationError):
            BOT_REQUEST.validate_python({**dip, "strategy": strategy, "params": params})
    desk = {**dip, "strategy": "consensus"}
    consensus = BOT_REQUEST.validate_python(desk)
    assert isinstance(consensus, ConsensusBotCreate)
    assert consensus.params.model_dump() == {
        "tier1_pct": 5, "tier2_pct": 8, "tier3_pct": 40, "stop_loss_pct": 20, "btc_drop_bps": 250,
    }
    for params in ({"tier1_pct": 9}, {"stop_loss_pct": 0}, {"btc_drop_bps": 10}, {"period": 25}):
        with pytest.raises(ValidationError):
            BOT_REQUEST.validate_python({**desk, "params": params})
    for params in ({"entry_pct": 10}, {"exit_pct": 5}, {"period": 4}, {"fast": 7}):
        with pytest.raises(ValidationError):
            BOT_REQUEST.validate_python({**dip, "params": params})


def test_bot_order_notional_minimum_is_ten_usdt():
    body = {
        "name": "Minimum size bot", "symbol": "BTCUSDT", "interval": "15m",
        "strategy": "sma_cross", "order_notional_usdt": "10",
    }
    assert isinstance(BOT_REQUEST.validate_python(body), SmaCrossBotCreate)
    with pytest.raises(ValidationError):
        BOT_REQUEST.validate_python({**body, "order_notional_usdt": "9"})


def test_bot_contract_accepts_one_minute_interval():
    body = {
        "name": "One-minute bot", "symbol": "BTCUSDT", "interval": "1m",
        "strategy": "sma_cross", "params": {"fast": 2, "slow": 3}, "order_notional_usdt": "100",
    }
    assert BOT_REQUEST.validate_python(body).interval == "1m"


@pytest.mark.parametrize("body", [
    {"name": "Bot", "symbol": "BTCUSDT", "interval": "5m", "strategy": "sma_cross", "params": {}, "order_notional_usdt": "100"},
    {"name": "Bot", "symbol": "BTCUSDT", "interval": "15m", "strategy": "unknown", "params": {}, "order_notional_usdt": "100"},
    {"name": "Bot", "symbol": "BTCUSDT", "interval": "15m", "strategy": "sma_cross", "params": {"fast": 25, "slow": 25}, "order_notional_usdt": "100"},
    {"name": "Bot", "symbol": "BTCUSDT", "interval": "15m", "strategy": "sma_cross", "params": {}, "order_notional_usdt": "100", "extra": True},
])
def test_bot_create_rejects_invalid_strategy_contract(body):
    with pytest.raises(ValidationError):
        BOT_REQUEST.validate_python(body)


def test_composite_bot_request_requires_a_research_run_and_rejects_overrides():
    body = {
        "name": "Composite bot", "symbol": "BTCUSDT", "interval": "1d",
        "strategy": "composite", "order_notional_usdt": "100",
        "research_run_id": "f6b4d7b1-46fc-4f83-9c38-fb5c30a4a71d",
    }
    created = BOT_REQUEST.validate_python(body)
    assert isinstance(created, CompositeBotCreate)
    for payload, message in (
        ({"research_run_id": None}, "composite: research run is required"),
        ({"params": {"zscore_bars": 20}}, "composite: parameters come from the research run"),
        ({"risk_pct": "1"}, "composite: risk_pct is not supported"),
        ({"venue": "exchange"}, "composite: paper bots only"),
        ({"venue": "live"}, "composite: paper bots only"),
    ):
        with pytest.raises(ValidationError, match=message):
            BOT_REQUEST.validate_python({**body, **payload})
