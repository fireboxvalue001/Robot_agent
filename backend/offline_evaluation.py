"""Device-free evaluation endpoint; never calls planning, MQTT or execution APIs."""

import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from offline_eval import POLICIES, ROOT, read_json
from offline_plan_adapter import evaluate_plan


router = APIRouter(prefix="/api/offline-evaluation", tags=["offline-evaluation"])


class EvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payload: dict
    policy: Literal["all", "fixed", "global", "local"] = "all"


@router.post("/run")
def run_evaluation(request: EvaluationRequest):
    if len(json.dumps(request.payload, ensure_ascii=True)) > 512_000:
        raise HTTPException(413, "计划过大，请缩小后再验证")
    source = request.payload.get("planner_result", request.payload)
    if not isinstance(source, dict):
        raise HTTPException(422, "编排结果格式不正确，请重新编排")
    workflow = source.get("workflow_definition")
    scenario = workflow.get("scenario_id") if isinstance(workflow, dict) else None
    suite = read_json(ROOT / "examples/offline-eval-suite.json")
    profiles = {read_json(ROOT / "knowledge/planner_scenarios" / p["source"])["scenario_id"]: key
                for key, p in suite["profiles"].items()}
    if scenario not in profiles:
        raise HTTPException(422, "当前流程尚无对应模拟规则，暂不能一键验证。可先选择“样品定时静置”；不会自动替换为示例计划。")
    policies = POLICIES if request.policy == "all" else (request.policy,)
    try:
        return evaluate_plan(request.payload, suite, profiles[scenario], policies)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise HTTPException(422, "计划结构、参数或模拟时长不符合当前验证范围，请重新编排并核对输入") from exc
