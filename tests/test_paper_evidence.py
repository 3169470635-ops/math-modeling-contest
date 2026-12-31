import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import review_paper as paper_review
import paper_readiness
import gate_contracts


class PaperEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Path(self.temp.name)
        (self.ws / "paper").mkdir()
        self.paper = self.ws / "paper/draft.md"
        self.paper.write_text("Cost is 2.40 units.\n", encoding="utf-8")
        self.source = self.ws / "result.json"
        self.source.write_text('{"cost": 2.4}', encoding="utf-8")
        self.mapping_path = self.ws / "paper/evidence.json"
        self.mapping = {"schema_version": 1, "paper_sha256": paper_review.digest(self.paper),
                        "sources": {"run": {"path": "../result.json", "sha256": paper_review.digest(self.source)}},
                        "questions": [{"id": "Q7", "request": "Report cost", "answer_quote": "Cost is 2.40 units."}],
                        "claims": [{"id": "C1", "question_id": "Q7", "quote": "Cost is 2.40 units.",
                                    "evidence": [{"source": "run", "locator": "/cost"}],
                                    "numbers": [{"source": "run", "pointer": "/cost", "display": "2.40", "unit": "units"}]}]}
        self.save_map()

    def save_map(self):
        self.mapping_path.write_text(json.dumps(self.mapping), encoding="utf-8")

    def evaluate(self):
        self.save_map()
        return paper_review.review(self.paper, self.mapping_path)

    def codes(self, result):
        return {item["code"] for item in result["issues"]}

    def create_decisions(self):
        report = self.ws / "paper/substantive-review.md"
        report.write_text("Fixture of a recorded review, not a real paper-quality certificate.", encoding="utf-8")
        # Minimal PDF is a fixture; only binding, not appearance, is being tested.
        pdf = self.ws / "paper/final.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        reviews = []
        for layer in sorted(paper_readiness.LAYERS):
            artifact = pdf if layer == "render" else report
            reviews.append({"layer": layer, "status": "passed", "reviewer": "test fixture role",
                            "rationale": "Recorded review fixture with no open issues",
                            "artifacts": [{"path": str(artifact.relative_to(self.ws)), "sha256": paper_review.digest(artifact)}],
                            "findings": []})
        self.decisions = {"paper_sha256": paper_review.digest(self.paper),
                          "evidence_sha256": paper_review.digest(self.mapping_path), "reviews": reviews}
        self.decisions_path = self.ws / "paper/review_decisions.json"
        self.save_decisions()
        (self.ws / "paper/review_request.json").write_text(json.dumps({
            "paper": "paper/draft.md", "evidence": "paper/evidence.json", "decisions": "paper/review_decisions.json"
        }), encoding="utf-8")

    def save_decisions(self):
        self.decisions_path.write_text(json.dumps(self.decisions), encoding="utf-8")

    def test_short_evidenced_answer_passes_preflight_but_not_final_approval(self):
        result = self.evaluate()
        self.assertTrue(result["checks_passed"])
        self.assertFalse(result["final_assembly_allowed"])
        self.assertEqual(result["question_ids"], ["Q7"])

    def test_absent_evidence_is_not_reviewed(self):
        result = paper_review.review(self.paper)
        self.assertEqual(result["status"], "needs_evidence")
        self.assertFalse(result["checks_passed"])

    def test_empty_paper_fails(self):
        self.paper.write_text("", encoding="utf-8")
        self.assertFalse(self.evaluate()["checks_passed"])

    def test_stale_paper_fails_even_if_old_quote_remains(self):
        self.paper.write_text("Cost is 2.40 units. Added unreviewed claim.", encoding="utf-8")
        self.assertIn("STALE_PAPER", self.codes(self.evaluate()))

    def test_stale_source_fails(self):
        self.source.write_text('{"cost": 9.1}', encoding="utf-8")
        self.assertIn("STALE_SOURCE", self.codes(self.evaluate()))

    def test_current_source_with_wrong_number_fails(self):
        self.source.write_text('{"cost": 9.1}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        self.assertIn("NUMBER_MISMATCH", self.codes(self.evaluate()))

    def test_missing_source_fails(self):
        self.source.unlink()
        self.assertIn("SOURCE_INPUT", self.codes(self.evaluate()))

    def test_declared_but_unanswered_question_fails(self):
        self.mapping["questions"].append({"id": "Q8", "request": "Explain uncertainty", "answer_quote": ""})
        self.assertIn("UNANSWERED", self.codes(self.evaluate()))
        self.assertIn("NO_CLAIM", self.codes(self.evaluate()))

    def test_duplicate_ids_fail(self):
        self.mapping["claims"].append(copy.deepcopy(self.mapping["claims"][0]))
        self.assertIn("INVALID_INPUT", self.codes(self.evaluate()))

    def test_changed_quotation_fails(self):
        self.mapping["claims"][0]["quote"] = "Cost is 1.00 units."
        self.assertIn("QUOTE_NOT_FOUND", self.codes(self.evaluate()))

    def test_unreferenced_claim_fails(self):
        self.mapping["claims"][0]["evidence"] = []
        self.assertIn("NO_SUPPORT", self.codes(self.evaluate()))

    def test_bad_json_pointer_fails(self):
        self.mapping["claims"][0]["numbers"][0]["pointer"] = "/missing"
        self.assertIn("NUMBER_INPUT", self.codes(self.evaluate()))

    def test_escaped_pointer_and_explicit_conversion(self):
        self.source.write_text('{"a/b": {"~key": [2400]}}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        self.mapping["claims"][0]["numbers"][0].update(pointer="/a~1b/~0key/0", scale=0.001)
        self.assertTrue(self.evaluate()["checks_passed"])

    def test_negative_list_index_is_rejected(self):
        with self.assertRaises(ValueError):
            paper_review.pointer_value([2], "/-1")

    def test_nonfinite_json_is_rejected(self):
        self.source.write_text('{"cost": NaN}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        self.assertIn("NUMBER_INPUT", self.codes(self.evaluate()))

    def test_boolean_is_not_a_number(self):
        self.source.write_text('{"cost": true}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        self.assertIn("NUMBER_INPUT", self.codes(self.evaluate()))

    def test_display_must_be_in_actual_quote(self):
        self.mapping["claims"][0]["numbers"][0]["display"] = "2.400"
        self.assertIn("NUMBER_NOT_IN_QUOTE", self.codes(self.evaluate()))

    def test_input_cannot_be_report_output(self):
        before = self.source.read_bytes()
        with self.assertRaises(ValueError):
            paper_review.emit(self.evaluate(), self.source)
        self.assertEqual(before, self.source.read_bytes())

    def test_failed_paper_read_still_protects_evidence_and_sources(self):
        for unreadable in (False, True):
            with self.subTest(missing=unreadable):
                self.paper.write_text("", encoding="utf-8")
                if unreadable:
                    self.paper.unlink()
                result = paper_review.review(self.paper, self.mapping_path)
                self.assertFalse(result["checks_passed"])
                for target in (self.mapping_path, self.source):
                    before = target.read_bytes()
                    with self.assertRaises(ValueError):
                        paper_review.emit(result, target)
                    self.assertEqual(before, target.read_bytes())

    def test_invalid_map_is_not_overwritten_by_report(self):
        self.mapping_path.write_text("invalid json", encoding="utf-8")
        result = paper_review.review(self.paper, self.mapping_path)
        with self.assertRaises(ValueError):
            paper_review.emit(result, self.mapping_path)
        self.assertEqual(self.mapping_path.read_text(), "invalid json")

    def test_readiness_cli_binds_every_delivered_file(self):
        self.create_decisions()
        path = self.ws / "renamed.pdf"
        path.write_bytes((self.ws / "paper/final.pdf").read_bytes())
        cmd = [sys.executable, str(ROOT / "scripts/paper_readiness.py"), str(self.ws)]
        self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
        cmd.extend(["--deliverable", "paper/final.pdf", "--deliverable", path.name])
        result = subprocess.run(cmd, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        path.write_bytes(b"changed after review")
        result = subprocess.run(cmd, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(json.loads(result.stdout)["gate_passed"])

    def test_number_before_sentence_punctuation(self):
        for suffix in (".", ", under the stated conditions."):
            quote = "Cost in units is 2.40" + suffix
            self.paper.write_text(quote, encoding="utf-8")
            self.mapping["paper_sha256"] = paper_review.digest(self.paper)
            self.mapping["questions"][0]["answer_quote"] = quote
            self.mapping["claims"][0]["quote"] = quote
            self.assertTrue(self.evaluate()["checks_passed"])

    def test_number_substrings_do_not_pass(self):
        for shown in ("-2.40", "\u22122.40", "+2.40", "2.40e3", "2.40E-3", "12.40", "2.400"):
            with self.subTest(shown=shown):
                quote = f"Cost is {shown} units."
                self.paper.write_text(quote, encoding="utf-8")
                self.mapping["paper_sha256"] = paper_review.digest(self.paper)
                self.mapping["questions"][0]["answer_quote"] = quote
                self.mapping["claims"][0]["quote"] = quote
                self.assertIn("NUMBER_NOT_IN_QUOTE", self.codes(self.evaluate()))

    def test_complete_signed_and_grouped_numbers_pass(self):
        for shown, raw in (("-2.40", -2.4), ("+2.40", 2.4), ("2,400.00", 2400)):
            with self.subTest(shown=shown):
                quote = f"Cost is {shown} units."
                self.paper.write_text(quote, encoding="utf-8")
                self.source.write_text(json.dumps({"cost": raw}), encoding="utf-8")
                self.mapping["paper_sha256"] = paper_review.digest(self.paper)
                self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
                self.mapping["questions"][0]["answer_quote"] = quote
                self.mapping["claims"][0]["quote"] = quote
                self.mapping["claims"][0]["numbers"][0]["display"] = shown
                self.assertTrue(self.evaluate()["checks_passed"])

    def test_scientific_exponent_is_not_a_standalone_result(self):
        for shown, display, raw in (("1e2", "2", 2), ("1e-3", "-3", -3), ("1E+2", "+2", 2)):
            with self.subTest(shown=shown):
                quote = f"Cost is {shown} units."
                self.paper.write_text(quote, encoding="utf-8")
                self.source.write_text(json.dumps({"cost": raw}), encoding="utf-8")
                self.mapping["paper_sha256"] = paper_review.digest(self.paper)
                self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
                self.mapping["questions"][0]["answer_quote"] = quote
                self.mapping["claims"][0]["quote"] = quote
                self.mapping["claims"][0]["numbers"][0]["display"] = display
                self.assertIn("NUMBER_NOT_IN_QUOTE", self.codes(self.evaluate()))

    def test_preflight_does_not_write_files(self):
        before = {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()}
        paper_review.review(self.paper, self.mapping_path)
        self.assertEqual(before, {p: p.read_bytes() for p in self.ws.rglob("*") if p.is_file()})

    def test_file_inventory_alone_never_opens_g6(self):
        (self.ws / "integrity_gate.md").write_text("FAILED", encoding="utf-8")
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_current_records_are_validated_not_semantically_certified(self):
        self.create_decisions()
        self.assertTrue(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_failed_review_blocks_g6(self):
        self.create_decisions()
        self.decisions["reviews"][0]["status"] = "needs_fix"
        self.save_decisions()
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_stale_review_blocks_g6(self):
        self.create_decisions()
        self.decisions["paper_sha256"] = "old"
        self.save_decisions()
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_changed_render_blocks_g6(self):
        self.create_decisions()
        (self.ws / "paper/final.pdf").write_bytes(b"changed")
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_open_blocker_overrides_passed_label(self):
        self.create_decisions()
        self.decisions["reviews"][0]["findings"] = [{"id": "B1", "severity": "blocking", "status": "open",
            "location": "equation 1", "evidence": "units disagree", "verification": "not repaired"}]
        self.save_decisions()
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_g6_cli_contract_records_blocked_result_without_inputs(self):
        result = gate_contracts.run_g6_audit_enhanced(self.ws)
        self.assertFalse(result["gate_passed"])
        self.assertFalse(json.loads((self.ws / "paper/gate_g6_status.json").read_text())["final_assembly_allowed"])

    def test_g6_receipt_cannot_overwrite_review_decisions(self):
        self.create_decisions()
        collision = self.ws / "paper/gate_g6_status.json"
        collision.write_bytes(self.decisions_path.read_bytes())
        request = self.ws / "paper/review_request.json"
        data = json.loads(request.read_text())
        data["decisions"] = "paper/gate_g6_status.json"
        request.write_text(json.dumps(data), encoding="utf-8")
        before = collision.read_bytes()
        self.assertFalse(gate_contracts.run_g6_audit_enhanced(self.ws)["gate_passed"])
        self.assertEqual(before, collision.read_bytes())

    def test_incomplete_request_still_protects_every_supplied_input(self):
        collision = self.ws / "paper/gate_g6_status.json"
        request = self.ws / "paper/review_request.json"
        for field in ("paper", "evidence", "decisions"):
            with self.subTest(field=field):
                collision.write_text("User input that is not a receipt", encoding="utf-8")
                request.write_text(json.dumps({field: "paper/gate_g6_status.json"}), encoding="utf-8")
                before = collision.read_bytes()
                self.assertFalse(gate_contracts.run_g6_audit_enhanced(self.ws)["gate_passed"])
                self.assertEqual(before, collision.read_bytes())

    def test_duplicate_review_layers_fail(self):
        self.create_decisions()
        self.decisions["reviews"][1] = copy.deepcopy(self.decisions["reviews"][0])
        self.save_decisions()
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_stale_review_cannot_overwrite_its_artifact(self):
        self.create_decisions()
        collision = self.ws / "paper/gate_g6_status.json"
        collision.write_text("Real review evidence", encoding="utf-8")
        self.decisions["paper_sha256"] = "old"
        self.decisions["reviews"][-1]["artifacts"].append({
            "path": "paper/gate_g6_status.json", "sha256": paper_review.digest(collision)})
        self.save_decisions()
        before = collision.read_bytes()
        self.assertFalse(gate_contracts.run_g6_audit_enhanced(self.ws)["gate_passed"])
        self.assertEqual(before, collision.read_bytes())

    def test_open_advisory_requires_warning_decision(self):
        self.create_decisions()
        layer = self.decisions["reviews"][0]
        layer["findings"] = [{"id": "A1", "severity": "advisory", "status": "open",
            "location": "limitations", "evidence": "external validity untested", "verification": "disclosed limit"}]
        self.save_decisions()
        self.assertFalse(paper_readiness.evaluate(self.ws)["gate_passed"])
        layer["status"] = "passed_with_warnings"
        self.save_decisions()
        self.assertTrue(paper_readiness.evaluate(self.ws)["gate_passed"])

    def test_rereview_cannot_claim_improvement_by_removing_scope(self):
        self.mapping["questions"].append({"id": "Q8", "request": "Explain risk", "answer_quote": ""})
        previous = self.ws / "previous.json"
        previous.write_text(json.dumps(self.evaluate()), encoding="utf-8")
        self.mapping["questions"].pop()
        self.save_map()
        result = subprocess.run([sys.executable, str(ROOT / "scripts/rereview.py"), str(self.paper),
            "--evidence", str(self.mapping_path), "--previous", str(previous)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(json.loads(result.stdout)["comparison"]["coverage_changed"])

    def test_rereview_unchanged_bad_number_stays_open(self):
        self.source.write_text('{"cost": 9.1}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        previous = self.ws / "previous.json"
        previous.write_text(json.dumps(self.evaluate()), encoding="utf-8")
        result = subprocess.run([sys.executable, str(ROOT / "scripts/rereview.py"), str(self.paper),
            "--evidence", str(self.mapping_path), "--previous", str(previous)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        payload = json.loads(result.stdout)
        self.assertIn("NUMBER_MISMATCH:C1/0", payload["comparison"]["remaining"])
        self.assertNotIn("overall_score", payload)

    def run_rereview(self, previous):
        return subprocess.run([sys.executable, str(ROOT / "scripts/rereview.py"), str(self.paper),
            "--evidence", str(self.mapping_path), "--previous", str(previous)], capture_output=True, text=True)

    def test_rereview_cannot_drop_numeric_checks_with_same_claim_ids(self):
        self.source.write_text('{"cost": 9.1}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        previous = self.ws / "previous.json"
        previous.write_text(json.dumps(self.evaluate()), encoding="utf-8")
        self.mapping["claims"][0]["numbers"] = []
        self.save_map()
        result = self.run_rereview(previous)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(json.loads(result.stdout)["comparison"]["coverage_changed"])

    def test_rereview_actual_number_correction_preserves_scope(self):
        self.source.write_text('{"cost": 9.1}', encoding="utf-8")
        self.mapping["sources"]["run"]["sha256"] = paper_review.digest(self.source)
        previous = self.ws / "previous.json"
        previous.write_text(json.dumps(self.evaluate()), encoding="utf-8")
        quote = "Cost is 9.10 units."
        self.paper.write_text(quote, encoding="utf-8")
        self.mapping["paper_sha256"] = paper_review.digest(self.paper)
        self.mapping["questions"][0]["answer_quote"] = quote
        self.mapping["claims"][0]["quote"] = quote
        self.mapping["claims"][0]["numbers"][0]["display"] = "9.10"
        self.save_map()
        result = self.run_rereview(previous)
        self.assertEqual(result.returncode, 0)
        self.assertFalse(json.loads(result.stdout)["comparison"]["coverage_changed"])

    def test_rereview_changed_evidence_locator_requires_review(self):
        previous = self.ws / "previous.json"
        previous.write_text(json.dumps(self.evaluate()), encoding="utf-8")
        self.mapping["claims"][0]["evidence"][0]["locator"] = "/other"
        self.save_map()
        result = self.run_rereview(previous)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(json.loads(result.stdout)["comparison"]["coverage_changed"])

    def test_old_report_without_numeric_coverage_cannot_pass_rereview(self):
        previous = self.ws / "previous.json"
        baseline = self.evaluate()
        del baseline["number_scope"]
        previous.write_text(json.dumps(baseline), encoding="utf-8")
        self.assertEqual(self.run_rereview(previous).returncode, 2)


if __name__ == "__main__":
    unittest.main()
