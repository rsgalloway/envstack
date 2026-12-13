#!/usr/bin/env python3
"""Compare the working tree with a Git baseline using isolated benchmark workers.

Usage: python scripts/benchmark.py --baseline master --json /tmp/envstack-benchmark.json
Library timings exclude process startup; CLI timings include it. Fixture creation
and validation are untimed. Correctness failures are reported without timing comparisons; they cannot masquerade as speed improvements.
"""

import argparse
import gc
import json
import math
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_SCENARIOS = tuple(
    "example_{}_{}".format(example, operation)
    for example in ("default", "tools", "dev", "project")
    for operation in ("cold_resolve", "warm_resolve", "cold_init", "warm_init", "revert", "cli")
)
SCENARIOS = (
    "cold_shared",
    "warm_shared",
    "uncached_shared",
    "cold_deep",
    "warm_deep",
    "collision",
    "envpath",
    "cold_init",
    "warm_init",
    "revert",
) + EXAMPLE_SCENARIOS


def git(*args: str) -> str:
    """Run a read-only Git command in the candidate repository."""
    return subprocess.check_output(["git", *args], cwd=str(ROOT), text=True).strip()


def export_baseline(commit: str, destination: Path) -> None:
    """Export baseline library files without switching branches or modifying Git state."""
    archive = destination / "baseline.tar"
    subprocess.run(
        ["git", "archive", "--format=tar", "--output", str(archive), commit, "lib"],
        cwd=str(ROOT),
        check=True,
    )
    with tarfile.open(str(archive)) as bundle:
        for member in bundle.getmembers():
            target = destination / member.name
            target.resolve().relative_to(destination.resolve())
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as source:
                    target.write_bytes(source.read())
            else:
                raise ValueError("Unsupported baseline archive entry: " + member.name)


def activation_worker(
    root: Path, scenario: str, iterations: int, expected: Dict[str, str]
) -> Dict[str, Any]:
    """Time activation or restoration separately, checking process state each cycle.

    Use 20 import paths with ten shared between the old and new environment.
    Pair every init with revert so iterations start from identical state. Setup,
    the opposite operation, and validation are excluded from the timer.
    """
    from envstack import env

    paths = [str(root / ("python_{}".format(index))) for index in range(30)]
    old_paths, new_paths = paths[:20], paths[10:]
    os.environ["PYTHONPATH"] = os.pathsep.join(old_paths)
    sys.path[:0] = old_paths
    before_path = sys.path[:]
    before_environ = dict(os.environ)
    app = root / "app.env"
    data = json.loads(app.read_text())
    data["all"]["PYTHONPATH"] = os.pathsep.join(new_paths)
    app.write_text(json.dumps(data))
    activated_path = new_paths + before_path[20:]

    def check_active() -> None:
        """Verify activation values and exact path ordering outside the timer."""
        if any(os.environ.get(key) != value for key, value in expected.items()):
            raise ValueError("Activation lost fixture values")
        if os.environ.get("PYTHONPATH") != os.pathsep.join(new_paths):
            raise ValueError("Activation produced an incorrect PYTHONPATH")
        if sys.path != activated_path:
            raise ValueError("Activation produced incorrect import paths")

    def check_restored() -> None:
        """Ensure each cycle restores both the environment and the import paths."""
        if dict(os.environ) != before_environ or env.saved_environ is not None:
            raise ValueError("Revert did not restore the original environment")
        if sys.path != before_path:
            raise ValueError("Revert did not restore the original import paths")

    try:
        if scenario != "cold_init":
            env.init("app")
            check_active()
            env.revert()
            check_restored()
        count = 1 if scenario == "cold_init" else iterations
        gc.collect()  # Exclude garbage left by fixture setup and warmup.
        elapsed = 0.0
        for _ in range(count):
            start = time.perf_counter()
            env.init("app")
            init_elapsed = time.perf_counter() - start
            check_active()
            start = time.perf_counter()
            env.revert()
            revert_elapsed = time.perf_counter() - start
            check_restored()
            elapsed += revert_elapsed if scenario == "revert" else init_elapsed
        return {"valid": True, "seconds_per_load": elapsed / count, "loads": count}
    except (ValueError, KeyError, RecursionError) as error:
        return {"valid": False, "error": str(error)}


def example_worker(repo: Path, root: Path, scenario: str, iterations: int) -> Dict[str, Any]:
    """Measure real examples with isolated roots and explicit expected results.

    Both revisions use the candidate's example files, changing only the ROOT
    values to avoid host mounts. Project discovery adds a tiny site-specific
    stack, as a deployment would. Resolution includes discovery; init includes
    resolution and process updates. Revert excludes its prerequisite activation.
    """
    import yaml

    from envstack import config, env

    _, example, operation = scenario.split("_", 2)
    fixture = root / "env"
    fixture.mkdir()
    pipe = (root / "pipe").as_posix()
    folders = ["tools"] if example == "tools" else ["default"]
    if example == "project":
        folders.append("project")
    for folder in folders:
        for source in (ROOT / "examples" / folder).glob("*.env"):
            data = yaml.safe_load(source.read_text())
            for section in data.values():
                if isinstance(section, dict) and "ROOT" in section:
                    section["ROOT"] = pipe
            (fixture / source.name).write_text(yaml.safe_dump(data))

    # Avoid inheriting user overrides and paths into the measured workload.
    retained = {
        key: value
        for key, value in os.environ.items()
        if key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME")
    }
    os.environ.clear()
    os.environ.update(retained)
    inherited_python = (root / "inherited_python").as_posix()
    inherited_bin = (root / "inherited_bin").as_posix()
    os.environ.update(ENVPATH=str(fixture), PYTHONPATH=inherited_python, PATH=inherited_bin)
    sys.path.insert(0, inherited_python)
    names = ["default"] if example in ("default", "tools") else [example]
    environment = "dev" if example == "dev" else "prod"
    source_count = 2 if example in ("dev", "tools") else 1
    if example == "project":
        environment = "demo"
        names.append("demo")
        project_env = Path(pipe) / "demo" / "env"
        project_env.mkdir(parents=True)
        (project_env / "demo.env").write_text(json.dumps({"all": {"PROJECT": "demo"}}))
        source_count = 3

    deploy = pipe + "/" + environment
    python_paths = [deploy + "/lib/python"]
    bin_paths = [deploy + "/bin"]
    if example in ("dev", "project"):
        python_paths.append(pipe + "/prod/lib/python")
        bin_paths.append(pipe + "/prod/bin")
    if example == "tools":
        machine = platform.machine().lower()
        arch = {"amd64": "x86_64", "aarch64": "arm64"}.get(machine, machine)
        runtime = "{}/tools/{}/{}/python{}.{}".format(
            deploy, config.PLATFORM, arch, *sys.version_info[:2]
        )
        python_paths.extend([deploy + "/tools/lib/python", runtime + "/lib/python"])
        bin_paths.extend([deploy + "/tools/bin", runtime + "/bin"])
    python_paths.append(inherited_python)
    bin_paths.append(inherited_bin)
    expected = {
        "ENV": environment,
        "DEPLOY_ROOT": deploy,
        "PYTHONPATH": os.pathsep.join(python_paths),
        "PATH": os.pathsep.join(bin_paths),
        "LOG_LEVEL": "DEBUG" if example == "dev" else "INFO",
    }
    if example == "project":
        expected["PROJECT"] = "demo"
    before_env, before_path = dict(os.environ), sys.path[:]

    def check(values: Dict[str, Any]) -> None:
        """Validate expected resolved values independently of the implementation."""
        for key, value in expected.items():
            if values.get(key) != value:
                raise ValueError("{}: expected {!r}, got {!r}".format(key, value, values.get(key)))

    def cycle() -> float:
        """Measure one requested operation, excluding validation and restoration setup."""
        if operation == "cli":
            command = (
                "import sys; sys.path.insert(0, {!r}); "
                "from envstack.cli import main; sys.exit(main())"
            ).format(str(repo / "lib"))
            start = time.perf_counter()
            completed = subprocess.run(
                [sys.executable, "-c", command] + names + ["-r"] + list(expected),
                capture_output=True,
                text=True,
                timeout=30,
            )
            elapsed = time.perf_counter() - start
            if completed.returncode:
                raise ValueError("CLI failed: " + completed.stderr)
            check(dict(line.split("=", 1) for line in completed.stdout.splitlines() if "=" in line))
            return elapsed
        if operation.endswith("resolve"):
            start = time.perf_counter()
            loaded = env.load_environ(names)
            resolved = env.resolve_environ(loaded)
            elapsed = time.perf_counter() - start
            check(resolved)
            if len(loaded.sources) != source_count:
                raise ValueError("Unexpected example source count")
            return elapsed
        start = time.perf_counter()
        env.init(*names)
        elapsed = time.perf_counter() - start
        check(os.environ)
        expected_path = python_paths + [p for p in before_path if p not in python_paths]
        if sys.path != expected_path:
            raise ValueError("Incorrect example activation import paths")
        start = time.perf_counter()
        env.revert()
        revert_elapsed = time.perf_counter() - start
        if (
            dict(os.environ) != before_env
            or sys.path != before_path
            or env.saved_environ is not None
        ):
            raise ValueError("Example restoration changed original state")
        return revert_elapsed if operation == "revert" else elapsed

    try:
        if not operation.startswith("cold") and operation != "cli":
            cycle()
        count = 1 if operation.startswith("cold") or operation == "cli" else iterations
        gc.collect()  # Keep collection during measured operations enabled.
        elapsed = sum(cycle() for _ in range(count))
        return {"valid": True, "seconds_per_load": elapsed / count, "loads": count}
    except (ValueError, KeyError, RecursionError) as error:
        return {"valid": False, "error": str(error)}


def worker(repo: Path, scenario: str, iterations: int) -> Dict[str, Any]:
    """Measure one scenario against an explicitly selected library in a fresh process."""
    sys.path.insert(0, str(repo / "lib"))
    from envstack import config, env, util

    config.ALLOW_COMMANDS = False
    util.CACHE_TIMEOUT = -1 if scenario == "uncached_shared" else 3600
    with tempfile.TemporaryDirectory(prefix="envstack-benchmark-fixture-") as directory:
        root = Path(directory)
        os.chdir(str(root))
        os.environ["ENVPATH"] = str(root)
        if scenario in EXAMPLE_SCENARIOS:
            return example_worker(repo, root, scenario, iterations)

        def write(name: str, values: Dict[str, str], includes: List[str]) -> None:
            """Write platform-independent YAML using JSON's YAML-compatible syntax."""
            (root / (name + ".env")).write_text(json.dumps({"all": values, "include": includes}))

        expected = {"BENCH_BASE": "present"}
        write("base", expected, [])
        leaves = []
        for index in range(20):
            name = "layer_{}".format(index)
            key = "BENCH_{}".format(index)
            includes = [leaves[-1]] if "deep" in scenario and leaves else ["base"]
            write(name, {key: "present"}, includes)
            expected[key] = "present"
            leaves.append(name)
        write("app", {"BENCH_APP": "present"}, [leaves[-1]] if "deep" in scenario else leaves)
        expected["BENCH_APP"] = "present"
        names = ["app"]
        source_count = 22
        if scenario in ("cold_init", "warm_init", "revert"):
            return activation_worker(root, scenario, iterations, expected)
        if scenario == "collision":
            shared = root / "shared"
            shared.mkdir()
            (shared / "base.env").write_text(json.dumps({"all": {"BENCH_SHARED": "present"}}))
            write("app", {"BENCH_APP": "present"}, ["base"])
            os.environ["ENVPATH"] = str(shared)
            names = ["base.env", "app"]
            expected = {key: "present" for key in ("BENCH_BASE", "BENCH_SHARED", "BENCH_APP")}
            source_count = 3

        if scenario == "envpath":
            dev = root / "dev"
            dev.mkdir()
            write("default", {"FOO": "bar", "PROD_ONLY": "present"}, [])
            write("switch", {"ENVPATH": str(dev) + ":${ENVPATH}"}, ["default"])
            (dev / "default.env").write_text(json.dumps({"all": {"FOO": "baz"}}))
            (dev / "app.env").write_text(json.dumps({"include": ["default"], "all": {}}))
            # Remove the generic fixture's app so only dev supplies this stack.
            (root / "app.env").unlink()
            names = ["switch", "app"]
            expected = {"FOO": "baz", "PROD_ONLY": "present"}
            source_count = 4

        def check(loaded: Dict[str, Any]) -> None:
            """Reject incomplete discovery before accepting any timing sample."""
            missing = [key for key, value in expected.items() if loaded.get(key) != value]
            if missing:
                raise ValueError("Missing or incorrect values: " + ", ".join(missing))
            if len(loaded.sources) != source_count:
                raise ValueError("Unexpected source count: {}".format(len(loaded.sources)))

        try:
            if scenario.startswith("warm"):
                check(env.load_environ(names))
            count = iterations if scenario.startswith(("warm", "uncached")) else 1
            gc.collect()  # Start both revisions with fixture garbage collected.
            elapsed = 0.0
            for _ in range(count):
                start = time.perf_counter()
                loaded = env.load_environ(names)
                elapsed += time.perf_counter() - start
                check(loaded)
            return {"valid": True, "seconds_per_load": elapsed / count, "loads": count}
        except (ValueError, KeyError, RecursionError) as error:
            return {"valid": False, "error": str(error)}


def run_worker(repo: Path, scenario: str, iterations: int) -> Dict[str, Any]:
    """Use the same Python and benchmark script for both revisions."""
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve()),
            "--worker",
            str(repo),
            "--scenario",
            scenario,
            "--iterations",
            str(iterations),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return json.loads(result.stdout)


def positive(value: str) -> int:
    """Accept only positive sample and iteration counts."""
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def nonnegative(value: str) -> float:
    """Accept finite, nonnegative regression thresholds."""
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("must be finite and nonnegative")
    return number


def probability(value: str) -> float:
    """Accept a finite significance level strictly between zero and one."""
    number = nonnegative(value)
    if not 0 < number < 1:
        raise argparse.ArgumentTypeError("must be between zero and one")
    return number


def regression_evidence(result: Dict[str, Any], percent: float, seconds: float) -> Dict[str, Any]:
    """Test whether paired slowdowns consistently exceed both practical limits.

    Use an exact one-sided sign test on candidate-minus-baseline differences
    after subtracting the larger practical limit for each pair. Ties are omitted.
    Worker averages are the observations; iterations are not independent samples.
    """
    baseline = result["baseline"]["runs"]
    candidate = result["candidate"]["runs"]
    if len(baseline) != len(candidate) or not baseline:
        raise ValueError("Regression evidence requires nonempty paired samples")
    positive = negative = 0
    for before, after in zip(baseline, candidate):
        old = before["seconds_per_load"]
        delta = after["seconds_per_load"] - old
        limit = max(seconds, old * percent / 100)
        positive += delta > limit
        negative += delta < limit
    count = positive + negative
    # P(Binomial(count, 0.5) >= positive), using integer coefficients.
    coefficient = 1
    tail = 0
    for index in range(count + 1):
        if index >= positive:
            tail += coefficient
        coefficient = coefficient * (count - index) // (index + 1)
    return {
        "pairs": len(baseline),
        "non_ties": count,
        "exceedances": positive,
        "p_value": tail / (2**count),
    }


def regression_failures(
    results: Dict[str, Any],
    threshold_pct: Optional[float],
    threshold_seconds: float,
    alpha: Optional[float] = None,
) -> List[str]:
    """Return valid scenarios exceeding both percentage and absolute thresholds.

    Correctness failures are handled separately and never qualify as valid
    performance comparisons. With no percentage threshold, timings are reports
    only. Equality to either threshold does not fail, matching pyseq's guard.
    When alpha is provided, also require paired evidence with a Bonferroni
    correction across all requested scenarios.
    """
    if threshold_pct is None:
        return []
    failures = []
    for name, result in results.items():
        if not all(result[label]["valid"] for label in ("baseline", "candidate")):
            continue
        delta = result["candidate"]["median_seconds"] - result["baseline"]["median_seconds"]
        if result["delta_percent"] > threshold_pct and delta > threshold_seconds:
            if alpha is None or regression_evidence(result, threshold_pct, threshold_seconds)[
                "p_value"
            ] <= alpha / len(results):
                failures.append(name)
    return failures


def main() -> int:
    """Compare alternating baseline/candidate samples and emit Markdown and optional JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", default="master", help="Git ref to compare (default: master)")
    parser.add_argument("--samples", type=positive, default=5)
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=SCENARIOS)
    parser.add_argument("--iterations", type=positive, default=100)
    parser.add_argument("--json", type=Path, help="optional machine-readable report path")
    parser.add_argument(
        "--fail-on-regression-pct",
        type=nonnegative,
        help="fail if a scenario exceeds this percentage AND the absolute threshold",
    )
    parser.add_argument(
        "--fail-on-regression-s",
        type=nonnegative,
        default=0.0,
        help="minimum absolute slowdown in seconds (requires --fail-on-regression-pct)",
    )
    parser.add_argument(
        "--regression-alpha",
        type=probability,
        help="require paired sign-test evidence with this family-wise significance level",
    )
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--scenario", choices=SCENARIOS, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fail_on_regression_s and args.fail_on_regression_pct is None:
        parser.error("--fail-on-regression-s requires --fail-on-regression-pct")
    if args.regression_alpha is not None:
        if args.fail_on_regression_pct is None:
            parser.error("--regression-alpha requires --fail-on-regression-pct")
        if 2 ** (-args.samples) > args.regression_alpha / len(args.scenarios):
            parser.error(
                "too few samples to detect a regression at the requested significance level"
            )
    if args.worker:
        if not args.scenario:
            parser.error("--worker requires --scenario")
        print(json.dumps(worker(args.worker.resolve(), args.scenario, args.iterations)))
        return 0

    baseline_sha = git("rev-parse", "--verify", args.baseline + "^{commit}")
    report = {
        "baseline": baseline_sha,
        "candidate": git("rev-parse", "HEAD"),
        "candidate_dirty": bool(git("status", "--porcelain")),
        "python": sys.version,
        "platform": platform.platform(),
        "samples": args.samples,
        "iterations": args.iterations,
        "scenarios": list(args.scenarios),
        "results": {},
    }
    with tempfile.TemporaryDirectory(prefix="envstack-benchmark-baseline-") as directory:
        baseline = Path(directory) / "baseline"
        candidate = Path(directory) / "candidate"
        baseline.mkdir()
        export_baseline(baseline_sha, baseline)
        # Keep import/filesystem costs comparable, including for CLI startup.
        # Copy working-tree code but not bytecode from earlier local runs.
        shutil.copytree(
            str(ROOT / "lib"),
            str(candidate / "lib"),
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
        )
        for scenario in args.scenarios:
            samples = {"baseline": [], "candidate": []}
            for index in range(args.samples):
                order = ("baseline", "candidate") if index % 2 == 0 else ("candidate", "baseline")
                for label in order:
                    repo = baseline if label == "baseline" else candidate
                    samples[label].append(run_worker(repo, scenario, args.iterations))
            result = {}
            for label, runs in samples.items():
                errors = sorted({run["error"] for run in runs if not run["valid"]})
                result[label] = {"valid": not errors, "errors": errors, "runs": runs}
                if not errors:
                    result[label]["median_seconds"] = statistics.median(
                        run["seconds_per_load"] for run in runs
                    )
            if all(result[label]["valid"] for label in samples):
                old = result["baseline"]["median_seconds"]
                new = result["candidate"]["median_seconds"]
                result["delta_percent"] = (new / old - 1) * 100
                if args.regression_alpha is not None:
                    result["regression_evidence"] = regression_evidence(
                        result, args.fail_on_regression_pct, args.fail_on_regression_s
                    )
            report["results"][scenario] = result

    failures = regression_failures(
        report["results"],
        args.fail_on_regression_pct,
        args.fail_on_regression_s,
        args.regression_alpha,
    )
    threshold_crossings = regression_failures(
        report["results"], args.fail_on_regression_pct, args.fail_on_regression_s
    )
    unconfirmed = [name for name in threshold_crossings if name not in failures]
    report["regression_guard"] = {
        "threshold_percent": args.fail_on_regression_pct,
        "threshold_seconds": args.fail_on_regression_s,
        "failed_scenarios": failures,
        "unconfirmed_scenarios": unconfirmed,
        "family_alpha": args.regression_alpha,
        "per_scenario_alpha": (
            args.regression_alpha / len(report["results"])
            if args.regression_alpha is not None
            else None
        ),
    }
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    print(
        "Baseline: `{}`; candidate: `{}`{}\n".format(
            baseline_sha[:12],
            report["candidate"][:12],
            " (working tree changes included)" if report["candidate_dirty"] else "",
        )
    )
    print(
        "Median milliseconds per operation; startup included only for CLI scenarios; checks excluded.\n"
    )
    print("| Scenario | Baseline | Candidate | Change |")
    print("| --- | ---: | ---: | ---: |")
    for scenario, result in report["results"].items():
        cells = [
            (
                "{:.3f}".format(result[label]["median_seconds"] * 1000)
                if result[label]["valid"]
                else "INVALID"
            )
            for label in ("baseline", "candidate")
        ]
        delta = "{:+.1f}%".format(result["delta_percent"]) if "delta_percent" in result else "n/a"
        print("| {} | {} | {} | {} |".format(scenario, *cells, delta))
    for scenario, result in report["results"].items():
        for label in ("baseline", "candidate"):
            for error in result[label]["errors"]:
                print("\n{} / {}: {}".format(scenario, label, error))
    if args.fail_on_regression_pct is None:
        print("\nTiming changes are informational; correctness failures exit nonzero.")
    else:
        print(
            "\nRegression guard: fail above +{:g}% AND +{:g} ms per operation.".format(
                args.fail_on_regression_pct, args.fail_on_regression_s * 1000
            )
        )
        if args.regression_alpha is not None:
            print(
                "Paired evidence: one-sided sign test, family alpha {:g}, "
                "Bonferroni across {} scenarios.".format(
                    args.regression_alpha, len(report["results"])
                )
            )
            print("| Scenario | Pairs above limits | Non-tied pairs | p-value |")
            print("| --- | ---: | ---: | ---: |")
            for name, row in report["results"].items():
                if "regression_evidence" in row:
                    evidence = row["regression_evidence"]
                    print(
                        "| {} | {} | {} | {:.6g} |".format(
                            name, evidence["exceedances"], evidence["non_ties"], evidence["p_value"]
                        )
                    )
            print(
                "Threshold crossings without sufficient evidence: "
                + (", ".join(unconfirmed) if unconfirmed else "none")
            )
        print("Failed scenarios: " + (", ".join(failures) if failures else "none"))
    return int(
        bool(failures)
        or any(
            not row[label]["valid"]
            for row in report["results"].values()
            for label in ("baseline", "candidate")
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
