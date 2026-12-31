#!/usr/bin/env python3
"""Check declared, tabular decision invariants without evaluating arbitrary formulas."""
import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path


class ContractError(ValueError):
    pass


def number(value, label):
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ContractError(f"{label} is not numeric: {value!r}") from exc
    if not math.isfinite(result):
        raise ContractError(f"{label} is not finite: {value!r}")
    return result


def compare(actual, op, expected, tol):
    return {
        "<=": actual <= expected + tol, "<": actual < expected - tol,
        ">=": actual >= expected - tol, ">": actual > expected + tol,
        "==": abs(actual - expected) <= tol,
    }.get(op, False)


def load_table(path):
    path = Path(path)
    if not path.is_file() or path.suffix.lower() not in {".csv", ".tsv"}:
        raise ContractError("data.path must name an existing UTF-8 CSV or TSV file")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter="\t" if path.suffix.lower() == ".tsv" else ",")
        if not reader.fieldnames or any(not (name or "").strip() for name in reader.fieldnames):
            raise ContractError("data file has a missing header")
        if len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ContractError("data file has duplicate headers")
        return reader.fieldnames, list(reader)


def require_columns(headers, columns):
    missing = [column for column in columns if column not in headers]
    if missing:
        raise ContractError(f"unknown column(s): {missing}")


def run_check(check, headers, rows, tolerance):
    kind = check.get("type")
    check_id = check.get("id", kind or "unnamed")
    failures, examples = 0, []
    if kind == "nonempty":
        failures = 0 if rows else 1
        examples = [] if rows else ["table has no data rows"]
    elif kind == "unique":
        columns = check.get("columns", [])
        require_columns(headers, columns)
        seen = set()
        for index, row in enumerate(rows, 2):
            key = tuple((row.get(column) or "").strip() for column in columns)
            if key in seen:
                failures += 1; examples.append({"row": index, "key": key})
            seen.add(key)
    elif kind in {"column_bounds", "integer", "allowed_values"}:
        column = check.get("column")
        require_columns(headers, [column])
        allowed = {str(value) for value in check.get("values", [])}
        for index, row in enumerate(rows, 2):
            value = (row.get(column) or "").strip()
            try:
                if kind == "allowed_values": ok = value in allowed
                else:
                    numeric = number(value, f"row {index} {column}")
                    ok = (kind == "integer" and abs(numeric - round(numeric)) <= tolerance) or (kind == "column_bounds" and ("min" not in check or numeric >= number(check["min"], "min") - tolerance) and ("max" not in check or numeric <= number(check["max"], "max") + tolerance))
            except ContractError as exc:
                ok = False; value = str(exc)
            if not ok:
                failures += 1; examples.append({"row": index, "value": value})
    elif kind in {"sum", "group_sum"}:
        column = check.get("column"); require_columns(headers, [column])
        op, target = check.get("op"), number(check.get("value"), "value")
        groups = check.get("group_by", []) if kind == "group_sum" else []
        require_columns(headers, groups)
        totals = defaultdict(float)
        for index, row in enumerate(rows, 2):
            totals[tuple(row.get(c, "") for c in groups)] += number(row.get(column), f"row {index} {column}")
        for key, actual in totals.items():
            if not compare(actual, op, target, tolerance):
                failures += 1; examples.append({"group": key, "actual": actual, "op": op, "value": target})
    elif kind == "row_relation":
        left, right = check.get("left_column"), check.get("right_column")
        require_columns(headers, [left, right])
        for index, row in enumerate(rows, 2):
            actual, expected = number(row.get(left), f"row {index} {left}"), number(row.get(right), f"row {index} {right}")
            if not compare(actual, check.get("op"), expected, tolerance):
                failures += 1; examples.append({"row": index, "left": actual, "op": check.get("op"), "right": expected})
    else:
        raise ContractError(f"unsupported check type: {kind!r}")
    return {"id": check_id, "type": kind, "status": "passed" if not failures else "failed", "failures": failures, "examples": examples[:10]}


def evaluate(contract):
    if not isinstance(contract, dict) or not isinstance(contract.get("data"), dict):
        raise ContractError("contract requires a data object")
    headers, rows = load_table(contract["data"].get("path"))
    tolerance = number(contract.get("tolerance", 1e-8), "tolerance")
    reports = [run_check(check, headers, rows, tolerance) for check in contract.get("checks", [])]
    if not reports:
        raise ContractError("contract must declare at least one check")
    return {"status": "passed" if all(r["status"] == "passed" for r in reports) else "failed", "data": {"path": contract["data"]["path"], "rows": len(rows), "columns": headers}, "checks": reports, "not_checked": ["constraints not declared in this contract", "source-code/model equivalence", "domain semantics"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract")
    parser.add_argument("--output")
    args = parser.parse_args()
    try:
        report = evaluate(json.loads(Path(args.contract).read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, ContractError) as exc:
        report = {"status": "invalid_contract", "issues": [str(exc)]}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output: Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
