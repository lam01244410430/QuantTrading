"""Worker funding wiring for hedge rotation runs (ADR 031).

Before this fix `_needs_funding` only returned True for the
`funding_rate` feature, so a hedge rotation run (feature `momentum`)
never had funding attached and the engine raised
"hedge requires funding data". These tests pin the wiring at the worker
level: the request asks for funding, the BTC buckets reach the engine,
and the run succeeds with hedge fills.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from backend import worker
from backend.schemas import BacktestRequest

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
DAY = timedelta(days=1)


def hedge_request(**overrides):
    body = {
        "symbol": "BTCUSDT",
        "interval": "1d",
        "fee_rate": "0.001",
        "slippage_bps": "5",
        "starting_capital": "10000.00",
        "allocation_pct": "100",
        "rotation": {
            "symbols": ["BTCUSDT", "ETHUSDT"],
            "feature": "momentum",
            "period": 2,
            "direction": "high",
            "top_k": 1,
            "rebalance_bars": 1,
            "absolute_filter": True,
            "regime_sma": 5,
            "hedge": {
                "enabled": True,
                "hedge_pct": "0.25",
                "hedge_confirm_bars": 1,
                "hedge_stop_pct": "0.10",
                "hedge_symbol": "BTCUSDT",
                "futures_fee_rate": "0.0005",
            },
        },
        "walk_forward": {
            "train_bars": 50,
            "test_bars": 10,
            "objective": "sharpe",
            "grid": {"period": [2]},
        },
    }
    body.update(overrides)
    return BacktestRequest.model_validate(body)


def test_needs_funding_for_hedge_rotation_even_with_momentum_feature():
    assert worker._needs_funding(hedge_request()) is True
    plain = hedge_request()
    plain = plain.model_copy(update={
        "rotation": plain.rotation.model_copy(update={"hedge": None}),
    })
    assert worker._needs_funding(plain) is False
    disabled = hedge_request()
    disabled = disabled.model_copy(update={
        "rotation": disabled.rotation.model_copy(update={
            "hedge": disabled.rotation.hedge.model_copy(update={"enabled": False}),
        }),
    })
    assert worker._needs_funding(disabled) is False
    funding_feature = hedge_request()
    funding_feature = funding_feature.model_copy(update={
        "rotation": funding_feature.rotation.model_copy(update={
            "feature": "funding_rate", "hedge": None,
        }),
    })
    assert worker._needs_funding(funding_feature) is True


def _bars(symbol, closes):
    rows = []
    for index, close in enumerate(closes):
        opened = closes[max(index - 1, 0)]
        rows.append({
            "open_ts": START + DAY * index,
            "open": Decimal(str(opened)),
            "high": Decimal(str(max(opened, close) + 1)),
            "low": Decimal(str(min(opened, close) - 1)),
            "close": Decimal(str(close)),
            "volume": Decimal("100"),
        })
    return rows


def test_worker_hedge_run_gets_btc_funding_and_opens_the_hedge(monkeypatch):
    # BTC falls the whole run (bearish vs SMA5 from the first bars), ETH
    # stays flat: no longs ever open, the hedge opens and stays open.
    btc_closes = [100] * 6 + [max(50, 99 - index) for index in range(114)]
    bars = {
        "BTCUSDT": _bars("BTCUSDT", btc_closes),
        "ETHUSDT": _bars("ETHUSDT", [50] * 120),
    }
    request = hedge_request()
    attached = []

    async def fake_load_bars(_connection, _request):
        return bars["BTCUSDT"], worker.coverage_of(bars["BTCUSDT"], "1d")

    async def fake_load_symbol_bars(_connection, symbol, _interval, _start=None, _end=None):
        return bars[symbol], worker.coverage_of(bars[symbol], "1d")

    async def fake_attach(_connection, symbol, _interval, rows):
        attached.append(symbol)
        out = []
        for bar in rows:
            close_ms = int(bar["open_ts"].timestamp() * 1000) + 86400000 - 1
            out.append({**bar, "close_ms": close_ms, "funding": [(close_ms, "0.0001")]})
        return out

    finished = []

    async def claim_run(_engine, _run_id):
        return request

    async def finish_run(_engine, _run_id, *, result=None, error=None):
        finished.append((result, error))

    monkeypatch.setattr(worker.runs, "claim_run", claim_run)
    monkeypatch.setattr(worker.runs, "finish_run", finish_run)
    monkeypatch.setattr(worker, "load_bars", fake_load_bars)
    monkeypatch.setattr(worker, "load_symbol_bars", fake_load_symbol_bars)
    monkeypatch.setattr(worker, "attach_funding", fake_attach)

    class Engine:
        class Connection:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

        def connect(self):
            return self.Connection()

    asyncio.run(worker.run_backtest({"engine": Engine()}, str(uuid4())))

    result, error = finished[0]
    assert error is None
    assert attached == ["BTCUSDT", "ETHUSDT"]
    assert result["rotation"]["hedge_fills"] > 0
    assert Decimal(result["rotation"]["hedge_bars_open"]) > 0
