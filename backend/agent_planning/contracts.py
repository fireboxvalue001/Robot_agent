from typing import Literal

from pydantic import Field

from ..agent_harness.contracts import RunRequest
from ..planner.types import StrictModel


class PlanningRequest(RunRequest):
    max_candidates: int = Field(default=2, ge=1, le=2)


class Call(StrictModel):
    template_id: str = Field(min_length=1, max_length=100)
    operation_id: str = Field(min_length=1, max_length=160)


class Dependency(StrictModel):
    before: str = Field(min_length=1, max_length=100)
    after: str = Field(min_length=1, max_length=100)
    evidence_ref: str = Field(min_length=1, max_length=100)


class Candidate(StrictModel):
    id: Literal['A', 'B']
    goal_ids: list[str] = Field(max_length=100)
    calls: list[Call] = Field(max_length=1000)
    dependencies: list[Dependency] = Field(default_factory=list, max_length=1000)
    strategy: Literal['scope_coverage', 'fewer_operations', 'clear_dependencies', 'needs_confirmation']


class Proposal(StrictModel):
    candidates: list[Candidate] = Field(min_length=1, max_length=2)
    preferred_id: Literal['A', 'B']
    unresolved_goal_ids: list[str] = Field(default_factory=list, max_length=100)


class Finding(StrictModel):
    issue_id: str = Field(min_length=1, max_length=100)


class Assessment(StrictModel):
    candidate_id: Literal['A', 'B']
    verdict: Literal['consistent', 'revise', 'insufficient_evidence']
    findings: list[Finding] = Field(default_factory=list, max_length=5000)


class Patch(StrictModel):
    kind: Literal['include_action', 'replace_operation', 'move_before']
    target_id: str = Field(min_length=1, max_length=100)
    anchor_id: str | None = Field(default=None, max_length=100)
    operation_id: str | None = Field(default=None, max_length=160)
    evidence_ref: str = Field(min_length=1, max_length=100)


class Review(StrictModel):
    assessments: list[Assessment] = Field(min_length=1, max_length=2)
    selected_id: Literal['A', 'B']
    patches: list[Patch] = Field(default_factory=list, max_length=20)


class Group(StrictModel):
    phase_ids: list[str] = Field(min_length=1, max_length=3)
    wording: Literal['requirements', 'brief']


class Presentation(StrictModel):
    groups: list[Group] = Field(min_length=1, max_length=100)
    layout: Literal['standard', 'wide']
