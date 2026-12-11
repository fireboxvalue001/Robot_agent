import json
import time
from typing import Protocol

from ..llm_config import ConfigurationError, default_profile, get_connection
from ..llm_transport import chat


class PlannerModelError(RuntimeError):
    pass


class PlannerModel(Protocol):
    def generate(self, messages: list[dict], max_tokens: int = 768) -> tuple[str, dict]: ...


class DeepSeekPlannerModel:
    def status(self) -> dict:
        try:
            config = get_connection()
        except ConfigurationError:
            return {'runtime': 'deepseek_api', 'configured': False, 'model': '', 'network_inference': True,
                    'error': '统一模型配置不可用，请检查API配置。'}
        return {
            "runtime": "deepseek_api",
            "configured": bool(config.api_key),
            "model": config.default_model,
            "connection_revision": config.revision,
            "network_inference": True,
        }

    def generate(self, messages: list[dict], max_tokens: int = 768) -> tuple[str, dict]:
        started = time.perf_counter()
        try:
            config = get_connection()
            profile = default_profile(config, max_tokens)
            model = profile['model']
            body = chat(config, profile, messages)
        except ConfigurationError as exc:
            raise PlannerModelError(str(exc)) from None

        try:
            choice = body["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise PlannerModelError("DeepSeek API returned an unexpected response structure.") from exc
        usage = body.get("usage") or {}
        return content, {
            "used": True,
            "runtime": "deepseek_api",
            "model": body.get("model", model),
            "connection_revision": config.revision,
            "connection_name": config.name,
            "finish_reason": choice.get("finish_reason"),
            "temperature": None if profile.get('request_style') == 'openai' else profile['temperature'],
            "request_style": profile.get('request_style', 'standard'),
            "max_tokens": profile['max_tokens'],
            "prompt_tokens": usage.get("prompt_tokens"),
            "generated_tokens": usage.get("completion_tokens"),
            "total_seconds": round(time.perf_counter() - started, 3),
            "network_inference": True,
        }


class DeterministicPlannerModel:
    """Explicit offline test mode. It is never used as a hidden model fallback."""

    def status(self) -> dict:
        return {"runtime": "deterministic", "configured": True, "network_inference": False}

    def generate(self, messages: list[dict], max_tokens: int = 768) -> tuple[str, dict]:
        context = json.loads(messages[-1]["content"])
        read_results = context["request"]["read_results"]
        steps = []
        for operation in context["retrieved_operations"]:
            if operation["condition"] == "always" or read_results:
                evidence = [operation["evidence_id"]]
                evidence.extend(
                    rule["rule_id"]
                    for rule in context["rules"]
                    if operation["operation_id"] in {rule["before"], rule["after"]}
                )
                steps.append({
                    "operation_id": operation["operation_id"],
                    "evidence_ids": list(dict.fromkeys(evidence)),
                })
        return json.dumps({"steps": steps, "unresolved_requests": []}, ensure_ascii=False), {
            "used": True,
            "runtime": "deterministic",
            "finish_reason": "stop",
            "network_inference": False,
        }


deepseek_model = DeepSeekPlannerModel()
deterministic_model = DeterministicPlannerModel()
