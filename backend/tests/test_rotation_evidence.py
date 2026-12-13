"""Item 1 evidence: solve-rate denominator and spot risk intents.

Synthetic fixtures only; no research numbers are computed. The intent
scope is the spot allocator/gate path — hedge opens are not recorded.
"""
from decimal import Decimal

import pytest

from backend.rotation import allocation_solve_rate, walk_forward_rotation
from backend.schemas import RotationReport, WalkForwardRequest
from backend.tests.test_rotation_policy_caps import (
    COSTS, SYMBOLS10, bars, growing, request10, simulate10,
)


def _mv_request(**overrides):
    return request10(**({
        "allocation": "mean_variance", "risk_aversion": 5, "enforce_policy_caps": True,
        "period": 60, "top_k": 2, "rebalance_bars": 1, "absolute_filter": True,
    } | overrides))


def _series(count=100):
    return {
        symbol: bars(growing(rate, count=count))
        for symbol, rate in zip(SYMBOLS10, [0.02, 0.008] + [0.001] * 8, strict=True)
    }


def _report(**overrides):
    return RotationReport.model_validate({
        "feature": "momentum", "period": 60, "direction": "high", "top_k": 2,
        "absolute_filter": True, "regime_sma": None, "average_holdings": "1.0000",
        "cash_rebalances": 0, "held_rebalances": {}, "last_selection": [],
        "allocation": "mean_variance",
    } | overrides)


@pytest.mark.parametrize(("eligible", "failures", "status"), [
    (100, 1, "pass"),   # 99/100 meets the integer 99% threshold
    (99, 1, "fail"),    # 98/99 does not
    (100, 0, "pass"),
    (0, 0, "no_eligible_rebalances"),
    (None, 0, "missing_evidence"),
    (100, None, "missing_evidence"),
    (10, 11, "missing_evidence"),  # inconsistent counts
    (None, None, "missing_evidence"),
])
def test_solve_rate_gate(eligible, failures, status):
    evidence = allocation_solve_rate(_report(
        allocation_eligible_rebalances=eligible,
        allocation_solver_failures=failures,
    ))
    assert evidence["status"] == status
    if status in ("pass", "fail"):
        assert evidence["successes"] == eligible - failures
        assert Decimal(evidence["rate"]) == Decimal(eligible - failures) / Decimal(eligible)


def test_old_report_without_evidence_fields_parses():
    report = _report()
    assert report.allocation_eligible_rebalances is None
    assert report.risk_intents is None
    assert allocation_solve_rate(report)["status"] == "missing_evidence"


def test_attempt_counting_and_intents_in_detailed_simulation():
    result = simulate10(_series(), _mv_request(), anchor=90)
    report = result.rotation
    # Daily rebalances at bars 90..98 all reach the solver with 90 returns.
    assert report.decisions == 9
    assert report.allocation_eligible_rebalances == 9
    assert report.allocation_solver_failures == 0
    assert allocation_solve_rate(report)["status"] == "pass"
    intents = report.risk_intents
    assert intents is not None and len(intents) == 9
    # At most one row per decision bar, in bar order, no fold outside WF.
    timestamps = [intent.decision_bar_open_ts for intent in intents]
    assert timestamps == sorted(set(timestamps))
    assert all(intent.fold_index is None for intent in intents)
    assert all(not intent.halted_before and not intent.reduce_only_before for intent in intents)
    for intent in intents:
        assert set(intent.pre_weights) == set(SYMBOLS10)
        assert intent.proposed_weights is not None
        assert set(intent.executed_increase_symbols) <= set(intent.increase_symbols)
        for symbol in intent.increase_symbols:
            assert Decimal(intent.proposed_weights[symbol]) > Decimal(intent.pre_weights[symbol])
    # The first rebalance buys from cash: proposed increase executed.
    assert intents[0].increase_symbols
    assert intents[0].executed_increase_symbols == intents[0].increase_symbols
    # Report JSON round-trips with the evidence fields.
    assert RotationReport.model_validate(report.model_dump(mode="json")) == report


def test_missing_history_stays_outside_denominator():
    result = simulate10(_series(), _mv_request(), anchor=50)
    report = result.rotation
    # Bars 50..59 breadth-skip (feature warmup), bars 60..89 lack 90
    # aligned returns: fallback, never attempted.
    assert report.allocation_fallback_rebalances == 30
    assert report.allocation_eligible_rebalances == 9
    assert report.allocation_solver_failures == 0
    blocked = [intent for intent in report.risk_intents if intent.reason == "missing_close_history"]
    assert len(blocked) == 30
    breadth = [intent for intent in report.risk_intents if intent.reason == "breadth_skip"]
    assert len(breadth) == 10
    assert all(intent.proposed_weights is None for intent in breadth)
    assert all(intent.proposed_weights is None for intent in blocked)
    assert all(intent.increase_symbols == [] and intent.executed_increase_symbols == []
               for intent in blocked)


def _crash_series(drop):
    """BTC-led book that falls `drop` in one bar after a long build-up."""
    count = 320
    btc = growing(0.02, count=count)
    for index in range(300, count):
        btc[index] = round(btc[299] * (1 - drop), 4)
    series = {
        symbol: bars(growing(rate, count=count))
        for symbol, rate in zip(SYMBOLS10, [0.02, 0.008] + [0.001] * 8, strict=True)
    }
    series["BTCUSDT"] = bars(btc)
    return series


def test_intent_blocked_buy_visible_and_sell_still_executes(monkeypatch):
    # ~10% equity drawdown: past the 8% reduce-only line, short of halt.
    # The allocator is stubbed to propose cap weights: post-crash variance
    # makes the real optimizer hold, and allocator behaviour itself is
    # covered by the real-fixture tests above. This test isolates intent
    # capture and gate blocking.
    from backend import rotation as rotation_module

    def propose_caps(scores, returns, symbols, previous, *, risk_aversion, top_k=2):
        weights = {symbol: 0.45 if symbol in scores else 0.0 for symbol in symbols}
        return weights, {
            "solver_attempted": True, "solver_success": True, "solver_status": "success",
            "solver_message": "fixture", "fallback": False, "mandatory_exit": False,
            "mandatory_turnover": 0.0, "cap_breach": {},
        }

    monkeypatch.setattr(rotation_module.allocator, "allocate_mean_variance", propose_caps)
    series = _crash_series(0.30)
    result = simulate10(series, _mv_request(risk_gate={}), anchor=260,
                        allocation_pct=Decimal("100"))
    intents = result.rotation.risk_intents
    assert intents is not None
    blocked = [
        intent for intent in intents
        if intent.reduce_only_before and not intent.halted_before and intent.increase_symbols
    ]
    assert blocked, "expected a reduce-only intent proposing an increase"
    intent = blocked[0]
    assert intent.executed_increase_symbols == []
    assert "reduce_only" in (intent.reason or "")
    assert Decimal(intent.proposed_weights["BTCUSDT"]) > Decimal(intent.pre_weights["BTCUSDT"])
    # Risk-reducing SELLs still execute on the blocked decision bar.
    sells = [
        fill for fill in result.fills
        if fill.signal_time == intent.decision_bar_open_ts and fill.side == "SELL"
    ]
    assert sells
    assert result.rotation.risk_halt_latched is False


def test_intent_halt_exit_records_empty_target():
    # ~13.5% equity drawdown: past the 12% halt line.
    series = _crash_series(0.60)
    result = simulate10(series, _mv_request(risk_gate={}), anchor=260,
                        allocation_pct=Decimal("50"))
    intents = result.rotation.risk_intents
    halted = [intent for intent in intents if intent.halted_before]
    assert halted
    assert halted[0].reason == "risk_halt"
    assert halted[0].proposed_weights is not None
    assert all(Decimal(weight) == 0 for weight in halted[0].proposed_weights.values())
    assert halted[0].increase_symbols == []
    assert result.rotation.risk_halt_latched is True


def test_intent_fold_assignment_in_walk_forward():
    count = 400
    series = {
        symbol: bars(growing(rate, count=count))
        for symbol, rate in zip(SYMBOLS10, [0.004, 0.001] + [0.0005] * 8, strict=True)
    }
    rotation = _mv_request(rebalance_bars=10)
    search = WalkForwardRequest(train_bars=200, test_bars=50, grid={"risk_aversion": [5]})
    result = walk_forward_rotation(series, rotation=rotation, search=search, **COSTS)
    intents = result.rotation.risk_intents
    assert intents
    folds = result.walk_forward.folds
    first_test_ts = folds[0].test_start
    # OOS only: no train-candidate rows, folds 1-based and monotone.
    assert all(intent.decision_bar_open_ts >= first_test_ts for intent in intents)
    fold_indexes = [intent.fold_index for intent in intents]
    assert fold_indexes == sorted(fold_indexes)
    assert min(fold_indexes) == 1 and max(fold_indexes) == len(folds)
    # Boundary bar (first test bar + one test window) belongs to fold 2.
    boundary = first_test_ts + 50 * 86400
    boundary_intents = [
        intent for intent in intents if intent.decision_bar_open_ts == boundary
    ]
    assert boundary_intents and boundary_intents[0].fold_index == 2
    assert result.rotation.allocation_eligible_rebalances >= len(intents) - len(folds)


def test_fixture_result_is_deterministic_with_instrumentation():
    series = _series()
    first = simulate10(series, _mv_request(), anchor=90)
    second = simulate10(_series(), _mv_request(), anchor=90)
    assert first == second
    assert first.summary.fills > 0
    assert Decimal(first.summary.final_equity) > Decimal("10000")
