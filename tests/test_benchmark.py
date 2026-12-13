"""Deterministic regression-gate tests, without relying on wall-clock timings."""

import argparse
import importlib.util
import json
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "benchmark", Path(__file__).resolve().parents[1] / "scripts" / "benchmark.py"
)
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)


def result(before: float, after: float) -> dict:
    """Build a comparison from known median timings."""
    return {
        "baseline": {"valid": True, "median_seconds": before},
        "candidate": {"valid": True, "median_seconds": after},
        "delta_percent": (after / before - 1) * 100,
    }


@pytest.mark.parametrize(
    "before,after,pct,seconds,failed",
    [
        (1, 1.25, 10, 0.1, True),
        (1, 1.25, 30, 0.1, False),
        (1, 1.25, 10, 0.5, False),
        (1, 1.25, 25, 0.1, False),
        (1, 1.25, 10, 0.25, False),
        (1, 0.5, 0, 0, False),
        (1, 10, None, 0, False),
    ],
)
def test_both_thresholds_required(before, after, pct, seconds, failed) -> None:
    """Percentage and absolute limits must both be strictly exceeded."""
    failures = benchmark.regression_failures({"case": result(before, after)}, pct, seconds)
    assert failures == (["case"] if failed else [])


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "-inf"])
def test_invalid_threshold(value: str) -> None:
    """Reject thresholds that could silently disable the gate."""
    with pytest.raises(argparse.ArgumentTypeError):
        benchmark.nonnegative(value)


@pytest.mark.parametrize("evidence", [False, True])
@pytest.mark.parametrize("outcome", ["pass", "regression", "invalid"])
def test_main_exit_status_and_reports(outcome, evidence, tmp_path, monkeypatch, capsys) -> None:
    """Reports survive failures and the executable returns a blocking exit status."""
    monkeypatch.setattr(benchmark, "git", lambda *args: "test-sha")
    monkeypatch.setattr(benchmark, "export_baseline", lambda *args: None)
    monkeypatch.setattr(benchmark.shutil, "copytree", lambda *args, **kwargs: None)

    def run(repo, scenario, iterations) -> dict:
        """Supply controlled timings instead of launching benchmark workers."""
        candidate = repo.name == "candidate"
        if candidate and outcome == "invalid":
            return {"valid": False, "error": "missing expected value"}
        elapsed = 2.0 if candidate and outcome == "regression" else 1.0
        return {"valid": True, "seconds_per_load": elapsed, "loads": 1}

    monkeypatch.setattr(benchmark, "run_worker", run)
    report_path = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark",
            "--samples",
            "1",
            "--scenarios",
            "cold_shared",
            "--fail-on-regression-pct",
            "3",
            "--fail-on-regression-s",
            "0.0001",
            "--json",
            str(report_path),
        ],
    )
    if evidence:
        sys.argv.extend(["--regression-alpha", "0.05"])
        sys.argv[sys.argv.index("--samples") + 1] = "11"
    assert benchmark.main() == (0 if outcome == "pass" else 1)
    report = json.loads(report_path.read_text())
    assert report["regression_guard"]["failed_scenarios"] == (
        ["cold_shared"] if outcome == "regression" else []
    )
    output = capsys.readouterr().out
    assert "Regression guard:" in output
    if outcome == "invalid":
        assert "INVALID" in output
        assert "missing expected value" in output


def paired_result(after: list, before: float = 1.0) -> dict:
    """Build a result with one independent worker observation per pair."""
    row = result(before, benchmark.statistics.median(after))
    row["baseline"]["runs"] = [{"valid": True, "seconds_per_load": before} for _ in after]
    row["candidate"]["runs"] = [{"valid": True, "seconds_per_load": value} for value in after]
    return row


@pytest.mark.parametrize(
    "after,exceedances,non_ties,p_value",
    [
        ([1.0] * 11, 0, 11, 1.0),
        ([1.5] * 11, 11, 11, 1 / 2048),
        ([1.5] * 10 + [1.0], 10, 11, 12 / 2048),
        ([1.25] * 11, 0, 0, 1.0),
        ([1.25] * 3 + [1.5] * 8, 8, 8, 1 / 256),
    ],
)
def test_paired_evidence(after, exceedances, non_ties, p_value) -> None:
    """Use exact binomial tails, excluding pairs exactly at the practical limit."""
    evidence = benchmark.regression_evidence(paired_result(after), 25, 0.1)
    assert evidence["exceedances"] == exceedances
    assert evidence["non_ties"] == non_ties
    assert evidence["p_value"] == p_value


def test_multiple_scenario_correction() -> None:
    """A marginal single-scenario result must not fail a 34-scenario family."""
    row = paired_result([1.5] * 10 + [1.0])
    assert benchmark.regression_failures({"case": row}, 3, 0.1, 0.05) == ["case"]
    rows = {str(index): row for index in range(34)}
    assert benchmark.regression_failures(rows, 3, 0.1, 0.05) == []
    rows["0"] = paired_result([1.5] * 11)
    assert benchmark.regression_failures(rows, 3, 0.1, 0.05) == ["0"]


def test_timing_outliers_do_not_establish_regression() -> None:
    """A median crossing with inconsistent pairs is reported but not a proven regression."""
    row = paired_result([1.5] * 6 + [0.8] * 5)
    assert benchmark.regression_failures({"case": row}, 3, 0.1) == ["case"]
    assert benchmark.regression_failures({"case": row}, 3, 0.1, 0.05) == []


@pytest.mark.parametrize("value", ["0", "1", "-0.1", "nan", "inf"])
def test_invalid_significance(value: str) -> None:
    """Reject significance levels that disable evidence checking."""
    with pytest.raises(argparse.ArgumentTypeError):
        benchmark.probability(value)


def test_reject_insufficient_samples(monkeypatch) -> None:
    """Do not allow a gate configuration that cannot detect even a consistent slowdown."""
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "benchmark",
            "--samples",
            "5",
            "--fail-on-regression-pct",
            "3",
            "--regression-alpha",
            "0.05",
        ],
    )
    with pytest.raises(SystemExit) as error:
        benchmark.main()
    assert error.value.code == 2


def test_require_threshold_with_significance(monkeypatch) -> None:
    """Evidence checking requires an explicit practical regression threshold."""
    monkeypatch.setattr(sys, "argv", ["benchmark", "--regression-alpha", "0.05"])
    with pytest.raises(SystemExit) as error:
        benchmark.main()
    assert error.value.code == 2


def test_consistent_eleven_percent_regression_is_detected() -> None:
    """Detect a realistic 0.22 ms slowdown even with three faster/noisy pairs."""
    rows = {str(index): paired_result([0.002] * 21, before=0.002) for index in range(34)}
    rows["0"] = paired_result([0.00222] * 18 + [0.002] * 3, before=0.002)
    assert benchmark.regression_failures(rows, 3, 0.0001, 0.05) == ["0"]


@pytest.mark.parametrize("candidate", [[], [{"seconds_per_load": 1.0}]])
def test_reject_unpaired_evidence(candidate) -> None:
    """Missing or mismatched worker pairs cannot silently count as valid evidence."""
    row = paired_result([1.0])
    row["baseline"]["runs"] = []
    row["candidate"]["runs"] = candidate
    with pytest.raises(ValueError, match="nonempty paired samples"):
        benchmark.regression_evidence(row, 3, 0.0001)
