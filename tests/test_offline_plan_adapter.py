from copy import deepcopy
import unittest

from offline_eval import ROOT, read_json
from offline_plan_adapter import adapt_plan, evaluate_plan


def candidate():
    workflow = read_json(ROOT / "knowledge/planner_scenarios/sample_hold.json")
    workflow["parameters"] = {k: {"value": v} for k, v in {
        "sample_name": "sample_001", "target_location": "station_A",
        "hold_seconds": 3, "storage_mode": "常规", "label_confirmed": True}.items()}
    operations = {o["id"]: o for o in read_json(ROOT / "data/meta-operations.json")["meta_operations"]}
    for node in workflow["nodes"]:
        node["arguments"] = deepcopy(node.get("input_bindings", {}))
        if node.get("operation_id"):
            node["operation_version"] = operations[node["operation_id"]]["version"]
    return {"status": "logical_pass", "plan_id": "fixture_not_ai_generated", "workflow_definition": workflow}


class PlanAdapterTest(unittest.TestCase):
    def setUp(self):
        self.suite = read_json(ROOT / "examples/offline-eval-suite.json")
        self.plan = candidate()

    def codes(self):
        return {i["code"] for i in adapt_plan(self.plan, self.suite["profiles"]["hold"])[1]}

    def test_original_preserved_and_closed_loop(self):
        original = deepcopy(self.plan)
        report = evaluate_plan(self.plan, self.suite, case_id="hold_target_occupied_after_pick")
        self.assertTrue(report["candidate_plan"]["validation"]["passed"])
        self.assertEqual(report["candidate_plan"]["original"], original)
        self.assertEqual(self.plan, original)
        local = next(r for r in report["runs"] if r["policy"] == "local")
        self.assertEqual(local["outcome"], "completed")
        self.assertIn("pick", local["revisions"][0]["preserved"])

    def test_deleted_and_reordered_steps_rejected(self):
        self.plan["workflow_definition"]["nodes"][1]["next"] = "release"
        self.assertIn("ORDER_OR_COVERAGE_INVALID", self.codes())
        self.plan["workflow_definition"]["nodes"].pop(2)
        self.assertIn("MISSING_REQUIRED_STEP", self.codes())

    def test_missing_and_invalid_parameters(self):
        params = self.plan["workflow_definition"]["parameters"]
        del params["target_location"]
        params["hold_seconds"] = {"value": -3}
        self.assertTrue({"MISSING_PARAMETER", "INVALID_PARAMETER"} <= self.codes())

    def test_unknown_operation_and_binding_rejected(self):
        pick = self.plan["workflow_definition"]["nodes"][1]
        pick["operation_id"] = "fake.operation"
        pick["arguments"]["object_id"] = {"value": "wrong_sample"}
        self.assertTrue({"OPERATION_MISMATCH", "UNKNOWN_OR_DISABLED_OPERATION", "BINDING_MISMATCH"} <= self.codes())

    def test_rejected_plan_never_dispatches(self):
        self.plan["status"] = "needs_input"
        report = evaluate_plan(self.plan, self.suite)
        self.assertFalse(report["candidate_plan"]["validation"]["passed"])
        self.assertFalse(any(r["trace"] for r in report["runs"]))

    def test_linear_and_branching_not_silently_completed(self):
        self.assertTrue(adapt_plan({"steps": []}, self.suite["profiles"]["hold"])[1])
        self.plan["workflow_definition"]["nodes"][1]["on_pass"] = "move"
        self.assertIn("UNSUPPORTED_BRANCH", self.codes())

    def test_real_planner_contract(self):
        from backend.planner.service import planner_service
        from backend.planner.types import PlannerRequest
        result = planner_service.plan(PlannerRequest(
            scenario_id="sample_hold_config", knowledge_mode="demo", model_mode="deterministic",
            text="样品定时静置；样品标识：S-01；静置位置：暂存点A；静置时长：3秒；存放方式：遮光；样品标识已核对：是"
        )).model_dump(mode="json")
        self.assertEqual(result["status"], "logical_pass")
        report = evaluate_plan({"planner_result": result}, self.suite)
        self.assertTrue(report["candidate_plan"]["validation"]["passed"], report["candidate_plan"]["validation"])
        self.assertEqual(report["summary"]["local"]["passed"], 15)


if __name__ == "__main__":
    unittest.main()
