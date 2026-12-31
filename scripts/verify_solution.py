import json, os, re, sys
from pathlib import Path
from datetime import datetime

CHECK_TYPES = {
    "baseline": {"name": "Baseline Comparison", "desc": "Compare against simple baseline"},
    "parameter_sensitivity": {"name": "Parameter Sensitivity", "desc": "Use task/data-justified parameter ranges"},
    "error_analysis": {"name": "Error Analysis", "desc": "Check residuals and error patterns"},
    "extreme_scenario": {"name": "Extreme Scenario", "desc": "Test at boundary conditions"},
    "weight_sensitivity": {"name": "Weight Sensitivity", "desc": "Vary plausible weights and inspect decision changes"},
    "data_perturbation": {"name": "Data Perturbation", "desc": "Preserve dependence and document the perturbation rule"},
    "random_stability": {"name": "Randomness Stability", "desc": "Choose repetitions by precision and budget; report all seeds"},
    "constraint_perturbation": {"name": "Constraint Perturbation", "desc": "Relax/tighten constraints"},
}

MODEL_CHECKS = {
    "optimization": ["baseline", "parameter_sensitivity", "constraint_perturbation", "extreme_scenario"],
    "prediction": ["baseline", "parameter_sensitivity", "error_analysis", "data_perturbation", "extreme_scenario"],
    "statistics": ["baseline", "parameter_sensitivity", "error_analysis", "data_perturbation"],
    "evaluation": ["baseline", "weight_sensitivity", "parameter_sensitivity"],
    "classification": ["baseline", "parameter_sensitivity", "error_analysis", "data_perturbation"],
    "simulation": ["baseline", "parameter_sensitivity", "random_stability", "extreme_scenario"],
    "mechanism": ["baseline", "parameter_sensitivity", "extreme_scenario"],
}

def check_depth(text):
    """Preserve result keys without certifying depth from textual heuristics."""
    return {
        "score": None, "max": None, "level": "unreviewed", "passed": False,
        "status": "unreviewed",
        "issues": [
            "Mathematical depth cannot be proved automatically from keywords or length; "
            "semantic review NOT performed.",
            "Evidence review required: check assumptions, variable definitions, each "
            "derivation step, and conclusions against reproducible results.",
        ],
    }

def main():
    p = __import__("argparse").ArgumentParser(
        description="Robustness template generator and unreviewed depth notice"
    )
    p.add_argument("--workspace", default=".")
    p.add_argument("--question", default="Q1")
    p.add_argument("--model-type", default="prediction", choices=list(MODEL_CHECKS))
    p.add_argument("--depth-check", help="Read-only depth review notice for text or a file (exit 2: unreviewed)")
    args = p.parse_args()

    # Checking depth must never create a workspace or change an evidence report.
    if args.depth_check is not None:
        text = args.depth_check
        if os.path.isfile(text):
            try:
                text = Path(text).read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                print(f"[verify] Cannot read depth input: {exc}", file=sys.stderr)
                return 1
        r = check_depth(text)
        print("[verify] Depth: UNREVIEWED; evidence review required")
        for issue in r["issues"]:
            print(f"  - {issue}")
        return 2

    ws = Path(args.workspace)
    q = args.question
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", q):
        p.error("question must be a simple identifier without path separators")
    rob = ws / "robustness" / q

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    req = MODEL_CHECKS.get(args.model_type, ["baseline"])

    report = (
        f"# {q} Robustness Report TEMPLATE (not executed)\n\n"
        f"Generated: {now}\nModel: {args.model_type}\nStatus: pending_execution\n\n"
        "No checks have been executed. This template is not verification evidence.\n"
        "Select applicable checks or record a reasoned exemption, record reproducible results, and review the evidence "
        "before drawing conclusions.\n\n"
    )
    report += "## Candidate Checks (select for the actual claim)\n\n"
    for cid in req:
        c = CHECK_TYPES[cid]
        report += f"- [{c['name']}]: {c['desc']} (pending)\n"
    report += "\n## Baseline Comparison\n\n| Metric | Baseline | Main | Improvement |\n|--------|----------|------|-------------|\n| ? | ? | ? | ? |\n\n"
    report += "## Supported Conclusions\n\n[to determine]\n\n"
    report += "## Fragile Conclusions\n\n[to determine]\n"

    report_path = rob / f"{q.lower()}_robustness_report.md"
    try:
        rob.mkdir(parents=True, exist_ok=True)
        # Exclusive creation also protects reports created by a concurrent run.
        with report_path.open("x", encoding="utf-8") as output:
            output.write(report)
    except FileExistsError:
        print(f"[verify] Existing report preserved; no template written: {report_path}")
        return 2
    except OSError as exc:
        print(f"[verify] Cannot create template: {exc}", file=sys.stderr)
        return 1
    print(f"[verify] Template (pending execution, not verification evidence): {report_path}")
    print(f"[verify] Model: {args.model_type} | Checks: {len(req)}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
