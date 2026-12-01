import argparse
import hashlib
import json
import os
from pathlib import Path
from shutil import rmtree
import stat
import sys
from tempfile import mkdtemp

from .constants import (
    DEFAULT_FEE_RATE, DEFAULT_POSITION_SIZE, DEFAULT_STARTING_CAPITAL,
    EQUITY_COLUMNS, FILL_COLUMNS,
)
from decimal import Decimal, InvalidOperation, localcontext

from . import metrics as risk_metrics
from .engine import ACCOUNTING, ExecutionConfig, simulate
from .report import render_report
from .validation import Issue, Rejected, is_local_path, parameters, read_input, validate

OUTPUT_NAMES = ("fills.csv", "equity.csv", "summary.json", "errors.csv", "report.html", "metrics.json")
METRIC_QUANTUM = Decimal("0.0001")
ERROR_COLUMNS = ("code", "row", "column")
PARAMETER_DEFAULTS = {
    "--starting-capital": DEFAULT_STARTING_CAPITAL,
    "--position-size": DEFAULT_POSITION_SIZE,
    "--fee-rate": DEFAULT_FEE_RATE,
}


def _parameter_args(argv):
    arguments = iter(argv)
    for argument in arguments:
        if argument == "--":
            yield argument
            yield from arguments
            break
        if argument in PARAMETER_DEFAULTS:
            value = next(arguments, None)
            if value is not None:
                argument = f"{argument}={value}"
        yield argument


def _retry_readonly_cleanup(remove, path, exc_info):
    error = exc_info[1]
    if not isinstance(error, PermissionError):
        raise error
    entry = os.lstat(path)
    mode = entry.st_mode
    if entry.st_nlink > 1 or not stat.S_ISREG(mode) or mode & stat.S_IWUSR:
        raise error
    os.chmod(path, stat.S_IMODE(mode) | stat.S_IWUSR)
    remove(path)


def _cleanup_stage(stage):
    try:
        rmtree(stage, onerror=_retry_readonly_cleanup)
    except OSError as exc:
        print(f"Warning: could not remove output staging directory {stage}: {exc}", file=sys.stderr)


def _write_outputs(out, outputs):
    out.mkdir(parents=True, exist_ok=True)
    stage = Path(mkdtemp(prefix=".quanttrading-", dir=out))
    retain_backups = False
    try:
        existing = []
        for name, content in outputs.items():
            (stage / name).write_bytes(content.encode("utf-8"))
        for name in OUTPUT_NAMES:
            destination = out / name
            try:
                mode = destination.lstat().st_mode
            except FileNotFoundError:
                continue
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                raise OSError(f"Output path is not a regular file: {destination}")
            existing.append(name)

        stale = [name for name in existing if name not in outputs]
        changed = {}
        retain_backups = True
        try:
            for name in (*outputs, *stale):
                destination = out / name
                if name in existing:
                    backup = stage / (name + ".previous")
                    changed[name] = backup
                    os.replace(destination, backup)
                if name in outputs:
                    changed.setdefault(name, None)
                    os.replace(stage / name, destination)
        except BaseException as publish_error:
            rollback_errors = []
            for name, backup in reversed(changed.items()):
                try:
                    if backup is None:
                        (out / name).unlink(missing_ok=True)
                        continue
                    try:
                        backup.lstat()
                    except FileNotFoundError:
                        continue
                    os.replace(backup, out / name)
                except BaseException as rollback_error:
                    rollback_errors.append((name, rollback_error))
            if rollback_errors:
                details = "; ".join(f"{name}: {error}" for name, error in rollback_errors)
                message = f"rollback failed ({details}); recovery files kept at {stage}"
                if isinstance(publish_error, OSError):
                    interrupt = next((error for _, error in rollback_errors
                                      if not isinstance(error, OSError)), None)
                    if interrupt is None:
                        raise OSError(f"{publish_error}; {message}") from publish_error
                    print(message, file=sys.stderr)
                    raise interrupt from publish_error
                print(message, file=sys.stderr)
            else:
                retain_backups = False
            raise
        else:
            retain_backups = False
    finally:
        if not retain_backups:
            _cleanup_stage(stage)


def _csv(header, rows):
    return "\n".join([",".join(header), *(",".join(row) for row in rows)]) + "\n"


def _errors_csv(issues):
    return _csv(ERROR_COLUMNS, ((issue.code, str(issue.row), issue.column) for issue in issues))


def _input_alias(input_path, out):
    if not is_local_path(input_path):
        return None
    source = Path(input_path)
    follow_symlinks = True
    try:
        source_stat = source.stat()
    except OSError:
        try:
            source_stat = source.lstat()
        except OSError:
            return None
        if not stat.S_ISLNK(source_stat.st_mode):
            return None
        follow_symlinks = False
    resolved = None
    if follow_symlinks:
        try:
            resolved = os.path.normcase(os.path.realpath(source))
        except OSError:
            pass
    for name in OUTPUT_NAMES:
        destination = out / name
        if resolved is not None and os.path.normcase(os.path.realpath(destination)) == resolved:
            return name
        try:
            if os.path.samestat(source_stat, destination.stat(follow_symlinks=follow_symlinks)):
                return name
        except (FileNotFoundError, NotADirectoryError):
            continue
    return None


def _execution(slippage_bps, on_insufficient_cash):
    try:
        return ExecutionConfig(Decimal(slippage_bps), on_insufficient_cash)
    except (InvalidOperation, ValueError):
        raise Rejected(3, Issue("E102_BAD_PARAMETER", column="slippage_bps")) from None


def compute_metrics(fills, equity, periods_per_year):
    """Sharpe, Sortino and win rate of a finished run, as fixed four-decimal strings or None."""
    def text(value):
        return None if value is None else format(value.quantize(METRIC_QUANTUM), "f")

    with localcontext(ACCOUNTING):
        equities = [Decimal(row[4]) for row in equity]
        pnls, buy = [], None
        for fill in fills:
            if fill[3] == "BUY":
                buy = fill
            elif buy is not None:
                pnls.append(Decimal(fill[6]) - Decimal(fill[7]) - Decimal(buy[6]) - Decimal(buy[7]))
                buy = None
        return {
            "periods_per_year": str(periods_per_year),
            "round_trips": str(len(pnls)),
            "sharpe": text(risk_metrics.sharpe(equities, periods_per_year)),
            "sortino": text(risk_metrics.sortino(equities, periods_per_year)),
            "win_rate": text(risk_metrics.win_rate(pnls)),
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run a local ohlc-signal/v2 backtest.",
                                     allow_abbrev=False)
    parser.add_argument("input", help="local OHLC+signal CSV path")
    parser.add_argument("--out", required=True, help="output directory")
    for flag, default in PARAMETER_DEFAULTS.items():
        parser.add_argument(flag, default=default)
    parser.add_argument("--html", action="store_true", help="also write a standalone report.html")
    parser.add_argument("--slippage-bps", default="0", help="adverse fill slippage in basis points (0-1000)")
    parser.add_argument("--on-insufficient-cash", choices=("raise", "reject"), default="raise",
                        help="reject: skip an unaffordable buy and count it instead of failing the run")
    parser.add_argument("--metrics", action="store_true", help="also write metrics.json (Sharpe, Sortino, win rate)")
    parser.add_argument("--periods-per-year", type=int, default=365,
                        help="bars per year used to annualise metrics (default 365)")
    args = parser.parse_args(_parameter_args(sys.argv[1:] if argv is None else argv))

    out_is_local = is_local_path(args.out)
    status, issues = 0, ()
    try:
        params = parameters(args.starting_capital, args.position_size, args.fee_rate)
        execution = _execution(args.slippage_bps, args.on_insufficient_cash)
        if args.periods_per_year < 1:
            raise Rejected(3, Issue("E102_BAD_PARAMETER", column="periods_per_year"))
        if out_is_local:
            raw = read_input(args.input)
            bars = validate(raw)
            basename = os.fsencode(Path(args.input).name).decode("utf-8", errors="backslashreplace")
            fills, equity, summary = simulate(
                bars, params, basename, hashlib.sha256(raw).hexdigest(), execution
            )
    except Rejected as exc:
        status, issues = exc.exit_code, exc.issues

    if not out_is_local:
        issues = (*issues, Issue("E103_INPUT_NOT_LOCAL", column="out"))
        sys.stderr.buffer.write(_errors_csv(issues).encode("utf-8"))
        return 3

    if status:
        outputs = {"errors.csv": _errors_csv(issues)}
    else:
        outputs = {
            "fills.csv": _csv(FILL_COLUMNS, fills),
            "equity.csv": _csv(EQUITY_COLUMNS, equity),
            "summary.json": json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
        }
        metrics = compute_metrics(fills, equity, args.periods_per_year) if args.metrics else None
        if metrics:
            outputs["metrics.json"] = json.dumps(metrics, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
        if args.html:
            outputs["report.html"] = render_report(summary, fills, equity, metrics)

    out = Path(args.out)
    try:
        alias = _input_alias(args.input, out)
    except OSError as exc:
        print(f"Cannot check output paths: {exc}", file=sys.stderr)
        return 3
    if alias:
        print(f"Output {alias} aliases the input file; no output was written.", file=sys.stderr)
        return 3

    try:
        _write_outputs(out, outputs)
    except OSError as exc:
        print(f"Cannot write backtest output: {exc}", file=sys.stderr)
        return 3
    return status


if __name__ == "__main__":
    raise SystemExit(main())
