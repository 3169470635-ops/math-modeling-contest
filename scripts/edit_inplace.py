#!/usr/bin/env python3
"""Apply exact, counted text replacements to a DOCX and save a new verified copy."""
from __future__ import annotations

import argparse
import bisect
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path


LOCAL_DEPS = Path(__file__).resolve().parents[1] / ".deps"
if LOCAL_DEPS.is_dir():
    sys.path.insert(0, str(LOCAL_DEPS))

from docx import Document
from docx.oxml.ns import qn


WORD_P = qn("w:p")
WORD_T = qn("w:t")
MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
SCOPES = {"body", "headers", "footers", "all"}


class EditContractError(ValueError):
    pass


def nonempty_text(value, label):
    if not isinstance(value, str) or not value:
        raise EditContractError(f"{label} must be a non-empty string")
    return value


def validate_contract(contract):
    if not isinstance(contract, dict):
        raise EditContractError("replacement contract must be a JSON object")
    if contract.get("schema_version") != 1:
        raise EditContractError("schema_version must be 1")
    replacements = contract.get("replacements")
    if not isinstance(replacements, list) or not replacements:
        raise EditContractError("replacements must be a non-empty list")
    normalized = []
    seen_ids = set()
    for index, raw in enumerate(replacements):
        if not isinstance(raw, dict):
            raise EditContractError(f"replacements[{index}] must be an object")
        replacement_id = nonempty_text(raw.get("id"), f"replacements[{index}].id").strip()
        if replacement_id in seen_ids:
            raise EditContractError(f"duplicate replacement id: {replacement_id!r}")
        seen_ids.add(replacement_id)
        old = nonempty_text(raw.get("old"), f"replacements[{index}].old")
        new = raw.get("new")
        if not isinstance(new, str):
            raise EditContractError(f"replacements[{index}].new must be a string")
        if "\n" in old or "\r" in old or "\n" in new or "\r" in new:
            raise EditContractError("text replacements cannot add or remove paragraph breaks")
        if old == new:
            raise EditContractError(f"replacement {replacement_id!r} does not change the text")
        expected = raw.get("expected")
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
            raise EditContractError(f"replacements[{index}].expected must be a positive integer")
        scope = raw.get("scope", "body")
        if scope not in SCOPES:
            raise EditContractError(f"replacements[{index}].scope must be one of {sorted(SCOPES)}")
        normalized.append({"id": replacement_id, "old": old, "new": new, "expected": expected, "scope": scope})
    return normalized


def unique_paragraphs(elements):
    seen = set()
    for element in elements:
        for paragraph in element.iter(WORD_P):
            marker = id(paragraph)
            if marker not in seen:
                seen.add(marker)
                yield paragraph


def paragraph_elements(document, scope):
    elements = []
    if scope in {"body", "all"}:
        elements.append(document.element.body)
    if scope in {"headers", "all"}:
        elements.extend(section.header._element for section in document.sections)
        elements.extend(section.first_page_header._element for section in document.sections)
        elements.extend(section.even_page_header._element for section in document.sections)
    if scope in {"footers", "all"}:
        elements.extend(section.footer._element for section in document.sections)
        elements.extend(section.first_page_footer._element for section in document.sections)
        elements.extend(section.even_page_footer._element for section in document.sections)
    return list(unique_paragraphs(elements))


def is_math_text(node):
    return any(ancestor.tag == f"{{{MATH_NS}}}oMath" or ancestor.tag == f"{{{MATH_NS}}}oMathPara" for ancestor in node.iterancestors())


def text_nodes(paragraph):
    return [node for node in paragraph.iter(WORD_T) if not is_math_text(node)]


def visible_text(paragraph):
    return "".join(node.text or "" for node in text_nodes(paragraph))


def occurrence_starts(text, needle):
    positions = []
    start = 0
    while True:
        index = text.find(needle, start)
        if index < 0:
            return positions
        positions.append(index)
        start = index + len(needle)


def set_text(node, value):
    node.text = value
    if value[:1].isspace() or value[-1:].isspace():
        node.set(XML_SPACE, "preserve")


def replace_in_paragraph(paragraph, old, new):
    nodes = text_nodes(paragraph)
    original_parts = [node.text or "" for node in nodes]
    combined = "".join(original_parts)
    positions = occurrence_starts(combined, old)
    if not positions:
        return 0
    ends = []
    total = 0
    for part in original_parts:
        total += len(part)
        ends.append(total)

    for start in reversed(positions):
        end = start + len(old)
        first_index = bisect.bisect_right(ends, start)
        last_index = bisect.bisect_left(ends, end)
        first_base = ends[first_index - 1] if first_index else 0
        last_base = ends[last_index - 1] if last_index else 0
        first_offset = start - first_base
        last_offset = end - last_base
        if first_index == last_index:
            current = nodes[first_index].text or ""
            set_text(nodes[first_index], current[:first_offset] + new + current[last_offset:])
        else:
            first_text = nodes[first_index].text or ""
            last_text = nodes[last_index].text or ""
            set_text(nodes[first_index], first_text[:first_offset] + new)
            for node in nodes[first_index + 1 : last_index]:
                set_text(node, "")
            set_text(nodes[last_index], last_text[last_offset:])
    return len(positions)


def count_occurrences(document, old, scope):
    return sum(len(occurrence_starts(visible_text(paragraph), old)) for paragraph in paragraph_elements(document, scope))


def package_metrics(path):
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        if bad:
            raise EditContractError(f"DOCX has a corrupt ZIP member: {bad}")
        media = sorted(name for name in archive.namelist() if name.startswith("word/media/") and not name.endswith("/"))
        math_count = 0
        for name in archive.namelist():
            if name.startswith("word/") and name.endswith(".xml"):
                math_count += archive.read(name).count(b"<m:oMath")
        return {"media_files": media, "math_elements": math_count}


def apply_replacements(input_path, contract, output_path):
    input_path = Path(input_path).resolve()
    output_path = Path(output_path).resolve()
    if not input_path.is_file() or input_path.suffix.lower() != ".docx":
        raise EditContractError("input must name an existing DOCX file")
    if output_path.suffix.lower() != ".docx":
        raise EditContractError("output must use the .docx extension")
    if output_path == input_path:
        raise EditContractError("output must be a new file; the source DOCX is never overwritten")
    if output_path.exists():
        raise EditContractError(f"output already exists: {output_path}")

    replacements = validate_contract(contract)
    before = package_metrics(input_path)
    try:
        document = Document(str(input_path))
    except Exception as exc:
        raise EditContractError(f"cannot open input DOCX: {exc}") from exc

    reports = []
    for replacement in replacements:
        actual = count_occurrences(document, replacement["old"], replacement["scope"])
        if actual != replacement["expected"]:
            raise EditContractError(
                f"replacement {replacement['id']!r} expected {replacement['expected']} occurrence(s), found {actual}"
            )
        changed = sum(
            replace_in_paragraph(paragraph, replacement["old"], replacement["new"])
            for paragraph in paragraph_elements(document, replacement["scope"])
        )
        if changed != actual:
            raise EditContractError(
                f"replacement {replacement['id']!r} changed {changed} occurrence(s), expected {actual}"
            )
        reports.append({"id": replacement["id"], "scope": replacement["scope"], "changed": changed})

    output_path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=f".{output_path.stem}.", suffix=".docx", dir=output_path.parent)
    os.close(handle)
    temporary = Path(temp_name)
    try:
        document.save(str(temporary))
        after = package_metrics(temporary)
        if after["media_files"] != before["media_files"]:
            raise EditContractError("embedded media inventory changed during text-only edit")
        if after["math_elements"] != before["math_elements"]:
            raise EditContractError("OMML equation count changed during text-only edit")
        temporary.replace(output_path)
    except Exception:
        if temporary.is_file():
            temporary.unlink()
        raise

    return {
        "status": "edited",
        "input": str(input_path),
        "output": str(output_path),
        "replacements": reports,
        "preservation": {"before": before, "after": after},
        "not_checked": [
            "semantic correctness of replacement text",
            "tracked changes, comments, fields, or cross-reference updates",
            "page layout, line wrapping, figure placement, or equation appearance after rendering",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("contract")
    parser.add_argument("output")
    parser.add_argument("--report")
    args = parser.parse_args(argv)
    input_path = Path(args.input).resolve()
    contract_path = Path(args.contract).resolve()
    output_path = Path(args.output).resolve()
    try:
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        if contract_path in {input_path, output_path}:
            raise EditContractError("contract path must differ from input and output")
        report = apply_replacements(input_path, contract, output_path)
        exit_code = 0
    except (OSError, json.JSONDecodeError, zipfile.BadZipFile, EditContractError) as exc:
        report = {"status": "failed", "error": str(exc)}
        exit_code = 1

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report and exit_code == 0:
        report_path = Path(args.report).resolve()
        protected = {input_path, contract_path, output_path}
        if report_path in protected:
            print(json.dumps({"status": "invalid_report", "error": "report must not overwrite an input or output"}, ensure_ascii=False, indent=2))
            return 2
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
