"""Append-only research governance artifacts for the Quant upgrade program."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from .manifest import _code_version
from .research_data import canonical_json_bytes

Q7A_TRIALS_START_N = 72
Q7A_SYMBOLS = (
    "BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT", "XRPUSDT",
    "DOGEUSDT", "ADAUSDT", "TRXUSDT", "LINKUSDT", "AVAXUSDT",
)
Q7A_START = "2021-01-01T00:00:00+00:00"
Q7A_END = "2026-12-10T00:00:00+00:00"
Q7A_DISCOVERY_START = "2021-03-02T00:00:00+00:00"
Q7A_DISCOVERY_END = "2023-01-01T00:00:00+00:00"
Q7A_H1_START = "2027-01-01T00:00:00+00:00"
Q7A_H1_END = "2027-03-12T00:00:00+00:00"
Q7A_HYPOTHESES = (
    {"id": "F01", "family": "momentum", "feature": "momentum", "period": 20, "direction": "high"},
    {"id": "F02", "family": "momentum", "feature": "momentum", "period": 60, "direction": "high"},
    {"id": "F03", "family": "ma_gap", "feature": "ma_gap", "period": 20, "direction": "low"},
    {"id": "F04", "family": "ma_gap", "feature": "ma_gap", "period": 60, "direction": "low"},
    {"id": "F05", "family": "volatility", "feature": "volatility", "period": 20, "direction": "low"},
    {"id": "F06", "family": "volatility", "feature": "volatility", "period": 60, "direction": "low"},
    {"id": "F07", "family": "funding_rate", "feature": "funding_rate", "period": 20, "direction": "low"},
    {"id": "F08", "family": "funding_rate", "feature": "funding_rate", "period": 60, "direction": "low"},
    {"id": "F09", "family": "taker_buy_ratio", "feature": "taker_buy_ratio", "period": 20, "direction": "high"},
    {"id": "F10", "family": "taker_buy_ratio", "feature": "taker_buy_ratio", "period": 60, "direction": "high"},
)
Q7A_ROTATION_TRIALS = (
    {"id": "Q7-A-rebalance-3", "rebalance_bars": 3, "n": 83},
    {"id": "Q7-A-rebalance-7", "rebalance_bars": 7, "n": 84},
)


class GovernanceError(ValueError):
    pass


def canonical_sha256(payload: Mapping) -> str:
    return sha256(canonical_json_bytes(payload)).hexdigest()


def finalize_artifact(payload: Mapping) -> dict:
    artifact = dict(payload)
    artifact.pop("sha256", None)
    artifact["sha256"] = canonical_sha256(artifact)
    return artifact


def verify_artifact(artifact: Mapping) -> list[str]:
    if not isinstance(artifact, Mapping):
        return ["artifact is not a mapping"]
    payload = dict(artifact)
    actual = payload.pop("sha256", None)
    if not actual:
        return ["missing sha256"]
    if canonical_sha256(payload) != actual:
        return ["sha256 mismatch"]
    return []


def write_json_artifact(payload: Mapping, path) -> dict:
    artifact = finalize_artifact(payload)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_bytes(canonical_json_bytes(artifact) + b"\n")
    temporary.replace(target)
    return artifact


def read_json_artifact(path) -> dict:
    artifact = json.loads(Path(path).read_text())
    errors = verify_artifact(artifact)
    if errors:
        raise GovernanceError("; ".join(errors))
    return artifact


def trial_config_hash(trial: Mapping) -> str:
    return canonical_sha256(trial)


def q7a_trials() -> list[dict]:
    factor_trials = []
    for offset, hypothesis in enumerate(Q7A_HYPOTHESES, start=1):
        trial = dict(hypothesis)
        trial.update({"kind": "factor", "n": Q7A_TRIALS_START_N + offset})
        factor_trials.append(trial)
    rotation_trials = []
    for trial in Q7A_ROTATION_TRIALS:
        rotation_trials.append({**trial, "kind": "rotation"})
    return factor_trials + rotation_trials


def build_q7a_preregistration(
    *,
    snapshot_sha256: str | None,
    code_version: str | None = None,
) -> dict:
    """Build the pre-registered Q7-A batch definition before measurements run."""
    trials = q7a_trials()
    return {
        "schema_version": 1,
        "artifact_type": "q7a_preregistration",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "code_version": _code_version() if code_version is None else code_version,
        "snapshot_sha256": snapshot_sha256,
        "ledger_start_n": Q7A_TRIALS_START_N,
        "trial_end_n": 84,
        "universe": list(Q7A_SYMBOLS),
        "market": "binance_spot_usdt",
        "timeframe": "1d",
        "window": {"start": Q7A_START, "end": Q7A_END, "interval": "half_open_utc"},
        "discovery": {"start": Q7A_DISCOVERY_START, "end": Q7A_DISCOVERY_END},
        "holdout": {
            "H1": {"start": Q7A_H1_START, "end": Q7A_H1_END},
            "locked": True,
            "opening_authority": "Lam must explicitly say: mở holdout",
        },
        "factor_measurement": {
            "mode": "cross_section",
            "horizon": 3,
            "min_symbols": 8,
            "hac_lag": 3,
            "hypotheses": list(Q7A_HYPOTHESES),
            "discovery_thresholds": {
                "n_eff": 150,
                "coverage": 0.90,
                "signed_ic": 0.03,
                "icir": 0.15,
                "bh_q": 0.10,
                "max_factors": 3,
                "min_factors": 2,
            },
            "confirmation_thresholds": {
                "oos_n_eff": 300,
                "h1_n_eff": 20,
                "coverage": 0.90,
                "signed_ic": 0.02,
                "icir": 0.10,
                "holm_p": 0.05,
            },
        },
        "rotation": {
            "top_k": 2,
            "regime_sma": 200,
            "hedge": False,
            "weighting": "equal",
            "max_weight": 0.45,
            "max_total_weight": 0.90,
            "rebalance_grid": [3, 7],
            "train_bars": 800,
            "test_bars": 100,
        },
        "costs": {"spot_fee": "0.001", "slippage_bps": "5"},
        "trials": trials,
    }


def read_ledger(path) -> list[dict]:
    source = Path(path)
    if not source.exists():
        return []
    entries = []
    for line_number, line in enumerate(source.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise GovernanceError(f"invalid ledger JSON at line {line_number}") from error
    return entries


def validate_ledger(entries: Sequence[Mapping]) -> list[str]:
    errors = []
    previous_hash = None
    for position, entry in enumerate(entries, start=1):
        if entry.get("seq") != position:
            errors.append(f"seq mismatch at {position}")
        if entry.get("previous_sha256") != previous_hash:
            errors.append(f"previous hash mismatch at {position}")
        payload = dict(entry)
        actual = payload.pop("sha256", None)
        if not actual:
            errors.append(f"missing entry hash at {position}")
        elif canonical_sha256(payload) != actual:
            errors.append(f"entry hash mismatch at {position}")
        previous_hash = actual or previous_hash
    return errors


def append_ledger(path, event: str, **fields) -> dict:
    """Append one hash-chained ledger entry after validating existing content."""
    entries = read_ledger(path)
    errors = validate_ledger(entries)
    if errors:
        raise GovernanceError("; ".join(errors))
    payload = {
        "seq": len(entries) + 1,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "previous_sha256": entries[-1]["sha256"] if entries else None,
        "event": event,
        **fields,
    }
    payload["sha256"] = canonical_sha256(payload)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("ab") as output:
        output.write(canonical_json_bytes(payload) + b"\n")
    return payload


def trial_status(entries: Sequence[Mapping]) -> dict[str, str]:
    statuses = {}
    for entry in entries:
        trial_id = entry.get("trial_id")
        if trial_id:
            statuses[trial_id] = entry["event"]
    return statuses


def ensure_trials_reserved(
    ledger_path,
    trials: Sequence[Mapping],
    *,
    preregistration_sha256: str,
    snapshot_sha256: str | None,
) -> list[dict]:
    """Idempotently reserve registered trials; conflicting reuse fails closed."""
    entries = read_ledger(ledger_path)
    validate_or_raise(entries)
    existing = {
        entry.get("trial_id"): entry
        for entry in entries
        if entry.get("trial_id") and entry.get("event") == "reserved"
    }
    appended = []
    for trial in trials:
        config_sha256 = trial_config_hash(trial)
        prior = existing.get(trial["id"])
        if prior is not None:
            if prior.get("config_sha256") != config_sha256:
                raise GovernanceError(f"trial {trial['id']} was reserved with a different config")
            continue
        appended.append(append_ledger(
            ledger_path,
            "reserved",
            trial_id=trial["id"],
            kind=trial["kind"],
            n_before=trial["n"] - 1,
            n_after=trial["n"],
            config_sha256=config_sha256,
            preregistration_sha256=preregistration_sha256,
            snapshot_sha256=snapshot_sha256,
        ))
    return appended


def validate_or_raise(entries: Sequence[Mapping]) -> None:
    errors = validate_ledger(entries)
    if errors:
        raise GovernanceError("; ".join(errors))


def append_trial_events(
    ledger_path,
    trials: Sequence[Mapping],
    event: str,
    *,
    preregistration_sha256: str,
    snapshot_sha256: str | None,
    result_sha256: str | None = None,
    reason: str | None = None,
) -> list[dict]:
    appended = []
    for trial in trials:
        fields = {
            "trial_id": trial["id"],
            "kind": trial["kind"],
            "n_before": trial["n"] - 1,
            "n_after": trial["n"],
            "config_sha256": trial_config_hash(trial),
            "preregistration_sha256": preregistration_sha256,
            "snapshot_sha256": snapshot_sha256,
        }
        if result_sha256 is not None:
            fields["result_sha256"] = result_sha256
        if reason is not None:
            fields["reason"] = reason
        appended.append(append_ledger(ledger_path, event, **fields))
    return appended
