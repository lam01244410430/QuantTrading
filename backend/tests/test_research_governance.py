import json

import pytest

from backend.research_governance import (
    GovernanceError,
    append_ledger,
    append_trial_events,
    build_q7a_preregistration,
    ensure_trials_reserved,
    q7a_trials,
    read_json_artifact,
    read_ledger,
    trial_config_hash,
    validate_ledger,
    write_json_artifact,
)


def test_json_artifact_round_trip_and_tamper_detection(tmp_path):
    path = tmp_path / "artifact.json"
    artifact = write_json_artifact({"schema_version": 1, "value": "x"}, path)

    assert read_json_artifact(path) == artifact
    tampered = dict(artifact)
    tampered["value"] = "y"
    path.write_text(json.dumps(tampered))
    with pytest.raises(GovernanceError, match="sha256 mismatch"):
        read_json_artifact(path)


def test_q7a_preregistration_registers_exact_trials_and_locked_holdout():
    artifact = build_q7a_preregistration(snapshot_sha256="snapshot", code_version="commit")
    trials = artifact["trials"]

    assert artifact["ledger_start_n"] == 72
    assert artifact["trial_end_n"] == 84
    assert [trial["n"] for trial in trials] == list(range(73, 85))
    assert [trial["id"] for trial in trials[:2]] == ["F01", "F02"]
    assert trials[0]["period"] == 20
    assert trials[1]["period"] == 60
    assert trials[-2]["rebalance_bars"] == 3
    assert trials[-1]["rebalance_bars"] == 7
    assert artifact["holdout"]["locked"] is True
    assert "mở holdout" in artifact["holdout"]["opening_authority"]
    assert artifact["snapshot_sha256"] == "snapshot"
    assert artifact["code_version"] == "commit"


def test_ledger_is_append_only_hash_chained_and_tamper_evident(tmp_path):
    path = tmp_path / "ledger.jsonl"
    first = append_ledger(path, "reserved", trial_id="F01", n_before=72, n_after=73)
    second = append_ledger(path, "completed", trial_id="F01", n_before=72, n_after=73)

    entries = read_ledger(path)
    assert entries == [first, second]
    assert second["previous_sha256"] == first["sha256"]
    assert validate_ledger(entries) == []

    lines = path.read_text().splitlines()
    forged = json.loads(lines[0])
    forged["trial_id"] = "F02"
    lines[0] = json.dumps(forged)
    path.write_text("\n".join(lines) + "\n")
    assert "entry hash mismatch at 1" in validate_ledger(read_ledger(path))
    with pytest.raises(GovernanceError, match="entry hash mismatch"):
        append_ledger(path, "failed", trial_id="F03")


def test_trial_reservation_is_idempotent_for_same_config(tmp_path):
    path = tmp_path / "ledger.jsonl"
    trials = q7a_trials()[:2]

    first = ensure_trials_reserved(
        path, trials, preregistration_sha256="pre", snapshot_sha256="snapshot",
    )
    second = ensure_trials_reserved(
        path, trials, preregistration_sha256="pre", snapshot_sha256="snapshot",
    )

    assert len(first) == 2
    assert second == []
    assert [entry["trial_id"] for entry in read_ledger(path)] == ["F01", "F02"]
    assert read_ledger(path)[0]["n_before"] == 72
    assert read_ledger(path)[1]["n_after"] == 74


def test_trial_reservation_conflicting_config_fails_closed(tmp_path):
    path = tmp_path / "ledger.jsonl"
    trial = q7a_trials()[0]
    ensure_trials_reserved(
        path, [trial], preregistration_sha256="pre", snapshot_sha256="snapshot",
    )
    changed = {**trial, "period": 21}

    with pytest.raises(GovernanceError, match="different config"):
        ensure_trials_reserved(
            path, [changed], preregistration_sha256="pre", snapshot_sha256="snapshot",
        )


def test_trial_events_carry_hashes_and_reasons(tmp_path):
    path = tmp_path / "ledger.jsonl"
    trial = q7a_trials()[0]
    append_trial_events(
        path,
        [trial],
        "failed",
        preregistration_sha256="pre",
        snapshot_sha256="snapshot",
        result_sha256="result",
        reason="infrastructure",
    )

    entry = read_ledger(path)[0]
    assert entry["event"] == "failed"
    assert entry["config_sha256"] == trial_config_hash(trial)
    assert entry["result_sha256"] == "result"
    assert entry["reason"] == "infrastructure"
    assert validate_ledger([entry]) == []
