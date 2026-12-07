import json
import unittest

from backend.planner.conditional import plan_conditional
from backend.planner.process_parameters import parse_explicit, verify_model_binding
from backend.planner.scenarios import load_config
from backend.planner.types import PlannerRequest


class HoldDurationTests(unittest.TestCase):
    def setUp(self):
        self.specs = load_config("sample_hold_config")["parameters"]

    def test_natural_duration_aliases_and_conflicts(self):
        for text in ("样品静置5min", "样品静置5分钟后取出", "静置时长：300秒", "静置0.083333小时"):
            values, _ = parse_explicit(text, self.specs)
            self.assertIn("hold_seconds", values)
        values, _ = parse_explicit("样品静置5min", self.specs)
        self.assertEqual(values["hold_seconds"]["value"], 300)
        self.assertFalse(parse_explicit("静置时长：5mL", self.specs)[0])
        self.assertTrue(parse_explicit("静置5min；静置时长：5秒", self.specs)[1])
        self.assertFalse(parse_explicit("静置5min；静置时长：300秒", self.specs)[1])

    def test_model_conversion_is_checked_not_guessed(self):
        text = "样品静置5min"
        explicit, _ = parse_explicit(text, self.specs)
        binding = {"value": 300, "quote": text, "token": "5"}
        result = verify_model_binding("hold_seconds", binding, self.specs["hold_seconds"], text, explicit)
        self.assertEqual(result["value"], 300)
        with self.assertRaises(ValueError):
            verify_model_binding("hold_seconds", {**binding, "value": 5}, self.specs["hold_seconds"], text, explicit)

    def test_other_fields_keep_strict_unit_policy(self):
        spec = {"type": "number", "label": "加热时长", "unit": "秒"}
        with self.assertRaises(ValueError):
            verify_model_binding("heating", {"value": 300, "quote": "加热时长5min", "token": "5"}, spec, "加热时长5min", {})

    def test_ai_contract_with_minutes_and_missing_inputs(self):
        class Model:
            def generate(self, *args, **kwargs):
                return json.dumps({"parameters": {"hold_seconds": {"value": 300, "quote": "样品静置5min", "token": "5"}},
                                   "unresolved_requests": []}), {"runtime": "test_stub"}
        result = plan_conditional(PlannerRequest(scenario_id="sample_hold_config", knowledge_mode="demo",
                                 model_mode="deepseek", text="样品静置5min"), Model())
        self.assertEqual(result["workflow_definition"]["parameters"]["hold_seconds"]["value"], 300)
        self.assertEqual(result["status"], "needs_input")
        missing = {i.get("field") for i in result["issues"] if i["code"] == "MISSING_PROCESS_PARAMETER"}
        self.assertEqual(missing, {"sample_name", "target_location", "label_confirmed", "storage_mode"})
        self.assertFalse(any(i["code"] == "EXTRACTION_MODEL_ERROR" for i in result["issues"]))

    def test_verified_minutes_survive_redundant_model_conversion(self):
        from offline_plan_adapter import evaluate_plan
        from offline_eval import ROOT, read_json
        text = "样品定时静置；样品标识：S-01；静置位置：暂存点A；静置时长：5min；存放方式：遮光；样品标识已核对：是"
        for erroneous in ({"value": 5, "quote": "静置时长：5min", "token": "5"},
                          {"value": 300, "quote": "静置时长：5min", "token": "300"}):
            class Model:
                def generate(inner, messages, **kwargs):
                    prompt = json.loads(messages[1]["content"])
                    self.assertNotIn("hold_seconds", prompt["parameters"])
                    self.assertEqual(prompt["verified_parameters"]["hold_seconds"]["value"], 300)
                    return json.dumps({"parameters": {"hold_seconds": erroneous}, "unresolved_requests": []}), {"runtime": "test_stub"}
            result = plan_conditional(PlannerRequest(scenario_id="sample_hold_config", knowledge_mode="demo",
                                     model_mode="deepseek", text=text), Model())
            self.assertEqual(result["status"], "logical_pass", result["issues"])
            value = result["workflow_definition"]["parameters"]["hold_seconds"]
            self.assertEqual(value["value"], 300)
            self.assertEqual(value["quote"], "静置时长：5min")
            report = evaluate_plan(result, read_json(ROOT / "examples/offline-eval-suite.json"), policies=("local",))
            self.assertTrue(report["candidate_plan"]["validation"]["passed"])
            self.assertEqual(report["summary"]["local"]["passed"], 15)

    def test_conflicting_text_and_invalid_duration_still_fail(self):
        class EmptyModel:
            def generate(self, *args, **kwargs):
                return '{"parameters": {}, "unresolved_requests": []}', {}
        for text in ("静置时长：-5min", "静置时长：5min；静置时长：5秒"):
            result = plan_conditional(PlannerRequest(scenario_id="sample_hold_config", knowledge_mode="demo",
                                     model_mode="deepseek", text=text), EmptyModel())
            self.assertNotEqual(result["status"], "logical_pass")


if __name__ == "__main__":
    unittest.main()
