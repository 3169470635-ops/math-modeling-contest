import importlib.util
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "scripts" / "audit_figures.py"


class FigureIntegrationTests(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([sys.executable, str(WRAPPER), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")

    def test_import_has_no_working_directory_or_module_path_side_effects(self):
        cwd, paths = Path.cwd(), list(sys.path)
        spec = importlib.util.spec_from_file_location("figure_integration_test", WRAPPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(cwd, Path.cwd())
        self.assertEqual(paths, sys.path)

    def test_no_arguments_are_not_a_successful_audit(self):
        self.assertEqual(self.run_tool().returncode, 2)

    def test_unknown_command_rejected(self):
        self.assertEqual(self.run_tool("unknown").returncode, 2)

    def test_help_does_not_require_a_project(self):
        self.assertEqual(self.run_tool("--help").returncode, 0)

    def test_missing_pdf_is_not_passed(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(self.run_tool("text", str(Path(directory) / "absent.pdf")).returncode, 2)

    def test_invalid_pdf_is_not_passed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.pdf"
            path.write_bytes(b"not a PDF")
            self.assertEqual(self.run_tool("text", str(path)).returncode, 2)

    def test_upstream_source_self_test(self):
        result = self.run_tool("source", "--self-test")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_upstream_alignment_self_test(self):
        result = self.run_tool("alignment", "--self-test")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_upstream_collision_self_test(self):
        result = self.run_tool("collisions", "--self-test")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_license_and_reference_dependency_present(self):
        base = ROOT / "vendor" / "nature-skills"
        self.assertTrue((base / "LICENSE").is_file())
        self.assertTrue((base / "nature-shared" / "core" / "nature-results-discussion.md").is_file())
        self.assertTrue((base / "nature-figure" / "assets" / "figures4papers" / "THIRD_PARTY_NOTICES.md").is_file())

    def test_doctor_detects_real_dependencies(self):
        result = self.run_tool("doctor")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(json.loads(result.stdout)["ready"])

    def test_namespace_only_import_is_not_a_working_runtime(self):
        spec = importlib.util.spec_from_file_location("figure_integration_doctor_test", WRAPPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with mock.patch.object(module, "activate_runtime"), mock.patch.object(
            module.importlib, "import_module", return_value=SimpleNamespace()
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(module.doctor(), 2)
        self.assertFalse(json.loads(output.getvalue())["ready"])


if __name__ == "__main__":
    unittest.main()
