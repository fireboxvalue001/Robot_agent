from copy import deepcopy
import unittest

from offline_eval import ROOT, read_json
from offline_experiment import digest, ratio, summarize
from offline_plan_adapter import evaluate_plan


class ExperimentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = read_json(ROOT / "examples/offline-native-planner-result.json")
        cls.suite = read_json(ROOT / "examples/offline-eval-suite.json")
        cls.report = evaluate_plan(cls.payload, cls.suite)

    def test_negative_gate_checks_specific_faults_and_never_dispatches(self):
        checks = self.report["experiment"]["negative_controls"]
        self.assertTrue(checks["baseline_accepted"])
        self.assertTrue(checks["original_unchanged"])
        self.assertTrue(checks["all_passed"])
        self.assertEqual((checks["passed"], checks["total"]), (3, 3))
        self.assertEqual(len({c["input_sha256"] for c in checks["tests"]}), 3)
        for test in checks["tests"]:
            self.assertIn(test["expected_code"], test["actual_codes"])
            self.assertEqual(test["dispatches"], 0)

    def test_inputs_and_model_metadata_preserved(self):
        original = deepcopy(self.payload)
        report = evaluate_plan(self.payload, self.suite)
        self.assertEqual(self.payload, original)
        self.assertEqual(report["candidate_plan"]["original"], original)
        provenance = report["experiment"]["provenance"]
        self.assertEqual(provenance["suite_sha256"], digest(self.suite))
        self.assertEqual(provenance["suite"], self.suite)
        self.assertEqual(provenance["model_calls_during_evaluation"], 0)
        self.assertEqual(provenance["plan_generation"], original["generation"])

    def test_rates_have_explicit_correct_denominators(self):
        rows = {r["policy"]: r for r in self.report["experiment"]["policies"]}
        self.assertEqual(rows["fixed"]["completion_rate"], ratio(5, 15))
        self.assertEqual(rows["local"]["completion_rate"], ratio(10, 15))
        self.assertEqual(rows["local"]["correct_stop_rate"], ratio(5, 5))
        self.assertEqual(rows["local"]["recovery_rate"], ratio(5, 5))
        self.assertEqual(rows["fixed"]["recovery_rate"], ratio(0, 5))
        self.assertEqual(rows["local"]["expectation_rate"], ratio(15, 15))

    def test_repair_categories_are_not_conflated(self):
        rows = {(r["policy"], r["case_id"]): r for r in self.report["experiment"]["cases"]}
        wait = rows["local", "hold_target_occupied_after_pick"]
        self.assertGreater(wait["wait_revisions"], 0)
        self.assertEqual(wait["retry_revisions"], 0)
        retry = rows["local", "hold_release_no_effect"]
        self.assertEqual(retry["retry_revisions"], 1)
        self.assertEqual(retry["repeat_dispatches"], 1)
        repair = rows["local", "hold_return_source"]
        self.assertEqual(repair["insertion_revisions"], 1)
        self.assertEqual(repair["inserted_steps"], 3)

    def test_zero_denominator_is_not_reported_as_perfect(self):
        report = evaluate_plan(self.payload, self.suite, case_id="hold_move_normal")
        for row in report["experiment"]["policies"]:
            self.assertEqual(row["recovery_rate"], ratio(0, 0))
            self.assertIsNone(row["correct_stop_rate"]["value"])

    def test_invalid_baseline_has_no_experimental_success_claim(self):
        payload = deepcopy(self.payload)
        payload["status"] = "model_error"
        report = evaluate_plan(payload, self.suite)
        self.assertNotIn("experiment", report)

    def test_summary_reproducible_from_run_rows(self):
        recomputed = summarize(self.report)
        self.assertEqual(recomputed["policies"], self.report["experiment"]["policies"])
        self.assertEqual(recomputed["cases"], self.report["experiment"]["cases"])


if __name__ == "__main__":
    unittest.main()
