from copy import deepcopy
import json
import unittest

from fastapi import HTTPException
from pydantic import ValidationError

from backend.offline_evaluation import EvaluationRequest, run_evaluation
from offline_eval import ROOT, read_json


class EvaluationApiTest(unittest.TestCase):
    def setUp(self):
        self.plan = read_json(ROOT / "examples/offline-native-planner-result.json")

    def run_plan(self, **kwargs):
        return run_evaluation(EvaluationRequest(payload={"planner_result": self.plan}, **kwargs))

    def test_native_plan_returns_same_report_as_cli(self):
        from offline_plan_adapter import evaluate_plan
        original = deepcopy(self.plan)
        report = self.run_plan()
        expected = evaluate_plan({"planner_result": self.plan}, read_json(ROOT / "examples/offline-eval-suite.json"))
        self.assertEqual(report, expected)
        self.assertEqual(len(report["runs"]), 45)
        self.assertTrue(report["simulation_only"])
        self.assertEqual(self.plan, original)
        json.dumps(report, allow_nan=False)

    def test_invalid_parameters_return_report_without_dispatch(self):
        del self.plan["workflow_definition"]["parameters"]["sample_name"]
        report = self.run_plan()
        self.assertFalse(report["candidate_plan"]["validation"]["passed"])
        self.assertTrue(all(not r["trace"] for r in report["runs"]))

    def test_unknown_scenario_is_not_replaced_with_demo(self):
        self.plan["workflow_definition"]["scenario_id"] = "unknown_instrument"
        with self.assertRaises(HTTPException) as context:
            self.run_plan()
        self.assertEqual(context.exception.status_code, 422)

    def test_malformed_request_is_controlled_error(self):
        self.plan["workflow_definition"]["nodes"] = None
        self.assertFalse(self.run_plan()["candidate_plan"]["validation"]["passed"])
        with self.assertRaises(HTTPException):
            run_evaluation(EvaluationRequest(payload={"planner_result": []}))
        with self.assertRaises(ValidationError):
            EvaluationRequest(payload={}, policy="execute_device")

    def test_policy_selection(self):
        report = self.run_plan(policy="local")
        self.assertEqual(len(report["runs"]), 15)
        self.assertEqual(set(report["summary"]), {"local"})

    def test_route_registered_and_payload_bounded(self):
        from backend.server import app
        self.assertTrue(any(r.path == "/api/offline-evaluation/run" and "POST" in r.methods for r in app.routes))
        with self.assertRaises(HTTPException) as context:
            run_evaluation(EvaluationRequest(payload={"text": "x" * 512001}))
        self.assertEqual(context.exception.status_code, 413)



if __name__ == "__main__":
    unittest.main()
