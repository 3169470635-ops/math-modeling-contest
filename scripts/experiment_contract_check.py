#!/usr/bin/env python3
"""Validate a declared algorithm-by-instance-by-seed experiment grid."""
from __future__ import annotations

import argparse
import csv
import itertools
import json
import math
import statistics
import sys
from collections import defaultdict
from pathlib import Path


ALLOWED_STATUSES = {
    "optimal",
    "feasible",
    "feasible_time_limit",
    "infeasible",
    "unbounded",
    "timeout_no_incumbent",
    "error",
    "unknown",
}
DEFAULT_SUCCESS = {"optimal", "feasible", "feasible_time_limit"}
REQUIRED_COLUMNS = {
    "algorithm",
    "instance",
    "seed",
    "status",
    "objective",
    "runtime_seconds",
    "budget_seconds",
}


class ExperimentContractError(ValueError):
    pass


def finite_number(value, label, *, minimum=None, allow_blank=False):
    if isinstance(value, bool):
        raise ExperimentContractError(f"{label} must be numeric")
    if value is None or str(value).strip() == "":
        if allow_blank:
            return None
        raise ExperimentContractError(f"{label} is blank")
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ExperimentContractError(f"{label} is not numeric: {value!r}") from exc
    if not math.isfinite(result):
        raise ExperimentContractError(f"{label} is not finite: {value!r}")
    if minimum is not None and result < minimum:
        raise ExperimentContractError(f"{label} must be >= {minimum}: {result}")
    return result


def declared_values(value, label, *, stringify=True):
    if not isinstance(value, list) or not value:
        raise ExperimentContractError(f"{label} must be a non-empty list")
    values = []
    for item in value:
        if isinstance(item, bool) or item is None:
            raise ExperimentContractError(f"{label} contains an invalid value: {item!r}")
        normalized = str(item).strip() if stringify else item
        if stringify and not normalized:
            raise ExperimentContractError(f"{label} contains a blank value")
        values.append(normalized)
    if len(set(values)) != len(values):
        raise ExperimentContractError(f"{label} contains duplicate values")
    return values


def load_runs(path):
    if not path.is_file() or path.suffix.lower() not in {".csv", ".tsv"}:
        raise ExperimentContractError("runs_path must name an existing UTF-8 CSV or TSV file")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
        headers = reader.fieldnames or []
        if not headers or any(not (header or "").strip() for header in headers):
            raise ExperimentContractError("run table has a missing header")
        if len(set(headers)) != len(headers):
            raise ExperimentContractError("run table has duplicate headers")
        missing = sorted(REQUIRED_COLUMNS - set(headers))
        if missing:
            raise ExperimentContractError(f"run table is missing columns: {missing}")
        return headers, list(reader)


def issue(issues, code, message, examples=None):
    record = {"code": code, "message": message}
    if examples:
        record["examples"] = examples[:10]
    issues.append(record)


def paired_summary(records, algorithms, instances, seeds, success, baseline, direction, tolerance):
    """Describe paired improvements per instance without pooling different scales."""
    by_key = {r["key"]: r for r in records}
    rows = []
    for candidate in algorithms:
        if candidate == baseline:
            continue
        for instance in instances:
            deltas = []
            counts = dict(missing=0, baseline_only_success=0, candidate_only_success=0,
                          both_failed=0, unequal_budget=0)
            for seed in seeds:
                a = by_key.get((baseline, instance, seed))
                b = by_key.get((candidate, instance, seed))
                if a is None or b is None:
                    counts["missing"] += 1
                elif abs(a["budget"] - b["budget"]) > tolerance:
                    counts["unequal_budget"] += 1
                elif a["status"] in success and b["status"] in success:
                    delta = b["objective"] - a["objective"]
                    if not math.isfinite(delta):
                        raise ExperimentContractError("paired difference exceeds numeric range")
                    deltas.append(delta if direction == "max" else -delta)
                elif a["status"] in success:
                    counts["baseline_only_success"] += 1
                elif b["status"] in success:
                    counts["candidate_only_success"] += 1
                else:
                    counts["both_failed"] += 1
            median = statistics.median(deltas) if deltas else None
            if median is not None and not math.isfinite(median):
                raise ExperimentContractError("median improvement exceeds numeric range")
            rows.append({"candidate": candidate, "instance": instance, "expected": len(seeds),
                         **counts, "paired": len(deltas),
                         "wins": sum(d > 0 for d in deltas), "ties": deltas.count(0),
                         "losses": sum(d < 0 for d in deltas),
                         "median_improvement": median})
    return {"baseline": baseline, "direction": direction, "by_instance": rows,
            "scope": "Positive favors candidate. Conditional on joint success and matched budget."}


def evaluate(manifest, manifest_path=None):
    if not isinstance(manifest, dict):
        raise ExperimentContractError("experiment manifest must be a JSON object")
    if manifest.get("schema_version") != 1:
        raise ExperimentContractError("schema_version must be 1")

    algorithms = declared_values(manifest.get("algorithms"), "algorithms")
    instances = declared_values(manifest.get("instances"), "instances")
    seeds = declared_values(manifest.get("seeds"), "seeds")
    success = set(declared_values(manifest.get("successful_statuses", sorted(DEFAULT_SUCCESS)), "successful_statuses"))
    unknown_success = sorted(success - DEFAULT_SUCCESS)
    if unknown_success:
        raise ExperimentContractError(f"successful_statuses contains unsupported values: {unknown_success}")

    compare = "baseline" in manifest or "objective_direction" in manifest
    baseline = manifest.get("baseline")
    direction = manifest.get("objective_direction")
    if compare and (baseline not in algorithms or len(algorithms) < 2 or direction not in ("min", "max")):
        raise ExperimentContractError("Declare baseline from at least two algorithms and objective_direction min or max")

    for option in ("require_complete_grid", "require_common_budget", "require_successful_runs"):
        if option in manifest and not isinstance(manifest[option], bool):
            raise ExperimentContractError(f"{option} must be true or false")
    require_grid = manifest.get("require_complete_grid", True)
    require_budget = manifest.get("require_common_budget", True)
    require_success = manifest.get("require_successful_runs", True)
    tolerance = finite_number(manifest.get("budget_tolerance", 1e-9), "budget_tolerance", minimum=0)

    runs_value = manifest.get("runs_path")
    if not isinstance(runs_value, str) or not runs_value.strip():
        raise ExperimentContractError("runs_path must be a non-empty string")
    base = Path(manifest_path).resolve().parent if manifest_path else Path.cwd()
    runs_path = Path(runs_value)
    if not runs_path.is_absolute():
        runs_path = base / runs_path
    runs_path = runs_path.resolve()
    headers, rows = load_runs(runs_path)

    issues = []
    if not rows:
        issue(issues, "EMPTY_RUN_TABLE", "run table has no data rows")

    allowed_algorithms = set(algorithms)
    allowed_instances = set(instances)
    allowed_seeds = set(seeds)
    observed = set()
    records = []
    duplicate_examples = []
    invalid_rows = []

    for line_number, row in enumerate(rows, 2):
        if None in row:
            invalid_rows.append({"line": line_number, "reason": "row has more fields than headers"})
            continue
        algorithm = (row.get("algorithm") or "").strip()
        instance = (row.get("instance") or "").strip()
        seed = (row.get("seed") or "").strip()
        status = (row.get("status") or "").strip()
        key = (algorithm, instance, seed)

        if not algorithm or not instance or not seed:
            invalid_rows.append({"line": line_number, "reason": "blank algorithm, instance, or seed"})
            continue
        if algorithm not in allowed_algorithms or instance not in allowed_instances or seed not in allowed_seeds:
            invalid_rows.append({"line": line_number, "key": key, "reason": "value outside declared grid"})
        if key in observed:
            duplicate_examples.append({"line": line_number, "key": key})
        observed.add(key)

        row_errors = []
        if status not in ALLOWED_STATUSES:
            row_errors.append(f"unsupported status {status!r}")
        try:
            runtime = finite_number(row.get("runtime_seconds"), f"line {line_number} runtime_seconds", minimum=0)
        except ExperimentContractError as exc:
            runtime = None
            row_errors.append(str(exc))
        try:
            budget = finite_number(row.get("budget_seconds"), f"line {line_number} budget_seconds", minimum=0)
            if budget == 0:
                raise ExperimentContractError(f"line {line_number} budget_seconds must be positive")
        except ExperimentContractError as exc:
            budget = None
            row_errors.append(str(exc))
        try:
            objective = finite_number(
                row.get("objective"),
                f"line {line_number} objective",
                allow_blank=status not in success,
            )
        except ExperimentContractError as exc:
            objective = None
            row_errors.append(str(exc))
        if row_errors:
            invalid_rows.append({"line": line_number, "key": key, "reasons": row_errors})
        records.append(
            {
                "line": line_number,
                "key": key,
                "algorithm": algorithm,
                "instance": instance,
                "seed": seed,
                "status": status,
                "runtime": runtime,
                "budget": budget,
                "objective": objective,
            }
        )

    if invalid_rows:
        issue(issues, "INVALID_RUN_ROWS", "one or more run rows are invalid", invalid_rows)
    if duplicate_examples:
        issue(issues, "DUPLICATE_RUN_KEY", "(algorithm, instance, seed) must be unique", duplicate_examples)

    expected = set(itertools.product(algorithms, instances, seeds))
    missing = sorted(expected - observed)
    extra = sorted(observed - expected)
    if require_grid and missing:
        issue(issues, "INCOMPLETE_GRID", f"experiment grid is missing {len(missing)} run(s)", [list(key) for key in missing])
    if extra:
        issue(issues, "UNDECLARED_GRID_ROWS", f"run table contains {len(extra)} undeclared key(s)", [list(key) for key in extra])

    if require_success:
        unsuccessful = [
            {"line": record["line"], "key": record["key"], "status": record["status"]}
            for record in records
            if record["key"] in expected and record["status"] not in success
        ]
        if unsuccessful:
            issue(issues, "UNSUCCESSFUL_RUNS", "declared comparison includes runs without a successful status", unsuccessful)

    if require_budget:
        budgets = defaultdict(list)
        for record in records:
            if record["key"] in expected and record["budget"] is not None:
                budgets[(record["instance"], record["seed"])].append(
                    (record["algorithm"], record["budget"], record["line"])
                )
        mismatches = []
        for key, values in sorted(budgets.items()):
            if len(values) > 1 and max(value[1] for value in values) - min(value[1] for value in values) > tolerance:
                mismatches.append({"instance_seed": key, "budgets": values})
        if mismatches:
            issue(issues, "UNEQUAL_BUDGET", "algorithms do not share a common budget for the same instance and seed", mismatches)

    summaries = []
    for algorithm in algorithms:
        subset = [record for record in records if record["algorithm"] == algorithm]
        successful = [record for record in subset if record["status"] in success and record["objective"] is not None]
        summaries.append(
            {
                "algorithm": algorithm,
                "runs": len(subset),
                "successful_runs": len(successful),
                "success_rate": (len(successful) / len(subset)) if subset else None,
                "instances_observed": len({record["instance"] for record in subset}),
                "seeds_observed": len({record["seed"] for record in subset}),
            }
        )

    paired = None
    if compare and not issues:
        paired = paired_summary(records, algorithms, instances, seeds, success, baseline, direction, tolerance)
        covered = {row["candidate"] for row in paired["by_instance"] if row["paired"]}
        unpaired = sorted(set(algorithms) - {baseline} - covered)
        if unpaired:
            issue(issues, "NO_COMPARABLE_PAIRS", "Candidate has no jointly successful equal-budget pair", unpaired)
    return {
        "paired_comparison": paired,
        "status": "passed" if not issues else "failed",
        "runs": {"path": str(runs_path), "rows": len(rows), "columns": headers},
        "declared_grid": {
            "algorithms": algorithms,
            "instances": instances,
            "seeds": seeds,
            "expected_runs": len(expected),
        },
        "checks": {
            "require_complete_grid": require_grid,
            "require_common_budget": require_budget,
            "require_successful_runs": require_success,
            "budget_tolerance": tolerance,
        },
        "summaries": summaries,
        "issues": issues,
        "not_checked": [
            "correctness or equivalence of algorithm implementations",
            "independence or quality of random number streams",
            "hardware, thread, tuning, or non-time budget comparability",
            "feasibility of reported solutions",
            "appropriateness or power of downstream statistical tests",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    manifest_path = Path(args.manifest).resolve()
    protected = {manifest_path}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(manifest, dict) and isinstance(manifest.get("runs_path"), str):
            protected.add((manifest_path.parent / manifest["runs_path"]).resolve())
        report = evaluate(manifest, manifest_path)
        exit_code = 0 if report["status"] == "passed" else 1
    except (OSError, json.JSONDecodeError, ExperimentContractError) as exc:
        report = {"status": "invalid_contract", "issues": [{"code": "INVALID_CONTRACT", "message": str(exc)}]}
        exit_code = 2

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output).resolve()
        if output in protected or (output.exists() and any(p.exists() and p.samefile(output) for p in protected)):
            print(json.dumps({"status": "invalid_output", "message": "output must not overwrite an input"}, ensure_ascii=False, indent=2))
            return 2
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
