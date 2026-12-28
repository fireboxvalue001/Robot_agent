"""Web adapter. Keep reviewable documents separate from their later applications."""
import json
import logging
import re

from fastapi import HTTPException

from .. import manual_import
from ..agent_harness.knowledge import digest as source_digest
from ..workflow_chain import Journal, Stages, chain_config, digest, encode


class WebRun(Stages):
    def __init__(self, intake, operation, prepare_only=False):
        self.intake = intake
        self.operation = operation
        self.prepare_only = prepare_only
        self.called = False
        self.result = self.error = None

    def receive(self, inputs):
        return encode(dict(self.intake, channel="web"))

    def invoke(self):
        # Even if recording fails, never replay a model request or an upload.
        if self.error is not None:
            raise self.error
        if not self.called:
            self.called = True
            try:
                self.result = self.operation()
            except Exception as exc:
                self.error = exc
                raise
        return self.result

    def prepare(self, inputs):
        request = json.loads(inputs["intake.json"])
        if self.prepare_only:
            result = self.invoke()
            flow = result.get("flow", result)
            return encode(dict(name=flow["name"], version=flow["version"],
                               expected_digest=source_digest(flow),
                               order=[p["id"] for p in flow["phases"]],
                               files=[s["sha256"] for s in flow["sources"] if s.get("sha256")]))
        return encode(dict(request, route="from-text" if request["kind"] == "text" else "compose"))

    def compose(self, inputs):
        if json.loads(inputs["source.json"])["kind"] != self.intake["kind"]:
            raise ValueError("Wrong source")
        return self.export(self.invoke())

    def run(self, response, profile):
        headers = {"X-Workflow-State": "failed"}
        try:
            root = manual_import.db_path().parent / "workflow_runs"
            journal = Journal(root, "ai" if profile else "offline")
            headers["X-Workflow-Run"] = journal.run_id
            journal.execute(chain_config(), self.handlers(), prepare_only=self.prepare_only)
            headers["X-Workflow-State"] = "prepared" if self.prepare_only else "completed"
        except Exception as exc:
            if self.error is None:
                logging.getLogger(__name__).warning("Workflow archive incomplete: %s %s",
                                                     headers.get("X-Workflow-Run"), type(exc).__name__)
        response.headers.update(headers)
        try:
            return self.invoke()
        except HTTPException as exc:
            exc.headers = {**(exc.headers or {}), **headers}
            raise


def revision(name, version, request, parent):
    data = dict(kind="revision", name=name, version=version, order=request.order,
                expected_digest=request.expected_digest, selected_phases=request.selected_phases)
    # A browser-supplied id is only a hint. Bind it to the reviewed source.
    if parent and re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{32}", parent):
        folder = manual_import.db_path().parent / "workflow_runs" / parent
        try:
            raw = (folder / "source.json").read_bytes()
            manifest = json.loads((folder / "manifest.json").read_bytes())
            source = json.loads(raw)
            if (manifest["state"] == "prepared" and manifest["run_id"] == parent
                    and manifest["artifacts"]["source.json"]["sha256"] == digest(raw)
                    and all(source[k] == data[k] for k in ("name", "version", "expected_digest"))):
                data["prepared_run"] = parent
        except (OSError, ValueError, LookupError, TypeError):
            pass  # Reusing a version is valid even after its import log expires.
    return data
