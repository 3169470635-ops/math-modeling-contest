#!/usr/bin/env python3
"""Inspect all sheets in a supplied XLSX, or a CSV/TSV, without modifying input."""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

ERRORS = {'#REF!', '#DIV/0!', '#VALUE!', '#NAME?', '#N/A', '#NUM!', '#NULL!', '#SPILL!'}


def summarize(rows, required_columns=()):
    rows = [list(row) for row in rows]
    nonempty = [row for row in rows if any(v is not None and str(v).strip() for v in row)]
    headers = [str(v).strip() if v is not None else '' for v in nonempty[0]] if nonempty else []
    issues = []
    if len(nonempty) < 2:
        issues.append('No nonempty data rows after the header')
    missing_columns = sorted(set(required_columns) - set(headers))
    if missing_columns:
        issues.append(f'Missing required columns: {missing_columns}')
    errors = []
    for i, row in enumerate(rows, 1):
        for j, value in enumerate(row, 1):
            if isinstance(value, str) and value.strip() in ERRORS:
                errors.append(f'row {i}, column {j}: {value}')
            elif isinstance(value, (int, float)) and not math.isfinite(value):
                errors.append(f'row {i}, column {j}: nonfinite number')
            elif isinstance(value, str) and value.strip().lower() in {'inf', '-inf', '+inf', 'infinity', 'nan'}:
                errors.append(f'row {i}, column {j}: nonfinite numeric token')
    issues.extend(errors)
    return {
        'headers': headers,
        'data_rows': max(0, len(nonempty) - 1),
        'columns': max((len(row) for row in rows), default=0),
        'empty_cells': sum(v is None or v == '' for row in rows for v in row),
        'issues': issues,
    }


def inspect_data(path, required_columns=()):
    path = Path(path)
    sheets, issues = {}, []
    try:
        if not path.is_file():
            raise ValueError(f'Input file not found: {path}')
        if path.suffix.lower() in {'.csv', '.tsv'}:
            with path.open(encoding='utf-8-sig', newline='') as handle:
                sheets[path.stem] = summarize(csv.reader(handle, delimiter='\t' if path.suffix.lower() == '.tsv' else ','), required_columns)
        elif path.suffix.lower() in {'.xlsx', '.xlsm'}:
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True, data_only=True)
            try:
                for sheet in book.worksheets:
                    sheets[sheet.title] = summarize(sheet.iter_rows(values_only=True), required_columns)
            finally:
                book.close()
        else:
            raise ValueError('Supported formats: XLSX, XLSM, UTF-8 CSV and TSV')
    except Exception as exc:
        issues.append(f'Cannot inspect data: {exc}')
    for name, report in sheets.items():
        issues.extend(f'{name}: {issue}' for issue in report['issues'])
    return {'status': 'fail' if issues else 'basic_checks_passed', 'sheets': sheets, 'issues': issues,
            'not_checked': ['domain constraints', 'formula recalculation', 'model feasibility']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input')
    parser.add_argument('--required-columns', nargs='*', default=[])
    args = parser.parse_args()
    report = inspect_data(args.input, args.required_columns)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report['issues'] else 0


if __name__ == '__main__':
    sys.exit(main())
