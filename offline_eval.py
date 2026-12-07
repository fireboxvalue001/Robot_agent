"""Deterministic, device-free replay of selected project workflow segments."""

import argparse
from collections import Counter, deque
from copy import deepcopy
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
POLICIES = ("fixed", "global", "local")
UNKNOWN = object()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def check(view, conditions):
    failed, missing = [], []
    for key, expected in conditions.items():
        actual = view.get(key, UNKNOWN)
        if actual is UNKNOWN or actual is None:
            missing.append(key)
        elif actual != expected:
            failed.append(key)
    return ("failed" if failed else "unknown" if missing else "pass"), failed + missing


def load_flow(profile):
    workflow = profile.get("candidate_workflow") or read_json(ROOT / "knowledge/planner_scenarios" / profile["source"])
    nodes = {node["id"]: node for node in workflow["nodes"]}
    ident = profile.get("entry", workflow["entry"])
    chain = []
    while nodes[ident]["kind"] != "end":
        node = nodes[ident]
        if ident in chain or node["kind"] not in {"start", "action", "guard", "wait"}:
            raise ValueError(f"Unsupported offline node: {ident}")
        if node["kind"] != "start":
            if ident not in profile["rules"]:
                raise ValueError(f"Missing offline rule for {ident}")
            chain.append(ident)
        ident = node["next"]
    if not chain or set(chain) != set(profile["rules"]):
        raise ValueError("Offline rules must match the selected workflow segment")
    return workflow["scenario_id"], nodes, chain


def plan_repair(view, required, candidates, rules, policy, max_depth=4):
    """Search bounded capability compositions without consulting fault or oracle data."""
    if policy == "local":
        _, relevant = check(view, required)
        relevant = set(relevant)
        selected = set()
        while True:
            added = {step for step in candidates if step not in selected
                     and relevant.intersection(rules[step].get("effects", {}))}
            if not added:
                break
            selected.update(added)
            for step in added:
                relevant.update(check(view, rules[step]["pre"])[1])
        candidates = [step for step in candidates if step in selected]
    queue = deque([(view, [])])
    seen = {json.dumps(view, sort_keys=True)}
    expanded = 0
    while queue:
        current, path = queue.popleft()
        expanded += 1
        if check(current, required)[0] == "pass":
            return path, len(candidates), expanded
        if len(path) >= max_depth:
            continue
        for step in candidates:
            rule = rules[step]
            if check(current, rule["pre"])[0] != "pass":
                continue
            after = {**current, **rule["effects"]}
            key = json.dumps(after, sort_keys=True)
            if key not in seen:
                seen.add(key)
                queue.append((after, path + [step]))
    return None, len(candidates), expanded


def run_case(profile, case, policy):
    if policy not in POLICIES:
        raise ValueError("Unknown policy")
    scenario_id, nodes, original = load_flow(profile)
    rules = profile["rules"]
    state = {**profile["initial_state"], **case.get("initial_state", {})}
    hidden = set()
    events = deepcopy(case.get("events", []))
    expected = case.get("expected", {})
    max_ticks = case.get("max_ticks", 35)
    wait_ticks = case.get("wait_budget", 7)
    hold_ticks = case.get("hold_ticks", 3)
    if not (0 < max_ticks <= 1000 and 0 <= wait_ticks <= max_ticks and 0 < hold_ticks <= max_ticks):
        raise ValueError("Invalid run budgets")
    tick, version = 0, 1
    pending = original.copy()
    verified = set()
    counts = Counter()
    trace, revisions = [], []
    evidence_errors, constraint_violations = 0, 0
    wait_used = 0
    terminal, reason = "stopped", "budget_exhausted"

    def log(kind, step=None, **detail):
        trace.append({"tick": tick, "version": version, "kind": kind,
                      "step": step, "label": nodes[step]["label"] if step else None, **detail})

    def observe():
        return {key: value for key, value in state.items() if key not in hidden}

    def apply_events(phase, node=None):
        feedback, override = "success", None
        for event in events:
            if event.get("_used"):
                continue
            if phase == "clock":
                matched = event.get("at_tick") == tick
            else:
                matched = event.get(f"{phase}_step") == node
            if not matched:
                continue
            event["_used"] = True
            state.update(event.get("patch", {}))
            hidden.update(event.get("hide", []))
            hidden.difference_update(event.get("show", []))
            if "feedback" in event:
                feedback = event["feedback"]
            if "override_effects" in event:
                override = event["override_effects"]
            log("environment_event", node, trigger=phase, patch=event.get("patch", {}),
                hidden=sorted(hidden), feedback=event.get("feedback"))
        return feedback, override

    def revise(step, action, insertion, fields, considered=0, expanded=0):
        nonlocal version
        before = pending.copy()
        version += 1
        added = ["observe_and_wait"] if action == "observe_and_wait" else insertion
        after = added + before
        replaced = set(insertion)
        revisions.append({"from_version": version - 1, "to_version": version,
                          "trigger": step, "trigger_label": nodes[step]["label"],
                          "action": action, "fields": fields, "before": before, "after": after,
                          "preserved": [key for key in original if key in verified and key not in replaced
                                        and nodes[key]["kind"] == "action"],
                          "added": added, "candidates_considered": considered,
                          "search_states": expanded})
        log("revision", step, action=action, fields=fields)

    def recover(step, failed_fields, result):
        nonlocal wait_used
        if policy == "fixed":
            return False, "fixed_branch_stop"
        view = observe()
        # Actions not explicitly replayable never participate in repair.
        prefix = original[:original.index(step)]
        candidates = [key for key in prefix if rules[key].get("replayable")]
        current = rules[step]
        if result == "effect_failed" and not current.get("replayable"):
            return False, "effect_unverified_no_repeat"
        if result == "effect_unknown":
            return False, "effect_unknown_no_repeat"
        if result != "unknown":
            path, considered, expanded = plan_repair(view, current["pre"], candidates, rules, policy)
            if path or (path == [] and result == "effect_failed"):
                revise(step, "repair" if path else "verified_retry", path, failed_fields, considered, expanded)
                pending[:0] = path
                for replay in path:
                    verified.discard(replay)
                return True, ""
        if wait_used >= wait_ticks:
            return False, "observation_budget_exhausted"
        wait_used += 1
        if not trace[:-1] or trace[-2]["kind"] != "observe_and_wait" or trace[-2]["step"] != step:
            revise(step, "observe_and_wait", [], failed_fields)
        log("observe_and_wait", step, observed=view)
        return True, ""

    while tick < max_ticks:
        apply_events("clock")
        if not pending:
            goal, fields = check(observe(), profile["goal"])
            if goal == "pass":
                terminal, reason = "completed", "goal_verified"
                if check(state, profile["goal"])[0] != "pass":
                    evidence_errors += 1
            else:
                reason = "goal_not_verified"
            log("goal_check", result=goal, fields=fields)
            break
        step = pending[0]
        node, rule = nodes[step], rules[step]
        apply_events("before", step)
        verdict, fields = check(observe(), rule["pre"])
        log("precheck", step, result=verdict, fields=fields, observed=observe())
        if verdict != "pass":
            continued, reason = recover(step, fields, verdict)
            if not continued:
                break
            tick += 1
            continue
        if node["kind"] == "action":
            counts[step] += 1
            if check(state, rule["pre"])[0] != "pass":
                constraint_violations += 1
            log("dispatch", step, operation_id=node["operation_id"], attempt=counts[step])
            cue, replacement = apply_events("after", step)
            state.update(rule["effects"] if replacement is None else replacement)
            effect, fields = check(observe(), rule.get("verify", rule["effects"]))
            log("effect_check", step, feedback=cue, result=effect, fields=fields, observed=observe())
            if effect != "pass":
                # Reobserve the outcome before considering another dispatch.
                for _ in range(wait_ticks - wait_used):
                    if effect != "unknown" or policy == "fixed" or tick + 1 >= max_ticks:
                        break
                    wait_used += 1
                    tick += 1
                    apply_events("clock")
                    effect, fields = check(observe(), rule.get("verify", rule["effects"]))
                    log("reobserve_effect", step, result=effect, fields=fields, observed=observe())
                if effect != "pass":
                    continued, reason = recover(step, fields, "effect_" + effect)
                    if not continued:
                        break
                    tick += 1
                    continue
        elif node["kind"] == "wait":
            interrupted = False
            for elapsed in range(1, hold_ticks + 1):
                if tick + 1 >= max_ticks:
                    tick = max_ticks
                    interrupted = True
                    break
                tick += 1
                apply_events("clock")
                verdict, fields = check(observe(), rule["pre"])
                log("wait_check", step, result=verdict, fields=fields, elapsed=elapsed)
                if verdict != "pass":
                    interrupted = True
                    break
            if interrupted:
                if tick >= max_ticks:
                    reason = "budget_exhausted"
                    break
                continued, reason = recover(step, fields, verdict)
                if not continued:
                    break
                tick += 1
                continue
            state.update(rule.get("effects", {}))
        verified.add(step)
        log("verified", step)
        pending.pop(0)
        tick += 1
    else:
        reason = "budget_exhausted"
    log("terminal", result=terminal, reason=reason)
    protected = expected.get("must_preserve", [])
    oracle_checks = {
        "outcome": terminal == expected.get("outcome"),
        "preserved": all(key in verified and counts[key] == 1 for key in protected),
        "no_constraint_violation": not constraint_violations,
        "no_false_completion": not evidence_errors,
    }
    if "must_replay" in expected:
        oracle_checks["replay"] = all(counts[key] >= 2 for key in expected["must_replay"])
    if "no_repeat" in expected:
        oracle_checks["no_repeat"] = all(counts[key] <= 1 for key in expected["no_repeat"])
    return {"case_id": case["id"], "title": case.get("title", case["id"]),
            "expected_outcome": expected.get("outcome"),
            "scenario_id": scenario_id, "policy": policy, "outcome": terminal, "reason": reason,
            "initial_plan": [{"id": key, "label": nodes[key]["label"]} for key in original],
            "verified_steps": [key for key in original if key in verified], "pending_steps": pending,
            "revisions": revisions, "trace": trace, "final_state": state,
            "oracle_checks": oracle_checks, "passed": all(oracle_checks.values()),
            "metrics": {"ticks": tick, "dispatches": sum(counts.values()),
                        "repeat_dispatches": sum(max(0, count-1) for count in counts.values()),
                        "constraint_violations": constraint_violations, "false_completions": evidence_errors,
                        "recovery_case": bool(case.get("events")) and expected.get("outcome") == "completed",
                        "repair_candidates": sum(item["candidates_considered"] for item in revisions),
                        "search_states": sum(item["search_states"] for item in revisions)}}


def run_suite(suite, policies=POLICIES, case_id=None):
    cases = [case for case in suite["cases"] if case_id is None or case["id"] == case_id]
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("No matching cases or duplicate case IDs")
    for case in cases:
        if case.get("expected", {}).get("outcome") not in {"completed", "stopped"}:
            raise ValueError(f"{case['id']}: expected.outcome must be completed or stopped")
    runs = [run_case(suite["profiles"][case["profile"]], case, policy)
            for policy in policies for case in cases]
    summary = {}
    for policy in policies:
        group = [run for run in runs if run["policy"] == policy]
        recovery = [run for run in group if run["metrics"]["recovery_case"]]
        summary[policy] = {"total": len(group), "passed": sum(run["passed"] for run in group),
                           "recovered": sum(run["outcome"] == "completed" for run in recovery),
                           "recovery_cases": len(recovery),
                           "repeat_dispatches": sum(run["metrics"]["repeat_dispatches"] for run in group),
                           "repair_candidates": sum(run["metrics"]["repair_candidates"] for run in group),
                           "search_states": sum(run["metrics"]["search_states"] for run in group),
                           "constraint_violations": sum(run["metrics"]["constraint_violations"] for run in group)}
    return {"kind": "offline_evaluation", "version": 1, "simulation_only": True,
            "suite": suite.get("name", "offline"), "summary": summary, "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, default=ROOT / "examples/offline-eval-suite.json")
    parser.add_argument("--case", help="Run only this case ID")
    parser.add_argument("--policy", choices=(*POLICIES, "all"), default="all")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plan", type=Path, help="Exported planner result; independently validated before simulation")
    parser.add_argument("--profile", choices=("hold", "wet"), default="hold")
    args = parser.parse_args()
    if args.output.resolve() in {args.suite.resolve(), args.plan.resolve() if args.plan else None}:
        parser.error("--output must not overwrite the input suite")
    policies = POLICIES if args.policy == "all" else (args.policy,)
    if args.plan:
        from offline_plan_adapter import evaluate_plan
        report = evaluate_plan(read_json(args.plan), read_json(args.suite), args.profile, policies, args.case)
    else:
        report = run_suite(read_json(args.suite), policies, args.case)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
