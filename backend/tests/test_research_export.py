import csv
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from uuid import UUID

import pytest

from backend import research_export
from backend.composite import walk_forward_composite
from backend.logistic import walk_forward_logistic
from backend.manifest import build_manifest
from backend.rotation import walk_forward_rotation
from backend.schemas import (
    BacktestDetail, BacktestResult, CompositeStrategy, LogisticStrategy, Manifest, WalkForwardRequest,
)
from backend.tests import test_composite, test_rotation
from backend.tests.test_research_lab import experiment
from backend.tests.test_walk_forward import bars, random_closes, search

RUN_ID = "fixture-wf"
RUN_UUID = UUID("13548268-d96c-43a4-802a-836d159444fc")
EQUITY_HEADER = [
    "schema_version", "run_id", "fold_index", "time", "equity", "cash", "position_units",
    "close", "peak", "drawdown",
]
METRICS = ["return_pct", "sharpe", "max_drawdown_pct", "fills"]
FOLDS_HEADER = [
    "schema_version", "run_id", "fold_index", "train_start", "test_start", "test_end",
    "params_json", *(f"{group}_{field}" for group in ("is", "oos") for field in METRICS),
    "config_sha256", "data_sha256", "code_version", "frozen_data_sha256", "frozen_at",
]


@pytest.fixture(scope="module")
def lab_result():
    request = search()
    result = experiment(bars(random_closes(200)), cost_scenarios=[
        {"fee_rate": "0.001", "slippage_bps": "5"},
        {"fee_rate": "0.002", "slippage_bps": "5"},
    ])
    result.manifest = Manifest.model_validate(build_manifest(
        config=request.model_dump(mode="json"), data_sha256=result.summary.input_sha256,
        code_version="fixture-code",
    ))
    return BacktestResult.model_validate(result.model_dump(mode="json"))


def _rotation_result():
    series = {
        symbol: test_rotation.bars(test_rotation.growing(rate, count=105))
        for symbol, rate in zip(test_rotation.SYMBOLS, (0.004, 0.003, 0.002), strict=True)
    }
    request = test_rotation._walk_request(series)
    return walk_forward_rotation(
        series, rotation=request.rotation, search=request.walk_forward,
        **test_rotation.COSTS,
    )


def _composite_result():
    return walk_forward_composite(
        test_composite.predictive_bars(150),
        composite=CompositeStrategy(
            score={
                "components": [{"feature": "momentum", "period": 1}],
                "weighting": "equal",
            },
            zscore_bars=10, entry="0", exit="-3",
        ),
        search=WalkForwardRequest(train_bars=60, test_bars=30, grid={"zscore_bars": [10]}),
        interval="1d", allocation_pct="100", fee_rate="0", starting_capital="10000",
        source_label="fixture:1d",
    )


def _logistic_result():
    return walk_forward_logistic(
        test_composite.predictive_bars(200),
        logistic=LogisticStrategy(features=[{"feature": "momentum", "period": 1}], horizon=1),
        search=WalkForwardRequest(train_bars=100, test_bars=50, grid={"zscore_bars": [10]}),
        interval="1d", allocation_pct="100", fee_rate="0", starting_capital="10000",
        source_label="fixture:1d",
    )


def _cli(source, out_dir, *args):
    return subprocess.run(
        [sys.executable, "-m", "backend.research_export", "--input", str(source),
         "--out-dir", str(out_dir), *args],
        check=False, capture_output=True, text=True,
    )


def _csv(path, fields):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        assert reader.fieldnames == fields
        return list(reader)


def test_input_raw_cli_smoke_keeps_hash_and_publishes_exactly_two_csvs(tmp_path, lab_result):
    source = tmp_path / "run.json"
    source.write_text(lab_result.model_dump_json(), encoding="utf-8")
    before = sha256(source.read_bytes()).hexdigest()
    out_dir = tmp_path / "exports"

    run = _cli(source, out_dir, "--run-id", RUN_ID)

    assert run.returncode == 0, run.stderr
    run_dir = out_dir / RUN_ID
    assert set(run_dir.iterdir()) == {run_dir / "oos_equity.csv", run_dir / "folds.csv"}
    assert len(_csv(run_dir / "oos_equity.csv", EQUITY_HEADER)) == len(lab_result.equity_curve)
    assert len(_csv(run_dir / "folds.csv", FOLDS_HEADER)) == len(lab_result.walk_forward.folds)
    assert sha256(source.read_bytes()).hexdigest() == before


def _envelope(result, status="succeeded"):
    return BacktestDetail(
        id=RUN_UUID, status=status, created_at="2026-12-05T00:00:00Z",
        request=search(), result=result, error=None,
    ).model_dump(mode="json")


def test_input_succeeded_envelope_uses_the_same_export(tmp_path, lab_result):
    source = tmp_path / "detail.json"
    source.write_text(json.dumps(_envelope(lab_result)), encoding="utf-8")
    out_dir = tmp_path / "exports"

    run = _cli(source, out_dir)

    assert run.returncode == 0, run.stderr
    expected = research_export.export_research(lab_result, str(RUN_UUID), tmp_path / "direct")
    assert [path.read_bytes() for path in expected] == [
        (out_dir / str(RUN_UUID) / path.name).read_bytes() for path in expected
    ]


@pytest.mark.parametrize(("kind", "args", "error"), [
    ("summary", ["--run-id", RUN_ID], "full BacktestResult"),
    ("failed", [], "succeeded"),
    ("queued", [], "succeeded"),
    ("missing-result", [], "full BacktestResult"),
    ("raw", [], "--run-id"),
    ("raw", ["--run-id", "../escape"], "run_id"),
    ("envelope", ["--run-id", "wrong"], "does not match"),
])
def test_invalid_input_does_not_publish(tmp_path, lab_result, kind, args, error):
    if kind in {"failed", "queued", "missing-result", "envelope"}:
        payload = _envelope(
            lab_result if kind == "envelope" else None,
            status=kind if kind in {"failed", "queued"} else "succeeded",
        )
    elif kind == "summary":
        payload = {"folds": 4, "fold_returns": ["0.1"]}
    else:
        payload = lab_result.model_dump(mode="json")
    source = tmp_path / "run.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    out_dir = tmp_path / "exports"

    run = _cli(source, out_dir, *args)

    assert run.returncode != 0
    assert error in run.stderr
    assert not out_dir.exists()


@pytest.mark.parametrize(("problem", "message"), [
    ("missing", "no walk-forward folds"),
    ("empty", "no walk-forward folds"),
    ("conflict", "disagree"),
    ("duplicate", "strictly increasing"),
    ("overlap", "overlap"),
    ("short", "expected 20"),
    ("boundary", "boundaries"),
    ("outside", "outside"),
])
def test_invalid_fold_or_curve_leaves_no_output(tmp_path, lab_result, problem, message):
    result = lab_result.model_copy(deep=True)
    report = result.walk_forward
    result.research_lab = None
    if problem == "missing":
        result.walk_forward = None
    elif problem == "empty":
        report.folds.clear()
    elif problem == "conflict":
        result.research_lab = lab_result.research_lab.model_copy(deep=True)
        report.folds[0].params["fast"] = 99
    elif problem == "duplicate":
        result.equity_curve[1].time = result.equity_curve[0].time
    elif problem == "overlap":
        report.folds[1].test_start = report.folds[0].test_end
    elif problem == "short":
        result.equity_curve.pop(1)
    elif problem == "boundary":
        report.folds[0].test_start -= 1
    elif problem == "outside":
        result.equity_curve[0].time -= 1
    out_dir = tmp_path / "exports"

    with pytest.raises(ValueError, match=message):
        research_export.export_research(result, RUN_ID, out_dir)

    assert not out_dir.exists()


@pytest.mark.parametrize("evaluator", ["lab", "rotation", "composite", "logistic"])
def test_rows_match_each_full_evaluator_result(tmp_path, lab_result, evaluator):
    result = {
        "lab": lambda: lab_result,
        "rotation": _rotation_result,
        "composite": _composite_result,
        "logistic": _logistic_result,
    }[evaluator]()
    equity_path, folds_path = research_export.export_research(result, RUN_ID, tmp_path)

    equity_rows = _csv(equity_path, EQUITY_HEADER)
    fold_rows = _csv(folds_path, FOLDS_HEADER)
    report = result.walk_forward
    assert len(fold_rows) == len(report.folds)
    assert len(equity_rows) == len(result.equity_curve) == len(fold_rows) * report.test_bars

    expected_provenance = (
        [result.manifest.config_sha256, result.manifest.data_sha256, result.manifest.code_version,
         result.research_lab.frozen_data_sha256, result.research_lab.frozen_at]
        if evaluator == "lab" else [""] * 5
    )
    for index, (fold, row) in enumerate(zip(report.folds, fold_rows, strict=True), start=1):
        assert [row[field] for field in FOLDS_HEADER[:6]] == [
            "1", RUN_ID, str(index), str(fold.train_start), str(fold.test_start), str(fold.test_end),
        ]
        assert json.loads(row["params_json"]) == fold.params
        for group, segment in (("is", fold.in_sample), ("oos", fold.out_of_sample)):
            assert [row[f"{group}_{field}"] for field in METRICS] == [
                "" if value is None else str(value)
                for value in (getattr(segment, field) for field in METRICS)
            ]
        assert [row[field] for field in FOLDS_HEADER[-5:]] == expected_provenance
        start = (index - 1) * report.test_bars
        stop = index * report.test_bars
        assert equity_rows[start]["time"] == row["test_start"]
        assert equity_rows[stop - 1]["time"] == row["test_end"]
        for point, equity_row in zip(result.equity_curve[start:stop], equity_rows[start:stop], strict=True):
            assert equity_row == {
                **{key: str(value) for key, value in point.model_dump().items()},
                "schema_version": "1", "run_id": RUN_ID, "fold_index": str(index),
            }


def test_holdout_only_nested_report_and_decimal_text(tmp_path, lab_result):
    result = lab_result.model_copy(deep=True)
    result.walk_forward = None
    result.equity_curve[0].equity = "10002.1250"
    result.research_lab.walk_forward.folds[0].out_of_sample.return_pct = "-0.012300"
    result.research_lab.walk_forward.folds[0].in_sample.sharpe = None

    equity, folds = research_export.export_research(result, RUN_ID, tmp_path)
    rows = _csv(equity, EQUITY_HEADER)
    assert max(int(row["time"]) for row in rows) < result.research_lab.holdout.start_time
    assert rows[0]["equity"] == "10002.1250"
    first = _csv(folds, FOLDS_HEADER)[0]
    assert first["oos_return_pct"] == "-0.012300"
    assert first["is_sharpe"] == ""


def test_invalid_holdout_overlap_is_rejected_even_when_fold_and_curve_agree(tmp_path, lab_result):
    result = lab_result.model_copy(deep=True)
    result.research_lab.holdout.start_time = result.equity_curve[-1].time

    with pytest.raises(ValueError, match="holdout"):
        research_export.export_research(result, RUN_ID, tmp_path)

    assert not list(tmp_path.iterdir())


def test_rows_publish_atomically_if_second_write_fails(tmp_path, lab_result, monkeypatch):
    write = research_export._write_csv

    def fail_folds(path, *args):
        if path.name == "folds.csv":
            raise OSError("synthetic write failure")
        write(path, *args)

    monkeypatch.setattr(research_export, "_write_csv", fail_folds)
    with pytest.raises(OSError, match="synthetic write failure"):
        research_export.export_research(lab_result, RUN_ID, tmp_path)

    assert not list(tmp_path.iterdir())


def test_rows_retry_is_identical_and_rejects_conflicting_content(tmp_path, lab_result):
    def export():
        return research_export.export_research(lab_result, RUN_ID, tmp_path)

    with ThreadPoolExecutor(2) as pool:
        first, second = list(pool.map(lambda _: export(), range(2)))
    before = [path.read_bytes() for path in first]
    assert first == second == export()
    changed = lab_result.model_copy(deep=True)
    changed.equity_curve[0].cash = "999.0"

    with pytest.raises(ValueError, match="different content"):
        research_export.export_research(changed, RUN_ID, tmp_path)

    assert [path.read_bytes() for path in first] == before
    assert list(tmp_path.iterdir()) == [tmp_path / RUN_ID]
