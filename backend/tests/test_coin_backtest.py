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

from backend.coin_backtest import simulate_coin
from backend.database import backtests, candles, create_engine
from backend.metrics import compute_metrics
from backend.schemas import BacktestMetrics, BacktestRequest, EquityPoint
from backend.synthetic import FIXTURE
from backend.worker import simulate_result


def bars(closes, opens=None):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    opens = opens or closes
    return [
        {
            "open_ts": start + timedelta(hours=index),
            "open": Decimal(str(opens[index])),
            "high": Decimal(str(max(opens[index], close))),
            "low": Decimal(str(min(opens[index], close))),
            "close": Decimal(str(close)),
            "volume": Decimal("1"),
        }
        for index, close in enumerate(closes)
    ]


def coin_run(series):
    return simulate_coin(
        series,
        strategy="sma_cross",
        params={"fast": 2, "slow": 3},
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0.01"),
        starting_capital=Decimal("1000"),
        source_label="binance-spot:BTCUSDT:1h",
    )


def test_sma_cross_fills_next_open_with_fractional_accounting():
    result = coin_run(bars([3, 2, 1, 4, 5], [3, 2, 1, 4, 100]))
    fill = result.fills[0]

    assert fill.signal_time == int(datetime(2024, 1, 1, 3, tzinfo=timezone.utc).timestamp())
    assert fill.fill_time == int(datetime(2024, 1, 1, 4, tzinfo=timezone.utc).timestamp())
    assert fill.price == "100"
    assert fill.units == "9.90099009"
    assert fill.notional == "990.09900900"
    assert fill.fee == "9.9009900900"
    assert fill.cash_after == "0.0000009100"
    assert result.equity_curve[-1].equity == "49.5049513600"
    assert result.summary.contract_id == "coin-strategy/v1"
    assert result.summary.input_file == "binance-spot:BTCUSDT:1h"
    assert len(result.equity_curve) == 5


def test_future_bars_do_not_change_first_fill():
    original = bars([3, 2, 1, 4, 5, 10, 10, 10], [3, 2, 1, 4, 100, 10, 10, 10])
    changed = bars([3, 2, 1, 4, 5, 1, 1, 1], [3, 2, 1, 4, 100, 500, 500, 500])

    assert coin_run(original).fills[0] == coin_run(changed).fills[0]


def test_last_bar_signal_is_not_filled_and_sell_closes_fractional_position():
    no_fill = coin_run(bars([3, 2, 1, 3, 4]))
    assert no_fill.fills == []

    result = coin_run(bars(
        [3, 2, 1, 4, 4, 1, 2],
        [3, 2, 1, 4, 100, 1, 110],
    ))
    assert [fill.side for fill in result.fills] == ["BUY", "SELL"]
    assert result.fills[0].units == result.fills[1].units
    assert result.summary.final_position_units == "0"


def test_metrics_known_curve_and_round_trips():
    curve = [
        EquityPoint(time=index, cash="100", position_units=units, close=close,
                    equity=equity, peak=peak, drawdown=drawdown)
        for index, (units, close, equity, peak, drawdown) in enumerate([
            ("0", "10", "100", "100", "0"),
            ("1", "12", "120", "120", "0"),
            ("1", "12", "108", "120", "12"),
            ("0", "12", "110", "120", "10"),
        ])
    ]
    fills = [
        {"side": "BUY", "notional": "10", "fee": "0"},
        {"side": "SELL", "notional": "12", "fee": "0"},
        {"side": "BUY", "notional": "20", "fee": "0"},
        {"side": "SELL", "notional": "18", "fee": "0"},
    ]
    result = compute_metrics(curve, fills, "1h", Decimal("100"))

    assert result.return_pct == "10.0000"
    assert result.max_drawdown_pct == "10.0000"
    assert result.round_trips == 2
    assert isinstance(result.round_trips, int)
    assert result.win_rate == "50.0000"
    assert result.exposure_pct == "50.0000"
    assert result.buy_hold_return_pct == "20.0000"

    legacy = BacktestMetrics(
        return_pct="10.0000",
        max_drawdown_pct="10.0000",
        sharpe=None,
        round_trips="2.0000",
        win_rate="50.0000",
        exposure_pct="50.0000",
        buy_hold_return_pct="20.0000",
    )
    assert legacy.round_trips == 2


def test_sharpe_is_none_for_flat_curve_and_synth_metrics_are_additive():
    flat_curve = [
        EquityPoint(
            time=index, cash="100", position_units="0", close="10",
            equity="100", peak="100", drawdown="0",
        )
        for index in range(3)
    ]
    assert compute_metrics(flat_curve, [], "1d", Decimal("100")).sharpe is None

    result = simulate_result(FIXTURE.read_bytes(), BacktestRequest())
    assert result.summary.final_equity == "10199.77"
    assert result.summary.total_fees == "10.23"
    assert [fill.side for fill in result.fills] == ["BUY", "SELL"]
    assert result.metrics is not None
    assert result.summary.max_drawdown == "0.004955"
    assert result.metrics.max_drawdown_pct == "0.4955"
    assert Decimal(result.metrics.max_drawdown_pct) == (
        Decimal(result.summary.max_drawdown) * Decimal("100")
    )


@pytest.mark.parametrize("payload", [
    {"symbol": "SYNTH", "strategy": "sma_cross"},
    {"symbol": "BTCUSDT"},
    {"symbol": "BTCUSDT", "strategy": "sma_cross", "params": {"fast": 25, "slow": 25}},
    {"symbol": "BTCUSDT", "strategy": "sma_cross", "params": {"fast": None, "slow": 25}},
    {"symbol": "BTCUSDT", "strategy": "sma_cross", "params": None},
    {"symbol": "BTCUSDT", "interval": "1w", "strategy": "sma_cross"},
    {"symbol": "BTCUSDT", "strategy": "sma_cross", "unknown": "value"},
])
def test_backtest_request_rejects_invalid_coin_combinations(payload):
    with pytest.raises(ValidationError):
        BacktestRequest.model_validate(payload)


def test_legacy_synth_request_still_validates_and_coin_params_default():
    legacy = BacktestRequest.model_validate({
        "symbol": "SYNTH",
        "interval": "1d",
        "starting_capital": "10000.00",
        "position_size": "50",
        "fee_rate": "0.001",
    })
    coin = BacktestRequest.model_validate({
        "symbol": "BTCUSDT",
        "interval": "1h",
        "strategy": "sma_cross",
        "position_size": "ignored for coin simulations",
    })

    assert legacy.symbol == "SYNTH"
    assert coin.params == {"fast": 7, "slow": 25}
    assert coin.allocation_pct == "100"
    assert coin.position_size == "ignored for coin simulations"


@pytest.mark.skipif(not environ.get("QT_TEST_API_URL"), reason="requires Compose API")
def test_compose_coin_run_and_insufficient_data():
    base = datetime(2000, 1, 1, tzinfo=timezone.utc)
    older_rows = bars([8, 7])
    rows = bars([3, 2, 1, 4, 5], [3, 2, 1, 4, 100])
    for index, row in enumerate(older_rows):
        row.update(exchange="binance", market="spot", symbol="BTCUSDT", timeframe="1h",
                   signal=0, is_closed=True)
        row["open_ts"] = base + timedelta(hours=index)
    for index, row in enumerate(rows):
        row.update(exchange="binance", market="spot", symbol="BTCUSDT", timeframe="1h",
                   signal=0, is_closed=True)
        row["open_ts"] = base + timedelta(hours=index + 4)
    btc_rows = [*older_rows, *rows]

    short = dict(rows[0])
    short.update(symbol="AVAXUSDT", timeframe="4h", open_ts=base, open=Decimal("20"),
                 high=Decimal("20"), low=Decimal("20"), close=Decimal("20"))
    original_rows = []
    seeded = False
    client = None
    headers = None
    run_ids = []

    async def seed():
        nonlocal seeded
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                for symbol, interval in (("BTCUSDT", "1h"), ("AVAXUSDT", "4h")):
                    original_rows.extend(dict(row) for row in (
                        await connection.execute(select(candles).where(
                            candles.c.symbol == symbol, candles.c.timeframe == interval,
                        ))
                    ).mappings())
                    await connection.execute(delete(candles).where(
                        candles.c.symbol == symbol, candles.c.timeframe == interval,
                    ))
                await connection.execute(insert(candles), [*btc_rows, short])
            seeded = True
        finally:
            await engine.dispose()

    async def cleanup():
        engine = create_engine()
        try:
            async with engine.begin() as connection:
                await connection.execute(delete(backtests).where(backtests.c.id.in_(run_ids)))
                await connection.execute(delete(candles).where(
                    ((candles.c.symbol == "BTCUSDT") & (candles.c.timeframe == "1h"))
                    | ((candles.c.symbol == "AVAXUSDT") & (candles.c.timeframe == "4h"))
                ))
                if original_rows:
                    await connection.execute(insert(candles), original_rows)
        finally:
            await engine.dispose()

    try:
        asyncio.run(seed())
        client = httpx.Client(base_url=environ["QT_TEST_API_URL"] + "/api/v1", timeout=10)
        token_response = client.post("/auth/login", json={
            "username": environ["QT_ADMIN_USERNAME"], "password": environ["QT_ADMIN_PASSWORD"],
        })
        assert token_response.status_code == 200
        headers = {"Authorization": f"Bearer {token_response.json()['access_token']}"}
        for payload, expected in (
            ({"symbol": "BTCUSDT", "interval": "1h", "strategy": "sma_cross",
              "params": {"fast": 2, "slow": 3}}, "succeeded"),
            ({"symbol": "AVAXUSDT", "interval": "4h", "strategy": "sma_cross",
              "params": {"fast": 2, "slow": 3}}, "failed"),
        ):
            response = client.post("/backtests", headers=headers, json=payload)
            assert response.status_code == 202
            rid = response.json()["id"]
            run_ids.append(UUID(rid))
            deadline = monotonic() + 20
            while True:
                detail = client.get(f"/backtests/{rid}", headers=headers).json()
                if detail["status"] in {"succeeded", "failed"} or monotonic() >= deadline:
                    break
                sleep(0.1)
            assert detail["status"] == expected
            if expected == "succeeded":
                assert detail["result"]["summary"]["contract_id"] == "coin-strategy/v1"
                assert detail["result"]["metrics"]
                assert detail["result"]["summary"]["bars"] == len(rows)
            else:
                assert detail["error"] == "insufficient_data"
        response = client.post("/backtests", headers=headers, json={
            "symbol": "BTCUSDT", "interval": "1h", "strategy": "sma_cross", "params": {"fast": 2, "slow": 3},
            "start_time": int(base.timestamp()),
            "end_time": int((base + timedelta(hours=9)).timestamp()),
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
        assert detail["status"] == "failed"
        assert detail["error"] == "data_gap"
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
                    asyncio.run(cleanup())


@pytest.mark.parametrize("slippage_bps", ["0", "25"])
def test_backtest_fills_match_paper_fills_on_a_book_at_the_next_open(monkeypatch, slippage_bps):
    from backend import trading
    from quanttrading.execution import FeeModel, SlippageModel, totals

    series = bars([3, 2, 1, 4, 5, 3, 1, 1], [3, 2, 1, 4, 100, 120, 80, 80])
    bps = Decimal(slippage_bps)
    result = simulate_coin(
        series,
        strategy="sma_cross",
        params={"fast": 2, "slow": 3},
        allocation_pct=Decimal("100"),
        fee_rate=Decimal("0.001"),
        starting_capital=Decimal("1000"),
        source_label="binance-spot:BTCUSDT:1h",
        slippage_bps=bps,
    )
    assert [fill.side for fill in result.fills] == ["BUY", "SELL"]
    assert result.summary.execution_model == ("next_open" if not bps else "next_open+fixed_bps:25")
    monkeypatch.setattr(trading, "SLIPPAGE", SlippageModel("fixed_bps", bps) if bps else SlippageModel())
    opens = {int(bar["open_ts"].timestamp()): bar["open"] for bar in series}
    fees = FeeModel(Decimal("0.001"), Decimal("0.001"))
    for fill in result.fills:
        level = [(opens[fill.fill_time], Decimal("1000000"))]
        paper = trading._taker_fills(fill.side, Decimal(fill.units), {"bids": level, "asks": level})
        quantity, notional, fee = totals(paper, fees)
        assert [item.liquidity for item in paper] == ["taker"]
        assert (quantity, paper[0].price) == (Decimal(fill.units), Decimal(fill.price))
        assert (notional, fee) == (Decimal(fill.notional), Decimal(fill.fee))


def test_ma_deviation_run_buys_the_dip_and_sells_back_at_the_average():
    request = BacktestRequest(symbol="BTCUSDT", interval="1h", strategy="ma_deviation",
                              params={"period": 5, "entry_pct": 5, "stop_pct": 10})
    assert request.params == {"period": 5, "entry_pct": 5, "exit_pct": 0, "stop_pct": 10}
    with pytest.raises(ValidationError):
        BacktestRequest(symbol="BTCUSDT", interval="1h", strategy="ma_deviation", params={"stop_pct": 5})
    result = simulate_coin(
        bars([100, 100, 100, 100, 92, 94, 99, 99]),
        strategy="ma_deviation", params=request.params,
        allocation_pct=Decimal("100"), fee_rate=Decimal("0"),
        starting_capital=Decimal("1000"), source_label="binance-spot:BTCUSDT:1h",
    )
    assert [(fill.side, Decimal(fill.price)) for fill in result.fills] == [("BUY", Decimal("94")), ("SELL", Decimal("99"))]


def consensus_run(closes, **kwargs):
    return simulate_coin(
        bars(closes), strategy="consensus", params={}, allocation_pct=Decimal("100"), fee_rate=Decimal("0"),
        starting_capital=Decimal("1000"), source_label="binance-spot:ETHUSDT:1h", **kwargs,
    )


def test_consensus_sizes_the_entry_by_tier_and_cuts_at_the_stop():
    # Two members agree on the dip to 94: 8% of cash at the next open. The fall to 75 is past the 20% stop.
    result = consensus_run([100] * 30 + [94, 94, 75, 75, 75])
    buy, sell = result.fills
    assert (buy.side, buy.price, buy.notional) == ("BUY", "94", "79.99999908")
    assert (sell.side, sell.units, sell.price) == ("SELL", buy.units, "75")
    assert result.summary.final_position_units == "0"


def test_consensus_halves_once_on_a_bitcoin_drop_and_blocks_entries_during_it():
    closes = [100] * 30 + [94, 94, 94, 94, 94]
    series = bars(closes)
    btc = {bar["open_ts"]: Decimal(100) for bar in series}
    btc[series[32]["open_ts"]] = Decimal(97)  # -3% against the bar an hour earlier
    btc[series[33]["open_ts"]] = Decimal(94)  # and again: no second halving inside the hour
    result = consensus_run(closes, guard_closes=btc, guard_window=timedelta(hours=1))
    assert [fill.side for fill in result.fills] == ["BUY", "SELL", "SELL"]
    assert Decimal(result.fills[1].units) * 2 == pytest.approx(Decimal(result.fills[0].units), abs=Decimal("0.00000002"))

    blocked = dict(btc)
    blocked[series[30]["open_ts"]] = Decimal(97)
    assert consensus_run(closes[:32], guard_closes=blocked, guard_window=timedelta(hours=1)).fills == []


def test_consensus_bitcoin_guard_ignores_closes_across_a_hole_in_the_candles():
    closes = [100] * 30 + [94, 94, 94, 94, 94]
    series = bars(closes)
    for bar in series[32:]:
        bar["open_ts"] += timedelta(hours=1)
    btc = {bar["open_ts"]: Decimal(100) for bar in series}
    btc[series[32]["open_ts"]] = Decimal(97)  # two hours after the previous stored bar
    result = simulate_coin(
        series, strategy="consensus", params={}, allocation_pct=Decimal("100"), fee_rate=Decimal("0"),
        starting_capital=Decimal("1000"), source_label="binance-spot:ETHUSDT:1h",
        guard_closes=btc, guard_window=timedelta(hours=1),
    )
    assert [fill.side for fill in result.fills] == ["BUY"]
