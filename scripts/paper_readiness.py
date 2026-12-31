"""Validate fresh preflight plus explicitly recorded substantive/render reviews."""
import argparse
import json
from pathlib import Path
from review_paper import digest, present, read_json, review

LAYERS = {"consistency", "completeness", "quality", "render"}


def evaluate(workspace, deliverables=()):
    ws = Path(workspace).resolve()
    technical = {"passed": False, "issues": [], "evidence": [],
                 "protected_inputs": [str(ws / "paper/review_request.json")]}
    decisions_result = {"passed": False, "issues": [], "evidence": [], "protected_inputs": []}
    results = {"evidence_preflight": technical, "recorded_reviews": decisions_result}
    try:
        request = read_json(ws / "paper/review_request.json")
        if isinstance(request, dict):
            for key in ("paper", "evidence", "decisions"):
                if present(request.get(key)):
                    technical["protected_inputs"].append(str((ws / request[key]).resolve()))
        paper, mapping, decision_path = (ws / request[key] for key in ("paper", "evidence", "decisions"))
        technical["protected_inputs"].extend(str(path.resolve()) for path in (paper, mapping, decision_path))
        technical["artifact"] = str(mapping)
        decisions_result["artifact"] = str(decision_path)
        preflight = review(paper, mapping)
        technical["protected_inputs"].extend(preflight["protected_inputs"])
        decisions_result["protected_inputs"].append(str(decision_path.resolve()))
        technical["passed"] = preflight["checks_passed"]
        technical["issues"] = [item["message"] for item in preflight["issues"]]
        technical["evidence"] = ["Declared answer/claim map and selected values checked against current files"]
        decisions = read_json(decision_path)
        reviews = decisions["reviews"]
        if isinstance(reviews, list):
            for item in reviews:
                artifacts = item.get("artifacts", []) if isinstance(item, dict) else []
                if isinstance(artifacts, list):
                    for artifact in artifacts:
                        if isinstance(artifact, dict) and present(artifact.get("path")):
                            decisions_result["protected_inputs"].append(str((ws / artifact["path"]).resolve()))
        if decisions["paper_sha256"] != digest(paper) or decisions["evidence_sha256"] != digest(mapping):
            raise ValueError("Review decisions refer to an older paper or evidence map")
        if not isinstance(reviews, list) or len(reviews) != len(LAYERS):
            raise ValueError("Record all four review layers exactly once")
        seen = set()
        for item in reviews:
            layer = item["layer"]
            if layer not in LAYERS or layer in seen:
                raise ValueError("Unknown or repeated review layer")
            seen.add(layer)
            if item["status"] not in {"passed", "passed_with_warnings"}:
                decisions_result["issues"].append(f"{layer}: substantive review unfinished or failed")
            if not present(item["reviewer"]) or not present(item["rationale"]):
                raise ValueError(f"{layer}: identify the actual reviewer/role and review rationale")
            artifacts = item["artifacts"]
            if not isinstance(artifacts, list) or not artifacts:
                raise ValueError(f"{layer}: reviewed artifacts are required")
            reviewed = set()
            for artifact in artifacts:
                path = ws / artifact["path"]
                decisions_result["protected_inputs"].append(str(path.resolve()))
                if digest(path) != artifact["sha256"]:
                    raise ValueError(f"{layer}: reviewed artifact missing or changed")
                if path.suffix.lower() in {".pdf", ".docx"} and path.stat().st_size:
                    reviewed.add((path.suffix.lower(), artifact["sha256"]))
            if layer == "render":
                if not reviewed:
                    raise ValueError("Render decision must bind the actual delivered PDF/DOCX")
                for filename in deliverables:
                    path = ws / filename
                    if (path.suffix.lower(), digest(path)) not in reviewed:
                        raise ValueError(f"Unreviewed deliverable: {filename}")
                    decisions_result["evidence"].append(f"Matched render record: {filename}")
            if not isinstance(item["findings"], list):
                raise ValueError(f"{layer}: findings must be a list")
            finding_ids = set()
            for finding in item["findings"]:
                fid = finding["id"]
                if not present(fid) or fid in finding_ids:
                    raise ValueError(f"{layer}: unique finding IDs required")
                finding_ids.add(fid)
                if finding["severity"] not in {"blocking", "advisory"} or finding["status"] not in {"open", "resolved"}:
                    raise ValueError(f"{layer}: invalid finding severity/status")
                for field in ("location", "evidence", "verification"):
                    if not present(finding[field]):
                        raise ValueError(f"{layer}: findings need location, evidence and verification/remaining work")
                if finding["status"] == "open":
                    if finding["severity"] == "blocking":
                        decisions_result["issues"].append(f"{layer}: open blocker {fid}")
                    elif item["status"] != "passed_with_warnings":
                        decisions_result["issues"].append(f"{layer}: open advisory must be disclosed as a warning")
            decisions_result["evidence"].append(f"{layer}: {item['status']} (recorded decision, not automated semantic proof)")
        decisions_result["passed"] = not decisions_result["issues"]
    except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
        decisions_result["issues"].append(str(exc))
    results["gate_passed"] = technical["passed"] and decisions_result["passed"]
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--deliverable", action="append", required=True,
                        help="Actual PDF or DOCX, relative to workspace or absolute. Repeat per deliverable.")
    args = parser.parse_args(argv)
    result = evaluate(args.workspace, args.deliverable)
    print(json.dumps(result, ensure_ascii=True, indent=2))
    return 0 if result["gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
