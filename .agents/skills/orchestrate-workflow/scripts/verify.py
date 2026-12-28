"""Read-only consistency check. Checksums detect changes, not authorship."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from backend.workflow_chain import digest


def require(ok):
    if not ok:
        raise ValueError("Incomplete or inconsistent archive")


def verify(path):
    path = Path(path)
    raw = (path / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    lines = (path / "events.jsonl").read_bytes().splitlines(keepends=True)
    records = [json.loads(line) for line in lines]
    require(len(records) >= 2 and digest(b"".join(lines[:-1])) == manifest["events_sha256"])
    for seq, record in enumerate(records, 1):
        require(record["seq"] == seq and record["run_id"] == manifest["run_id"]
                and record["mode"] == manifest["mode"])
    end = records[-1]
    require(end["event"] == "closed" and end["manifest_sha256"] == digest(raw)
            and end["state"] == manifest["state"] and end["stage"] == manifest["last_stage"]
            and manifest["execution_allowed"] is False)
    files = manifest["artifacts"]
    for name, info in files.items():
        require(re.fullmatch(r"[a-z][a-z0-9_-]*\.(json|html)", name) and not (path / name).is_symlink())
        data = (path / name).read_bytes()
        require(digest(data) == info["sha256"] and len(data) == info["bytes"])
    if end["state"] == "failed":
        require(records[-2]["event"] == "failed")
        return manifest
    require(end["state"] in {"completed", "prepared"} and records[0]["event"] == "started"
            and records[0]["chain"] == files["chain.json"]["sha256"])
    steps = json.loads((path / "chain.json").read_bytes())["steps"]
    if end["state"] == "prepared":
        require(end["stage"] == "prepare")
        steps = steps[:next(i for i, step in enumerate(steps, 1) if step["id"] == "prepare")]
    require(len(records) == 3 * len(steps) + 1)
    for i, step in enumerate(steps):
        key, output = step["id"], step["output"]
        refs = {name: files[name]["sha256"] for name in step["needs"]}
        incoming, done = records[3*i+1:3*i+3]
        previous = steps[i-1]["id"] if i else None
        if i:
            sent = records[3*i]
            require(sent["event"] == "handoff" and sent["stage"] == previous
                    and sent["to_stage"] == key and sent["inputs"] == refs)
        require(incoming["event"] == "accepted" and incoming["inputs"] == refs
                and incoming["from_stage"] == previous and incoming["stage"] == key)
        require(done["event"] == "completed" and done["output"] == output
                and done["stage"] == files[output]["stage"] == key
                and done["sha256"] == files[output]["sha256"])
    return manifest


if __name__ == "__main__":
    try:
        result = verify(sys.argv[1])
    except (OSError, ValueError, LookupError, TypeError):
        sys.exit("Invalid or interrupted archive")
    print(result["run_id"], result["state"], result["last_stage"])
    sys.exit(0 if result["state"] in {"completed", "prepared"} else 2)
