# Paper Evidence And Review Contract

This small schema supports mechanical checks, not automatic judging. Use it for
major claims and requested answers, not every incidental number. Existing project
reports can be referenced; do not duplicate them merely to satisfy a directory map.
The map itself must be checked against the original user request.

## Evidence Map

`review_paper.py PAPER.md --evidence MAP.json --output REPORT.json` reads UTF-8
Markdown and a JSON map. Paths in the map are relative to the map file; absolute
paths are also accepted. SHA256 values are lowercase. Example structure (the
sample number is illustrative, not evidence for a real paper):

```json
{
  "schema_version": 1,
  "paper_sha256": "actual SHA256 of current paper",
  "sources": {
    "run": {"path": "../outputs/verified.json", "sha256": "actual source SHA256"}
  },
  "questions": [
    {"id": "Q1", "request": "The actual requested answer", "answer_quote": "The reported cost is 2.40 units."}
  ],
  "claims": [
    {
      "id": "C1", "question_id": "Q1",
      "quote": "The reported cost is 2.40 units.",
      "evidence": [{"source": "run", "locator": "/metrics/cost; final feasible run"}],
      "numbers": [{"source": "run", "pointer": "/metrics/cost", "scale": 1, "display": "2.40", "unit": "units"}]
    }
  ]
}
```

`numbers` is optional for nonnumeric claims. JSON pointers follow RFC 6901.
Scale is an explicit positive unit conversion; rounding tolerance is half the
last displayed decimal place. Freeze derived differences/ratios in a verifiable
result artifact rather than evaluating arbitrary expressions in the checker.
The human/agent reviewer must check the transformation and physical units.
The displayed value must occur as a complete signed decimal, not as the positive
substring of a negative value or the mantissa of scientific notation. Convert
scientific notation to an explicit decimal for these scoped checks.

Evidence locators identify the relevant passage, table row, code location, or
JSON field for substantive review. Only numeric JSON pointers are dereferenced
automatically. File hashes establish identity, not truth or semantic support.
Exact quotations bind checks to the current text, but do not discover unlisted
claims. Empty, stale, missing, non-finite and mismatched inputs fail.

Exit 0 means declared mechanical checks passed and substantive review is still
required; 1 means an input/check failed; 2 means evidence was not supplied or
the command was invalid. The preflight never sets `final_assembly_allowed=true`.

`rereview.py PAPER.md --evidence MAP.json --previous OLD_REPORT.json --output NEW_REPORT.json`
reruns checks on current inputs and reports remaining/new/no-longer-detected
issue IDs. Changing a question, claim, evidence locator or numeric-check scope
blocks an improvement claim until the scope change is reviewed. Reports record
numeric source/path/pointer/unit/scale identities, excluding the displayed value
so correcting a number does not itself change coverage. Older reports without
coverage identities require a new baseline; they cannot certify a clean re-review.
A disappeared mechanical finding is not proof that the substantive
problem was repaired. Do not infer paper scores from the number of findings.
Report outputs must not overwrite declared inputs, including when checks fail.

## G6 Review Records

Run this read-only check from the skill directory. Replace WORKSPACE with the project root.

```bash
python scripts/paper_readiness.py WORKSPACE --deliverable final/paper.pdf --deliverable final/paper.docx
```

Pass one flag per actual paper. Omit formats that are not delivered. Each path
is absolute or relative to WORKSPACE. The file type and SHA-256 must match a
nonempty artifact in the render layer. An identical renamed copy is acceptable.
Re-exporting a file requires reviewing the new output. JSON goes to stdout.
Exit 0 means the declared checks passed, 1 indicates failed checks, and 2
indicates CLI usage errors. Keep the report outside the submission folder.
The CLI cannot tell if a deliverable was omitted. Check the upload list separately.

The command reads `paper/review_request.json` in that workspace.

```json
{"paper": "paper/draft.md", "evidence": "paper/evidence.json", "decisions": "paper/review_decisions.json"}
```

These three paths are relative to the workspace. Decision records bind actual
review work to both the current paper hash and evidence-map hash:

```json
{
  "paper_sha256": "actual current paper SHA256",
  "evidence_sha256": "actual current evidence-map SHA256",
  "reviews": [
    {
      "layer": "consistency",
      "status": "passed",
      "reviewer": "single-agent consistency pass",
      "rationale": "What was inspected and how contradictions were ruled out",
      "artifacts": [{"path": "paper/audits/consistency.md", "sha256": "actual reviewed artifact SHA256"}],
      "findings": []
    }
  ]
}
```

Supply each of `consistency`, `completeness`, `quality`, and `render` exactly once.
Artifact paths are relative to the workspace. Render review must bind the actual
PDF/DOCX delivered, plus describe the pages/figures inspected in its rationale
or attached report. Do not label three sequential role checks as independent
reviewers. Use independent review when available and useful; never invent it.

Allowed decisions are `passed`, `passed_with_warnings`, `needs_fix`, and
`needs_review`. A finding has `id`, `severity` (`blocking`/`advisory`), `status`
(`open`/`resolved`), `location`, `evidence`, and `verification`. A resolved
finding must state what was actually rechecked. Open blockers or unfinished
reviews prevent final assembly. Advisory items require a warning decision and
visible disclosure, not silent omission.

G6 first reruns the evidence preflight, then checks these records and artifact
hashes. It certifies only that the declared review decisions are current and
consistent; it cannot prove the review was honestly performed. The executing
agent must read the actual files, inspect rendered outputs and report remaining
limitations. A source or layout change invalidates affected reviews.
