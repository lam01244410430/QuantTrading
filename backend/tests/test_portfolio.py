from types import SimpleNamespace
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from os import environ
from time import monotonic, sleep
from uuid import UUID

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, insert, select

from backend import market
from backend.database import backtests, candles, create_engine
from backend.coin_backtest import simulate_coin
from backend.portfolio import align, correlations, simulate_portfolio
from backend.robustness import trade_returns
from backend.schemas import BacktestRequest

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
WAVE = [100, 101, 103, 106, 110, 108, 104, 99, 95, 92, 94, 98, 103, 109, 114, 111, 105, 100, 96, 99] * 4
OPTIONS = dict(
    strategy="sma_cross", params={"fast": 2, "slow": 4}, allocation_pct=Decimal("100"),
    fee_rate=Decimal("0.001"), starting_capital=Decimal("10000"),
)


def bars(closes, spread=1):
    return [
        {
            "open_ts": START + timedelta(days=index), "open": Decimal(str(close)), "high": Decimal(str(close)) + spread,
            "low": Decimal(str(close)) - spread, "close": Decimal(str(close)), "volume": Decimal("10"),
        }
        for index, close in enumerate(closes)
    ]


def run(series, **extra):
    return simulate_portfolio(series, interval="1d", **(OPTIONS | extra))


@pytest.mark.parametrize("extra", [
    {}, {"slippage_bps": Decimal("5")}, {"risk_pct": Decimal("1")}, {"allocation_pct": Decimal("40")}, {"start": 7},
    {"weighting": "inverse_volatility"},
])
def test_one_symbol_reproduces_the_coin_backtest(extra):
    rows = bars(WAVE)
    coin_extra = {key: value for key, value in extra.items() if key != "weighting"}
    coin = simulate_coin(rows, source_label="binance-spot:BTCUSDT:1d", **(OPTIONS | coin_extra))
    portfolio = run({"BTCUSDT": rows}, **extra)
    assert coin.fills
    assert portfolio.model_dump(exclude={"portfolio"}) == coin.model_dump(exclude={"portfolio"})


def test_coins_share_one_cash_balance_at_equal_weight():
    series = {"BTCUSDT": bars(WAVE), "ETHUSDT": bars([value * 2 for value in WAVE])}
    result = run(series)
    first = [fill for fill in result.fills if fill.signal_time == result.fills[0].signal_time]
    assert [fill.symbol for fill in first] == ["BTCUSDT", "ETHUSDT"]
    # Each entry takes half of the equity, so the second leaves almost no cash but never a negative balance.
    assert Decimal("4990") < Decimal(first[0].notional) < Decimal("5000")
    assert Decimal("4990") < Decimal(first[1].notional) < Decimal("5000")
    assert all(Decimal(fill.cash_after) >= 0 for fill in result.fills)
    for point in result.equity_curve:
        assert abs(
            Decimal(point.cash) + Decimal(point.position_units) * Decimal(point.close) - Decimal(point.equity)
        ) < Decimal("0.000001")
    report = result.portfolio
    assert result.summary.contract_id == "coin-portfolio/v1"
    assert [row.symbol for row in report.symbols] == ["BTCUSDT", "ETHUSDT"]
    assert sum(row.fills for row in report.symbols) == len(result.fills)
    assert abs(sum(Decimal(row.net_pnl) for row in report.symbols) - Decimal(result.summary.net_pnl)) < Decimal("0.000001")
    assert report.correlation == [["1.0000", "1.0000"], ["1.0000", "1.0000"]]


def test_inverse_volatility_gives_the_calmer_coin_the_larger_entry():
    series = {"BTCUSDT": bars(WAVE, spread=1), "ETHUSDT": bars(WAVE, spread=8)}
    result = run(series, weighting="inverse_volatility")
    signal = next(fill.signal_time for fill in result.fills if fill.signal_time >= int((START + timedelta(days=15)).timestamp()))
    calm, wild = [fill for fill in result.fills if fill.signal_time == signal]
    assert (calm.symbol, wild.symbol, calm.side, wild.side) == ("BTCUSDT", "ETHUSDT", "BUY", "BUY")
    assert Decimal(calm.notional) > Decimal(wild.notional)
    # No weight before fourteen bars of range exist, so nothing is bought there.
    assert min(fill.signal_time for fill in result.fills) >= int((START + timedelta(days=14)).timestamp())


def test_rebalance_trades_held_coins_back_to_their_weight():
    dip = [100, 99, 98, 97, 96]
    series = {
        "BTCUSDT": bars(dip + [96 + index * 3 for index in range(1, 60)]),
        "ETHUSDT": bars(dip + [96 + index * 0.2 for index in range(1, 60)]),
    }
    plain, rebalanced = run(series), run(series, rebalance_bars=10)
    assert plain.portfolio.rebalances == 0
    trades = [fill for fill in rebalanced.fills if fill.kind == "rebalance"]
    assert rebalanced.portfolio.rebalances == len(trades) > 0
    # The winner is trimmed and the laggard topped up from that cash.
    assert {(fill.symbol, fill.side) for fill in trades} == {("BTCUSDT", "SELL"), ("ETHUSDT", "BUY")}
    assert all(Decimal(fill.cash_after) >= 0 for fill in rebalanced.fills)
    assert rebalanced.portfolio.symbols[0].average_weight_pct < plain.portfolio.symbols[0].average_weight_pct


def test_round_trips_are_counted_per_symbol():
    series = {"BTCUSDT": bars(WAVE), "ETHUSDT": bars(WAVE[5:] + WAVE[:5])}
    result = run(series)
    alone = sum(len(trade_returns([fill for fill in result.fills if fill.symbol == symbol])) for symbol in series)
    assert result.metrics.round_trips == len(trade_returns(result.fills)) == alone > 2


def test_account_trips_compound_on_the_shared_capital():
    fill = lambda side, symbol, notional: SimpleNamespace(  # noqa: E731
        side=side, symbol=symbol, notional=str(notional), fee="0", units="1",
    )
    fills = [
        fill("BUY", "BTCUSDT", 5000), fill("BUY", "ETHUSDT", 5000),
        fill("SELL", "BTCUSDT", 4000), fill("SELL", "ETHUSDT", 5490),
    ]
    assert trade_returns(fills) == pytest.approx([-0.2, 0.098])
    assert trade_returns(fills, 10000) == pytest.approx([-0.1, 490 / 9000])
    # A trim of the still open winner is in the account when the loser closes.
    trimmed = [
        fill("BUY", "BTCUSDT", 5000), fill("BUY", "ETHUSDT", 5000),
        SimpleNamespace(side="SELL", symbol="ETHUSDT", notional="6000", fee="0", units="0.5"),
        fill("SELL", "BTCUSDT", 4000),
        SimpleNamespace(side="SELL", symbol="ETHUSDT", notional="6000", fee="0", units="0.5"),
    ]
    assert trade_returns(trimmed, 10000) == pytest.approx([-1000 / 13500, 7000 / 9000])
    assert trade_returns(trimmed) == pytest.approx([-0.2, 1.4])


def test_a_trimmed_position_is_not_a_round_trip():
    dip = [100, 99, 98, 97, 96]
    result = simulate_portfolio(
        {"BTCUSDT": bars(dip + [96 + index * 3 for index in range(1, 60)])},
        **{**OPTIONS, "allocation_pct": Decimal("50")}, interval="1d", rebalance_bars=5,
    )
    assert result.portfolio.rebalances > 0 and any(fill.side == "SELL" for fill in result.fills)
    assert result.metrics.round_trips == 0 and result.metrics.win_rate is None


def test_align_keeps_only_the_shared_bars_and_correlation_sees_opposites():
    up = bars([100, 110, 100, 110, 100, 110])
    down = bars([110, 100, 110, 100, 110, 100])
    aligned = align({"BTCUSDT": up, "ETHUSDT": down[1:]})
    assert [len(rows) for rows in aligned.values()] == [5, 5]
    assert aligned["BTCUSDT"][0]["open_ts"] == aligned["ETHUSDT"][0]["open_ts"]
    matrix = correlations({"BTCUSDT": up, "ETHUSDT": down, "BNBUSDT": bars([100] * 6)})
    assert matrix[0][1] == matrix[1][0] == "-1.0000"
    assert matrix[0][2] is None


def request(**extra):
    return BacktestRequest(**({
        "symbol": "BTCUSDT", "interval": "1d", "strategy": "sma_cross",
        "portfolio": {"symbols": ["BTCUSDT", "ETHUSDT"]},
    } | extra))


def test_portfolio_request_rules():
    assert request().portfolio.weighting == "equal"
    for bad in (
        {"portfolio": {"symbols": ["BTCUSDT", "BTCUSDT"]}},
        {"portfolio": {"symbols": ["ETHUSDT", "BTCUSDT"]}},
        {"portfolio": {"symbols": []}},
        {"portfolio": {"symbols": ["BTCUSDT", "ETHUSDT"], "rebalance_bars": 0}},
        {"portfolio": {"symbols": ["BTCUSDT", "ETHUSDT"], "rebalance_bars": 5}, "risk_pct": "1"},
        {"strategy": "consensus"},
        {"walk_forward": {"train_bars": 200, "test_bars": 50, "grid": {"fast": [5, 10]}}},
        {"symbol": "SYNTH", "strategy": None},
    ):
        with pytest.raises(ValidationError):
            request(**bad)


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose API")
def test_compose_portfolio_run_uses_the_bars_every_coin_has():
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    rows = []
    for symbol, closes in (("ETHUSDT", WAVE), ("LINKUSDT", WAVE[5:])):
        for index, row in enumerate(bars(closes), start=len(WAVE) - len(closes)):
            rows.append(row | dict(
                exchange="binance", market="spot", symbol=symbol, timeframe="1h", signal=0, is_closed=True,
                open_ts=base + timedelta(hours=index),
            ))
    stamps = sorted({row["open_ts"] for row in rows})
    original_rows = []
    seeded = False
    client = None
    headers = None
    run_ids = []

    async def with_engine(action):
        engine = create_engine()
        try:
            return await action(engine)
        finally:
            await engine.dispose()

    async def seed(engine):
        nonlocal seeded
        async with engine.begin() as connection:
            original_rows.extend(dict(row) for row in (
                await connection.execute(select(candles).where(
                    candles.c.symbol.in_(("ETHUSDT", "LINKUSDT")), candles.c.timeframe == "1h",
                ))
            ).mappings())
            await connection.execute(delete(candles).where(
                candles.c.symbol.in_(("ETHUSDT", "LINKUSDT")), candles.c.timeframe == "1h",
            ))
            await connection.execute(insert(candles), rows)
        seeded = True

    async def restore(engine):
        async with engine.begin() as connection:
            await connection.execute(delete(backtests).where(backtests.c.id.in_(run_ids)))
            await connection.execute(delete(candles).where(
                candles.c.symbol.in_(("ETHUSDT", "LINKUSDT")), candles.c.timeframe == "1h",
                candles.c.open_ts.in_(stamps),
            ))
            if original_rows:
                await connection.execute(insert(candles), original_rows)

    try:
        asyncio.run(with_engine(seed))
        client = httpx.Client(base_url=environ["QT_TEST_API_URL"] + "/api/v1", timeout=10)
        login = client.post("/auth/login", json={
            "username": environ["QT_ADMIN_USERNAME"], "password": environ["QT_ADMIN_PASSWORD"],
        })
        assert login.status_code == 200
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post("/backtests", headers=headers, json={
            "symbol": "ETHUSDT", "interval": "1h", "strategy": "sma_cross", "params": {"fast": 2, "slow": 4},
            "portfolio": {"symbols": ["ETHUSDT", "LINKUSDT"], "weighting": "inverse_volatility", "rebalance_bars": 12},
        })
        assert response.status_code == 202
        rid = response.json()["id"]
        run_ids.append(UUID(rid))
        deadline = monotonic() + 20
        while True:
            detail = client.get(f"/backtests/{rid}", headers=headers).json()
            if detail["status"] in {"succeeded", "failed"} or monotonic() >= deadline:
                break
            sleep(0.1)
        assert detail["status"] == "succeeded"
        assert detail["request"]["portfolio"]["rebalance_bars"] == 12
        result = detail["result"]
        assert result["summary"]["bars"] == result["history"]["bars"] == len(WAVE) - 5
        assert result["summary"]["input_file"] == "binance-spot:ETHUSDT+LINKUSDT:1h"
        assert [row["symbol"] for row in result["portfolio"]["symbols"]] == ["ETHUSDT", "LINKUSDT"]
        assert {fill["symbol"] for fill in result["fills"]} == {"ETHUSDT", "LINKUSDT"}
        assert result["robustness"] is not None
        rejected = client.post("/backtests", headers=headers, json={
            "symbol": "ETHUSDT", "interval": "1h", "strategy": "sma_cross",
            "portfolio": {"symbols": ["LINKUSDT", "ETHUSDT"]},
        })
        assert rejected.status_code == 422

        gap_time = base + timedelta(hours=30)

        async def remove_gap(engine):
            async with engine.begin() as connection:
                result = await connection.execute(delete(candles).where(
                    candles.c.exchange == market.EXCHANGE,
                    candles.c.market == market.MARKET,
                    candles.c.symbol == "LINKUSDT", candles.c.timeframe == "1h",
                    candles.c.open_ts == gap_time,
                ))
                assert result.rowcount == 1

        asyncio.run(with_engine(remove_gap))
        gap = client.post("/backtests", headers=headers, json={
            "symbol": "ETHUSDT", "interval": "1h", "strategy": "sma_cross",
            "start_time": int((base + timedelta(hours=5)).timestamp()),
            "end_time": int((base + timedelta(hours=80)).timestamp()),
            "portfolio": {"symbols": ["ETHUSDT", "LINKUSDT"], "weighting": "inverse_volatility"},
        })
        assert gap.status_code == 202
        gap_id = gap.json()["id"]
        run_ids.append(UUID(gap_id))
        deadline = monotonic() + 20
        while True:
            gap_detail = client.get(f"/backtests/{gap_id}", headers=headers).json()
            if gap_detail["status"] in {"succeeded", "failed"} or monotonic() >= deadline:
                break
            sleep(0.1)
        assert gap_detail["status"] == "failed"
        assert gap_detail["error"] == "data_gap"
    finally:
        try:
            if client is not None and headers is not None:
                client.post("/auth/logout", headers=headers)
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                if seeded:
                    asyncio.run(with_engine(restore))
