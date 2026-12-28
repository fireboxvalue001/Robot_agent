import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException, Response
from backend.workflow_docs import router as api
from backend.workflow_docs.web_run import WebRun

from tests.workflow_model_stub import reply

SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/orchestrate-workflow"
with patch.object(sys, "path", [str(SKILL / "scripts"), *sys.path]), patch.dict(sys.modules):
    runner = runpy.run_path(str(SKILL / "scripts/run.py"))
    verify = runpy.run_path(str(SKILL / "scripts/verify.py"))["verify"]

TEXT = "称取约2 g样品。加入约50 mL水。搅拌均匀。"


class WorkflowSkillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, WORKFLOW_DOCUMENTS_DIR=str(self.root / "docs"),
                         MANUAL_IMPORT_DB=str(self.root / "manual.db"))
        env.start()
        self.addCleanup(env.stop)
        self.chain = json.loads((SKILL / "chain.json").read_bytes())

    def job(self, *args):
        with patch.object(sys, "argv", ["run.py", *args]):
            options = runner["request_args"]()
        self.log = runner["Journal"](self.root / "runs", options.mode)
        return runner["Workflow"](options).handlers()

    def complete(self, handlers):
        self.log.execute(self.chain, handlers)
        path = self.log.path
        self.assertEqual(verify(path)["state"], "completed")
        delivery = json.loads((path / "delivery.json").read_bytes())
        self.assertFalse(delivery["execution_allowed"])
        self.assertIn(delivery["artifacts"]["workflow.json"], (path / "diagram.html").read_text("utf8"))
        return delivery

    def test_document_then_revision(self):
        doc = self.root / "source.txt"
        doc.write_text(TEXT, encoding="utf8")
        first = self.complete(self.job("--mode", "offline", "--name", "资料", "--document", str(doc)))
        second = self.complete(self.job("--mode", "offline", "--name", first["name"],
                                        "--version", first["version"]))
        self.assertEqual(first["source_digest"], second["source_digest"])

    def test_default_ai(self):
        config = SimpleNamespace(api_key="stub", profiles={"default": {"model": "stub"}})
        with patch("backend.workflow_docs.router.gateway_config", return_value=config), \
             patch("backend.workflow_docs.compose.gateway_config", return_value=config), \
             patch("backend.workflow_docs.skills.gateway_config", return_value=config), \
             patch("backend.agent_harness.models.chat", side_effect=reply) as chat:
            self.complete(self.job("--text", TEXT))
            self.assertTrue(chat.called)

    def test_extra_stage_and_integrity(self):
        handlers = self.job("--text", TEXT, "--mode", "offline")
        self.chain["steps"].insert(3, dict(id="checkpoint", needs=["workflow.json"], output="check.json"))
        self.chain["steps"][4]["needs"].append("check.json")
        handlers["checkpoint"] = lambda inputs: b'{"ok":true}'
        self.complete(handlers)
        for name in ("diagram.html", "events.jsonl", "manifest.json"):
            file = self.log.path / name
            old = file.read_bytes()
            file.write_bytes(old + b" ")
            with self.assertRaises(ValueError):
                verify(self.log.path)
            file.write_bytes(old)

    def test_failure_stops_delivery(self):
        handlers = self.job("--text", TEXT, "--mode", "offline")
        def fail(inputs):
            raise RuntimeError("private detail")
        handlers["compose"] = fail
        with self.assertRaises(RuntimeError):
            self.log.execute(self.chain, handlers)
        self.assertEqual(verify(self.log.path)["state"], "failed")
        self.assertNotIn("private detail", (self.log.path / "events.jsonl").read_text("utf8"))
        self.assertFalse((self.log.path / "delivery.json").exists())

    def archive(self, response):
        return self.root / "workflow_runs" / response.headers["X-Workflow-Run"]

    def test_web_plan_is_original_and_only_composed_once(self):
        response = Response()
        with patch.object(api, "compose_text", wraps=api.compose_text) as compose:
            plan = api.apply_text(response, api.TextTask(text=TEXT))
        compose.assert_called_once()
        path = self.archive(response)
        self.assertEqual(verify(path)["state"], "completed")
        self.assertIn("review_snapshot", plan)
        archived = json.loads((path / "workflow.json").read_bytes())
        self.assertEqual(archived, json.loads(json.dumps(
            {key: value for key, value in plan.items() if key != "review_snapshot"})))
        self.assertNotIn(TEXT, (path / "events.jsonl").read_text("utf8"))

    def test_web_prepare_link_and_stale_version(self):
        import io
        from fastapi import UploadFile
        response = Response()
        flow = api.import_document(response, "资料",
                                   [UploadFile(io.BytesIO(TEXT.encode()), filename="source.txt")],
                                   "", False, "", "")
        path = self.archive(response)
        self.assertEqual(verify(path)["state"], "prepared")
        self.assertFalse((path / "workflow.json").exists())
        request = api.DocumentPlan(order=[p["id"] for p in flow["phases"]], expected_digest=api.digest(flow))
        applied = Response()
        api.apply_document(applied, flow["name"], flow["version"], request, path.name)
        intake = json.loads((self.archive(applied) / "intake.json").read_bytes())
        self.assertEqual(intake["prepared_run"], path.name)
        self.assertEqual(verify(self.archive(applied))["state"], "completed")
        request.expected_digest = "0" * 64
        rejected = Response()
        with self.assertRaises(HTTPException) as failure:
            api.apply_document(rejected, flow["name"], flow["version"], request, path.name)
        self.assertEqual(failure.exception.status_code, 409)
        self.assertEqual(verify(self.archive(rejected))["state"], "failed")
        self.assertFalse((self.archive(rejected) / "delivery.json").exists())

    def test_web_archive_failure_preserves_plan(self):
        plan = api.compose_text(api.TextTask(text=TEXT))
        for target in ("backend.workflow_docs.web_run.Journal", "backend.workflow_chain.Stages.diagram"):
            response = Response()
            operation = Mock(return_value=plan)
            with patch(target, side_effect=OSError("unavailable")), self.assertLogs(level="WARNING"):
                self.assertIs(WebRun({"kind": "text"}, operation).run(response, ""), plan)
            operation.assert_called_once()
            self.assertEqual(response.headers["X-Workflow-State"], "failed")
            if "X-Workflow-Run" in response.headers:
                self.assertEqual(verify(self.archive(response))["state"], "failed")

    def test_unregistered_stage(self):
        handlers = self.job("--text", TEXT)
        self.chain["steps"][1]["id"] = "unknown"
        with self.assertRaises(ValueError):
            self.log.execute(self.chain, handlers)
        self.assertEqual(verify(self.log.path)["last_stage"], "init")
