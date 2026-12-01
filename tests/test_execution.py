from decimal import Decimal as D
import json

import pytest

from quanttrading import metrics
from quanttrading.backtest import main
from quanttrading.engine import ExecutionConfig
from quanttrading.execution import (
    MAKER, TAKER, FeeModel, Fill, SlippageModel, bar_fill, resting_fill, totals, vwap, walk_book,
)
from test_backtest import BASIC, OUTPUT_SHA, RAW, edit, run, sha

ASKS = [(D("101"), D("2")), (D("100"), D("1")), (D("103"), D("5"))]
BIDS = [(D("98"), D("2")), (D("99"), D("1")), (D("96"), D("5"))]


def test_buy_walks_asks_from_the_best_price():
    fills = walk_book("BUY", D("2.5"), ASKS)
    assert fills == [Fill(D("100"), D("1"), TAKER), Fill(D("101"), D("1.5"), TAKER)]
    assert vwap(fills) == D("100.6")


def test_sell_walks_bids_from_the_best_price():
    assert walk_book("SELL", D("2.5"), BIDS) == [
        Fill(D("99"), D("1"), TAKER), Fill(D("98"), D("1.5"), TAKER),
    ]


def test_limit_stops_the_walk_and_leaves_a_partial_fill():
    fills = walk_book("BUY", D("10"), ASKS, limit=D("101"))
    assert totals(fills)[0] == D("3")
    assert walk_book("SELL", D("10"), BIDS, limit=D("99")) == [Fill(D("99"), D("1"), TAKER)]
    assert walk_book("BUY", D("1"), ASKS, limit=D("99")) == []


def test_participation_caps_each_level():
    fills = walk_book("BUY", D("10"), ASKS, participation=D("0.25"), quantum=D("0.01"))
    assert [(fill.price, fill.quantity) for fill in fills] == [
        (D("100"), D("0.25")), (D("101"), D("0.50")), (D("103"), D("1.25")),
    ]
    with pytest.raises(ValueError):
        walk_book("BUY", D("1"), ASKS, participation=D("0"))


def test_resting_order_fills_as_maker_only_when_traded_through():
    assert resting_fill("BUY", D("1"), D("100"), ASKS) == []
    assert resting_fill("BUY", D("5"), D("102"), ASKS) == [Fill(D("102"), D("3"), MAKER)]
    assert resting_fill("BUY", D("5"), D("102"), ASKS, participation=D("0.5")) == [
        Fill(D("102"), D("1.5"), MAKER),
    ]
    assert resting_fill("SELL", D("1"), D("98"), BIDS) == [Fill(D("98"), D("1"), MAKER)]
    assert resting_fill("SELL", D("1"), D("99"), BIDS) == []
    assert resting_fill("SELL", D("1"), D("100"), []) == []


def test_single_level_book_at_the_next_open_matches_a_bar_fill():
    book = walk_book("BUY", D("0.5"), [(D("100"), D("10"))])
    bar = bar_fill("BUY", D("0.5"), D("100"))
    assert book == bar and totals(book) == totals(bar)


def test_maker_and_taker_fees():
    fills = [Fill(D("100"), D("1"), TAKER), Fill(D("100"), D("1"), MAKER)]
    assert totals(fills, FeeModel(D("0.0002"), D("0.001"))) == (D("2"), D("200"), D("0.12"))


def test_slippage_is_adverse():
    fixed = SlippageModel("fixed_bps", D("10"))
    assert bar_fill("BUY", D("1"), D("100"), fixed)[0].price == D("100.1")
    assert bar_fill("SELL", D("1"), D("100"), fixed)[0].price == D("99.9")
    assert bar_fill("BUY", D("1"), D("100"))[0].price == D("100")
    share = SlippageModel("volume_share", D("100"))
    assert bar_fill("BUY", D("1"), D("100"), share, quote_volume=D("1000"))[0].price == D("100.1")
    assert bar_fill("BUY", D("1"), D("100"), share, quote_volume=D("0"))[0].price == D("101")
    with pytest.raises(ValueError):
        SlippageModel("depth")
    with pytest.raises(ValueError):
        SlippageModel("none", D("1"))


def test_sharpe_sortino_and_win_rate():
    equities = [D("100"), D("110"), D("99"), D("108.9")]
    assert metrics.returns(equities) == [D("0.1"), D("-0.1"), D("0.1")]
    assert round(metrics.sharpe(equities, 365), 4) == D("5.5151")
    assert round(metrics.sortino(equities, 365), 4) == D("11.0303")
    assert metrics.sortino([D("100"), D("101"), D("102")], 365) is None
    assert metrics.sharpe([D("100"), D("101")], 365) is None
    assert metrics.win_rate([D("1"), D("-1"), D("0"), D("2")]) == D("50")
    assert metrics.win_rate([]) is None


def test_reject_mode_skips_the_unaffordable_buy(tmp_path):
    flags = ("--starting-capital", "100.00")
    assert run(tmp_path / "raise", flags=flags)[0] == 4
    status, out = run(tmp_path / "reject", flags=(*flags, "--on-insufficient-cash", "reject"))
    assert status == 0
    summary = json.loads((out / "summary.json").read_text())
    assert int(summary["rejected_orders"]) >= 1
    assert summary["fills"] == "0" and summary["final_equity"] == "100.00"
    assert summary["execution"] == {"on_insufficient_cash": "reject", "slippage_bps": "0"}


def test_slippage_lowers_equity_and_defaults_stay_golden(tmp_path):
    _, base = run(tmp_path / "base")
    for name, checksum in OUTPUT_SHA.items():
        assert sha((base / name).read_bytes()) == checksum
    _, explicit = run(tmp_path / "explicit", flags=("--slippage-bps", "0", "--on-insufficient-cash", "raise"))
    assert (explicit / "summary.json").read_bytes() == (base / "summary.json").read_bytes()
    status, out = run(tmp_path / "slip", flags=("--slippage-bps", "25"))
    assert status == 0
    slipped, plain = (json.loads((path / "summary.json").read_text()) for path in (out, base))
    assert D(slipped["final_equity"]) < D(plain["final_equity"])
    assert slipped["execution"]["slippage_bps"] == "25" and slipped["rejected_orders"] == "0"


@pytest.mark.parametrize("value", ["-1", "1001", "abc", "NaN"])
def test_bad_slippage_is_a_parameter_error(tmp_path, value):
    status, out = run(tmp_path, flags=(f"--slippage-bps={value}",))
    assert status == 3
    assert "E102_BAD_PARAMETER,0,slippage_bps" in (out / "errors.csv").read_text()


def test_metrics_file_and_report_section_are_opt_in(tmp_path):
    _, out = run(tmp_path / "plain", flags=("--html",))
    assert not (out / "metrics.json").exists()
    assert "<h2>Metrics</h2>" not in (out / "report.html").read_text()
    _, out = run(tmp_path / "metrics", flags=("--html", "--metrics"))
    data = json.loads((out / "metrics.json").read_text())
    assert set(data) == {"periods_per_year", "round_trips", "sharpe", "sortino", "win_rate"}
    assert data["periods_per_year"] == "365"
    assert "<h2>Metrics</h2>" in (out / "report.html").read_text()
    for name, checksum in OUTPUT_SHA.items():
        assert sha((out / name).read_bytes()) == checksum


def test_execution_config_validation():
    with pytest.raises(ValueError):
        ExecutionConfig(on_insufficient_cash="skip")
