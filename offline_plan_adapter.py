"""Fail-closed adapter from planner contracts to bounded offline replay profiles."""

from copy import deepcopy
import hashlib
import json

from jsonschema import Draft202012Validator

from offline_eval import ROOT, load_flow, read_json, run_suite


def adapt_plan(payload, profile):
    source = payload.get("planner_result", payload)
    workflow = source.get("workflow_definition")
    baseline = read_json(ROOT / "knowledge/planner_scenarios" / profile["source"])
    _, canonical, required = load_flow(profile)
    issues = []

    def issue(code, step=None, field=None, message=""):
        issues.append({"code": code, "step": step, "field": field, "message": message or code})

    if source.get("status") not in (None, "logical_pass", "success"):
        issue("PLANNER_NOT_PASSED", message="Planner result still requires input or review")
    # Linear plans cannot express the wait/guard nodes in these two profiles.
    # Never insert those safety nodes on behalf of a candidate.
    if not isinstance(workflow, dict):
        issue("UNSUPPORTED_PLAN_CONTRACT", message="This profile requires workflow_definition, including wait/guard nodes; linear steps are not silently completed")
        return None, issues
    if workflow.get("scenario_id") != baseline["scenario_id"]:
        issue("SCENARIO_MISMATCH")
    if workflow.get("entry") != profile.get("entry", baseline["entry"]):
        issue("ENTRY_MISMATCH", message="A full workflow cannot silently be evaluated as a smaller segment")
    raw = workflow.get("nodes", [])
    if not isinstance(raw, list) or not all(isinstance(n, dict) and isinstance(n.get("id"), str) for n in raw):
        issue("INVALID_NODES")
        return None, issues
    nodes = {n["id"]: n for n in raw}
    if len(nodes) != len(raw):
        issue("DUPLICATE_STEP_ID")
    for ident in set(required) - nodes.keys():
        issue("MISSING_REQUIRED_STEP", ident)
    selected, visited = [], set()
    ident = workflow.get("entry")
    while ident in nodes and ident not in visited:
        visited.add(ident)
        node = nodes[ident]
        if node.get("kind") == "end":
            break
        if node.get("kind") != "start":
            selected.append(ident)
        ident = node.get("next")
    else:
        issue("BROKEN_OR_CYCLIC_CHAIN", ident)
    if selected != required:
        issue("ORDER_OR_COVERAGE_INVALID", message="Candidate ordinary path must preserve the reviewed profile's required steps and order")
    # No unmodelled branch may be treated as a successful ordinary-path replay.
    for node in raw:
        if node["id"] not in canonical:
            issue("UNMODELLED_STEP", node["id"])
        elif node.get("kind") != canonical[node["id"]]["kind"]:
            issue("NODE_KIND_CHANGED", node["id"])
        else:
            for field in ("next", "duration_ref", "guard", "on_error", "on_timeout"):
                if node.get(field) != canonical[node["id"]].get(field):
                    issue("CONTROL_EDGE_CHANGED", node["id"], field)
        for edge in ("on_pass", "on_fail", "on_limit"):
            if edge in node:
                issue("UNSUPPORTED_BRANCH", node["id"], edge)
    library = read_json(ROOT / "data/meta-operations.json")
    operations = {o["id"]: o for o in library["meta_operations"]}
    values = workflow.get("parameters", {})
    if not isinstance(values, dict):
        issue("INVALID_PARAMETERS")
        values = {}

    def value_of(key):
        value = values.get(key)
        return value.get("value") if isinstance(value, dict) else value

    for key in {k for step in required for k in canonical[step].get("requires", [])}:
        spec = baseline.get("parameters", {}).get(key, {})
        value = value_of(key)
        if value is None:
            issue("MISSING_PARAMETER", field=key)
        elif not Draft202012Validator(spec).is_valid(value) or (spec.get("integer") and (type(value) not in (int, float) or value != int(value))):
            issue("INVALID_PARAMETER", field=key)
    for step in required:
        node = nodes.get(step, {})
        reference = canonical[step]
        op_id = node.get("operation_id")
        if op_id != reference.get("operation_id"):
            issue("OPERATION_MISMATCH", step, "operation_id")
        op = operations.get(op_id)
        if reference["kind"] == "action" and (not op or op.get("status") == "disabled"):
            issue("UNKNOWN_OR_DISABLED_OPERATION", step)
        if op and node.get("operation_version") != op["version"]:
            issue("OPERATION_VERSION_MISMATCH", step)
        arguments = node.get("arguments", {})
        if not isinstance(arguments, dict):
            issue("INVALID_BINDING", step)
            arguments = {}
        for key, binding in reference.get("input_bindings", {}).items():
            if arguments.get(key) != binding:
                issue("BINDING_MISMATCH", step, key)
        if op:
            resolved = {}
            missing_reference = False
            for key, binding in arguments.items():
                if not isinstance(binding, dict):
                    issue("INVALID_BINDING", step, key)
                    continue
                if "parameter_ref" in binding:
                    resolved[key] = value_of(binding["parameter_ref"])
                    missing_reference = missing_reference or resolved[key] is None
                elif "value" in binding:
                    resolved[key] = binding["value"]
                elif binding == reference.get("input_bindings", {}).get(key):
                    # Registered symbolic resources are not real hardware evidence.
                    resolved[key] = next(iter(binding.values()))
                else:
                    issue("UNRESOLVED_BINDING", step, key)
            for error in (() if missing_reference else Draft202012Validator(op["inputs"]).iter_errors(resolved)):
                issue("INVALID_OPERATION_INPUT", step, ".".join(map(str, error.path)), error.message)
        for edge in ("next", "on_error", "on_timeout"):
            if node.get(edge) != reference.get(edge):
                issue("CONTROL_EDGE_CHANGED", step, edge)
    if issues:
        return None, issues
    adapted = deepcopy(profile)
    adapted["candidate_workflow"] = deepcopy(workflow)
    return adapted, []


def evaluate_plan(payload, suite, profile_name="hold", policies=("fixed", "global", "local"), case_id=None,
                  include_experiments=True):
    profile, issues = adapt_plan(payload, suite["profiles"][profile_name])
    metadata = {"original": deepcopy(payload), "profile": profile_name,
                "sha256": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
                "validation": {"passed": not issues, "issues": issues},
                "scope": "Modelled ordinary path only; no device execution, no AI replanning"}
    if issues:
        return {"kind": "offline_evaluation", "version": 1, "simulation_only": True,
                "suite": suite.get("name"), "candidate_plan": metadata, "summary": {},
                "runs": [{"case_id": "plan_validation", "title": "Candidate rejected before simulation",
                          "policy": "validation", "outcome": "stopped", "reason": "plan_validation_failed",
                          "passed": False, "initial_plan": [], "revisions": [], "trace": []}]}
    selected = deepcopy(suite)
    selected["profiles"] = {profile_name: profile}
    selected["cases"] = [c for c in selected["cases"] if c["profile"] == profile_name]
    if profile_name == "hold":
        raw = profile["candidate_workflow"]["parameters"]["hold_seconds"]
        seconds = raw["value"] if isinstance(raw, dict) else raw
        if seconds > 900:
            raise ValueError("Offline hold duration exceeds bounded simulation scope (900 seconds)")
        for case in selected["cases"]:
            case["hold_ticks"] = int(seconds)
            case["max_ticks"] = min(1000, int(seconds) + 50)
    report = run_suite(selected, policies, case_id)
    report["candidate_plan"] = metadata
    if include_experiments:
        from offline_experiment import attach_experiments
        attach_experiments(report, payload, suite, profile_name)
        provenance = report["experiment"]["provenance"]
        provenance["effective_profile"] = deepcopy(profile)
        provenance["effective_cases"] = deepcopy([c for c in selected["cases"] if case_id is None or c["id"] == case_id])
    return report
