"""Publish the OOS curve and fold metrics of a full walk-forward result."""

import argparse
import csv
import json
import re
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from .schemas import BacktestDetail, BacktestResult, EquityPoint, WalkForwardFold

_EQUITY_FIELDS = ("equity", "cash", "position_units", "close", "peak", "drawdown")
_SEGMENT_FIELDS = ("return_pct", "sharpe", "max_drawdown_pct", "fills")
_MANIFEST_FIELDS = ("config_sha256", "data_sha256", "code_version")
_FREEZE_FIELDS = ("frozen_data_sha256", "frozen_at")
_ROW_KEY = ("schema_version", "run_id", "fold_index")
_EQUITY_HEADER = (*_ROW_KEY, "time", *_EQUITY_FIELDS)
_FOLDS_HEADER = (
    *_ROW_KEY, "train_start", "test_start", "test_end", "params_json",
    *(f"{prefix}_{field}" for prefix in ("is", "oos") for field in _SEGMENT_FIELDS),
    *_MANIFEST_FIELDS, *_FREEZE_FIELDS,
)
_FILES = ("oos_equity.csv", "folds.csv")


def _validated_windows(result: BacktestResult) -> list[tuple[WalkForwardFold, list[EquityPoint]]]:
    lab = result.research_lab
    report = result.walk_forward
    if lab is not None:
        if report is not None and report != lab.walk_forward:
            raise ValueError("walk_forward and research_lab.walk_forward disagree")
        report = lab.walk_forward
    if report is None or not report.folds:
        raise ValueError("result has no walk-forward folds")
    if report.test_bars <= 0:
        raise ValueError("walk-forward test_bars must be positive")

    curve = result.equity_curve
    times = [point.time for point in curve]
    if any(left >= right for left, right in pairwise(times)):
        raise ValueError("equity timestamps must be strictly increasing")

    windows = []
    previous_end = None
    offset = 0
    for index, fold in enumerate(report.folds, start=1):
        if not fold.train_start < fold.test_start <= fold.test_end:
            raise ValueError(f"invalid timestamps for fold {index}")
        if previous_end is not None and fold.test_start <= previous_end:
            raise ValueError("folds overlap or are out of order")
        if lab is not None and fold.test_end >= lab.holdout.start_time:
            raise ValueError(f"fold {index} overlaps the holdout")

        if offset < len(times) and times[offset] < fold.test_start:
            raise ValueError(f"equity point outside the test window for fold {index}")
        end = bisect_right(times, fold.test_end, lo=offset)
        points = curve[offset:end]
        if len(points) != report.test_bars:
            raise ValueError(f"fold {index} has {len(points)} equity points, expected {report.test_bars}")
        if points[0].time != fold.test_start or points[-1].time != fold.test_end:
            raise ValueError(f"equity points do not match the test boundaries for fold {index}")
        windows.append((fold, points))
        previous_end = fold.test_end
        offset = end

    if offset != len(curve):
        raise ValueError("equity points outside the walk-forward test windows")
    return windows


def _write_csv(path: Path, columns: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def _publish(staged: Path, target: Path) -> None:
    if not target.exists() and not target.is_symlink():
        try:
            staged.rename(target)
            return
        except OSError:
            # A concurrent export may have published the pair after the existence check.
            if not target.exists() and not target.is_symlink():
                raise

    if (
        target.is_dir() and not target.is_symlink()
        and {path.name for path in target.iterdir()} == set(_FILES)
        and all(
            (target / name).is_file() and not (target / name).is_symlink()
            and (target / name).read_bytes() == (staged / name).read_bytes()
            for name in _FILES
        )
    ):
        return
    raise ValueError(f"export already exists with different content: {target}")


def export_research(result: BacktestResult, run_id: str, out_dir: Path) -> tuple[Path, Path]:
    """Write the CSV pair to out_dir/run_id and return (oos_equity, folds).

    Manifest hashes identify the run. Research Lab's freeze hash identifies its
    training and test data. CSV decimal text comes directly from the result.
    """
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", run_id) is None:
        raise ValueError("run_id must be a safe path component of 1 to 128 characters")
    windows = _validated_windows(result)
    provenance = (
        *(getattr(result.manifest, field, None) for field in _MANIFEST_FIELDS),
        *(getattr(result.research_lab, field, None) for field in _FREEZE_FIELDS),
    )
    equity_rows = (
        (1, run_id, index, point.time, *(getattr(point, field) for field in _EQUITY_FIELDS))
        for index, (_, points) in enumerate(windows, start=1)
        for point in points
    )
    fold_rows = (
        (
            1, run_id, index, fold.train_start, fold.test_start, fold.test_end,
            json.dumps(fold.params, sort_keys=True, separators=(",", ":")),
            *(getattr(segment, field) for segment in (fold.in_sample, fold.out_of_sample)
              for field in _SEGMENT_FIELDS),
            *provenance,
        )
        for index, (fold, _) in enumerate(windows, start=1)
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / run_id
    with TemporaryDirectory(prefix=".research-export-", dir=out_dir) as staging:
        staged = Path(staging)
        _write_csv(staged / _FILES[0], _EQUITY_HEADER, equity_rows)
        _write_csv(staged / _FILES[1], _FOLDS_HEADER, fold_rows)
        _publish(staged, target)
    return target / _FILES[0], target / _FILES[1]


def _load_result(path: Path, run_id: str | None) -> tuple[BacktestResult, str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("input must contain a full BacktestResult JSON object")

    if "status" in payload or "result" in payload:
        if payload.get("status") != "succeeded":
            raise ValueError("BacktestDetail status must be succeeded")
        detail = BacktestDetail.model_validate(payload)
        if detail.result is None:
            raise ValueError("BacktestDetail must contain a full BacktestResult")
        if run_id is not None and run_id != str(detail.id):
            raise ValueError("--run-id does not match the BacktestDetail id")
        return detail.result, str(detail.id)

    if run_id is None:
        raise ValueError("--run-id is required for a bare BacktestResult")
    if not {"summary", "equity_curve", "fills"} <= payload.keys():
        raise ValueError("input must contain a full BacktestResult with summary, equity_curve and fills")
    return BacktestResult.model_validate(payload), run_id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--run-id", help="Required for a bare BacktestResult")
    parser.add_argument("--out-dir", required=True, type=Path)
    args = parser.parse_args()

    try:
        result, run_id = _load_result(args.input, args.run_id)
        export_research(result, run_id, args.out_dir)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
