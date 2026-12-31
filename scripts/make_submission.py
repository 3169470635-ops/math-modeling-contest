#!/usr/bin/env python3
"""Build an explicit, hash-verified contest submission folder from a JSON manifest."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import posixpath
import re
import shutil
import stat
import sys
import tempfile
import uuid
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath


KINDS = {"paper", "workbook", "code", "data", "other"}
TEXT_SUFFIXES = {
    ".csv", ".json", ".log", ".md", ".py", ".r", ".rst", ".svg",
    ".tex", ".toml", ".tsv", ".txt", ".xml", ".yaml", ".yml",
}
PRIVATE_PATTERNS = {
    "windows_user_path": re.compile(r"(?i)(?:^|[^A-Za-z0-9])(?:[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"']+)"),
    "mac_user_path": re.compile(r"(?:^|[^A-Za-z0-9])/(?:Users)/[^/\s\"']+"),
    "linux_home_path": re.compile(r"(?:^|[^A-Za-z0-9])/(?:home)/[^/\s\"']+"),
    "temporary_path": re.compile(r"(?i)(?:^|[\s\"'(])(?:/tmp/|[A-Z]:[\\/]+Users[\\/]+[^\\/\s]+[\\/]+AppData[\\/]+Local[\\/]+Temp[\\/]+)"),
    "wechat_identifier": re.compile(r"(?i)\bwxid_[A-Za-z0-9_]+"),
}
MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


class SubmissionError(ValueError):
    pass


def privacy_config(raw):
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise SubmissionError("privacy_scan must be an object")
    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise SubmissionError("privacy_scan.enabled must be true or false")
    tokens = raw.get("forbidden_tokens", [])
    if not isinstance(tokens, list) or any(not isinstance(item, str) or not item for item in tokens):
        raise SubmissionError("privacy_scan.forbidden_tokens must be a list of non-empty strings")
    max_scan_bytes = integer_option(raw.get("max_scan_bytes"), "privacy_scan.max_scan_bytes", 8 * 1024 * 1024)
    if max_scan_bytes == 0:
        raise SubmissionError("privacy_scan.max_scan_bytes must be positive")
    return {"enabled": enabled, "forbidden_tokens": tokens, "max_scan_bytes": max_scan_bytes}


def text_privacy_findings(data, location, forbidden_tokens):
    texts = [data.decode("utf-8", errors="ignore")]
    if b"\x00" in data[:4096]:
        texts.append(data.decode("utf-16-le", errors="ignore"))
    findings = []
    for text in texts:
        for code, pattern in PRIVATE_PATTERNS.items():
            if pattern.search(text):
                findings.append({"code": code, "location": location})
        folded = text.casefold()
        for token in forbidden_tokens:
            if token.casefold() in folded:
                findings.append({"code": "forbidden_token", "location": location})
    unique = []
    seen = set()
    for finding in findings:
        key = tuple(sorted(finding.items()))
        if key not in seen:
            seen.add(key)
            unique.append(finding)
    return unique


def unsafe_archive_member(info):
    name = info.filename.replace("\\", "/")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        return "unsafe_archive_path"
    if path.parts and ":" in path.parts[0]:
        return "unsafe_archive_path"
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        return "archive_symlink"
    if any(part == "__MACOSX" for part in path.parts) or path.name == ".DS_Store":
        return "archive_system_junk"
    return None


def inspect_artifact_safety(path, config):
    audit = {"enabled": config["enabled"], "findings": [], "scanned_text_items": 0, "skipped_large_items": 0}
    max_bytes = config["max_scan_bytes"]
    try:
        if Path(path).suffix.lower() in {".zip", ".docx", ".xlsx", ".xlsm"} or zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                corrupt = archive.testzip()
                if corrupt:
                    audit["findings"].append({"code": "corrupt_archive_member", "location": corrupt})
                for info in archive.infolist():
                    problem = unsafe_archive_member(info)
                    if problem:
                        audit["findings"].append({"code": problem, "location": info.filename})
                    if not config["enabled"]:
                        continue
                    audit["findings"].extend(text_privacy_findings(
                        info.filename.encode("utf-8"), "archive member name", config["forbidden_tokens"]
                    ))
                    if info.is_dir():
                        continue
                    suffix = Path(info.filename).suffix.lower()
                    if suffix not in TEXT_SUFFIXES and info.filename not in {"docProps/core.xml", "docProps/app.xml"}:
                        continue
                    if info.file_size > max_bytes:
                        audit["skipped_large_items"] += 1
                        continue
                    data = archive.read(info)
                    audit["scanned_text_items"] += 1
                    audit["findings"].extend(text_privacy_findings(
                        data, f"{Path(path).name}!{info.filename}", config["forbidden_tokens"]
                    ))
        elif config["enabled"] and Path(path).suffix.lower() in TEXT_SUFFIXES | {".pdf"}:
            size = Path(path).stat().st_size
            if size > max_bytes:
                audit["skipped_large_items"] += 1
            else:
                audit["scanned_text_items"] += 1
                audit["findings"].extend(text_privacy_findings(
                    Path(path).read_bytes(), Path(path).name, config["forbidden_tokens"]
                ))
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        raise SubmissionError(f"cannot audit artifact safety {path}: {exc}") from exc
    return audit


def nonempty_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise SubmissionError(f"{label} must be a non-empty string")
    return value.strip()


def sha256(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def resolve_source(base, value, label):
    path = Path(nonempty_text(value, label))
    if not path.is_absolute():
        path = base / path
    path = path.resolve()
    if not path.is_file():
        raise SubmissionError(f"{label} does not name an existing file: {path}")
    return path


def safe_target(value, label):
    text = nonempty_text(value, label).replace("\\", "/")
    target = PurePosixPath(text)
    if not target.parts or target.is_absolute() or any(part in {"", ".", ".."} for part in text.split("/")):
        raise SubmissionError(f"{label} must be a relative path without '.' or '..': {text!r}")
    if any(":" in part for part in target.parts):
        raise SubmissionError(f"{label} must not contain a drive or URI scheme: {text!r}")
    return target


def populated_cells(xml_bytes):
    root = ET.fromstring(xml_bytes)
    count = 0
    for cell in root.findall(f".//{{{MAIN_NS}}}c"):
        formula = cell.find(f"{{{MAIN_NS}}}f")
        value = cell.find(f"{{{MAIN_NS}}}v")
        inline_text = cell.findall(f".//{{{MAIN_NS}}}is//{{{MAIN_NS}}}t")
        if (formula is not None and (formula.text or "").strip()) or (
            value is not None and (value.text or "").strip()
        ) or any((text.text or "").strip() for text in inline_text):
            count += 1
    return count


def cell_position(address):
    match = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})", address)
    if not match:
        raise SubmissionError(f"invalid A1 cell address: {address!r}")
    column = 0
    for char in match.group(1).upper():
        column = column * 26 + ord(char) - ord("A") + 1
    row = int(match.group(2))
    if column > 16384 or row > 1048576:
        raise SubmissionError(f"cell address exceeds XLSX bounds: {address!r}")
    return row, column


def range_contracts(data_ranges):
    if not isinstance(data_ranges, list):
        raise SubmissionError("data_ranges must be a list")
    contracts = []
    for index, raw in enumerate(data_ranges):
        if not isinstance(raw, dict):
            raise SubmissionError(f"data_ranges[{index}] must be an object")
        sheet = nonempty_text(raw.get("sheet"), f"data_ranges[{index}].sheet")
        address = nonempty_text(raw.get("range"), f"data_ranges[{index}].range")
        parts = address.split(":")
        if len(parts) not in (1, 2):
            raise SubmissionError(f"range must be a single cell or rectangular A1 range: {address!r}")
        first, last = cell_position(parts[0]), cell_position(parts[-1])
        if first[0] > last[0] or first[1] > last[1]:
            raise SubmissionError(f"range endpoints are reversed: {address!r}")
        minimum = integer_option(raw.get("min_numeric_cells"), "min_numeric_cells", 1)
        nonzero = integer_option(raw.get("min_nonzero_cells"), "min_nonzero_cells", 0)
        capacity = (last[0] - first[0] + 1) * (last[1] - first[1] + 1)
        if max(minimum, nonzero) > capacity:
            raise SubmissionError(f"required cell count exceeds range capacity: {address!r}")
        contracts.append({"sheet": sheet, "range": address, "first": first, "last": last,
                          "min_numeric_cells": minimum, "min_nonzero_cells": nonzero})
    return contracts


def inspect_data_range(root, contract):
    counts = {"numeric_cells": 0, "nonzero_cells": 0, "uncached_formulas": 0}
    seen = set()
    for cell in root.findall(f".//{{{MAIN_NS}}}sheetData/{{{MAIN_NS}}}row/{{{MAIN_NS}}}c"):
        address = cell.get("r", "")
        row, column = cell_position(address)
        if not (contract["first"][0] <= row <= contract["last"][0]
                and contract["first"][1] <= column <= contract["last"][1]):
            continue
        if (row, column) in seen:
            raise SubmissionError(f"duplicate result cell: {contract['sheet']}!{address}")
        seen.add((row, column))
        value = cell.findtext(f"{{{MAIN_NS}}}v", default="").strip()
        kind = cell.get("t", "n")
        if kind == "e":
            raise SubmissionError(f"Excel error in result range: {contract['sheet']}!{address}: {value}")
        if cell.find(f"{{{MAIN_NS}}}f") is not None and not value:
            counts["uncached_formulas"] += 1
        # Booleans, shared-string indices and text are not numeric results.
        if kind != "n" or not value:
            continue
        try:
            number = float(value)
        except ValueError as exc:
            raise SubmissionError(f"invalid numeric result: {contract['sheet']}!{address}") from exc
        if not math.isfinite(number):
            raise SubmissionError(f"nonfinite result: {contract['sheet']}!{address}")
        counts["numeric_cells"] += 1
        counts["nonzero_cells"] += number != 0
    if counts["uncached_formulas"]:
        raise SubmissionError(f"uncalculated formulas in result range: {contract['sheet']}!{contract['range']}")
    for key in ("numeric_cells", "nonzero_cells"):
        if counts[key] < contract[f"min_{key}"]:
            raise SubmissionError(f"too few {key} in {contract['sheet']}!{contract['range']}: "
                                  f"{counts[key]} < {contract[f'min_{key}']}")
    return {key: value for key, value in contract.items() if key not in {"first", "last"}} | counts


def inspect_workbook(path, data_ranges=None):
    contracts = range_contracts([] if data_ranges is None else data_ranges)
    range_checks = []
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None:
                raise SubmissionError(f"workbook contains a corrupt ZIP member: {path}")
            names = set(archive.namelist())
            required = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
            missing = sorted(required - names)
            if missing:
                raise SubmissionError(f"workbook is missing required XLSX parts {missing}: {path}")
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            relationships = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            rel_map = {
                rel.get("Id"): rel.get("Target")
                for rel in relationships.findall(f"{{{PACKAGE_REL_NS}}}Relationship")
            }
            sheet_counts = {}
            for sheet in workbook.findall(f".//{{{MAIN_NS}}}sheet"):
                name = sheet.get("name")
                relation_id = sheet.get(f"{{{REL_NS}}}id")
                target = rel_map.get(relation_id)
                if not name or not target:
                    raise SubmissionError(f"workbook has an unresolved sheet relationship: {path}")
                member = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
                if member not in names:
                    raise SubmissionError(f"workbook sheet {name!r} points to missing part {member!r}: {path}")
                xml_bytes = archive.read(member)
                sheet_counts[name] = populated_cells(xml_bytes)
                applicable = [contract for contract in contracts if contract["sheet"] == name]
                if applicable:
                    root = ET.fromstring(xml_bytes)
                    range_checks.extend(inspect_data_range(root, contract) for contract in applicable)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError) as exc:
        raise SubmissionError(f"cannot inspect workbook {path}: {exc}") from exc
    if not sheet_counts:
        raise SubmissionError(f"workbook has no worksheets: {path}")
    missing = {contract["sheet"] for contract in contracts} - set(sheet_counts)
    if missing:
        raise SubmissionError(f"data_ranges refer to missing sheets: {sorted(missing)}")
    return {"sheets": sheet_counts, "populated_cells": sum(sheet_counts.values()),
            "range_checks": range_checks, "result_ranges_checked": bool(contracts)}


def integer_option(value, label, default):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise SubmissionError(f"{label} must be a non-negative integer")
    return value


def check_public_name(name, label, privacy):
    if privacy["enabled"] and text_privacy_findings(
        name.encode("utf-8"), label, privacy["forbidden_tokens"]
    ):
        raise SubmissionError(f"{label} failed name privacy audit")


def inspect_entry(raw, index, base, privacy):
    if not isinstance(raw, dict):
        raise SubmissionError(f"files[{index}] must be an object")
    source_text = nonempty_text(raw.get("source"), f"files[{index}].source")
    source = resolve_source(base, source_text, f"files[{index}].source")
    target = safe_target(raw.get("target"), f"files[{index}].target")
    check_public_name(target.as_posix(), f"files[{index}].target", privacy)
    kind = nonempty_text(raw.get("kind", "other"), f"files[{index}].kind")
    if kind not in KINDS:
        raise SubmissionError(f"files[{index}].kind must be one of {sorted(KINDS)}")
    min_bytes = integer_option(raw.get("min_bytes"), f"files[{index}].min_bytes", 1)
    size = source.stat().st_size
    if size < min_bytes:
        raise SubmissionError(
            f"files[{index}] is smaller than min_bytes ({size} < {min_bytes}): {source}"
        )
    max_bytes = raw.get("max_bytes")
    if max_bytes is not None:
        max_bytes = integer_option(max_bytes, f"files[{index}].max_bytes", 0)
        if max_bytes == 0:
            raise SubmissionError(f"files[{index}].max_bytes must be positive")
        if size > max_bytes:
            raise SubmissionError(
                f"files[{index}] exceeds max_bytes ({size} > {max_bytes}): {source}"
            )

    artifact_audit = inspect_artifact_safety(source, privacy)
    if artifact_audit["findings"]:
        summary = ", ".join(
            f"{item['code']} at {item['location']}" for item in artifact_audit["findings"][:5]
        )
        raise SubmissionError(f"files[{index}] failed privacy/archive audit: {summary}")

    record = {
        "source": source_text,
        "source_resolved": str(source),
        "target": target.as_posix(),
        "kind": kind,
        "bytes": size,
        "sha256": sha256(source),
        "artifact_audit": artifact_audit,
    }
    if max_bytes is not None:
        record["max_bytes"] = max_bytes
    if kind == "workbook":
        if source.suffix.lower() not in {".xlsx", ".xlsm"}:
            raise SubmissionError(f"files[{index}] kind=workbook requires .xlsx or .xlsm: {source}")
        data_ranges = raw.get("data_ranges", [])
        workbook = inspect_workbook(source, data_ranges)
        required_sheets = raw.get("required_sheets", [])
        if not isinstance(required_sheets, list) or any(not isinstance(item, str) or not item.strip() for item in required_sheets):
            raise SubmissionError(f"files[{index}].required_sheets must be a list of non-empty strings")
        required_sheets = [item.strip() for item in required_sheets]
        if len(set(required_sheets)) != len(required_sheets):
            raise SubmissionError(f"files[{index}].required_sheets contains duplicates")
        missing_sheets = [name for name in required_sheets if name not in workbook["sheets"]]
        if missing_sheets:
            raise SubmissionError(f"files[{index}] is missing required sheets {missing_sheets}: {source}")
        min_cells = integer_option(raw.get("min_populated_cells"), f"files[{index}].min_populated_cells", 1)
        if workbook["populated_cells"] < min_cells:
            raise SubmissionError(
                f"files[{index}] has too few populated cells ({workbook['populated_cells']} < {min_cells}): {source}"
            )
        record["workbook"] = {
            **workbook,
            "required_sheets": required_sheets,
            "min_populated_cells": min_cells,
            "data_ranges": data_ranges,
        }
    return record


def preflight(manifest, manifest_path=None):
    if not isinstance(manifest, dict):
        raise SubmissionError("submission manifest must be a JSON object")
    if manifest.get("schema_version") != 1:
        raise SubmissionError("schema_version must be 1")
    package_name = nonempty_text(manifest.get("package_name"), "package_name")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise SubmissionError("files must be a non-empty list")
    base = Path(manifest_path).resolve().parent if manifest_path else Path.cwd()
    privacy = privacy_config(manifest.get("privacy_scan"))
    check_public_name(package_name, "package_name", privacy)
    records = [inspect_entry(raw, index, base, privacy) for index, raw in enumerate(files)]
    target_parts = [tuple(part.casefold() for part in PurePosixPath(record["target"]).parts) for record in records]
    if len(set(target_parts)) != len(target_parts):
        raise SubmissionError("target paths must be unique, including case-insensitive Windows names")
    if any(parts[0] == "submission_manifest.json" for parts in target_parts):
        raise SubmissionError("target path submission_manifest.json is reserved for the package report")
    for left_index, left in enumerate(target_parts):
        for right in target_parts[left_index + 1 :]:
            shorter, longer = (left, right) if len(left) < len(right) else (right, left)
            if longer[: len(shorter)] == shorter:
                raise SubmissionError("target paths must not use another target file as a parent directory")
    return {"package_name": package_name, "privacy_scan": privacy, "files": records}


def remove_private_source_fields(report):
    clean = {
        "schema_version": 1,
        "package_name": report["package_name"],
        "privacy_scan": {k: report["privacy_scan"][k] for k in ("enabled", "max_scan_bytes")},
        "files": [],
    }
    for record in report["files"]:
        clean_record = {
            key: value for key, value in record.items()
            if key not in {"source", "source_resolved"}
        }
        clean["files"].append(clean_record)
    return clean


def make_zip(folder):
    zip_path = Path(str(folder) + ".zip")
    if zip_path.exists():
        raise SubmissionError(f"ZIP output already exists: {zip_path}")
    temporary = zip_path.parent / f".{zip_path.name}.{uuid.uuid4().hex}.tmp"
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    archive.write(path, Path(folder.name) / path.relative_to(folder))
        temporary.replace(zip_path)
    except Exception:
        if temporary.is_file():
            temporary.unlink()
        raise
    return zip_path


def package(manifest, manifest_path, output, *, create_zip=False, upload_only=False):
    report = preflight(manifest, manifest_path)
    output = Path(output).resolve()
    check_public_name(output.name, "output folder", report["privacy_scan"])
    if output.exists():
        raise SubmissionError(f"output already exists; choose a new folder: {output}")
    planned_zip = Path(str(output) + ".zip")
    if create_zip and planned_zip.exists():
        raise SubmissionError(f"ZIP output already exists: {planned_zip}")
    output.parent.mkdir(parents=True, exist_ok=True)
    prefix = f".{output.name}.stage-"
    stage = Path(tempfile.mkdtemp(prefix=prefix, dir=output.parent)).resolve()
    try:
        if stage.parent != output.parent.resolve() or not stage.name.startswith(prefix):
            raise SubmissionError("temporary package directory escaped the intended output parent")
        for record in report["files"]:
            destination = stage.joinpath(*PurePosixPath(record["target"]).parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(record["source_resolved"], destination)
            if destination.stat().st_size != record["bytes"] or sha256(destination) != record["sha256"]:
                raise SubmissionError(f"copied file differs from frozen source: {record['target']}")
            if record["kind"] == "workbook":
                copied = inspect_workbook(destination, record["workbook"]["data_ranges"])
                for key in ("sheets", "range_checks"):
                    if copied[key] != record["workbook"][key]:
                        raise SubmissionError(f"copied workbook checks differ: {record['target']}")
                record["workbook"]["copied_workbook_reopened"] = True
        clean_report = remove_private_source_fields(report)
        if not upload_only:
            (stage / "submission_manifest.json").write_text(
                json.dumps(clean_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        stage.replace(output)
    except Exception:
        if stage.is_dir() and stage.parent == output.parent.resolve() and stage.name.startswith(prefix):
            shutil.rmtree(stage)
        raise

    zip_path = make_zip(output) if create_zip else None
    result = {
        "status": "packaged",
        "output": str(output),
        "zip": str(zip_path) if zip_path else None,
        "file_count": len(report["files"]),
        "files": clean_report["files"],
        "internal_manifest_included": not upload_only,
        "skipped_large_items": sum(r["artifact_audit"]["skipped_large_items"] for r in report["files"]),
        "not_checked": [
            "undisclosed contest submission requirements",
            "spreadsheet formula recalculation or visual cell placement",
            "paper argument quality or rendered page layout",
        ],
    }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--output", required=True)
    parser.add_argument("--zip", action="store_true", dest="create_zip")
    parser.add_argument("--upload-only", action="store_true",
                        help="Omit the internal manifest from both folder and ZIP")
    args = parser.parse_args(argv)
    manifest_path = Path(args.manifest).resolve()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        result = package(manifest, manifest_path, args.output, create_zip=args.create_zip,
                         upload_only=args.upload_only)
        exit_code = 0
    except (OSError, json.JSONDecodeError, zipfile.BadZipFile, SubmissionError) as exc:
        result = {"status": "failed", "error": str(exc)}
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
