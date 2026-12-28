"""Drive existing project entry points. No hardware, model prompts or operation definitions."""
import argparse
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from backend.workflow_chain import Journal, Stages, chain_config, digest, encode


def request_args():
    parser = argparse.ArgumentParser()
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--text", help="Task text, or - to read UTF-8 stdin")
    sources.add_argument("--document", type=Path, action="append")
    sources.add_argument("--version", help="An existing source revision")
    parser.add_argument("--name", help="Archive name for documents or versions")
    parser.add_argument("--mode", choices=["ai", "offline"], default="ai")
    parser.add_argument("--note", default="", help="Supplement for a new import")
    args = parser.parse_args()
    if (args.document or args.version) and not args.name:
        parser.error("--name required for document or revision")
    if args.note and not args.document:
        parser.error("--note is for document imports only")
    return args


class Workflow(Stages):
    def __init__(self, args):
        self.args = args
        self.profile = "default" if args.mode == "ai" else ""
        self.documents = []

    def receive(self, inputs):
        a = self.args
        if a.text is not None:
            self.text = sys.stdin.buffer.read(240001).decode("utf-8-sig") if a.text == "-" else a.text
            if not self.text.strip() or len(self.text) > 60000:
                raise ValueError("Invalid request")
            return encode(dict(kind="text", text_sha256=digest(self.text.encode())))
        if a.document:
            if len(a.document) > 8 or len(a.note) > 3000:
                raise ValueError("Import limits exceeded")
            for path in a.document:
                with path.open("rb") as f:
                    data = f.read(10485761)
                if not 0 < len(data) <= 10485760:
                    raise ValueError("Invalid file size")
                self.documents.append((path.name, data))
            return encode(dict(kind="document", name=a.name, note_sha256=digest(a.note.encode()),
                               files=[dict(name=n, sha256=digest(d)) for n,d in self.documents]))
        return encode(dict(kind="revision", name=a.name, version=a.version))

    def prepare(self, inputs):
        from backend.workflow_docs import router as api
        from fastapi import UploadFile
        request = json.loads(inputs["intake.json"])
        if request["kind"] == "text":
            self.task = api.TextTask(text=self.text, profile=self.profile)
            return encode(dict(route="from-text", text_sha256=request["text_sha256"]))
        if request["kind"] == "document":
            files = [UploadFile(io.BytesIO(d), filename=n) for n,d in self.documents]
            flow = api.create(request["name"], files, self.profile, False, self.args.note, "")
        else:
            flow = api.current(request["name"], request["version"])
        return encode(dict(route="compose", name=flow["name"], version=flow["version"],
                           expected_digest=api.digest(flow), order=[p["id"] for p in flow["phases"]]))

    def compose(self, inputs):
        from backend.workflow_docs import router as api
        source = json.loads(inputs["source.json"])
        if source["route"] == "from-text":
            if digest(self.text.encode()) != source["text_sha256"]:
                raise ValueError("Input changed")
            plan = api.compose_text(self.task)
        else:
            request = api.DocumentPlan(profile=self.profile, order=source["order"],
                                       expected_digest=source["expected_digest"])
            plan = api.compose_document(source["name"], source["version"], request)
        return self.export(plan)


def main():
    args = request_args()
    if not all((ROOT / f).is_file() for f in ("backend/workflow_docs/router.py", "document-draft.js")):
        raise SystemExit("Run from the workflow project root")
    job = Workflow(args)
    journal = Journal(ROOT / "data/execution_history/workflow_runs", args.mode)
    print(journal.path, flush=True)
    try:
        journal.execute(chain_config(), job.handlers())
    except (Exception, KeyboardInterrupt) as error:
        print(f"{journal.stage}: {type(error).__name__}. See events.jsonl", file=sys.stderr)
        return 1
    print("workflow.json + diagram.html (review only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
