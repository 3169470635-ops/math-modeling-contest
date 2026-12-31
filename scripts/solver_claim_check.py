#!/usr/bin/env python3
"""Check whether an optimization claim is consistent with a recorded solver run."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path


TERMINATIONS = {
    "optimal",
    "feasible_time_limit",
    "timeout_no_incumbent",
    "infeasible",
    "unbounded",
    "error",
    "unknown",
}
CLAIMS = {"optimal", "feasible", "infeasible", "unbounded", "unverified"}
DIRECTIONS = {"minimize", "maximize"}


def finite(value, name):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number or null")
    try:
        value = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number or null") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return value


def assess(record):
    if not isinstance(record, dict):
        return {
            "status": "failed",
            "errors": ["solver record must be a JSON object"],
            "warnings": [],
            "not_checked": ["raw solver log authenticity", "model formulation", "independent solver replay"],
        }

    errors, warnings = [], []
    termination = record.get("termination")
    claim = record.get("claimed_status")
    solver = record.get("solver")
    direction = record.get("direction")

    if termination not in TERMINATIONS:
        errors.append("termination must be one of " + ", ".join(sorted(TERMINATIONS)))
    if claim not in CLAIMS:
        errors.append("claimed_status must be one of " + ", ".join(sorted(CLAIMS)))
    if not isinstance(solver, str) or not solver.strip():
        errors.append("solver is required")
    if direction is not None and direction not in DIRECTIONS:
        errors.append("direction must be minimize, maximize, or null")

    values = {}
    for field in ("objective", "best_bound", "mip_gap", "runtime_seconds", "optimality_tolerance"):
        try:
            values[field] = finite(record.get(field), field)
        except ValueError as exc:
            errors.append(str(exc))
            values[field] = None
    objective = values["objective"]
    bound = values["best_bound"]
    gap = values["mip_gap"]
    runtime = values["runtime_seconds"]
    tolerance = values["optimality_tolerance"]
    if tolerance is None:
        tolerance = 1e-6
    if tolerance < 0:
        errors.append("optimality_tolerance must be nonnegative")
    if runtime is not None and runtime < 0:
        errors.append("runtime_seconds must be nonnegative")
    if gap is not None and gap < 0:
        errors.append("mip_gap must be nonnegative")

    incumbent = record.get("incumbent_available")
    if incumbent is not None and not isinstance(incumbent, bool):
        errors.append("incumbent_available must be true, false, or null")
    if incumbent is False and objective is not None:
        errors.append("objective is present while incumbent_available=false")
    if incumbent is True and objective is None:
        errors.append("incumbent_available=true requires an objective")

    if termination in TERMINATIONS and claim in CLAIMS:
        if claim == "optimal" and termination != "optimal":
            errors.append("only termination=optimal can support claimed_status=optimal")
        if claim == "feasible" and termination not in {"optimal", "feasible_time_limit"}:
            errors.append("claimed feasible status has no recorded feasible termination")
        if claim == "infeasible" and termination != "infeasible":
            errors.append("claimed infeasible status disagrees with termination")
        if claim == "unbounded" and termination != "unbounded":
            errors.append("claimed unbounded status disagrees with termination")

        if termination in {"optimal", "feasible_time_limit"} and objective is None:
            errors.append(f"termination={termination} requires a recorded objective/incumbent")
        if termination == "timeout_no_incumbent" and objective is not None:
            errors.append("timeout_no_incumbent must not contain an objective")
        if termination == "feasible_time_limit":
            warnings.append("time-limited incumbent is not a proof of optimality")
            if bound is None:
                warnings.append("best bound was not recorded")
            if gap is None:
                warnings.append("MIP gap was not recorded")
        if termination in {"error", "unknown", "timeout_no_incumbent"}:
            warnings.append("termination does not validate a feasible solution")

        if termination == "optimal" and gap is not None and gap > tolerance:
            errors.append("termination=optimal is inconsistent with mip_gap above optimality_tolerance")
        if termination in {"infeasible", "unbounded", "error", "unknown", "timeout_no_incumbent"} and incumbent is True:
            errors.append(f"termination={termination} is inconsistent with incumbent_available=true")

    if direction and objective is not None and bound is not None:
        if direction == "minimize" and bound > objective + tolerance:
            errors.append("for minimization, best_bound must not exceed the incumbent objective")
        if direction == "maximize" and bound < objective - tolerance:
            errors.append("for maximization, best_bound must not be below the incumbent objective")

    if claim in {"optimal", "feasible"} and incumbent is False:
        errors.append(f"claimed_status={claim} is inconsistent with incumbent_available=false")
    if claim == "unverified" and termination in {"optimal", "feasible_time_limit", "infeasible", "unbounded"}:
        warnings.append("the recorded termination is stronger than the deliberately unverified paper claim")

    return {
        "status": "failed" if errors else ("conditionally_verified" if warnings else "verified"),
        "errors": errors,
        "warnings": warnings,
        "normalized": {
            "solver": solver.strip() if isinstance(solver, str) else solver,
            "direction": direction,
            "termination": termination,
            "claimed_status": claim,
            "objective": objective,
            "best_bound": bound,
            "mip_gap": gap,
            "runtime_seconds": runtime,
            "incumbent_available": incumbent,
            "optimality_tolerance": tolerance,
        },
        "not_checked": [
            "raw solver log authenticity or wrapper-status mapping",
            "mathematical formulation and data semantics",
            "feasibility of the exported solution",
            "independent solver replay or global optimality outside the recorded model",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    record_path = Path(args.record).resolve()
    try:
        report = assess(json.loads(record_path.read_text(encoding="utf-8")))
        exit_code = 0 if report["status"] in {"verified", "conditionally_verified"} else 1
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        report = {"status": "invalid_record", "errors": [str(exc)]}
        exit_code = 2
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output).resolve()
        if output == record_path:
            print(json.dumps({"status": "invalid_output", "message": "output must not overwrite the input"}, ensure_ascii=False, indent=2))
            return 2
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
