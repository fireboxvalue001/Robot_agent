"""Main-chain milestones. Only declared artefacts cross stage boundaries."""
import hashlib
import json
import os
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2).encode("utf8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def validate(chain, handlers):
    steps = chain["steps"]
    if chain["version"] != 1 or not steps or steps[0]["id"] != "receive" or steps[-1]["id"] != "deliver":
        raise ValueError("Invalid chain endpoints")
    ids, outputs = set(), set()
    for step in steps:
        key, needs, output = step["id"], step["needs"], step["output"]
        if (set(step) != {"id","needs","output"} or key not in handlers or key in ids
                or not isinstance(needs, list) or not set(needs) <= outputs
                or not re.fullmatch(r"[a-z][a-z0-9_-]*\.(json|html)", output)
                or output in outputs or output in {"chain.json","manifest.json"}):
            raise ValueError("Invalid stage contract")
        ids.add(key)
        outputs.add(output)
    required = ["receive", "prepare", "compose", "diagram", "deliver"]
    if [step["id"] for step in steps if step["id"] in required] != required:
        raise ValueError("Missing stage")
    if not {"workflow.json", "diagram.html"} <= set(steps[-1]["needs"]):
        raise ValueError("Both outputs required")


class Journal:
    def __init__(self, root, mode):
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex
        self.path = Path(root) / self.run_id
        self.path.mkdir(mode=0o700, parents=True, exist_ok=False)
        self.mode = mode
        self.files = {}
        self.seq = 0
        self.stage = "init"

    def log(self, event, **meta):
        self.seq += 1
        record = dict(run_id=self.run_id, seq=self.seq, utc=stamp(), mode=self.mode,
                      stage=self.stage, event=event, **meta)
        with (self.path / "events.jsonl").open("ab") as stream:
            stream.write(json.dumps(record, ensure_ascii=False).encode("utf8") + b"\n")
            stream.flush()
            os.fsync(stream.fileno())

    def save(self, name, data):
        if not isinstance(data, bytes) or not data.strip():
            raise ValueError("Empty stage output")
        if name.endswith(".json") and not isinstance(json.loads(data), dict):
            raise ValueError("Expected a JSON object")
        target = self.path / name
        tmp = target.with_suffix(".partial")
        with tmp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(target)
        self.files[name] = dict(sha256=digest(data), bytes=len(data), stage=self.stage)

    def read(self, name):
        data = (self.path / name).read_bytes()
        if digest(data) != self.files[name]["sha256"]:
            raise ValueError("Archive changed during handoff")
        return data

    def execute(self, chain, handlers, *, prepare_only=False):
        try:
            validate(chain, handlers)
            self.save("chain.json", encode(chain))
            self.log("started", chain=self.files["chain.json"]["sha256"])
            previous = None
            for step in chain["steps"]:
                key = step["id"]
                refs = {n:self.files[n]["sha256"] for n in step["needs"]}
                if previous:
                    self.log("handoff", to_stage=key, inputs=refs)
                self.stage = key
                inputs = {n:self.read(n) for n in refs}
                self.log("accepted", from_stage=previous, inputs=refs)
                data = handlers[key](inputs)
                name = step["output"]
                self.save(name, data)
                self.log("completed", output=name, sha256=self.files[name]["sha256"], bytes=len(data))
                previous = key
                if prepare_only and key == "prepare":
                    break
            for name in self.files:
                self.read(name)
            self.finish("prepared" if prepare_only else "completed")
        except (Exception, KeyboardInterrupt) as error:
            self.log("failed", error_type=type(error).__name__,
                     status_code=getattr(error, "status_code", None))
            self.finish("failed")
            raise

    def finish(self, state):
        self.save("manifest.json", encode(dict(run_id=self.run_id, utc=stamp(), mode=self.mode,
                  events_sha256=digest((self.path / "events.jsonl").read_bytes()),
                  state=state, last_stage=self.stage, artifacts=self.files, execution_allowed=False)))
        self.log("closed", state=state, manifest_sha256=self.files["manifest.json"]["sha256"])


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".agents/skills/orchestrate-workflow"


def chain_config():
    return json.loads((SKILL / "chain.json").read_bytes())


class Stages:
    """Shared contracts for the web and CLI adapters."""

    def handlers(self):
        return dict(receive=self.receive, prepare=self.prepare, compose=self.compose,
                    diagram=self.diagram, deliver=self.deliver)

    def export(self, plan):
        if (plan.get("execution_allowed") is not False or plan.get("physical_ready") is not False
                or not plan.get("phases") or not plan.get("nodes")):
            raise ValueError("Invalid review draft")
        # Review signatures are process-bound; this static export cannot be resubmitted.
        return encode({k:v for k,v in plan.items() if k != "review_snapshot"})

    def diagram(self, inputs):
        return subprocess.run(["node", str(SKILL / "scripts/diagram.cjs")], input=inputs["workflow.json"],
                              cwd=ROOT, capture_output=True, timeout=45, check=True).stdout

    def deliver(self, inputs):
        raw = inputs["workflow.json"]
        plan = json.loads(raw)
        stamp = f'<meta name="workflow-sha256" content="{digest(raw)}">'
        if stamp.encode() not in inputs["diagram.html"]:
            raise ValueError("Diagram and plan differ")
        phases = {p["id"] for p in plan["phases"]}
        if len(phases) != len(plan["phases"]) or any(n["phase_id"] not in phases for n in plan["nodes"]):
            raise ValueError("Broken stage references")
        checks = {k:dict(status=v["status"], verdict=(v.get("output") or {}).get("verdict"))
                  for k,v in plan.get("agents",{}).items()}
        return encode(dict(name=plan["name"], version=plan["version"], source_digest=plan["source_digest"],
                           artifacts={n:digest(data) for n,data in inputs.items()},
                           kind="review_draft", checks=checks, matching_notice=plan.get("matching_notice",""),
                           gaps=[n["id"] for n in plan["nodes"] if n["kind"]=="gap"],
                           parameters=[v["label"] for v in plan["clarifications"]],
                           method_reviews=len(plan.get("internal_reviews",[])),
                           execution_allowed=False, physical_ready=False))
