#!/usr/bin/env python3
"""Surface data-semantic review flags; never silently repair the source file."""
import argparse, csv, json, math, sys
from collections import Counter
from pathlib import Path

def blank(value): return value is None or str(value).strip() == ""
def numeric(value):
    try: return math.isfinite(float(value))
    except (TypeError, ValueError): return False

def read_tables(path):
    path = Path(path)
    if path.suffix.lower() in {".csv", ".tsv"}:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return {path.stem: list(csv.reader(handle, delimiter="\t" if path.suffix.lower() == ".tsv" else ","))}
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        try: from openpyxl import load_workbook
        except ImportError as exc: raise ValueError("openpyxl is required for XLSX/XLSM") from exc
        book = load_workbook(path, read_only=True, data_only=False)
        try: return {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)] for sheet in book.worksheets}
        finally: book.close()
    raise ValueError("supported formats: UTF-8 CSV/TSV, XLSX, XLSM")

def inspect(rows, schema):
    rows = [row for row in rows if any(not blank(value) for value in row)]
    issues, flags = [], []
    if not rows: return {"issues": ["sheet is empty"], "review_flags": [], "records": 0}
    headers = [str(value).strip() if not blank(value) else "" for value in rows[0]]
    if any(not h for h in headers): issues.append("blank header")
    if len(set(headers)) != len(headers): issues.append("duplicate header")
    required = schema.get("required_columns", [])
    missing = [h for h in required if h not in headers]
    if missing: issues.append("missing required columns: " + ", ".join(missing))
    data = [row + [None] * max(0, len(headers) - len(row)) for row in rows[1:]]
    duplicate_rows = len(data) - len({tuple(map(str, row[:len(headers)])) for row in data})
    if duplicate_rows: flags.append({"kind": "duplicate_rows", "count": duplicate_rows})
    columns = {}
    for index, header in enumerate(headers):
        values = [row[index] for row in data if not blank(row[index])]
        num_count = sum(numeric(value) for value in values)
        if values and 0 < num_count < len(values): flags.append({"kind": "mixed_representation", "column": header, "numeric": num_count, "non_numeric": len(values)-num_count})
        if values and len({str(v) for v in values}) == len(values): flags.append({"kind": "candidate_identifier", "column": header})
        if num_count and header not in schema.get("unit_columns", {}) and not any(token in header.lower() for token in ("%", "率", "面积", "重量", "价格", "时间", "数量", "金额")):
            flags.append({"kind": "unit_or_measurement_definition_needed", "column": header})
        columns[header] = {"nonblank": len(values), "numeric": num_count, "missing": len(data)-len(values)}
    for identifier in schema.get("identifier_columns", []):
        if identifier in headers:
            index = headers.index(identifier); values = [str(row[index]) for row in data]
            if len(values) != len(set(values)): flags.append({"kind": "identifier_not_unique", "column": identifier})
    return {"issues": issues, "review_flags": flags, "records": len(data), "columns": columns}

def main():
    parser = argparse.ArgumentParser(description=__doc__); parser.add_argument("input"); parser.add_argument("--schema"); parser.add_argument("--output")
    args = parser.parse_args(); schema = {}
    try:
        if args.schema: schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
        reports = {name: inspect(rows, schema) for name, rows in read_tables(args.input).items()}
        issues = [f"{name}: {issue}" for name, report in reports.items() for issue in report["issues"]]
        report = {"status": "failed" if issues else "needs_semantic_review", "sheets": reports, "issues": issues, "not_checked": ["correct domain meanings", "the intended treatment of zero or missing values", "formula recalculation"]}
    except (OSError, ValueError, json.JSONDecodeError) as exc: report = {"status": "failed", "issues": [str(exc)]}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output: Path(args.output).write_text(text + "\n", encoding="utf-8")
    print(text); return 1 if report["status"] == "failed" else 0

if __name__ == "__main__": sys.exit(main())
