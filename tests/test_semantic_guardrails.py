"""Behavioral regressions: text heuristics cannot certify mathematical depth."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape


SKILL = Path(__file__).resolve().parents[1]


def load_script(name):
    spec = importlib.util.spec_from_file_location(
        "semantic_guardrails_" + name, SKILL / "scripts" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


verify = load_script("verify_solution")
gates = load_script("quality_gate")

# Matches all six legacy depth patterns, but substituting x=0 cannot give 1=2.
WRONG_DERIVATION = (
    "\u5efa\u7acb\u6a21\u578b\u3002\u5176\u4e2d x=0\u3002"
    "\u5047\u8bbe x=0\u3002\u7b26\u53f7\u8868\uff1ax \u4e3a\u53d8\u91cf\u3002"
    "(1) x+1=1\u3002\u4ee3\u5165\u53ef\u5f97 1=2\u3002"
    "\u63a8\u5bfc\u8ba1\u7b97\u6574\u7406\u5316\u7b80\u5c55\u5f00\u3002"
)
NEGATED_DISCUSSION = (
    "No sensitivity analysis was performed. No physical meaning is explained. "
    "Nothing indicates a reasonable interpretation. No baseline comparison exists. "
    "Q1 and Q2 were not checked for consistency. No confidence interval or "
    "uncertainty estimate was computed."
)
NEGATED_CHINESE = (
    "\u672a\u5efa\u7acb\u6a21\u578b\uff0c\u672a\u5047\u8bbe x\uff0c"
    "\u672a\u4ee3\u5165\u63a8\u5bfc\uff0c\u672a\u5217\u7b26\u53f7\u8868\u3002"
    "\u65e0\u654f\u611f\u6027\u5206\u6790\uff0c\u65e0\u5b9e\u9645\u610f\u4e49\uff0c"
    "\u65e0\u57fa\u7ebf\u5bf9\u6bd4\uff0cQ1/Q2 \u65e0\u4e00\u81f4\u6027\u68c0\u9a8c\uff0c"
    "\u65e0\u7f6e\u4fe1\u533a\u95f4\u3002"
)


class SemanticGuardrailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.report = self.workspace / "robustness" / "Q1" / "q1_robustness_report.md"

    def cli(self, script, *args):
        return subprocess.run(
            [sys.executable, "-B", str(SKILL / "scripts" / script), *map(str, args)],
            cwd=self.root, env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                    PYTHONDONTWRITEBYTECODE="1"),
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )

    def snapshot(self):
        return {
            str(path.relative_to(self.root)): (
                path.read_bytes() if path.is_file() else None, path.stat().st_mtime_ns
            )
            for path in self.root.rglob("*")
        }

    def make_docx(self, text):
        path = self.root / "paper.docx"
        paragraphs = "".join("<w:p><w:r><w:t>" + escape(line) + "</w:t></w:r></w:p>"
                             for line in text.splitlines())
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("[Content_Types].xml", (
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Override PartName="/word/document.xml" '
                'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                '</Types>'
            ))
            archive.writestr("_rels/.rels", (
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
                'Target="word/document.xml"/></Relationships>'
            ))
            archive.writestr("word/document.xml", (
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body>' + paragraphs + '</w:body></w:document>'
            ))
        return path

    def assert_unreviewed_depth(self, text):
        result = verify.check_depth(text)
        self.assertIs(result["passed"], False)
        self.assertNotIn(result["level"], ("L1", "L2", "L3", "L4"))
        self.assertEqual(result["status"], "unreviewed")
        self.assertTrue(result["issues"])

    def test_all_depth_keywords_with_false_derivation_cannot_pass(self):
        self.assert_unreviewed_depth(WRONG_DERIVATION)

    def test_negations_and_empty_text_are_not_depth_evidence(self):
        for text in (NEGATED_CHINESE, NEGATED_DISCUSSION, "", "   "):
            with self.subTest(text=text):
                self.assert_unreviewed_depth(text)

    def test_correct_looking_derivation_is_still_unreviewed(self):
        self.assert_unreviewed_depth(WRONG_DERIVATION.replace("1=2", "1=1"))

    def test_negated_discussion_requires_evidence_review(self):
        for text in (NEGATED_DISCUSSION, NEGATED_CHINESE):
            with self.subTest(text=text):
                result = gates.g5_discussion_gate(text)
                self.assertIsInstance(result, tuple)
                self.assertEqual(len(result), 3)
                passed, hints, issues = result
                self.assertIs(passed, False)
                self.assertIsInstance(hints, dict)
                self.assertTrue(all(isinstance(value, list) for value in hints.values()))
                self.assertIsInstance(issues, list)
                self.assertIn("evidence review required", " ".join(issues).lower())

    def test_all_discussion_keywords_cannot_certify_false_derivation(self):
        text = WRONG_DERIVATION + "\n" + " ".join(
            keyword for keywords in gates.DIMENSION_KEYWORDS.values() for keyword in keywords
        )
        passed, hints, issues = gates.g5_discussion_gate(text)
        self.assertIs(passed, False)
        self.assertEqual(set(hints), set(gates.DIMENSION_KEYWORDS))
        self.assertIn("unverified", " ".join(issues).lower())

    def test_empty_discussion_cannot_pass(self):
        passed, hints, issues = gates.g5_discussion_gate("")
        self.assertIs(passed, False)
        self.assertEqual(hints, {})
        self.assertTrue(issues)

    def test_depth_cli_is_read_only_for_inline_and_file_inputs(self):
        source = self.root / "model.md"
        source.write_text(WRONG_DERIVATION, encoding="utf-8")
        for value in (WRONG_DERIVATION, source, ""):
            with self.subTest(value=value):
                before = self.snapshot()
                result = self.cli("verify_solution.py", "--workspace", self.workspace,
                                  "--depth-check", value)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("UNREVIEWED", result.stdout)
                self.assertNotIn("PASS", result.stdout)
                self.assertEqual(self.snapshot(), before)
                self.assertFalse(self.workspace.exists())

    def test_depth_cli_preserves_existing_report_even_as_input(self):
        self.report.parent.mkdir(parents=True)
        self.report.write_text("Reviewed experiment evidence\n" + WRONG_DERIVATION,
                               encoding="utf-8")
        for value in (WRONG_DERIVATION, self.report):
            with self.subTest(value=value):
                before = self.snapshot()
                result = self.cli("verify_solution.py", "--workspace", self.workspace,
                                  "--depth-check", value)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertEqual(self.snapshot(), before)

    def test_generation_is_explicitly_an_unexecuted_template(self):
        result = self.cli("verify_solution.py", "--workspace", self.workspace)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = self.report.read_text(encoding="utf-8")
        self.assertIn("TEMPLATE", report)
        self.assertIn("Status: pending_execution", report)
        self.assertIn("No checks have been executed", report)
        self.assertIn("not verification evidence", report)
        self.assertIn("Template", result.stdout)

    def test_generation_preserves_existing_reports_and_templates(self):
        first = self.cli("verify_solution.py", "--workspace", self.workspace)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        for content in (self.report.read_bytes(), b"Reviewed evidence\r\n", b""):
            with self.subTest(content=content[:40]):
                self.report.write_bytes(content)
                before = self.snapshot()
                result = self.cli("verify_solution.py", "--workspace", self.workspace,
                                  "--model-type", "optimization")
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("preserved", result.stdout.lower())

    def test_missing_content_file_and_directory_fail(self):
        for path in (self.root / "missing.docx", self.root):
            with self.subTest(path=path):
                passed, message = gates.gate_content_depth(path)
                self.assertIs(passed, False)
                self.assertIn("not found", message.lower())
                result = self.cli("quality_gate.py", "depth", "--docx-path", path)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_short_and_padded_papers_are_both_unreviewed(self):
        headings = ("\u95ee\u9898\u91cd\u8ff0", "\u95ee\u9898\u5206\u6790",
                    "\u6570\u636e\u9884\u5904\u7406", "\u56db\u3001",
                    "\u4e94\u3001", "\u516d\u3001", "\u4e03\u3001")
        padded = "\n".join(heading + "\n" + (WRONG_DERIVATION + "\n") * 50
                           for heading in headings)
        for text in ("A short report.", padded):
            with self.subTest(length=len(text)):
                path = self.make_docx(text)
                before = self.snapshot()
                passed, message = gates.gate_content_depth(path)
                self.assertIs(passed, False)
                self.assertIn("semantic review NOT performed", message)
                self.assertNotIn("too short", message.lower())
                self.assertNotIn("PASSED", message)
                result = self.cli("quality_gate.py", "depth", "--docx-path", path)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("semantic review NOT performed", result.stdout)
                self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
