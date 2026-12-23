import json
from typing import Literal

from pydantic import Field, model_validator

from ..planner.types import StrictModel

Agent = Literal['decomposition', 'capability', 'ordering', 'visualization']
AGENTS = ('decomposition', 'capability', 'ordering', 'visualization')
# Document substeps are finer-grained than the source's top-level phases.
MAX_DOCUMENT_STEPS = 500
Verdict = Literal['pass', 'fail', 'unknown']


class ModelSelection(StrictModel):
    decomposition: str = Field(default='default', pattern=r'^[A-Za-z0-9_-]{1,64}$')
    capability: str = Field(default='default', pattern=r'^[A-Za-z0-9_-]{1,64}$')
    ordering: str = Field(default='default', pattern=r'^[A-Za-z0-9_-]{1,64}$')
    visualization: str = Field(default='default', pattern=r'^[A-Za-z0-9_-]{1,64}$')


class RunRequest(StrictModel):
    task: str = Field(min_length=1, max_length=10000)
    workflow: dict
    models: ModelSelection = Field(default_factory=ModelSelection)
    disabled_agents: list[Agent] = Field(default_factory=list, max_length=4)

    @model_validator(mode='after')
    def bounded(self):
        if len(set(self.disabled_agents)) != len(self.disabled_agents):
            raise ValueError('消融智能体不能重复')
        if len(json.dumps(self.workflow, ensure_ascii=False, allow_nan=False).encode()) > 1_000_000:
            raise ValueError('流程超过1MB限制')
        nodes = self.workflow.get('nodes')
        if not isinstance(nodes, list) or not 1 <= len(nodes) <= 1000:
            raise ValueError('需要1至1000个条件流程节点')
        if any(not isinstance(n, dict) or not isinstance(n.get('id'), str) or not n['id'] for n in nodes):
            raise ValueError('节点需要有效编号')
        if len({n['id'] for n in nodes}) != len(nodes):
            raise ValueError('节点编号重复')
        for n in nodes:
            if not isinstance(n.get('requires', []), list) or any(not isinstance(v, str) for v in n.get('requires', [])):
                raise ValueError('参数引用必须是字符串列表')
        if self.workflow.get('execution_allowed') is not False:
            raise ValueError('仅接受明确禁用执行的流程草案')
        return self


class Variant(StrictModel):
    label: str = Field(min_length=1, max_length=60)
    models: ModelSelection = Field(default_factory=ModelSelection)
    disabled_agents: list[Agent] = Field(default_factory=list, max_length=4)


class ComparisonRequest(StrictModel):
    task: str = Field(min_length=1, max_length=10000)
    workflow: dict
    variants: list[Variant] = Field(min_length=2, max_length=6)
    repetitions: int = Field(default=1, ge=1, le=3)

    @model_validator(mode='after')
    def bounded(self):
        if len(self.variants) * self.repetitions > 6:
            raise ValueError('一次对比最多6次运行')
        if len({v.label for v in self.variants}) != len(self.variants):
            raise ValueError('实验组名称不能重复')
        for v in self.variants:
            RunRequest(task=self.task, workflow=self.workflow, models=v.models, disabled_agents=v.disabled_agents)
        return self


class Check(StrictModel):
    rule_id: str = Field(min_length=1, max_length=100)
    verdict: Verdict
    step_ids: list[str] = Field(default_factory=list, max_length=1000)
    note: str = Field(min_length=1, max_length=600)


class Coverage(StrictModel):
    phase_id: str = Field(min_length=1, max_length=100)
    step_ids: list[str] = Field(min_length=1, max_length=1000)
    operation_ids: list[str] = Field(default_factory=list, max_length=200)
    verdict: Literal['matched', 'external', 'missing', 'unknown']
    note: str = Field(min_length=1, max_length=600)


class PhaseView(StrictModel):
    phase_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=120)
    subtitle: str = Field(min_length=1, max_length=300)
    parameter_fields: list[str] = Field(default_factory=list, max_length=50)


class Finding(StrictModel):
    category: Literal['decomposition', 'capability', 'order', 'dependency', 'branch', 'scope', 'parameter', 'visualization']
    step_ids: list[str] = Field(default_factory=list, max_length=30)
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    suggestion: str = Field(min_length=1, max_length=300)


class AgentResponse(StrictModel):
    verdict: Verdict
    summary: str = Field(min_length=1, max_length=1000)
    checks: list[Check] = Field(min_length=1, max_length=1000)
    recommendations: list[str] = Field(default_factory=list, max_length=20)
    coverage: list[Coverage] = Field(default_factory=list, max_length=1000)
    phases: list[PhaseView] = Field(default_factory=list, max_length=MAX_DOCUMENT_STEPS)
    findings: list[Finding] = Field(default_factory=list, max_length=1000)

    @model_validator(mode='after')
    def no_contradictory_pass(self):
        if self.verdict == 'pass' and any(c.verdict != 'pass' for c in self.checks):
            raise ValueError('存在失败或不确定规则时不能宣称全部通过')
        if self.verdict != 'fail' and any(c.verdict == 'fail' for c in self.checks):
            raise ValueError('已有明确规则违反时，整体结论必须标为fail')
        if any(len(s) > 1000 for s in self.recommendations):
            raise ValueError('建议过长')
        return self
