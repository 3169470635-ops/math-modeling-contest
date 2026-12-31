#!/usr/bin/env python3
"""Check declared figure evidence, Markdown references, numbering, and analysis proximity."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


EVIDENCE_ROLES = {"comparison", "diagnostic", "structure", "mechanism", "uncertainty", "decision", "other"}
FIGURE_PATTERN = re.compile(
    r"\[FIGURE:\s*(?P<placeholder>[^|\]]+?)\s*\|(?P<caption>[^\]]+)\]|!\[(?P<alt>[^\]]*)\]\((?P<markdown>[^)]+)\)",
    re.MULTILINE,
)


class FigureEvidenceError(ValueError):
    pass


def nonempty_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise FigureEvidenceError(f"{label} must be a non-empty string")
    return value.strip()


def resolve_path(base, value, label):
    text = nonempty_text(value, label)
    path = Path(text)
    if not path.is_absolute():
        path = base / path
    return path.resolve()


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def normalize_hash(value, label):
    if value is None:
        return None
    text = nonempty_text(value, label).lower()
    if not re.fullmatch(r"[0-9a-f]{64}", text):
        raise FigureEvidenceError(f"{label} must be a SHA-256 hexadecimal digest")
    return text


def occurrences(text, needle):
    starts = []
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            return starts
        starts.append(index)
        start = index + max(1, len(needle))


def add(records, code, figure_id, message, **details):
    record = {"code": code, "figure_id": figure_id, "message": message}
    record.update(details)
    records.append(record)


def evaluate(manifest, manifest_path=None):
    if not isinstance(manifest, dict):
        raise FigureEvidenceError("figure manifest must be a JSON object")
    if manifest.get("schema_version") != 1:
        raise FigureEvidenceError("schema_version must be 1")
    if "require_sequential_numbers" in manifest and not isinstance(manifest["require_sequential_numbers"], bool):
        raise FigureEvidenceError("require_sequential_numbers must be true or false")
    require_sequence = manifest.get("require_sequential_numbers", True)
    max_distance = manifest.get("max_distance_chars", 2000)
    if isinstance(max_distance, bool) or not isinstance(max_distance, int) or max_distance < 0:
        raise FigureEvidenceError("max_distance_chars must be a non-negative integer")

    base = Path(manifest_path).resolve().parent if manifest_path else Path.cwd()
    paper_path = resolve_path(base, manifest.get("paper_path"), "paper_path")
    if not paper_path.is_file():
        raise FigureEvidenceError(f"paper_path does not exist: {paper_path}")
    try:
        paper = paper_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise FigureEvidenceError("paper_path must be UTF-8 text") from exc
    if not paper.strip():
        raise FigureEvidenceError("paper_path is empty")

    figures = manifest.get("figures")
    if not isinstance(figures, list) or not figures:
        raise FigureEvidenceError("figures must be a non-empty list")

    markdown_refs = []
    nonanalysis_spans = []
    for match in FIGURE_PATTERN.finditer(paper):
        reference = (match.group("placeholder") or match.group("markdown") or "").strip()
        markdown_refs.append({"reference": reference, "match": match})
        nonanalysis_spans.append(match.span())
    for raw in figures:
        caption = raw.get("caption") if isinstance(raw, dict) else None
        if isinstance(caption, str) and caption.strip():
            pattern = re.compile(r"^[ \t]*" + re.escape(caption.strip()) + r"[ \t]*$", re.MULTILINE)
            nonanalysis_spans.extend(match.span() for match in pattern.finditer(paper))

    issues = []
    warnings = []
    seen_ids, seen_numbers, seen_references = set(), set(), set()
    checked = []

    for index, raw in enumerate(figures):
        if not isinstance(raw, dict):
            raise FigureEvidenceError(f"figures[{index}] must be an object")
        figure_id = nonempty_text(raw.get("id"), f"figures[{index}].id")
        number = raw.get("number")
        if isinstance(number, bool) or not isinstance(number, int) or number <= 0:
            raise FigureEvidenceError(f"figures[{index}].number must be a positive integer")
        reference = nonempty_text(raw.get("reference"), f"figures[{index}].reference")
        caption = nonempty_text(raw.get("caption"), f"figures[{index}].caption")
        claim = nonempty_text(raw.get("claim"), f"figures[{index}].claim")
        analysis_quote = nonempty_text(raw.get("analysis_quote"), f"figures[{index}].analysis_quote")
        role = nonempty_text(raw.get("evidence_role"), f"figures[{index}].evidence_role")
        if role not in EVIDENCE_ROLES:
            raise FigureEvidenceError(
                f"figures[{index}].evidence_role must be one of {sorted(EVIDENCE_ROLES)}"
            )

        for value, seen, code, label in (
            (figure_id, seen_ids, "DUPLICATE_ID", "figure id"),
            (number, seen_numbers, "DUPLICATE_NUMBER", "figure number"),
            (reference, seen_references, "DUPLICATE_REFERENCE", "figure reference"),
        ):
            if value in seen:
                add(issues, code, figure_id, f"duplicate {label}: {value!r}")
            seen.add(value)

        figure_path = resolve_path(base, raw.get("file_path"), f"figures[{index}].file_path")
        reference_path = resolve_path(paper_path.parent, reference, f"figures[{index}].reference")
        if reference_path != figure_path:
            add(issues, "REFERENCE_FILE_MISMATCH", figure_id,
                "paper reference does not resolve to the checked figure file",
                reference_path=str(reference_path), file_path=str(figure_path))
        if not figure_path.is_file() or figure_path.stat().st_size == 0:
            add(issues, "MISSING_FIGURE_FILE", figure_id, "figure file is missing or empty", path=str(figure_path))
            figure_digest = None
        else:
            figure_digest = digest(figure_path)
            expected_hash = normalize_hash(raw.get("file_sha256"), f"figures[{index}].file_sha256")
            if expected_hash and expected_hash != figure_digest:
                add(issues, "STALE_FIGURE_FILE", figure_id, "figure SHA-256 does not match the manifest", path=str(figure_path))

        sources = raw.get("sources")
        if not isinstance(sources, list) or not sources:
            raise FigureEvidenceError(f"figures[{index}].sources must be a non-empty list")
        source_reports = []
        for source_index, source in enumerate(sources):
            if isinstance(source, str):
                source = {"path": source}
            if not isinstance(source, dict):
                raise FigureEvidenceError(f"figures[{index}].sources[{source_index}] must be a string or object")
            source_path = resolve_path(base, source.get("path"), f"figures[{index}].sources[{source_index}].path")
            expected_hash = normalize_hash(
                source.get("sha256"), f"figures[{index}].sources[{source_index}].sha256"
            )
            source_report = {"path": str(source_path), "exists": source_path.is_file()}
            if not source_path.is_file() or source_path.stat().st_size == 0:
                add(issues, "MISSING_SOURCE", figure_id, "source file is missing or empty", path=str(source_path))
            else:
                actual_hash = digest(source_path)
                source_report["sha256"] = actual_hash
                if expected_hash and expected_hash != actual_hash:
                    add(issues, "STALE_SOURCE", figure_id, "source SHA-256 does not match the manifest", path=str(source_path))
            source_reports.append(source_report)

        matching_refs = [item["match"] for item in markdown_refs if item["reference"] == reference]
        reference_positions = [match.start() for match in matching_refs]
        if not reference_positions:
            add(issues, "REFERENCE_NOT_FOUND", figure_id, "declared figure reference is not an image/figure placeholder in the paper", reference=reference)
            reference_position = None
        elif len(reference_positions) > 1:
            add(issues, "REFERENCE_REPEATED", figure_id, "declared figure is inserted more than once", occurrences=len(reference_positions))
            reference_position = reference_positions[0]
        else:
            reference_position = reference_positions[0]

        caption_positions = occurrences(paper, caption)
        if not caption_positions:
            add(issues, "CAPTION_NOT_FOUND", figure_id, "exact caption text is not present in the paper")
        for match in matching_refs:
            # Placeholders carry their own caption; Markdown may use the next nonblank line.
            if match.group("placeholder") is not None:
                caption_matches = match.group("caption").strip() == caption
            else:
                next_line = next((line.strip() for line in paper[match.end():].splitlines() if line.strip()), "")
                caption_matches = match.group("alt").strip() == caption or next_line == caption
            if not caption_matches:
                add(issues, "CAPTION_MISMATCH", figure_id,
                    "declared caption is not attached to this figure insertion")
        analysis_positions = [
            position for position in occurrences(paper, analysis_quote)
            if not any(position < end and position + len(analysis_quote) > start
                       for start, end in nonanalysis_spans)
        ]
        if not analysis_positions:
            add(issues, "ANALYSIS_NOT_FOUND", figure_id, "exact analysis_quote is not present outside figure markup and caption lines")
            nearest_distance = None
        elif reference_position is None:
            nearest_distance = None
        else:
            nearest_distance = min(abs(position - reference_position) for position in analysis_positions)
            if nearest_distance > max_distance:
                add(
                    issues,
                    "ANALYSIS_TOO_FAR",
                    figure_id,
                    "analysis_quote is too far from the figure reference",
                    distance_chars=nearest_distance,
                    max_distance_chars=max_distance,
                )

        number_pattern = re.compile(rf"(?:图\s*{number}(?!\d)|Figure\s+{number}(?!\d))", re.IGNORECASE)
        if not number_pattern.search(caption):
            add(warnings, "CAPTION_NUMBER_UNCLEAR", figure_id, "caption does not visibly contain the declared figure number")

        checked.append(
            {
                "id": figure_id,
                "number": number,
                "reference": reference,
                "reference_position": reference_position,
                "file_path": str(figure_path),
                "reference_path": str(reference_path),
                "file_sha256": figure_digest,
                "sources": source_reports,
                "evidence_role": role,
                "claim": claim,
                "analysis_distance_chars": nearest_distance,
            }
        )

    ordered = sorted(checked, key=lambda item: item["number"])
    if require_sequence:
        numbers = [item["number"] for item in ordered]
        expected_numbers = list(range(1, len(ordered) + 1))
        if numbers != expected_numbers:
            add(issues, "NONSEQUENTIAL_NUMBERS", "_manifest", "figure numbers must be 1..N", actual=numbers)
    placed = [item for item in ordered if item["reference_position"] is not None]
    if [item["reference_position"] for item in placed] != sorted(item["reference_position"] for item in placed):
        add(issues, "NUMBER_ORDER_MISMATCH", "_manifest", "figure numbering does not match first appearance order")

    return {
        "status": "passed" if not issues else "failed",
        "paper": {"path": str(paper_path), "sha256": digest(paper_path)},
        "figures_checked": checked,
        "issues": issues,
        "warnings": warnings,
        "not_checked": [
            "scientific correctness of the claim or interpretation",
            "appropriateness of chart type, aggregation, or statistical method",
            "caption completeness beyond the exact declared text",
            "visual placement, legibility, clipping, overlap, or CJK glyph rendering in DOCX/PDF",
            "whether every figure in the paper was declared in this manifest",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    manifest_path = Path(args.manifest).resolve()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        report = evaluate(manifest, manifest_path)
        exit_code = 0 if report["status"] == "passed" else 1
    except (OSError, json.JSONDecodeError, FigureEvidenceError) as exc:
        report = {"status": "invalid_manifest", "issues": [{"code": "INVALID_MANIFEST", "message": str(exc)}]}
        # A failed evaluation has no complete input inventory; do not write a report file.
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output).resolve()
        protected = {manifest_path}
        paper = report.get("paper", {}).get("path")
        if paper:
            protected.add(Path(paper).resolve())
        for figure in report.get("figures_checked", []):
            protected.add(Path(figure["file_path"]).resolve())
            protected.add(Path(figure["reference_path"]).resolve())
            protected.update(Path(source["path"]).resolve() for source in figure.get("sources", []))
        if output in protected:
            print(json.dumps({"status": "invalid_output", "message": "output must not overwrite an input"}, ensure_ascii=False, indent=2))
            return 2
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
