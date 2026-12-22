import sys
from pathlib import Path

import numpy as np
import pytest

from backend import long_short
from backend.research_data import canonical_json_bytes

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if not (SCRIPTS / "research_q10.py").exists():
    pytest.skip("research scripts are not shipped in the backend image", allow_module_level=True)
sys.path.insert(0, str(SCRIPTS))
import research_q10  # noqa: E402

GATE = {"deflated_sharpe_min": 0.6, "min_folds": 4, "min_profitable_folds": 7, "min_oos_fills": 10}


def _report():
    rng = np.random.default_rng(7)
    bars, symbols = 260, 12
    closes = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, (bars, symbols)), axis=0))
    market = long_short.Market(
        symbols=tuple(f"S{i}USDT" for i in range(symbols)), times=tuple(range(bars)),
        opens=closes, highs=closes * 1.01, closes=closes, scores=rng.normal(size=(bars, symbols)),
        funding=np.full((bars, symbols), 0.0001), quote_volume=np.full((bars, symbols), 1e9),
    )
    book = long_short.Book(top_k=3, bottom_k=3, min_symbols=8)
    return long_short.walk_forward(market, book, rebalance_grid=[7, 14], train_bars=100, test_bars=20, trials=113)


def test_gate_checks_accept_the_walk_forward_report_and_the_result_serialises():
    report = _report()
    checks = research_q10.gate_checks(report, 0.4956, GATE)
    assert set(checks) == {"deflated_sharpe", "folds", "profitable_folds", "oos_fills", "beats_comparator"}
    assert all(isinstance(value, bool) for value in checks.values())
    canonical_json_bytes({"candidate": research_q10._plain(report), "checks": checks})


def test_plain_drops_nan_and_numpy_scalars():
    assert research_q10._plain({"a": [np.float64(1.5), float("nan"), np.int64(3)]}) == {"a": [1.5, None, 3]}
