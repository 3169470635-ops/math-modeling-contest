"""Read-only evidence preflight. A technical pass is not a substantive review."""
from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation, localcontext
import hashlib
import json
from pathlib import Path
import re


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    def invalid_constant(value):
        raise ValueError(f"Non-finite JSON value: {value}")
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_constant=invalid_constant)


def pointer_value(data, pointer):
    if pointer == "":
        return data
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError("Expected an RFC 6901 JSON pointer")
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(data, list):
            if not re.fullmatch(r"0|[1-9]\d*", token):
                raise ValueError("Invalid array index")
            data = data[int(token)]
        elif isinstance(data, dict):
            data = data[token]
        else:
            raise ValueError("Pointer traverses a scalar")
    return data


def present(value):
    return isinstance(value, str) and bool(value.strip())


def review(paper_path, evidence_path=None):
    paper_path = Path(paper_path).resolve()
    path = Path(evidence_path).resolve() if evidence_path is not None else None
    result = {"schema_version": 1, "status": "needs_evidence", "checks_passed": False,
              "final_assembly_allowed": False, "paper": str(paper_path), "paper_sha256": None,
              "question_ids": [], "claim_ids": [], "issues": [], "protected_inputs": [str(paper_path)],
              "number_scope": [], "evidence_scope": [],
              "not_checked": ["Completeness of the original question transcription and claim map",
                              "Whether evidence supports qualitative explanations or causal/optimality claims",
                              "All unmapped numbers, equations, citations, figures and tables",
                              "Rendered DOCX/PDF appearance and populated submission spreadsheets"]}
    if path is not None:
        result["protected_inputs"].append(str(path))

    def issue(code, location, message):
        result["issues"].append({"id": f"{code}:{location}", "code": code,
                                  "location": location, "message": message})

    try:
        if path is not None:
            mapping = read_json(path)
            result["evidence_sha256"] = digest(path)
            # Protect declared sources even if a later paper/schema check fails.
            declared_sources = mapping.get("sources", {}) if isinstance(mapping, dict) else {}
            if isinstance(declared_sources, dict):
                for source in declared_sources.values():
                    if isinstance(source, dict) and present(source.get("path")):
                        result["protected_inputs"].append(str((path.parent / source["path"]).resolve()))
        text = paper_path.read_text(encoding="utf-8-sig")
        result["paper_sha256"] = digest(paper_path)
        if not text.strip():
            raise ValueError("Paper is empty")
        if evidence_path is None:
            issue("MISSING_EVIDENCE", "input", "Supply the actual scoped answer-evidence map")
            return result
        if mapping["schema_version"] != 1:
            raise ValueError("Unsupported evidence schema")
        if mapping["paper_sha256"] != result["paper_sha256"]:
            issue("STALE_PAPER", "paper", "Evidence map is bound to a different paper version")
        sources = mapping["sources"]
        if not isinstance(sources, dict) or not sources:
            raise ValueError("sources must be a nonempty object")
        loaded = {}
        for sid, source in sources.items():
            try:
                source_path = (path.parent / source["path"]).resolve()
                result["protected_inputs"].append(str(source_path))
                if digest(source_path) != source["sha256"]:
                    issue("STALE_SOURCE", sid, "Source missing or changed; regenerate dependent evidence")
                loaded[sid] = source_path
            except (KeyError, TypeError, OSError, ValueError) as exc:
                issue("SOURCE_INPUT", sid, str(exc))
        questions = mapping["questions"]
        claims = mapping["claims"]
        if not isinstance(questions, list) or not questions or not isinstance(claims, list) or not claims:
            raise ValueError("questions and claims must be nonempty arrays")
        qids, cids = set(), set()
        for question in questions:
            qid = question["id"]
            if not present(qid) or qid in qids:
                raise ValueError("Question IDs must be unique nonempty strings")
            qids.add(qid)
            if not present(question["request"]) or not present(question["answer_quote"]):
                issue("UNANSWERED", qid, "Request and explicit answer quotation are required")
            elif question["answer_quote"] not in text:
                issue("ANSWER_NOT_FOUND", qid, "Declared answer does not occur in the current paper")
        covered = set()
        for claim in claims:
            cid = claim["id"]
            if not present(cid) or cid in cids:
                raise ValueError("Claim IDs must be unique nonempty strings")
            cids.add(cid)
            qid = claim["question_id"]
            if qid not in qids:
                issue("UNKNOWN_QUESTION", cid, "Claim points to an undeclared question")
            else:
                covered.add(qid)
            quote = claim["quote"]
            if not present(quote) or quote not in text:
                issue("QUOTE_NOT_FOUND", cid, "Claim quotation absent from current paper")
            refs = claim["evidence"]
            if not isinstance(refs, list) or not refs:
                issue("NO_SUPPORT", cid, "Claim needs source identifiers and locators")
            else:
                for ref in refs:
                    sid = ref["source"]
                    result["evidence_scope"].append({"claim": cid, "source": sid,
                        "path": str(loaded.get(sid, "")), "locator": ref["locator"]})
                    if sid not in loaded or not present(ref["locator"]):
                        issue("BAD_REFERENCE", cid, "Missing source or evidence locator")
            for index, number in enumerate(claim.get("numbers", [])):
                location = f"{cid}/{index}"
                try:
                    result["number_scope"].append({"claim": cid, "source": number["source"],
                        "path": str(loaded.get(number["source"], "")), "pointer": number["pointer"],
                        "unit": number["unit"], "scale": number.get("scale", 1)})
                    raw = pointer_value(read_json(loaded[number["source"]]), number["pointer"])
                    scale = number.get("scale", 1)
                    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                        raise ValueError("Referenced value must be a finite JSON number")
                    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
                        raise ValueError("scale must be a finite positive number")
                    expected = Decimal(str(raw)) * Decimal(str(scale))
                    if not expected.is_finite() or not Decimal(str(scale)).is_finite() or scale <= 0:
                        raise ValueError("Non-finite value or invalid scale")
                    display = number["display"]
                    if not isinstance(display, str) or len(display) > 80 or not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", display):
                        raise ValueError("display must be a decimal string, optionally with grouped thousands")
                    actual = Decimal(display.replace(",", ""))
                    precision = -actual.as_tuple().exponent
                    with localcontext() as context:
                        context.prec = 100
                        tolerance = Decimal(10) ** (-precision) / 2
                        if abs(actual - expected) > tolerance:
                            issue("NUMBER_MISMATCH", location, f"Displayed {display}; source after scale is {expected}")
                    if not re.search(r"(?<![\d.,+\-\u2212eE])" + re.escape(display) + r"(?!\d|[.,]\d|[eE][+\-]?\d)", quote):
                        issue("NUMBER_NOT_IN_QUOTE", location, "Checked display does not occur as a number in the claim quotation")
                    if not present(number["unit"]):
                        issue("MISSING_UNIT", location, "State the display unit; dimensional correctness still requires review")
                except (KeyError, TypeError, ValueError, OSError, IndexError, InvalidOperation) as exc:
                    issue("NUMBER_INPUT", location, str(exc))
        for qid in qids - covered:
            issue("NO_CLAIM", qid, "Question has no mapped supporting claim")
        result["question_ids"], result["claim_ids"] = sorted(qids), sorted(cids)
        for field in ("number_scope", "evidence_scope"):
            result[field].sort(key=lambda item: json.dumps(item, sort_keys=True))
        result["checks_passed"] = not result["issues"]
        result["status"] = "checks_passed_needs_review" if result["checks_passed"] else "needs_fix"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        issue("INVALID_INPUT", "input", str(exc))
        result["status"] = "needs_fix"
    return result


def emit(result, output=None):
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if output:
        target = Path(output).resolve()
        if target in {Path(path) for path in result["protected_inputs"]}:
            raise ValueError("Report output must not overwrite an input")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
    print(payload)
    return 0 if result["checks_passed"] else (2 if result["status"] == "needs_evidence" else 1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        return emit(review(args.paper, args.evidence), args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
