"""Rerun current evidence checks; never invent review scores or certify issue closure."""
import argparse
from pathlib import Path
from review_paper import emit, read_json, review


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--previous", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    result = review(args.paper, args.evidence)
    result["protected_inputs"].append(str(args.previous.resolve()))
    try:
        previous = read_json(args.previous)
        if previous["schema_version"] != 1 or not isinstance(previous["issues"], list):
            raise ValueError("Expected an actual prior preflight report")
        before = {item["id"] for item in previous["issues"]}
        after = {item["id"] for item in result["issues"]}
        result["comparison"] = {
            "remaining": sorted(before & after), "new": sorted(after - before),
            "no_longer_detected": sorted(before - after),
            "coverage_changed": any(previous[field] != result[field] for field in
                                    ("question_ids", "claim_ids", "number_scope", "evidence_scope")),
            "closure_requires_substantive_review": True,
        }
        if result["comparison"]["coverage_changed"]:
            result["checks_passed"] = False
            result["status"] = "needs_fix"
            result["issues"].append({"id": "REVIEW_SCOPE_CHANGED:input", "code": "REVIEW_SCOPE_CHANGED",
                                     "location": "input", "message": "Question, claim, evidence or numeric-check coverage changed; review the scope change before inferring improvement"})
        return emit(result, args.output)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
