import csv
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


SKILL = Path(__file__).resolve().parents[1]

MAINTAINED_SCRIPTS = [
    "build_docx.py",
    "edit_inplace.py",
    "docx_to_latex.py",
    "compile_pdf.py",
    "review_paper.py",
    "paper_readiness.py",
    "rereview.py",
    "frozen_numbers.py",
    "audit_figures.py",
    "check_data.py",
    "audit_data_semantics.py",
    "model_contract_check.py",
    "solver_claim_check.py",
    "experiment_contract_check.py",
    "figure_evidence_check.py",
    "make_submission.py",
    "final_vfy.py",
    "verify_build.py",
]


def load(name):
    spec = importlib.util.spec_from_file_location(name, SKILL / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


experiment = load("experiment_contract_check")
figures = load("figure_evidence_check")
submission = load("make_submission")
editor = load("edit_inplace")


class QualityExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write_runs(self, rows):
        path = self.root / "runs.csv"
        fields = [
            "algorithm",
            "instance",
            "seed",
            "status",
            "objective",
            "runtime_seconds",
            "budget_seconds",
        ]
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return path

    def experiment_manifest(self):
        return {
            "schema_version": 1,
            "runs_path": "runs.csv",
            "algorithms": ["A", "B"],
            "instances": ["i1", "i2"],
            "seeds": [0, 1],
        }

    def complete_rows(self):
        return [
            {
                "algorithm": algorithm,
                "instance": instance,
                "seed": seed,
                "status": "feasible",
                "objective": 100 + seed,
                "runtime_seconds": 2,
                "budget_seconds": 10,
            }
            for algorithm in ("A", "B")
            for instance in ("i1", "i2")
            for seed in (0, 1)
        ]

    def test_experiment_complete_grid_passes(self):
        self.write_runs(self.complete_rows())
        manifest_path = self.root / "experiment.json"
        report = experiment.evaluate(self.experiment_manifest(), manifest_path)
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["declared_grid"]["expected_runs"], 8)

    def test_experiment_missing_run_and_unequal_budget_fail(self):
        rows = self.complete_rows()
        rows.pop()
        rows[0]["budget_seconds"] = 12
        self.write_runs(rows)
        report = experiment.evaluate(self.experiment_manifest(), self.root / "experiment.json")
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("INCOMPLETE_GRID", codes)
        self.assertIn("UNEQUAL_BUDGET", codes)

    def test_experiment_duplicate_and_unsuccessful_run_fail(self):
        rows = self.complete_rows()
        rows[0]["status"] = "error"
        rows[0]["objective"] = ""
        rows.append(dict(rows[1]))
        self.write_runs(rows)
        report = experiment.evaluate(self.experiment_manifest(), self.root / "experiment.json")
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("DUPLICATE_RUN_KEY", codes)
        self.assertIn("UNSUCCESSFUL_RUNS", codes)

    def test_pairing_uses_instance_and_seed_and_preserves_direction(self):
        rows = self.complete_rows()
        rows[4]["objective"] = 97
        rows[5]["objective"] = 102
        self.write_runs(reversed(rows))
        for direction, expected in (("min", 1), ("max", -1)):
            spec = dict(self.experiment_manifest(), baseline="A", objective_direction=direction)
            result = experiment.evaluate(spec, self.root / "experiment.json")
            first, second = result["paired_comparison"]["by_instance"]
            self.assertEqual(first["median_improvement"], expected)
            self.assertEqual((first["wins"], first["losses"], second["ties"]), (1, 1, 2))

    def test_pairing_accounts_for_missing_failure_and_unequal_budget(self):
        rows = self.complete_rows()
        rows[0].update(status="timeout_no_incumbent", objective="")
        rows[5]["budget_seconds"] = 11
        rows.pop()
        self.write_runs(rows)
        spec = dict(self.experiment_manifest(), baseline="A", objective_direction="max",
                    require_successful_runs=False, require_common_budget=False, require_complete_grid=False)
        result = experiment.evaluate(spec, self.root / "experiment.json")
        first, second = result["paired_comparison"]["by_instance"]
        self.assertEqual((first["candidate_only_success"], first["unequal_budget"]), (1, 1))
        self.assertIsNone(first["median_improvement"])
        self.assertEqual((second["paired"], second["missing"]), (1, 1))

    def test_pairing_cannot_redefine_failure_as_success_or_skip_direction(self):
        for extra in ({"successful_statuses": ["error"]}, {"baseline": "A"}, {"budget_tolerance": True}):
            with self.assertRaises(experiment.ExperimentContractError):
                experiment.evaluate(dict(self.experiment_manifest(), **extra))

    def test_no_matched_successes_do_not_pass_comparison(self):
        rows = self.complete_rows()
        for row in rows:
            if row["algorithm"] == "B":
                row.update(status="error", objective="")
        self.write_runs(rows)
        spec = dict(self.experiment_manifest(), baseline="A", objective_direction="min",
                    require_successful_runs=False)
        result = experiment.evaluate(spec, self.root / "experiment.json")
        self.assertIn("NO_COMPARABLE_PAIRS", [e["code"] for e in result["issues"]])

    def test_one_good_candidate_cannot_mask_an_unpaired_candidate(self):
        rows = self.complete_rows()
        rows.extend([dict(row, algorithm="C", status="error", objective="")
                     for row in rows if row["algorithm"] == "B"])
        self.write_runs(rows)
        spec = dict(self.experiment_manifest(), algorithms=["A", "B", "C"], baseline="A",
                    objective_direction="max", require_successful_runs=False)
        report = experiment.evaluate(spec, self.root / "experiment.json")
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["issues"][0]["examples"], ["C"])

    def test_invalid_grid_cannot_overwrite_source_csv(self):
        path = self.write_runs(self.complete_rows())
        before = path.read_bytes()
        manifest = self.root / "spec.json"
        manifest.write_text(json.dumps(dict(self.experiment_manifest(), baseline="A")), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(experiment.main([str(manifest), "--output", str(path)]), 2)
        self.assertEqual(path.read_bytes(), before)

    def figure_fixture(self):
        figure = self.root / "fig.png"
        figure.write_bytes(b"not-a-render-test")
        source = self.root / "source.csv"
        source.write_text("method,value\nA,1\nB,2\n", encoding="utf-8")
        caption = "图1  两种方案比较"
        analysis = "在相同评价口径下，方案B的指标比方案A高1个单位。"
        paper = self.root / "paper.md"
        paper.write_text(
            f"# 结果\n\n[FIGURE: fig.png | {caption}]\n\n{caption}\n\n{analysis}\n",
            encoding="utf-8",
        )
        manifest = {
            "schema_version": 1,
            "paper_path": "paper.md",
            "figures": [
                {
                    "id": "comparison",
                    "number": 1,
                    "reference": "fig.png",
                    "file_path": "fig.png",
                    "sources": ["source.csv"],
                    "evidence_role": "comparison",
                    "claim": "B is one unit higher than A under the common metric.",
                    "caption": caption,
                    "analysis_quote": analysis,
                }
            ],
        }
        return manifest

    def test_figure_evidence_and_nearby_analysis_pass(self):
        report = figures.evaluate(self.figure_fixture(), self.root / "figures.json")
        self.assertEqual(report["status"], "passed")
        self.assertFalse(report["warnings"])

    def test_figure_reference_must_resolve_to_checked_file(self):
        manifest = self.figure_fixture()
        (self.root / "other.png").write_bytes(b"different figure")
        manifest["figures"][0]["file_path"] = "other.png"
        report = figures.evaluate(manifest, self.root / "figures.json")
        self.assertEqual(report["status"], "failed")
        self.assertIn("REFERENCE_FILE_MISMATCH", {item["code"] for item in report["issues"]})

    def test_figure_reference_is_relative_to_paper(self):
        manifest = self.figure_fixture()
        folder = self.root / "paper"
        folder.mkdir()
        (self.root / "paper.md").replace(folder / "draft.md")
        (self.root / "fig.png").replace(folder / "fig.png")
        manifest["paper_path"] = "paper/draft.md"
        manifest["figures"][0]["file_path"] = "paper/fig.png"
        self.assertEqual(figures.evaluate(manifest, self.root / "figures.json")["status"], "passed")

    def test_figure_caption_elsewhere_cannot_validate_wrong_caption(self):
        manifest = self.figure_fixture()
        paper = self.root / "paper.md"
        text = paper.read_text(encoding="utf-8")
        caption = manifest["figures"][0]["caption"]
        paper.write_text(text.replace(f"| {caption}]", "| Wrong caption]"), encoding="utf-8")
        report = figures.evaluate(manifest, self.root / "figures.json")
        self.assertIn("CAPTION_MISMATCH", {item["code"] for item in report["issues"]})

    def test_figure_caption_cannot_count_as_analysis(self):
        manifest = self.figure_fixture()
        manifest["figures"][0]["analysis_quote"] = manifest["figures"][0]["caption"]
        report = figures.evaluate(manifest, self.root / "figures.json")
        self.assertIn("ANALYSIS_NOT_FOUND", {item["code"] for item in report["issues"]})

    def test_markdown_figure_accepts_adjacent_caption(self):
        manifest = self.figure_fixture()
        item = manifest["figures"][0]
        (self.root / "paper.md").write_text(
            f"![Comparison](fig.png)\n\n{item['caption']}\n\n{item['analysis_quote']}\n", encoding="utf-8"
        )
        self.assertEqual(figures.evaluate(manifest, self.root / "figures.json")["status"], "passed")

    def test_invalid_figure_manifest_preserves_inputs_and_existing_report(self):
        manifest = self.figure_fixture()
        manifest["figures"][0]["sources"] = []
        path = self.root / "figures.json"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        saved_report = self.root / "review.json"
        saved_report.write_bytes(b"previous valid report")
        for output in (self.root / "paper.md", self.root / "fig.png", saved_report):
            before = output.read_bytes()
            with contextlib.redirect_stdout(io.StringIO()):
                exit_code = figures.main([str(path), "--output", str(output)])
            self.assertEqual(exit_code, 2)
            self.assertEqual(output.read_bytes(), before)

    def test_figure_stale_source_and_distant_analysis_fail(self):
        manifest = self.figure_fixture()
        manifest["max_distance_chars"] = 5
        manifest["figures"][0]["sources"] = [{"path": "source.csv", "sha256": "0" * 64}]
        report = figures.evaluate(manifest, self.root / "figures.json")
        codes = {item["code"] for item in report["issues"]}
        self.assertIn("STALE_SOURCE", codes)
        self.assertIn("ANALYSIS_TOO_FAR", codes)

    def test_figure_number_order_mismatch_fails(self):
        first = self.figure_fixture()
        (self.root / "fig2.png").write_bytes(b"second")
        caption = "图2  补充比较"
        analysis = "补充结果用于检查方案结构。"
        paper = self.root / "paper.md"
        paper.write_text(
            f"[FIGURE: fig2.png | {caption}]\n{caption}\n{analysis}\n\n" + paper.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        first["figures"].append(
            {
                "id": "second",
                "number": 2,
                "reference": "fig2.png",
                "file_path": "fig2.png",
                "sources": ["source.csv"],
                "evidence_role": "diagnostic",
                "claim": "The second figure checks structure.",
                "caption": caption,
                "analysis_quote": analysis,
            }
        )
        report = figures.evaluate(first, self.root / "figures.json")
        self.assertIn("NUMBER_ORDER_MISMATCH", {item["code"] for item in report["issues"]})

    def make_xlsx(self, path, populated=True, cells_xml=None):
        workbook = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Plan" sheetId="1" r:id="rId1"/></sheets></workbook>'
        )
        rels = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>'
            '</Relationships>'
        )
        cells = (
            '<row r="1"><c r="A1" t="inlineStr"><is><t>crop</t></is></c>'
            '<c r="B1"><v>1</v></c></row>'
            if populated
            else '<row r="1"><c r="A1"/></row>'
        )
        if cells_xml is not None:
            cells = cells_xml
        sheet = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{cells}</sheetData></worksheet>'
        )
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("xl/workbook.xml", workbook)
            archive.writestr("xl/_rels/workbook.xml.rels", rels)
            archive.writestr("xl/worksheets/sheet1.xml", sheet)

    def submission_fixture(self, populated=True):
        paper = self.root / "paper.pdf"
        paper.write_bytes(b"pdf-content")
        workbook = self.root / "result.xlsx"
        self.make_xlsx(workbook, populated=populated)
        return {
            "schema_version": 1,
            "package_name": "contest-final",
            "files": [
                {"source": "paper.pdf", "target": "paper.pdf", "kind": "paper"},
                {
                    "source": "result.xlsx",
                    "target": "result.xlsx",
                    "kind": "workbook",
                    "required_sheets": ["Plan"],
                    "min_populated_cells": 2,
                },
            ],
        }

    def test_submission_packages_only_declared_verified_files(self):
        manifest = self.submission_fixture()
        manifest_path = self.root / "submission.json"
        output = self.root / "final_submission"
        report = submission.package(manifest, manifest_path, output, create_zip=True)
        self.assertEqual(report["status"], "packaged")
        self.assertTrue((output / "paper.pdf").is_file())
        self.assertTrue((output / "result.xlsx").is_file())
        self.assertTrue((output / "submission_manifest.json").is_file())
        self.assertTrue(Path(report["zip"]).is_file())
        self.assertEqual(submission.sha256(output / "result.xlsx"), submission.sha256(self.root / "result.xlsx"))
        published = json.loads((output / "submission_manifest.json").read_text(encoding="utf-8"))
        self.assertNotIn("source", published["files"][0])
        self.assertNotIn("source_resolved", published["files"][0])

    def test_submission_never_exports_private_scan_list(self):
        manifest = self.submission_fixture()
        manifest["privacy_scan"] = {"forbidden_tokens": ["SecretIdentity"]}
        out = self.root / "out"
        report = submission.package(manifest, self.root / "manifest.json", out, create_zip=True)
        with zipfile.ZipFile(report["zip"]) as archive:
            self.assertNotIn(b"SecretIdentity", archive.read("out/submission_manifest.json"))
        self.assertNotIn("forbidden_tokens", (out / "submission_manifest.json").read_text(encoding="utf-8"))

    def test_submission_upload_only_exact_members(self):
        out = self.root / "final"
        spec = self.root / "manifest.json"
        spec.write_text(json.dumps(self.submission_fixture()), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(submission.main([str(spec), "--output", str(out), "--zip", "--upload-only"]), 0)
        self.assertEqual({p.name for p in out.iterdir()}, {"paper.pdf", "result.xlsx"})
        with zipfile.ZipFile(out.with_suffix(".zip")) as archive:
            self.assertEqual(set(archive.namelist()), {"final/paper.pdf", "final/result.xlsx"})

    def test_privacy_checks_names_and_skipped_files(self):
        spec = self.submission_fixture()
        spec["privacy_scan"] = {"forbidden_tokens": ["HiddenName"], "max_scan_bytes": 1}
        result = submission.package(spec, self.root / "spec.json", self.root / "clean")
        self.assertGreater(result["skipped_large_items"], 0)
        for target in ("HiddenName.pdf", ".", "parts/a:b"):
            spec["files"][0]["target"] = target
            with self.assertRaises(submission.SubmissionError):
                submission.preflight(spec, self.root / "spec.json")
        spec["files"][0]["target"] = "paper.pdf"
        with zipfile.ZipFile(self.root / "support.zip", "w") as archive:
            archive.writestr("HiddenName/data.bin", "data")
        spec["files"].append({"source": "support.zip", "target": "support.zip"})
        with self.assertRaisesRegex(submission.SubmissionError, "forbidden_token"):
            submission.preflight(spec, self.root / "spec.json")

    def test_disabled_text_scan_still_checks_zip_integrity(self):
        spec = self.submission_fixture()
        spec["privacy_scan"] = {"enabled": False}
        spec["files"].append({"source": "support.zip", "target": "support.zip"})
        path = self.root / "support.zip"
        path.write_bytes(b"bad archive")
        with self.assertRaises(submission.SubmissionError):
            submission.preflight(spec, self.root / "spec.json")
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("../bad", "unsafe")
        with self.assertRaisesRegex(submission.SubmissionError, "unsafe_archive_path"):
            submission.preflight(spec, self.root / "spec.json")

    def test_submission_rejects_per_file_size_over_limit(self):
        manifest = self.submission_fixture()
        manifest["files"][0]["max_bytes"] = 3
        with self.assertRaisesRegex(submission.SubmissionError, "exceeds max_bytes"):
            submission.preflight(manifest, self.root / "submission.json")

    def test_submission_rejects_private_path_inside_support_zip(self):
        archive_path = self.root / "support.zip"
        with zipfile.ZipFile(archive_path, "w") as archive:
            archive.writestr("audit.json", r'{"file":"C:\Users\student\Desktop\figure.pdf"}')
        manifest = self.submission_fixture()
        manifest["files"].append({
            "source": "support.zip", "target": "support.zip", "kind": "other"
        })
        with self.assertRaisesRegex(submission.SubmissionError, "windows_user_path"):
            submission.preflight(manifest, self.root / "submission.json")

    def test_submission_rejects_unsafe_or_junk_archive_members(self):
        for member, code in [("../escape.txt", "unsafe_archive_path"),
                             ("__MACOSX/._figure.png", "archive_system_junk")]:
            with self.subTest(member=member):
                archive_path = self.root / "support.zip"
                with zipfile.ZipFile(archive_path, "w") as archive:
                    archive.writestr(member, "content")
                manifest = self.submission_fixture()
                manifest["files"].append({
                    "source": "support.zip", "target": "support.zip", "kind": "other"
                })
                with self.assertRaisesRegex(submission.SubmissionError, code):
                    submission.preflight(manifest, self.root / "submission.json")

    def result_range_manifest(self, cells):
        manifest = self.submission_fixture()
        self.make_xlsx(self.root / "result.xlsx", cells_xml=
                       '<row r="1"><c r="A1" t="inlineStr"><is><t>Header</t></is></c>'
                       '<c r="B1" t="inlineStr"><is><t>Result</t></is></c></row>' + cells)
        manifest["files"][1]["data_ranges"] = [
            {"sheet": "Plan", "range": "B2:B3", "min_numeric_cells": 2}
        ]
        return manifest

    def test_submission_headers_cannot_satisfy_result_range(self):
        manifest = self.result_range_manifest("")
        output = self.root / "submission"
        with self.assertRaisesRegex(submission.SubmissionError, "too few numeric_cells"):
            submission.package(manifest, self.root / "manifest.json", output)
        self.assertFalse(output.exists())

    def test_submission_zero_and_cached_formula_are_valid_numeric_results(self):
        manifest = self.result_range_manifest(
            '<row r="2"><c r="B2"><v>0</v></c></row>'
            '<row r="3"><c r="B3"><f>1+2</f><v>3</v></c></row>')
        report = submission.package(manifest, self.root / "manifest.json", self.root / "submission")
        workbook = report["files"][1]["workbook"]
        self.assertTrue(workbook["copied_workbook_reopened"])
        self.assertEqual(workbook["range_checks"][0]["numeric_cells"], 2)
        self.assertEqual(workbook["range_checks"][0]["nonzero_cells"], 1)

    def test_submission_rejects_invalid_result_cell_types(self):
        for cell in ('<c r="B3" t="s"><v>0</v></c>',
                     '<c r="B3" t="b"><v>1</v></c>',
                     '<c r="B3" t="str"><v>12</v></c>',
                     '<c r="B3" t="e"><v>#DIV/0!</v></c>',
                     '<c r="B3"><f>1+2</f></c>',
                     '<c r="B3"><v>NaN</v></c>',
                     '<c r="B3"><v>1e999</v></c>'):
            with self.subTest(cell=cell):
                manifest = self.result_range_manifest(
                    '<row r="2"><c r="B2"><v>1</v></c></row><row r="3">' + cell + '</row>')
                with self.assertRaises(submission.SubmissionError):
                    submission.preflight(manifest, self.root / "manifest.json")

    def test_submission_nonzero_minimum_is_explicit(self):
        manifest = self.result_range_manifest(
            '<row r="2"><c r="B2"><v>0</v></c></row>'
            '<row r="3"><c r="B3"><v>0</v></c></row>')
        submission.preflight(manifest, self.root / "manifest.json")
        manifest["files"][1]["data_ranges"][0]["min_nonzero_cells"] = 1
        with self.assertRaisesRegex(submission.SubmissionError, "too few nonzero_cells"):
            submission.preflight(manifest, self.root / "manifest.json")

    def test_submission_range_contract_rejects_bad_bounds_and_missing_sheet(self):
        path = self.root / "result.xlsx"
        self.make_xlsx(path)
        for address in ("B3:B2", "XFE1", "A1048577", "A0", "A1:B2:C3"):
            with self.subTest(address=address), self.assertRaises(submission.SubmissionError):
                submission.inspect_workbook(path, [{"sheet": "Plan", "range": address}])
        with self.assertRaisesRegex(submission.SubmissionError, "missing sheets"):
            submission.inspect_workbook(path, [{"sheet": "Missing", "range": "A1"}])

    def test_submission_copy_recheck_failure_does_not_publish_folder(self):
        manifest = self.submission_fixture()
        original = submission.inspect_workbook
        def inspect(path, ranges=None):
            if Path(path).parent != self.root:
                raise submission.SubmissionError("copy recheck failed")
            return original(path, ranges)
        output = self.root / "submission"
        with patch.object(submission, "inspect_workbook", side_effect=inspect):
            with self.assertRaisesRegex(submission.SubmissionError, "copy recheck failed"):
                submission.package(manifest, self.root / "manifest.json", output)
        self.assertFalse(output.exists())
        self.assertFalse(list(self.root.glob(".submission.stage-*")))

    def test_submission_rejects_empty_workbook_and_target_escape(self):
        manifest = self.submission_fixture(populated=False)
        with self.assertRaises(submission.SubmissionError):
            submission.preflight(manifest, self.root / "submission.json")
        manifest = self.submission_fixture()
        manifest["files"][0]["target"] = "../paper.pdf"
        with self.assertRaises(submission.SubmissionError):
            submission.preflight(manifest, self.root / "submission.json")

    def test_submission_refuses_existing_zip_before_creating_folder(self):
        manifest = self.submission_fixture()
        output = self.root / "final_submission"
        Path(str(output) + ".zip").write_bytes(b"existing")
        with self.assertRaises(submission.SubmissionError):
            submission.package(manifest, self.root / "submission.json", output, create_zip=True)
        self.assertFalse(output.exists())

    def test_submission_rejects_reserved_or_parent_file_targets(self):
        manifest = self.submission_fixture()
        manifest["files"][0]["target"] = "submission_manifest.json/content.pdf"
        with self.assertRaises(submission.SubmissionError):
            submission.preflight(manifest, self.root / "submission.json")
        manifest = self.submission_fixture()
        manifest["files"][0]["target"] = "results"
        manifest["files"][1]["target"] = "results/result.xlsx"
        with self.assertRaises(submission.SubmissionError):
            submission.preflight(manifest, self.root / "submission.json")

    def test_routing_map_has_no_universal_metric_thresholds(self):
        routing = json.loads((SKILL / "references" / "problem-algorithm-map.json").read_text(encoding="utf-8"))
        self.assertEqual(routing["_version"], "4.0")
        self.assertNotIn("quality_thresholds", routing)
        self.assertTrue(any("No universal" in rule for rule in routing["selection_rules"]))

    def test_maintained_scripts_have_no_canned_verdicts_or_fixed_workspace(self):
        forbidden = [
            r"D:\Codex",
            '"overall_score": 83',
            "五位审稿人一致同意Accept",
            "72→78→83",
        ]
        for name in MAINTAINED_SCRIPTS:
            path = SKILL / "scripts" / name
            self.assertTrue(path.is_file(), name)
            text = path.read_text(encoding="utf-8")
            for marker in forbidden:
                self.assertNotIn(marker, text, f"{name}: {marker}")

    def test_legacy_orchestrators_are_outside_executable_allow_list(self):
        skill_text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        scripts_section = skill_text.split("## Scripts", 1)[1].split("### Verification Boundaries", 1)[0]
        table = scripts_section.split("| Need | Preferred script |", 1)[1].split(
            "Read a script before modifying it.", 1
        )[0]
        for name in ("pipeline_manager.py", "gate_contracts.py", "quality_gate.py"):
            self.assertNotIn(name, table)
            self.assertIn(name, scripts_section)

    def test_docx_counted_replacement_preserves_source_and_math(self):
        from docx import Document
        from docx.oxml import OxmlElement

        source = self.root / "source.docx"
        output = self.root / "revised.docx"
        document = Document()
        paragraph = document.add_paragraph()
        paragraph.add_run("Alpha ")
        paragraph.add_run("Beta").bold = True
        math = OxmlElement("m:oMath")
        math_run = OxmlElement("m:r")
        math_text = OxmlElement("m:t")
        math_text.text = "x"
        math_run.append(math_text)
        math.append(math_run)
        paragraph._p.append(math)
        document.add_table(rows=1, cols=1).cell(0, 0).text = "Beta"
        document.save(source)
        before = source.read_bytes()

        contract = {
            "schema_version": 1,
            "replacements": [
                {"id": "cross-run", "old": "Alpha Beta", "new": "Gamma", "expected": 1, "scope": "body"},
                {"id": "table", "old": "Beta", "new": "Delta", "expected": 1, "scope": "body"},
            ],
        }
        report = editor.apply_replacements(source, contract, output)
        revised = Document(output)
        self.assertEqual(report["status"], "edited")
        self.assertEqual(revised.paragraphs[0].text, "Gamma")
        self.assertEqual(revised.tables[0].cell(0, 0).text, "Delta")
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(report["preservation"]["before"]["math_elements"], report["preservation"]["after"]["math_elements"])

    def test_docx_expected_count_failure_writes_no_output(self):
        from docx import Document

        source = self.root / "source.docx"
        output = self.root / "revised.docx"
        document = Document()
        document.add_paragraph("one occurrence")
        document.save(source)
        contract = {
            "schema_version": 1,
            "replacements": [
                {"id": "wrong-version", "old": "occurrence", "new": "change", "expected": 2, "scope": "body"}
            ],
        }
        with self.assertRaises(editor.EditContractError):
            editor.apply_replacements(source, contract, output)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
