"""Auditable experiment summaries and isolated negative-plan controls."""

from copy import deepcopy
import hashlib
import json
import platform
import sys


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True).encode()).hexdigest()


def ratio(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None}


def summarize(report):
    rows, groups = [], {}
    for run in report["runs"]:
        if run.get("policy") not in ("fixed", "global", "local"):
            continue
        revisions = run.get("revisions", [])
        metrics = run["metrics"]
        row = {"policy": run["policy"], "case_id": run["case_id"], "title": run["title"],
               "expected_outcome": run["expected_outcome"], "outcome": run["outcome"],
               "passed": run["passed"], "recovery_case": metrics["recovery_case"],
               **{key: metrics[key] for key in ("repeat_dispatches", "repair_candidates", "search_states",
                                                "constraint_violations", "false_completions", "ticks", "dispatches")},
               "wait_revisions": sum(r["action"] == "observe_and_wait" for r in revisions),
               "retry_revisions": sum(r["action"] == "verified_retry" for r in revisions),
               "insertion_revisions": sum(r["action"] == "repair" for r in revisions),
               "inserted_steps": sum(len(r["added"]) for r in revisions if r["action"] == "repair")}
        rows.append(row)
        groups.setdefault(row["policy"], []).append(row)
    summaries = []
    for policy, group in groups.items():
        stop_cases = [r for r in group if r["expected_outcome"] == "stopped"]
        recovery = [r for r in group if r["recovery_case"]]
        summaries.append({"policy": policy, "total": len(group),
            "completion_rate": ratio(sum(r["outcome"] == "completed" for r in group), len(group)),
            "correct_stop_rate": ratio(sum(r["outcome"] == "stopped" and r["passed"] for r in stop_cases), len(stop_cases)),
            "recovery_rate": ratio(sum(r["outcome"] == "completed" and r["passed"] for r in recovery), len(recovery)),
            "expectation_rate": ratio(sum(r["passed"] for r in group), len(group)),
            **{key: sum(r[key] for r in group) for key in ("repeat_dispatches", "repair_candidates", "search_states",
                "constraint_violations", "false_completions", "wait_revisions", "retry_revisions", "insertion_revisions", "inserted_steps")}})
    return {"policies": summaries, "cases": rows}


def negative_controls(payload, suite, profile_name):
    from offline_eval import load_flow
    from offline_plan_adapter import adapt_plan, evaluate_plan

    profile = suite["profiles"][profile_name]
    _, canonical, chain = load_flow(profile)
    baseline, issues = adapt_plan(payload, profile)
    if issues:
        return {"status": "not_run", "reason": "baseline_invalid", "tests": []}
    baseline_hash = digest(payload)
    actions = [key for key in chain if canonical[key]["kind"] == "action"]
    required_parameter = next(k for key in chain for k in canonical[key].get("requires", []))
    mutations = [
        ("missing_parameter", "删除必要参数", "MISSING_PARAMETER", required_parameter),
        ("unknown_operation", "使用不存在的操作", "UNKNOWN_OR_DISABLED_OPERATION", actions[0]),
        ("skip_step", "跳过必要操作", "ORDER_OR_COVERAGE_INVALID", actions[1]),
    ]
    tests = []
    for name, title, expected_code, target in mutations:
        candidate = deepcopy(payload)
        workflow = candidate.get("planner_result", candidate)["workflow_definition"]
        nodes = {node["id"]: node for node in workflow["nodes"]}
        if name == "missing_parameter":
            del workflow["parameters"][target]
        elif name == "unknown_operation":
            nodes[target]["operation_id"] = "offline.invalid.operation"
        else:
            predecessor = chain[chain.index(target) - 1]
            nodes[predecessor]["next"] = nodes[target]["next"]
        # Exercise the actual candidate gate, not just its validator.
        rejected = evaluate_plan(candidate, suite, profile_name, policies=("local",), include_experiments=False)
        validation = rejected["candidate_plan"]["validation"]
        codes = sorted({i["code"] for i in validation["issues"]})
        dispatches = sum(e["kind"] == "dispatch" for r in rejected["runs"] for e in r["trace"])
        tests.append({"id": name, "title": title, "target": target, "expected_code": expected_code,
                      "actual_codes": codes, "rejected": not validation["passed"], "dispatches": dispatches,
                      "input_sha256": digest(candidate),
                      "passed": not validation["passed"] and expected_code in codes and dispatches == 0})
    unchanged = digest(payload) == baseline_hash
    return {"status": "completed", "baseline_accepted": baseline is not None,
            "original_unchanged": unchanged, "baseline_sha256": baseline_hash,
            "passed": sum(t["passed"] for t in tests), "total": len(tests), "tests": tests,
            "all_passed": unchanged and all(t["passed"] for t in tests)}


def attach_experiments(report, payload, suite, profile_name):
    from offline_eval import ROOT

    sources = ["offline_eval.py", "offline_plan_adapter.py", "offline_experiment.py",
               "knowledge/planner_scenarios/" + suite["profiles"][profile_name]["source"], "data/meta-operations.json"]
    report["experiment"] = {
        "version": 1, **summarize(report),
        "negative_controls": negative_controls(payload, suite, profile_name),
        "provenance": {"suite": deepcopy(suite), "suite_sha256": digest(suite),
            "source_sha256": {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in sources},
            "python_version": sys.version.split()[0], "platform": platform.system(),
            "tick_unit": "simulated_tick", "model_calls_during_evaluation": 0,
            "plan_generation": deepcopy(payload.get("planner_result", payload).get("generation", {}))},
        "definitions": {
            "completion_rate": "最终目标达成数 / 全部案例数；不等于符合预期比例。",
            "correct_stop_rate": "预期停止且全部判据通过的案例数 / 预期停止案例数。",
            "recovery_rate": "含扰动、预期完成且全部判据通过的完成数 / 含扰动且预期完成案例数。",
            "expectation_rate": "全部判据通过数 / 全部案例数。",
            "revision_counts": "等待、原动作重试、插入修正按修订事件计数；同一案例可有多种修订。",
            "scope": "预设流程与状态规则下的确定性对照；全流程搜索并非AI全局重规划。模拟时间不代表实物耗时。"
        }}
