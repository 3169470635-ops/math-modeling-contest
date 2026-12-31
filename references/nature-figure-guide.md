# Integrated Scientific Figure Workflow

This integration vendors `nature-figure` 2.8.0 from the user-provided
Yuan1z0825/nature-skills checkout. The module and its `nature-shared` reference
dependency live under `vendor/nature-skills/`. Their original files, license,
and third-party notices are preserved. This adapter changes contest-specific
defaults without rewriting or silently updating the upstream snapshot.

## Load Only What Is Needed

1. Read `vendor/nature-skills/nature-figure/manifest.yaml` and its two
   `always_load` fragments.
2. Use the explicit Python/R choice or the existing language-specific project
   workflow. Do not interrupt a Python project to ask the same backend question.
   With no project evidence or saved preference, follow the upstream one-time
   backend choice. In an explicitly autonomous task, choose the available project
   toolchain, record the reason, and continue.
3. Load the matching backend fragment. Read `figure-contract.md`,
   `asset-adaptation.md`, `multipanel-evidence-architecture.md`, `api.md`, or
   `chart-types.md` only when their subject is needed. `assets/chart-atlas/`
   contains visual references; inspect a relevant preview before adopting it.
4. Read `references/qa-contract.md` before export, and run the actual QA tools.

All paths above are relative to the math-modeling skill unless explicitly
inside the vendor module. Upstream internal links resolve relative to their
own file, not the current shell directory.

## Contest Adaptation

The following rules replace journal-specific defaults in this integration:

- Use the actual contest template for dimensions and placement, not Nature's
  column widths, panel counts, or legend limits. For a roughly 160 mm-wide Word
  figure, 8-10 pt final labels are a useful starting point, not a contest rule.
  Upstream 5-7 pt examples are often too small after Word scales the figure.
- Select an installed CJK font for Chinese labels (for example Microsoft YaHei,
  SimHei, or Noto Sans CJK SC), verify glyphs after rendering, and retain standard
  symbols such as Q2, P10, and CVaR. Do not assume Arial covers Chinese. Check the
  selected font file and all required non-ASCII glyphs; if no suitable font exists,
  stop with a nonzero exit instead of silently exporting unreadable boxes.
- Match the contest language for axes, captions, and explanations. Upstream
  templates are English-oriented; copy and adapt their text/style configuration
  in the project before producing a Chinese deliverable.
- Quantitative figures must use actual solver or simulation outputs, never
  generative images, gallery data, or unlabelled template demo values. Missing
  numeric fields are errors, not zero. Subsets require an explicit rule.
- Bar lengths encode magnitude from zero. A restricted axis may be useful for
  dot/interval comparisons but must be visible and justified. Avoid decorative
  3D, arbitrary smoothing, meaningless seed-to-seed trend lines, and redundant
  legends. Uncertainty must use a defined sample unit and interval statistic.
- Compare methods on a common evaluation set. Distinct optimization objectives
  cannot be compared as though they measured the same profit or risk quantity.
- Keep identity colors/markers consistent; show directional differences when
  they are the question. Do not call a method optimal because it has the hero color.
- A source-code validator can flag unfamiliar CJK fonts, a non-journal width, or
  exported formats it cannot infer through helper functions. Review those warnings
  against the rendered artifact; never suppress a real numerical or layout failure.
- Captions belong next to the related analysis in the paper. After replacement,
  check all figure references, numbering, and text claims against the new panel
  semantics. A style-only update must not rerun the solver or rewrite frozen data.

## Commands And Runtime

Run from any working directory using the absolute path to the wrapper. The
examples below use paths relative to the skill directory for readability.

```text
python scripts/audit_figures.py doctor
python scripts/audit_figures.py source path/to/plot.py --json
python scripts/audit_figures.py text path/to/figure.pdf --min-pt 8 --json
python scripts/audit_figures.py collisions path/to/figure.pdf --json-out path/to/collisions.json
python scripts/audit_figures.py alignment path/to/layout.json --json-out path/to/alignment.json --strict
python scripts/audit_figures.py templates --help
python scripts/figure_evidence_check.py path/to/figures.json --output path/to/figure_evidence_report.json
```

The wrapper adds the optional skill-local `.figure-deps/` to Python's module
search path. It does not change the working directory, install packages, change
preferences, or create a figure just because it is imported. A missing vendor
module/dependency is reported; it never silently skips an audit.

Custom Matplotlib scripts that must run in a clean or headless environment must
select a noninteractive backend before importing `matplotlib.pyplot`:

```python
import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
```

Run the exact README command in a clean directory without undeclared environment
variables. A successful exit is insufficient: reject glyph-missing warnings,
verify every exported format opens, and inspect the raster/vector output at its
paper insertion size. Record the operating system, interpreter, plotting-library
versions, selected backend, and selected CJK font when cross-platform reproduction
is part of the submission claim.

The installed Python figure dependencies are declared in
`scripts/requirements-figures.txt`. The selected Python interpreter plus these
dependencies must be used by custom plotting scripts too. For example:

```python
import sys
from pathlib import Path

skill = Path("/absolute/path/to/math-modeling-skills-main")
sys.path.insert(0, str(skill / ".figure-deps"))
sys.path.insert(0, str(skill / "vendor/nature-skills/nature-figure/scripts"))
from audit_panel_alignment import require_matplotlib_panel_alignment
```

Use the same final figure geometry for alignment measurement and export. If
`bbox_inches='tight'` changes the physical dimensions, remeasure final text
size at the actual insertion width. A single-panel figure records alignment as
not applicable, not a multi-panel pass. Do not create dummy panels just for QA.

## Validation Boundaries

- `source`: upstream heuristic source checks, not execution or scientific proof.
- `text`: exported PDF font operators; unsupported PDFs are not auditable.
- `collisions`: final PDF geometry using PyMuPDF; inspect WARN findings visually.
- `alignment`: actual measured layout; cannot infer correctness from source layout.
- `doctor`: verifies imports; it is not a successful render or approval to submit.

An exit code of 1 blocks delivery until fixed; 2 means not auditable and must be
reported. Preserve QA reports and inspect the final PDF/PNG at its paper size.
Never imply a Nature-branded template is automatic journal compliance.

## Figure Evidence And Placement Record

For a complete paper or a figure-heavy revision, keep a compact manifest next to
the project evidence. This connects visual QA to the actual argument without
forcing a fixed number of plots:

```json
{
  "schema_version": 1,
  "paper_path": "paper/final_report.md",
  "max_distance_chars": 2000,
  "require_sequential_numbers": true,
  "figures": [
    {
      "id": "profit-risk",
      "number": 1,
      "reference": "figures/profit_risk.png",
      "file_path": "paper/figures/profit_risk.png",
      "sources": ["outputs/profit_risk.csv"],
      "evidence_role": "comparison",
      "claim": "The robust plan sacrifices mean profit to improve the selected downside-risk metric.",
      "caption": "图1  两种方案在同一测试情景下的收益与风险比较",
      "analysis_quote": "在相同测试情景下，稳健方案的下行风险改善，但平均收益相应下降。"
    }
  ]
}
```

`paper_path`, `file_path`, and source paths are relative to the manifest.
`reference` is the exact local path written in a Markdown image or
`[FIGURE: ... | ...]` placeholder and resolves relative to the paper file. It
must resolve to the same file as `file_path`; checking a different copy does not
verify the inserted image. Use simple local destinations; Markdown reference-style
images, optional image titles, and destinations containing parentheses are outside
this checker's supported syntax and require separate inspection.

`caption` must exactly match the placeholder caption, the Markdown image alt
text, or (for Markdown images) the first nonblank line after the insertion.
`analysis_quote` must occur outside image markup and standalone declared caption
lines. A caption elsewhere in the paper or a caption repeated as analysis cannot
satisfy these checks. The checker also verifies existence, optional hashes,
numbering/appearance order, and character-distance proximity. Character distance
does not establish page placement or whether prose belongs to the correct section.
It does not grade the prose or verify the plotted values. Hashes should be added after source data and figures are
frozen; omitting a hash is an explicit loss of stale-file detection, not an
automatic failure.

Invalid manifests return exit code 2 and diagnostics on standard output without
writing `--output`, preserving any earlier report and input files. A valid check
that finds mismatches returns 1; structural success returns 0. Check the exit code
and current report hash before reusing a report from a previous run.

Allowed evidence roles are `comparison`, `diagnostic`, `structure`, `mechanism`,
`uncertainty`, `decision`, and `other`. A figure may support several ideas, but
record the main role that justifies its place in the paper. If a figure does not
change understanding of a result, diagnose a model, or support a decision, move
it to an appendix or remove it instead of inventing an analytical claim.

## Scope And Provenance

The integrated module is local. The OpenRouter helper is retained as upstream
source but is not invoked by this wrapper; no network upload, paid API call,
credential configuration, or image generation is enabled by installing it.
The full downloaded suite remains untouched. Other nature-skills modules are
not installed or activated by this figure integration.
