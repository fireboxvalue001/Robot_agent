import unittest

from offline_eval import ROOT, read_json, run_suite


class OfflineEvaluationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.suite = read_json(ROOT / "examples/offline-eval-suite.json")
        cls.report = run_suite(cls.suite)
        cls.runs = {(run["case_id"], run["policy"]): run for run in cls.report["runs"]}

    def local(self, name):
        return self.runs[name, "local"]

    def test_fixture_matrix_and_determinism(self):
        self.assertEqual(len(self.report["runs"]), 72)
        self.assertEqual(self.report, run_suite(self.suite))
        for policy in ("global", "local"):
            self.assertEqual(self.report["summary"][policy]["passed"], 24)
            self.assertEqual(self.report["summary"][policy]["constraint_violations"], 0)
        self.assertEqual(self.report["summary"]["fixed"]["recovered"], 0)

    def test_occupied_station_changes_plan_without_regrasp(self):
        case = "hold_target_occupied_after_pick"
        run = self.local(case)
        self.assertEqual(self.runs[case, "fixed"]["outcome"], "stopped")
        self.assertEqual(run["revisions"][0]["preserved"], ["pick"])
        self.assertEqual(run["revisions"][0]["after"][0], "observe_and_wait")
        moves = [event for event in run["trace"] if event["kind"] == "dispatch" and event["step"] == "move"]
        self.assertEqual(len(moves), 1)
        self.assertGreaterEqual(moves[0]["tick"], 6)

    def test_drift_rebuilds_only_dependent_slide(self):
        case = "wet_slide_drift"
        run = self.local(case)
        revision = run["revisions"][0]
        self.assertEqual(revision["added"], ["slide"])
        self.assertEqual(revision["preserved"], ["tube_pick"])
        self.assertLess(run["metrics"]["repair_candidates"],
                        self.runs[case, "global"]["metrics"]["repair_candidates"])

    def test_result_acknowledgement_is_not_effect_evidence(self):
        run = self.local("hold_release_no_effect")
        effects = [event for event in run["trace"] if event["kind"] == "effect_check" and event["step"] == "release"]
        self.assertEqual([(e["feedback"], e["result"]) for e in effects], [("success", "failed"), ("success", "pass")])

    def test_unknown_panel_result_does_not_repeat_click(self):
        run = self.local("wet_panel_uncertain")
        self.assertEqual(run["reason"], "effect_unknown_no_repeat")
        self.assertEqual(sum(e["kind"] == "dispatch" and e["step"] == "click" for e in run["trace"]), 1)

    def test_interrupted_hold_restarts_continuous_window(self):
        run = self.local("hold_wait_interrupted")
        samples = [event for event in run["trace"] if event["kind"] == "wait_check"]
        self.assertEqual(samples[0]["result"], "failed")
        self.assertEqual([event["elapsed"] for event in samples[-3:]], [1, 2, 3])
        self.assertEqual(run["outcome"], "completed")

    def test_expected_labels_do_not_change_decisions(self):
        report = run_suite(self.suite, ("local",), "wet_slide_drift")
        case = next(c for c in self.suite["cases"] if c["id"] == "wet_slide_drift")
        changed = {**self.suite, "cases": [{**case, "expected": {"outcome": "stopped"}}]}
        other = run_suite(changed, ("local",))
        self.assertEqual(report["runs"][0]["trace"], other["runs"][0]["trace"])
        self.assertNotEqual(report["runs"][0]["passed"], other["runs"][0]["passed"])
