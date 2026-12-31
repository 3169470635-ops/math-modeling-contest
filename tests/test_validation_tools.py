import csv, importlib.util, json, tempfile, unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
def load(name):
    spec = importlib.util.spec_from_file_location(name, SKILL / "scripts" / (name + ".py")); module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); return module
contract, solver, semantics = load("model_contract_check"), load("solver_claim_check"), load("audit_data_semantics")

class ValidationToolTests(unittest.TestCase):
    def setUp(self): self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root = Path(self.temp.name)
    def test_contract_passes_and_catches_violation(self):
        data = self.root / "solution.csv"; data.write_text("plot,year,area,sold,yield\nA,2024,5,8,8\nB,2024,4,6,8\n", encoding="utf-8")
        spec = {"data": {"path": str(data)}, "checks": [{"type":"nonempty"},{"type":"unique","columns":["plot","year"]},{"type":"column_bounds","column":"area","min":0},{"type":"group_sum","group_by":["year"],"column":"area","op":"<=","value":10},{"type":"row_relation","left_column":"sold","op":"<=","right_column":"yield"}]}
        self.assertEqual(contract.evaluate(spec)["status"], "passed")
        spec["checks"][3]["value"] = 8; self.assertEqual(contract.evaluate(spec)["status"], "failed")
    def test_time_limited_run_cannot_be_called_optimal(self):
        report = solver.assess({"solver":"CBC", "termination":"feasible_time_limit", "claimed_status":"optimal", "objective":1})
        self.assertEqual(report["status"], "failed")
        report = solver.assess({"solver":"CBC", "termination":"feasible_time_limit", "claimed_status":"feasible", "objective":1, "mip_gap":0.2})
        self.assertEqual(report["status"], "conditionally_verified")
    def test_solution_status_requires_incumbent_and_valid_numeric_fields(self):
        report = solver.assess({"solver":"CBC", "termination":"optimal", "claimed_status":"optimal"})
        self.assertEqual(report["status"], "failed")
        report = solver.assess({"solver":"CBC", "termination":"optimal", "claimed_status":"optimal", "objective":1, "runtime_seconds":-1})
        self.assertEqual(report["status"], "failed")
        report = solver.assess({"solver":"CBC", "termination":"optimal", "claimed_status":"optimal", "objective":1, "mip_gap":-0.1})
        self.assertEqual(report["status"], "failed")
    def test_bound_direction_and_timeout_without_incumbent(self):
        report = solver.assess({"solver":"CBC", "direction":"minimize", "termination":"feasible_time_limit", "claimed_status":"feasible", "objective":10, "best_bound":12, "mip_gap":0.2})
        self.assertEqual(report["status"], "failed")
        report = solver.assess({"solver":"CBC", "termination":"timeout_no_incumbent", "claimed_status":"unverified", "incumbent_available":False})
        self.assertEqual(report["status"], "conditionally_verified")
        report = solver.assess({"solver":"CBC", "termination":"timeout_no_incumbent", "claimed_status":"feasible", "incumbent_available":False})
        self.assertEqual(report["status"], "failed")
    def test_semantics_surfaces_ambiguity_without_repairing_data(self):
        path = self.root / "raw.csv"; path.write_text("id,value\n1,0\n1,unknown\n", encoding="utf-8")
        report = semantics.inspect(semantics.read_tables(path)["raw"], {})
        kinds = {flag["kind"] for flag in report["review_flags"]}
        self.assertIn("candidate_identifier", kinds); self.assertIn("mixed_representation", kinds)

if __name__ == "__main__": unittest.main()
